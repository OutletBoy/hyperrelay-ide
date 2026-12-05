"""Preview / execute surface for the Rebuild-engine revert engine.

Decompose of the oversized ``engine_rebuild_revert`` module (Sprint 12.8,
Task 2). Holds the atomic-batch execute path -- the per-record OG-revert
(``_execute_og_revert``), the cross-axis ``execute_revert_action``, the
best-effort rollback (``_rollback_applied``), the composite ide_event emitter,
and the two HTTP handlers (``_handle_preview`` / ``_handle_execute``). PURE
MOVE: every function body below is byte-identical to its prior inline form.

Imports the shared batch lock + primitives from ``engine_rebuild_revert_core``
(the star root); NEVER re-declares ``_REVERT_BATCH_LOCK`` -- a per-module lock
would break cross-axis mutual exclusion and corrupt the revert ledger.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from server.core.chat_io import (
    chat_uuid_before_restore,
    reassert_chat_identity_after_restore,
)
from server.engine_rebuild.chat_history_truncator import truncate as _truncate_chat
from server.engine_rebuild.edit_log import FileEditRecord, get_default_edit_log
from server.engine_rebuild.ide_event_persister import persist_ide_event
from server.engine_rebuild.revert_engine_redux import (
    classify_file as _redux_classify_file,
    execute_revert as _redux_execute_revert,
)
from server.routes.engine_rebuild_revert_core import (
    _REVERT_BATCH_LOCK,
    _atomic_replace,
    _resolve_chats_dir,
    _resolve_working_dir,
    _send_err,
    _validate_request_body,
    revert_last,
)
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.revert_confirm_token import (
    consume_confirm_token as _consume_confirm_token,
    issue_confirm_token as _issue_confirm_token,
)
from server.routes.revert_preview_compute import (
    _affected_files_for_session,
    _anchor_timestamp_at_message,
    _find_record_by_id,
    _read_chat_messages,
    _resolve_index_by_message_id,
    compute_revert_preview,
)
from server.routes.shared_state import state
from server.engine_rebuild.portable_revert_path import kept_words  # shellrecord: the kept file, named


_log = logging.getLogger(__name__)


# -------- Execute (atomic batch) --


@dataclasses.dataclass
class _ExecuteOutcome:
    """Internal envelope for execute_revert_action; decoupled from wire shape."""

    status: str                      # "ok" | "error"
    reverted_count: int
    ide_event_id: str | None
    new_history_length: int | None
    error_kind: str | None = None
    error_message: str | None = None
    role_reset_models: list = dataclasses.field(default_factory=list)
    skipped_drifted: list = dataclasses.field(default_factory=list)   # S6b: [{path, reason}]
    skipped_drifted_count: int = 0                                    # S6b


def _rollback_applied(
    applied: list[tuple[FileEditRecord, str]], chats_dir: str | None = None,
) -> None:
    """Restore on-disk content for each successfully-reverted op (best-effort).

    Reverse order. EditLog ledger removal is NOT undone (record() with
    original timestamp is not exposed); files are restored to their
    pre-revert state, which is the user's primary concern. A restored chat under
    *chats_dir* has its minted identity re-asserted (obligation 2).
    """
    from server.engine_rebuild.portable_revert_path import to_target, current_root_and_uuid
    _root, _ = current_root_and_uuid()
    for record, captured in reversed(applied):
        _abs = to_target(record.path, record.path_portable, _root)
        if _abs is None:
            _log.error("rollback: cannot resolve %s; skipped", record.path)
            continue
        try:
            _pre_uuid = chat_uuid_before_restore(_abs, chats_dir)
            _atomic_replace(_abs, captured)
            reassert_chat_identity_after_restore(_abs, chats_dir, _pre_uuid)
        except Exception:  # noqa: BLE001 -- best-effort rollback
            _log.exception("rollback: failed to restore %s", _abs)


def _emit_composite_event(
    *, scope: str, chat_file: str, chats_dir: str, reverted_count: int
) -> str | None:
    """Append the composite ide_event row. Best-effort; never blocks success."""
    iso_now = datetime.now(timezone.utc).isoformat()
    body_by_scope = {
        "card": f"User reverted one file edit at {iso_now}.",
        "fork": f"fork at {iso_now} -- chat truncated (file state preserved).",
        "rewind": f"rewind at {iso_now} -- {reverted_count} file change(s) rolled back (chat history preserved).",
        "fork_and_rewind": (
            f"fork_and_rewind at {iso_now} -- {reverted_count} file change(s) "
            f"rolled back; chat truncated."
        ),
    }
    event_type = "revert" if scope == "card" else scope
    body = body_by_scope[scope]
    try:
        return persist_ide_event(
            chat_filename=chat_file,
            event_type=event_type,
            text=body,
            metadata={"scope": scope, "reverted_count": reverted_count},
            chats_dir=chats_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- best-effort bookkeeping
        _log.warning("composite ide_event emit failed (%s)", exc)
        return None


def _archive_heartbeat_pins_for_removed_ids(project_root: str, removed_ids: set[str]) -> None:
    """Mark Heartbeat pins whose source message was truncated as archived."""
    if not project_root or not removed_ids:
        return
    try:
        from server.engine.heartbeat.paths import resolve_pins_path
    except Exception:  # noqa: BLE001 -- pin store is optional on this path
        return
    path = resolve_pins_path(project_root)
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 -- corrupt pin file must not block rewind
        return
    pins = data if isinstance(data, list) else (data.get("pins") if isinstance(data, dict) else None)
    if not isinstance(pins, list):
        return
    now = datetime.now(timezone.utc).isoformat()
    changed = False
    for pin in pins:
        if not isinstance(pin, dict):
            continue
        if pin.get("source_message_id") in removed_ids and not pin.get("archived_at"):
            pin["archived_at"] = now
            changed = True
    if not changed:
        return
    payload = pins if isinstance(data, list) else {**data, "pins": pins}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _execute_og_revert(
    *,
    chat_file: str,
    session_id: str,
    chats_dir: str,
    at_message_index: int | None,
    anchor_message_id: str | None = None,
    working_dir: str | None = None,
) -> _ExecuteOutcome:
    """OG Revert (Sprint 12.6 Slice 8) -- time-travel via the redux engine.

    Replaces the per-record ``revert_last`` loop with
    ``compute_revert_diff`` + ``execute_revert`` from
    ``server.engine_rebuild.revert_engine_redux``. Best-effort per-file
    revert: one failure does not block the rest. Chat is truncated at the
    anchor regardless of partial file outcomes so the modal's "this cannot
    be undone" framing remains accurate.

    Cross-axis ordering (spec section 8.3 atomicity boundary):
      1. File revert runs first (best-effort).
      2. Chat truncation runs second; truncation failure is surfaced via
         _ExecuteOutcome.error_kind = 'chat_truncation_failed'.
      3. An ide_event row of type 'og_revert' is appended last with pill
         metadata so a future chat renderer can reconstruct the in-chat
         OG Revert pill from persisted state.

    Path collation: when two EditLog records target the same path within
    the revert window, the OLDEST is kept so the redux engine reverts to
    the backup state captured at the time-travel target (spec section
    8.1 disk-vs-backup line-diff anchored at the pre_content snapshot).

    BUG-3-prime: ``anchor_message_id`` (persistent msg.id) is preferred
    over ``at_message_index`` (deprecated filtered DOM position). When
    ``anchor_message_id`` is provided the helper resolves it to the raw
    chat-file array index server-side so the truncation boundary is always
    correct even in chats with interleaved ide_event rows.
    """
    # Track-3 S4 coupling guard: refuse the revert axis when the active root
    # and the chat's marker workspace are not provably the same project.
    from server.engine_rebuild.portable_revert_path import (
        to_target, coupling_ok, current_root_and_uuid,
    )
    _root, _puid = current_root_and_uuid()
    if not coupling_ok(_root, _puid, chats_dir or ""):
        return _ExecuteOutcome(
            status="error", reverted_count=0, ide_event_id=None,
            new_history_length=None, error_kind="ambiguous_root",
            error_message="project root ambiguous; revert refused",
        )

    try:
        from server.chatsync import TurnGate
        held = TurnGate.get_instance().current(chat_file)
    except Exception:  # noqa: BLE001 -- a missing gate must not invent a lock
        held = None
    if held:
        return _ExecuteOutcome(
            status="error",
            reverted_count=0,
            ide_event_id=None,
            new_history_length=None,
            error_kind="turn_in_flight",
            error_message="turn_in_flight",
        )

    # Resolve anchor_message_id to raw array index when present (BUG-3-prime).
    # Prefer id-based resolution; fall back to at_message_index for callers
    # that have not yet migrated (e.g. direct test invocations using the
    # deprecated at_message_index kwarg).
    if anchor_message_id:
        raw_msgs = _read_chat_messages(chat_file, chats_dir)
        resolved = _resolve_index_by_message_id(raw_msgs, anchor_message_id)
        if resolved is not None:
            at_message_index = resolved
        elif not isinstance(at_message_index, int) or at_message_index < 0:
            return _ExecuteOutcome(
                status="error",
                reverted_count=0,
                ide_event_id=None,
                new_history_length=None,
                error_kind="validation",
                error_message="'anchor_message_id' did not match any message in this chat.",
            )

    if not isinstance(at_message_index, int) or at_message_index < 0:
        return _ExecuteOutcome(
            status="error",
            reverted_count=0,
            ide_event_id=None,
            new_history_length=None,
            error_kind="validation",
            error_message="OG Revert requires a non-negative 'at_message_index'.",
        )

    with _REVERT_BATCH_LOCK:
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
        reverted_count = 0
        # S6b: defaults to empty when no file axis runs (oldest_by_path empty);
        # the success return + ide_event reference it unconditionally.
        skipped_drifted: list = []
        if oldest_by_path:
            # Slice 12c Task B fix for the second half of Bug D: classify each
            # path against its OLDEST record within the revert window, not
            # against EditLog.most_recent_for_path (which is what
            # _redux_compute_revert_diff does internally). The latter picks the
            # latest MODIFY for a CREATE-then-MODIFY file and produces a
            # spurious "restore to empty" instead of a delete.
            diff_records = []
            for path, rec in oldest_by_path.items():
                if not rec.path_portable and rec.origin_project and rec.origin_project != _puid:
                    # outside-root edit, project moved -> refuse this path
                    continue
                _abs = to_target(path, rec.path_portable, _root)
                if _abs is None:
                    continue
                diff_records.append(_redux_classify_file(_abs, rec))
            execute_result = _redux_execute_revert(
                diff_records, session_id, edit_log=edit_log, chats_dir=chats_dir,
            )
            reverted_count = execute_result.succeeded
            skipped_drifted = [
                {"path": s.path, "reason": s.reason, "words": kept_words(s.path, s.reason)}
                for s in execute_result.skipped_drifted
            ]

        chat_path = str(Path(chats_dir) / chat_file)
        raw_before = _read_chat_messages(chat_file, chats_dir)
        removed_ids = {
            m.get("id") for m in raw_before[at_message_index:]
            if isinstance(m, dict) and isinstance(m.get("id"), str)
        }
        # Spec section 2 row 2: OG Revert discards the anchor message along
        # with everything after it (the anchor's text is auto-populated into
        # the prompt input per section 11, so the row itself leaves chat
        # history). _truncate_chat retains [0..retain_through_index]
        # inclusive, so the correct argument is at_message_index - 1.
        retain_through = at_message_index - 1
        if retain_through < 0:
            # at_message_index == 0: the anchor is the very first message,
            # so the entire chat history is discarded. The truncator rejects a
            # negative retain_through_index; the chat is cleared directly by the
            # extracted reset_chat_in_place leg (S1a.2c, CQ I1), which holds the
            # same per-file lock (registry A) the truncator acquires.
            from server.routes.engine_rebuild_revert_chat import reset_chat_in_place
            try:
                reset_chat_in_place(chat_path)
            except (OSError, FileNotFoundError) as exc:
                return _ExecuteOutcome(
                    status="error",
                    reverted_count=reverted_count,
                    ide_event_id=None,
                    new_history_length=None,
                    error_kind="chat_truncation_failed",
                    error_message=str(exc),
                )
            new_history_length = 0
        else:
            try:
                trunc_result = _truncate_chat(chat_path, retain_through)
            except (IndexError, FileNotFoundError, ValueError, OSError) as exc:
                # ValueError covers malformed JSON too: chat_io strict mode
                # converts JSONDecodeError (a ValueError subclass) to ValueError.
                return _ExecuteOutcome(
                    status="error",
                    reverted_count=reverted_count,
                    ide_event_id=None,
                    new_history_length=None,
                    error_kind="chat_truncation_failed",
                    error_message=str(exc),
                )
            new_history_length = trunc_result["retained_count"]

        try:
            _archive_heartbeat_pins_for_removed_ids(working_dir or _root, removed_ids)
        except Exception as exc:  # noqa: BLE001 -- pin cleanup is best-effort
            _log.warning("heartbeat pin archive after rewind failed (%s)", exc)

        iso_now = datetime.now(timezone.utc).isoformat()
        body = (
            f"og_revert at {iso_now} -- {reverted_count} file change(s) "
            f"rolled back; chat truncated from message {at_message_index} onward."
        )
        try:
            event_id = persist_ide_event(
                chat_filename=chat_file,
                event_type="og_revert",
                text=body,
                metadata={
                    "scope": "rewind",
                    "anchor_message_index": at_message_index,
                    "reverted_count": reverted_count,
                    "skipped_drifted_count": len(skipped_drifted),
                    "timestamp_iso": iso_now,
                },
                chats_dir=chats_dir,
            )
        except Exception as exc:  # noqa: BLE001 -- best-effort bookkeeping
            _log.warning("og_revert ide_event emit failed (%s)", exc)
            event_id = None

        try:
            from server.chatsync import record_mutation
            record_mutation(
                chat_file,
                "revert_applied",
                {
                    "truncate_from": at_message_index,
                    "anchor_message_id": anchor_message_id or "",
                },
            )
        except Exception as exc:  # noqa: BLE001 -- other window still has pollHistory
            _log.warning("og_revert chatsync emit failed (%s)", exc)

    # Post-revert: if roles.json was restored, reset orphaned role assignments
    role_reset_models = []
    try:
        from server.agent_manager import get_agent_manager
        relay_dir = os.path.join(
            state.get_active_project_root() if callable(getattr(state, 'get_active_project_root', None)) else os.getcwd(),
            "relay",
        )
        am = get_agent_manager(relay_dir)
        am._load_roles()
        role_reset_models = am.reset_orphaned_role_assignments()
        if role_reset_models:
            _log.info("Post-revert: reset %d model(s) to default role: %s", len(role_reset_models), role_reset_models)
    except Exception as exc:
        _log.warning("Post-revert role reset check failed: %s", exc)

    return _ExecuteOutcome(
        status="ok",
        reverted_count=reverted_count,
        ide_event_id=event_id,
        new_history_length=new_history_length,
        role_reset_models=role_reset_models,
        skipped_drifted=skipped_drifted,
        skipped_drifted_count=len(skipped_drifted),
    )


def execute_revert_action(
    *,
    scope: str,
    chat_file: str,
    session_id: str,
    chats_dir: str,
    working_dir: str,
    card_op_id: str | None = None,
    at_message_index: int | None = None,
    anchor_message_id: str | None = None,
) -> _ExecuteOutcome:
    """Apply a revert batch atomically across the file and chat axes.

    Spec Section 5.5 cross-axis ordering invariant (BINDING):
      1. File revert ALWAYS runs FIRST.
      2. Chat truncation runs ONLY after every per-file revert succeeds.
      3. On any per-file failure, applied reverts are rolled back (best
         effort) and the helper aborts BEFORE any chat mutation.

    Variant 1 (scope="fork") skips Axis 1 entirely; chat truncation runs alone.

    Sprint 12.6 Slice 8: scope="rewind" (OG Revert) routes to
    ``_execute_og_revert`` which uses the redux engine and adds chat
    truncation per spec section 2 row 2. Other scopes fall through to the
    Sprint 12 Wave 1B path below unchanged.
    """
    if scope == "rewind":
        return _execute_og_revert(
            chat_file=chat_file,
            session_id=session_id,
            chats_dir=chats_dir,
            at_message_index=at_message_index,
            anchor_message_id=anchor_message_id,
            working_dir=working_dir,
        )

    # Track-3 S4 coupling guard for the file-revert axis (card / fork_and_rewind).
    from server.engine_rebuild.portable_revert_path import (
        to_target, coupling_ok, current_root_and_uuid,
    )
    _root, _puid = current_root_and_uuid()
    revert_files = scope in ("rewind", "fork_and_rewind", "card")
    if revert_files and not coupling_ok(working_dir, _puid, chats_dir or ""):
        return _ExecuteOutcome(
            status="error", reverted_count=0, ide_event_id=None,
            new_history_length=None, error_kind="ambiguous_root",
            error_message="project root ambiguous; revert refused",
        )
    truncate_chat = scope in ("fork", "fork_and_rewind")
    reverted_count = 0
    new_history_length: int | None = None

    with _REVERT_BATCH_LOCK:
        # ---- Axis 1: file revert (always first when active) ----
        if revert_files:
            if scope == "card":
                record = _find_record_by_id(session_id, card_op_id or "")
                if record is None:
                    return _ExecuteOutcome(
                        status="error", reverted_count=0, ide_event_id=None,
                        new_history_length=None, error_kind="no_history",
                        error_message="No EditLog record found for the requested op id.",
                    )
                target_records = [record]
            else:
                anchor_ts = _anchor_timestamp_at_message(
                    chat_file, chats_dir, at_message_index,
                )
                target_records = list(reversed(_affected_files_for_session(
                    session_id, min_timestamp_iso=anchor_ts,
                )))

            applied: list[tuple[FileEditRecord, str]] = []
            for record in target_records:
                # Capture current on-disk content so we can roll back this op
                # if a later op fails. None on read failure; rollback skips it.
                # Track-3 S4: resolve the stored (relative) key to its current
                # absolute before reading from disk.
                _cap_abs = to_target(record.path, record.path_portable, _root)
                try:
                    captured = (
                        Path(_cap_abs).read_text(encoding="utf-8")
                        if _cap_abs else None
                    )
                except (FileNotFoundError, UnicodeDecodeError, OSError):
                    captured = None

                result = revert_last(session_id, record.path, working_dir=working_dir,
                                     chats_dir=chats_dir)
                if result.kind == "no_history":
                    # Concurrently popped; benign skip.
                    continue
                if not result.ok or not result.reverted:
                    _rollback_applied(applied, chats_dir=chats_dir)
                    return _ExecuteOutcome(
                        status="error", reverted_count=0, ide_event_id=None,
                        new_history_length=None, error_kind=result.kind,
                        error_message=result.error or "File revert failed.",
                    )
                if captured is not None:
                    applied.append((record, captured))
                reverted_count += 1

        # ---- Axis 2: chat truncation (only after Axis 1 fully succeeds) ----
        if truncate_chat:
            chat_path = str(Path(chats_dir) / chat_file)
            try:
                trunc_result = _truncate_chat(chat_path, at_message_index or 0)
            except (IndexError, FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
                # File-axis already landed; we cannot un-revert ledger pops.
                # Surface the truncation failure as the user-facing error.
                return _ExecuteOutcome(
                    status="error", reverted_count=reverted_count, ide_event_id=None,
                    new_history_length=None, error_kind="chat_truncation_failed",
                    error_message=str(exc),
                )
            new_history_length = trunc_result["retained_count"]

        # ---- Composite ide_event emission (under the lock so a concurrent
        # execute cannot interleave its own event between this batch's axes) ----
        event_id = _emit_composite_event(
            scope=scope, chat_file=chat_file, chats_dir=chats_dir,
            reverted_count=reverted_count,
        )

    if new_history_length is None:
        # Files-only path (scope="rewind"): chat unchanged. Read current length.
        new_history_length = len(_read_chat_messages(chat_file, chats_dir))

    return _ExecuteOutcome(
        status="ok", reverted_count=reverted_count,
        ide_event_id=event_id, new_history_length=new_history_length,
    )


# -------- HTTP handlers for /preview and /execute --
# Shared request helpers (_validate_request_body, _resolve_chats_dir,
# _resolve_working_dir, _send_err) live in engine_rebuild_revert_core and are
# imported above.


def _handle_preview(handler) -> bool:
    """POST /api/engine-rebuild/revert/preview."""
    data = read_json_body(handler)
    if data is None:
        return True
    body, err = _validate_request_body(data, expect_token=False)
    if body is None:
        return _send_err(handler, code="validation", error=err or "", status=400)

    try:
        preview = compute_revert_preview(
            scope=body["scope"], chat_file=body["chat_file"],
            session_id=body["session_id"], chats_dir=_resolve_chats_dir(),
            card_op_id=body.get("card_op_id"),
            at_message_index=body.get("at_message_index"),
            anchor_message_id=body.get("anchor_message_id"),
        )
    except Exception as exc:  # noqa: BLE001
        _log.exception("revert preview unexpected failure")
        return _send_err(handler, code="internal",
                         error=f"Internal server error: {type(exc).__name__}", status=500)

    token_payload = {k: body.get(k) for k in
                     ("scope", "chat_file", "session_id", "card_op_id",
                      "at_message_index", "anchor_message_id")}
    response = dict(preview)
    response["ok"] = True
    response["confirm_token"] = _issue_confirm_token(token_payload, body["session_id"])
    send_json_response(handler, response, status=200)
    return True


def _handle_execute(handler) -> bool:
    """POST /api/engine-rebuild/revert/execute."""
    data = read_json_body(handler)
    if data is None:
        return True
    body, err = _validate_request_body(data, expect_token=True)
    if body is None:
        return _send_err(handler, code="validation", error=err or "", status=400)

    registered = _consume_confirm_token(body["confirm_token"], body["session_id"])
    if registered is None:
        return _send_err(handler, code="stale_confirm_token",
                         error="The confirm_token is unknown, expired, or scoped to a different session.",
                         status=409)

    # Body must match what was previewed; otherwise the user approved a
    # different scope/target than this execute is asking us to apply.
    for key in ("scope", "chat_file", "card_op_id", "at_message_index",
                "anchor_message_id"):
        if body.get(key) != registered.get(key):
            return _send_err(handler, code="stale_confirm_token",
                             error="Request body does not match the payload that was previewed.",
                             status=409)

    try:
        outcome = execute_revert_action(
            scope=body["scope"], chat_file=body["chat_file"],
            session_id=body["session_id"], chats_dir=_resolve_chats_dir(),
            working_dir=_resolve_working_dir(),
            card_op_id=body.get("card_op_id"),
            at_message_index=body.get("at_message_index"),
            anchor_message_id=body.get("anchor_message_id"),
        )
    except Exception as exc:  # noqa: BLE001
        _log.exception("revert execute unexpected failure")
        return _send_err(handler, code="internal",
                         error=f"Internal server error: {type(exc).__name__}", status=500)

    if outcome.status == "ok":
        response = {
            "ok": True, "status": "ok",
            "reverted_count": outcome.reverted_count,
            "ide_event_id": outcome.ide_event_id,
            "new_history_length": outcome.new_history_length,
            "skipped_drifted": outcome.skipped_drifted,
            "skipped_drifted_count": outcome.skipped_drifted_count,
        }
        if outcome.role_reset_models:
            response["role_reset_models"] = outcome.role_reset_models
        send_json_response(handler, response, status=200)
    else:
        status_code = 409 if outcome.error_kind in (
            "hash_mismatch", "ambiguous_root", "outside_root_moved",
        ) else 500
        send_json_response(handler, {
            "ok": False, "status": "error",
            "code": outcome.error_kind or "execute_failed",
            "error": outcome.error_message,
            "reverted_count": outcome.reverted_count,
        }, status=status_code)
    return True
