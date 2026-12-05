"""
Tests for the execute path in server/engine_rebuild/revert_engine_redux.py
(Sprint 12.6 Slice 2; Track-3 S6a transactional + drift-protective rewrite).

Coverage maps to checklist Domain 5.4 (execute success paths), Domain 5.5
(strict time-travel resurrection: externally-deleted files recreated from
backup), and Domain 5.6 (atomicity boundary). **Track-3 S6a** converted the
file-write path to a TRANSACTIONAL StagingArea commit: a hard I/O failure mid-
batch now rolls the WHOLE batch back (all-or-nothing, ADR-047 D1/AC2) -- the
former best-effort "batch continues, siblings still revert" contract is
REMOVED. Drift handling stays per-file (drifted files skip+report; clean files
revert). A binary/unreadable current file is skipped (core parity:
engine_rebuild_revert_core.py:252-259 refuses non-UTF-8 via hash_mismatch).
The tests below assert the all-or-nothing + drift-protective contract.

All tests use tmp_path fixture for filesystem isolation and fresh EditLog
instances (never the process singleton) to prevent cross-test contamination.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from server.engine_rebuild.edit_log import EditLog, FileEditRecord
from server.engine_rebuild.revert_engine_redux import (
    ExecuteResult,
    FileExecuteError,
    FileExecuteOutcome,
    FileRevertRecord,
    compute_revert_diff,
    execute_revert,
)


# ---------------------------------------------------------------------------
# Helpers (mirror Slice 1 test helpers for consistency)
# ---------------------------------------------------------------------------


def _make_record(
    path: str,
    pre_content: str,
    *,
    post_content: str | None = None,
    is_create: bool = False,
    session_id: str = "sess1",
) -> FileEditRecord:
    """Build a FileEditRecord for testing without touching the process singleton.

    Track-3 S6a: ``post_content`` is the AI's LAST-LEFT on-disk state -- the
    drift gate's baseline (``most_recent_for_path(...).post_content_hash``). A
    realistic record sets it to the file's current on-disk content so a clean
    (un-drifted) file reads as revertable. Defaults to ``pre_content`` (a
    no-op-edit record) when omitted; gated restore/delete tests pass the on-disk
    content explicitly. (The pre-S6a fixture hard-coded ``post_content_hash=""``
    -- an unrealizable value, since ``compute_content_hash`` always returns a
    64-hex digest -- which the drift gate now reads, so every existing-file
    restore would false-drift. This param fixes that.)
    """
    last_left = post_content if post_content is not None else pre_content
    return FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=path,
        operation="write" if is_create else "edit",
        pre_content=pre_content,
        pre_content_hash=hashlib.sha256(pre_content.encode("utf-8")).hexdigest(),
        post_content_hash=hashlib.sha256(last_left.encode("utf-8")).hexdigest(),
        is_create=is_create,
    )


def _log_with(*records: FileEditRecord) -> EditLog:
    """Return a fresh EditLog pre-loaded with the given records."""
    log = EditLog()
    for r in records:
        log.record(r)
    return log


# ---------------------------------------------------------------------------
# Domain 5.4 -- Execute: normal success paths
# ---------------------------------------------------------------------------


def test_revertable_text_file_restore(tmp_path):
    """Pre-existing modified file (clean, not drifted): execute writes backup."""
    backup_content = "original content\n"
    current_content = "modified content\n"
    path = str(tmp_path / "code.py")
    (tmp_path / "code.py").write_text(current_content, encoding="utf-8")

    # post_content = the AI's last-left = current on-disk -> clean, revertable.
    log = _log_with(_make_record(path, backup_content, post_content=current_content))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    assert diff_result.records[0].status == "revertable"
    assert diff_result.records[0].action == "restore"

    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.succeeded == 1
    assert result.failed == 0
    assert result.errors == []
    # Disk content byte-equals backup post-execute.
    assert (tmp_path / "code.py").read_text(encoding="utf-8") == backup_content


def test_created_file_gets_deleted(tmp_path):
    """Created-during-session file (is_create=True): execute removes it from disk."""
    created_content = "AI-generated content\n"
    path = str(tmp_path / "new_file.py")
    (tmp_path / "new_file.py").write_text(created_content, encoding="utf-8")

    # post_content = the created content the AI left on disk -> clean delete.
    log = _log_with(_make_record(path, "", post_content=created_content, is_create=True))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    assert diff_result.records[0].status == "revertable"
    assert diff_result.records[0].action == "delete"

    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.succeeded == 1
    assert result.failed == 0
    assert not os.path.exists(path)


def test_noop_file_unchanged(tmp_path):
    """No-op file (disk == backup): execute does nothing; outcome is succeeded."""
    content = "unchanged content\n"
    path = str(tmp_path / "stable.py")
    (tmp_path / "stable.py").write_text(content, encoding="utf-8")

    log = _log_with(_make_record(path, content))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    assert diff_result.records[0].status == "no_op"

    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.succeeded == 1
    assert result.failed == 0
    assert result.errors == []
    assert (tmp_path / "stable.py").read_text(encoding="utf-8") == content


# ---------------------------------------------------------------------------
# Domain 5.5 -- Strict time-travel resurrection
# ---------------------------------------------------------------------------


def test_recreatable_file_gets_created(tmp_path):
    """Externally-deleted file: execute recreates it with backup content.
    (recreate is NOT drift-gated -- absent file, nothing on disk to clobber.)"""
    backup_content = "original content\n"
    path = str(tmp_path / "deleted.py")
    # Intentionally NOT creating the file -- simulates external deletion.

    log = _log_with(_make_record(path, backup_content))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    assert diff_result.records[0].status == "recreatable"
    assert diff_result.records[0].action == "recreate"

    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.succeeded == 1
    assert result.failed == 0
    assert os.path.exists(path)
    assert (tmp_path / "deleted.py").read_text(encoding="utf-8") == backup_content


def test_binary_file_skipped_as_unreadable(tmp_path):
    """Track-3 S6a (was test_binary_file_byte_copy): a binary current file cannot
    be UTF-8 drift-verified, so the drift gate skips it (core parity --
    engine_rebuild_revert_core.py:252-259 refuses non-UTF-8 via hash_mismatch;
    _drift_check returns DRIFTED on UnicodeDecodeError). The file is NOT reverted
    and NOT clobbered; it is reported in skipped_drifted. (ADR-047 safe
    degradation; S6c will give binary a distinct reason label.)"""
    backup_content = "binary\x00backup"
    current_bytes = b"\x00\x01\x02 binary current"  # fails UTF-8 decode
    path = str(tmp_path / "asset.bin")
    (tmp_path / "asset.bin").write_bytes(current_bytes)

    log = _log_with(_make_record(path, backup_content, post_content=backup_content))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    assert diff_result.records[0].status == "binary"
    assert diff_result.records[0].action == "restore"
    assert diff_result.records[0].is_binary is True

    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    # Binary is skipped (unreadable for drift verification), not reverted.
    assert result.succeeded == 0
    assert [s.path for s in result.skipped_drifted] == [path]
    # On-disk bytes are UNCHANGED (no clobber).
    assert (tmp_path / "asset.bin").read_bytes() == current_bytes


# ---------------------------------------------------------------------------
# Domain 5.4 -- Execute: pre-classification skip (reported; batch proceeds)
# ---------------------------------------------------------------------------


def test_missing_backup_records_failure_and_clean_sibling_reverts(tmp_path):
    """A missing_backup record is a pre-classification skip (reported error); a
    clean sibling still reverts -- pre-class skips are partitioned BEFORE the
    transactional commit, so they do not abort the batch (distinct from a hard
    I/O failure DURING the commit, which rolls back all-or-nothing)."""
    p_miss = str(tmp_path / "miss.py")
    (tmp_path / "miss.py").write_text("some content", encoding="utf-8")

    p_ok = str(tmp_path / "ok.py")
    (tmp_path / "ok.py").write_text("modified\n", encoding="utf-8")

    log = EditLog()
    log.record(_make_record(p_ok, "original\n", post_content="modified\n"))
    # p_miss intentionally has no record

    diff_result = compute_revert_diff([p_miss, p_ok], "sess1", edit_log=log)
    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.total == 2
    assert result.failed == 1
    assert result.succeeded == 1
    assert len(result.errors) == 1
    assert result.errors[0].path == p_miss
    assert result.errors[0].error_kind == "skipped_pre_classification_failed"
    # ok.py reverted (a pre-class skip is not a hard-I/O abort).
    assert (tmp_path / "ok.py").read_text(encoding="utf-8") == "original\n"


# ---------------------------------------------------------------------------
# Domain 5.6 -- Atomicity boundary: TRANSACTIONAL all-or-nothing (Track-3 S6a)
# A hard I/O failure mid-batch rolls the WHOLE batch back. The former
# best-effort per-file-independence contract is REMOVED (ADR-047 D1/AC2).
# ---------------------------------------------------------------------------


def test_hard_io_failure_rolls_back_whole_batch(tmp_path):
    """Track-3 S6a (was test_permission_denied_during_execute_continues). A
    PermissionError on one file's swap aborts the StagingArea commit and rolls
    back the entire batch: NOTHING is reverted; every file is left at its
    pre-revert (modified) state."""
    p_fail = str(tmp_path / "protected.py")
    p_ok = str(tmp_path / "ok.py")
    (tmp_path / "protected.py").write_text("modified\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("modified\n", encoding="utf-8")

    # Both clean (post_content == on-disk) so both reach the transactional swap.
    log = _log_with(
        _make_record(p_fail, "original\n", post_content="modified\n"),
        _make_record(p_ok, "original\n", post_content="modified\n"),
    )
    diff_result = compute_revert_diff([p_fail, p_ok], "sess1", edit_log=log)

    _real_replace = os.replace

    def _fail_for_target(src, dst):
        if os.fspath(dst) == p_fail:
            raise PermissionError("access denied to protected.py")
        return _real_replace(src, dst)

    with patch("os.replace", side_effect=_fail_for_target):
        result = execute_revert(diff_result.records, "sess1", edit_log=log)

    # All-or-nothing: nothing reverted; both files rolled back to pre-revert.
    assert result.succeeded == 0
    assert result.failed == 2
    assert (tmp_path / "protected.py").read_text(encoding="utf-8") == "modified\n"
    assert (tmp_path / "ok.py").read_text(encoding="utf-8") == "modified\n"


def test_mid_batch_failure_rolls_back_all_files(tmp_path):
    """Track-3 S6a (was test_mid_batch_failure_does_not_block_later_files). A
    write error on the middle file rolls back the WHOLE 3-file batch -- no
    partial application; every file is left at its pre-revert state."""
    p1 = str(tmp_path / "file1.py")
    p2 = str(tmp_path / "file2.py")
    p3 = str(tmp_path / "file3.py")

    for p in [p1, p2, p3]:
        (tmp_path / os.path.basename(p)).write_text("modified\n", encoding="utf-8")

    log = _log_with(
        _make_record(p1, "original1\n", post_content="modified\n"),
        _make_record(p2, "original2\n", post_content="modified\n"),
        _make_record(p3, "original3\n", post_content="modified\n"),
    )
    diff_result = compute_revert_diff([p1, p2, p3], "sess1", edit_log=log)

    _real_replace = os.replace

    def _fail_for_p2(src, dst):
        if os.fspath(dst) == p2:
            raise OSError("simulated write error on file2")
        return _real_replace(src, dst)

    with patch("os.replace", side_effect=_fail_for_p2):
        result = execute_revert(diff_result.records, "sess1", edit_log=log)

    # All-or-nothing: every file rolled back to pre-revert "modified\n".
    assert result.total == 3
    assert result.succeeded == 0
    assert result.failed == 3
    assert len(result.skipped_drifted) == 0
    assert result.succeeded + result.failed + len(result.skipped_drifted) == result.total
    assert (tmp_path / "file1.py").read_text(encoding="utf-8") == "modified\n"
    assert (tmp_path / "file2.py").read_text(encoding="utf-8") == "modified\n"
    assert (tmp_path / "file3.py").read_text(encoding="utf-8") == "modified\n"


# ---------------------------------------------------------------------------
# Aggregate statistics invariants
# ---------------------------------------------------------------------------


def test_aggregate_stats_invariants(tmp_path):
    """total == N, succeeded + failed + len(skipped_drifted) == total,
    len(errors) == failed.

    S6b: the drift-skip is its OWN bucket (no longer folded into `failed`).
    This batch has NO drift (clean ok + a recreate + a missing_backup), so
    skipped_drifted is empty and the invariant reduces to succeeded + failed
    == total; the drift-bearing proof is test_aggregate_invariant_with_drift."""
    p_ok = str(tmp_path / "ok.py")
    p_miss = str(tmp_path / "miss.py")
    p_rec = str(tmp_path / "rec.py")

    (tmp_path / "ok.py").write_text("modified\n", encoding="utf-8")
    (tmp_path / "miss.py").write_text("content", encoding="utf-8")
    # p_rec does not exist on disk (recreatable)

    log = EditLog()
    log.record(_make_record(p_ok, "original\n", post_content="modified\n"))
    log.record(_make_record(p_rec, "existed_before\n"))
    # p_miss intentionally has no record

    diff_result = compute_revert_diff([p_ok, p_miss, p_rec], "sess1", edit_log=log)
    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.total == 3
    assert result.succeeded + result.failed + len(result.skipped_drifted) == result.total
    assert len(result.errors) == result.failed


def test_aggregate_invariant_with_drift(tmp_path):
    """Track-3 S6b: with >=1 drift-skip in the batch, the three-bucket invariant
    succeeded + failed + len(skipped_drifted) == total holds, and len(errors)
    == failed holds WITH drift present -- the proof that a drift-skip left the
    `failed` bucket. Under the old folded model `failed` counted drift but
    `errors` did not, so this assertion was impossible; a mutant that restores
    `failed += 1` on the drift branch turns this test red."""
    p_clean = str(tmp_path / "clean.py")   # revertible        -> succeeded
    p_drift = str(tmp_path / "drift.py")   # user-edited OOB    -> skipped_drifted
    p_miss = str(tmp_path / "miss.py")     # no backup record   -> genuine failure

    (tmp_path / "clean.py").write_text("ai_left\n", encoding="utf-8")
    (tmp_path / "drift.py").write_text("USER EDITED THIS\n", encoding="utf-8")
    (tmp_path / "miss.py").write_text("whatever\n", encoding="utf-8")

    log = EditLog()
    # clean: on-disk ("ai_left") == post_content -> NOT drifted -> reverts.
    log.record(_make_record(p_clean, "clean_original\n", post_content="ai_left\n"))
    # drift: on-disk ("USER EDITED THIS") != post_content ("ai_left") -> DRIFTED.
    log.record(_make_record(p_drift, "drift_original\n", post_content="ai_left\n"))
    # p_miss intentionally has NO record -> missing_backup pre-class failure.

    diff_result = compute_revert_diff([p_clean, p_drift, p_miss], "sess1", edit_log=log)
    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.total == 3
    # The S6b three-bucket invariant.
    assert result.succeeded + result.failed + len(result.skipped_drifted) == result.total
    # The drifted file is its OWN bucket, NOT in failed.
    assert [s.path for s in result.skipped_drifted] == [p_drift]
    assert result.succeeded == 1          # clean.py reverted
    assert result.failed == 1             # miss.py ONLY (NOT drift.py)
    # Bucket-split proof: every failed has a paired error; drift touches neither.
    assert len(result.errors) == result.failed
    assert all(e.path != p_drift for e in result.errors)
    # No clobber: the user's out-of-band edit survives on disk.
    assert (tmp_path / "drift.py").read_text(encoding="utf-8") == "USER EDITED THIS\n"
    # clean.py reverted to its pre_content.
    assert (tmp_path / "clean.py").read_text(encoding="utf-8") == "clean_original\n"


# ---------------------------------------------------------------------------
# Integration: mixed file types in a single execute call
# ---------------------------------------------------------------------------


def test_integration_mixed_file_types(tmp_path):
    """Five files (text, binary, recreatable, no_op, missing_backup) in one call.
    Track-3 S6a: binary now SKIPS (unreadable for drift verification); text +
    recreatable + no_op succeed; missing_backup is a pre-class error."""
    p_text = str(tmp_path / "main.py")
    p_bin = str(tmp_path / "image.bin")
    p_rec = str(tmp_path / "config.json")
    p_noop = str(tmp_path / "stable.txt")
    p_miss = str(tmp_path / "orphan.py")

    (tmp_path / "main.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "image.bin").write_bytes(b"\x00\x01\x02")
    # p_rec does not exist (externally deleted)
    (tmp_path / "stable.txt").write_text("unchanged\n", encoding="utf-8")
    (tmp_path / "orphan.py").write_text("orphan content", encoding="utf-8")

    log = EditLog()
    log.record(_make_record(p_text, "x = 1\n", post_content="x = 2\n"))
    log.record(_make_record(p_bin, "backup_binary", post_content="backup_binary"))
    log.record(_make_record(p_rec, '{"key": "value"}\n'))
    log.record(_make_record(p_noop, "unchanged\n"))
    # p_miss intentionally has no record

    diff_result = compute_revert_diff(
        [p_text, p_bin, p_rec, p_noop, p_miss], "sess1", edit_log=log
    )
    result = execute_revert(diff_result.records, "sess1", edit_log=log)

    assert result.total == 5
    # text + recreatable + no_op revert; binary skips; missing_backup errors.
    assert result.succeeded == 3
    assert p_bin in [s.path for s in result.skipped_drifted]
    assert any(e.path == p_miss for e in result.errors)

    # Per-file disk outcomes.
    assert (tmp_path / "main.py").read_text(encoding="utf-8") == "x = 1\n"
    assert (tmp_path / "image.bin").read_bytes() == b"\x00\x01\x02"  # binary unchanged
    assert os.path.exists(p_rec)
    assert (tmp_path / "config.json").read_text(encoding="utf-8") == '{"key": "value"}\n'
    assert (tmp_path / "stable.txt").read_text(encoding="utf-8") == "unchanged\n"


# ---------------------------------------------------------------------------
# Track-3 S5/S6a -- durability: the restore-write path fsyncs (via StagingArea)
# ---------------------------------------------------------------------------


def test_redux_restore_fsyncs(tmp_path):
    """Durability: Track-3 S6a routes the redux restore-write through
    StagingArea, which fsyncs each tempfile (staging.py:267). The R1 removal of
    the redux ``_atomic_write`` moved the fsync from atomic_io to staging -- so
    the patch target is now ``staging.os.fsync``."""
    path = str(tmp_path / "code.py")
    (tmp_path / "code.py").write_text("modified\n", encoding="utf-8")
    log = _log_with(_make_record(path, "original\n", post_content="modified\n"))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    with patch("server.engine_rebuild.staging.os.fsync") as mock_fsync:
        result = execute_revert(diff_result.records, "sess1", edit_log=log)
    assert result.succeeded == 1
    mock_fsync.assert_called()


def test_redux_recreates_into_missing_parent_preserved(tmp_path):
    """Parent-policy = RESURRECT (ADR-046): redux recreates a missing parent dir
    and restores the backup. (Regression guard; recreate is not drift-gated --
    absent file, nothing on disk to clobber.) is_create=False so classify routes
    to the recreate/restore path."""
    missing_parent = tmp_path / "gone"
    path = str(missing_parent / "code.py")  # 'gone' does not exist yet
    log = _log_with(_make_record(path, "original\n", is_create=False))
    diff_result = compute_revert_diff([path], "sess1", edit_log=log)
    result = execute_revert(diff_result.records, "sess1", edit_log=log)
    assert result.succeeded == 1
    assert result.failed == 0
    assert (missing_parent / "code.py").read_text(encoding="utf-8") == "original\n"
