"""
persona part b1 -- the persona store
====================================
A persona is a folder under ``<home>/personas/<id>/`` holding what belongs to that one
persona -- ``SOUL.md``, ``DREAMS.md``, ``diary/`` -- and ``persona.json``:

    {"version": 1, "name": "Banyan",
     "usual": {"personality": "", "role": "", "base_instructions": ""},
     "parts": {"soul": {"on": true, "source": "own"},
               "dreams": {"on": true, "source": "shared", "with": "scout",
                          "path": "personas/scout/DREAMS.md"},
               "personality": {"on": true},
               "diary": {"on": true, "source": "copy", "of": "scout"}}}

Each file part is Own (a file in this folder), Shared with <persona> (``path`` points
at that persona's file, relative to the home; edits show in both) or Copy of <persona>
(copied once, then its own). A shared ``path`` that leads outside ``<home>/personas``
-- by ``..``, a full path or a link -- is refused: the part reads this persona's own
file instead and says so; nothing outside is ever read or written.

The folder id follows the roles' id pattern; the display name is free text (no path
characters). Missing ``persona.json``: listed with defaults. Torn or over the cap:
listed as "needs repair", its files untouched, every change refused until Repair moves
the torn file aside. Writes go through makeup/store.py's atomic writer under its
per-file lock. Delete moves the folder to ``personas/.trash/`` (undoable). The part
changes (own / shared / copy, Make it its own, the usual setup, Repair, the Dreams
append under the file's lock) and the readers' follow live in parts.py.

b2 cont: a persona kept with a project (keep.py) lives in
``<project>/.hyperrelay-shared/personas/<id>/``; ``persona_folder`` finds it there
from any project, the list carries it with ``kept_with``, and Rename, Delete and a new
persona under its id are refused until it is moved back.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.store import valid_id
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona.places import PERSONAS, TRASH, PersonaRefused

_log = logging.getLogger(__name__)

PERSONA_FILE = "persona.json"
MAX_PERSONA_JSON_BYTES = 64 * 1024
MAX_NAME_CHARS = 120
MAX_USUAL_CHARS = 200
PART_FILES = {"soul": "SOUL.md", "dreams": "DREAMS.md", "diary": "diary"}
PARTS = ("soul", "dreams", "personality", "diary")
SOURCES = ("own", "shared", "copy")
USUAL_KEYS = ("personality", "role", "base_instructions")
_BAD_NAME_CHARS = set('/\\:*?"<>|')
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                     *(f"lpt{i}" for i in range(1, 10))}
_TRASH_NAME = re.compile(r"^\d{8}T\d{6}\d{0,6}Z-[a-z0-9][a-z0-9_-]{0,63}$")
_COUNT_SUFFIX = re.compile(r"^(.*?) \((\d+)\)$")

NAME_EMPTY = "A persona needs a name."
NAME_BAD = 'A name can\'t contain / \\ : * ? " < > | or two dots in a row.'
NO_SUCH_PERSONA = "There is no persona with that id."
DREAMS_EMPTY = "The addition to the dreams is empty; write something to add."
PART_UNKNOWN = "Pick one of the parts: soul, dreams, personality or diary."
SOURCE_UNKNOWN = "A part is its own, shared with another persona, or a copy of one."
SHARED_WITH_SELF = "A part can't be shared with its own persona."
DELETE_FAILED = "That persona's folder is open in another program, so it was left as it is. Close it and try again."
RENAME_FAILED = "That persona's folder is open in another program, so it wasn't renamed. Close it and try again."
WRITE_FAILED = "The persona could not be saved because the disk refused the write. Nothing was changed."
UNDO_GONE = "There is nothing to undo there any more."


def name_too_long(size: int) -> str:
    return f"That name is {size} characters; the limit is {MAX_NAME_CHARS}."


def name_taken(suggestion: str) -> str:
    return f"That name is taken -- try {suggestion}."


def torn_words(name: str) -> str:
    return f"{name}'s settings file couldn't be read. Your files are safe."


def huge_words(name: str) -> str:
    return (f"{name}'s settings file is too big to read (over {MAX_PERSONA_JSON_BYTES // 1024} KB). "
            "Your files are safe.")


def source_gone_words(owner: str) -> str:
    return f"Shared with {owner}, but {owner} is gone. Make it its own to keep using it."


def gone_write_words(gone: str, name: str, part: str) -> str:
    """A write through a shared part whose source persona was deleted (fix1 F2)."""
    verb = "were" if part == "dreams" else "was"
    return f"{gone}'s {part} {verb} deleted. Make {name}'s {part} its own to keep writing."


def missing_persona_words(pid: str) -> str:
    return (f"This profile uses the persona {pid}, which isn't in your personas folder. "
            "Pick another persona for it; nothing was saved.")


def lost_binding_words(pid: str, home: str) -> str:
    return (f"This profile uses the persona {pid}, which isn't in {home}. "
            "Pick another persona for it, or set the folder back.")


def outside_words(part: str) -> str:
    return (f"The {part} points outside your personas folder, so this persona's own {part} "
            "is used instead.")


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

def check_name(name: Any) -> str:
    """The display name, trimmed; raises ``PersonaRefused`` when it cannot be one."""
    if not isinstance(name, str) or not name.strip():
        raise PersonaRefused(NAME_EMPTY)
    name = " ".join(name.split())
    if len(name) > MAX_NAME_CHARS:
        raise PersonaRefused(name_too_long(len(name)))
    if any(ch in _BAD_NAME_CHARS or ch < " " for ch in name) or ".." in name:
        raise PersonaRefused(NAME_BAD)
    return name


def slug_for(name: str) -> str:
    """The folder id for a display name: the roles' id pattern, never a path."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:64].rstrip("-")
    if not slug:
        slug = "persona"
    if slug in _WINDOWS_RESERVED:
        slug = f"{slug}-persona"
    return slug


def numbered(name: str, n: int, *, word: str = "") -> str:
    """``Banyan (2)``, or with *word* ``Supervisor (my copy 2)``."""
    if word:
        return f"{name} ({word})" if n == 1 else f"{name} ({word} {n})"
    return name if n == 1 else f"{name} ({n})"


def _base_name(name: str) -> str:
    match = _COUNT_SUFFIX.match(name)
    return match.group(1) if match else name


# ---------------------------------------------------------------------------
# persona.json
# ---------------------------------------------------------------------------

def _default_doc(name: str) -> dict:
    return {"version": 1, "name": name,
            "usual": {k: "" for k in USUAL_KEYS},
            "parts": {p: ({"on": True} if p == "personality" else {"on": True, "source": "own"})
                      for p in PARTS}}


def _clean_doc(data: Any, slug: str) -> dict:
    """A stored persona.json as read: bad fields read as their defaults."""
    out = _default_doc(slug)
    if not isinstance(data, dict):
        return out
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        out["name"] = name.strip()[:MAX_NAME_CHARS]
    usual = data.get("usual") if isinstance(data.get("usual"), dict) else {}
    for key in USUAL_KEYS:
        if isinstance(usual.get(key), str):
            out["usual"][key] = usual[key][:MAX_USUAL_CHARS]
    parts = data.get("parts") if isinstance(data.get("parts"), dict) else {}
    for part in PARTS:
        raw = parts.get(part)
        if not isinstance(raw, dict):
            continue
        rec = out["parts"][part]
        if isinstance(raw.get("on"), bool):
            rec["on"] = raw["on"]
        if part == "personality":
            continue
        if raw.get("source") in SOURCES:
            rec["source"] = raw["source"]
        for key in ("with", "of"):
            if valid_id(raw.get(key)):
                rec[key] = raw[key]
        if isinstance(raw.get("path"), str) and len(raw["path"]) <= _places.MAX_PATH_CHARS:
            rec["path"] = raw["path"]
    return out


def _read_doc(folder: Path) -> tuple[dict, str]:
    """(persona.json cleaned, state): 'ok', 'missing', 'torn' or 'huge'. Never raises."""
    path = folder / PERSONA_FILE
    try:
        if path.stat().st_size > MAX_PERSONA_JSON_BYTES:
            return _default_doc(folder.name), "huge"
        raw = path.read_bytes()
    except FileNotFoundError:
        return _default_doc(folder.name), "missing"
    except OSError:
        return _default_doc(folder.name), "torn"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _default_doc(folder.name), "torn"
    if not isinstance(data, dict):
        return _default_doc(folder.name), "torn"
    return _clean_doc(data, folder.name), "ok"


def _write_doc(folder: Path, doc: dict) -> None:
    try:
        _mstore.atomic_write_text(folder / PERSONA_FILE,
                                  json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    except OSError:
        _log.warning("persona: writing %s failed", folder, exc_info=True)
        raise PersonaRefused(WRITE_FAILED) from None


def _change_doc(folder: Path, change, *, repair: bool = False) -> dict:
    """Read persona.json, apply *change*, write it, all under its lock. A torn or huge
    file refuses (its files are safe) unless *repair*, which moves it aside first."""
    path = folder / PERSONA_FILE
    with _mstore.lock_for(path):
        doc, state = _read_doc(folder)
        if state in ("torn", "huge"):
            if not repair:
                raise PersonaRefused((torn_words if state == "torn" else huge_words)(folder.name))
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            try:
                _mstore.replace_with_retry(path, path.with_name(f"{PERSONA_FILE}.corrupt-{stamp}"))
            except OSError:
                raise PersonaRefused(WRITE_FAILED) from None
        change(doc)
        _write_doc(folder, doc)
        return doc


# ---------------------------------------------------------------------------
# Paths of the parts
# ---------------------------------------------------------------------------

def _home(relay_dir: Any) -> Path:
    return _places.home(relay_dir)


def persona_folder(relay_dir: Any, pid: Any) -> Path:
    """The folder of persona *pid*; refuses an id outside the pattern (never a path)."""
    if not valid_id(pid):
        raise PersonaRefused(NO_SUCH_PERSONA)
    kept = _places.kept_record(relay_dir, pid)
    if kept is not None:
        return _places.kept_folder(kept["project"], pid)
    return _home(relay_dir) / PERSONAS / pid


def kept_words(name: str, project: str, verb: str) -> str:
    return (f"{name} is kept with {os.path.basename(os.path.normpath(project))}. Move it back to your "
            f"HyperRelay folder first, then {verb} it.")


def refuse_if_kept(relay_dir: Any, pid: Any, verb: str) -> None:
    """Rename and Delete act on the home's folders only: a kept persona is refused."""
    kept = _places.kept_record(relay_dir, pid)
    if kept is not None:
        folder = _places.kept_folder(kept["project"], pid)
        raise PersonaRefused(kept_words(_read_doc(folder)[0]["name"], kept["project"], verb))


def _existing(relay_dir: Any, pid: Any) -> Path:
    folder = persona_folder(relay_dir, pid)
    if not folder.is_dir():
        raise PersonaRefused(NO_SUCH_PERSONA)
    return folder


def part_target(home: Path, folder: Path, doc: dict, part: str) -> tuple[Path, str, str]:
    """(the file or folder the part reads and writes, its state, the owner's id).
    State: 'ok', 'source_gone' (shared, its persona deleted: reads the source path,
    which is missing) or 'outside' (the recorded path leaves the personas folder:
    this persona's own file, nothing outside is touched)."""
    own = folder / PART_FILES[part]
    rec = doc["parts"].get(part, {})
    if rec.get("source") != "shared":
        return own, "ok", folder.name
    owner = rec.get("with") if valid_id(rec.get("with")) else None
    raw = rec.get("path")
    if isinstance(raw, str) and raw:
        if "\0" in raw:
            return own, "outside", folder.name
        candidate = Path(raw) if Path(raw).is_absolute() else home / raw
    elif owner:
        candidate = home / PERSONAS / owner / PART_FILES[part]
    else:
        return own, "outside", folder.name
    personas = home / PERSONAS
    if not _places.is_inside(personas, candidate):
        return own, "outside", folder.name
    try:
        rel = Path(os.path.realpath(candidate)).relative_to(Path(os.path.realpath(personas)))
    except ValueError:
        return own, "outside", folder.name
    # Exactly ``personas/<another persona>/<this part's file>``: never persona.json,
    # never the trash, never a file deeper down or this persona's own folder.
    owner_id = rel.parts[0] if len(rel.parts) == 2 else ""
    if (not valid_id(owner_id) or owner_id == folder.name
            or os.path.normcase(rel.parts[1]) != os.path.normcase(PART_FILES[part])):
        return own, "outside", folder.name
    if not (personas / owner_id).is_dir():
        return candidate, "source_gone", owner_id
    return candidate, "ok", owner_id


def _view(relay_dir: Any, folder: Path, profiles: dict) -> dict:
    home = _home(relay_dir)
    doc, state = _read_doc(folder)
    view = {"id": folder.name, "name": doc["name"], "folder": str(folder),
            "state": "ok" if state in ("ok", "missing") else "needs_repair",
            "json": state, "problem": "", "usual": dict(doc["usual"]), "parts": {},
            "used_by": sorted(k for k, v in profiles.items() if v == folder.name)}
    kept = _places.kept_record(relay_dir, folder.name)
    view["kept_with"] = kept["project"] if kept else ""
    if state == "torn":
        view["problem"] = torn_words(doc["name"])
    elif state == "huge":
        view["problem"] = huge_words(doc["name"])
    for part in PARTS:
        rec = doc["parts"][part]
        entry = {"on": rec["on"]}
        if part != "personality":
            target, pstate, owner = part_target(home, folder, doc, part)
            entry.update(source=rec.get("source", "own"), path=str(target), state=pstate,
                         owner=owner, notice="")
            for key in ("with", "of"):
                if key in rec:
                    entry[key] = rec[key]
            if pstate == "source_gone":
                entry["notice"] = source_gone_words(gone_name(home, owner))
            elif pstate == "outside":
                entry["notice"] = outside_words(part)
            elif entry["source"] == "shared":
                entry["notice"] = f"Shared with {_display(home, owner)} -- edits show for both"
        view["parts"][part] = entry
    return view


def _display(home: Path, pid: str) -> str:
    return _read_doc(home / PERSONAS / pid)[0]["name"]


def gone_name(home: Path, pid: str) -> str:
    """The display name of a persona that is gone: read from its newest trash folder
    (read only), else its id."""
    try:
        held = sorted(p for p in (home / PERSONAS / TRASH).iterdir()
                      if _TRASH_NAME.fullmatch(p.name) and p.name.split("-", 1)[1] == pid)
    except OSError:
        held = []
    return _read_doc(held[-1])[0]["name"] if held else pid


def write_refusal(home: Path, folder: Path, doc: dict, part: str) -> str | None:
    """The words refusing a write to *part* of the persona in *folder*, or None. A part
    shared with a deleted persona is never written (that would make a folder under the
    deleted one's id and shadow its Undo); a persona whose folder is gone neither."""
    if not folder.is_dir():
        return missing_persona_words(folder.name)
    _target, state, owner = part_target(home, folder, doc, part)
    if state == "source_gone":
        return gone_write_words(gone_name(home, owner), doc["name"], part)
    return None


def lost_bindings(relay_dir: Any) -> list[dict]:
    """Profiles bound to a persona the home does not have (a moved home, fix1 F4)."""
    home = _home(relay_dir)
    out = []
    for key, pid in sorted(_places.read_settings(relay_dir)["profiles"].items()):
        if valid_id(pid) and not persona_folder(relay_dir, pid).is_dir():
            out.append({"agent_id": key, "persona": pid, "words": lost_binding_words(pid, str(home))})
    return out


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def _folders(home: Path) -> list[Path]:
    try:
        return sorted((p for p in (home / PERSONAS).iterdir()
                       if p.is_dir() and valid_id(p.name)), key=lambda p: p.name)
    except OSError:
        return []


def list_personas(relay_dir: Any) -> list[dict]:
    """Every persona, read fresh from disk (an outside edit shows on the next read)."""
    settings = _places.read_settings(relay_dir)
    kept = settings.get("kept", {})
    found = {f.name: f for f in _folders(_home(relay_dir)) if f.name not in kept}
    for pid, rec in kept.items():   # a kept one is listed from its project (the home's is not)
        folder = _places.kept_folder(rec["project"], pid)
        if folder.is_dir():
            found[pid] = folder
    return [_view(relay_dir, found[k], settings["profiles"]) for k in sorted(found)]


def get_persona(relay_dir: Any, pid: Any) -> dict:
    folder = _existing(relay_dir, pid)
    return _view(relay_dir, folder, _places.read_settings(relay_dir)["profiles"])


# ---------------------------------------------------------------------------
# Create, duplicate, rename, delete
# ---------------------------------------------------------------------------

def _taken(home: Path) -> tuple[set[str], set[str]]:
    folders = _folders(home)
    return ({_read_doc(f)[0]["name"].casefold() for f in folders}, {f.name for f in folders})


def free_name(home: Path, name: str, *, start: int = 1, word: str = "") -> str:
    names, slugs = _taken(home)
    base = name if word else _base_name(name)
    n = start
    while True:
        candidate = numbered(base, n, word=word)
        if candidate.casefold() not in names and slug_for(candidate) not in slugs:
            return candidate
        n += 1


def _claim_name(home: Path, name: Any) -> tuple[str, str]:
    """(display name, folder id) for a new persona; refuses a taken one with a suggestion."""
    name = check_name(name)
    names, slugs = _taken(home)
    if name.casefold() in names or slug_for(name) in slugs:
        raise PersonaRefused(name_taken(free_name(home, name, start=2)))
    return name, slug_for(name)


def create_persona(relay_dir: Any, name: Any, copy_from: Any = None) -> dict:
    """A new persona: blank, or Copy from *copy_from* -- its soul and dreams copied in
    as this one's own, its usual setup as a starting point, its diary not (a diary is
    the original's own history)."""
    home = _places.ensure_home(relay_dir)
    source = _existing(relay_dir, copy_from) if copy_from is not None else None
    name, slug = _claim_name(home, name)
    if _places.kept_record(relay_dir, slug) is not None:   # a kept persona holds the id
        raise PersonaRefused(name_taken(free_name(home, name, start=2)))
    folder = home / PERSONAS / slug
    doc = _default_doc(name)
    texts: dict[str, str] = {}
    if source is not None:
        sdoc, sstate = _read_doc(source)
        if sstate in ("torn", "huge"):
            raise PersonaRefused((torn_words if sstate == "torn" else huge_words)(sdoc["name"]))
        doc["usual"] = dict(sdoc["usual"])
        for part in ("soul", "dreams"):
            target = part_target(home, source, sdoc, part)[0]
            texts[part] = _read_text(target)
            doc["parts"][part].update(source="copy", of=source.name)
    try:
        folder.mkdir(parents=True)
        (folder / PART_FILES["diary"]).mkdir()
        for part, text in texts.items():
            _mstore.atomic_write_text(folder / PART_FILES[part], text)
        _write_doc(folder, doc)
    except FileExistsError:
        raise PersonaRefused(name_taken(free_name(home, name, start=2))) from None
    except (OSError, PersonaRefused):
        shutil.rmtree(folder, ignore_errors=True)
        raise PersonaRefused(WRITE_FAILED) from None
    return get_persona(relay_dir, slug)


def duplicate_persona(relay_dir: Any, pid: Any, name: Any = None) -> dict:
    """Copy from, named ``<name> (2)`` (the first free number) unless *name* is given."""
    folder = _existing(relay_dir, pid)
    if name is None:
        name = free_name(_home(relay_dir), _read_doc(folder)[0]["name"], start=2)
    return create_persona(relay_dir, name, copy_from=pid)


def _read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def rename_persona(relay_dir: Any, pid: Any, name: Any) -> dict:
    """New display name and folder id; the profiles that use it and the personas that
    share from it follow, so the next read anywhere finds it."""
    refuse_if_kept(relay_dir, pid, "rename")
    folder = _existing(relay_dir, pid)
    home = _home(relay_dir)
    name = check_name(name)
    doc, state = _read_doc(folder)
    if state in ("torn", "huge"):
        raise PersonaRefused((torn_words if state == "torn" else huge_words)(pid))
    new_slug = slug_for(name)
    names, slugs = _taken(home)
    if ((name.casefold() in names - {doc["name"].casefold()}) or (new_slug in slugs - {pid})
            or (new_slug != pid and _places.kept_record(relay_dir, new_slug) is not None)):
        raise PersonaRefused(name_taken(free_name(home, name, start=2)))
    target = home / PERSONAS / new_slug
    if new_slug != pid:
        try:
            _mstore.replace_with_retry(folder, target)
        except OSError:
            raise PersonaRefused(RENAME_FAILED) from None
    try:
        _change_doc(target, lambda d: d.__setitem__("name", name))
    except PersonaRefused:
        if new_slug != pid:
            _mstore.replace_with_retry(target, folder)
        raise
    if new_slug != pid:
        _repoint(relay_dir, home, pid, new_slug)
    return get_persona(relay_dir, new_slug)


def _repoint(relay_dir: Any, home: Path, old: str, new: str) -> None:
    """After a rename: profile bindings and other personas' shared parts follow."""
    def change(data: dict) -> None:
        for key, value in list(data["profiles"].items()):
            if value == old:
                data["profiles"][key] = new
    _places.update_settings(relay_dir, change)
    for other in _folders(home):
        doc, state = _read_doc(other)
        if state != "ok":
            continue
        touched = [p for p in ("soul", "dreams", "diary")
                   if doc["parts"][p].get("source") == "shared" and doc["parts"][p].get("with") == old]
        if not touched:
            continue

        def fix(d: dict, parts=tuple(touched)) -> None:
            for p in parts:
                d["parts"][p]["with"] = new
                d["parts"][p]["path"] = f"{PERSONAS}/{new}/{PART_FILES[p]}"
        try:
            _change_doc(other, fix)
        except PersonaRefused:
            _log.warning("persona: could not repoint %s after a rename", other.name)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def delete_persona(relay_dir: Any, pid: Any) -> dict:
    """Move the folder to ``personas/.trash/`` and stop every profile using it; returns
    the Undo token. Nothing is erased."""
    refuse_if_kept(relay_dir, pid, "delete")
    folder = _existing(relay_dir, pid)
    trash = folder.parent / TRASH
    bin_name = f"{_stamp()}-{pid}"
    bound = [k for k, v in _places.read_settings(relay_dir)["profiles"].items() if v == pid]
    try:
        trash.mkdir(exist_ok=True)
        _mstore.replace_with_retry(folder, trash / bin_name)
    except OSError:
        raise PersonaRefused(DELETE_FAILED) from None
    try:
        _mstore.atomic_write_text(trash / bin_name / ".deleted.json",
                                  json.dumps({"id": pid, "profiles": bound}))
    except OSError:
        _log.warning("persona: could not note the bindings of %s", pid)

    def change(data: dict) -> None:
        for key in bound:
            data["profiles"].pop(key, None)
    _places.update_settings(relay_dir, change)
    return {"kind": "delete", "trash": bin_name}


def undo_delete(relay_dir: Any, bin_name: Any) -> dict:
    """Put a deleted persona back (under ``<name> (2)`` if its name was taken since)
    and give the profiles that used it back to it, where they have not picked another."""
    if not isinstance(bin_name, str) or not _TRASH_NAME.fullmatch(bin_name):
        raise PersonaRefused(UNDO_GONE)
    home = _home(relay_dir)
    held = home / PERSONAS / TRASH / bin_name
    if not held.is_dir():
        raise PersonaRefused(UNDO_GONE)
    note = held / ".deleted.json"
    try:
        info = json.loads(note.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    pid = bin_name.split("-", 1)[1]
    doc, state = _read_doc(held)
    ghost = home / PERSONAS / pid
    try:   # an EMPTY folder under its id (left by an older build) never shadows it
        if ghost.is_dir() and not ghost.is_symlink() and not any(ghost.iterdir()):
            ghost.rmdir()
    except OSError:
        pass
    slug, rename_to = pid, None
    if ((home / PERSONAS / pid).exists() or doc["name"].casefold() in _taken(home)[0]
            or _places.kept_record(relay_dir, pid) is not None):   # b2 cont: a kept one holds the id
        rename_to = free_name(home, doc["name"], start=2)
        slug = slug_for(rename_to)
    try:
        _mstore.replace_with_retry(held, home / PERSONAS / slug)
    except OSError:
        raise PersonaRefused(DELETE_FAILED) from None
    try:
        (home / PERSONAS / slug / ".deleted.json").unlink()
    except OSError:
        pass
    if rename_to and state == "ok":
        _change_doc(home / PERSONAS / slug, lambda d: d.__setitem__("name", rename_to))
    profiles = info.get("profiles") if isinstance(info, dict) else None

    def change(data: dict) -> None:
        for key in profiles if isinstance(profiles, list) else []:
            if isinstance(key, str) and key not in data["profiles"]:
                data["profiles"][key] = slug
    _places.update_settings(relay_dir, change)
    return get_persona(relay_dir, slug)
