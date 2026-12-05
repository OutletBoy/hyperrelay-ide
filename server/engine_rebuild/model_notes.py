"""Model notes -- what HyperRelay tells the model, riding the person's messages.

toolsfirst S1 (turnspeed). Two kinds of note, one rule: a note rides a USER
message and is saved with the chat, so every later request replays it byte
for byte, and the top-level ``system`` prompt never changes to carry it
(a changed ``system`` misses the whole prompt cache).

1. **The clock note.** Every saved message of the person reaches the model
   starting with the time it was sent, rendered from the entry's saved
   ``timestamp`` in this PC's zone (``clock_note`` / ``with_clock_note``,
   used by ``stream_request_parser._load_chat_history``). Never from "now":
   an entry with no saved time, or one that does not parse, gets no note.
   ``system`` says so once (``SYSTEM_CLOCK_LINE``, the assembler's
   ``date_orientation`` block), and is then the same from minute to minute.

2. **The notes queue.** Any server part can tell the model something
   mid-chat: ``add_note(chat_id, text)``. The note waits on disk
   (``<chats folder>/.model-notes/<chat>.json``) until the chat's running
   answer takes its next step; then ``take_for_session`` saves the step's
   notes into the chat as ONE hidden ``ide_event`` row (type
   ``model_note``, the page never draws it) and returns the words that join
   the history -- the same words the history builder gives that row on every
   later request (``ide_event_words``). At most ``MAX_NOTES_PER_STEP`` per
   step; the rest wait for the next step and the model is told how many.
   Delivery is at least once (a note leaves the queue only after the chat
   holds it) and never twice (the row names the note ids, and a note whose id
   the chat already holds is dropped from the queue, never sent again).

The step boundary is ``steer_delivery.deliver_notes`` (called by
``agent_loop.run_agent_loop`` right after the person's steer messages). Its
event, ``NotesDelivered``, is not a ``SteerDelivered``: a note is never read
as the person's words (``confinement.auto_walls.extract_steer_text``).

Guide: docs/Master-Project-Guide/rebuild/backend/streaming/model-notes.md.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_log = logging.getLogger(__name__)

NOTES_DIRNAME = ".model-notes"
NOTE_EVENT_TYPE = "model_note"
NOTE_ROW_ROLE = "ide_event"          # hidden on every page (message-actions-registry.js)
IDE_EVENT_LABEL = "[HyperRelay -- IDE event]:"
MAX_NOTES_PER_STEP = 5
MAX_NOTE_CHARS = 4000
SYSTEM_CLOCK_LINE = (
    "Each of the person's messages starts with the date and time it was sent, in "
    "their own time zone; the newest one tells you today's date."
)

_lock = threading.Lock()
_warned: set[str] = set()      # bad timestamps already logged (one line each)
_WARNED_MAX = 256


# --------------------------------------------------------------------------- the clock note

def _to_local(dt: datetime) -> datetime:
    """*dt* in this PC's zone, by the zone's rules AT THAT INSTANT (so a
    summer message keeps its summer offset). Tests replace this hook."""
    return dt.astimezone()


def _parse(timestamp: Any) -> datetime | None:
    if not isinstance(timestamp, str) or not timestamp.strip():
        return None
    try:
        return datetime.fromisoformat(timestamp.strip())
    except ValueError:
        return None


def clock_note(timestamp: Any) -> str:
    """``[Sent <weekday>, <month> <dd>, <yyyy>, <HH:MM> <zone>]``, or "" when
    *timestamp* is absent or does not parse (one log line per bad value).
    A time earlier than the last message, or in the future, is said as
    saved: no gap or order is ever computed."""
    if timestamp is None:
        return ""
    parsed = _parse(timestamp)
    try:  # a time outside the PC's local range (Windows OSError 22, overflow) reads as unparsed
        local = _to_local(parsed) if parsed is not None else None
        if local is not None:
            return f"[Sent {local.strftime('%A, %B %d, %Y')}, {local.strftime('%H:%M %Z').strip()}]"
    except (OverflowError, OSError, ValueError):
        pass
    key = repr(timestamp)[:80]
    if key not in _warned and len(_warned) < _WARNED_MAX:
        _warned.add(key)
        _log.warning("a saved message has a timestamp that does not parse (%s); "
                     "it is sent with no clock note", key)
    return ""


def request_timestamp() -> str:
    """The request's own clock, as a saved entry would hold it (aware UTC).
    Read ONCE per request, and only for words that were never saved: they
    are never replayed, so "now" cannot rewrite history; a saved entry always
    takes its own time (``stream_request_parser._conversation``). Tests
    replace this hook."""
    return datetime.now(timezone.utc).isoformat()


def with_clock_note(text: str, timestamp: Any) -> str:
    """*text* starting with its clock note, or *text* unchanged."""
    return join_note(clock_note(timestamp), text)


def join_note(note: str, text: str) -> str:
    """*text* behind *note* (one line break), or *text* when there is none --
    the one place the note's join is spelled."""
    return f"{note}\n{text}" if note else text


# --------------------------------------------------------------------------- the notes queue

def ide_event_words(body: str) -> str:
    """The words an ``ide_event`` row reaches the model as. The history
    builder and the live delivery both call this, so they never differ."""
    return f"{IDE_EVENT_LABEL}\n{body}"


#: A line that would read as one of HyperRelay's own labels: the IDE-event label,
#: a Team attribution, a clock note, or any line-start ``[...]:`` label. Text a
#: note takes from outside (a command's output, a todo item) is escaped by
#: ``escape_labels`` so it can never pose as one. Job 7 widens this to tool results.
_LOOK_ALIKE = re.compile(r"^(\s*)\[(?=HyperRelay -- |Team --|Sent\b|[^\]\n]{0,80}\]:)",
                         re.MULTILINE)
#: Every other line break a model may read as one (the set ``str.splitlines``
#: splits on), turned into ``\n`` first so ``^`` sees the line it starts.
_OTHER_BREAKS = re.compile("\r\n|[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def escape_labels(text: str) -> str:
    """*text* with every line-start look-alike label escaped (its ``[`` becomes
    ``\\[``): the words stay, the label shape does not. Other line breaks
    (CR, VT, FF, NEL, U+2028 ...) become ``\\n`` first. The one helper every
    notes producer calls on text it did not write."""
    text = _OTHER_BREAKS.sub("\n", text) if text else text
    return _LOOK_ALIKE.sub(lambda m: m.group(1) + "\\[", text) if text else text


def _chats_dir(persist_dir) -> Path | None:
    if persist_dir is not None:
        return Path(persist_dir)
    try:
        from server.routes.shared_state import state
        folder = getattr(state, "chats_dir", None)
    except Exception:  # noqa: BLE001
        folder = None
    return Path(folder) if folder else None


def _bare_name(chat_id: Any) -> bool:
    """A chat is a file directly in the chats folder: a name with a folder
    part (either slash, ``..``, a drive) never reaches a file outside it."""
    return (isinstance(chat_id, str) and bool(chat_id) and not chat_id.startswith(".")
            and "/" not in chat_id and "\\" not in chat_id and ":" not in chat_id)


def _queue_path(folder: Path, chat_id: str) -> Path:
    return folder / NOTES_DIRNAME / (Path(chat_id).stem + ".json")


def _read_pending(path: Path) -> list[dict]:
    """The queue's well-formed notes. An unreadable file is moved aside
    (kept, never deleted) and reads as empty; malformed items are dropped.
    Each costs one log line."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        aside = path.with_name(f"{path.name}.corrupt-{uuid.uuid4().hex[:6]}")
        try:
            os.replace(path, aside)
        except OSError:
            aside = path
        _log.warning("the model-notes queue %s could not be read; kept as %s", path.name, aside.name)
        return []
    items = raw.get("notes") if isinstance(raw, dict) else None
    items = items if isinstance(items, list) else []
    good = [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)
            and isinstance(i.get("text"), str) and i["text"].strip()]
    if len(good) != len(items):
        _log.warning("%d note(s) in %s could not be read and were dropped",
                     len(items) - len(good), path.name)
    return good


def _write_pending(path: Path, chat_id: str, notes: list[dict]) -> None:
    """Atomic: a crash mid-write leaves the old queue, never half a new one."""
    if not notes:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    from server.core.file_replace import replace_waiting_for_readers
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp", prefix=".notes_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"chat_id": chat_id, "notes": notes}, handle, indent=2, ensure_ascii=False)
        replace_waiting_for_readers(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _cut(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_NOTE_CHARS:
        return text
    return f"{text[:MAX_NOTE_CHARS]} ({len(text) - MAX_NOTE_CHARS} more characters cut)"


def add_note(chat_id: str, text: Any, *, persist_dir=None, source: str = "") -> str | None:
    """Queue *text* for the model of chat *chat_id*; the note's id, or None
    when nothing was queued (empty text, no chats folder, no such chat, or
    the queue could not be saved -- logged). Safe from any thread."""
    if not isinstance(text, str) or not text.strip() or not _bare_name(chat_id):
        return None
    folder = _chats_dir(persist_dir)
    if folder is None or not (folder / chat_id).is_file():
        return None
    note = {"id": f"note_{uuid.uuid4().hex[:12]}", "text": _cut(text), "source": str(source)[:64],
            "added": datetime.now(timezone.utc).isoformat()}
    path = _queue_path(folder, chat_id)
    try:
        with _lock:
            _write_pending(path, chat_id, _read_pending(path) + [note])
    except OSError:
        _log.warning("could not queue a note for %s", chat_id, exc_info=True)
        return None
    return note["id"]


def pending_notes(chat_id: str, persist_dir=None) -> list[dict]:
    """The notes waiting for chat *chat_id*, oldest first."""
    folder = _chats_dir(persist_dir)
    if folder is None:
        return []
    with _lock:
        return _read_pending(_queue_path(folder, chat_id))


def _delivered_ids(chat_path: Path) -> set[str]:
    from server.core.chat_io import load_chat_messages
    _uuid, entries = load_chat_messages(chat_path)
    ids: set[str] = set()
    for e in entries:
        if isinstance(e, dict) and e.get("ide_event_type") == NOTE_EVENT_TYPE:
            listed = (e.get("metadata") or {}).get("note_ids")
            ids.update(i for i in listed or () if isinstance(i, str))
    return ids


def _body(notes: list[dict], waiting: int) -> str:
    lines = [f"- {n['text']}" for n in notes]
    if waiting:
        lines.append(f"({waiting} more notes come at your next step.)")
    return "\n".join(lines)


def take(chat_id: str, persist_dir=None) -> tuple[str, int] | None:
    """Deliver this step's notes for chat *chat_id*: save them into the chat
    as one hidden row and return ``(words, count)`` for the history, or None
    when nothing is delivered. The chat is saved FIRST; the queue loses the
    notes only after, so a failure anywhere keeps them (at least once), and a
    note the chat already holds is never sent again."""
    folder = _chats_dir(persist_dir)
    if folder is None or not _bare_name(chat_id):
        return None
    path, chat_path = _queue_path(folder, chat_id), folder / chat_id
    with _lock:
        notes = _read_pending(path)
        if not notes:
            return None
        if not chat_path.is_file():          # a deleted chat: its notes go with it
            _write_pending(path, chat_id, [])
            return None
        held = _delivered_ids(chat_path)
        fresh = [n for n in notes if n["id"] not in held]
        chosen, rest = fresh[:MAX_NOTES_PER_STEP], fresh[MAX_NOTES_PER_STEP:]
        if not chosen:
            _write_pending(path, chat_id, [])
            return None
        body = _body(chosen, len(rest))
        from server.engine_rebuild import ide_event_persister
        row = ide_event_persister.persist_ide_event(
            chat_id, NOTE_EVENT_TYPE, body, chats_dir=str(folder),
            metadata={"note_ids": [n["id"] for n in chosen]})
        if row is None:
            return None
        try:
            _write_pending(path, chat_id, rest)
        except OSError:
            _log.warning("the notes of %s were delivered; the queue keeps them until the "
                         "next step drops them", chat_id, exc_info=True)
    return ide_event_words(body), len(chosen)


def take_for_session(session_id) -> tuple[str, int] | None:
    """``take`` for the chat *session_id*'s answer is bound to (the binding the
    person's steer messages use). Never raises: a note that cannot be
    delivered now waits for the next step."""
    if not session_id:
        return None
    try:
        from server import chatsync_steer
        inbox = chatsync_steer.inbox_of(session_id)
        chat_id = inbox.bound_chat(str(session_id))
        if not chat_id or inbox.persist_dir is None:
            return None
        return take(chat_id, inbox.persist_dir)
    except Exception:  # noqa: BLE001
        _log.warning("model notes unavailable for this step", exc_info=True)
        return None
