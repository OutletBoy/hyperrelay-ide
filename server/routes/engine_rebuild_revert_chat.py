"""Chat-content revert legs extracted from ``engine_rebuild_revert``.

S1a.2c (CQ I1, S1a.2b review 2026-06-11): the chat-history-only operations --
the single-message delete endpoint and the OG-revert in-place chat reset -- are
decomposed out of the oversized ``engine_rebuild_revert`` module. Both serialize
on the chat-file lock (registry A) and route their I/O through the ``chat_io``
chokepoint. This is a PURE MOVE: behavior is byte-identical to the prior inline
versions.

Import shape (no cycle): this module imports the two shared error/path helpers
from ``engine_rebuild_revert`` at module top; the parent imports THIS module only
via deferred (call-time) imports at its two call sites, so neither module
re-enters the other mid-load.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.routes.handler_utils import read_json_body, send_json_response

_log = logging.getLogger(__name__)


def reset_chat_in_place(chat_path) -> None:
    """Empty a chat's MESSAGES while preserving its IDENTITY (uuid).

    Used by OG Revert when the anchor is the very first message, so the entire
    chat history is discarded. The truncator rejects a negative
    ``retain_through_index``, so the chat is cleared directly here -- under the
    same per-file lock (registry A) the truncator acquires, so a concurrent
    streaming-side writer cannot interleave.
    """
    with _acquire_chat_lock(chat_path):
        # Reset empties MESSAGES, not IDENTITY: read the on-disk uuid
        # (if any) and write it back wrapped via the chat_io chokepoint.
        disk_uuid, _ = load_chat_messages(chat_path)
        save_chat_messages(chat_path, disk_uuid, [])


def _handle_delete_message(handler) -> bool:
    """POST /api/engine-rebuild/revert/delete-message

    Removes a single message from the chat JSON by its persistent id.
    Pure chat-history cleanup -- does NOT revert any file edits.

    Request body: { chat_file: str, message_id: str }
    Response:     { ok: true, new_history_length: int }
    """
    # _send_err + _resolve_chats_dir stay owned by engine_rebuild_revert (shared
    # with the preview/execute handlers). Import them at CALL time so they resolve
    # through the parent module's live attributes -- preserving test patchability
    # (mock.patch.object(engine_rebuild_revert, "_resolve_chats_dir", ...)) and
    # avoiding any import cycle.
    from server.routes.engine_rebuild_revert import _resolve_chats_dir, _send_err

    data = read_json_body(handler)
    if data is None:
        return True

    chat_file = data.get("chat_file") if isinstance(data, dict) else None
    message_id = data.get("message_id") if isinstance(data, dict) else None

    if not isinstance(chat_file, str) or not chat_file:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'chat_file'.", status=400,
        )
    if not isinstance(message_id, str) or not message_id:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'message_id'.", status=400,
        )

    chats_dir = _resolve_chats_dir()
    chat_path = str(Path(chats_dir) / chat_file)

    if not os.path.exists(chat_path):
        return _send_err(
            handler, code="chat_not_found",
            error="Chat file does not exist.", status=404,
        )

    try:
        with _acquire_chat_lock(chat_path):
            # Route the read through the chat_io chokepoint so the wrapped
            # {chat_uuid, messages} envelope is tolerated and its uuid captured
            # for a format-preserving rewrite (entries is always a list).
            chat_uuid, entries = load_chat_messages(chat_path)

            kept = [e for e in entries if not (isinstance(e, dict) and e.get("id") == message_id)]
            if len(kept) == len(entries):
                return _send_err(
                    handler, code="message_not_found",
                    error="Message id not found in chat history.", status=404,
                )

            save_chat_messages(chat_path, chat_uuid, kept)

        try:
            from server.chatsync import record_mutation
            record_mutation(
                chat_file,
                "message_deleted",
                {"message_id": message_id},
                persist_dir=chats_dir,
            )
        except Exception as exc:  # noqa: BLE001 -- other window still has pollHistory
            _log.warning("delete-message chatsync emit failed (%s)", exc)

        send_json_response(handler, {
            "ok": True,
            "new_history_length": len(kept),
        }, status=200)
        return True

    except Exception as exc:
        _log.exception("delete-message unexpected failure")
        return _send_err(
            handler, code="internal",
            error=f"Internal server error: {type(exc).__name__}", status=500,
        )
