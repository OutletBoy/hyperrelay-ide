"""Fork + fork-and-rewind surface for the Rebuild-engine revert engine.

Decompose of the oversized ``engine_rebuild_revert`` module (Sprint 12.8,
Task 4). Holds the Fork (chat-only) endpoint and the Fork+Rewind atomic
transaction endpoint. PURE MOVE: every function body is byte-identical to its
prior inline form (Sprint 12.6 Slices 9 + 10).

STAR topology (source-verified): this leaf reverts via the REDUX engine
(``compute_revert_diff`` / ``execute_revert``), NOT via the ``_execute`` leaf's
``execute_revert_action`` / ``_execute_og_revert`` -- there is NO fork->execute
edge. It imports the shared batch lock + request helpers from
``engine_rebuild_revert_core`` and the redux engine directly; it NEVER
re-declares ``_REVERT_BATCH_LOCK`` -- fork-and-rewind serializes on the SAME
lock as execute/regenerate so a concurrent batch cannot interleave.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from server.engine_rebuild.edit_log import FileEditRecord, get_default_edit_log
from server.engine_rebuild.ide_event_persister import persist_ide_event
from server.engine_rebuild.revert_engine_redux import (
    classify_file as _redux_classify_file,
    execute_revert as _redux_execute_revert,
)
from server.routes.engine_rebuild_revert_core import (
    _REVERT_BATCH_LOCK,
    _resolve_chats_dir,
    _send_err,
)
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.revert_confirm_token import (
    consume_confirm_token as _consume_confirm_token,
)
from server.routes.revert_preview_compute import (
    _affected_files_for_session,
    _anchor_timestamp_at_message,
    _read_chat_messages,
    _resolve_index_by_message_id,
)
from server.engine_rebuild.portable_revert_path import kept_words  # shellrecord: the kept file, named


_log = logging.getLogger(__name__)


# ===================================================================
# Sprint 12.6 Slice 9 -- Fork (Chat Only) endpoint
# ===================================================================
#
# POST /api/engine-rebuild/fork
#
# Creates a new chat that branches from a parent chat at an anchor
# message id. Composes server.engine_rebuild.fork_engine.create_fork
# (Slice 3 backend; sealed). This route is the HTTP entry point the
# frontend's revert_service.executeFork dispatches to after the user
# confirms the Fork modal.
#
# Request body:
#   {
#     "parent_chat_id":     <str, e.g. "My Chat.json">,
#     "anchor_message_id":  <str, the persistent message id at the fork point>
#   }
#
# Success response (HTTP 200):
#   {
#     "ok":             True,
#     "new_chat_id":    <fork chat filename>,
#     "new_chat_name":  <display name without .json>,
#     "anchor_text":    <text-only body of the anchor message>,
#     "parent_chat_id": <echoed from request>
#   }
#
# Error responses:
#   400 -- validation (missing/invalid field)
#   404 -- parent chat not found
#   422 -- anchor message id not present in parent
#   500 -- internal (atomic write failed / malformed parent file)


def _handle_fork(handler) -> bool:
    """POST /api/engine-rebuild/fork."""
    data = read_json_body(handler)
    if data is None:
        # read_json_body already wrote a 400 response.
        return True

    parent_chat_id = data.get("parent_chat_id") if isinstance(data, dict) else None
    anchor_message_id = data.get("anchor_message_id") if isinstance(data, dict) else None

    if not isinstance(parent_chat_id, str) or not parent_chat_id:
        return _send_err(
            handler,
            code="validation",
            error="Missing or invalid 'parent_chat_id' in request body.",
            status=400,
        )
    if not isinstance(anchor_message_id, str) or not anchor_message_id:
        return _send_err(
            handler,
            code="validation",
            error="Missing or invalid 'anchor_message_id' in request body.",
            status=400,
        )

    from server.engine_rebuild.fork_engine import create_fork

    try:
        result = create_fork(
            parent_chat_id=parent_chat_id,
            anchor_message_id=anchor_message_id,
            chats_dir=_resolve_chats_dir(),
        )
    except FileNotFoundError as exc:
        return _send_err(
            handler,
            code="parent_chat_not_found",
            error=str(exc),
            status=404,
        )
    except ValueError as exc:
        # Both "not a JSON array" and "anchor not found" surface as ValueError;
        # 422 (Unprocessable Entity) is the closest semantic match for an
        # anchor that the request body referenced but the parent file lacks.
        return _send_err(
            handler,
            code="anchor_not_found",
            error=str(exc),
            status=422,
        )
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
        _log.exception(
            "fork handler unexpected failure (parent=%s anchor=%s)",
            parent_chat_id,
            anchor_message_id,
        )
        return _send_err(
            handler,
            code="internal",
            error=f"Internal server error: {type(exc).__name__}",
            status=500,
        )

    try:
        from server.chatsync import record_mutation
        record_mutation(
            parent_chat_id,
            "fork_applied",
            {
                "new_chat_id": result.fork_chat_id,
                "anchor_message_id": anchor_message_id,
            },
            persist_dir=_resolve_chats_dir(),
        )
    except Exception as exc:  # noqa: BLE001 -- other window still has pollHistory
        _log.warning("fork chatsync emit failed (%s)", exc)

    send_json_response(
        handler,
        {
            "ok": True,
            # Wire-level naming preserves the Slice 9 MD's prescribed JSON
            # keys for the JS-facing API (new_chat_id / new_chat_name).
            # These map from ForkResult.fork_chat_id / fork_chat_name --
            # the Slice 3 dataclass attribute names. See revert-service.md
            # Design Decisions for the rationale.
            "new_chat_id": result.fork_chat_id,
            "new_chat_name": result.fork_chat_name,
            "anchor_text": result.anchor_text,
            "parent_chat_id": result.parent_chat_id,
        },
        status=200,
    )
    return True


# ===================================================================
# Sprint 12.6 Slice 10 -- Fork+Rewind atomic transaction endpoint
# ===================================================================
#
# POST /api/engine-rebuild/fork-and-rewind
#
# Composes the Slice 8 redux-engine revert path with the Slice 9 fork
# creation in a single round-trip. The user-perceived atomicity surface
# matches spec section 12.9 -- the modal's executing state spans both
# axes under one batch lock, the Cancel affordance is removed during
# this window, and the call returns only after both axes settle. From
# the user's perspective the operation either succeeds (both axes
# landed) or surfaces a partial-state error that names which axis
# failed.
#
# Cross-axis ordering invariant:
#   1. File revert runs FIRST (best-effort per Slice 2 execute_revert).
#   2. Fork creation runs SECOND only when file revert returned without
#      raising. The parent chat is NOT truncated -- spec section 5.3
#      keeps the original chat's history intact so the warning pill
#      can render at the anchor (the new fork carries the truncated
#      branch).
#   3. A composite ide_event row of type ``fork_and_rewind`` is appended
#      to the PARENT chat last so a future renderer can reconstruct
#      the original-chat warning pill from persisted state (Slice 12b
#      persistence wiring; this slice writes the row but does not yet
#      read it).
#
# Failure modes:
#   * Revert raises -> return 500 with code ``revert_failed``; fork is
#     not attempted; parent chat untouched.
#   * Fork raises after revert succeeded -> return 500 with code
#     ``partial_state``, body { revert_succeeded: True,
#     reverted_count, fork_failed: <reason> }. The modal surfaces this
#     as a partial-state error; the user's files are at the rolled-back
#     state but no fork chat was created.
#
# Request body:
#   {
#     "parent_chat_id":     <str, e.g. "My Chat.json">,
#     "anchor_message_id":  <str, the anchor's persistent message id>,
#     "session_id":         <str, EditLog session key>,
#     "chat_file":          <str, mirror of parent_chat_id for ide_event>,
#     "at_message_index":   <int, anchor's chronological index in parent>,
#     "confirm_token":      <str, issued by /revert/preview scope=fork_and_rewind>
#   }
#
# Success response (HTTP 200):
#   {
#     "ok":                   True,
#     "new_chat_id":          <fork chat filename>,
#     "new_chat_name":        <display name without .json>,
#     "anchor_text":          <text-only body of the anchor message>,
#     "parent_chat_id":       <echoed from request>,
#     "anchor_message_id":    <echoed from request>,
#     "anchor_message_index": <echoed from request>,
#     "reverted_count":       <int, files rolled back>,
#     "failed_count":         <int, files that could not roll back>,
#     "timestamp_iso":        <ISO-8601 timestamp the transaction landed at>,
#     "ide_event_id":         <str or None, parent-chat warning-pill row id>
#   }


def _handle_fork_and_rewind(handler) -> bool:
    """POST /api/engine-rebuild/fork-and-rewind."""
    data = read_json_body(handler)
    if data is None:
        # read_json_body already wrote a 400 response.
        return True

    if not isinstance(data, dict):
        return _send_err(
            handler,
            code="validation",
            error="Request body must be a JSON object.",
            status=400,
        )

    parent_chat_id = data.get("parent_chat_id")
    anchor_message_id = data.get("anchor_message_id")
    session_id = data.get("session_id")
    chat_file = data.get("chat_file")
    at_message_index = data.get("at_message_index")
    confirm_token = data.get("confirm_token")

    if not isinstance(parent_chat_id, str) or not parent_chat_id:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'parent_chat_id' in request body.",
            status=400,
        )
    if not isinstance(anchor_message_id, str) or not anchor_message_id:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'anchor_message_id' in request body.",
            status=400,
        )
    if not isinstance(session_id, str) or not session_id:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'session_id' in request body.",
            status=400,
        )
    if not isinstance(chat_file, str) or not chat_file:
        # chat_file mirrors parent_chat_id for the ide_event emission; we
        # require it explicitly so the field stays consistent with the
        # neighbouring routes' validation contract.
        chat_file = parent_chat_id
    # at_message_index is deprecated in favour of anchor_message_id resolution
    # (BUG-3-prime). Accept absent or a valid non-negative int; the actual
    # index is resolved from anchor_message_id after the token check below.
    if at_message_index is not None and (
        not isinstance(at_message_index, int) or at_message_index < 0
    ):
        return _send_err(
            handler, code="validation",
            error="'at_message_index' must be a non-negative int when present.",
            status=400,
        )
    if not isinstance(confirm_token, str) or not confirm_token:
        return _send_err(
            handler, code="validation",
            error="Missing or invalid 'confirm_token' in request body.",
            status=400,
        )

    # Consume the confirm_token. The /revert/preview route issues it with
    # the {scope, chat_file, session_id, at_message_index} payload shape;
    # we validate the matching keys match this request body so the user
    # cannot reuse a token issued against a different anchor.
    registered = _consume_confirm_token(confirm_token, session_id)
    if registered is None:
        return _send_err(
            handler, code="stale_confirm_token",
            error="The confirm_token is unknown, expired, or scoped to a different session.",
            status=409,
        )
    expected_scope = "fork_and_rewind"
    if (
        registered.get("scope") != expected_scope
        or registered.get("chat_file") != chat_file
        or registered.get("at_message_index") != at_message_index
    ):
        return _send_err(
            handler, code="stale_confirm_token",
            error="Request body does not match the payload that was previewed.",
            status=409,
        )

    # Lazy import per the Phase C territory marker -- the module's top-level
    # import block stays untouched. ``_handle_fork`` uses the same pattern
    # for ``fork_engine.create_fork``.
    from server.engine_rebuild.fork_engine import create_fork

    chats_dir = _resolve_chats_dir()

    # BUG-3-prime: resolve anchor_message_id to the raw chat-file array index
    # for the file-revert axis. The fork axis already consumes anchor_message_id
    # directly; only _anchor_timestamp_at_message (revert axis) needs a numeric
    # index. Prefer id-based resolution; fall back to the body's at_message_index
    # only if resolution fails (deprecated path for callers not yet migrated).
    _raw = _read_chat_messages(chat_file, chats_dir)
    _resolved = _resolve_index_by_message_id(_raw, anchor_message_id)
    if _resolved is None and isinstance(at_message_index, int) and at_message_index >= 0:
        _resolved = at_message_index
    if _resolved is None:
        return _send_err(
            handler, code="validation",
            error="Cannot resolve 'anchor_message_id' to a message in this chat.",
            status=400,
        )
    at_message_index = _resolved

    # Track-3 S4 coupling guard: refuse the revert axis when the active root
    # and the chat's marker workspace are not provably the same project.
    from server.engine_rebuild.portable_revert_path import (
        to_target, coupling_ok, current_root_and_uuid,
    )
    _root, _puid = current_root_and_uuid()
    if not coupling_ok(_root, _puid, chats_dir or ""):
        return _send_err(
            handler, code="ambiguous_root",
            error="project root ambiguous; revert refused",
            status=409,
        )

    iso_now = datetime.now(timezone.utc).isoformat()

    # --- Atomic cross-axis sequence ----------------------------------------
    # Both axes run under one lock so a concurrent revert batch cannot
    # interleave with this transaction. The lock is the same module-level
    # _REVERT_BATCH_LOCK that execute_revert_action + _execute_og_revert
    # already share, so cross-action serialization holds end-to-end.
    reverted_count = 0
    failed_count = 0
    skipped_drifted: list = []   # S6b: [{path, reason}]; empty when no file drifts
    with _REVERT_BATCH_LOCK:
        # Axis 1: file revert. Anchor-timestamp scoping mirrors
        # _execute_og_revert so the records list and the on-disk action
        # set stay identical to what the user previewed.
        try:
            anchor_ts = _anchor_timestamp_at_message(
                chat_file, chats_dir, at_message_index,
            )
            records = _affected_files_for_session(
                session_id, min_timestamp_iso=anchor_ts,
            )
            oldest_by_path: dict[str, FileEditRecord] = {}
            for rec in records:
                if rec.path not in oldest_by_path:
                    oldest_by_path[rec.path] = rec
            edit_log = get_default_edit_log()
            if oldest_by_path:
                # DATA-LOSS FIX 2026-06-14 (Bug D parity): classify each path
                # against its OLDEST record in the revert window, NOT via
                # _redux_compute_revert_diff -- which internally re-fetches
                # most_recent_for_path and RESURRECTS a file created after the
                # anchor (restoring its latest content instead of deleting it).
                # Mirrors _execute_og_revert (the proven-correct OG-revert path,
                # Slice 12c Task B). Without this, fork-and-rewind at an anchor
                # BEFORE a file's creation re-manifests that file instead of
                # deleting it.
                diff_records = []
                for path, rec in oldest_by_path.items():
                    if not rec.path_portable and rec.origin_project and rec.origin_project != _puid:
                        # outside-root edit, project moved -> refuse this path
                        failed_count += 1
                        continue
                    _abs = to_target(path, rec.path_portable, _root)
                    if _abs is None:
                        failed_count += 1
                        continue
                    diff_records.append(_redux_classify_file(_abs, rec))
                execute_result = _redux_execute_revert(
                    diff_records, session_id, edit_log=edit_log, chats_dir=chats_dir,
                )
                reverted_count = execute_result.succeeded
                failed_count += execute_result.failed
                skipped_drifted = [
                    {"path": s.path, "reason": s.reason, "words": kept_words(s.path, s.reason)}
                    for s in execute_result.skipped_drifted
                ]
        except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
            _log.exception(
                "fork_and_rewind revert axis failed (parent=%s anchor=%s)",
                parent_chat_id,
                anchor_message_id,
            )
            return _send_err(
                handler, code="revert_failed",
                error=f"File revert failed before fork creation: {type(exc).__name__}",
                status=500,
            )

        # Axis 2: fork creation. The parent chat is NOT truncated -- spec
        # section 5.3 keeps the original history intact so the warning pill
        # can render at the anchor. The fork file carries the truncated
        # branch (per fork_engine.create_fork contract).
        try:
            fork_result = create_fork(
                parent_chat_id=parent_chat_id,
                anchor_message_id=anchor_message_id,
                chats_dir=chats_dir,
            )
        except FileNotFoundError as exc:
            _log.warning(
                "fork_and_rewind: parent missing AFTER revert succeeded "
                "(reverted=%s parent=%s)", reverted_count, parent_chat_id,
            )
            send_json_response(handler, {
                "ok": False,
                "code": "partial_state",
                "error": str(exc),
                "revert_succeeded": True,
                "reverted_count": reverted_count,
                "failed_count": failed_count,
                "skipped_drifted": skipped_drifted,
                "skipped_drifted_count": len(skipped_drifted),
                "fork_failed": "parent_chat_not_found",
            }, status=500)
            return True
        except ValueError as exc:
            _log.warning(
                "fork_and_rewind: anchor missing AFTER revert succeeded "
                "(reverted=%s anchor=%s)", reverted_count, anchor_message_id,
            )
            send_json_response(handler, {
                "ok": False,
                "code": "partial_state",
                "error": str(exc),
                "revert_succeeded": True,
                "reverted_count": reverted_count,
                "failed_count": failed_count,
                "skipped_drifted": skipped_drifted,
                "skipped_drifted_count": len(skipped_drifted),
                "fork_failed": "anchor_not_found",
            }, status=500)
            return True
        except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
            _log.exception(
                "fork_and_rewind fork axis failed AFTER revert succeeded "
                "(reverted=%s parent=%s anchor=%s)",
                reverted_count, parent_chat_id, anchor_message_id,
            )
            send_json_response(handler, {
                "ok": False,
                "code": "partial_state",
                "error": f"Fork creation failed after file revert succeeded: {type(exc).__name__}",
                "revert_succeeded": True,
                "reverted_count": reverted_count,
                "failed_count": failed_count,
                "skipped_drifted": skipped_drifted,
                "skipped_drifted_count": len(skipped_drifted),
                "fork_failed": "internal",
            }, status=500)
            return True

        # Axis 3 (bookkeeping): ide_event row on the PARENT chat. Powers
        # the Slice 12b persistence wiring that re-mounts the warning
        # pill on chat load. Best-effort -- a write failure here does
        # not roll back the successful transaction.
        body_text = (
            f"fork_and_rewind at {iso_now} -- {reverted_count} file change(s) "
            f"rolled back globally; new fork '{fork_result.fork_chat_name}' "
            f"created at this anchor."
        )
        try:
            event_id = persist_ide_event(
                chat_filename=chat_file,
                event_type="fork_and_rewind",
                text=body_text,
                metadata={
                    "scope": "fork_and_rewind",
                    "anchor_message_index": at_message_index,
                    "anchor_message_id": anchor_message_id,
                    "new_chat_id": fork_result.fork_chat_id,
                    "new_chat_name": fork_result.fork_chat_name,
                    "reverted_count": reverted_count,
                    "skipped_drifted_count": len(skipped_drifted),
                    "timestamp_iso": iso_now,
                },
                chats_dir=chats_dir,
            )
        except Exception as exc:  # noqa: BLE001 -- best-effort bookkeeping.
            _log.warning("fork_and_rewind ide_event emit failed (%s)", exc)
            event_id = None

    send_json_response(handler, {
        "ok": True,
        "new_chat_id": fork_result.fork_chat_id,
        "new_chat_name": fork_result.fork_chat_name,
        "anchor_text": fork_result.anchor_text,
        "parent_chat_id": fork_result.parent_chat_id,
        "anchor_message_id": anchor_message_id,
        "anchor_message_index": at_message_index,
        "reverted_count": reverted_count,
        "failed_count": failed_count,
        "skipped_drifted": skipped_drifted,
        "skipped_drifted_count": len(skipped_drifted),
        "timestamp_iso": iso_now,
        "ide_event_id": event_id,
    }, status=200)
    return True
