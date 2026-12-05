"""
Rebuild Engine Route -- Time-Travel revert-last surface.

Handles: POST /api/engine-rebuild/revert/last

Given a (session_id, path) pair, locates the most recent FileEditRecord in
the process-level EditLog, verifies the file's current on-disk content
still matches the post-mutation hash captured at commit time, then
atomically writes the recorded pre-content payload back to disk and
removes the consumed record. The hash check is the structural guardrail
that prevents the revert from clobbering an out-of-band edit (manual
editor save, edit by another tool, concurrent process, etc.) that landed
between commit time and revert time.

The HTTP layer is a thin wrapper over the pure ``revert_last`` function
so the core logic is unit-testable without a network harness.

---------------------------------------------------------------------------
SPRINT 12.6 PHASE C TERRITORY MAP (Wave-1 parallel dispatch)

  Slice 7 (Regenerate)  -- usually NO backend change here; Regenerate is
                            handled in the chat-stream route. If a backend
                            hook is required, add a NEW route function at
                            end-of-file with a clearly distinct prefix.
  Slice 8 (OG Revert)   -- owns: refactor of /revert/last endpoint to call
                            server.engine_rebuild.revert_engine_redux
                            (compute_revert_diff + execute_revert).
                            DO NOT remove the existing pure ``revert_last``
                            helper; wrap it OR add a v2 path.
  Slice 9 (Fork)        -- owns: NEW POST /fork route appended at
                            end-of-file. Calls
                            server.engine_rebuild.fork_engine.create_fork.
  Slice 10 (Fork+Rewind) -- composes Slice 8 + Slice 9 in a single new
                            route (sequential after Slice 9).

  ALL Phase C slices: do NOT modify imports, the FastAPI router declaration,
  or any helper not explicitly named in the slice's territory. New imports
  go in a clearly delineated block per slice with a comment marker.
---------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from server.engine_rebuild.ide_event_persister import persist_ide_event
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.revert_confirm_token import (  # noqa: F401 -- _CONFIRM_TOKEN_TTL_SECONDS + _CONFIRM_TOKENS + _purge_expired_tokens re-exported for tests that import them via this module
    _CONFIRM_TOKEN_TTL_SECONDS,
    _TOKENS as _CONFIRM_TOKENS,
    _purge_expired_tokens,
    consume_confirm_token as _consume_confirm_token,
    issue_confirm_token as _issue_confirm_token,
)
from server.routes.revert_preview_compute import (  # noqa: F401 -- helpers + constants re-exported for tests that import them via this module
    _DISCARDED_PREVIEW_CAP,
    _DISCARDED_PREVIEW_TEXT_LEN,
    _affected_files_for_session,
    _anchor_timestamp_at_message,
    _compute_filtered_roles_target,
    _extract_text_preview,
    _find_record_by_id,
    _read_chat_messages,
    _record_to_affected_entry,
    _resolve_index_by_message_id,
    _summarize_discarded_messages,
    compute_revert_preview,
)
from server.routes.shared_state import state
# Sprint 12.8 decompose: shared foundation (the batch lock, the pure revert-last
# core, the atomic-write primitive, RevertResult + wire translators, and the
# request helpers) lives in engine_rebuild_revert_core. Imported here so the
# entry dispatcher + the still-in-module handlers resolve them, and re-exported
# so callers/tests that reference them via this module's namespace keep working.
from server.routes.engine_rebuild_revert_core import (  # noqa: F401 -- re-exported via this module's namespace
    _HASH_MISMATCH_ERROR,
    _REVERT_BATCH_LOCK,
    _VALID_SCOPES,
    _atomic_replace,
    _http_status_for_result,
    _resolve_chats_dir,
    _resolve_revert_path,
    _resolve_working_dir,
    _revert_write_content,
    _send_err,
    _serialize_result,
    _validate_request_body,
    _validate_tool_use_id,
    RevertResult,
    revert_last,
)
# Preview/execute surface (Task 2 decompose). Imported for dispatch and
# re-exported (execute_revert_action + _execute_og_revert) for callers/tests.
from server.routes.engine_rebuild_revert_execute import (  # noqa: F401 -- re-exported via this module's namespace
    _execute_og_revert,
    _handle_execute,
    _handle_preview,
    execute_revert_action,
)
# Regenerate surface (Task 3 decompose). Imported for dispatch.
from server.routes.engine_rebuild_revert_regenerate import (
    _handle_regenerate_execute,
    _handle_regenerate_preview,
)
# Fork + fork-and-rewind surface (Task 4 decompose). Imported for dispatch.
from server.routes.engine_rebuild_revert_fork import (
    _handle_fork,
    _handle_fork_and_rewind,
)


_log = logging.getLogger(__name__)


REVERT_PATH = "/api/engine-rebuild/revert/last"
PREVIEW_PATH = "/api/engine-rebuild/revert/preview"
EXECUTE_PATH = "/api/engine-rebuild/revert/execute"
# Sprint 12.6 Slice 9 + 10 routing fix (Phase C hotfix 2026-05-14):
# Both originally landed at /api/engine-rebuild/{fork, fork-and-rewind}
# but server/routes/__init__.py:125 prefix-matches on
# /api/engine-rebuild/revert/ before falling through to the engine_rebuild
# catch-all module -- so the un-prefixed paths never reached _handle_fork
# / _handle_fork_and_rewind. Adopting the same /revert/ prefix workaround
# Slice 7 used for regenerate-* keeps the dispatcher table untouched.
FORK_PATH = "/api/engine-rebuild/revert/fork"
# Sprint 12.6 Slice 7 (Regenerate end-to-end). Routed under the
# /api/engine-rebuild/revert/ dispatcher prefix (server/routes/__init__.py)
# so adding the routes does not require modifying the dispatcher table.
REGENERATE_PREVIEW_PATH = "/api/engine-rebuild/revert/regenerate-preview"
REGENERATE_EXECUTE_PATH = "/api/engine-rebuild/revert/regenerate-execute"
# Sprint 12.6 Slice 10 (Fork+Rewind atomic transaction). Composes the
# Slice 8 redux-engine revert path with the Slice 9 fork creation in a
# single round-trip so the modal's executing state spans both axes
# under one batch lock (spec section 12.9 atomic uninterruptible).
FORK_AND_REWIND_PATH = "/api/engine-rebuild/revert/fork-and-rewind"
DELETE_MESSAGE_PATH = "/api/engine-rebuild/revert/delete-message"

# Confirm-token surface (registry + TTL + helpers) lives in
# server/routes/revert_confirm_token.py; the import block above re-exports
# the prior in-module names for callers and tests that reference them here.

# The EXECUTE batch lock (_REVERT_BATCH_LOCK) lives in engine_rebuild_revert_core
# and is imported above; it is shared by every revert axis so concurrent batches
# cannot interleave (the data-loss invariant).

# Truncation-message preview cap constants (_DISCARDED_PREVIEW_CAP +
# _DISCARDED_PREVIEW_TEXT_LEN) live in server/routes/revert_preview_compute.py
# and are re-imported above. The aliases preserve the prior in-module names so
# existing call sites and tests continue to work without rename.


# Path normalization (_resolve_revert_path), the hash-mismatch error copy
# (_HASH_MISMATCH_ERROR), and the RevertResult dataclass live in
# engine_rebuild_revert_core and are imported above.


# The pure revert-last core (revert_last) and the atomic-write primitive
# (_atomic_replace) live in engine_rebuild_revert_core and are imported above.


# ===================================================================
# HTTP wrappers
# ===================================================================


def handle_get(handler, path, query):  # pragma: no cover - dispatcher contract
    """No GET endpoints on the revert prefix."""
    return False


def handle_post(handler, path):
    """Dispatch POST requests for the revert prefix.

    Returns True when the request was handled (response written), False
    to let the dispatcher fall through to the next handler.

    Routes (Sprint 12 Wave 1A):
      - ``/api/engine-rebuild/revert/last``    -> per-card revert (pre-existing).
      - ``/api/engine-rebuild/revert/preview`` -> issue confirm_token + payload.
      - ``/api/engine-rebuild/revert/execute`` -> consume confirm_token + apply.
    """
    if path == PREVIEW_PATH:
        return _handle_preview(handler)
    if path == EXECUTE_PATH:
        return _handle_execute(handler)
    if path == FORK_PATH:
        return _handle_fork(handler)
    if path == REGENERATE_PREVIEW_PATH:
        return _handle_regenerate_preview(handler)
    if path == REGENERATE_EXECUTE_PATH:
        return _handle_regenerate_execute(handler)
    if path == FORK_AND_REWIND_PATH:
        return _handle_fork_and_rewind(handler)
    if path == DELETE_MESSAGE_PATH:
        from server.routes.engine_rebuild_revert_chat import _handle_delete_message
        return _handle_delete_message(handler)
    if path != REVERT_PATH:
        return False

    data = read_json_body(handler)
    if data is None:
        # read_json_body already wrote a 400 response.
        return True

    session_id = data.get("session_id") if isinstance(data, dict) else None
    target_path = data.get("path") if isinstance(data, dict) else None
    chat_file = data.get("chat_file") if isinstance(data, dict) else None
    raw_tool_use_id = data.get("tool_use_id") if isinstance(data, dict) else None

    if not isinstance(session_id, str) or not session_id:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "Missing or invalid 'session_id' in request body.",
                "kind": "validation",
            },
            status=400,
        )
        return True

    if not isinstance(target_path, str) or not target_path:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "Missing or invalid 'path' in request body.",
                "kind": "validation",
            },
            status=400,
        )
        return True

    tool_use_id, tool_use_id_err = _validate_tool_use_id(raw_tool_use_id)
    if tool_use_id_err is not None:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": tool_use_id_err,
                "kind": "validation",
            },
            status=400,
        )
        return True

    _get_root = state.get_active_project_root
    working_dir = _get_root() if callable(_get_root) else (
        state.active_project_root or os.getcwd()
    )

    try:
        result = revert_last(session_id, target_path, working_dir=working_dir,
                             chats_dir=state.chats_dir, tool_use_id=tool_use_id)
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
        _log.exception(
            "revert handler unexpected failure (session=%s path=%s)",
            session_id,
            target_path,
        )
        # Sanitize: surface the exception class name only, not its message
        # (which could contain absolute paths or other internal state).
        send_json_response(
            handler,
            {
                "ok": False,
                "error": f"Internal server error: {type(exc).__name__}",
                "kind": "internal",
            },
            status=500,
        )
        return True

    # Best-effort ide_event emission: notify the chat history that a revert
    # occurred so the active LLM's next turn reflects the restored file state.
    # Emission is fire-and-forget -- a write failure must never stall or alter
    # the HTTP response the frontend is waiting for.
    if (
        isinstance(chat_file, str)
        and chat_file
        and result.kind == "reverted"
        and result.operation is not None
    ):
        display_path = target_path
        timestamp_iso = datetime.now(timezone.utc).isoformat()
        operation = result.operation
        event_text = (
            f"User reverted the {operation} on `{display_path}` at {timestamp_iso}. "
            f"The file content has been restored to its pre-edit state. "
            f"Disregard any prior tool-result claim that this edit is still applied "
            f"when reasoning about the current state of this file."
        )
        event_metadata = {
            "path": display_path,
            "edit_id": result.edit_id,
            "operation": operation,
        }
        try:
            persist_ide_event(
                chat_filename=chat_file,
                event_type="revert",
                text=event_text,
                metadata=event_metadata,
            )
        except Exception as exc:  # noqa: BLE001 -- best-effort bookkeeping
            _log.warning("Failed to persist ide_event for revert: %s", exc)

    status = _http_status_for_result(result)
    send_json_response(handler, _serialize_result(result), status=status)
    return True


def handle_delete(handler, path):  # pragma: no cover - dispatcher contract
    """No DELETE endpoints on the revert prefix."""
    return False


# Result -> response translation (_http_status_for_result, _serialize_result)
# lives in engine_rebuild_revert_core and is imported above.


# ===================================================================
# Sprint 12 -- preview / execute extensions (per-message variants)
# Endpoints: /api/engine-rebuild/revert/preview + /execute. Spec sections:
# 5.1 data shapes, 5.2 helpers, 5.5 cross-axis ordering, 7.7 token race,
# 7.11 per-card pop semantics, 7.12 Variant 1 chat-only.
# ===================================================================

# _VALID_SCOPES lives in engine_rebuild_revert_core and is imported above.

# Confirm-token registry, TTL constant, and helpers live in
# server/routes/revert_confirm_token.py and are imported above. The aliases
# preserve the prior in-module names (_issue_confirm_token, _consume_confirm_token,
# _purge_expired_tokens, _CONFIRM_TOKENS, _CONFIRM_TOKEN_TTL_SECONDS) so existing
# call sites and tests need no rename.

# -------- Preview computation surface --
# The pure preview-computation helpers + ``compute_revert_preview`` live in
# server/routes/revert_preview_compute.py and are imported above. The aliases
# preserve the prior in-module names (_read_chat_messages,
# _extract_text_preview, _summarize_discarded_messages, _find_record_by_id,
# _affected_files_for_session, _record_to_affected_entry,
# _anchor_timestamp_at_message, compute_revert_preview) so existing call sites
# and tests need no rename. Section 9 pre-decomp landed in Sprint 12 Wave 1A
# Task 1A-4d alongside the comparator hardening fix (parsed-datetime
# comparison; naive ISO-8601 inputs treated as UTC).


# The preview/execute surface (_ExecuteOutcome, _rollback_applied,
# _emit_composite_event, _execute_og_revert, execute_revert_action,
# _handle_preview, _handle_execute) lives in engine_rebuild_revert_execute and
# is imported above; execute_revert_action + _execute_og_revert are re-exported
# via this module's namespace for callers/tests.


# The Fork (Slice 9) and Fork+Rewind (Slice 10) endpoints live in
# engine_rebuild_revert_fork and are imported above; the two handlers are wired
# into handle_post. (The Regenerate surface, Slice 7, lives in
# engine_rebuild_revert_regenerate.)
