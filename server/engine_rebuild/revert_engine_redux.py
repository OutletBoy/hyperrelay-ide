"""Diff computation and per-file pre-check service for the Revert Parity Redux engine.

Sprint 12.6 Slice 1 -- Phase A backend foundation.

This module owns the lazy pre-check gate that fires at modal-open time: for each
file in a revert scope it reads the current disk state, retrieves the backup from
the EditLog (pre_content), and classifies revert feasibility. The classification
drives the UI's per-row status display and the aggregate counts shown in the
modal header.

Public API
----------
compute_revert_diff(file_paths, session_id, *, edit_log=None) -> DiffComputeResult
classify_file(path, record) -> FileRevertRecord

Both functions are pure side-effect-free reads. They do not mutate the EditLog,
write to disk, or issue any network calls.

Algorithm (spec §8.1 + §12.1 + §12.2 + §12.6)
----------------------------------------------
Per file:
  1. Look up most-recent EditLog record for (session_id, path).
     No record -> missing_backup.
  2. Check whether the file currently exists on disk.
  3. For created files (is_create=True): if absent, no_op; if present, classify
     current content and assign delete action.
  4. For pre-existing files (is_create=False): if absent, strict-time-travel
     recreatable; if present, read and classify.
  5. Binary heuristic: null-byte scan within first BINARY_SCAN_BYTES, then UTF-8
     decode attempt. Binary files get [binary file] label and no line counts.
  6. No-op check: if disk content equals backup exactly, skip diff.
  7. Diff via difflib.SequenceMatcher -- counts lines added to / removed from
     the current content relative to the backup target state.

Aggregate keys: total, succeeded_estimate, failed_estimate, errors_estimate.
  succeeded = revertable + binary + recreatable + no_op
  failed    = missing_backup + permission_denied
  errors    = permission_denied (OS-level failures only)
"""
from __future__ import annotations

import difflib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from server.core.chat_io import (
    chat_uuid_before_restore,
    reassert_chat_identity_after_restore,
)
from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.engine_rebuild.portable_revert_path import LEADS_ELSEWHERE, undo_leads_elsewhere


def _filter_user_deleted_roles(pre_content: str, audit_log_path: str) -> str:
    """For roles.json reverts: strip roles the user manually deleted.

    The user's explicit settings-side delete of a role outranks a revert that
    would otherwise restore it from pre_content (which captured the file
    BEFORE the user deleted it). Reading the role audit log gives us the
    actor for each delete; entries with actor='user' mark roles to keep
    out of the revert target.

    Returns pre_content unchanged on any failure (missing log, JSON parse
    error, no user deletes recorded). The caller's contract is preserved:
    the bytes that go to disk are still well-formed roles.json content.
    """
    if not pre_content:
        return pre_content
    user_deleted: dict[str, bool] = {}
    try:
        with open(audit_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(entry, dict):
                    continue
                rid = entry.get("role_id")
                if not isinstance(rid, str):
                    continue
                if entry.get("action") == "delete" and entry.get("actor") == "user":
                    user_deleted[rid] = True
                else:
                    user_deleted.pop(rid, None)
    except (OSError, FileNotFoundError):
        return pre_content
    if not user_deleted:
        return pre_content
    try:
        parsed = json.loads(pre_content)
    except (json.JSONDecodeError, ValueError):
        return pre_content
    if not isinstance(parsed, dict):
        return pre_content
    filtered = {k: v for k, v in parsed.items() if k not in user_deleted}
    # Match agent_manager._save_roles formatting (json.dump indent=2 with
    # default ensure_ascii=True) so the written content is byte-equivalent
    # to what subsequent settings-side writes would produce.
    return json.dumps(filtered, indent=2)

__all__ = [
    "FileRevertRecord",
    "DiffComputeResult",
    "classify_file",
    "compute_revert_diff",
    "FileExecuteError",
    "FileExecuteOutcome",
    "FileSkippedDrifted",
    "ExecuteResult",
    "execute_revert",
]

_BINARY_SCAN_BYTES = 8192

_STATUS_MISSING_BACKUP = "missing_backup"
_STATUS_PERMISSION_DENIED = "permission_denied"
_STATUS_BINARY = "binary"
_STATUS_RECREATABLE = "recreatable"
_STATUS_REVERTABLE = "revertable"
_STATUS_NO_OP = "no_op"

_LABEL_MISSING_BACKUP = "[cannot revert: backup missing]"
_LABEL_PERMISSION_DENIED = "[cannot revert: permission denied]"
_LABEL_BINARY = "[binary file]"
_LABEL_RECREATABLE = "[will be recreated from backup]"
_LABEL_CREATED = "[created]"

# S6c -- preview drift-skip reasons (advisory UI copy; see drift_skip_annotation).
_SKIP_REASON_USER_EDITED = "user_edited"
_SKIP_REASON_BINARY = "binary"


# ---------------------------------------------------------------------------
# Public data structures
# ---------------------------------------------------------------------------


@dataclass
class FileRevertRecord:
    """Revert feasibility classification for a single file.

    Attributes
    ----------
    path:
        Absolute path that was checked.
    status:
        One of: ``revertable``, ``binary``, ``missing_backup``,
        ``permission_denied``, ``recreatable``, ``no_op``.
    action:
        The revert operation that would apply: ``restore``, ``delete``,
        ``recreate``, or ``None`` when no action is possible.
    label:
        Human-readable string for error and special cases; ``None``
        for normal revertable files.
    diff_stats:
        ``{"added": int, "removed": int}`` counting lines relative to
        backup target state, or ``None`` for binary / error cases.
    is_binary:
        ``True`` when the binary heuristic fired on this file.
    backup_content:
        The ``pre_content`` of the EditLog record this classification was
        derived from. Carried forward so the execute path writes the
        content of the SPECIFIC record classify selected (the oldest record
        in the revert window for OG Revert), rather than re-fetching
        ``most_recent_for_path`` -- which under-reverts a path that has
        multiple records in the window (e.g. three role creates in one
        chat: most_recent only undoes the last). ``None`` for legacy
        callers that construct the record without a backing EditLog record;
        the execute path then falls back to ``most_recent_for_path``.
    """

    path: str
    status: str
    action: Optional[str]
    label: Optional[str]
    diff_stats: Optional[dict]
    is_binary: bool = field(default=False)
    backup_content: Optional[str] = field(default=None)
    record_key: Optional[str] = field(default=None)
    """The EditLog *stored* path key of the record this classification was
    derived from (record.path). Carried so the transactional execute path can
    look up most_recent_for_path(record_key) for the drift baseline -- the
    AI's last-left state -- independent of which record (oldest vs most-recent)
    classify selected. None for legacy callers without a backing record."""
    will_skip: bool = field(default=False)
    """S6c: True when the preview should show this file as KEPT (drift-protected
    or binary) rather than 'will revert'. Advisory only -- never gates execute."""
    skip_reason: Optional[str] = field(default=None)
    """S6c: 'user_edited' | 'binary' | None. The per-cause reason for will_skip,
    set ONLY by drift_skip_annotation (reason-honest by construction)."""


@dataclass
class DiffComputeResult:
    """Outcome of a multi-file pre-check pass.

    Attributes
    ----------
    records:
        Per-file ``FileRevertRecord`` list in input-path order.
    aggregate:
        ``{"total", "succeeded_estimate", "failed_estimate", "errors_estimate"}``.
    """

    records: list[FileRevertRecord]
    aggregate: dict


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_binary(raw: bytes) -> bool:
    """Return True when *raw* appears to be binary content.

    Two-stage heuristic: null-byte presence (fast, catches most binary
    formats) then UTF-8 decode attempt (catches high-byte non-UTF-8 data
    that has no null bytes). Scans only the first BINARY_SCAN_BYTES to
    bound cost on large files.
    """
    probe = raw[:_BINARY_SCAN_BYTES]
    if b"\x00" in probe:
        return True
    try:
        probe.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def _line_diff(current: str, backup: str) -> dict:
    """Compute line-level diff between current disk state and backup target.

    Returns ``{"added": N, "removed": M}`` where:
    - ``added``   = lines present in *backup* that are absent in *current*
                    (lines that would be added to disk when the revert runs).
    - ``removed`` = lines present in *current* that are absent in *backup*
                    (lines that would be removed from disk when the revert runs).

    Uses ``difflib.SequenceMatcher`` for accuracy on files where content
    differs without changing length (e.g. ``"v1"`` -> ``"v2"`` is one
    replace, not zero changes).
    """
    a_lines = current.splitlines(keepends=True)
    b_lines = backup.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(None, a_lines, b_lines)
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added += j2 - j1
        if tag in ("delete", "replace"):
            removed += i2 - i1
    return {"added": added, "removed": removed}


def _read_raw_bytes(path: str) -> tuple[bytes, None] | tuple[None, str]:
    """Read *path* as raw bytes; return (bytes, None) on success or (None, error_status)."""
    try:
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError:
        return None, _STATUS_PERMISSION_DENIED


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _classify_created(path: str, currently_exists: bool) -> FileRevertRecord:
    """Branch A helper: file was created this session; revert = delete."""
    if not currently_exists:
        return FileRevertRecord(
            path=path, status=_STATUS_NO_OP, action=None,
            label=None, diff_stats={"added": 0, "removed": 0},
        )
    raw, err = _read_raw_bytes(path)
    if err:
        return FileRevertRecord(
            path=path, status=_STATUS_PERMISSION_DENIED, action=None,
            label=_LABEL_PERMISSION_DENIED, diff_stats=None,
        )
    if _is_binary(raw):
        return FileRevertRecord(
            path=path, status=_STATUS_BINARY, action="delete",
            label=_LABEL_BINARY, diff_stats=None, is_binary=True,
        )
    return FileRevertRecord(
        path=path, status=_STATUS_REVERTABLE, action="delete",
        label=_LABEL_CREATED, diff_stats={"added": 0, "removed": 0},
    )


def _classify_preexisting(
    path: str, backup_content: str, currently_exists: bool
) -> FileRevertRecord:
    """Branch B helper: file pre-existed; backup = EditLog pre_content."""
    if not currently_exists:
        # Strict time-travel resurrection: absent on disk but backup exists.
        return FileRevertRecord(
            path=path, status=_STATUS_RECREATABLE, action="recreate",
            label=_LABEL_RECREATABLE, diff_stats=None,
        )
    raw, err = _read_raw_bytes(path)
    if err:
        return FileRevertRecord(
            path=path, status=_STATUS_PERMISSION_DENIED, action=None,
            label=_LABEL_PERMISSION_DENIED, diff_stats=None,
        )
    if _is_binary(raw):
        return FileRevertRecord(
            path=path, status=_STATUS_BINARY, action="restore",
            label=_LABEL_BINARY, diff_stats=None, is_binary=True,
        )
    current_content = raw.decode("utf-8")
    # Normalize line endings to match Python text-mode behavior: on Windows,
    # files contain \r\n but EditLog stores pre_content with \n (captured via
    # text-mode reads). Without normalization the equality check fails on Windows
    # for semantically identical content.
    if "\r" in current_content:
        current_content = current_content.replace("\r\n", "\n").replace("\r", "\n")
    if current_content == backup_content:
        return FileRevertRecord(
            path=path, status=_STATUS_NO_OP, action=None,
            label=None, diff_stats={"added": 0, "removed": 0},
        )
    return FileRevertRecord(
        path=path, status=_STATUS_REVERTABLE, action="restore",
        label=None, diff_stats=_line_diff(current_content, backup_content),
    )


def classify_file(
    path: str,
    record: Optional[FileEditRecord],
) -> FileRevertRecord:
    """Classify a single file's revert feasibility against its EditLog backup.

    Parameters
    ----------
    path:
        Absolute path of the file to classify.
    record:
        The most-recent ``FileEditRecord`` for this path, or ``None`` if the
        EditLog has no entry (missing-backup case).

    Returns
    -------
    ``FileRevertRecord`` -- never raises; OS errors surface as
    ``permission_denied`` status.
    """
    if record is None:
        return FileRevertRecord(
            path=path,
            status=_STATUS_MISSING_BACKUP,
            action=None,
            label=_LABEL_MISSING_BACKUP,
            diff_stats=None,
        )
    currently_exists = os.path.exists(path)
    if record.is_create:
        result = _classify_created(path, currently_exists)
    else:
        result = _classify_preexisting(path, record.pre_content, currently_exists)
    # Carry THIS record's pre_content forward so execute writes the content
    # of the record classify actually selected. For OG Revert the caller
    # passes the OLDEST record in the window; without this the execute path
    # re-fetches most_recent_for_path and under-reverts multi-record paths.
    result.backup_content = record.pre_content
    result.record_key = record.path
    return result


def compute_revert_diff(
    file_paths: list[str],
    session_id: str,
    *,
    edit_log: Optional[EditLog] = None,
) -> DiffComputeResult:
    """Compute per-file diff information and revert feasibility for a revert scope.

    Reads each file's current disk content, looks up the corresponding EditLog
    backup record, and classifies revert feasibility. Pure function: no state
    is mutated, no files are written, no records are consumed from the EditLog.

    Parameters
    ----------
    file_paths:
        Absolute paths of files in the revert scope. Duplicates are processed
        independently (last-writer semantics are handled by EditLog internally).
    session_id:
        EditLog session key used to look up backup records.
    edit_log:
        The ``EditLog`` instance to query. Defaults to the process singleton
        via ``get_default_edit_log()``. Tests should pass a fresh instance.

    Returns
    -------
    ``DiffComputeResult`` containing per-file records (in input order) and
    aggregate statistics.
    """
    if edit_log is None:
        edit_log = get_default_edit_log()

    records: list[FileRevertRecord] = []
    for path in file_paths:
        backup_record = edit_log.most_recent_for_path(session_id, path)
        records.append(classify_file(path, backup_record))

    succeeded = sum(
        1
        for r in records
        if r.status in (
            _STATUS_REVERTABLE,
            _STATUS_BINARY,
            _STATUS_RECREATABLE,
            _STATUS_NO_OP,
        )
    )
    failed = sum(
        1
        for r in records
        if r.status in (_STATUS_MISSING_BACKUP, _STATUS_PERMISSION_DENIED)
    )
    errors = sum(1 for r in records if r.status == _STATUS_PERMISSION_DENIED)

    return DiffComputeResult(
        records=records,
        aggregate={
            "total": len(records),
            "succeeded_estimate": succeeded,
            "failed_estimate": failed,
            "errors_estimate": errors,
        },
    )


# ---------------------------------------------------------------------------
# Execute path -- error kinds
# ---------------------------------------------------------------------------

_ERROR_WRITE_FAILED = "write_failed"
_ERROR_PERMISSION_DENIED = "permission_denied"
_ERROR_UNEXPECTED_IO = "unexpected_io"
_ERROR_POST_CHECK_FAILED = "post_check_failed"
_ERROR_SKIPPED_PRE_CLASSIFICATION = "skipped_pre_classification_failed"
_SKIP_DRIFTED = "skipped_drifted"
_ERROR_SKIPPED_DRIFTED = "skipped_drifted"


# ---------------------------------------------------------------------------
# Execute path -- public data structures
# ---------------------------------------------------------------------------


@dataclass
class FileExecuteError:
    """Per-file failure record from the execute step.

    Attributes
    ----------
    path:
        Absolute path of the file that could not be reverted.
    error_kind:
        One of: ``write_failed``, ``permission_denied``, ``unexpected_io``,
        ``post_check_failed``, ``skipped_pre_classification_failed``.
    error_message:
        Human-readable detail drawn from the underlying exception.
    """

    path: str
    error_kind: str
    error_message: str


@dataclass
class FileExecuteOutcome:
    """Per-file result of a single execute action.

    Attributes
    ----------
    path:
        Absolute path that was processed.
    succeeded:
        ``True`` when the action completed without error.
    action_taken:
        One of: ``restored``, ``deleted``, ``recreated``, ``no_op``, or
        ``None`` when the file was skipped due to a pre-classification failure.
    """

    path: str
    succeeded: bool
    action_taken: Optional[str]


@dataclass
class FileSkippedDrifted:
    """A file skipped at Phase 0 because it DRIFTED from the AI's last-left
    state (the user edited it out-of-band). Reported, never written -- this is
    the data-loss-protection record (ADR-047)."""
    path: str
    reason: str = _SKIP_DRIFTED


@dataclass
class ExecuteResult:
    """Aggregate outcome of a best-effort batch execute run.

    Attributes
    ----------
    total:
        Number of ``FileRevertRecord`` inputs processed.
    succeeded:
        Count of files whose disk action completed without error.
    failed:
        Count of files that genuinely FAILED to revert (I/O error, pre-
        classification skip, payload-absent, transactional-commit abort,
        chat-identity-reassert failure). EXCLUDES Phase-0 drift-skips, which
        are their own bucket (``skipped_drifted``). Invariant:
        ``succeeded + failed + len(skipped_drifted) == total`` (S6b).
    errors:
        Per-file ``FileExecuteError`` entries for each failed file.
    outcomes:
        Per-file ``FileExecuteOutcome`` entries in input-record order.
    skipped_drifted:
        Per-file ``FileSkippedDrifted`` entries for files skipped at the
        Phase-0 drift gate (the user edited them out-of-band after the AI's
        edit). Never written; reported so the preview/confirm UX can surface
        them prominently (ADR-047). Empty when no file drifted.
    """

    total: int
    succeeded: int
    failed: int
    errors: list
    outcomes: list
    skipped_drifted: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# Execute path -- internal helpers
# ---------------------------------------------------------------------------


def _drift_check(path: str, baseline_post_hash: str) -> bool:
    """Return True iff the on-disk file has DRIFTED from the AI's last-left state.

    Mirrors core's proven gate EXACTLY (engine_rebuild_revert_core.py:248+310):
    core reads ``Path(resolved_path).read_text(encoding="utf-8")`` and compares
    ``compute_content_hash(current) != record.post_content_hash``. This helper
    does the same -- ``compute_content_hash(read_text(path)) != baseline_post_hash``.

    "NO line-ending normalization" in the data-loss guardrail means: hash the
    ``read_text`` output DIRECTLY, do NOT additionally layer
    ``_classify_preexisting``'s explicit ``.replace("\\r\\n", "\\n")`` step on
    top (that step is only for classify's no-op equality check and must not leak
    here). ``read_text``'s own universal-newline translation (\\r\\n -> \\n on
    read) is part of core parity and is RETAINED -- a pure line-ending
    representation difference (e.g. a Windows editor or git-autocrlf checkout
    turning LF into CRLF) is NOT a user content edit and must NOT false-drift a
    clean, legitimately-revertable file (which ``read_bytes`` would). Any real
    content edit changes non-newline characters too, so drift on genuine user
    edits is still caught.

    A read failure -- file vanished, permission denied, or non-UTF-8/binary
    content (UnicodeDecodeError) -- is treated as DRIFTED (True): we cannot
    prove the file is the AI's last-left state, so the conservative choice is
    to skip rather than risk a clobber. (Binary files are outside the text
    revert scope; skip+report is the safe degradation, not a regression that
    matters for the AI-edited text-file surface.)
    """
    try:
        current = Path(path).read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError, OSError):
        return True
    return compute_content_hash(current) != baseline_post_hash


def drift_skip_annotation(
    path: str, most_recent_post_hash: Optional[str]
) -> tuple[bool, Optional[str]]:
    """Advisory (will_skip, skip_reason) for a single preview row (Track-3 S6c).

    Reads *path* and compares it against the AI's LAST-LEFT state
    (*most_recent_post_hash*). Reason-honest by construction:
      - binary content -> (True, "binary")
      - a file that reads as text but differs from the baseline -> (True,
        "user_edited") (a genuine out-of-band edit)
      - cannot verify (no baseline, permission error, or the file is
        absent/deleted) -> (False, None)

    NEVER gates execute -- the execute Phase-0 drift gate (S6a) is the sole
    data-safety authority. A read failure here (permission / vanished) yields
    no annotation rather than a mislabel: the reason-blind funnel that makes
    `_drift_check` return True for FileNotFoundError/OSError/UnicodeDecodeError
    is decomposed here into honest per-cause outcomes.

    Callers gate WHICH records to annotate (restore/delete candidates only);
    a no-op / missing-backup / permission record is not passed here.
    """
    if not most_recent_post_hash:
        return (False, None)
    raw, err = _read_raw_bytes(path)
    if err or raw is None:
        return (False, None)
    if _is_binary(raw):
        return (True, _SKIP_REASON_BINARY)
    try:
        current = raw.decode("utf-8")
    except UnicodeDecodeError:
        # Invalid UTF-8 PAST the _is_binary probe window (first
        # _BINARY_SCAN_BYTES bytes were clean). An undecodable file can't be
        # text-reverted, so it degrades to "binary" -- which MATCHES execute's
        # _drift_check (it catches UnicodeDecodeError and returns True/skip).
        # Guarding here keeps the advisory annotation from crashing the preview
        # AND preserves preview/execute drift parity on this file class.
        return (True, _SKIP_REASON_BINARY)
    # Mirror classify's line-ending normalization so a pure CRLF<->LF
    # representation difference is NOT read as a content edit.
    if "\r" in current:
        current = current.replace("\r\n", "\n").replace("\r", "\n")
    if compute_content_hash(current) != most_recent_post_hash:
        return (True, _SKIP_REASON_USER_EDITED)
    return (False, None)


def _stage_payload(
    record: "FileRevertRecord", session_id: str, edit_log: EditLog
) -> Optional[bytes]:
    """Compute the bytes to stage for a restore/recreate record, applying the
    roles.json filter. Returns None for a legacy record with no backup_content
    and no recoverable backup (caller treats None as a pre-classification skip).

    Mirrors the former _execute_file payload computation WITHOUT writing:
    classify_file carries the SPECIFIC record's pre_content forward via
    backup_content (the OLDEST record in the window for OG Revert), so the
    common path uses it directly; only legacy callers that built a
    FileRevertRecord without backup_content fall back to most_recent_for_path.
    The roles.json filter respects manual settings-side deletes so a revert
    does not resurrect a role the user explicitly removed.
    """
    if record.backup_content is not None:
        payload = record.backup_content
    else:
        backup_record = edit_log.most_recent_for_path(
            session_id, record.record_key or record.path
        )
        if backup_record is None:
            return None
        payload = backup_record.pre_content
    if record.path.lower().endswith("roles.json"):
        audit_log_path = os.path.join(
            os.path.dirname(record.path), "role_audit.log.jsonl"
        )
        payload = _filter_user_deleted_roles(payload, audit_log_path)
    return payload.encode("utf-8")


# ---------------------------------------------------------------------------
# Execute path -- public API
# ---------------------------------------------------------------------------


def execute_revert(
    records: list,
    session_id: str,
    *,
    edit_log: Optional[EditLog] = None,
    chats_dir: Optional[str] = None,
    working_dir: Optional[str] = None,
) -> ExecuteResult:
    """Apply the classified revert actions to disk for each FileRevertRecord.

    The batch is processed in two stages:

    **Phase 0 (verify-all-first, no disk touched):** every actionable
    restore/delete against an EXISTING file is gated by ``_drift_check`` --
    the on-disk content is compared against the AI's last-left state
    (``most_recent_for_path(record_key).post_content_hash``). A file that
    DRIFTED (the user edited it out-of-band after the AI's edit) is skipped +
    reported in ``ExecuteResult.skipped_drifted`` and NEVER written -- the
    data-loss fix (ADR-047). ``recreate`` (absent file) is exempt: nothing on
    disk to clobber. A record with no resolvable baseline is also PROTECTED
    (skip rather than blind-write).

    **Write phase (transactional):** the clean set is applied as a single
    two-phase ``StagingArea`` commit (``set_session_context(None)`` so the
    revert emits zero new ``FileEditRecord`` entries). Either every staged
    restore/delete lands or none do: a Phase-1 prepare failure leaves all
    originals untouched, and a Phase-2 swap failure rolls completed ops back
    from captured backups. After a successful commit the ADR-038 chat-identity
    reassert runs per restored chat file. ``StagingArea``'s Phase-1
    ``parent.mkdir(parents=True)`` gives the ADR-046 resurrect-parent policy.

    Parameters
    ----------
    records:
        Per-file classification records produced by ``compute_revert_diff()``.
    session_id:
        EditLog session key used to look up backup content (``pre_content``)
        for restore and recreate actions, and the drift baseline
        (``post_content_hash``) for the Phase-0 gate.
    edit_log:
        ``EditLog`` instance to query. Defaults to the process singleton via
        ``get_default_edit_log()``. Tests should pass a fresh instance.
    chats_dir:
        Directory of chat files, threaded to the ADR-038 chat-identity
        reassert. ``None`` disables the chat-identity wrap (non-chat targets).
    working_dir:
        Root for the transactional staging area (Task 5). Unused in this
        revision; accepted now so the signature is stable across Tasks 4-5.

    Returns
    -------
    ``ExecuteResult`` with per-file outcomes in input order, aggregate
    success/failure counts, and the Phase-0 ``skipped_drifted`` report.
    """
    if edit_log is None:
        edit_log = get_default_edit_log()

    outcomes: list = []
    errors: list = []
    skipped_drifted: list = []
    succeeded = 0
    failed = 0

    # ---- Phase 0: verify-all-first drift gate (no disk touched) ----
    clean_records: list = []
    for record in records:
        # Pre-classification failures + no_op partition BEFORE the drift gate
        # so their existing semantics are unchanged (the write-phase loop below
        # emits the skip+error / no_op outcome for them).
        if record.status in (_STATUS_MISSING_BACKUP, _STATUS_PERMISSION_DENIED, _STATUS_NO_OP):
            clean_records.append(record)
            continue
        # Link gate (toolsfirst S2): never write through a link now leading out or to a key.
        if record.action in ("restore", "delete", "recreate") and undo_leads_elsewhere(
                record.path, working_dir):
            skipped_drifted.append(FileSkippedDrifted(path=record.path, reason=LEADS_ELSEWHERE))
            outcomes.append(FileExecuteOutcome(record.path, False, None))
            continue
        # Drift gate: only writes/deletes to an EXISTING file. recreate
        # (absent file) is exempt -- nothing on disk to clobber.
        if record.action in ("restore", "delete") and os.path.exists(record.path):
            baseline = None
            if record.record_key is not None:
                mr = edit_log.most_recent_for_path(session_id, record.record_key)
                baseline = mr.post_content_hash if mr is not None else None
            # Zero-data-loss bar: cannot verify (no baseline: the classify record
            # vanished before execute) OR verified-drifted -> PROTECT (skip+report),
            # never write blind -- _drift_check's own "can't verify -> drifted".
            if baseline is None or _drift_check(record.path, baseline):
                # S6b: a drift-skip is its OWN outcome bucket -- NOT a failure.
                # Counted only in skipped_drifted; `failed` is genuine failures
                # only. Invariant: succeeded + failed + len(skipped_drifted) == total.
                skipped_drifted.append(FileSkippedDrifted(path=record.path))
                outcomes.append(FileExecuteOutcome(
                    path=record.path, succeeded=False, action_taken=None))
                continue
        clean_records.append(record)

    # ---- Phase 1+2: transactional commit over the clean set ----
    # StagingArea is imported lazily inside the function (matching the
    # codebase's territory-marker lazy-import pattern at fork.py:316).
    from server.engine_rebuild.staging import StagingArea, StagingCommitError
    from server.engine_rebuild.confinement.gate import ConfinementRefusal

    staged: list = []   # (record, op_kind, pre_uuid)
    stage_root = working_dir or (
        os.path.dirname(clean_records[0].path) if clean_records else os.getcwd())
    area = StagingArea(stage_root)
    area.set_session_context(None)   # AC5: emit zero FileEditRecord entries

    for record in clean_records:
        # Pre-classification failures keep their existing skip+error semantics.
        if record.status in (_STATUS_MISSING_BACKUP, _STATUS_PERMISSION_DENIED):
            errors.append(FileExecuteError(
                path=record.path, error_kind=_ERROR_SKIPPED_PRE_CLASSIFICATION,
                error_message=record.label or record.status))
            outcomes.append(FileExecuteOutcome(record.path, False, None))
            failed += 1
            continue
        if record.status == _STATUS_NO_OP:
            outcomes.append(FileExecuteOutcome(record.path, True, "no_op"))
            succeeded += 1
            continue
        if record.action == "delete":
            if os.path.exists(record.path):
                area.stage_delete(record.path)
                staged.append((record, "delete", None))
            else:
                # Already absent: the desired post-state is achieved.
                outcomes.append(FileExecuteOutcome(record.path, True, "deleted"))
                succeeded += 1
            continue
        # restore / recreate
        payload = _stage_payload(record, session_id, edit_log)
        if payload is None:
            errors.append(FileExecuteError(
                path=record.path, error_kind=_ERROR_UNEXPECTED_IO,
                error_message="Backup record absent between classify and execute"))
            outcomes.append(FileExecuteOutcome(record.path, False, None))
            failed += 1
            continue
        # ADR-038: capture the chat's live uuid BEFORE the write so a stale
        # BARE capture cannot flatten it; reasserted in the post-commit loop.
        pre_uuid = chat_uuid_before_restore(record.path, chats_dir)
        area.stage_write(record.path, payload)
        staged.append((record, "restore" if record.action == "restore" else "recreate", pre_uuid))

    if staged:
        try:
            area.commit()
        except ConfinementRefusal as exc:
            # T1-c do-time gate: the restore batch targeted a secret path (nothing
            # swapped -- the refusal aborts before Phase 1). Surface per staged
            # record as a write failure rather than crashing the revert path.
            for record, _op, _pu in staged:
                errors.append(FileExecuteError(
                    path=record.path, error_kind=_ERROR_WRITE_FAILED,
                    error_message=f"restore refused by the confinement floor: {exc.reason} "
                                  f"(path: {exc.path})"))
                outcomes.append(FileExecuteOutcome(record.path, False, None))
                failed += 1
        except StagingCommitError as exc:
            # All-or-nothing: Phase-1 failure = nothing swapped; Phase-2 failure
            # = rolled back from backups (or residual if rolled_back is False).
            for record, _op, _pu in staged:
                errors.append(FileExecuteError(
                    path=record.path, error_kind=_ERROR_WRITE_FAILED,
                    error_message=f"transaction aborted at {exc.failed_path}: {exc.cause!r} "
                                  f"(rolled_back={exc.rolled_back})"))
                outcomes.append(FileExecuteOutcome(record.path, False, None))
                failed += 1
        else:
            # Post-commit: ADR-038 chat-identity reassert per restored chat file.
            for record, op_kind, pre_uuid in staged:
                if op_kind != "delete":
                    try:
                        reassert_chat_identity_after_restore(record.path, chats_dir, pre_uuid)
                    except Exception as exc:  # noqa: BLE001 -- no-raise contract
                        errors.append(FileExecuteError(
                            path=record.path, error_kind="identity_reassert_failed",
                            error_message=f"chat identity re-assert failed after restore: {exc!s}"))
                        outcomes.append(FileExecuteOutcome(record.path, False, None))
                        failed += 1
                        continue
                action = {"delete": "deleted", "restore": "restored", "recreate": "recreated"}[op_kind]
                outcomes.append(FileExecuteOutcome(record.path, True, action))
                succeeded += 1

    return ExecuteResult(
        total=len(records),
        succeeded=succeeded,
        failed=failed,
        errors=errors,
        outcomes=outcomes,
        skipped_drifted=skipped_drifted,
    )
