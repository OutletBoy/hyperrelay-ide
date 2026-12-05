"""
persona part b1 -- a persona's parts: own / shared / copy, Make it its own, the usual
setup, Repair, the Dreams append, and the readers' follow
=====================================================================================
Split from store.py (the anti-monolith ceiling). The rules of persona.json, the part
paths and the confinement of a shared part live in store.py; this module changes
parts through them, never around them.

The readers follow: makeup/store.py asks ``persona_doc_path`` where a profile's soul
and dreams are, and makeup/diary.py asks ``persona_diary_folder`` for the diary's
default folder. Both answer None when the profile uses no persona (the old place
stays in force) and never raise.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.diary import append_text
from server.engine_rebuild.makeup.store import MAX_DOC_CHARS
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona.places import PERSONAS, PersonaRefused
from server.engine_rebuild.persona.store import (
    PART_FILES, PARTS, SOURCES, USUAL_KEYS, MAX_USUAL_CHARS, DREAMS_EMPTY, PART_UNKNOWN,
    SHARED_WITH_SELF, SOURCE_UNKNOWN, UNDO_GONE, WRITE_FAILED, _change_doc, _clean_doc,
    _existing, _home, _read_doc, _read_text, _stamp, get_persona, gone_name, gone_write_words,
    huge_words, missing_persona_words, part_target, persona_folder, source_gone_words, torn_words,
    write_refusal,
)

_log = logging.getLogger(__name__)

KEPT_NO_SHARE = ("A persona kept with a project shares no parts with another: its files go with the "
                 "project. Pick Copy of instead.")

# ---------------------------------------------------------------------------
# Parts: own / shared / copy, Make it its own, the usual setup
# ---------------------------------------------------------------------------

def set_part(relay_dir: Any, pid: Any, part: Any, source: Any, with_: Any = None,
             on: Any = None) -> dict:
    """Set one part's source (own, shared with *with_*, copy of *with_*) and switch."""
    if part not in PARTS:
        raise PersonaRefused(PART_UNKNOWN)
    folder = _existing(relay_dir, pid)
    home = _home(relay_dir)
    if on is not None and not isinstance(on, bool):
        raise PersonaRefused("The switch must be on (true) or off (false).")
    if part == "personality" or source is None:
        _change_doc(folder, lambda d: d["parts"][part].update(on=on) if on is not None else None)
        return get_persona(relay_dir, pid)
    if source not in SOURCES:
        raise PersonaRefused(SOURCE_UNKNOWN)
    if source == "copy":
        copy_part(relay_dir, pid, part, with_, on=on)
        return get_persona(relay_dir, pid)
    rec: dict = {"on": True, "source": source}
    if source == "shared":
        if with_ == pid:
            raise PersonaRefused(SHARED_WITH_SELF)
        other = _existing(relay_dir, with_)
        if _places.kept_record(relay_dir, pid) or _places.kept_record(relay_dir, with_):
            raise PersonaRefused(KEPT_NO_SHARE)   # b2 cont: a share would reach across folders
        target, owner = _source_of(home, other, part, pid)[:2]
        rel = Path(os.path.realpath(target)).relative_to(Path(os.path.realpath(home)))
        rec.update({"with": owner, "path": rel.as_posix()})

    def change(d: dict) -> None:
        keep_on = d["parts"][part].get("on", True)
        d["parts"][part] = dict(rec, on=keep_on if on is None else on)
    _change_doc(folder, change)
    return get_persona(relay_dir, pid)


def _source_of(home: Path, other: Path, part: str, pid: Any) -> tuple[Path, str, str]:
    """(the file a share or copy of *other*'s part reads, its owner's id, its owner's
    name); refuses a torn persona, a gone source and a share that leads back here."""
    odoc, ostate = _read_doc(other)
    if ostate in ("torn", "huge"):
        raise PersonaRefused((torn_words if ostate == "torn" else huge_words)(odoc["name"]))
    target, tstate, owner = part_target(home, other, odoc, part)
    if tstate != "ok" or owner == pid:
        raise PersonaRefused(SHARED_WITH_SELF if owner == pid else source_gone_words(gone_name(home, owner)))
    name = odoc["name"] if owner == other.name else _read_doc(home / PERSONAS / owner)[0]["name"]
    return target, owner, name


# ---------------------------------------------------------------------------
# Copy of / Make it its own: the persona's own files are kept first (fix1 F3)
# ---------------------------------------------------------------------------
# Before a copy touches SOUL.md, DREAMS.md or diary/, the persona's own are copied
# whole to ``<persona>/.kept/<stamp>/``; the Undo token names that stamp. A diary copy
# never overwrites a page: a page with the same date gets the incoming entries
# appended under its lock, each heading marked "(copied from <name>)". A copy that
# fails part way puts the kept files back. Undo moves what is there now aside (into the
# same kept folder, nothing erased), puts the kept files back and closes the stamp, so a
# second Undo is refused.

KEPT = ".kept"
_KEPT_STAMP = re.compile(r"^\d{8}T\d{12}Z$")
_HEADING = re.compile(r"^## (.*)$", re.MULTILINE)
_COPY_PARTS = ("soul", "dreams", "diary")


def copy_words(name: str, part: str, kept: bool) -> str:
    if not kept:
        return f"Copied {name}'s {part}. Undo"
    if part == "diary":
        return f"Copied {name}'s diary. Your own pages are kept -- Undo"
    verb = "are" if part == "dreams" else "is"
    return f"Copied {name}'s {part}. Your old {part} {verb} kept -- Undo"


def copy_part(relay_dir: Any, pid: Any, part: Any, of: Any, on: Any = None) -> dict:
    """Copy of <persona>: its *part* copied in as this persona's own. Returns the Undo
    token, with ``words`` to show."""
    if part not in _COPY_PARTS:
        raise PersonaRefused(PART_UNKNOWN)
    folder = _existing(relay_dir, pid)
    home = _home(relay_dir)
    if of == pid:
        raise PersonaRefused(SHARED_WITH_SELF)
    other = _existing(relay_dir, of)
    target, _owner, name = _source_of(home, other, part, pid)
    doc, state = _read_doc(folder)
    if state in ("torn", "huge"):
        raise PersonaRefused((torn_words if state == "torn" else huge_words)(doc["name"]))
    before = dict(doc["parts"][part])
    stamp, kept = _transfer(folder, target, part, name)

    def change(d: dict) -> None:
        keep_on = d["parts"][part].get("on", True)
        d["parts"][part] = {"on": keep_on if on is None else on, "source": "copy", "of": other.name}
    _commit(folder, part, stamp, change)
    return {"kind": "copy_part", "persona": pid, "part": part, "before": before, "kept": stamp,
            "words": copy_words(name, part, kept)}


def make_own(relay_dir: Any, pid: Any, part: Any) -> dict:
    """Turn a shared part into this persona's own copy. Its own files as they were are
    kept first, so Undo puts both back. Returns the Undo token."""
    if part not in _COPY_PARTS:
        raise PersonaRefused(PART_UNKNOWN)
    folder = _existing(relay_dir, pid)
    home = _home(relay_dir)
    doc, state = _read_doc(folder)
    if state in ("torn", "huge"):
        raise PersonaRefused((torn_words if state == "torn" else huge_words)(doc["name"]))
    before = dict(doc["parts"][part])
    target, tstate, owner = part_target(home, folder, doc, part)
    stamp = ""
    if tstate == "ok" and target != folder / PART_FILES[part]:
        stamp, _kept = _transfer(folder, target, part, _read_doc(home / PERSONAS / owner)[0]["name"])

    def change(d: dict) -> None:
        d["parts"][part] = {"on": before.get("on", True), "source": "own"}
    _commit(folder, part, stamp, change)
    return {"kind": "make_own", "persona": pid, "part": part, "before": before, "kept": stamp}


def _commit(folder: Path, part: str, stamp: str, change) -> None:
    """Record the part's new source; a failed record puts the kept files back."""
    try:
        _change_doc(folder, change)
    except PersonaRefused:
        if stamp:
            _put_back(folder, part, stamp, closed="-failed")
        raise


def _transfer(folder: Path, src: Path, part: str, from_name: str) -> tuple[str, bool]:
    """Keep the persona's own *part*, then copy *src* in. (stamp, whether anything of its
    own was kept). Any failure puts the kept files back and refuses."""
    own = folder / PART_FILES[part]
    stamp = _stamp()
    keep = folder / KEPT / stamp
    try:
        keep.mkdir(parents=True)
        if part == "diary":
            if own.is_dir():
                shutil.copytree(own, keep / own.name, symlinks=True)
        elif own.is_file():
            shutil.copy2(own, keep / own.name)
    except OSError:
        _log.warning("persona: could not keep %s before a copy", own, exc_info=True)
        shutil.rmtree(keep, ignore_errors=True)
        raise PersonaRefused(WRITE_FAILED) from None
    kept = (keep / own.name).exists() and (part != "diary" or any((keep / own.name).rglob("*.md")))
    try:
        if part == "diary":
            _copy_diary(src, own, from_name)
        else:
            _mstore.atomic_write_text(own, _read_text(src))
    except (OSError, _mstore.MakeupRefused, PersonaRefused):
        _log.warning("persona: copying %s into %s stopped; putting it back", src, own, exc_info=True)
        _put_back(folder, part, stamp, closed="-failed")
        raise PersonaRefused(WRITE_FAILED) from None
    return stamp, kept


def _marked(text: str, from_name: str) -> str:
    """The incoming page's entries, each heading marked with where it came from."""
    text = text.replace("\r\n", "\n")
    out, count = _HEADING.subn(lambda m: f"## {m.group(1)} (copied from {from_name})", text)
    if not count:
        out = f"## (copied from {from_name})\n\n{text}"
    return out.rstrip("\n") + "\n\n"


def _copy_diary(src: Path, own: Path, from_name: str) -> None:
    if not src.is_dir():
        return
    own.mkdir(parents=True, exist_ok=True)
    for page in sorted(src.rglob("*")):
        if page.is_symlink() or not page.is_file() or not _places.is_inside(src, page):
            continue
        dst = own / page.relative_to(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not _places.is_inside(own, dst.parent):
            continue   # a folder in the persona's own diary that leads out: never written
        # The page lock, keyed as the diary's own appender keys it (the real path), so a
        # diary entry written while the copy runs is never overwritten.
        with _mstore.lock_for(Path(os.path.realpath(dst))):
            if dst.exists():
                append_text(dst, _marked(_read_text(page), from_name))
            else:
                shutil.copy2(page, dst)


def _put_back(folder: Path, part: str, stamp: str, *, closed: str) -> None:
    """What is there now goes into the kept folder (as ``<name>.replaced``), the kept
    files come back, and the stamp is closed (renamed ``<stamp><closed>``)."""
    own = folder / PART_FILES[part]
    keep = folder / KEPT / stamp
    held = keep / own.name
    aside = keep / f"{own.name}.replaced"
    moved_aside = False
    try:
        if own.exists() or own.is_symlink():
            _mstore.replace_with_retry(own, aside)
            moved_aside = True
        if held.exists():
            _mstore.replace_with_retry(held, own)
        _mstore.replace_with_retry(keep, keep.with_name(stamp + closed))
    except OSError:
        _log.warning("persona: could not put %s back from %s", own, keep, exc_info=True)
        if moved_aside and not own.exists():
            try:
                _mstore.replace_with_retry(aside, own)
            except OSError:
                pass
        raise PersonaRefused(WRITE_FAILED) from None


def undo_copy(relay_dir: Any, token: dict) -> dict:
    """Undo a Copy of or a Make it its own: every file back as it was, once."""
    pid, part, before, kept = (token.get("persona"), token.get("part"), token.get("before"),
                               token.get("kept", ""))
    if part not in _COPY_PARTS or not isinstance(before, dict):
        raise PersonaRefused(UNDO_GONE)
    folder = _existing(relay_dir, pid)
    clean = _clean_doc({"parts": {part: before}}, pid)["parts"][part]
    if kept:
        if not isinstance(kept, str) or not _KEPT_STAMP.fullmatch(kept):
            raise PersonaRefused(UNDO_GONE)
        if not (folder / KEPT / kept).is_dir():
            raise PersonaRefused(UNDO_GONE)
        _put_back(folder, part, kept, closed="-undone")
    _change_doc(folder, lambda d: d["parts"].__setitem__(part, clean))
    return get_persona(relay_dir, pid)


undo_make_own = undo_copy   # the b1 name


def set_usual(relay_dir: Any, pid: Any, usual: Any) -> dict:
    """Save as <name>'s usual setup: personality, role, base instructions (ids)."""
    if not isinstance(usual, dict):
        raise PersonaRefused("Send the usual setup as an object.")
    clean = {}
    for key in USUAL_KEYS:
        if key in usual:
            value = usual[key]
            if not isinstance(value, str) or len(value) > MAX_USUAL_CHARS:
                raise PersonaRefused(f"The usual {key.replace('_', ' ')} must be a short text.")
            clean[key] = value
    folder = _existing(relay_dir, pid)
    _change_doc(folder, lambda d: d["usual"].update(clean))
    return get_persona(relay_dir, pid)


def repair_persona(relay_dir: Any, pid: Any) -> dict:
    """Move a torn persona.json aside (kept, never wiped) and write a fresh one."""
    folder = _existing(relay_dir, pid)
    _change_doc(folder, lambda d: None, repair=True)
    return get_persona(relay_dir, pid)


def append_dreams(relay_dir: Any, pid: Any, text: Any, writer: Any = "") -> str:
    """Add to the persona's Dreams (its source's, when shared) under that file's lock:
    two writers queue and both entries land, never one over the other."""
    if not isinstance(text, str) or not text.strip():
        raise PersonaRefused(DREAMS_EMPTY)
    folder = _existing(relay_dir, pid)
    home = _home(relay_dir)
    doc, _state = _read_doc(folder)
    target, _tstate, _owner = part_target(home, folder, doc, "dreams")
    label = writer.strip() if isinstance(writer, str) and writer.strip() else ""
    entry = (f"<!-- {label} -->\n" if label else "") + text.strip() + "\n\n"
    try:
        with _mstore.lock_for(target):
            # Checked under the lock and no folder is ever made: a source deleted a
            # moment ago is refused (or fails to open), never brought back as a ghost.
            refusal = write_refusal(home, folder, doc, "dreams")
            if refusal is None and not target.parent.is_dir():
                refusal = gone_write_words(gone_name(home, target.parent.name), doc["name"], "dreams")
            if refusal:
                raise PersonaRefused(refusal)
            size = len(_read_text(target))
            if size + len(entry) > MAX_DOC_CHARS:
                raise PersonaRefused(
                    f"The dreams would pass the {MAX_DOC_CHARS:,}-character limit; "
                    "shorten them first.")
            append_text(target, entry)
    except PersonaRefused:
        raise
    except (OSError, _mstore.MakeupRefused):
        raise PersonaRefused(WRITE_FAILED) from None
    return str(target)


# ---------------------------------------------------------------------------
# The readers follow (makeup/store.py and makeup/diary.py ask here)
# ---------------------------------------------------------------------------

def persona_doc_path(relay_dir: Any, agent_id: Any, kind: Any) -> Path | None:
    """The soul or dreams file of the persona the profile uses (its source's when
    shared), or None when the profile uses none. Never raises."""
    found = persona_doc_target(relay_dir, agent_id, kind)
    return found[0] if found is not None else None


def persona_doc_target(relay_dir: Any, agent_id: Any, kind: Any) -> tuple[Path, str | None] | None:
    """(the file, the words refusing a write to it or None), or None when the profile
    uses no persona. A write never goes through a part whose source persona is deleted
    or to a persona whose folder is gone (fix1 F2). Never raises: a failure reads as
    "no persona" (the old place), as the path itself does."""
    try:
        return _followed(relay_dir, agent_id, kind)
    except Exception:
        _log.warning("persona: could not resolve the %s of %r", kind, agent_id, exc_info=True)
        return None


def persona_doc_shared_with(relay_dir: Any, agent_id: Any, kind: Any) -> str | None:
    """The display name of the persona whose soul or dreams this profile's persona shares
    (a write lands in that one's file and shows for both), or None. Never raises."""
    try:
        pid = _places.bound_persona(relay_dir, agent_id)
        if pid is None or kind not in ("soul", "dreams"):
            return None
        folder = persona_folder(relay_dir, pid)
        doc, _state = _read_doc(folder)
        _target, state, owner = part_target(_home(relay_dir), folder, doc, kind)
        if state != "ok" or owner == folder.name:
            return None
        return _read_doc(_home(relay_dir) / PERSONAS / owner)[0]["name"]
    except Exception:
        _log.warning("persona: could not tell who shares the %s of %r", kind, agent_id,
                     exc_info=True)
        return None


def persona_diary_folder(relay_dir: Any, agent_id: Any) -> str | None:
    """The default diary folder of the profile's persona (``diary/``), or None."""
    found = persona_doc_path(relay_dir, agent_id, "diary")
    return str(found) if found is not None else None


def _followed(relay_dir: Any, agent_id: Any, kind: Any) -> tuple[Path, str | None] | None:
    if kind not in PART_FILES:
        return None
    pid = _places.bound_persona(relay_dir, agent_id)
    if pid is None:
        return None
    home = _home(relay_dir)
    if _places.check_home(str(home), relay_dir):
        return None
    folder = persona_folder(relay_dir, pid)   # b2 cont: a kept persona is read from its project
    doc, _state = _read_doc(folder)
    return part_target(home, folder, doc, kind)[0], write_refusal(home, folder, doc, kind)


def open_part(relay_dir: Any, pid: Any, part: Any) -> dict:
    """The file (or, for the diary, the folder) the editor opens for a persona part,
    made empty when there is none yet. A shared part opens its source, with the
    notice; a shared part whose source is gone is refused (opening it would bring
    a deleted persona's folder back)."""
    if part not in ("soul", "dreams", "diary"):
        raise PersonaRefused(PART_UNKNOWN)
    view = get_persona(relay_dir, pid)["parts"][part]
    if view["state"] == "source_gone":
        raise PersonaRefused(view["notice"])
    target = Path(view["path"])
    try:
        if part == "diary":
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            with _mstore.lock_for(target):
                if not target.exists():
                    _mstore.atomic_write_text(target, "")
    except OSError:
        raise PersonaRefused(WRITE_FAILED) from None
    return {"path": str(target), "read_only": False, "notice": view["notice"],
            "shared": view["source"] == "shared" and view["state"] == "ok"}
