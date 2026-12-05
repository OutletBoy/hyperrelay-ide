"""IDE-runtime event persistence for the Rebuild engine.

Provides a single reusable helper that writes an ide_event-roled message
to a chat JSON file using atomic write semantics. Callers supply the event
category, a human-readable body, and optional structured metadata; this
module handles file I/O and returns the new message identifier.

The ``event_type`` parameter is opaque at the persistence layer: the helper
stores whatever string the caller passes. Schema validation (which event
categories are recognized, what metadata fields each one requires) is the
caller's responsibility -- keeping the persister free of category-specific
branching means new event categories land as a documentation change here
plus a callsite addition in the route, with no code edit to this module.

Recognized event categories (all written verbatim to ``ide_event_type``):

  - ``revert`` -- single per-card file revert (entrenched since Hotfix-9
    at ``0eba2e5``; metadata: ``{"path": str, "edit_id": str, ...}``).
  - ``fork`` -- chat-only truncation, files preserved (Sprint 12 Variant
    1; metadata: ``{"scope": "fork", "affected_files": null,
    "discarded_messages": {...}}``).
  - ``rewind`` -- file-only revert batch, chat preserved (Sprint 12
    Variant 2; metadata: ``{"scope": "rewind", "affected_files": [...],
    "discarded_messages": null}``).
  - ``fork_and_rewind`` -- combined chat truncation + file revert (Sprint
    12 Variant 3; metadata: ``{"scope": "fork_and_rewind",
    "affected_files": [...], "discarded_messages": {...}}``).

Composite payload schema for ``fork`` / ``rewind`` / ``fork_and_rewind``
is defined in the spec at
``docs/superpowers/specs/2026-05-07-turn-and-chat-revert-design.md`` Section
5.2 and the guide at
``docs/Master-Project-Guide/rebuild/backend/ide-event-persister.md``.

Intended consumers:
  - server.routes.engine_rebuild_revert (all four categories)
  - Future: un-revert, workspace-switch, autosave events

Concurrency: the read-load + append + atomic-write critical section
acquires the per-chat-file lock from
``server.engine_rebuild.chat_file_lock`` so a concurrent streaming-
response writer or a concurrent chat-truncation cannot race with this
function and clobber the appended event.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock

_log = logging.getLogger(__name__)


def persist_ide_event(
    chat_filename: str,
    event_type: str,
    text: str,
    *,
    metadata: dict | None = None,
    chats_dir: str | None = None,
) -> str | None:
    """Append an ide_event record to the specified chat file and return the new message id.

    The caller provides a short event category label, a plain-text description
    of what occurred, and any additional structured fields. The function
    attaches a timestamp, derives a turn counter from the existing message
    history, writes the message atomically (temp file then rename), and
    returns the newly assigned message id.

    When the target directory is absent or an I/O error occurs, the function
    logs a warning and returns None. It does NOT raise -- the calling route
    should treat event persistence as best-effort bookkeeping that must never
    block or fail the primary action.

    Parameters
    ----------
    chat_filename:
        Basename of the chat JSON file (e.g. ``"diffview3.json"``).
    event_type:
        Short category label for this event class (e.g. ``"revert"``).
    text:
        Human-readable description of the event. Stored WITHOUT any
        attribution prefix; the history-builder adds the prefix at
        prompt-assembly time (Task 3 of this slice).
    metadata:
        Optional mapping of supplementary fields (path, edit_id, etc.).
        A defensive copy is stored so caller mutations after the call
        cannot alter the persisted record.
    chats_dir:
        Absolute path to the directory that holds chat files. When omitted,
        defaults to ``state.chats_dir``.

    Returns
    -------
    str | None
        The ``id`` field of the newly appended message on success, or
        ``None`` when persistence was skipped or failed.
    """
    # Deferred import: top-level `from server.routes.shared_state import state`
    # would trigger a circular import via routes/__init__ -> engine_rebuild_revert
    # -> back to this module while it is still loading. Resolving state at call
    # time is safe because the routes package is fully initialized by the time
    # any caller actually invokes persist_ide_event at runtime.
    if chats_dir is not None:
        resolved_dir = chats_dir
    else:
        from server.routes.shared_state import state
        resolved_dir = state.chats_dir
    chat_path = Path(resolved_dir) / chat_filename

    if not chat_path.parent.exists():
        _log.warning(
            "ide_event_persister: chat directory absent, skipping persistence (%s)",
            chat_path.parent,
        )
        return None

    # Serialize the read-modify-write cycle against any concurrent
    # writer for the same chat file. The acquire span covers load,
    # append, and atomic rename so a streaming-side persist or a
    # truncation that lands between our read and our rename cannot be
    # lost to our rewrite.
    with _acquire_chat_lock(str(chat_path)):
        # Load existing history through the chat_io chokepoint: tolerates the
        # wrapped {chat_uuid, messages} envelope AND the legacy bare array and
        # never raises on a bad read (fail-safe -> (None, [])).
        chat_uuid, messages = load_chat_messages(chat_path)

        # Derive turn_id from the most recent message that carries one.
        # IDE events are attached to the current turn and do NOT advance the counter.
        current_turn = 0
        for msg in reversed(messages):
            if "turn_id" in msg:
                current_turn = msg["turn_id"]
                break

        event_msg: dict = {
            "id": f"sys_{uuid4().hex[:12]}",
            "role": "ide_event",
            "ide_event_type": event_type,
            "author": "HyperRelay",
            "content": [{"type": "text", "text": text}],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "turn_id": current_turn,
            "metadata": dict(metadata) if metadata else {},
        }
        messages.append(event_msg)

        # Persist through the chat_io chokepoint: format-preserving (keeps the
        # chat_uuid when the chat is wrapped) + atomic (temp file + os.replace,
        # owned by chat_io). Event persistence is best-effort: never raise on a
        # write failure -- log and return None so the primary action proceeds.
        try:
            save_chat_messages(chat_path, chat_uuid, messages)
        except OSError as exc:
            _log.warning(
                "ide_event_persister: write failed for %s -- event not persisted (%s)",
                chat_path.name,
                exc,
            )
            return None
        _log.info(
            "ide_event_persister: appended %s event to %s (msg_id=%s)",
            event_type,
            chat_path.name,
            event_msg["id"],
        )
        return event_msg["id"]
