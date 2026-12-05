"""answer_chats.py -- the chat each answer belongs to, for EVERY answer (sbsfix-a).

Plan: docs/PLANS/ide-product/2026-12-02-sbsfix-a-the-dev-server-task-runs.md (B).
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md ("Which chat an
answer belongs to").

The steer binding (``chatsync_steer.bind``) names an answer's chat only while
that answer OWNS the chat's hold, which only a send through ``/api/send`` (or
a Continue) takes. Regenerate, Edit and Resume stream with no hold, so they
were bound to no chat and a background run in them was refused ("no chat is
bound to it"). Every stream does name its chat, though: the stream route
calls ``task_runners.wire_session`` once per answer with the session and the
chat, and that is where this note is made.

``bg_tasks.chat_of_session`` reads the steer binding first and this note
second; either way the chat file must carry its uuid on disk
(``chat_ref.ref_of``), or the run is refused with the same words as before.

In memory only: a server restart forgets the notes, and the next answer in
the chat makes its note again before any tool call. Bounded: the most recent
``MAX_SESSIONS`` sessions are kept (one session per chat in the page's use).
Never raises.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = ["MAX_SESSIONS", "chat_of", "count", "note"]

#: The most sessions whose chat is remembered; the oldest is dropped first.
MAX_SESSIONS = 512

_notes: "OrderedDict[str, tuple[str, str]]" = OrderedDict()
_lock = threading.Lock()


def note(session_id, chats_dir, chat) -> None:
    """Remember that the answer *session_id* belongs to *chat* in the chats
    folder *chats_dir*. A missing or malformed part is not noted (the lookup
    then finds nothing and the run is refused). Never raises."""
    try:
        if not (isinstance(session_id, str) and session_id and isinstance(chats_dir, str)
                and chats_dir and isinstance(chat, str) and chat):
            return
        with _lock:
            _notes[session_id] = (chats_dir, chat)
            _notes.move_to_end(session_id)
            while len(_notes) > MAX_SESSIONS:
                _notes.popitem(last=False)
    except Exception:          # noqa: BLE001
        _log.warning("the chat of this answer could not be noted", exc_info=True)


def chat_of(session_id) -> Optional[tuple]:
    """``(chats_dir, chat_file)`` noted for *session_id*, or None."""
    if not isinstance(session_id, str) or not session_id:
        return None
    with _lock:
        return _notes.get(session_id)


def count() -> int:
    with _lock:
        return len(_notes)


def _forget_for_tests() -> None:
    with _lock:
        _notes.clear()
