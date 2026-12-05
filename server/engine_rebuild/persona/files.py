"""
persona part b2 -- the persona files the IDE's editor opens (read and save by path)
==================================================================================
Open puts a persona's ``SOUL.md``, a role or a personality in the IDE's own editor
tab. Those files live outside the project (the persona home, ``~/HyperRelay``), so the
project file routes never touch them: the editor reads and saves them here, through
``/api/persona/file``.

* Only a ``.md`` file inside the persona places is read: the home, the built-in
  roles (read only), the project's ``.hyperrelay-shared`` folder (and a legacy
  ``.hyperrelay`` folder), every kept persona's folder -- the same places Show in
  folder accepts (places.reveal_target), links resolved.
* A save goes to those places only (a name carrying a drive or a ``:`` is refused
  before the join, and the joined path must sit in the folder checked), never to a built-in
  role (``BUILTIN_READ_ONLY``), never to a locked personality except its lock line,
  and never over a change made outside the editor since it was read: the editor sends
  the ``stamp`` it read and a different one on disk answers ``changed`` (409), so
  the editor shows its outside-change bar instead of overwriting. ``stamp`` is the
  ``mtime_ns`` as a STRING: a JSON number that large (about 1.8e18) loses its last
  digits in a browser's double, so sent back as a number it would never match.
* One writer: makeup/store.py's atomic write under the file's lock.

A folder answers its ``.md`` pages (newest first) and its folders (by name).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona.library import BUILTIN_READ_ONLY, parse_md
from server.engine_rebuild.persona.places import BUILTIN_ROLES_DIR, PERSONALITIES, PersonaRefused
from server.pathguard import is_within

MAX_FILE_BYTES = 4 * 1024 * 1024
# a persona's soul and dreams are read up to makeup's limit, so a save past it is refused
_DOC_KINDS = {"SOUL.MD": "soul", "DREAMS.MD": "dreams"}


def doc_limit_words(kind: str, n: int) -> str:
    return (f"Not saved: the {kind} is {n:,} characters; the limit is {_mstore.MAX_DOC_CHARS:,}. "
            "Shorten it and save again. Your words are still in the editor.")
PAGE_CAP = 500

NOT_MD = "Only a persona's .md files open here."
TOO_BIG = "This file is over 4 MB, too big to open in the editor. Use Show in folder to open it elsewhere."
NOT_TEXT = "This file is not text, so it cannot open in the editor."
UNREADABLE = "The file could not be read just now. Try again."
CHANGED_OUTSIDE = "The file changed outside the editor since it was opened."
NOT_SAVED = "Not saved: the disk refused the write. Your words are still in the editor."
FOLDER_GONE = "Not saved: the folder this file was in is gone."
TEXT_NOT_TEXT = "The text must be text."
BAD_NAME = "Not saved: that name cannot be used."
NOT_YET = "your words here are not saved yet."
FOLDER_GONE_NOW = "The folder this file was in is gone, so Save cannot put it back. Copy your words: " + NOT_YET
MOVED_KEPT = "{name} is now kept with {project}, so this file moved there. Open it there to keep editing; " + NOT_YET
MOVED_HOME = "{name} moved back to your HyperRelay folder, so this file moved there. Open it there to keep editing; " + NOT_YET
DELETED_TO_TRASH = ("{name} was deleted, so this file is in the trash in your HyperRelay folder. "
                    "Undo the delete in the Persona panel, then save; " + NOT_YET)


def _target(path: Any, relay_dir: Any, project_root: Any) -> str:
    """The real path of *path* inside the persona places, or refused in words."""
    return _places.reveal_target(path, relay_dir, project_root)


def _is_builtin(path: str) -> bool:
    return is_within(str(BUILTIN_ROLES_DIR), path)


def _stat(path: str) -> os.stat_result | None:
    try:
        return os.stat(path)
    except OSError:
        return None


def read_file(relay_dir: Any, path: Any, project_root: Any = None) -> dict:
    """``{path, text, mtime_ns, stamp, size, read_only, notice}`` for a file, or ``{path, folder:
    true, pages: [{name, path, mtime_ns}], folders: [{name, path}]}`` for a folder (the
    diary's pages, newest first; the Files panel's rows)."""
    real = _target(path, relay_dir, project_root)
    if os.path.isdir(real):
        return {"path": real, "folder": True, "pages": _pages(real), "folders": _folders(real)}
    if not real.lower().endswith(".md"):
        raise PersonaRefused(NOT_MD)
    st = _stat(real)
    if st is None:
        raise PersonaRefused(_places.REVEAL_GONE)
    if st.st_size > MAX_FILE_BYTES:
        raise PersonaRefused(TOO_BIG)
    try:
        raw = Path(real).read_bytes()
    except OSError:
        raise PersonaRefused(UNREADABLE) from None
    if b"\0" in raw:
        raise PersonaRefused(NOT_TEXT)
    read_only = _is_builtin(real)
    return {"path": real, "text": raw.decode("utf-8", errors="replace"), "mtime_ns": st.st_mtime_ns,
            "stamp": str(st.st_mtime_ns),
            "size": st.st_size, "read_only": read_only, "notice": BUILTIN_READ_ONLY if read_only else ""}


def stat_file(relay_dir: Any, path: Any, project_root: Any = None) -> dict:
    """``{path, exists, mtime_ns, stamp}`` -- the editor's outside-change poll (never the text).
    A file that is gone adds ``folder_gone``; its folder gone too adds where it went
    (``moved_to``, ``how``, ``words``: fix1 F5)."""
    try:
        real = _target(path, relay_dir, project_root)
    except PersonaRefused as refused:
        if str(refused) == _places.REVEAL_GONE:
            return {"path": str(path), "exists": False, "mtime_ns": 0, "stamp": "0", **_gone(relay_dir, path)}
        raise
    st = _stat(real)
    now = st.st_mtime_ns if st else 0
    out = {"path": real, "exists": st is not None, "mtime_ns": now, "stamp": str(now)}
    return out if st is not None else {**out, **_gone(relay_dir, real)}


def _gone(relay_dir: Any, path: Any) -> dict:
    """A gone file: ``folder_gone`` False when its folder is still there (Save puts it
    back); else where its persona's folder went -- kept with a project, moved back home,
    or deleted to the trash -- in the words the editor's bar shows."""
    if os.path.isdir(os.path.dirname(str(path))):
        return {"folder_gone": False}
    out = {"folder_gone": True, "moved_to": "", "how": "", "words": FOLDER_GONE_NOW}
    p = Path(os.path.abspath(str(path)))
    owner = next((d for d in p.parents if d.parent.name == _places.PERSONAS and _mstore.valid_id(d.name)), None)
    if owner is None:
        return out
    from server.engine_rebuild.persona import store as _store   # store builds on this package's places
    pid = owner.name
    try:
        now = _store.persona_folder(relay_dir, pid)
        if now.is_dir() and os.path.normcase(str(now)) != os.path.normcase(str(owner)):
            name = _store.get_persona(relay_dir, pid)["name"]
            kept = _places.kept_record(relay_dir, pid)
            out["moved_to"] = str(now / p.relative_to(owner))
            if kept:
                project = os.path.basename(os.path.normpath(kept["project"]))
                out.update(how="kept", words=MOVED_KEPT.format(name=name, project=project))
            else:
                out.update(how="home", words=MOVED_HOME.format(name=name))
            return out
        home = _places.home(relay_dir)
        trash = home / _places.PERSONAS / _places.TRASH
        if not now.is_dir() and trash.is_dir() and any(b.name.endswith("-" + pid) for b in trash.iterdir()):
            out.update(how="deleted", words=DELETED_TO_TRASH.format(name=_store.gone_name(home, pid)))
    except (OSError, PersonaRefused):
        pass
    return out


def _pages(folder: str) -> list[dict]:
    found = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                if entry.name.lower().endswith(".md") and entry.is_file():
                    found.append({"name": entry.name, "path": os.path.join(folder, entry.name),
                                  "mtime_ns": entry.stat().st_mtime_ns})
    except OSError:
        return []
    found.sort(key=lambda p: p["mtime_ns"], reverse=True)
    return found[:PAGE_CAP]


def _folders(folder: str) -> list[dict]:
    """The folder's own folders, by name, for the Files panel (``.trash`` and other
    dot folders are the store's, never shown)."""
    found = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                if not entry.name.startswith(".") and entry.is_dir():
                    found.append({"name": entry.name, "path": os.path.join(folder, entry.name)})
    except OSError:
        return []
    found.sort(key=lambda f: f["name"].casefold())
    return found[:PAGE_CAP]


def _writable(path: Any, relay_dir: Any, project_root: Any) -> str:
    """The path a save may write, or refused: the persona places but the built-in roles,
    a .md file, its folder present. A file deleted outside since it was opened is made
    again (the person's words are what they are saving)."""
    if not isinstance(path, str) or not path.lower().endswith(".md"):
        raise PersonaRefused(NOT_MD)
    name = os.path.basename(path)
    if ":" in name or os.path.splitdrive(name)[0]:   # another drive, or a stream of another file
        raise PersonaRefused(BAD_NAME)
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        raise PersonaRefused(FOLDER_GONE)
    real_folder = _target(folder, relay_dir, project_root)
    if _is_builtin(real_folder):
        raise PersonaRefused(BUILTIN_READ_ONLY)
    real = os.path.join(real_folder, name)
    if not _inside_folder(real_folder, real):
        raise PersonaRefused(BAD_NAME)
    if os.path.lexists(real) and os.path.realpath(real) != os.path.normpath(real):
        real = _target(real, relay_dir, project_root)   # a link: its target must be inside too
        if _is_builtin(real):
            raise PersonaRefused(BUILTIN_READ_ONLY)
    if os.path.isdir(real):
        raise PersonaRefused(NOT_MD)
    return real


def _inside_folder(folder: str, real: str) -> bool:
    """The joined path sits directly in *folder*, the one the walls checked."""
    return os.path.normcase(os.path.dirname(os.path.abspath(real))) == os.path.normcase(os.path.abspath(folder))


def _locked_refusal(real: str, old: str | None, new: str) -> str | None:
    """A locked personality changes only its lock line (library._kept_flags' rule)."""
    if old is None or os.path.basename(os.path.dirname(real)) != PERSONALITIES:
        return None
    meta, body = parse_md(old)
    if meta.get("locked") != "true" or new == old:
        return None
    new_meta, new_body = parse_md(new)
    rest = {k: v for k, v in meta.items() if k != "locked"}
    new_rest = {k: v for k, v in new_meta.items() if k != "locked"}
    if new_meta.get("locked") != "true" and rest == new_rest and body == new_body:
        return None
    return _mstore.personality_locked(meta.get("name") or Path(real).stem)


def write_file(relay_dir: Any, path: Any, text: Any, base_mtime_ns: Any = None,
               project_root: Any = None) -> dict:
    """Save *text* to *path*; ``base_mtime_ns`` is what the editor read (None: no check).
    Answers ``{path, mtime_ns, stamp, size}``; a change outside since then raises
    ``Changed`` carrying the file's current stamp."""
    if not isinstance(text, str):
        raise PersonaRefused(TEXT_NOT_TEXT)
    if len(text.encode("utf-8", errors="replace")) > MAX_FILE_BYTES:
        raise PersonaRefused(TOO_BIG)
    kind = _DOC_KINDS.get(os.path.basename(str(path)).upper())
    if kind and len(text) > _mstore.MAX_DOC_CHARS:   # the soul's and dreams' read limit, in characters
        raise PersonaRefused(doc_limit_words(kind, len(text)))
    real = _writable(path, relay_dir, project_root)
    try:
        with _mstore.lock_for(Path(real)):
            st = _stat(real)
            if base_mtime_ns not in (None, "") and st is not None and st.st_mtime_ns != _int(base_mtime_ns):
                raise Changed(st.st_mtime_ns)
            old = None
            if st is not None:
                old = Path(real).read_bytes().decode("utf-8", errors="replace")
            refusal = _locked_refusal(real, old, text)
            if refusal:
                raise PersonaRefused(refusal)
            _mstore.atomic_write_text(Path(real), text, make_folder=False)
            after = os.stat(real)
    except OSError:
        raise PersonaRefused(NOT_SAVED) from None
    return {"path": real, "mtime_ns": after.st_mtime_ns, "stamp": str(after.st_mtime_ns), "size": after.st_size}


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


class Changed(PersonaRefused):
    """The file changed outside the editor since it was read (409)."""

    def __init__(self, mtime_ns: int):
        super().__init__(CHANGED_OUTSIDE)
        self.mtime_ns = mtime_ns
