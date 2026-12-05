"""
Tests for server/engine_rebuild/revert_engine_redux.py -- Slice 1 acceptance criteria.

Coverage maps to checklist Domain 5.1 (diff computation accuracy), 5.2 (lazy pre-check
timing is architecture-level; covered by unit tests confirming pure-function shape),
and 5.3 (per-file pre-check failure detection).

All tests use tmp_path fixture for filesystem isolation and fresh EditLog instances
(never the process singleton) to prevent cross-test contamination.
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
    DiffComputeResult,
    FileRevertRecord,
    classify_file,
    compute_revert_diff,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_record(
    path: str,
    pre_content: str,
    *,
    is_create: bool = False,
    session_id: str = "sess1",
) -> FileEditRecord:
    """Build a FileEditRecord for testing without touching the process singleton."""
    return FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=path,
        operation="write" if is_create else "edit",
        pre_content=pre_content,
        pre_content_hash=hashlib.sha256(pre_content.encode("utf-8")).hexdigest(),
        post_content_hash="",
        is_create=is_create,
    )


def _log_with(*records: FileEditRecord) -> EditLog:
    """Return a fresh EditLog pre-loaded with the given records."""
    log = EditLog()
    for r in records:
        log.record(r)
    return log


# ---------------------------------------------------------------------------
# Domain 5.1 -- Diff computation accuracy
# ---------------------------------------------------------------------------


def test_normal_text_file_diff_counts(tmp_path):
    """Text file whose content differs from backup produces correct +/- counts."""
    backup = "line1\nline2\n"
    current = "line1\nline2\nline3\n"
    path = str(tmp_path / "code.py")
    (tmp_path / "code.py").write_text(current, encoding="utf-8")

    log = _log_with(_make_record(path, backup))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    assert len(result.records) == 1
    rec = result.records[0]
    assert rec.status == "revertable"
    assert rec.action == "restore"
    # Reverting: current has 1 extra line vs backup -- removing it adds 0 lines to
    # backup and removes 1 line from current.
    assert rec.diff_stats == {"added": 0, "removed": 1}
    assert rec.is_binary is False


def test_file_already_matches_backup_noop(tmp_path):
    """File whose content already equals backup yields no_op status."""
    content = "unchanged line\n"
    path = str(tmp_path / "same.txt")
    (tmp_path / "same.txt").write_text(content, encoding="utf-8")

    log = _log_with(_make_record(path, content))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "no_op"
    assert rec.diff_stats == {"added": 0, "removed": 0}


def test_replace_lines_correct_diff(tmp_path):
    """Replacing a line shows both an added and a removed count."""
    backup = "version: 1\n"
    current = "version: 2\n"
    path = str(tmp_path / "config.txt")
    (tmp_path / "config.txt").write_text(current, encoding="utf-8")

    log = _log_with(_make_record(path, backup))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "revertable"
    # SequenceMatcher: one replace op -- removed=1 from current, added=1 from backup
    assert rec.diff_stats == {"added": 1, "removed": 1}


# ---------------------------------------------------------------------------
# Domain 5.1 -- Binary file classification
# ---------------------------------------------------------------------------


def test_binary_file_null_byte_detected(tmp_path):
    """File containing a null byte is classified binary; no diff stats computed."""
    path = str(tmp_path / "image.bin")
    (tmp_path / "image.bin").write_bytes(b"PNG\x00header binary data")

    log = _log_with(_make_record(path, ""))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "binary"
    assert rec.label == "[binary file]"
    assert rec.diff_stats is None
    assert rec.is_binary is True


def test_binary_file_non_utf8_detected(tmp_path):
    """File with invalid UTF-8 bytes is classified binary."""
    path = str(tmp_path / "data.bin")
    (tmp_path / "data.bin").write_bytes(b"\xff\xfe invalid utf8 \x80")

    log = _log_with(_make_record(path, ""))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "binary"
    assert rec.is_binary is True


# ---------------------------------------------------------------------------
# Domain 5.3 -- Per-file pre-check failure modes
# ---------------------------------------------------------------------------


def test_missing_backup_detected(tmp_path):
    """File with no EditLog record gets missing_backup status."""
    path = str(tmp_path / "no_record.txt")
    (tmp_path / "no_record.txt").write_text("some content", encoding="utf-8")

    log = EditLog()  # empty -- no record for path
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "missing_backup"
    assert rec.label == "[cannot revert: backup missing]"
    assert rec.diff_stats is None


def test_permission_denied_detected(tmp_path):
    """OSError when reading current disk state yields permission_denied status."""
    path = str(tmp_path / "protected.txt")
    (tmp_path / "protected.txt").write_text("content", encoding="utf-8")

    log = _log_with(_make_record(path, "old content"))

    with patch("builtins.open", side_effect=PermissionError("access denied")):
        result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "permission_denied"
    assert rec.label == "[cannot revert: permission denied]"
    assert rec.diff_stats is None


def test_externally_deleted_file_recreatable(tmp_path):
    """File absent from disk when backup shows it existed → recreatable status."""
    path = str(tmp_path / "deleted.txt")
    # Intentionally NOT creating the file -- simulates external deletion.

    log = _log_with(_make_record(path, "original content", is_create=False))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "recreatable"
    assert rec.label == "[will be recreated from backup]"
    assert rec.action == "recreate"


def test_created_file_reverts_as_delete(tmp_path):
    """File created during session (is_create=True) that still exists → delete action."""
    path = str(tmp_path / "new_file.txt")
    (tmp_path / "new_file.txt").write_text("AI-generated content\n", encoding="utf-8")

    log = _log_with(_make_record(path, "", is_create=True))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "revertable"
    assert rec.action == "delete"
    assert rec.label == "[created]"
    assert rec.diff_stats == {"added": 0, "removed": 0}


def test_created_file_already_absent_noop(tmp_path):
    """File created during session but already deleted externally → no_op."""
    path = str(tmp_path / "already_gone.txt")
    # File does NOT exist; is_create=True means revert = delete; already absent = done.

    log = _log_with(_make_record(path, "", is_create=True))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "no_op"


# ---------------------------------------------------------------------------
# Domain 5.1 -- Zero-byte edge cases
# ---------------------------------------------------------------------------


def test_zero_byte_current_and_backup_noop(tmp_path):
    """Both backup and current are empty (zero bytes) → no_op, +0 -0 diff."""
    path = str(tmp_path / "empty.txt")
    (tmp_path / "empty.txt").write_bytes(b"")

    log = _log_with(_make_record(path, ""))
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "no_op"
    assert rec.diff_stats == {"added": 0, "removed": 0}


def test_zero_byte_backup_current_has_content(tmp_path):
    """Empty backup, current has lines → revertable; removing current lines restores empty."""
    path = str(tmp_path / "appended.txt")
    (tmp_path / "appended.txt").write_text("line1\nline2\n", encoding="utf-8")

    log = _log_with(_make_record(path, ""))  # backup = zero bytes
    result = compute_revert_diff([path], "sess1", edit_log=log)

    rec = result.records[0]
    assert rec.status == "revertable"
    # Reverting: backup is empty; 2 current lines must be removed; 0 lines added.
    assert rec.diff_stats == {"added": 0, "removed": 2}


# ---------------------------------------------------------------------------
# Aggregate statistics
# ---------------------------------------------------------------------------


def test_aggregate_stats_correct(tmp_path):
    """Aggregate counts reflect per-file status breakdown."""
    # revertable
    p_rev = str(tmp_path / "rev.txt")
    (tmp_path / "rev.txt").write_text("new\n", encoding="utf-8")

    # missing_backup (no record)
    p_miss = str(tmp_path / "miss.txt")
    (tmp_path / "miss.txt").write_text("content", encoding="utf-8")

    # recreatable (externally deleted, backup exists)
    p_rec = str(tmp_path / "rec.txt")
    # does NOT exist on disk

    log = EditLog()
    log.record(_make_record(p_rev, "old\n"))
    log.record(_make_record(p_rec, "existed before", is_create=False))
    # p_miss intentionally has no record

    result = compute_revert_diff([p_rev, p_miss, p_rec], "sess1", edit_log=log)

    agg = result.aggregate
    assert agg["total"] == 3
    assert agg["succeeded_estimate"] == 2  # p_rev (revertable) + p_rec (recreatable)
    assert agg["failed_estimate"] == 1     # p_miss (missing_backup)


# ---------------------------------------------------------------------------
# Integration test -- mixed file types, multi-file revert scope
# ---------------------------------------------------------------------------


def test_integration_mixed_file_types(tmp_path):
    """Multi-file scope with text, binary, and recreatable files produces correct per-file records."""
    p_text = str(tmp_path / "main.py")
    (tmp_path / "main.py").write_text("x = 2\n", encoding="utf-8")

    p_bin = str(tmp_path / "assets.bin")
    (tmp_path / "assets.bin").write_bytes(b"\x00\x01\x02 binary header")

    p_del = str(tmp_path / "config.json")
    # does NOT exist (externally deleted)

    log = _log_with(
        _make_record(p_text, "x = 1\n"),
        _make_record(p_bin, ""),
        _make_record(p_del, '{"key": "value"}', is_create=False),
    )

    result = compute_revert_diff([p_text, p_bin, p_del], "sess1", edit_log=log)

    assert isinstance(result, DiffComputeResult)
    by_path = {r.path: r for r in result.records}

    assert by_path[p_text].status == "revertable"
    assert by_path[p_text].diff_stats == {"added": 1, "removed": 1}

    assert by_path[p_bin].status == "binary"
    assert by_path[p_bin].is_binary is True
    assert by_path[p_bin].diff_stats is None

    assert by_path[p_del].status == "recreatable"
    assert by_path[p_del].action == "recreate"

    agg = result.aggregate
    assert agg["total"] == 3
    # binary is "succeeded" -- it can be byte-copied at execute time
    assert agg["succeeded_estimate"] == 3
    assert agg["failed_estimate"] == 0
