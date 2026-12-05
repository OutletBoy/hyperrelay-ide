"""
The AI's diary -- the switch, the folder and the pages (aimakeup part c2, C7)
=============================================================================
* The setting: ``<relay_dir>/makeup/diary.json`` ``{"on": bool, "folder": str}``.
  Missing, unreadable, torn or of the wrong types reads as off. Saved through
  store.py's one atomic writer under its per-file lock. Per profile since b1:
  ``"profiles": {<profile key>: {"on", "folder"}}`` beside the old global pair,
  which every profile without its own still reads.
* The folder is the person's pick. It is accepted only when it passes every
  check (an allow-list): text, absolute, exists, is a folder, outside the IDE's
  install folder (the folder holding the ``server`` package) and outside the
  relay folder -- both judged by path and by file identity
  (server.pathguard.may_be_within, the deny-side check), so a symlink, a
  junction, a ``..`` step, a case change, the ``\\\\?\\`` prefix, a loopback share
  or a drive alias cannot slip it inside, and a wall that cannot be judged
  refuses -- and, at save time, takes a probe write. The live
  check (``diary_ready``, run every turn) skips the probe, so nothing is
  written into the person's folder just to list a tool; the append itself
  refuses in plain words if the folder stopped taking writes.
* The pages: ``<folder>/<YYYY>/<MM>/<YYYY-MM-DD>.md`` by the local date at
  write time, one entry ``## HH:MM -- <profile>`` + the text, appended under
  the page's lock with the file opened for append; a failed append is cut
  back, so the page is left as it was. A page that is a hard link (more than
  one name) is refused with nothing written.
* One entry changed or removed (persona c1b, ``change_entry``): named by its
  page date and its heading line, only an entry the calling profile wrote. The
  page is read, changed and written back (atomically) under the same page lock
  the appender holds, so an entry appended meanwhile is never lost. Text before
  the first heading (a person's own notes) and every other entry stay byte for
  byte; a page left with nothing in it is removed.

Nothing here is ever read back into a prompt: no prompt builder imports this
module (tests/test_makeup_c2.py proves it). Refusals are ``MakeupRefused``
carrying one plain sentence.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _store
from server.engine_rebuild.makeup.store import NO_RELAY_REFUSAL, MakeupRefused
from server.pathguard import is_within, may_be_within

_log = logging.getLogger(__name__)

__all__ = [
    "MAX_ENTRY_CHARS", "any_diary_ready", "append_entry", "change_entry", "check_folder",
    "diary_ready", "has_own_diary", "install_root", "read_diary", "set_diary",
]

MAX_ENTRY_CHARS: int = 20_000
ENTRY_CHANGED_SINCE = ("That entry changed after I showed it to you, so I left it alone -- "
                       "I'll read it again.")
# Far above any real folder path (Windows long paths stop at 32,767); a guard on the
# size of the stored setting, never a rule a real folder meets.
MAX_FOLDER_CHARS: int = 4_096
SETTINGS_FILE = "diary.json"
NO_PROFILE_LABEL = "no profile"
_os_write = os.write   # the tests stand a failing disk in here

# The sentences, one place. Each is one plain sentence the person reads as is.
FOLDER_EMPTY = "Pick a folder for the diary first."
FOLDER_NOT_TEXT = "The diary folder must be given as text."
FOLDER_TOO_LONG = "That folder path is too long; pick a shorter one."
FOLDER_UNCHECKABLE = "That folder could not be checked; pick another one."
FOLDER_RELATIVE = "The diary folder must be a full path that starts at a drive or the top folder."
FOLDER_MISSING = "That folder does not exist; make it first, then pick it again."
FOLDER_NOT_DIR = "That is a file, not a folder; pick a folder for the diary."
FOLDER_IN_INSTALL = ("That folder is inside HyperRelay's own install folder; pick a folder "
                     "outside it.")
FOLDER_IN_RELAY = ("That folder is inside HyperRelay's relay folder, where its settings live; "
                   "pick a folder outside it.")
FOLDER_UNWRITABLE = "HyperRelay could not write a test file in that folder, so the diary cannot use it."
SWITCH_NOT_BOOL = "The diary switch must be on (true) or off (false)."
SAVE_FAILED = ("The diary setting could not be saved because the disk refused the write, so "
               "nothing was changed.")
ENTRY_NOT_TEXT = "The diary entry must be text."
ENTRY_EMPTY = "The diary entry is empty; write something to add."
ENTRY_LEFT_FOLDER = ("That diary page's folder leads outside the diary folder, so nothing was "
                     "written.")
ENTRY_FAILED = ("The diary entry could not be written because the disk refused it, so the "
                "page was left as it was.")
ENTRY_HAS_HEADING = ("An entry cannot hold a line shaped like an entry heading "
                     "(## HH:MM -- name), so nothing was written.")
DAY_BAD = "The diary page date must be written as YYYY-MM-DD, for example 2026-12-04."
PAGE_LINKED = ("That diary page has a second name somewhere else (a hard link), so nothing "
               "was changed.")
PAGE_CHANGE_FAILED = ("The diary page could not be changed because the disk refused the "
                      "write, so the page was left as it was.")
MAX_LISTED = 20   # a refusal names at most this many of a page's headings


def entry_too_long(size: int) -> str:
    return (f"The diary entry is {size:,} characters; the limit is {MAX_ENTRY_CHARS:,}, "
            "so shorten it and try again.")


# ---------------------------------------------------------------------------
# The setting
# ---------------------------------------------------------------------------

def _settings_path(relay_dir: str) -> Path:
    return Path(relay_dir) / "makeup" / SETTINGS_FILE


def _read_settings(relay_dir: Any) -> Any:
    """The settings file's JSON value, or None when it is missing, unreadable or torn."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return None
    try:
        return json.loads(_settings_path(relay_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _one_setting(data: Any, default: str = "") -> dict:
    """``{"on", "folder"}`` from one stored setting; off for anything torn. No folder
    chosen reads as *default* (persona b1: the persona's own ``diary/``)."""
    if not isinstance(data, dict) or not isinstance(data.get("folder"), str):
        return {"on": False, "folder": default}
    folder = data["folder"] or default
    return {"on": data.get("on") is True and bool(folder), "folder": folder}


def _persona_default(relay_dir: Any, agent_id: Any) -> str:
    """The diary folder of the persona the profile uses, "" when it uses none."""
    if agent_id is None:
        return ""
    from server.engine_rebuild.persona.parts import persona_diary_folder  # persona imports us
    return persona_diary_folder(relay_dir, agent_id) or ""


def _profiles(data: Any) -> dict:
    profiles = data.get("profiles") if isinstance(data, dict) else None
    return profiles if isinstance(profiles, dict) else {}


def _profile_key(agent_id: Any) -> str | None:
    """The key a profile's own setting is stored under (store.py's folder name: any
    profile id works, and the key never carries text outside the id pattern)."""
    return _store.doc_folder_name(agent_id) if agent_id is not None else None


def read_diary(relay_dir: Any, agent_id: Any = None, *, default: bool = True) -> dict:
    """``{"on": bool, "folder": str}``; off and "" when the file is missing,
    unreadable or torn, and off when its values are of the wrong types. Never raises.

    aimakeup b1: with *agent_id*, that profile's own setting; a profile that never
    saved its own reads the old global one (nothing the person set is lost); a torn
    profile setting reads as off (the diary writes into the person's folder: never
    on by a guess). persona b1: no folder chosen reads as the profile's persona's
    ``diary/`` (*default* False reads the folder as saved); a chosen folder stays."""
    data = _read_settings(relay_dir)
    key = _profile_key(agent_id)
    fallback = _persona_default(relay_dir, agent_id) if default else ""
    if key is not None and key in _profiles(data):
        return _one_setting(_profiles(data)[key], fallback)
    return _one_setting(data, fallback)


def has_own_diary(relay_dir: Any, agent_id: Any) -> bool:
    """True when the profile saved a diary setting of its own."""
    key = _profile_key(agent_id)
    return key is not None and key in _profiles(_read_settings(relay_dir))


def set_diary(relay_dir: Any, on: Any, folder: Any = None, *, agent_id: Any = None) -> dict:
    """Save the switch and the folder; returns what was saved.

    ``on`` refuses a folder that fails ``check_folder``; ``off`` saves the folder as
    given, unchecked (the person's pick is remembered for when it is back). A folder
    of None keeps the saved one. With *agent_id* the setting is that profile's own;
    without, the old global one every profile without its own follows. Every other
    setting in the file is kept. Raises ``MakeupRefused`` with one plain sentence."""
    if not isinstance(relay_dir, str) or not relay_dir:
        raise MakeupRefused(NO_RELAY_REFUSAL)
    key = _profile_key(agent_id)
    if agent_id is not None and key is None:
        raise MakeupRefused(_store.NO_PROFILE_REFUSAL)
    if not isinstance(on, bool):
        raise MakeupRefused(SWITCH_NOT_BOOL)
    if folder is not None and not isinstance(folder, str):
        raise MakeupRefused(FOLDER_NOT_TEXT)
    path = _settings_path(relay_dir)
    try:
        with _store.lock_for(path):
            chosen = (read_diary(relay_dir, agent_id, default=False)["folder"]
                      if folder is None else folder)
            if len(chosen) > MAX_FOLDER_CHARS:
                raise MakeupRefused(FOLDER_TOO_LONG)
            # persona b1: none chosen is the persona's diary/, kept as "" so it follows
            # a rename or a new home; the folder the person picks stays theirs.
            effective = chosen or _persona_default(relay_dir, agent_id)
            if on:
                problem = check_folder(effective, relay_dir)
                if problem:
                    raise MakeupRefused(problem)
            saved = {"on": on, "folder": chosen}
            data = _read_settings(relay_dir)
            profiles = dict(_profiles(data))
            if key is None:
                whole = dict(saved, profiles=profiles) if profiles else dict(saved)
            else:
                profiles[key] = saved
                whole = dict(_one_setting(data), profiles=profiles)
            _store.atomic_write_text(path, json.dumps(whole, ensure_ascii=False) + "\n")
    except OSError:
        _log.warning("diary: saving %s failed", path, exc_info=True)
        raise MakeupRefused(SAVE_FAILED) from None
    return {"on": on, "folder": effective}


def diary_ready(relay_dir: Any, agent_id: Any = None) -> str | None:
    """The saved folder, only when the switch is on and the folder still passes the
    check (without the probe write: see the module docstring). Never raises. With
    *agent_id*, that profile's diary (``read_diary``'s rule)."""
    try:
        state = read_diary(relay_dir, agent_id)
        if not state["on"]:
            return None
        return state["folder"] if check_folder(state["folder"], relay_dir, probe=False) is None else None
    except Exception:
        _log.warning("diary: the readiness check failed; reading it as off", exc_info=True)
        return None


def any_diary_ready(relay_dir: Any) -> bool:
    """True when the global diary or any profile's own is ready (the tool's offer gate
    before the profile is known; the request parser then keeps it only for a profile
    whose own diary is ready). Never raises."""
    if diary_ready(relay_dir) is not None:
        return True
    return any(diary_ready(relay_dir, key) is not None
               for key in list(_profiles(_read_settings(relay_dir))))


# ---------------------------------------------------------------------------
# The folder check
# ---------------------------------------------------------------------------

def install_root() -> str:
    """The IDE's install folder: the folder that holds the ``server`` package."""
    import server
    return str(Path(server.__file__).resolve().parent.parent)


def _inside(path: Any, parent: Any) -> bool:
    """The page checks' ALLOW side: True only when *path* is surely *parent* or under it
    (pathguard.is_within; a spelling it cannot compare is outside, so refused)."""
    if not isinstance(parent, str) or not parent:
        return False
    return is_within(parent, str(path))


def _in_wall(folder: str, wall: Any) -> bool:
    """The walls' DENY side: True unless *folder* is surely outside *wall*, judged by path
    and by file identity (pathguard.may_be_within), so the ``\\\\?\\`` prefix, a loopback
    share or a drive alias cannot slip a folder inside. No wall: nothing is inside. A wall
    or folder whose details cannot be read raises OSError (the caller's "could not be
    checked"); a wall that is not there holds nothing."""
    if not isinstance(wall, str) or not wall:
        return False
    os.stat(folder)
    try:
        os.stat(wall)
    except (FileNotFoundError, NotADirectoryError):
        pass   # may_be_within judges a wall not made yet by the folder above it
    return may_be_within(wall, folder)


def _live_relay() -> str:
    from server.routes.shared_state import state
    relay = getattr(state, "relay_dir", "")
    return relay if isinstance(relay, str) else ""


def _probe_write(real_folder: str) -> bool:
    try:
        fd, tmp = tempfile.mkstemp(dir=real_folder, prefix=".diary-check-", suffix=".tmp")
    except OSError:
        return False
    try:
        os.close(fd)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            _log.warning("diary: could not remove the check file %s", tmp)
    return True


def check_folder(folder: Any, relay_dir: Any = "", *, probe: bool = True) -> str | None:
    """None when *folder* may hold the diary, else one plain sentence saying why not.

    *relay_dir* "" reads the server's relay folder. The walls are checked before the
    probe write, so nothing is ever written inside the install or the relay folder."""
    if not isinstance(folder, str):
        return FOLDER_NOT_TEXT
    if not folder.strip():
        return FOLDER_EMPTY
    if len(folder) > MAX_FOLDER_CHARS:
        return FOLDER_TOO_LONG
    relay = relay_dir if isinstance(relay_dir, str) and relay_dir else _live_relay()
    try:
        if not Path(folder).is_absolute():
            return FOLDER_RELATIVE
        if not os.path.exists(folder):
            return FOLDER_MISSING
        if not os.path.isdir(folder):
            return FOLDER_NOT_DIR
        if _in_wall(folder, install_root()):
            return FOLDER_IN_INSTALL
        if _in_wall(folder, relay):
            return FOLDER_IN_RELAY
        if probe and not _probe_write(os.path.realpath(folder)):
            return FOLDER_UNWRITABLE
    except (OSError, ValueError):
        return FOLDER_UNCHECKABLE
    return None


# ---------------------------------------------------------------------------
# The pages
# ---------------------------------------------------------------------------

def _label(profile: Any) -> str:
    text = profile if isinstance(profile, str) else ""
    text = "".join(ch for ch in text if ch != "#" and ch >= " ").strip()
    return text or NO_PROFILE_LABEL


def _clean_text(text: Any) -> str:
    if not isinstance(text, str):
        raise MakeupRefused(ENTRY_NOT_TEXT)
    if not text.strip():
        raise MakeupRefused(ENTRY_EMPTY)
    if len(text) > MAX_ENTRY_CHARS:
        raise MakeupRefused(entry_too_long(len(text)))
    text = text.replace("\r\n", "\n").replace("\r", "\n").rstrip()
    if _HEADING_LINE.search(text):   # it would split into a forged entry on the page
        raise MakeupRefused(ENTRY_HAS_HEADING)
    return text


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = _os_write(fd, view)
        view = view[written:]


def _ends_with_newline(fd: int, size: int) -> bool:
    if size == 0:
        return True
    os.lseek(fd, size - 1, os.SEEK_SET)
    return os.read(fd, 1) == b"\n"


def _append(page: Path, entry: str) -> None:
    """Append *entry* to *page*; on a failed write the page is cut back to its size before."""
    existed = page.exists()
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(str(page), flags, 0o644)
    start = None
    try:
        if os.fstat(fd).st_nlink > 1:   # a hard link: the diary makes every page with one name
            raise MakeupRefused(ENTRY_LEFT_FOLDER)
        start = os.fstat(fd).st_size
        if not _ends_with_newline(fd, start):   # a page the person edited by hand
            entry = "\n\n" + entry
        try:
            _write_all(fd, entry.encode("utf-8"))
            os.fsync(fd)
        except OSError:
            try:
                os.ftruncate(fd, start)
            except OSError:
                _log.warning("diary: could not cut %s back after a failed write", page)
            raise
    finally:
        os.close(fd)
        if start == 0 and not existed and page.exists() and page.stat().st_size == 0:
            try:   # a failed first entry leaves no empty page behind
                page.unlink()
            except OSError:
                pass


append_text = _append   # persona b1: the Dreams append reuses this one appender


def append_entry(folder: str, profile: Any, text: Any, now: datetime | None = None) -> str:
    """Add one entry to the page for the local date at write time; returns the page's path.

    Raises ``MakeupRefused`` with one plain sentence (bad text, a page folder that
    leads outside the diary folder, a disk that refused the write)."""
    body = _clean_text(text)
    when = now if isinstance(now, datetime) else datetime.now()
    if when.tzinfo is not None:
        when = when.astimezone()   # the person's local date picks the page
    root = Path(os.path.realpath(folder))
    page = root / f"{when:%Y}" / f"{when:%m}" / f"{when:%Y-%m-%d}.md"
    entry = f"## {when:%H:%M} -- {_label(profile)}\n\n{body}\n\n"
    try:
        # The year and month folders are checked one at a time BEFORE anything is
        # made in them, so a link planted there never gets a folder made at its far end.
        for step in (page.parent.parent, page.parent):
            if not (step.exists() or step.is_symlink()):
                step.mkdir(exist_ok=True)
            if not _inside(step, str(root)):
                raise MakeupRefused(ENTRY_LEFT_FOLDER)
        if not _inside(page, str(root)):   # the page itself a link out
            raise MakeupRefused(ENTRY_LEFT_FOLDER)
        with _store.lock_for(page):
            _append(page, entry)
    except MakeupRefused:
        raise
    except OSError:
        _log.warning("diary: appending to %s failed", page, exc_info=True)
        raise MakeupRefused(ENTRY_FAILED) from None
    return str(page)


def entry_refusal(text: Any) -> str | None:
    """Why *text* cannot be an entry, in one plain sentence; None when it can."""
    try:
        _clean_text(text)
    except MakeupRefused as exc:
        return str(exc)
    return None


# ---------------------------------------------------------------------------
# One entry changed or removed (persona c1b)
# ---------------------------------------------------------------------------

# An entry's heading, as append_entry writes it: "## HH:MM -- <writer>" at a line start.
# [0-9], never \d: a full-width digit is not a time the appender ever wrote.
_HEADING_LINE = re.compile(r"^## [0-9]{2}:[0-9]{2} -- [^\r\n]*", re.MULTILINE)
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def day_refusal(day: Any) -> str | None:
    """None when *day* names a real date as YYYY-MM-DD, else the sentence that says how."""
    if not isinstance(day, str) or not _DAY.fullmatch(day):
        return DAY_BAD
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return DAY_BAD
    return None


def clean_heading(heading: Any) -> str | None:
    """The heading as the page spells it ("## " added when left off), or None when empty."""
    if not isinstance(heading, str) or not heading.strip():
        return None
    text = heading.strip()
    return text if text.startswith("## ") else f"## {text}"


def _entries(text: str) -> list[dict]:
    """The page's entries in order: each its span, its heading line and its writer."""
    heads = [(m.start(), m.group(0).rstrip()) for m in _HEADING_LINE.finditer(text)]
    out = []
    for i, (start, line) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        out.append({"start": start, "end": end, "heading": line,
                    "writer": line[len("## HH:MM -- "):].strip()})
    return out


def _listed(entries: list[dict]) -> str:
    names = [f"'{e['heading']}'" for e in entries[:MAX_LISTED]]
    more = len(entries) - len(names)
    return ", ".join(names) + (f", and {more} more" if more > 0 else "")


def _pick(entries: list[dict], day: str, heading: str, occurrence: Any) -> dict:
    """The one entry *heading* names on the page for *day*, or MakeupRefused saying why."""
    if not entries:
        raise MakeupRefused(f"The diary page for {day} has no entry headings (it may have "
                            "been written by hand), so nothing was changed.")
    hits = [e for e in entries if e["heading"] == heading]
    if not hits:
        raise MakeupRefused(f"No entry on the diary page for {day} is headed '{heading}'. "
                            f"Its entries are: {_listed(entries)}.")
    if occurrence is None:
        if len(hits) > 1:
            raise MakeupRefused(f"{len(hits)} entries on the diary page for {day} are headed "
                                f"'{heading}'; send occurrence 1 to {len(hits)} to say which, "
                                "counted from the top of the page.")
        return hits[0]
    if isinstance(occurrence, bool) or not isinstance(occurrence, int) \
            or not 1 <= occurrence <= len(hits):
        raise MakeupRefused(f"The occurrence must be a whole number from 1 to {len(hits)}: "
                            f"that many entries on the page for {day} are headed '{heading}'.")
    return hits[occurrence - 1]


def _page_for(folder: str, day: str) -> Path:
    """The page for *day* in *folder*, refused when its year or month folder or the page
    itself leads outside the diary folder (nothing is made here)."""
    refusal = day_refusal(day)
    if refusal:
        raise MakeupRefused(refusal)
    root = Path(os.path.realpath(folder))
    year, month, _ = day.split("-")
    page = root / year / month / f"{day}.md"
    for step in (page.parent.parent, page.parent, page):
        if (step.exists() or step.is_symlink()) and not _inside(step, str(root)):
            raise MakeupRefused(ENTRY_LEFT_FOLDER)
    if not page.is_file():
        raise MakeupRefused(f"There is no diary page for {day}, so nothing was changed.")
    if page.stat().st_nlink > 1:   # as the appender: every page is made with one name
        raise MakeupRefused(PAGE_LINKED)
    return page


def _read_page(page: Path) -> str:
    """The page's text exactly as stored (no newline translation); a page that is not
    UTF-8 text is refused."""
    try:
        return page.read_bytes().decode("utf-8")
    except FileNotFoundError:   # removed since it was checked (its last entry deleted)
        raise MakeupRefused(f"There is no diary page for {page.stem}, so nothing was "
                            "changed.") from None
    except UnicodeDecodeError:
        raise MakeupRefused(f"The diary page {page.name} could not be read as text, so "
                            "nothing was changed.") from None


def _planned(text: str, profile: Any, day: str, heading: Any, new_text: Any,
             occurrence: Any, seen: Any = None) -> dict:
    """The change on *text*: the entry picked, its words before and after, the new page."""
    want = clean_heading(heading)
    if want is None:
        raise MakeupRefused("Send the heading of the entry to change, as the page shows it, "
                            "for example '## 14:05 -- your name'.")
    entry = _pick(_entries(text), day, want, occurrence)
    if entry["writer"] != _label(profile):
        raise MakeupRefused(f"That entry was written by {entry['writer']}, so I can't change it.")
    before = text[entry["start"]:entry["end"]]
    if isinstance(seen, str) and seen != before.rstrip():   # changed since the card showed it
        raise MakeupRefused(ENTRY_CHANGED_SINCE)
    nl = "\r\n" if "\r\n" in before else "\n"   # a CRLF page keeps CRLF in the changed entry
    after = ("" if new_text is None else
             f"{entry['heading']}{nl}{nl}{_clean_text(new_text).replace(chr(10), nl)}{nl}{nl}")
    return {"heading": entry["heading"], "before": before.rstrip(), "after": after.rstrip(),
            "post": text[:entry["start"]] + after + text[entry["end"]:]}


def preview_change(folder: str, profile: Any, day: str, heading: Any,
                   new_text: Any = None, occurrence: Any = None) -> dict:
    """``change_entry``'s checks and its before and after, with nothing written (the
    card and the refusals before it). Raises ``MakeupRefused`` as ``change_entry`` does."""
    try:
        page = _page_for(folder, day)
        return _planned(_read_page(page), profile, day, heading, new_text, occurrence)
    except OSError:
        raise MakeupRefused(PAGE_CHANGE_FAILED) from None


def change_entry(folder: str, profile: Any, day: str, heading: Any,
                 new_text: Any = None, occurrence: Any = None, seen: Any = None) -> dict:
    """Replace the words of (``new_text``) or remove (None) the one entry *heading* names
    on the page for *day*; only an entry *profile* wrote.

    Read, changed and written under the page's lock (the appender's), so the change is
    applied to the page as it is now and an entry appended meanwhile survives. Returns
    ``{"page", "heading", "before", "after", "pre", "post"}`` (``pre``/``post``: the whole
    page around the write, for the turn's Undo). Raises ``MakeupRefused``."""
    try:
        page = _page_for(folder, day)
        with _store.lock_for(page):
            pre = _read_page(page)
            plan = _planned(pre, profile, day, heading, new_text, occurrence, seen)
            if plan["post"]:
                _store.atomic_write_text(page, plan["post"], make_folder=False)
            else:
                page.unlink()   # nothing left on the page: no empty day file
    except MakeupRefused:
        raise
    except OSError:
        _log.warning("diary: changing an entry on the page for %s failed", day, exc_info=True)
        raise MakeupRefused(PAGE_CHANGE_FAILED) from None
    return {"page": str(page), "pre": pre, **plan}
