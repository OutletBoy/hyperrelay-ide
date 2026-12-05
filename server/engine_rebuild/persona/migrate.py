"""
persona part b1 -- the move of today's files into the persona home
==================================================================
On first run (server start, background_services ``persona_move``; or the
``/api/persona/move`` route):

* each profile's soul and dreams (``<relay_dir>/makeup/<folder>/soul.md|dreams.md``) go
  to a persona folder named after the profile, which the profile then uses;
* every personality in ``<relay_dir>/personalities.json`` becomes
  ``personalities/<id>.md``;
* every role in ``<relay_dir>/roles.json`` (but the IDE's own "no role" and raw mode)
  becomes ``roles/<id>.md``; one named like a built-in role is kept as
  "<name> (mine)".

Nothing is lost:

1. Before anything moves, every old file is copied whole to ``<home>/backup-<date>/``.
2. The old store is never written, moved or deleted (it stays as the backup of record;
   a reader during the move sees it whole).
3. Every step is recorded in ``<relay_dir>/persona/migration.json`` before it is
   taken; the new files are made from the backup copies, so a run stopped part way
   finishes on the next start with the same result, never half.
4. Undo moves what the move made into ``<home>/.trash/undo-move-<stamp>/`` and gives
   every profile its old place back; the old store, untouched, is in force again.
   Only the persona folders the move made (recorded with their file id) are moved,
   and roles moved to personalities afterwards go too (fix1 F5, F8).
5. A second start does not move twice; after Undo nothing moves again unless asked.
6. A resumed move never binds or writes a persona the person made meanwhile (it
   takes "<name> (2)" and says so); a torn journal resumes from the files present
   (fix1 F5, F6).
7. ``plan`` is the dry run: everything the move would do, writing nothing (fix1 F1).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from server.agent_manager import LOCKED_ROLES
from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.store import PERSONALITIES_FILE, doc_folder_name, valid_id
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona import role_catalogue as _cat
from server.engine_rebuild.persona.library import (
    forget_roles_moved, old_role_md, old_role_name, render_md, roles_moved,
)
from server.engine_rebuild.persona.places import PERSONALITIES, PERSONAS, ROLES, TRASH, PersonaRefused
from server.engine_rebuild.persona.store import PART_FILES, _default_doc, numbered, slug_for
from server.engine_rebuild.persona.store import _taken as _store_taken

_log = logging.getLogger(__name__)

JOURNAL_FILE = "migration.json"
ROLES_FILE = "roles.json"
MAX_SOURCE_BYTES = 8 * 1024 * 1024
_RUN_LOCK = threading.Lock()
_after_item = None   # the tests stand a stop (or a reader) in here, between two steps

NOTHING_WORDS = "Nothing to move -- there were no souls, dreams, personalities or roles yet."
STOPPED_WORDS = "The move stopped part way; it finishes the next time HyperRelay starts."
NOT_DONE_WORDS = "There is no finished move to undo."
MOVING_WORDS = "The move is running now; look again when it has finished."
ALREADY_MOVED_WORDS = "Already moved -- your files are in your personas folder."


def moved_words(count: int, home: str, backup: str) -> str:
    files = "1 file" if count == 1 else f"{count} files"
    return f"Moved {files} to {home}. A backup is in {backup}."


def would_move_words(count: int, home: str, backup: str) -> str:
    files = "1 file" if count == 1 else f"{count} files"
    return f"Would move {files} to {home}; backup {backup}"


def renamed_words(old: str, new: str) -> str:
    return f"{old} was taken by a persona you made, so the moved one is {new}."


def undone_words(trash: str) -> str:
    return ("Everything is back where it was. The moved copies are kept in "
            f"{trash}, in case you want them.")


# ---------------------------------------------------------------------------
# The journal
# ---------------------------------------------------------------------------

def _journal_path(relay_dir: str) -> Path:
    return Path(relay_dir) / _places.SETTINGS_DIR / JOURNAL_FILE


def status(relay_dir: Any) -> dict:
    """The journal, or ``{"state": "not_started"}``. A torn journal reads as running:
    the next run re-plans from the old store, which is never changed (nothing lost).
    A done or stopped journal whose home is not today's persona home (persona-movefix:
    a test server's record naming its throwaway home, or a home the person changed) is
    ``{"state": "other_home"}`` -- never this home's notice or Undo; the next run
    re-moves into today's home in adopt mode. An Undo holds in any home."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return {"state": "not_started"}
    try:
        data = json.loads(_journal_path(relay_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"state": "not_started"}
    except (OSError, ValueError):
        return {"state": "torn"}
    if not (isinstance(data, dict) and isinstance(data.get("state"), str)):
        return {"state": "torn"}
    if data["state"] in ("done", "running") and not _this_home(relay_dir, data.get("home")):
        return {"state": "other_home", "at": data.get("at")}
    return data


def _this_home(relay_dir: str, was: Any) -> bool:
    """True when the journal's *was* home is today's persona home. A journal naming no
    home (nothing was moved, or a version 1 one) and a home that cannot be read stay as
    they were (today's rule)."""
    if not isinstance(was, str) or not was:
        return True
    try:
        now = str(_places.home(relay_dir))
        if os.path.normcase(os.path.abspath(was)) == os.path.normcase(os.path.abspath(now)):
            return True
        return os.path.isdir(was) and os.path.isdir(now) and os.path.samefile(was, now)
    except (OSError, ValueError, TypeError):
        return True


def _save(relay_dir: str, journal: dict) -> None:
    _mstore.atomic_write_text(_journal_path(relay_dir),
                              json.dumps(journal, indent=1, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# What there is to move
# ---------------------------------------------------------------------------

def _sources(relay_dir: str) -> list[str]:
    """The old files, as paths relative to the relay folder."""
    relay = Path(relay_dir)
    found: list[str] = []
    makeup = relay / "makeup"
    try:
        folders = sorted(p for p in makeup.iterdir() if p.is_dir())
    except OSError:
        folders = []
    for folder in folders:
        for kind in ("soul", "dreams"):
            if (folder / f"{kind}.md").is_file():
                found.append(f"makeup/{folder.name}/{kind}.md")
    for name in (PERSONALITIES_FILE, ROLES_FILE):
        if (relay / name).is_file():
            found.append(name)
    for pf in _role_prompt_files(_load_json(relay / ROLES_FILE)):
        if (relay / "prompts" / pf).is_file() and _places.is_inside(relay / "prompts", relay / "prompts" / pf):
            found.append(f"prompts/{pf}")
    return found


def _load_json(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_SOURCE_BYTES:
            return None
        return json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None


def _role_prompt_files(roles: Any) -> list[str]:
    out = []
    for role in (roles.values() if isinstance(roles, dict) else []):
        pf = role.get("prompt_file") if isinstance(role, dict) else None
        if isinstance(pf, str) and pf and os.path.basename(pf) == pf and pf not in (".", ".."):
            out.append(pf)
    return sorted(set(out))


def _free_backup(home: Path, today: date) -> str:
    base = f"backup-{today.isoformat()}"
    name, n = base, 1
    while (home / name).exists():
        n += 1
        name = f"{base}-{n}"
    return name


# ---------------------------------------------------------------------------
# The plan, made from the backup copies
# ---------------------------------------------------------------------------

def _plan(home: Path, backup: Path, profiles: dict, *, adopt: bool = False,
          bound: dict | None = None, held: Any = ()) -> tuple[list[dict], list[str]]:
    """(items, skipped). Each item: {what, dst (relative to home), and its source}.
    *backup* is the backup copy (the move) or the relay folder itself (the dry run).
    *adopt* (a torn journal, fix1 F6; a journal for another home, persona-movefix): a
    persona folder or library file that already holds exactly what this item would
    write is this move's, finished before -- reused, never duplicated as "(2)". And a
    profile that already uses a persona in this home (*bound*, the settings' profiles)
    written since is already moved: it keeps that persona, nothing made beside it."""
    items: list[dict] = []
    skipped: list[str] = []
    names: set[str] = set()
    taken_slugs = {p.name for p in (home / PERSONAS).iterdir()} if (home / PERSONAS).is_dir() else set()
    by_key = {doc_folder_name(aid): name for aid, name in profiles.items() if doc_folder_name(aid)}
    makeup = backup / "makeup"
    folders = sorted(p for p in makeup.iterdir() if p.is_dir()) if makeup.is_dir() else []
    for folder in folders:
        kinds = [k for k in ("soul", "dreams") if (folder / f"{k}.md").is_file()]
        if not kinds:
            continue
        uses = (bound or {}).get(folder.name) if adopt else None
        if (isinstance(uses, str) and uses not in ("", ".", "..") and os.path.basename(uses) == uses
                and "/" not in uses and (home / PERSONAS / uses).is_dir()
                and not _holds(home / PERSONAS / uses, folder)):
            continue
        raw = by_key.get(folder.name)
        name = " ".join(raw.split())[:120] if isinstance(raw, str) and raw.strip() else folder.name
        name = "".join(ch for ch in name if ch not in '/\\:*?"<>|' and ch >= " ").replace("..", ".") or folder.name
        n = 1
        while numbered(name, n).casefold() in names or (
                slug_for(numbered(name, n)) in taken_slugs
                and not (adopt and _holds(home / PERSONAS / slug_for(numbered(name, n)), folder))):
            n += 1
        name = numbered(name, n)
        slug = slug_for(name)
        names.add(name.casefold())
        taken_slugs.add(slug)
        item = {"what": "persona", "id": slug, "name": name, "profile": folder.name,
                "dst": f"{PERSONAS}/{slug}/persona.json"}
        if adopt and (home / PERSONAS / slug).is_dir():
            item["adopted"] = True
        items.append(item)
        for kind in kinds:
            items.append({"what": kind, "src": f"makeup/{folder.name}/{kind}.md",
                          "dst": f"{PERSONAS}/{slug}/{PART_FILES[kind]}"})
    items += _plan_library(home, backup, skipped, adopt, held)
    return items, skipped


def _holds(persona: Path, old: Path) -> bool:
    """True when the persona folder holds nothing but what the move makes from *old*
    (each soul or dreams file it has equals the old one), so it is this move's."""
    if not persona.is_dir():
        return False
    for kind in ("soul", "dreams"):
        new = persona / PART_FILES[kind]
        if new.exists() and (not (old / f"{kind}.md").is_file()
                             or _text(new) != _text(old / f"{kind}.md")):
            return False
    return True


def _text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def _free_file(home: Path, sub: str, stem: str, planned: set[str], same=None) -> str:
    """A file name under *sub* no file and no other item has; with *same*, an existing
    file for which ``same(path)`` holds is this move's and is reused."""
    candidate, n = stem, 1
    while candidate in planned or ((home / sub / f"{candidate}.md").exists()
                                   and not (same and same(home / sub / f"{candidate}.md"))):
        n += 1
        candidate = f"{stem[:60]}-{n}"
    planned.add(candidate)
    return f"{sub}/{candidate}.md"


def _plan_library(home: Path, backup: Path, skipped: list[str], adopt: bool = False,
                  held: Any = ()) -> list[dict]:
    items: list[dict] = []

    def same(item):
        return (lambda path: _text(path) in _renders(item, backup)) if adopt else None
    if (backup / PERSONALITIES_FILE).is_file():
        data = _load_json(backup / PERSONALITIES_FILE)
        entries = data.get("personalities") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            skipped.append(f"{PERSONALITIES_FILE} could not be read; it is kept as it was and in the backup")
            entries = []
        planned: set[str] = set()
        for i, entry in enumerate(entries, 1):
            if not isinstance(entry, dict) or not valid_id(entry.get("id")):
                skipped.append(f"personality {i} in {PERSONALITIES_FILE} could not be read; kept as it was")
                continue
            if any(i2.get("id") == entry["id"] for i2 in items):
                continue   # the library reads the first of two with one id; so does the move
            item = {"what": "personality", "id": entry["id"]}
            item["dst"] = _free_file(home, PERSONALITIES, entry["id"], planned, same(item))
            items.append(item)
    if (backup / ROLES_FILE).is_file():
        roles = _load_json(backup / ROLES_FILE)
        if not isinstance(roles, dict):
            skipped.append(f"{ROLES_FILE} could not be read; it is kept as it was and in the backup")
            roles = {}
        planned = set()
        for rid, role in roles.items():
            if rid in LOCKED_ROLES or rid in held:   # fix2: one brought in on its own stays its own
                continue
            if not isinstance(role, dict) or not valid_id(rid):
                skipped.append(f"the role {str(rid)[:64]!r} could not be read; kept as it was")
                continue
            name, stem = old_role_name(rid, role)
            item = {"what": "role", "id": rid, "name": name}
            item["dst"] = _free_file(home, ROLES, stem, planned, same(item))
            items.append(item)
    return items


def _render(item: dict, backup: Path) -> str:
    what = item["what"]
    if what in ("soul", "dreams"):
        return (backup / item["src"]).read_bytes().decode("utf-8", errors="replace")
    if what == "persona":
        return json.dumps(_default_doc(item["name"]), indent=2, ensure_ascii=False) + "\n"
    if what == "personality":
        data = _load_json(backup / PERSONALITIES_FILE)
        entry = next(e for e in data["personalities"] if isinstance(e, dict) and e.get("id") == item["id"])
        meta = {"name": entry.get("name") if isinstance(entry.get("name"), str) else item["id"],
                "description": entry.get("description") if isinstance(entry.get("description"), str) else ""}
        if entry.get("enabled") is False:
            meta["enabled"] = "false"
        if entry.get("locked") is True:
            meta["locked"] = "true"
        return render_md(meta, entry.get("text") if isinstance(entry.get("text"), str) else "")
    return _renders(item, backup)[0]


def _renders(item: dict, backup: Path) -> tuple:
    """What the item's file holds when it is this move's: its rendering; a role's (fix2:
    with its icon, colour and Off lines) also as the move wrote it before (no such line)."""
    if item["what"] != "role":
        return (_render(item, backup),)
    role = _load_json(backup / ROLES_FILE)[item["id"]]
    return tuple(old_role_md(role, item["name"], backup, bare=bare) for bare in (False, True))


# ---------------------------------------------------------------------------
# Run, resume, undo
# ---------------------------------------------------------------------------

def run(relay_dir: Any, profiles: Any = None, *, again: bool = False,
        today: date | None = None) -> dict:
    """Move today's files (or finish a move that stopped part way). Returns the journal;
    its ``words`` are the sentence the person reads. Never raises for a stop part way:
    the journal says ``running`` and the next start finishes it. A torn journal (fix1
    F6) is kept aside and the move resumes from the files present, never twice."""
    if not isinstance(relay_dir, str) or not relay_dir:
        raise PersonaRefused(_mstore.NO_RELAY_REFUSAL)
    profiles = profiles if isinstance(profiles, dict) else {}
    with _RUN_LOCK:
        journal = status(relay_dir)
        if journal["state"] == "done":
            _bring(relay_dir, journal)   # persona c2b: roles made in the old screen since
            return journal
        if journal["state"] == "undone" and not again:
            return journal
        if journal["state"] not in ("running",):
            adopt = journal["state"] in ("torn", "other_home")
            if adopt:
                _keep_aside(relay_dir, "other-home" if journal["state"] == "other_home" else "torn")
            journal = _start(relay_dir, profiles, today or date.today(), adopt=adopt)
            if journal["state"] == "done":
                return journal
        try:
            return _finish(relay_dir, journal)
        except Exception:
            _log.warning("persona: the move stopped part way", exc_info=True)
            return dict(status(relay_dir), words=STOPPED_WORDS)


def _keep_aside(relay_dir: str, why: str) -> None:
    """The torn journal, or one for another home, kept beside the new one (nothing lost)."""
    path = _journal_path(relay_dir)
    try:
        _mstore.replace_with_retry(path, path.with_name(
            f"{JOURNAL_FILE}.{why}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}"))
    except OSError:
        _log.warning("persona: the %s move journal could not be kept aside", why, exc_info=True)


def _start(relay_dir: str, profiles: dict, today: date, *, adopt: bool = False) -> dict:
    sources = _sources(relay_dir)
    if not sources:
        journal = {"version": 1, "state": "done", "moved": 0, "words": NOTHING_WORDS,
                   "at": _now(), "items": [], "skipped": []}
        _save(relay_dir, journal)
        return journal
    home = _places.ensure_home(relay_dir)
    journal = {"version": 2, "state": "running", "stage": "backup", "at": _now(),
               "home": str(home), "backup": _free_backup(home, today), "sources": sources,
               "profiles": {k: v for k, v in profiles.items() if isinstance(k, str) and isinstance(v, str)},
               "items": [], "done": [], "skipped": [], "bound": {}, "made": [], "renamed": [],
               "adopt": adopt}
    _save(relay_dir, journal)
    return journal


def _finish(relay_dir: str, journal: dict) -> dict:
    home = Path(journal["home"])
    backup = home / journal["backup"]
    relay = Path(relay_dir)
    if journal.get("stage") == "backup":   # redone whole after a stop: copies of an unchanged store
        for rel in journal["sources"]:
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(relay / rel, backup / rel)
        adopt = journal.get("adopt") is True
        journal["items"], journal["skipped"] = _plan(
            home, backup, journal.get("profiles", {}), adopt=adopt,
            bound=_places.read_settings(relay_dir)["profiles"] if adopt else None, held=_cat.brought(relay_dir))
        journal["stage"] = "move"
        _save(relay_dir, journal)
    done = set(journal.get("done", []))
    journal.setdefault("made", [])
    journal.setdefault("renamed", [])
    for item in journal["items"]:
        if item["dst"] in done:
            continue
        if item["what"] == "persona":
            _claim(relay_dir, home, journal, item)
        elif item["what"] in ("personality", "role"):
            _free_of_persons_own(relay_dir, home, backup, journal, item)
        dst = home / item["dst"]
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            if item["what"] == "persona":
                (dst.parent / PART_FILES["diary"]).mkdir(exist_ok=True)
            _mstore.atomic_write_text(dst, _render(item, backup))
        done.add(item["dst"])
        journal["done"] = sorted(done)
        _save(relay_dir, journal)
        if _after_item is not None:
            _after_item(item)
    _bind(relay_dir, journal)
    count = sum(1 for i in journal["items"] if i["what"] != "persona")
    words = moved_words(count, str(home), journal["backup"])
    for r in journal["renamed"]:
        words += " " + renamed_words(r["from"], r["to"])
    journal.update(state="done", stage="done", moved=count, words=words)
    _save(relay_dir, journal)
    return journal


def bring_new_roles(relay_dir: Any) -> list[dict]:
    """persona c2b: a role made in the old Settings screen after the move (an id in
    roles.json the finished move never saw) is brought into ``roles/`` in adopt mode -- a
    file already holding exactly its words is reused, the person's own file at that name
    is never written over -- and recorded in the journal, so it is never brought twice and
    Undo trashes it with the rest. Before the move and after its Undo: nothing."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return []
    with _RUN_LOCK:
        journal = status(relay_dir)
        return _bring(relay_dir, journal) if journal["state"] == "done" else []


def _bring(relay_dir: str, journal: dict) -> list[dict]:
    try:
        roles = _load_json(Path(relay_dir) / ROLES_FILE)
        seen = set(_cat.brought(relay_dir))   # fix2: a role brought in on its own is never brought twice
        seen |= {i.get("id") for i in journal.get("items") or [] if i.get("what") == "role"}
        if not isinstance(roles, dict) or not [r for r in roles if r not in seen | LOCKED_ROLES]:
            return []
        home = Path(journal.get("home") or _places.ensure_home(relay_dir))
        planned = [i for i in _plan_library(home, Path(relay_dir), [], adopt=True)
                   if i["what"] == "role" and i["id"] not in seen]
        for item in planned:
            dst = home / item["dst"]
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                _mstore.atomic_write_text(dst, _render(item, Path(relay_dir)))
            journal["items"] = list(journal.get("items") or []) + [dict(item, brought=_now())]
            journal["done"] = sorted(set(journal.get("done") or []) | {item["dst"]})
            journal["home"] = str(home)
            _save(relay_dir, journal)
        return planned
    except Exception:
        _log.warning("persona: the roles made since the move could not be brought in",
                     exc_info=True)
        return []


def _ino(path: Path) -> int:
    try:
        return os.stat(path).st_ino
    except OSError:
        return 0


def _claim(relay_dir: str, home: Path, journal: dict, item: dict) -> None:
    """Make the persona's folder this move's own (fix1 F5). A folder there that the move
    did not make -- a persona the person made while the move was stopped -- is never
    bound or written: the move's persona takes the next free "<name> (2)" and says so.
    A folder the move made (recorded) or an empty one (made, then stopped before the
    record) is the move's. Recorded with its file id so Undo trashes only its own."""
    made_ids = {m["id"] for m in journal["made"]}
    if item["id"] in made_ids:
        return
    folder = home / PERSONAS / item["id"]
    if folder.exists() and not item.get("adopted") and not _empty_folder(folder):
        _rename_item(home, journal, item)
        folder = home / PERSONAS / item["id"]
    folder.mkdir(parents=True, exist_ok=True)
    journal["made"].append({"id": item["id"], "ino": _ino(folder)})
    _save(relay_dir, journal)


def _empty_folder(folder: Path) -> bool:
    try:
        return all(p.name == PART_FILES["diary"] and p.is_dir() and not any(p.iterdir())
                   for p in folder.iterdir())
    except OSError:
        return False


def _rename_item(home: Path, journal: dict, item: dict) -> None:
    old_id, old_name = item["id"], item["name"]
    planned = {i["id"] for i in journal["items"] if i["what"] == "persona"}
    names = {i["name"].casefold() for i in journal["items"] if i["what"] == "persona"}
    taken_names, taken_slugs = _store_taken(home)
    n = 2
    while True:
        name = numbered(old_name, n)
        slug = slug_for(name)
        if (slug not in planned and slug not in taken_slugs and name.casefold() not in names
                and name.casefold() not in taken_names and not (home / PERSONAS / slug).exists()):
            break
        n += 1
    item.update(id=slug, name=name, dst=f"{PERSONAS}/{slug}/persona.json")
    prefix = f"{PERSONAS}/{old_id}/"
    for other in journal["items"]:
        if other["what"] in ("soul", "dreams") and other["dst"].startswith(prefix):
            other["dst"] = f"{PERSONAS}/{slug}/" + other["dst"][len(prefix):]
    journal["renamed"].append({"from": old_name, "to": name})


def _free_of_persons_own(relay_dir: str, home: Path, backup: Path, journal: dict, item: dict) -> None:
    """A library file the person made at this item's name while the move was stopped is
    never overwritten or claimed: the item takes the next free name."""
    dst = home / item["dst"]
    if not dst.exists() or _text(dst) in _renders(item, backup):
        return
    sub = PERSONALITIES if item["what"] == "personality" else ROLES
    planned = {Path(i["dst"]).stem for i in journal["items"]
               if i is not item and i["dst"].startswith(f"{sub}/")}
    item["dst"] = _free_file(home, sub, Path(item["dst"]).stem, planned)
    _save(relay_dir, journal)


def _bind(relay_dir: str, journal: dict) -> None:
    """Each migrated profile uses its new persona, unless it already uses one. After a
    torn journal, a profile already using an adopted persona is recorded as bound by
    the move, so Undo still gives it its old place."""
    wanted = {i["profile"]: i["id"] for i in journal["items"] if i["what"] == "persona"}
    adopted = {i["profile"] for i in journal["items"] if i.get("adopted")}
    bound: dict = {}

    def change(data: dict) -> None:
        for key, pid in wanted.items():
            if key not in data["profiles"]:
                data["profiles"][key] = pid
                bound[key] = pid
            elif key in adopted and data["profiles"][key] == pid:
                bound[key] = pid
    _places.update_settings(relay_dir, change)
    journal["bound"] = {**journal.get("bound", {}), **bound}


def undo(relay_dir: Any) -> dict:
    """Put everything back: what the move made goes to the trash (kept), the profiles
    it pointed at a persona use their old place again. Only the persona folders the
    move made are trashed (fix1 F5), and roles the person then moved to personalities
    go too (fix1 F8)."""
    if not isinstance(relay_dir, str) or not relay_dir:
        raise PersonaRefused(_mstore.NO_RELAY_REFUSAL)
    with _RUN_LOCK:
        journal = status(relay_dir)
        if journal["state"] != "done" or not journal.get("items"):
            raise PersonaRefused(NOT_DONE_WORDS)
        home = Path(journal["home"])
        trash = home / TRASH / f"undo-move-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}"
        if "made" in journal:
            for made in journal["made"]:
                folder = home / PERSONAS / made["id"]
                if folder.is_dir() and (not made.get("ino") or _ino(folder) == made["ino"]):
                    _aside(folder, trash / PERSONAS / made["id"])
        else:   # a journal from before fix1
            for pid in sorted({i["id"] for i in journal["items"] if i["what"] == "persona"}):
                _aside(home / PERSONAS / pid, trash / PERSONAS / pid)
        moved_roles = roles_moved(relay_dir)
        undone_roles = []
        for item in journal["items"]:
            if item["what"] in ("personality", "role"):
                _aside(home / item["dst"], trash / item["dst"])
            if item["what"] == "role":
                for entry in moved_roles:
                    if entry["from"] == Path(item["dst"]).stem:
                        dst = f"{PERSONALITIES}/{entry['to']}.md"
                        _aside(home / dst, trash / dst)
                        undone_roles.append(entry)
        forget_roles_moved(relay_dir, undone_roles)

        def change(data: dict) -> None:
            for key, pid in journal.get("bound", {}).items():
                if data["profiles"].get(key) == pid:
                    data["profiles"].pop(key)
        _places.update_settings(relay_dir, change)
        journal.update(state="undone", undone_at=_now(), trash=str(trash),
                       words=undone_words(str(trash)))
        _save(relay_dir, journal)
        return journal


def _aside(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    _mstore.replace_with_retry(src, dst)


# ---------------------------------------------------------------------------
# The dry run (fix1 F1): what the move would do, writing nothing
# ---------------------------------------------------------------------------

def plan(relay_dir: Any, profiles: Any = None, *, today: date | None = None) -> dict:
    """Every file the move would move and where to, each persona's name, the backup's
    name and anything it cannot read -- reading only: nothing is made or written, the
    persona home included. Refused while a move runs."""
    if not isinstance(relay_dir, str) or not relay_dir:
        raise PersonaRefused(_mstore.NO_RELAY_REFUSAL)
    profiles = profiles if isinstance(profiles, dict) else {}
    if not _RUN_LOCK.acquire(blocking=False):
        raise PersonaRefused(MOVING_WORDS)
    try:
        return _dry_run(relay_dir, profiles, today or date.today())
    finally:
        _RUN_LOCK.release()


def _dry_run(relay_dir: str, profiles: dict, today: date) -> dict:
    home = _places.home(relay_dir)
    out = {"state": "would_move", "home": str(home), "backup": "", "count": 0, "files": [],
           "personas": [], "unreadable": [], "words": ""}
    journal = status(relay_dir)
    if journal["state"] == "done":
        return dict(out, state="already_moved", words=ALREADY_MOVED_WORDS)
    if journal["state"] == "running":
        return dict(out, state="stopped", words=STOPPED_WORDS)
    if not _sources(relay_dir):
        return dict(out, state="nothing", words=NOTHING_WORDS)
    problem = _places.check_home(str(home), relay_dir)
    if problem:
        raise PersonaRefused(problem)
    adopt = journal["state"] in ("torn", "other_home")
    items, skipped = _plan(home, Path(relay_dir), profiles, adopt=adopt,
                           bound=_places.read_settings(relay_dir)["profiles"] if adopt else None,
                           held=_cat.brought(relay_dir))
    backup = _free_backup(home, today)
    files = [{"what": i["what"], "from": _source_rel(i), "to": str(home / i["dst"])}
             for i in items if i["what"] != "persona"]
    return dict(out, backup=backup, count=len(files), files=files, unreadable=skipped,
                personas=[{"profile": i["profile"], "name": i["name"], "id": i["id"]}
                          for i in items if i["what"] == "persona"],
                words=would_move_words(len(files), str(home), backup))


def _source_rel(item: dict) -> str:
    if item["what"] in ("soul", "dreams"):
        return item["src"]
    return PERSONALITIES_FILE if item["what"] == "personality" else ROLES_FILE


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# At server start
# ---------------------------------------------------------------------------

def profiles_from(manager: Any) -> dict:
    """{profile id: its name} from the agent manager (keys never read here)."""
    try:
        agents = manager.list_agents(redact_keys=True, include_disabled=True)
    except Exception:
        return {}
    return {a["id"]: a.get("name") or a["id"] for a in agents
            if isinstance(a, dict) and isinstance(a.get("id"), str)}

