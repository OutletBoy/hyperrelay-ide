"""Sprint 12.5 Slice 1B -- per-file collation in revert preview."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from server.engine_rebuild.edit_log import FileEditRecord
from server.routes.revert_preview_compute import (
    _collate_records_to_file_actions,
)


def _make_record(*, edit_id, path, is_create, pre_content="", post_content="", ts="2026-05-09T00:00:00+00:00") -> FileEditRecord:
    """Test-only factory; ignores fields irrelevant to collation.

    post_content is accepted for readability in test call sites but is not a
    field on FileEditRecord -- it is silently ignored here. The dataclass
    additionally requires session_id, operation, pre_content_hash, and
    post_content_hash; these receive sensible defaults that collation does not
    consult.
    """
    return FileEditRecord(
        edit_id=edit_id,
        session_id="test-session",
        timestamp_iso=ts,
        path=path,
        operation="write",
        pre_content=pre_content,
        pre_content_hash="",
        post_content_hash="",
        is_create=is_create,
    )


def test_collation_create_then_edit_twice_collapses_to_single_delete(tmp_path):
    """Three records for one file (create + edit + edit) -> one Delete row."""
    file_path = str(tmp_path / "REVERT_TEST.txt")
    (tmp_path / "REVERT_TEST.txt").write_text("v3 final\n")
    records = [
        _make_record(edit_id="r1", path=file_path, is_create=True,  pre_content="",            post_content="v1\n"),
        _make_record(edit_id="r2", path=file_path, is_create=False, pre_content="v1\n",        post_content="v2\n"),
        _make_record(edit_id="r3", path=file_path, is_create=False, pre_content="v2\n",        post_content="v3 final\n"),
    ]
    actions = _collate_records_to_file_actions(records)
    assert len(actions) == 1
    assert actions[0]["path"] == file_path
    assert actions[0]["net_action"] == "delete"


def test_collation_two_edits_of_existing_file_collapses_to_single_restore(tmp_path):
    """Two edit records for a pre-existing file -> one Restore row, diff vs current."""
    file_path = str(tmp_path / "EXISTING.txt")
    (tmp_path / "EXISTING.txt").write_text("line1\nline2\nline3\n")
    records = [
        _make_record(edit_id="r1", path=file_path, is_create=False, pre_content="line1\n",       post_content="line1\nline2\n"),
        _make_record(edit_id="r2", path=file_path, is_create=False, pre_content="line1\nline2\n", post_content="line1\nline2\nline3\n"),
    ]
    actions = _collate_records_to_file_actions(records)
    assert len(actions) == 1
    assert actions[0]["path"] == file_path
    assert actions[0]["net_action"] == "restore"
    # Restoring to "line1\n" against current "line1\nline2\nline3\n":
    # added=0 (no new lines vs current), removed=2 (line2 + line3 go away).
    assert actions[0]["diff_stats"]["added"] == 0
    assert actions[0]["diff_stats"]["removed"] == 2


def test_collation_two_files_each_collated_separately(tmp_path):
    """Records for two distinct files produce two separate collated rows."""
    file_a = str(tmp_path / "A.txt")
    file_b = str(tmp_path / "B.txt")
    (tmp_path / "A.txt").write_text("a-content\n")
    (tmp_path / "B.txt").write_text("b-content\n")
    records = [
        _make_record(edit_id="ra1", path=file_a, is_create=True,  pre_content="",         post_content="a-content\n"),
        _make_record(edit_id="rb1", path=file_b, is_create=False, pre_content="b-orig\n", post_content="b-content\n"),
    ]
    actions = _collate_records_to_file_actions(records)
    paths = sorted(a["path"] for a in actions)
    assert paths == sorted([file_a, file_b])
    a_action = next(a for a in actions if a["path"] == file_a)
    b_action = next(a for a in actions if a["path"] == file_b)
    assert a_action["net_action"] == "delete"
    assert b_action["net_action"] == "restore"


def test_collation_filters_noop_when_disk_already_matches_pre_content(tmp_path):
    """If the file currently matches pre_content, no row is surfaced."""
    file_path = str(tmp_path / "UNCHANGED.txt")
    (tmp_path / "UNCHANGED.txt").write_text("original\n")
    records = [
        _make_record(edit_id="r1", path=file_path, is_create=False, pre_content="original\n", post_content="modified\n"),
    ]
    # Disk content was rolled back out-of-band before the preview;
    # collation drops it.
    actions = _collate_records_to_file_actions(records)
    assert actions == []


def test_collation_oldest_record_wins_for_pre_content_state(tmp_path):
    """When records are unsorted, collation uses the oldest by timestamp_iso."""
    file_path = str(tmp_path / "ORDERED.txt")
    (tmp_path / "ORDERED.txt").write_text("v3\n")
    # Inserted in scrambled order; collation must still pick r1 as oldest.
    records = [
        _make_record(edit_id="r2", path=file_path, is_create=False, pre_content="v2\n",  post_content="v3\n", ts="2026-05-09T00:00:02+00:00"),
        _make_record(edit_id="r3", path=file_path, is_create=False, pre_content="v3\n",  post_content="v3\n", ts="2026-05-09T00:00:03+00:00"),
        _make_record(edit_id="r1", path=file_path, is_create=False, pre_content="v0\n",  post_content="v2\n", ts="2026-05-09T00:00:01+00:00"),
    ]
    actions = _collate_records_to_file_actions(records)
    assert len(actions) == 1
    # Net action restores to v0 (oldest pre_content), not v2 or v3.
    # The implementer's _collate function must surface that target_content.
    # We assert via diff_stats: current "v3\n" -> target "v0\n" is removed=1, added=1.
    assert actions[0]["net_action"] == "restore"
    assert actions[0]["diff_stats"]["removed"] == 1
    assert actions[0]["diff_stats"]["added"] == 1
