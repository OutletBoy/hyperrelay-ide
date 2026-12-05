"""work_store.py -- a chat's work: its todo list, its background tasks, one snapshot.

toolsfirst S3 (bgrun; the server side of S4's work panel). Plan:
docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md ("S3 bgrun").
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

- **The todo list** ``todo_write`` keeps is stored per chat beside the chat
  (``<chats folder>/.work/<chat uuid>.todos.json``, keyed by the chat's uuid,
  never its file name, so a rename keeps it and two projects' same-named chats
  never share it): it survives a reload and a restart and is deleted with the
  chat. Every write goes through a temp file
  with a unique name and an atomic replace (A-12: the old fixed temp name let
  two writers collide); the last whole write wins.
- **The reminder.** On a person's message (``task_runners.wire_session``) the
  open items reach the AI as ONE note through S1's channel, only when the open
  list changed since the last reminder; never ``system``.
- **The snapshot** (``server/routes/work.py``) is a chat's todos and tasks in
  one read: the truth after a reload or a missed event.
- **``work_changed``** -- every change to a chat's todos or tasks records one
  chatsync event, so both devices redraw. A failed record or broadcast never
  loses the change: the store is written first.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = ["delete_chat", "delete_chat_work", "load_todos", "notify", "remind_open_todos",
           "save_todos", "snapshot", "todos_path"]

WORK_DIRNAME = ".work"
#: The open items one reminder lists, within the note cap (model_notes.MAX_NOTE_CHARS).
REMINDER_MAX_CHARS = 3000


def todos_path(chats_dir, chat_uuid: str) -> Path:
    return Path(chats_dir) / WORK_DIRNAME / (_safe(chat_uuid) + ".todos.json")


def _reminded_path(chats_dir, chat_uuid: str) -> Path:
    return Path(chats_dir) / WORK_DIRNAME / (_safe(chat_uuid) + ".reminded")


def _safe(chat_uuid: str) -> str:
    """A uuid as one plain file name part (a uuid read from a chat file is
    data, never a path)."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(chat_uuid))[:200] or "_"


def _uuid(chats_dir, chat: str) -> Optional[str]:
    from server.engine_rebuild import chat_ref
    ref = chat_ref.ref_of(str(chats_dir), chat) if chats_dir else None
    return ref.uuid if ref is not None else None


def _atomic_write(path: Path, text: str) -> None:
    from server.core.file_replace import replace_waiting_for_readers
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        replace_waiting_for_readers(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_todos(chats_dir, chat: str, todos: list) -> None:
    """Replace chat *chat*'s todo list (raises ``OSError`` when it cannot be
    saved, or the chat has no uuid yet), then record ``work_changed``."""
    chat_uuid = _uuid(chats_dir, chat)
    if chat_uuid is None:
        raise OSError(f"the chat {chat} has no id to keep a todo list under")
    _atomic_write(todos_path(chats_dir, chat_uuid),
                  json.dumps({"chat": chat, "todos": todos}, ensure_ascii=False))
    notify(chats_dir, chat, {"what": "todos"})


def load_todos(chats_dir, chat: str) -> list:
    """Chat *chat*'s todo list; [] when there is none or it cannot be read
    (one log line)."""
    chat_uuid = _uuid(chats_dir, chat)
    if chat_uuid is None:
        return []
    path = todos_path(chats_dir, chat_uuid)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw["todos"]
        if not isinstance(items, list):
            raise ValueError("todos is not a list")
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        _log.warning("the todo list of %s could not be read; it reads as empty", chat)
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("content"), str)]


def _open_items(todos: list) -> list:
    return [t for t in todos if t.get("status") != "completed"]


def _signature(items: list) -> str:
    blob = json.dumps([[i.get("id"), i.get("content"), i.get("status")] for i in items],
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _reminder_text(items: list) -> str:
    from server.engine_rebuild.model_notes import escape_labels
    head = f"Your todo list for this chat has {len(items)} open item(s):"
    lines: list = []
    used = len(head)
    for n, item in enumerate(items):
        status = "in progress" if item.get("status") == "in_progress" else "pending"
        line = f"- ({status}) {escape_labels(' '.join(str(item.get('content', '')).split()))}"
        if used + len(line) + 1 > REMINDER_MAX_CHARS:
            lines.append(f"({len(items) - n} more open items)")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join([head, *lines])


def remind_open_todos(chats_dir, chat: str) -> Optional[str]:
    """Queue one note naming chat *chat*'s open items, when the open list
    changed since the last reminder; the note id, or None. Never raises."""
    try:
        chat_uuid = _uuid(chats_dir, chat)
        if chat_uuid is None:
            return None
        items = _open_items(load_todos(chats_dir, chat))
        marker = _reminded_path(chats_dir, chat_uuid)
        sig = _signature(items) if items else ""
        try:
            last = marker.read_text(encoding="utf-8").strip()
        except OSError:
            last = ""
        if sig == last:
            return None
        note_id = None
        if items:
            from server.engine_rebuild import model_notes
            note_id = model_notes.add_note(chat, _reminder_text(items), persist_dir=str(chats_dir),
                                           source="todos")
            if note_id is None:
                return None                      # not queued: remind again next time
        _atomic_write(marker, sig)
        return note_id
    except Exception:          # noqa: BLE001 -- a reminder never breaks the message
        _log.warning("the todo reminder of %s could not be made", chat, exc_info=True)
        return None


def delete_chat(chats_dir, chat_uuid: str) -> None:
    """Chat *chat_uuid* was deleted: its todo list and reminder mark go with it."""
    for path in (todos_path(chats_dir, chat_uuid), _reminded_path(chats_dir, chat_uuid)):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            _log.warning("could not delete %s", path.name, exc_info=True)


def delete_chat_work(chat_uuid, chats_dir, relay_dir) -> None:
    """The person deleted the chat *chat_uuid* of *chats_dir*
    (server/routes/chat.py): its background tasks end with no end note and are
    forgotten, its todo list is deleted. Never raises; a chat with no uuid had
    no work."""
    if not chat_uuid or not chats_dir:
        return
    from server.engine_rebuild import bg_tasks
    bg_tasks.delete_chat_tasks(chats_dir, chat_uuid, relay_dir)
    delete_chat(chats_dir, chat_uuid)


def snapshot(chats_dir, chat: str, relay_dir=None) -> Optional[dict]:
    """Chat *chat*'s todos and tasks, or None when there is no such chat."""
    if not chats_dir or not (Path(chats_dir) / chat).is_file():
        return None
    from server.engine_rebuild import bg_tasks, chat_ref
    ref = chat_ref.ref_of(str(chats_dir), chat)
    reg = bg_tasks.instance(relay_dir)
    tasks = reg.list_for_chat(ref) if reg is not None and ref is not None else []
    return {"chat": chat, "todos": load_todos(chats_dir, chat), "tasks": tasks}


def notify(chats_dir, chat: str, payload: dict) -> None:
    """Record one ``work_changed`` event for chat *chat* (both devices redraw
    from it). Never raises: the change is already saved."""
    try:
        from server import chatsync
        chatsync.record_mutation(chatsync.normalize_chat_id(chat), "work_changed", payload,
                                 persist_dir=str(chats_dir))
    except Exception:          # noqa: BLE001
        _log.warning("the work_changed event of %s could not be recorded", chat, exc_info=True)
