"""Shared foundation for the Rebuild-engine revert surface.

Decompose of the oversized ``engine_rebuild_revert`` module (Sprint 12.8).
This module is the STAR ROOT: it holds the cross-module shared primitives --
the single ``_REVERT_BATCH_LOCK`` batch lock, the pure ``revert_last`` core,
the atomic-write primitive, the ``RevertResult`` dataclass + its wire
translators, and the request helpers shared by the endpoint leaves. It imports
NOTHING from the entry module or any leaf (``_execute`` / ``_regenerate`` /
``_fork``); the leaves and the entry dispatcher import FROM here. This is a
PURE MOVE -- every symbol below is byte-identical to its prior inline form in
``engine_rebuild_revert``.

SHARED-LOCK INVARIANT (data-loss critical): ``_REVERT_BATCH_LOCK`` is defined
ONCE here and imported by ``_execute`` (preview/execute + OG-revert),
``_regenerate``, and ``_fork`` (fork-and-rewind). It serializes the EXECUTE
batch across every revert axis so concurrent batches cannot interleave their
cross-record sequences. Re-declaring the lock in any leaf would split it into
independent locks -> no cross-module mutual exclusion -> concurrent
execute/regenerate/fork-and-rewind interleave -> revert-ledger corruption =
DATA LOSS. NEVER re-declare it; always import it from this module.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tempfile
import threading
from pathlib import Path

from server.core.chat_io import (
    chat_uuid_before_restore,
    reassert_chat_identity_after_restore,
)
from server.engine_rebuild import ide_write_ledger
from server.engine_rebuild.portable_revert_path import (
    LEADS_ELSEWHERE, kept_words, undo_leads_elsewhere,
)
from server.engine_rebuild.atomic_io import atomic_write_bytes
from server.engine_rebuild.edit_log import compute_content_hash, get_default_edit_log
from server.routes.handler_utils import send_json_response
from server.routes.revert_preview_compute import _compute_filtered_roles_target
from server.routes.shared_state import state


_log = logging.getLogger(__name__)


# Serializes the EXECUTE batch across both axes. Preview is read-only and does not
# hold this lock. EditLog has its own per-method lock; this lock spans the cross-
# record sequence in execute_revert_action so concurrent batches cannot interleave.
_REVERT_BATCH_LOCK = threading.Lock()


def _revert_write_content(resolved_path: str, pre_content: str) -> str:
    """Return the content to actually write on revert, respecting manual deletes.

    For ``roles.json``: filter out roles the user manually deleted (per the
    role_audit log) so reverting the file doesn't override the user's
    explicit choice to delete those roles. For other paths or when no
    user-delete filter applies, the raw pre_content is returned unchanged.
    """
    if not resolved_path.lower().endswith("roles.json"):
        return pre_content
    audit_log_path = os.path.join(
        os.path.dirname(resolved_path), "role_audit.log.jsonl",
    )
    filtered = _compute_filtered_roles_target(pre_content, audit_log_path)
    return filtered if filtered is not None else pre_content


# ===================================================================
# Path normalization helper
# ===================================================================


def _resolve_revert_path(path: str, working_dir: str) -> str:
    """Normalize an incoming revert path to an absolute string.

    Mirrors ``StagingArea._resolve`` exactly so the lookup key produced
    here matches what was recorded at commit time: relative paths are
    joined against a resolved working_dir; the joined result is made
    absolute without resolving symlinks (same asymmetry as staging).
    """
    p = Path(path)
    if not p.is_absolute():
        p = Path(working_dir).resolve() / p
    return str(p.absolute())
"""The single supported route for the revert-last endpoint."""


# Specific hash-mismatch error copy used by the frontend (T4) verbatim.
# Keep this string version-stable; downstream UI code may match against it.
_HASH_MISMATCH_ERROR = (
    "File modified externally since the edit was recorded; revert refused "
    "to avoid overwriting out-of-band changes."
)
# The file holds a LATER recorded change to the same file (an older change is
# being undone first). Same kind (hash_mismatch), plainer words.
_LATER_CHANGE_FIRST_ERROR = (
    "A later change to this file was made after this one; "
    "undo the later change first."
)
# cardrevert (C3): a card named an older tool_use_id on the same path while a
# newer recorded change to that path still stands.
_CARD_LATER_CHANGE_ERROR = "Undo the later change to this file first."
_MAX_TOOL_USE_ID_LEN = 256


def _validate_tool_use_id(raw) -> tuple[str | None, str | None]:
    """Normalize and validate an incoming ``tool_use_id`` field."""
    if raw is None:
        return "", None
    if isinstance(raw, str) and len(raw) <= _MAX_TOOL_USE_ID_LEN:
        return raw, None
    return None, "Invalid 'tool_use_id' in request body."


# ===================================================================
# Result dataclass
# ===================================================================


@dataclasses.dataclass(frozen=True)
class RevertResult:
    """Outcome of one ``revert_last`` invocation.

    Frozen so a result captured at one point cannot be silently mutated
    before the HTTP wrapper reads it. The ``kind`` field is the load-bearing
    discriminator -- HTTP status mapping in ``handle_post`` switches on it
    and so will the T4 frontend renderer.
    """

    ok: bool
    """True iff the request completed without an unrecoverable error.

    ``no_history`` is considered ok=True (benign): there was simply
    nothing to revert. ``hash_mismatch``, ``file_missing``, and
    ``atomic_write_failed`` are all ok=False.
    """

    reverted: bool
    """True iff a revert actually applied to disk.

    Always False on every kind other than ``reverted``. The T4 UI uses
    this to decide whether to show a success animation or an error toast.
    """

    error: str | None
    """Human-readable error message, or None on success / no_history.

    For ``hash_mismatch`` this is the canonical "modified externally"
    copy that T4 may surface verbatim.
    """

    kind: str
    """Discriminator -- one of:

    - ``"reverted"`` -- a record was found, the hash matched, and
      ``pre_content`` was written to disk.
    - ``"no_history"`` -- no record exists for ``(session_id, path)``.
      Treated as benign.
    - ``"hash_mismatch"`` -- a record exists but the file's current hash
      does not match the recorded ``post_content_hash``. Revert refused.
    - ``"file_missing"`` -- a record exists but the file no longer
      exists on disk.
    - ``"atomic_write_failed"`` -- the hash matched but the atomic
      replace failed; the file is unchanged.
    - ``"validation"`` -- HTTP-only; the request body was malformed.
    - ``"ambiguous_root"`` -- Track-3 S4; the active project root and the
      chat's marker workspace are not provably the same project (uncoupled
      startup window / desynced switch), or a portable key resolved outside
      the root. Revert refused; nothing written.
    - ``"outside_root_moved"`` -- Track-3 S4; an outside-root (non-portable)
      record whose write-time ``origin_project`` no longer matches the
      current project. Refused so a frozen absolute is never replayed into a
      changed project context.
    """

    edit_id: str | None = None
    """Populated only on kind="reverted"; the consumed FileEditRecord's id."""

    operation: str | None = None
    """Populated only on kind="reverted"; the operation label from the consumed record.

    Carries the raw value stored in FileEditRecord.operation (e.g., ``"edit"``
    or ``"write"``).  Used by the ide_event emission step in ``handle_post``
    to describe what was undone.  NOT included in the wire payload produced by
    ``_serialize_result`` -- the frontend contract is unchanged.
    """


# ===================================================================
# Pure core
# ===================================================================


def revert_last(
    session_id: str, path: str, working_dir: str | None = None,
    chats_dir: str | None = None, *, tool_use_id: str | None = "",
) -> RevertResult:
    """Look up the most recent recorded mutation and replay it onto disk.

    Pure function over the (EditLog, filesystem) pair. The HTTP wrapper
    in ``handle_post`` translates the returned ``RevertResult`` into a
    JSON response; tests bypass the HTTP layer entirely.

    When *working_dir* is provided the incoming *path* is normalized to an
    absolute string via ``_resolve_revert_path`` before all downstream
    operations. This bridges the gap between the relative path the revert
    route receives from the frontend and the absolute path that
    ``StagingArea._resolve`` stored at commit time.

    When *working_dir* is ``None`` the raw *path* is used as-is, preserving
    the previous behavior for callers that already supply an absolute path.
    """
    clean_tool_use_id, id_err = _validate_tool_use_id(tool_use_id)
    if id_err is not None:
        return RevertResult(
            ok=False,
            reverted=False,
            error=id_err,
            kind="validation",
        )

    from server.engine_rebuild.portable_revert_path import (
        to_stored, to_target, coupling_ok, current_root_and_uuid,
    )
    _root, _puid = current_root_and_uuid()
    # Coupling guard: refuse when the active root and the chat's marker
    # workspace are not provably the same project (the uncoupled startup
    # window, or a desynced switch). Side-effect-free (Track-3 S4 §3.3).
    if working_dir is not None and not coupling_ok(working_dir, _puid, chats_dir or ""):
        return RevertResult(
            ok=False, reverted=False,
            error="project root ambiguous; revert refused",
            kind="ambiguous_root",
        )
    # Normalize the incoming path to the STORED form for the lookup so a moved
    # project's in-root relative key matches what the recorder persisted.
    incoming_abs = (
        _resolve_revert_path(path, working_dir) if working_dir is not None else path
    )
    lookup_key, _ = to_stored(incoming_abs, working_dir or "")

    log = get_default_edit_log()
    record, blocked_by_later = log.find_for_revert(session_id, lookup_key, clean_tool_use_id or "")
    if record is None:
        return RevertResult(
            ok=True,
            reverted=False,
            error=None,
            kind="no_history",
        )
    if blocked_by_later:
        return RevertResult(
            ok=False,
            reverted=False,
            error=_CARD_LATER_CHANGE_ERROR,
            kind="later_change_first",
        )

    # Outside-root: refuse after a move (project context changed since write).
    if not record.path_portable and record.origin_project and record.origin_project != _puid:
        return RevertResult(
            ok=False, reverted=False,
            error="outside-root edit not revertable after project move",
            kind="outside_root_moved",
        )

    # Resolve the stored key back to a current-absolute disk target.
    resolved_path = to_target(record.path, record.path_portable, working_dir or "")
    if resolved_path is None:
        return RevertResult(
            ok=False, reverted=False,
            error="revert target escaped project root; refused",
            kind="ambiguous_root",
        )
    if undo_leads_elsewhere(resolved_path, working_dir):
        # toolsfirst S2: a link on the way now leads outside or to a protected
        # file. The card's refusal kind, with the sentence that says why.
        return RevertResult(
            ok=False, reverted=False, kind="hash_mismatch",
            error=kept_words(resolved_path, LEADS_ELSEWHERE),
        )

    # Out-of-band edit detection: the file's CURRENT content must match
    # the post_content_hash recorded at edit time. If not, the file was
    # modified outside our timeline and reverting would silently overwrite
    # that change. Refuse rather than corrupt.
    file_deleted = False
    try:
        current_content = Path(resolved_path).read_text(encoding="utf-8")
    except FileNotFoundError:
        file_deleted = True
        current_content = None
    except UnicodeDecodeError:
        _log.warning("revert_last: target file is not valid UTF-8 at %s", resolved_path)
        return RevertResult(
            ok=False,
            reverted=False,
            error="The target file is no longer valid UTF-8 text.",
            kind="hash_mismatch",
        )

    if file_deleted:
        if record.is_create:
            # Created by AI, already deleted — desired revert state achieved.
            _log.info(
                "revert_last: created file already deleted at %s (session=%s edit_id=%s)",
                resolved_path, session_id, record.edit_id,
            )
            completed_edit_id = record.edit_id
            completed_operation = record.operation
            log.remove_record(completed_edit_id)
            return RevertResult(
                ok=True,
                reverted=True,
                error=None,
                kind="reverted",
                edit_id=completed_edit_id,
                operation=completed_operation,
            )
        # Modified by AI but deleted since — recreate from backup.
        _log.info(
            "revert_last: recreating deleted file at %s from backup (session=%s edit_id=%s)",
            resolved_path, session_id, record.edit_id,
        )
        try:
            parent = Path(resolved_path).parent
            os.makedirs(parent, exist_ok=True)
            _pre_uuid = chat_uuid_before_restore(resolved_path, chats_dir)
            _atomic_replace(resolved_path, _revert_write_content(resolved_path, record.pre_content))
            reassert_chat_identity_after_restore(resolved_path, chats_dir, _pre_uuid)
        except Exception as exc:  # noqa: BLE001 -- intentionally wide: surface sanitized error.
            _log.exception("revert_last: recreate failed for %s", resolved_path)
            return RevertResult(
                ok=False,
                reverted=False,
                error=f"Failed to recreate deleted file: {exc!s}",
                kind="atomic_write_failed",
            )
        completed_edit_id = record.edit_id
        completed_operation = record.operation
        log.remove_record(completed_edit_id)
        return RevertResult(
            ok=True,
            reverted=True,
            error=None,
            kind="reverted",
            edit_id=completed_edit_id,
            operation=completed_operation,
        )

    current_hash = compute_content_hash(current_content)
    if current_hash != record.post_content_hash:
        _log.warning(
            "revert_last: hash mismatch for %s (session=%s record=%s)",
            resolved_path,
            session_id,
            record.edit_id,
        )
        return RevertResult(
            ok=False,
            reverted=False,
            error=(
                _LATER_CHANGE_FIRST_ERROR
                if log.later_change_matches(record, current_hash)
                else _HASH_MISMATCH_ERROR
            ),
            kind="hash_mismatch",
        )

    # Hash matched. Atomically replace the file with the recorded
    # pre_content. On failure, the on-disk content is untouched and
    # the record stays in the log so the user can retry.
    try:
        _pre_uuid = chat_uuid_before_restore(resolved_path, chats_dir)
        _undo_write(resolved_path, record)
        reassert_chat_identity_after_restore(resolved_path, chats_dir, _pre_uuid)
    except _ChangedUnderLock:
        _log.warning("revert_last: %s changed before its removal (session=%s record=%s)",
                     resolved_path, session_id, record.edit_id)
        return RevertResult(ok=False, reverted=False, error=_HASH_MISMATCH_ERROR,
                            kind="hash_mismatch")
    except Exception as exc:  # noqa: BLE001 -- intentionally wide: we surface a sanitized error.
        _log.exception("revert_last: atomic write failed for %s", resolved_path)
        return RevertResult(
            ok=False,
            reverted=False,
            error=f"Atomic write failed: {exc!s}",
            kind="atomic_write_failed",
        )

    # Capture operation label BEFORE consuming the record so the caller
    # can describe what was undone (e.g., in an ide_event chat message).
    completed_operation = record.operation
    completed_edit_id = record.edit_id

    log.remove_record(completed_edit_id)
    _log.info(
        "revert_last: reverted %s (session=%s edit_id=%s)",
        resolved_path,
        session_id,
        completed_edit_id,
    )
    return RevertResult(
        ok=True,
        reverted=True,
        error=None,
        kind="reverted",
        edit_id=completed_edit_id,
        operation=completed_operation,
    )


# ===================================================================
# Atomic-write primitive -- delegates to the shared Rebuild primitive
# (server/engine_rebuild/atomic_io.py). Track-3 S5 convergence.
# ===================================================================


def _atomic_replace(path: str, new_content: str) -> None:
    """Overwrite *path* with *new_content* atomically (UTF-8 encoded).

    Thin wrapper over the shared ``atomic_write_bytes`` primitive, which
    carries the write-temp + fsync + mode-preserve + atomic os.replace policy
    and RAISES FileNotFoundError on a missing parent directory rather than
    creating directories the user did not authorize.
    """
    with ide_write_ledger.writing(path):   # shellrecord: an undo is not a command's change
        atomic_write_bytes(path, new_content.encode("utf-8"))


# The EditLog operation a store writer gives a record of a file it CREATED so the Undo
# removes that file (persona-c2a fix1: role_write's create -- an empty role file would be
# listed as a role). Any other create record keeps the old Undo: the file is emptied.
REMOVE_ON_UNDO = "create"


class _ChangedUnderLock(Exception):
    """The file a create made changed between revert_last's hash check and the removal."""


def _undo_write(path: str, record) -> None:
    """Put *path* back as *record* found it: remove a file a ``REMOVE_ON_UNDO`` create made,
    else write the record's pre_content back. The removal re-reads the hash and removes under
    the file's store lock (persona-c2a fix2), so a save made after revert_last's check -- the
    person's editor, the panel -- is never removed: ``_ChangedUnderLock`` refuses the Undo."""
    if record.is_create and record.operation == REMOVE_ON_UNDO:
        from server.engine_rebuild.makeup.store import lock_for
        with lock_for(Path(path)):
            try:
                now = Path(path).read_text(encoding="utf-8")
            except FileNotFoundError:
                return              # already gone: the Undo's end state
            except UnicodeDecodeError:
                raise _ChangedUnderLock() from None
            if compute_content_hash(now) != record.post_content_hash:
                raise _ChangedUnderLock()
            with ide_write_ledger.writing(path):
                os.remove(path)
        return
    _atomic_replace(path, _revert_write_content(path, record.pre_content))


# ===================================================================
# Result -> response translation
# ===================================================================


def _http_status_for_result(result: RevertResult) -> int:
    """Map a RevertResult's kind to its outward HTTP status code."""
    return {
        "reverted": 200,
        "no_history": 200,
        "later_change_first": 409,
        "hash_mismatch": 409,
        "file_missing": 404,
        "validation": 400,
        "atomic_write_failed": 500,
        # Track-3 S4 refusals: benign-but-refused, not server errors.
        "ambiguous_root": 409,
        "outside_root_moved": 409,
    }.get(result.kind, 500)


def _serialize_result(result: RevertResult) -> dict:
    """Translate a RevertResult into the JSON envelope on the wire.

    The shape varies by kind so the wire payload stays as small as the
    contract permits and so optional fields (``edit_id`` on success;
    ``error`` on failure) are present only when meaningful.
    """
    if result.kind == "reverted":
        body: dict = {
            "ok": True,
            "reverted": True,
            "kind": "reverted",
            "edit_id": result.edit_id,
        }
        return body
    if result.kind == "no_history":
        return {
            "ok": True,
            "reverted": False,
            "kind": "no_history",
        }
    # All remaining kinds carry an error message.
    return {
        "ok": result.ok,
        "reverted": False,
        "kind": result.kind,
        "error": result.error,
    }


# ===================================================================
# Shared request helpers (preview / execute / regenerate / fork)
# ===================================================================

_VALID_SCOPES = ("card", "fork", "rewind", "fork_and_rewind")


def _validate_request_body(data, *, expect_token: bool) -> tuple[dict | None, str | None]:
    """Shared validation; returns (body, None) on success or (None, err)."""
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."
    scope = data.get("scope")
    if scope not in _VALID_SCOPES:
        return None, f"Invalid scope; expected one of {_VALID_SCOPES}."
    chat_file = data.get("chat_file")
    if not isinstance(chat_file, str) or not chat_file:
        return None, "Missing or invalid 'chat_file'."
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None, "Missing or invalid 'session_id'."
    if scope == "card":
        if not isinstance(data.get("card_op_id"), str) or not data["card_op_id"]:
            return None, "scope=card requires a 'card_op_id'."
    else:
        idx = data.get("at_message_index")
        has_anchor_id = isinstance(data.get("anchor_message_id"), str) and bool(data.get("anchor_message_id"))
        if not has_anchor_id and (not isinstance(idx, int) or idx < 0):
            return None, "scope=fork|rewind|fork_and_rewind requires 'at_message_index' or 'anchor_message_id'."
    if expect_token:
        tok = data.get("confirm_token")
        if not isinstance(tok, str) or not tok:
            return None, "Missing or invalid 'confirm_token'."
    return data, None


def _resolve_chats_dir() -> str:
    """Active chats directory from shared state; cwd fallback for tests."""
    return state.chats_dir or os.getcwd()


def _resolve_working_dir() -> str:
    """Mirror handle_post's working-dir resolution for the per-card branch."""
    _get_root = state.get_active_project_root
    if callable(_get_root):
        return _get_root()
    return state.active_project_root or os.getcwd()


def _send_err(handler, *, code: str, error: str, status: int) -> bool:
    """Tiny wrapper for the error-response shape used by /preview and /execute."""
    send_json_response(handler, {"ok": False, "code": code, "error": error}, status=status)
    return True
