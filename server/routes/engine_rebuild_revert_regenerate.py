"""Regenerate end-to-end surface for the Rebuild-engine revert engine.

Decompose of the oversized ``engine_rebuild_revert`` module (Sprint 12.8,
Task 3). Holds the two Regenerate endpoints (``_handle_regenerate_preview`` /
``_handle_regenerate_execute``) and their helpers. PURE MOVE: every function
body is byte-identical to its prior inline form (Sprint 12.6 Slice 7).

Imports the shared batch lock + request helpers from
``engine_rebuild_revert_core``; NEVER re-declares ``_REVERT_BATCH_LOCK`` --
regenerate-execute serializes on the SAME lock as execute/fork so a concurrent
batch cannot interleave its cross-axis sequence.
"""

# ===================================================================
# Sprint 12.6 Slice 7 -- Regenerate end-to-end endpoints
# ===================================================================
#
# Two routes implement the Regenerate action wired by the MRT pill on the
# last AI message. Both stay under the /api/engine-rebuild/revert/ dispatcher
# prefix and reuse the confirm_token surface so a leaked or replayed token
# cannot land a regenerate against an unintended session.
#
#   POST /api/engine-rebuild/revert/regenerate-preview
#       Body: { session_id, chat_file, ai_message_index }
#       Returns: { ok, records, aggregate, ai_message_index, ai_timestamp,
#                  confirm_token }
#       Behavior: read the chat file, anchor the timestamp window at the
#       AI message under the trigger, ask the EditLog for every record
#       whose timestamp lies at-or-after that anchor, dedupe paths, and
#       run revert_engine_redux.compute_revert_diff to produce the
#       per-file pre-check classification the modal renders.
#
#   POST /api/engine-rebuild/revert/regenerate-execute
#       Body: { session_id, chat_file, ai_message_index, confirm_token }
#       Returns: { ok, status, reverted_count, failed_count,
#                  new_history_length, ide_event_id, ai_message_index }
#       Behavior: consume the confirm_token, re-derive the same record
#       list, run revert_engine_redux.execute_revert (best-effort per
#       file), then truncate the chat to drop the AI message and every
#       row after it (retain_through_index = ai_message_index - 1).
#       Spec section 8 cross-axis ordering: file revert first, then chat
#       truncation, both under _REVERT_BATCH_LOCK.
#
# Imports for the Redux helpers are pulled lazily inside the handlers so
# the module's top-level import block stays untouched (Phase C territory
# marker forbids modifying it). The lazy form has been used in this
# module before (cf. _handle_fork pulling fork_engine.create_fork).

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild.chat_history_truncator import truncate as _truncate_chat
from server.engine_rebuild.ide_event_persister import persist_ide_event
from server.routes.engine_rebuild_revert_core import (
    _REVERT_BATCH_LOCK,
    _resolve_chats_dir,
    _send_err,
)
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.revert_confirm_token import (
    consume_confirm_token as _consume_confirm_token,
    issue_confirm_token as _issue_confirm_token,
)
from server.routes.revert_preview_compute import (
    _affected_files_for_session,
    _read_chat_messages,
    _resolve_index_by_message_id,
)
from server.engine_rebuild.portable_revert_path import kept_words  # shellrecord: the kept file, named


_log = logging.getLogger(__name__)


_REGENERATE_TOKEN_SCOPE = "regenerate"


def _validate_regenerate_body(
    data, *, expect_token: bool
) -> tuple[dict | None, str | None]:
    """Field validation for the two Regenerate endpoints.

    Shared by preview (expect_token=False) and execute (expect_token=True).
    Returns (body, None) on success or (None, error_string) on failure;
    callers translate the error string into a 400 _send_err response.

    Sprint 12.7 HOTFIX-eta (BUG-3-prime parity): accepts optional
    'ai_message_id' (persistent chat-file msg.id). When present, server
    resolves the raw chat-file index from it via
    _resolve_index_by_message_id, unaffected by display-layer filtering
    on the client (ide_event / fork_provenance rows hidden in
    history-poller.js render). 'ai_message_index' remains required for
    backward compatibility with legacy callers; the id, when supplied,
    takes precedence in the resolver.
    """
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None, "Missing or invalid 'session_id'."
    chat_file = data.get("chat_file")
    if not isinstance(chat_file, str) or not chat_file:
        return None, "Missing or invalid 'chat_file'."
    idx = data.get("ai_message_index")
    if not isinstance(idx, int) or idx < 0:
        return None, "Missing or invalid 'ai_message_index' (must be a non-negative integer)."
    # ai_message_id is OPTIONAL; if provided must be non-empty string.
    aid = data.get("ai_message_id")
    if aid is not None and (not isinstance(aid, str) or not aid):
        return None, "'ai_message_id', when provided, must be a non-empty string."
    if expect_token:
        tok = data.get("confirm_token")
        if not isinstance(tok, str) or not tok:
            return None, "Missing or invalid 'confirm_token'."
    return data, None


def _resolve_regenerate_diff(
    *, session_id: str, chat_file: str, ai_message_index: int, chats_dir: str,
    ai_message_id: str | None = None,
):
    """Produce the DiffComputeResult + AI-message timestamp for a Regenerate scope.

    Returns a 4-tuple ``(diff_result, ai_timestamp, error_code, error_message)``.
    On success the first two entries are populated and the trailing two are
    None. On failure ``diff_result`` is None and ``error_code`` / ``error_message``
    carry an HTTP-friendly diagnostic; callers translate into _send_err.
    """
    messages = _read_chat_messages(chat_file, chats_dir)
    if not messages:
        return None, None, "chat_missing", (
            "Chat file is missing or contains no messages; cannot resolve the "
            "AI turn under regenerate."
        )

    # Sprint 12.7 HOTFIX-eta (BUG-3-prime parity): when the client provides
    # ai_message_id (persistent chat-file msg.id), resolve the raw chat-file
    # index from it. The DOM-walk index the client computes is filtered
    # (ide_event + fork_provenance rows hidden by history-poller.js) and
    # diverges from the raw chat-file index whenever those rows exist
    # between user and AI turns. Without this resolution, the truncation
    # at the wrong index deletes the preceding user message.
    if ai_message_id:
        resolved = _resolve_index_by_message_id(messages, ai_message_id)
        if resolved is None:
            return None, None, "ai_message_id_not_found", (
                f"ai_message_id {ai_message_id!r} did not match any message in "
                f"the chat file."
            )
        ai_message_index = resolved

    if ai_message_index >= len(messages):
        return None, None, "ai_message_index_out_of_range", (
            f"ai_message_index {ai_message_index} is out of range for the chat "
            f"of length {len(messages)}."
        )
    ai_msg = messages[ai_message_index]
    ai_timestamp_raw = ai_msg.get("timestamp")
    ai_timestamp = ai_timestamp_raw if (
        isinstance(ai_timestamp_raw, str) and ai_timestamp_raw
    ) else None

    # Timestamp-anchored EditLog window: every record whose timestamp lies
    # at-or-after the AI message's timestamp. The fallback (ai_timestamp is
    # None) returns the full session record list, which mirrors the
    # _affected_files_for_session contract for the no-anchor case.
    records = _affected_files_for_session(session_id, min_timestamp_iso=ai_timestamp)

    # Track-3 S4: resolve each affected record's persisted (possibly project-
    # RELATIVE) key to its CURRENT-ABSOLUTE path BEFORE classify/disk. The
    # recorder persists in-root edits relative (move-stable); classify_file and
    # the downstream execute_revert otherwise resolve a relative key against the
    # server LAUNCH CWD, not the project root -> the file-revert silently fails
    # AND the backup content is written under the launch tree (data loss). This
    # mirrors the revert read-side (to_target) while PRESERVING regenerate's own
    # most-recent-per-path + AI-message-window semantics (NOT execute's
    # oldest_by_path -- that is Bug-D revert semantics, a different operation).
    # Outside-root (non-portable) records that no longer match the current
    # project, and keys that cannot resolve (uncoupled / escaped root), are
    # SKIPPED -- never classified or written against the wrong root.
    from server.engine_rebuild.edit_log import get_default_edit_log
    from server.engine_rebuild.portable_revert_path import (
        to_target, current_root_and_uuid,
    )
    from server.engine_rebuild.revert_engine_redux import (
        classify_file as _redux_classify_file,
        DiffComputeResult as _DiffComputeResult,
        drift_skip_annotation,
        _STATUS_REVERTABLE,
        _STATUS_BINARY,
    )
    _root, _puid = current_root_and_uuid()
    edit_log = get_default_edit_log()

    seen_keys: set[str] = set()
    diff_records = []
    for r in records:
        if r.path in seen_keys:
            continue
        seen_keys.add(r.path)
        # most-recent record per path (regenerate semantics; NOT oldest)
        rec = edit_log.most_recent_for_path(session_id, r.path)
        if rec is None:
            continue
        if not rec.path_portable and rec.origin_project and rec.origin_project != _puid:
            continue  # outside-root edit, project moved -> refuse this path
        abs_target = to_target(rec.path, rec.path_portable, _root)
        if abs_target is None:
            continue  # uncoupled / escaped root -> skip; never write to CWD
        # Track-3 S6c: advisory drift annotation on restore/recreate candidates.
        # The baseline is THIS rec's post_content_hash -- rec is the MOST-RECENT
        # record for the path (most_recent_for_path above), so it is the AI's
        # last-left state; chokepoint B has no oldest-vs-newest hazard.
        fr = _redux_classify_file(abs_target, rec)
        if fr.status in (_STATUS_REVERTABLE, _STATUS_BINARY):
            fr.will_skip, fr.skip_reason = drift_skip_annotation(
                abs_target, rec.post_content_hash
            )
        diff_records.append(fr)

    diff_result = _DiffComputeResult(
        records=diff_records,
        aggregate=_regenerate_diff_aggregate(diff_records),
    )
    return diff_result, ai_timestamp, None, None


def _regenerate_diff_aggregate(diff_records) -> dict:
    """Mirror ``compute_revert_diff``'s aggregate-estimate shape for the
    Track-3 S4 resolve-then-classify regenerate path. Imports the same status
    constants so the estimate stays in lock-step with the redux engine."""
    from server.engine_rebuild.revert_engine_redux import (
        _STATUS_REVERTABLE, _STATUS_BINARY, _STATUS_RECREATABLE,
        _STATUS_NO_OP, _STATUS_MISSING_BACKUP, _STATUS_PERMISSION_DENIED,
    )
    succeeded = sum(
        1 for r in diff_records
        if r.status in (_STATUS_REVERTABLE, _STATUS_BINARY,
                        _STATUS_RECREATABLE, _STATUS_NO_OP)
    )
    failed = sum(
        1 for r in diff_records
        if r.status in (_STATUS_MISSING_BACKUP, _STATUS_PERMISSION_DENIED)
    )
    errors = sum(1 for r in diff_records if r.status == _STATUS_PERMISSION_DENIED)
    return {
        "total": len(diff_records),
        "succeeded_estimate": succeeded,
        "failed_estimate": failed,
        "errors_estimate": errors,
        # Track-3 S6c: drift-aware preview tallies. keep_count = drift-protected
        # rows the preview shows as KEPT; revert_count = rows that will actually
        # be reverted (restore/delete/recreate candidates NOT drift-skipped).
        "keep_count": sum(1 for r in diff_records if r.will_skip),
        "revert_count": sum(
            1 for r in diff_records
            if not r.will_skip and r.action in ("restore", "delete", "recreate")
        ),
    }


def _serialize_regenerate_records(records) -> list[dict]:
    """Convert FileRevertRecord instances to JSON-serializable dicts."""
    return [
        {
            "path": r.path,
            "status": r.status,
            "action": r.action,
            "label": r.label,
            "diff_stats": r.diff_stats,
            "is_binary": r.is_binary,
            "will_skip": r.will_skip,
            "skip_reason": r.skip_reason,
        }
        for r in records
    ]


def _emit_regenerate_event(
    *, chat_file: str, chats_dir: str, reverted_count: int,
    skipped_drifted_count: int = 0, ai_message_index: int,
) -> str | None:
    """Append a composite ide_event row for the Regenerate batch.

    Mirrors _emit_composite_event but lives in the Slice 7 block because
    the four-scope dispatch in that helper does not name regenerate (per
    territory guard: do not modify helpers outside this slice's scope).
    Best-effort -- failure is logged and never blocks success.
    """
    iso_now = datetime.now(timezone.utc).isoformat()
    body = (
        f"regenerate at {iso_now} -- {reverted_count} file change(s) "
        f"rolled back and the assistant turn discarded so a fresh response "
        f"can be streamed."
    )
    try:
        return persist_ide_event(
            chat_filename=chat_file,
            event_type="regenerate",
            text=body,
            metadata={
                "scope": _REGENERATE_TOKEN_SCOPE,
                "reverted_count": reverted_count,
                "skipped_drifted_count": skipped_drifted_count,
                "ai_message_index": ai_message_index,
            },
            chats_dir=chats_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- best-effort bookkeeping
        _log.warning("regenerate composite ide_event emit failed (%s)", exc)
        return None


def _handle_regenerate_preview(handler) -> bool:
    """POST /api/engine-rebuild/revert/regenerate-preview."""
    data = read_json_body(handler)
    if data is None:
        return True
    body, err = _validate_regenerate_body(data, expect_token=False)
    if body is None:
        return _send_err(handler, code="validation", error=err or "", status=400)

    ai_message_id_in = body.get("ai_message_id")
    try:
        diff_result, ai_timestamp, err_code, err_msg = _resolve_regenerate_diff(
            session_id=body["session_id"],
            chat_file=body["chat_file"],
            ai_message_index=body["ai_message_index"],
            chats_dir=_resolve_chats_dir(),
            ai_message_id=ai_message_id_in,
        )
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
        _log.exception("regenerate preview unexpected failure")
        return _send_err(
            handler, code="internal",
            error=f"Internal server error: {type(exc).__name__}", status=500,
        )

    if diff_result is None:
        return _send_err(
            handler,
            code=err_code or "preview_failed",
            error=err_msg or "Regenerate preview failed.",
            status=400,
        )

    # Sprint 12.7 HOTFIX-eta: bind the RESOLVED chat-file index to the token,
    # not the DOM-walk index the client originally sent. Resolve once here so
    # execute can trust the token-stored index directly. ai_message_id is
    # bound too so execute can verify the same anchor message is targeted.
    resolved_idx = body["ai_message_index"]
    if ai_message_id_in:
        all_messages = _read_chat_messages(body["chat_file"], _resolve_chats_dir())
        resolved = _resolve_index_by_message_id(all_messages, ai_message_id_in)
        if resolved is not None:
            resolved_idx = resolved

    token_payload = {
        "scope": _REGENERATE_TOKEN_SCOPE,
        "chat_file": body["chat_file"],
        "session_id": body["session_id"],
        "ai_message_index": resolved_idx,
        "ai_message_id": ai_message_id_in or "",
    }
    response = {
        "ok": True,
        "records": _serialize_regenerate_records(diff_result.records),
        "aggregate": dict(diff_result.aggregate),
        "ai_message_index": resolved_idx,
        "ai_timestamp": ai_timestamp,
        "confirm_token": _issue_confirm_token(token_payload, body["session_id"]),
    }
    send_json_response(handler, response, status=200)
    return True


def _handle_regenerate_execute(handler) -> bool:
    """POST /api/engine-rebuild/revert/regenerate-execute."""
    data = read_json_body(handler)
    if data is None:
        return True
    body, err = _validate_regenerate_body(data, expect_token=True)
    if body is None:
        return _send_err(handler, code="validation", error=err or "", status=400)

    registered = _consume_confirm_token(body["confirm_token"], body["session_id"])
    if registered is None:
        return _send_err(
            handler, code="stale_confirm_token",
            error="The confirm_token is unknown, expired, or scoped to a different session.",
            status=409,
        )

    # Scope-and-shape binding: the token's payload must declare the regenerate
    # scope, and the body's chat_file / ai_message_id must match what was
    # previewed. A mismatch surfaces as 409 stale_confirm_token so the
    # frontend can re-fetch the preview rather than partially commit.
    if registered.get("scope") != _REGENERATE_TOKEN_SCOPE:
        return _send_err(
            handler, code="stale_confirm_token",
            error="Confirm token was not issued for a regenerate scope.",
            status=409,
        )
    if body.get("chat_file") != registered.get("chat_file"):
        return _send_err(
            handler, code="stale_confirm_token",
            error="Request body does not match the payload that was previewed.",
            status=409,
        )
    # Sprint 12.7 HOTFIX-eta: prefer ai_message_id binding when present in the
    # token (new clients). Falls back to ai_message_index check for legacy
    # tokens issued before this hotfix. The resolved index from the token is
    # the canonical chat-file index used for truncation -- the body's
    # ai_message_index (still client DOM-filtered) is NOT trusted directly.
    token_ai_id = registered.get("ai_message_id") or ""
    body_ai_id = body.get("ai_message_id") or ""
    if token_ai_id:
        if body_ai_id != token_ai_id:
            return _send_err(
                handler, code="stale_confirm_token",
                error="Request body does not match the payload that was previewed.",
                status=409,
            )
    else:
        # Legacy path: no ai_message_id bound in token; verify ai_message_index.
        if body.get("ai_message_index") != registered.get("ai_message_index"):
            return _send_err(
                handler, code="stale_confirm_token",
                error="Request body does not match the payload that was previewed.",
                status=409,
            )

    chats_dir = _resolve_chats_dir()
    # Use the RESOLVED chat-file index the token stores (set at preview time).
    # Per HOTFIX-eta this is the raw chat-file index, not the DOM-walk index.
    ai_message_index = registered["ai_message_index"]

    try:
        diff_result, _ai_ts, err_code, err_msg = _resolve_regenerate_diff(
            session_id=body["session_id"],
            chat_file=body["chat_file"],
            ai_message_index=ai_message_index,
            chats_dir=chats_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer.
        _log.exception("regenerate execute resolve failure")
        return _send_err(
            handler, code="internal",
            error=f"Internal server error: {type(exc).__name__}", status=500,
        )

    if diff_result is None:
        return _send_err(
            handler,
            code=err_code or "execute_failed",
            error=err_msg or "Regenerate execute failed.",
            status=400,
        )

    # Cross-axis serialization (spec section 8 ordering): file revert FIRST,
    # then chat truncation, both under _REVERT_BATCH_LOCK so a concurrent
    # /revert/execute or /regenerate-execute cannot interleave its own axes
    # against ours.
    from server.engine_rebuild.revert_engine_redux import (
        execute_revert as _redux_execute_revert,
    )

    with _REVERT_BATCH_LOCK:
        execute_result = _redux_execute_revert(diff_result.records, body["session_id"], chats_dir=chats_dir)

        chat_path = str(Path(chats_dir) / body["chat_file"])
        retain_through = ai_message_index - 1
        if retain_through < 0:
            # ai_message_index == 0 -- the AI message is the very first row
            # in the chat. There is no preceding user message to anchor a
            # regenerate against; the modal-time guard rejects this case
            # before reaching the route, but defend in depth here too.
            new_history_length = 0
        else:
            try:
                trunc_result = _truncate_chat(chat_path, retain_through)
                new_history_length = trunc_result["retained_count"]
            except (
                IndexError, FileNotFoundError, ValueError,
                json.JSONDecodeError, OSError,
            ) as exc:
                # File-axis already landed; surface the truncation failure
                # as the user-facing error rather than silently leaving a
                # half-mutated state.
                return _send_err(
                    handler, code="chat_truncation_failed",
                    error=str(exc), status=500,
                )

        event_id = _emit_regenerate_event(
            chat_file=body["chat_file"],
            chats_dir=chats_dir,
            reverted_count=execute_result.succeeded,
            skipped_drifted_count=len(execute_result.skipped_drifted),
            ai_message_index=ai_message_index,
        )

    send_json_response(
        handler,
        {
            "ok": True,
            "status": "ok",
            "reverted_count": execute_result.succeeded,
            "failed_count": execute_result.failed,
            "skipped_drifted": [
                {"path": s.path, "reason": s.reason, "words": kept_words(s.path, s.reason)}
                for s in execute_result.skipped_drifted
            ],
            "skipped_drifted_count": len(execute_result.skipped_drifted),
            "ide_event_id": event_id,
            "new_history_length": new_history_length,
            "ai_message_index": ai_message_index,
        },
        status=200,
    )
    return True
