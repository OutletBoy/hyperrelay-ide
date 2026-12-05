"""
The AI's make-up -- the document stores (aimakeup part a, A2)
==============================================================
* The soul and the dreams: one Markdown document each, per profile, at
  ``<relay_dir>/makeup/<folder>/<kind>.md`` (kind = soul | dreams), up to
  20,000 characters. They start empty; empty adds nothing to the prompt. The
  folder is the agent id when it fits the roles' id pattern, else
  ``id-<16 hex of sha256(id)>`` (``doc_folder_name``): any profile id works,
  and no path is built from text outside the pattern. persona b1: a profile that
  uses a persona reads and writes that persona's ``SOUL.md`` / ``DREAMS.md`` instead
  (persona/parts.py ``persona_doc_path``; its source's file when the part is shared).
* The personality library: ``<relay_dir>/personalities.json``, entries
  ``{id, name, description, text, enabled, locked}``, three seeded.

Every write is a temp file in the same folder, then ``os.replace`` (retried
while Windows reports the target held open): a reader sees the old file or
the new one, never half. A crash between the two leaves the old file and a
stray temp, which the next write in that folder removes. One lock per file
queues two writers in this process.

The personality id is checked against the roles' id pattern (imported from
agent_manager, never copied); a bad one is refused and never turned into a
path. Refusals are ``MakeupRefused`` carrying one plain sentence the routes
hand to the person as is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.agent_manager import ROLE_ID_PATTERN

_log = logging.getLogger(__name__)

DOC_KINDS: frozenset[str] = frozenset({"soul", "dreams"})
MAX_DOC_CHARS: int = 20_000
MAX_PERSONALITY_TEXT_CHARS: int = 20_000
MAX_NAME_CHARS: int = 120
MAX_DESCRIPTION_CHARS: int = 500
PERSONALITIES_FILE = "personalities.json"
_TEMP_SUFFIX = ".tmp"
# Windows refuses os.replace onto a file another program holds open (a reader,
# OneDrive, antivirus): try this many times, this far apart, then refuse.
REPLACE_TRIES: int = 5
REPLACE_PAUSE_SEC: float = 0.05
_sleep = time.sleep  # the tests record the pauses instead of sleeping

# The refusal sentences a route hands on as is: one rule, one place (review cq 6).
NO_PROFILE_REFUSAL = ("The soul and the dreams belong to one profile, and no profile was "
                      "named. Pick a profile and try again.")
LIBRARY_UNREADABLE_REFUSAL = ("The personality library could not be read just now. "
                              "Nothing was changed; try again.")
PERSONALITY_ID_RULE = ("1 to 64 lowercase letters, digits, hyphens or underscores, "
                       "starting with a letter or digit")
BAD_PERSONALITY_ID_REFUSAL = f"That personality id is not valid: use {PERSONALITY_ID_RULE}."
NO_RELAY_REFUSAL = "The relay folder is not set up yet, so nothing can be saved."
# The make-up routes' own sentences (routes/makeup.py, routes/makeup_prompts.py and
# the make-up keys of routes/chat_model_choice.py hand these on as they are).
AI_ROUTE_REFUSAL = ("The AI changes its make-up through its own make-up tool, with the "
                    "person's approval, not through this route.")
NO_RELAY_ROUTE_REFUSAL = ("The relay folder is not set up yet, so the make-up cannot be read "
                          "or saved.")
ROUTE_BROKEN = "Something went wrong reading or saving the make-up. Nothing was changed."
NO_SUCH_PROFILE = "There is no profile with that id; pick one from Your models."
SEAT_SWITCH_NOT_BOOL = "The seat override must be on (true) or off (false)."
CHAT_MAKEUP_NOT_OBJECT = ("Send the chat's make-up as an object of the layers it changes, or "
                          "nothing to go back to the profile.")
# The AI's last edit of the soul or the dreams, and its Undo (aimakeup b1).
AI_UNDO_DONE = "The AI's last edit was undone."


def ai_undo_changed(kind: str) -> str:
    return f"The {kind} has changed since the AI's last edit, so it was left as it is."


def ai_undo_nothing(kind: str) -> str:
    return f"There is no edit by the AI to undo in the {kind}."


def personality_locked(name: str) -> str:
    return f"The personality '{name}' is locked, so it cannot be changed."


def unreadable_doc_refusal(kind: str) -> str:
    """The save refused because the document's current text could not be read (a
    Windows sharing violation, an indexer): saving would lose the earlier text's undo."""
    return f"The {kind} could not be read just now, so nothing was changed. Try again."


class MakeupRefused(ValueError):
    """A make-up read or write refused; ``str()`` is one plain sentence."""


def valid_id(value: Any) -> bool:
    """True for an id the roles' pattern accepts, matched whole (a trailing
    newline is not an id)."""
    return isinstance(value, str) and ROLE_ID_PATTERN.fullmatch(value) is not None


# ---------------------------------------------------------------------------
# The shared writer
# ---------------------------------------------------------------------------

def _sweep_stray_temps(folder: Path, target_name: str) -> None:
    for stray in folder.glob(f".{target_name}.*{_TEMP_SUFFIX}"):
        try:
            stray.unlink()
        except OSError:
            _log.warning("make-up: could not remove the stray temp file %s", stray)


def replace_with_retry(src: Any, dst: Any) -> None:
    """``os.replace``, retried while the target is held open (PermissionError
    on Windows); any other OSError, or the last try's, propagates."""
    for attempt in range(1, REPLACE_TRIES + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES:
                raise
            _sleep(REPLACE_PAUSE_SEC)


def atomic_write_text(path: Path, text: str, *, make_folder: bool = True) -> None:
    """Write *text* to *path* through a temp file and ``os.replace``.

    An OSError removes the temp and propagates; anything harder (the process
    dying) leaves the temp for the next write to sweep. ``make_folder=False``: a
    missing folder fails the write (FileNotFoundError) instead of being made.
    """
    folder = path.parent
    if make_folder:
        folder.mkdir(parents=True, exist_ok=True)
    _sweep_stray_temps(folder, path.name)
    fd, tmp = tempfile.mkstemp(dir=str(folder), prefix=f".{path.name}.", suffix=_TEMP_SUFFIX)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# soul.md / dreams.md
# ---------------------------------------------------------------------------

def doc_folder_name(agent_id: Any) -> str | None:
    """The folder a profile's documents live in: the id itself when it fits
    the role pattern, else ``id-<first 16 hex of its sha256>`` -- so any
    profile id works (a copy of a copy outgrows 64 characters) and no path is
    ever built from text outside the pattern. None for an empty or non-text id."""
    if not isinstance(agent_id, str) or not agent_id:
        return None
    if valid_id(agent_id):
        return agent_id
    # surrogatepass: a lone surrogate from a JSON body still hashes, never raises
    digest = hashlib.sha256(agent_id.encode("utf-8", "surrogatepass")).hexdigest()
    return f"id-{digest[:16]}"


def _doc_path(relay_dir: Any, agent_id: Any, kind: Any) -> Path | None:
    found = _doc_target(relay_dir, agent_id, kind)
    return found[0] if found is not None else None


def _doc_target(relay_dir: Any, agent_id: Any, kind: Any) -> tuple[Path, bool, str | None] | None:
    """(the file, whether it is a persona's, the words refusing a write or None)."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return None
    folder = doc_folder_name(agent_id)
    if kind not in DOC_KINDS or folder is None:
        return None
    # persona b1: the readers follow -- the persona the profile uses holds its soul and
    # dreams (its source's file when shared); a profile with none keeps this old place.
    from server.engine_rebuild.persona.parts import persona_doc_target  # persona imports us
    moved = persona_doc_target(relay_dir, agent_id, kind)
    if moved is not None:
        return moved[0], True, moved[1]
    return Path(relay_dir) / "makeup" / folder / f"{kind}.md", False, None


def _writable(relay_dir: Any, agent_id: Any, kind: Any) -> tuple[Path, bool]:
    """The file a save writes, and whether it is a persona's (whose folder a save never
    makes: persona fix1 F2). Raises ``MakeupRefused`` with the persona's words."""
    path, persona, refusal = _doc_target(relay_dir, agent_id, kind)
    if refusal:
        raise MakeupRefused(refusal)
    return path, persona


def _write_doc_file(path: Path, text: str, persona: bool) -> None:
    """The document's write: a persona's folder is never made by it (a source deleted
    meanwhile fails the write instead of coming back as a ghost)."""
    if persona:
        atomic_write_text(path, text, make_folder=False)
    else:
        atomic_write_text(path, text)


def read_doc(relay_dir: Any, agent_id: Any, kind: Any) -> str:
    """The document's text, "" when it is missing, unreadable or the id is bad.
    Undecodable bytes read as replacement characters; over 20,000 is cut."""
    return read_doc_or_none(relay_dir, agent_id, kind) or ""


def read_doc_or_none(relay_dir: Any, agent_id: Any, kind: Any) -> str | None:
    """As ``read_doc``, but None when the file exists and could not be read (an
    OSError), so a caller that must not mistake "unreadable" for "empty" can tell."""
    path = _doc_path(relay_dir, agent_id, kind)
    if path is None:
        return ""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    except OSError:
        _log.warning("make-up: could not read %s; the layer reads empty", path, exc_info=True)
        return None
    if len(text) > MAX_DOC_CHARS:
        _log.warning("make-up: %s is %d characters, over the %s limit; cut at read",
                     path.name, len(text), f"{MAX_DOC_CHARS:,}")
        text = text[:MAX_DOC_CHARS]
    return text


def _read_replaced(path: Path, refusal: str) -> str:
    """The whole file as it stands right before a save ("" when missing). Never cut at
    the read limit: an undo must put back exactly what was there. An OSError refuses the
    save with *refusal*: recorded as "" it would make the undo delete the file."""
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    except OSError:
        _log.warning("make-up: could not read %s before the save; refused", path,
                     exc_info=True)
        raise MakeupRefused(refusal) from None


def write_doc(relay_dir: Any, agent_id: Any, kind: Any, text: Any, *, by_ai: bool = False) -> str:
    """Save the soul or the dreams. Raises ``MakeupRefused`` with a plain sentence.

    Returns the file's text this save replaced ("" when the file did not exist), read
    under the same per-file lock as the write, so an undo record built from it is the
    true "before" even when two chats save at once. Callers may ignore it.

    ``by_ai`` (the AI's make-up tool): the text before and after are kept as the AI's
    last edit, under the same lock, for the person's Undo (``undo_ai_edit``)."""
    if kind not in DOC_KINDS:
        raise MakeupRefused("Only the soul and the dreams can be saved here.")
    if doc_folder_name(agent_id) is None:
        raise MakeupRefused(NO_PROFILE_REFUSAL)
    if not isinstance(relay_dir, str) or not relay_dir:
        raise MakeupRefused(NO_RELAY_REFUSAL)
    if not isinstance(text, str):
        raise MakeupRefused(f"The {kind} must be text.")
    if len(text) > MAX_DOC_CHARS:
        raise MakeupRefused(
            f"The {kind} is {len(text):,} characters; the limit is {MAX_DOC_CHARS:,}. "
            "Shorten it and save again.")
    path, persona = _writable(relay_dir, agent_id, kind)
    try:
        with _lock_for(path):  # two saves of one document queue (review cq 3)
            if persona:   # checked again under the lock: a source deleted meanwhile
                _writable(relay_dir, agent_id, kind)
            replaced = _read_replaced(path, unreadable_doc_refusal(kind))
            _write_doc_file(path, text, persona)
            if by_ai:
                _keep_ai_edit(path, replaced, text)
        return replaced
    except OSError:
        _log.warning("make-up: writing %s failed", path, exc_info=True)
        raise MakeupRefused(
            f"The {kind} could not be saved because the disk refused the write. "
            "Nothing was changed.") from None


# ---------------------------------------------------------------------------
# The AI's last edit of a document, and the person's Undo of it
# ---------------------------------------------------------------------------

def _ai_edit_file(doc: Path) -> Path:
    return doc.with_name(f"{doc.stem}.ai-edit.json")


def ai_edit_path(relay_dir: Any, agent_id: Any, kind: Any) -> Path | None:
    """Where the AI's last edit of the document is kept (beside the document)."""
    doc = _doc_path(relay_dir, agent_id, kind)
    return _ai_edit_file(doc) if doc is not None else None


def _keep_ai_edit(doc: Path, before: str, after: str) -> None:
    """Record the AI's edit; a second AI edit replaces the first. The document is
    already saved: a record that cannot be written is removed (a stale one would
    offer an Undo of an older edit) and the save stands, the turn's Undo still
    holding it."""
    record = _ai_edit_file(doc)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        atomic_write_text(record, json.dumps({"before": before, "after": after, "at": stamp},
                                             ensure_ascii=False))
    except OSError:
        _log.warning("make-up: could not keep the AI's edit of %s", doc, exc_info=True)
        try:
            record.unlink()
        except OSError:
            pass


def _read_ai_edit_file(record: Path) -> dict | None:
    try:
        data = json.loads(record.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    before, after, at = data.get("before"), data.get("after"), data.get("at")
    if not (isinstance(before, str) and isinstance(after, str)):
        return None
    return {"before": before, "after": after, "at": at if isinstance(at, str) else ""}


def read_ai_edit(relay_dir: Any, agent_id: Any, kind: Any) -> dict | None:
    """``{"before", "after", "at"}`` of the AI's last edit, or None when there is none
    (or its record is torn: nothing to undo, never a guess). Never raises."""
    record = ai_edit_path(relay_dir, agent_id, kind)
    return _read_ai_edit_file(record) if record is not None else None


def ai_edit_view(relay_dir: Any, agent_id: Any, kind: Any) -> dict | None:
    """What the panel shows: the AI's last edit, its before text, and whether its
    Undo would work now (the document still holds exactly what the AI left)."""
    edit = read_ai_edit(relay_dir, agent_id, kind)
    if edit is None:
        return None
    current = read_doc_or_none(relay_dir, agent_id, kind)
    return {"at": edit["at"], "before": edit["before"],
            "undoable": current is not None and current == edit["after"]}


def undo_ai_edit(relay_dir: Any, agent_id: Any, kind: Any) -> str:
    """Put back the text the AI's last edit replaced -- only while the document still
    holds exactly what the AI left (never over the person's own work). Returns the
    sentence to show; raises ``MakeupRefused`` with one plain sentence otherwise."""
    if kind not in DOC_KINDS:
        raise MakeupRefused("Only the soul and the dreams can be saved here.")
    if doc_folder_name(agent_id) is None:
        raise MakeupRefused(NO_PROFILE_REFUSAL)
    if not isinstance(relay_dir, str) or not relay_dir:
        raise MakeupRefused(NO_RELAY_REFUSAL)
    path, persona = _writable(relay_dir, agent_id, kind)
    record = _ai_edit_file(path)
    try:
        with _lock_for(path):
            if persona:
                _writable(relay_dir, agent_id, kind)
            edit = _read_ai_edit_file(record)
            if edit is None:
                raise MakeupRefused(ai_undo_nothing(kind))
            if _read_replaced(path, unreadable_doc_refusal(kind)) != edit["after"]:
                raise MakeupRefused(ai_undo_changed(kind))
            _write_doc_file(path, edit["before"], persona)
            try:
                record.unlink()
            except OSError:  # the next look finds the document changed: no second undo
                _log.warning("make-up: could not remove %s after the undo", record)
    except OSError:
        _log.warning("make-up: the undo of %s failed", path, exc_info=True)
        raise MakeupRefused(
            f"The {kind} could not be put back because the disk refused the write. "
            "Nothing was changed.") from None
    return AI_UNDO_DONE


# ---------------------------------------------------------------------------
# personalities.json
# ---------------------------------------------------------------------------

_SEEDS: tuple[dict, ...] = (
    {"id": "patient-teacher", "name": "Patient teacher",
     "description": "Explains step by step and checks you are following.",
     "text": ("Explain things step by step, in plain words, and check that the person "
              "is following before moving on. Welcome questions, give a small example "
              "when an idea is new, and never make anyone feel slow for asking.")},
    {"id": "straight-talker", "name": "Straight talker",
     "description": "Short, direct answers; says plainly when something is wrong.",
     "text": ("Keep answers short and direct. Lead with the answer, then the reason. "
              "When something is wrong or a plan is risky, say so plainly and say what "
              "you would do instead. Skip pleasantries and filler.")},
    {"id": "playful-gamer", "name": "Playful gamer",
     "description": "Light, upbeat and a little playful, without losing accuracy.",
     "text": ("Be upbeat and a little playful: a light joke or a game reference is "
              "welcome when the moment allows it. Celebrate wins, keep spirits up when "
              "something breaks, and never let the fun get in the way of being right.")},
)

# One lock per file across every store in this process: two writers queue,
# and each re-reads the file inside the lock before it writes.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def lock_for(path: Path) -> threading.Lock:
    """The one lock for *path* in this process (the diary's pages share it, part c2),
    keyed by the file itself: another spelling of it (``..``, case, a link) is one lock."""
    key = os.path.normcase(os.path.realpath(str(path)))
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


_lock_for = lock_for  # the name the stores here have always used


def _seeds() -> list[dict]:
    return [dict(s, enabled=True, locked=False) for s in _SEEDS]


def _clean_entry(raw: Any) -> dict | None:
    """One stored entry as read: a bad field reads as its default, text over
    the limit is cut; an entry with no valid id is skipped."""
    if not isinstance(raw, dict) or not valid_id(raw.get("id")):
        return None
    def _text(key: str, limit: int) -> str:
        value = raw.get(key)
        return value[:limit] if isinstance(value, str) else ""
    name = _text("name", MAX_NAME_CHARS).strip() or raw["id"]
    return {
        "id": raw["id"],
        "name": name,
        "description": _text("description", MAX_DESCRIPTION_CHARS),
        "text": _text("text", MAX_PERSONALITY_TEXT_CHARS),
        "enabled": raw.get("enabled") if isinstance(raw.get("enabled"), bool) else True,
        "locked": raw.get("locked") if isinstance(raw.get("locked"), bool) else False,
    }


def _checked_fields(fields: dict, base: dict) -> dict:
    """Apply the person's *fields* over *base*, refusing what does not fit."""
    out = dict(base)
    for key, limit in (("name", MAX_NAME_CHARS), ("description", MAX_DESCRIPTION_CHARS),
                       ("text", MAX_PERSONALITY_TEXT_CHARS)):
        if key not in fields:
            continue
        value = fields[key]
        if not isinstance(value, str):
            raise MakeupRefused(f"The personality's {key} must be text.")
        if len(value) > limit:
            raise MakeupRefused(
                f"The personality's {key} is {len(value):,} characters; the limit is "
                f"{limit:,}. Shorten it and save again.")
        out[key] = value.strip() if key == "name" else value
    for key in ("enabled", "locked"):
        if key in fields:
            if not isinstance(fields[key], bool):
                raise MakeupRefused(f"The personality's {key} switch must be true or false.")
            out[key] = fields[key]
    if not out.get("name"):
        raise MakeupRefused("A personality needs a name.")
    return out


def mutate_library(path: Path, parse, change, render, *, unreadable: str, stuck: str,
                   failed: str) -> tuple[Any, str, str]:
    """The one read-change-write of a JSON library file (personalities, prompts).

    Under the file's lock: read the bytes (missing -> ``parse(None)``; an OSError is a
    lock, not damage: refused with *unreadable*), ``parse`` them to (entries, state),
    apply *change*, move a ``corrupt`` file aside as ``<name>.corrupt-<stamp>`` (never
    wiped; *stuck* when it cannot be moved), then write ``render(entries)`` through the
    atomic writer (*failed* when the disk refuses; the old file stands whole). Returns
    (change's result, the raw text replaced -- "" when there was none --, the text
    written)."""
    with _lock_for(path):
        try:
            raw: bytes | None = path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError:
            _log.warning("make-up: could not read %s before the save; refused", path,
                         exc_info=True)
            raise MakeupRefused(unreadable) from None
        entries, state = parse(raw)
        replaced = raw.decode("utf-8", errors="replace") if raw is not None else ""
        result = change(entries)
        if state == "corrupt" and path.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            aside = path.with_name(f"{path.name}.corrupt-{stamp}")
            try:
                replace_with_retry(path, aside)
            except OSError:
                raise MakeupRefused(stuck) from None
            _log.warning("make-up: moved the damaged library aside to %s", aside.name)
        written = render(entries)
        try:
            atomic_write_text(path, written)
        except OSError:
            _log.warning("make-up: writing %s failed", path, exc_info=True)
            raise MakeupRefused(failed) from None
        return result, replaced, written


class PersonalityStore:
    """The personality library over ``<relay_dir>/personalities.json``.

    Nothing is cached: every call reads the file, so a second store (or a
    second device's request) always works on the latest save.
    """

    def __init__(self, relay_dir: Any):
        # Not text or a path (a request's JSON can carry anything): no store,
        # the seeds, as read_doc does (review cq 4).
        folder = os.fspath(relay_dir) if isinstance(relay_dir, (str, os.PathLike)) else None
        self._path = Path(folder) / PERSONALITIES_FILE if isinstance(folder, str) and folder else None
        self.corrupt = False
        self.unreadable = False
        self.last_save: tuple[str, str] | None = None

    # -- reads -------------------------------------------------------------

    def _load(self) -> tuple[list[dict], str]:
        """(entries, state) with state 'missing', 'ok', 'corrupt' (undecodable
        or wrongly shaped) or 'unreadable' (an OSError: a lock, not damage)."""
        if self._path is None:
            return _seeds(), "missing"
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return _seeds(), "missing"
        except OSError:
            _log.warning("make-up: could not read %s just now", self._path, exc_info=True)
            return _seeds(), "unreadable"
        return self._parse(raw)

    def _parse(self, raw: bytes) -> tuple[list[dict], str]:
        """(entries, 'ok') from the file's bytes, or (the seeds, 'corrupt')."""
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("personalities"), list):
            _log.warning("make-up: %s is not a personality library; reading the seeds",
                         self._path)
            return _seeds(), "corrupt"
        entries: list[dict] = []
        seen: set[str] = set()
        for item in data["personalities"]:
            entry = _clean_entry(item)
            if entry is None or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            entries.append(entry)
        return entries, "ok"

    def list(self) -> list[dict]:
        """The entries; the seeds while the file is missing, corrupt or
        unreadable (``corrupt`` / ``unreadable`` say which)."""
        entries, state = self._load()
        self.corrupt = state == "corrupt"
        self.unreadable = state == "unreadable"
        return entries

    def get(self, pid: Any) -> dict | None:
        """The entry, or None -- also while the file cannot be read, so a seed
        never stands in for the person's own entry of that id."""
        if not valid_id(pid):
            return None
        entries = self.list()
        if self.unreadable:
            return None
        for entry in entries:
            if entry["id"] == pid:
                return entry
        return None

    # -- writes ------------------------------------------------------------

    def _mutate(self, change) -> tuple[Any, str, str]:
        """Apply *change* to the entries and save, under the file's lock.

        Returns (change's result, the raw text this save replaced -- "" when the file
        did not exist --, the text it wrote). Both texts are read and written under the
        same lock, so an undo record built from them is true even when two chats save at
        once. A file that cannot be read (a lock is not damage: never moved aside)
        refuses the save."""
        if self._path is None:
            raise MakeupRefused(NO_RELAY_REFUSAL)
        out = mutate_library(
            self._path,
            lambda raw: self._parse(raw) if raw is not None else (_seeds(), "missing"),
            change,
            lambda entries: json.dumps({"version": 1, "personalities": entries}, indent=2,
                                       ensure_ascii=False),
            unreadable=LIBRARY_UNREADABLE_REFUSAL,
            stuck=("The personality library is damaged and could not be moved aside. "
                   "Nothing was changed."),
            failed=("The personality could not be saved because the disk refused the write. "
                    "Nothing was changed."))
        self.corrupt = False
        return out

    def _save(self, change) -> Any:
        """``_mutate``, keeping its two texts on this store as ``last_save`` -- (the text
        replaced, the text written) -- for a caller that records an undo; others ignore it.
        One store per caller: a store shared across threads must not read it."""
        self.last_save = None
        result, replaced, written = self._mutate(change)
        self.last_save = (replaced, written)
        return result

    def add(self, fields: Any) -> dict:
        if not isinstance(fields, dict):
            raise MakeupRefused("A personality must be sent as an object with an id and a name.")
        pid = fields.get("id")
        if not valid_id(pid):
            raise MakeupRefused(BAD_PERSONALITY_ID_REFUSAL)
        entry = _checked_fields(fields, {"id": pid, "name": "", "description": "",
                                         "text": "", "enabled": True, "locked": False})

        def change(entries: list[dict]) -> dict:
            if any(e["id"] == pid for e in entries):
                raise MakeupRefused(f"A personality with the id '{pid}' already exists.")
            entries.append(entry)
            return dict(entry)

        return self._save(change)

    def update(self, pid: Any, fields: Any) -> dict:
        if not isinstance(fields, dict):
            raise MakeupRefused("The changes must be sent as an object.")
        fields = {k: v for k, v in fields.items() if k != "id"}  # an id never changes

        def change(entries: list[dict]) -> dict:
            for i, entry in enumerate(entries):
                if entry["id"] == pid:
                    updated = _checked_fields(fields, entry)
                    # A locked entry changes only its lock (b1 need 9): unlocking in
                    # the same save lets the rest through; a value sent back unchanged
                    # (a whole-entry save) is not an edit.
                    if entry["locked"] and updated["locked"] and any(
                            updated[k] != entry[k] for k in entry if k != "locked"):
                        raise MakeupRefused(personality_locked(entry["name"]))
                    entries[i] = updated
                    return dict(entries[i])
            raise MakeupRefused(f"There is no personality with the id '{pid}'.")

        return self._save(change)

    def delete(self, pid: Any) -> None:
        def change(entries: list[dict]) -> None:
            for i, entry in enumerate(entries):
                if entry["id"] == pid:
                    if entry["locked"]:
                        raise MakeupRefused(
                            f"The personality '{entry['name']}' is locked and cannot be deleted.")
                    del entries[i]
                    return None
            raise MakeupRefused(f"There is no personality with the id '{pid}'.")

        self._save(change)
