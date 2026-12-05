"""Tests for server/engine_rebuild/tools/bash_mutation_recorder.py (Slice 12c)."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import EditLog, get_default_edit_log
from server.engine_rebuild.tools.bash_mutation_recorder import (
    _FileSnapshot,
    BashMutationRecorder,
)


# ---- _FileSnapshot dataclass ----

def test_file_snapshot_is_frozen_dataclass():
    snap = _FileSnapshot(path="/abs/path/file.txt", size=42, content_hash="abc123")
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.size = 99  # type: ignore[misc]


def test_file_snapshot_equality_by_value():
    a = _FileSnapshot(path="/p/x.txt", size=10, content_hash="h1")
    b = _FileSnapshot(path="/p/x.txt", size=10, content_hash="h1")
    c = _FileSnapshot(path="/p/x.txt", size=10, content_hash="h2")
    assert a == b
    assert a != c


# ---- capture_pre filesystem walk ----

def test_capture_pre_records_existing_files(tmp_path: Path):
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "b.txt").write_text("world")
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    snap = rec._pre_snapshot
    a_abs = str((tmp_path / "a.txt").resolve())
    b_abs = str((tmp_path / "b.txt").resolve())
    assert a_abs in snap
    assert b_abs in snap
    assert snap[a_abs].size == 5
    assert snap[b_abs].size == 5


def test_capture_pre_skips_excluded_directories(tmp_path: Path):
    (tmp_path / "kept.txt").write_text("v")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "secret").write_text("hidden")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "huge").write_text("x" * 10)
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    snap_paths = set(rec._pre_snapshot.keys())
    assert any("kept.txt" in p for p in snap_paths)
    assert not any(".git" in p for p in snap_paths)
    assert not any("node_modules" in p for p in snap_paths)


def test_capture_pre_handles_empty_working_dir(tmp_path: Path):
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    assert rec._pre_snapshot == {}
    assert rec._pre_captured is True


def test_capture_pre_skips_files_over_size_limit(tmp_path: Path):
    (tmp_path / "tiny.txt").write_text("ok")
    (tmp_path / "huge.bin").write_bytes(b"\x00" * (5 * 1024 * 1024 + 1))
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    paths = list(rec._pre_snapshot.keys())
    assert any("tiny.txt" in p for p in paths)
    assert not any("huge.bin" in p for p in paths)


def test_capture_pre_skips_binary_files(tmp_path: Path):
    (tmp_path / "text.txt").write_text("ok")
    (tmp_path / "binary.bin").write_bytes(b"\x00\x01\x02\xff\xfe")
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    paths = list(rec._pre_snapshot.keys())
    assert any("text.txt" in p for p in paths)
    assert not any("binary.bin" in p for p in paths)


# ---- _diff_against_current classifier ----

def test_diff_detects_created_file(tmp_path: Path):
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    (tmp_path / "new.txt").write_text("created")
    mutations = rec._diff_against_current()
    assert len(mutations) == 1
    m = mutations[0]
    assert m["kind"] == "created"
    assert m["path"].endswith("new.txt")
    assert m["pre_content"] is None
    assert m["post_content"] == "created"


def test_diff_detects_modified_file(tmp_path: Path):
    (tmp_path / "a.txt").write_text("v1")
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    (tmp_path / "a.txt").write_text("v2")
    mutations = rec._diff_against_current()
    assert len(mutations) == 1
    m = mutations[0]
    assert m["kind"] == "modified"
    assert m["pre_content"] == "v1"
    assert m["post_content"] == "v2"


def test_diff_detects_deleted_file(tmp_path: Path):
    (tmp_path / "doomed.txt").write_text("bye")
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    (tmp_path / "doomed.txt").unlink()
    mutations = rec._diff_against_current()
    assert len(mutations) == 1
    m = mutations[0]
    assert m["kind"] == "deleted"
    assert m["pre_content"] == "bye"
    assert m["post_content"] is None


def test_diff_returns_empty_on_no_changes(tmp_path: Path):
    (tmp_path / "stable.txt").write_text("unchanged")
    rec = BashMutationRecorder(str(tmp_path), session_id="s1")
    rec.capture_pre()
    mutations = rec._diff_against_current()
    assert mutations == []


# ---- commit_post EditLog emission ----

def test_commit_post_emits_create_record(tmp_path: Path):
    log = EditLog()
    rec = BashMutationRecorder(str(tmp_path), session_id="s1", edit_log=log)
    rec.capture_pre()
    new_path = tmp_path / "fresh.txt"
    new_path.write_text("hello world")
    emitted = rec.commit_post()
    assert emitted == 1
    records = log.all_records_for_session("s1")
    assert len(records) == 1
    r = records[0]
    assert r.path == str(new_path.resolve())
    assert r.is_create is True
    assert r.pre_content == ""
    assert r.operation == "write"
    assert r.session_id == "s1"


def test_commit_post_emits_modify_record(tmp_path: Path):
    p = tmp_path / "doc.txt"
    p.write_text("v1")
    log = EditLog()
    rec = BashMutationRecorder(str(tmp_path), session_id="s1", edit_log=log)
    rec.capture_pre()
    p.write_text("v2")
    emitted = rec.commit_post()
    assert emitted == 1
    records = log.all_records_for_session("s1")
    assert len(records) == 1
    r = records[0]
    assert r.is_create is False
    assert r.pre_content == "v1"


def test_commit_post_emits_delete_record(tmp_path: Path):
    p = tmp_path / "gone.txt"
    p.write_text("farewell")
    log = EditLog()
    rec = BashMutationRecorder(str(tmp_path), session_id="s1", edit_log=log)
    rec.capture_pre()
    p.unlink()
    emitted = rec.commit_post()
    assert emitted == 1
    records = log.all_records_for_session("s1")
    assert len(records) == 1
    r = records[0]
    assert r.operation == "delete"
    assert r.pre_content == "farewell"


def test_commit_post_emits_zero_when_no_mutations(tmp_path: Path):
    (tmp_path / "stable.txt").write_text("v")
    log = EditLog()
    rec = BashMutationRecorder(str(tmp_path), session_id="s1", edit_log=log)
    rec.capture_pre()
    emitted = rec.commit_post()
    assert emitted == 0
    assert log.all_records_for_session("s1") == []


def test_commit_post_uses_default_edit_log_when_none_passed(tmp_path: Path):
    singleton = get_default_edit_log()
    session = "test-slice12c-default-log"
    singleton._records.pop(session, None)
    rec = BashMutationRecorder(str(tmp_path), session_id=session)
    rec.capture_pre()
    (tmp_path / "x.txt").write_text("y")
    emitted = rec.commit_post()
    assert emitted == 1
    assert any(
        r.session_id == session and r.path.endswith("x.txt")
        for r in singleton.all_records_for_session(session)
    )
    singleton._records.pop(session, None)
