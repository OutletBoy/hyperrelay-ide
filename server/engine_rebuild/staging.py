"""
staging.py -- Atomic multi-file staging area for the tool pipeline.

Every file-writing tool (write, edit, delete) records its intended change
through a StagingArea instance rather than touching disk directly. At the
end of the turn the area is committed as a single two-phase transaction so
either every recorded change lands or none of them do. First, a path whose
disk no longer holds what its change was made from (the person saved it
meanwhile) is left out with all its ops and named in ``dropped_paths``
(staging_base_check.py).

Two-phase commit:
    Phase 1 (prepare)  -- write the new bytes to a sibling tempfile in the
                          same directory as each target. Any failure deletes
                          already-prepared tempfiles and raises before the
                          originals are touched.
    Phase 2 (swap)     -- os.replace each tempfile onto its target in order.
                          A mid-sequence failure restores already-swapped
                          targets from captured backups, deletes remaining
                          tempfiles, and raises with the failed path.

Design choices versus a naive per-op sequential replace:

    * Multi-file atomicity -- originals are never partially replaced on a
      preparation failure, and a Phase 2 failure is unwound from backups.
    * Stage-time semantics over a staged view -- each op is computed at stage
      time from the newest staged state of its path (disk only for the first
      op), so a chain of ops in one reply builds on itself (view()).
    * File mode preservation -- the original permission bits are reapplied
      to the tempfile before replace, so chmod state survives the swap.
    * Explicit _sealed state -- reuse after commit or rollback raises a
      dedicated error instead of silently double-committing.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild import ide_write_ledger
from server.engine_rebuild.confinement import gate as _confinement_gate
from server.engine_rebuild.confinement.shadow_snapshot import ShadowSnapshotStore
from server.engine_rebuild.edit_log import (
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
    newline_view,
)
from server.engine_rebuild.staging_base_check import split_by_base
from server.engine_rebuild.staging_text import (
    _keep_format,
    match_and_replace,
    view_text,
)

__all__ = [
    "StagedOperation",
    "StagingArea",
    "StagingSealedError",
    "StagingCommitError",
    "match_and_replace",
    "view_text",
]

logger = logging.getLogger(__name__)


OP_WRITE = "write"
OP_EDIT = "edit"
OP_DELETE = "delete"


# Confinement T0 (spec 6.6): batch-scoped shadow snapshot store. Lazily bound to
# <relay_dir>/snapshots the same way get_default_edit_log() binds <relay_dir>/edits
# (edit_log.py). Purely ADDITIVE to staging -- capture is best-effort and never
# alters or blocks the two-phase commit. Tests monkeypatch _shadow_store directly.
_shadow_store: ShadowSnapshotStore | None = None


def _get_shadow_store() -> ShadowSnapshotStore | None:
    """Return the process shadow-snapshot store, or None if the relay dir is not
    yet bound (early bootstrap / test imports) -- in which case capture is skipped.
    """
    global _shadow_store
    if _shadow_store is None:
        try:
            from server.routes.shared_state import state
            if state.relay_dir:
                _shadow_store = ShadowSnapshotStore(
                    base_dir=Path(state.relay_dir) / "snapshots"
                )
        except Exception:
            return None
    return _shadow_store


class StagingSealedError(RuntimeError):
    """Raised when a StagingArea is mutated after commit or rollback."""


class StagingCommitError(RuntimeError):
    """Raised when two-phase commit fails.

    Attributes:
        failed_path:  Target path whose preparation or swap failed.
        cause:        Underlying OS or I/O error.
        rolled_back:  True if already-swapped targets were restored from
                      backups. False if rollback itself failed or was
                      unnecessary (Phase 1 failure -- no swaps happened).
    """

    def __init__(self, failed_path: Path, cause: Exception, rolled_back: bool) -> None:
        self.failed_path = failed_path
        self.cause = cause
        self.rolled_back = rolled_back
        super().__init__(
            f"Staging commit failed at {failed_path}: {cause!r} "
            f"(rolled_back={rolled_back})"
        )


@dataclasses.dataclass(frozen=True)
class StagedOperation:
    """A single recorded file mutation awaiting commit."""

    op_type: str
    path: Path
    backup: bytes | None
    new_content: bytes | None
    original_mode: int | None
    tool_use_id: str = ""


def _to_bytes(content: str | bytes) -> bytes:
    if isinstance(content, bytes):
        return content
    return content.encode("utf-8")


def _read_current(path: Path) -> tuple[bytes, int] | None:
    """Return (bytes, mode_bits) for *path* or None if it does not exist."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    mode = path.stat().st_mode & 0o777
    return data, mode


class StagingArea:
    """Transactional buffer for file-writing tools.

    All mutating methods serialize on an internal lock so concurrent tools
    in the same turn cannot race on the ops list. Read-only accessors
    (__len__, is_sealed) skip the lock -- a stale read is acceptable.
    """

    def __init__(self, working_dir: str | Path) -> None:
        self.working_dir: Path = Path(working_dir).resolve()
        self._ops: list[StagedOperation] = []
        self._lock = threading.Lock()
        self._sealed: bool = False
        # Session id used to attribute post-commit FileEditRecord entries to
        # the originating session. None disables EditLog recording entirely so
        # legacy call sites that have not yet adopted the contract continue to
        # commit normally without populating the registry. Tools propagate this
        # via set_session_context() prior to staging.
        self._session_id: str | None = None
        self._tool_use_id: str = ""
        # The staged view: per path, the newest staged state (bytes, or None
        # for "staged deleted") and the file's mode on disk at first touch.
        # Every stage_* op builds on it, so a chain of ops in one reply
        # builds on itself. Freed at commit / rollback.
        self._view: dict[Path, bytes | None] = {}
        self._modes: dict[Path, int | None] = {}
        # commitfresh: the paths the last commit left alone because the disk no
        # longer held what their change was made from (the person saved them).
        self.dropped_paths: tuple[Path, ...] = ()

    # -- Public accessors ----------------------------------------------------

    def __len__(self) -> int:
        return len(self._ops)

    def is_sealed(self) -> bool:
        return self._sealed

    def set_session_context(self, session_id: str | None) -> None:
        """Bind a session identifier to this staging area for EditLog recording.

        Tools (file_edit, file_write) call this before staging so the
        post-commit hook knows which session a record belongs to. Calling with
        ``None`` (the default at construction) suppresses recording -- a
        commit on an area with no session context still succeeds atomically
        but emits no FileEditRecord entries. Idempotent: late callers may
        overwrite the binding, but in practice every tool in one turn shares
        the same session and re-asserts the same value.
        """
        with self._lock:
            self._session_id = session_id

    def set_tool_use_id(self, tool_use_id: str | None) -> None:
        """Bind the active tool call's id to operations staged next."""
        with self._lock:
            self._tool_use_id = tool_use_id if isinstance(tool_use_id, str) else ""

    # -- Staging -------------------------------------------------------------

    def _resolve(self, path: str | Path) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.working_dir / p
        # Do not call .resolve() unconditionally -- staged write targets may
        # not exist yet, and resolve() touches symlinks on disk. Lexical
        # os.path.abspath collapses '.' and '..' so 'sub/../a.py' and 'a.py'
        # share one staged view without touching disk.
        return Path(os.path.abspath(p))

    def _check_open(self) -> None:
        if self._sealed:
            raise StagingSealedError("StagingArea is sealed; no further ops allowed")

    def _current(self, target: Path) -> tuple[bytes, int | None] | None:
        """The staged view of *target* (newest staged state, else disk). Lock held."""
        if target in self._view:
            data = self._view[target]
            return None if data is None else (data, self._modes.get(target))
        current = _read_current(target)
        self._modes[target] = current[1] if current is not None else None
        return current

    def _append(self, op: StagedOperation) -> None:
        """Record *op* and advance the staged view. Lock held."""
        self._ops.append(op)
        self._view[op.path] = op.new_content if op.op_type != OP_DELETE else None
        logger.debug("staged %s: %s", op.op_type, op.path)

    def view(self, path: str | Path) -> bytes | None:
        """What *path* WILL be after this area commits.

        The newest staged state for the path, falling back to disk. ``None``
        means the file will not exist (never staged and not on disk, or
        staged deleted). Every file tool reads this so a later tool in the
        same reply builds on the earlier ones.
        """
        target = self._resolve(path)
        with self._lock:
            if target in self._view:
                return self._view[target]
            current = _read_current(target)
            return None if current is None else current[0]

    def has_staged_write(self, path: str | Path) -> bool:
        """True iff this area holds a full-file write for *path*."""
        target = self._resolve(path)
        with self._lock:
            return any(op.path == target and op.op_type == OP_WRITE for op in self._ops)

    def stage_write(
        self, path: str | Path, content: str | bytes, *, keep_file_format: bool = False
    ) -> None:
        """Stage a full-file write.

        ``keep_file_format`` (the file_write tool sets it): over an existing
        all-CRLF file, ``\\n``-only text is written with ``\\r\\n``, and a
        UTF-8 byte-order mark the file starts with is kept. Off by default:
        callers such as the undo restore stage exact bytes.
        """
        target = self._resolve(path)
        with self._lock:
            self._check_open()
            current = self._current(target)
            backup = current[0] if current is not None else None
            if keep_file_format and backup is not None and isinstance(content, str):
                content = _keep_format(backup, content)
            self._append(
                StagedOperation(
                    op_type=OP_WRITE,
                    path=target,
                    backup=backup,
                    new_content=_to_bytes(content),
                    original_mode=current[1] if current is not None else None,
                    tool_use_id=self._tool_use_id,
                )
            )

    def stage_edit(
        self, path: str | Path, old_str: str, new_str: str, replace_all: bool = False
    ) -> int:
        """Stage a replacement on the staged view of *path*; return the match count."""
        target = self._resolve(path)
        with self._lock:
            self._check_open()
            current = self._current(target)
            if current is None:
                if target in self._view:
                    raise FileNotFoundError(f"{target} was deleted earlier in this reply")
                raise FileNotFoundError(f"stage_edit target does not exist: {target}")
            backup_bytes, original_mode = current
            try:
                text = backup_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"stage_edit target is not valid UTF-8: {target}") from exc
            new_text, count = match_and_replace(text, old_str, new_str, replace_all)
            self._append(
                StagedOperation(
                    op_type=OP_EDIT,
                    path=target,
                    backup=backup_bytes,
                    new_content=new_text.encode("utf-8"),
                    original_mode=original_mode,
                    tool_use_id=self._tool_use_id,
                )
            )
            return count

    def stage_delete(self, path: str | Path) -> None:
        target = self._resolve(path)
        with self._lock:
            self._check_open()
            current = self._current(target)
            if current is None:
                raise FileNotFoundError(f"stage_delete target does not exist: {target}")
            backup_bytes, original_mode = current
            self._append(
                StagedOperation(
                    op_type=OP_DELETE,
                    path=target,
                    backup=backup_bytes,
                    new_content=None,
                    original_mode=original_mode,
                    tool_use_id=self._tool_use_id,
                )
            )

    # -- Commit / Rollback ---------------------------------------------------

    # TODO: EXTRACT -- ~200 lines, past the ~120 function limit before toolsfirst S2,
    # which added only the two ledger notes; its phases split cleanly when next reshaped.
    def commit(self) -> list[Path]:
        with self._lock:
            self._check_open()
            if not self._ops:
                # Empty commit is a no-op and does NOT seal the area.
                return []

            # Confinement do-time SECRET gate (T1-c): the SAME secret floor enforced
            # at the real pre-syscall seam, closing the classify-time/do-time gap for
            # a secret-path op that bypassed classification. Runs BEFORE Phase 1 so a
            # refused batch NEVER touches disk (no tempfile at the forbidden target).
            # SECRETS-ONLY: reach do-time is deferred to T1-e's grant-on-accept (a
            # staged out-of-root write here is an already-APPROVED reach the staging
            # layer cannot distinguish from a gap). A ConfinementRefusal aborts the
            # commit (area stays unsealed, mirroring a Phase-1 failure); an INTERNAL
            # gate error must not corrupt the two-phase commit -- catch, log, proceed
            # (the classify-time gate remains the primary line).
            try:
                _confinement_gate.check_staged_ops_for_secrets(self._ops)
            except _confinement_gate.ConfinementRefusal:
                raise
            except Exception:
                logger.warning(
                    "do-time confinement gate errored; proceeding with commit",
                    exc_info=True,
                )

            # commitfresh C1/C2: a path whose disk no longer holds its first
            # op's backup (the person saved it) is left out with all its ops.
            ops, self.dropped_paths = split_by_base(self._ops)
            for path in self.dropped_paths:
                logger.warning("staging commit left %s alone: changed on disk since staged", path)
            prepared: list[tuple[StagedOperation, Path | None]] = []

            # ---- Phase 1: prepare tempfiles for write/edit ops. -----------
            try:
                for op in ops:
                    if op.op_type == OP_DELETE:
                        prepared.append((op, None))
                        continue
                    parent = op.path.parent
                    parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=f".{op.path.name}.", suffix=".staged", dir=parent
                    )
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(op.new_content or b"")
                            fh.flush()
                            os.fsync(fh.fileno())
                    except BaseException:
                        # Ensure fd/file is cleaned up on any failure.
                        try:
                            os.unlink(tmp_name)
                        except OSError:
                            pass
                        raise
                    tmp_path = Path(tmp_name)
                    if op.original_mode is not None:
                        try:
                            os.chmod(tmp_path, op.original_mode)
                        except OSError:
                            # Best-effort: mode preservation should not block
                            # the commit on platforms where chmod semantics
                            # differ (notably restricted Windows ACLs).
                            logger.debug("chmod preserve failed for %s", tmp_path)
                    prepared.append((op, tmp_path))
            except Exception as exc:
                # Phase 1 failure -- originals untouched. Delete any tempfiles
                # we already produced and surface the error.
                for _op, tmp_path in prepared:
                    if tmp_path is not None:
                        try:
                            os.unlink(tmp_path)
                        except OSError:
                            pass
                failing = prepared[-1][0].path if prepared else ops[0].path
                logger.warning(
                    "staging commit Phase 1 failed at %s: %r", failing, exc
                )
                raise StagingCommitError(failing, exc, rolled_back=False) from exc

            # Confinement T0 (spec 6.6): shadow-snapshot the batch's pre-mutation
            # bytes AFTER Phase 1 succeeds and BEFORE any Phase-2 swap runs -- at
            # this point every op's .backup is final and the batch is committed to
            # attempting the swap. Best-effort by construction: a capture failure
            # logs and the commit PROCEEDS (a recoverability net must never block
            # the user's commit). Purely additive -- staging's own rollback path
            # (below) is untouched. NEVER touches git (raw-file store).
            try:
                _store = _get_shadow_store()
                if _store is not None and ops:
                    # One entry per path: its first op's backup is the DISK
                    # original; later ops in a chain hold staged states.
                    _firsts: dict[Path, StagedOperation] = {}
                    for _op in ops:
                        _firsts.setdefault(_op.path, _op)
                    _store.capture(self._session_id or "", list(_firsts.values()))
            except Exception:
                logger.warning(
                    "shadow snapshot capture failed for this batch", exc_info=True
                )

            # ---- Phase 2: swap tempfiles / perform deletes. ---------------
            # shellrecord: these writes are the IDE's, not a running shell command's.
            ide_write_ledger.note_pending(op.path for op, _tmp in prepared)
            completed: list[StagedOperation] = []
            try:
                for op, tmp_path in prepared:
                    if op.op_type == OP_DELETE:
                        try:
                            os.unlink(op.path)
                        except FileNotFoundError:
                            pass
                    else:
                        assert tmp_path is not None
                        os.replace(tmp_path, op.path)
                    completed.append(op)
            except Exception as exc:
                failing = op.path
                logger.warning(
                    "staging commit Phase 2 failed at %s: %r", failing, exc
                )
                # Roll back completed ops in reverse order.
                rollback_ok = True
                for done in reversed(completed):
                    try:
                        if done.op_type == OP_DELETE:
                            # Restore the deleted file from backup bytes.
                            done.path.parent.mkdir(parents=True, exist_ok=True)
                            done.path.write_bytes(done.backup or b"")
                            if done.original_mode is not None:
                                try:
                                    os.chmod(done.path, done.original_mode)
                                except OSError:
                                    pass
                        else:
                            if done.backup is None:
                                # File did not exist before this op -- remove
                                # the newly created artifact.
                                try:
                                    os.unlink(done.path)
                                except FileNotFoundError:
                                    pass
                            else:
                                done.path.write_bytes(done.backup)
                                if done.original_mode is not None:
                                    try:
                                        os.chmod(done.path, done.original_mode)
                                    except OSError:
                                        pass
                    except Exception as roll_exc:
                        rollback_ok = False
                        logger.warning(
                            "staging rollback failed for %s: %r",
                            done.path,
                            roll_exc,
                        )
                # Delete any tempfiles that never got swapped.
                swapped_ids = {id(o) for o in completed}
                for op2, tmp_path in prepared:
                    if tmp_path is None:
                        continue
                    if id(op2) in swapped_ids:
                        continue
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                raise StagingCommitError(
                    failing, exc, rolled_back=rollback_ok
                ) from exc

            affected = [op.path for op in ops]
            logger.info(
                "staging commit succeeded: %d ops, %d paths",
                len(ops),
                len(affected),
            )
            # Post-commit EditLog recording. Runs only after Phase 2 has fully
            # landed -- a rolled-back commit produces NO records by construction
            # because the exception path above raises before we reach here. The
            # recording itself is best-effort: a failure inside the hook MUST
            # NOT corrupt the user-facing commit-success contract (the file
            # has already mutated; the audit trail is bookkeeping). See the
            # backend/staging.md guide for the rationale.
            committed_ops_snapshot = list(ops)
            session_id_snapshot = self._session_id
            affected_snapshot = list(affected)
            self._ops.clear()
            self._view.clear()
            self._modes.clear()
            self._sealed = True
        # Release the lock before invoking the EditLog hook. The EditLog
        # acquires its own lock on record(); holding both simultaneously is
        # unnecessary and risks lock-ordering surprises if a future caller
        # ever inverts the acquisition order.
        ide_write_ledger.note_writes(affected_snapshot)
        if session_id_snapshot is not None:
            self._record_committed_ops(session_id_snapshot, committed_ops_snapshot)
        return affected_snapshot

    def rollback(self) -> None:
        """Discard all staged ops without touching disk and seal the area."""
        with self._lock:
            if self._sealed:
                # Idempotent: rolling back an already-sealed area is a no-op.
                return
            self._ops.clear()
            self._view.clear()
            self._modes.clear()
            self._sealed = True

    def clear(self) -> None:
        """Alias for rollback() -- explicit cancellation of the area."""
        self.rollback()

    # -- EditLog recording ---------------------------------------------------

    def _record_committed_ops(
        self, session_id: str, ops: list[StagedOperation]
    ) -> None:
        """Emit a FileEditRecord per write/edit/delete op into the default EditLog.

        Called after Phase 2 succeeds and the staging-area lock has been
        released. Each op is processed independently so a single op's
        recording failure does not block the rest.

        Failure handling: any exception raised while building or recording
        a single FileEditRecord is logged at warning and the op is skipped.
        The user-facing tool result has already returned success; the file
        has already mutated; corrupting the success contract over a
        bookkeeping failure would be the wrong tradeoff.
        """
        log = get_default_edit_log()
        for op in ops:
            try:
                record = self._build_record_for_op(session_id, op)
            except Exception as exc:
                logger.warning(
                    "edit log record build failed for %s: %r", op.path, exc
                )
                continue
            if record is None:
                continue
            try:
                log.record(record)
            except Exception as exc:
                logger.warning(
                    "edit log append failed for %s: %r", op.path, exc
                )

    @staticmethod
    def _build_record_for_op(
        session_id: str, op: StagedOperation
    ) -> FileEditRecord | None:
        """Translate one committed StagedOperation into a FileEditRecord.

        Returns ``None`` when the op cannot be expressed as a record (e.g.
        non-UTF-8 backup bytes that decode-fail). Callers treat ``None`` as
        a recoverable skip; the underlying file mutation is unaffected.
        """
        is_create = op.backup is None
        if op.backup is None:
            pre_content = ""
        else:
            try:
                pre_content = op.backup.decode("utf-8")
            except UnicodeDecodeError:
                # Non-text payload cannot round-trip through the str-only
                # FileEditRecord.pre_content surface. Skip the record rather
                # than store a lossy substitute that the revert path would
                # later misapply.
                logger.warning(
                    "edit log skip: backup for %s is not valid UTF-8", op.path
                )
                return None

        new_bytes = op.new_content if op.new_content is not None else b""
        try:
            post_text = new_bytes.decode("utf-8")
        except UnicodeDecodeError:
            logger.warning(
                "edit log skip: new content for %s is not valid UTF-8", op.path
            )
            return None

        operation = op.op_type

        from server.engine_rebuild.portable_revert_path import to_stored, current_root_and_uuid
        _root, _puid = current_root_and_uuid()
        _stored, _portable = to_stored(str(op.path), _root)
        _origin = None if _portable else (_puid or None)
        return FileEditRecord(
            edit_id=uuid.uuid4().hex,
            session_id=session_id,
            timestamp_iso=datetime.now(timezone.utc).isoformat(),
            path=_stored,
            path_portable=_portable,
            origin_project=_origin,
            operation=operation,
            pre_content=pre_content,
            pre_content_hash=compute_content_hash(pre_content),
            # Over the read_text view: both undo checks hash the file read
            # through read_text, so a CRLF file (or a later LF/CRLF flip by an
            # editor) still matches. pre_content keeps the exact bytes.
            post_content_hash=compute_content_hash(newline_view(post_text)),
            is_create=is_create,
            tool_use_id=op.tool_use_id,
        )
