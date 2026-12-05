"""Sprint 12.7 HOTFIX-psi -- EditLog disk persistence tripwires.

The Wave 3d-beta-i EditLog was in-memory only; a kill -9 server crash
wiped every FileEditRecord, breaking revert after the chat-side state
had been preserved by Sprint 12.7 Incremental Persistence. HOTFIX-psi
persists records to disk via atomic tmp+rename writes and lazy loads
on first access. These tripwires lock the new contract.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
)


def _build_record(*, edit_id, session_id, path, pre_content="prev", is_create=False):
    """Build a fully-populated FileEditRecord for tests."""
    return FileEditRecord(
        edit_id=edit_id,
        session_id=session_id,
        timestamp_iso="2026-05-22T00:00:00+00:00",
        path=path,
        operation="edit",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash("new"),
        is_create=is_create,
    )


def test_record_survives_fresh_instance_when_storage_dir_set():
    """HOTFIX-psi P0: a record written to one EditLog instance MUST be
    visible to a freshly constructed EditLog pointing at the same dir.
    This is the kill-9 -> restart contract.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log_a = EditLog(storage_dir=storage)
        rec = _build_record(
            edit_id="abc123", session_id="sess1", path="/proj/file.py",
        )
        log_a.record(rec)

        log_b = EditLog(storage_dir=storage)
        found = log_b.most_recent_for_path("sess1", "/proj/file.py")

        assert found is not None, (
            "Record persisted by log_a must be lazy-loaded by log_b"
        )
        assert found.edit_id == "abc123"
        assert found.pre_content == "prev"


def test_in_memory_only_when_storage_dir_absent():
    """A log without storage_dir stays in-memory only; no file IO occurs.
    Existing tests that construct EditLog() with no args must keep working.
    """
    log = EditLog()
    rec = _build_record(edit_id="x", session_id="s", path="/p")
    log.record(rec)
    assert log.most_recent_for_path("s", "/p") is rec


def test_remove_record_persists_deletion():
    """HOTFIX-psi P1: remove_record must update disk so the deletion
    survives restart -- otherwise a reverted record could be re-applied
    after a server kill mid-session.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log_a = EditLog(storage_dir=storage)
        rec1 = _build_record(edit_id="keep", session_id="s1", path="/a")
        rec2 = _build_record(edit_id="drop", session_id="s1", path="/b")
        log_a.record(rec1)
        log_a.record(rec2)

        removed = log_a.remove_record("drop")
        assert removed is True

        log_b = EditLog(storage_dir=storage)
        assert log_b.most_recent_for_path("s1", "/a") is not None
        assert log_b.most_recent_for_path("s1", "/b") is None


def test_reset_session_removes_disk_file():
    """reset_session must clear both in-memory AND on-disk state so a
    cleared session does not re-hydrate stale records after restart.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log_a = EditLog(storage_dir=storage)
        log_a.record(_build_record(edit_id="r", session_id="s_clear", path="/p"))
        assert (storage / "s_clear.json").exists()

        log_a.reset_session("s_clear")
        assert not (storage / "s_clear.json").exists()

        log_b = EditLog(storage_dir=storage)
        assert log_b.most_recent_for_path("s_clear", "/p") is None


def test_session_id_with_unsafe_chars_persists_safely():
    """A session_id carrying path-unsafe characters (colon / slash / backslash)
    must be encoded by ``_session_path`` so no path-traversal or filesystem-error
    occurs, and the record still round-trips through a fresh instance.

    Track-3 S2 note: the original example here was ``"chat:default.json"``, but
    S2 re-keyed the EditLog on ``chat_uuid`` and made the ``chat:<file>`` prefix a
    READ-side resolution SENTINEL (resolved exactly to the chat's minted uuid via
    ``resolve_chat_uuid``), so it is no longer a STORED key -- a record is never
    persisted under a ``chat:`` id by any production write path. This tripwire
    therefore guards the generic path-encoding safety it always meant to, using a
    non-sentinel unsafe id (the sentinel's exact-match resolution is covered by
    ``test_revert_session_id_normalization`` + ``test_s2_editlog_rekey``).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log = EditLog(storage_dir=storage)
        unsafe = "weird:id/with\\unsafe"          # colon + slash + backslash, NOT a chat: sentinel
        log.record(_build_record(edit_id="e", session_id=unsafe, path="/p"))

        # Confirm no path-traversal artifacts and file actually landed in storage
        files = list(storage.glob("*.json"))
        assert len(files) == 1
        assert files[0].parent == storage

        log_b = EditLog(storage_dir=storage)
        assert log_b.most_recent_for_path(unsafe, "/p") is not None


def test_atomic_write_does_not_leave_tmp_file_on_success():
    """Atomic-write contract: after a successful record(), no stray .tmp
    files remain in the storage directory.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log = EditLog(storage_dir=storage)
        log.record(_build_record(edit_id="a", session_id="s", path="/p"))

        tmp_files = list(storage.glob("*.tmp")) + list(storage.glob(".*.tmp"))
        assert tmp_files == [], f"Unexpected tmp residue: {tmp_files}"


def test_set_storage_dir_late_binds_singleton_storage():
    """The process singleton is constructed at import time before
    state.relay_dir is resolved. set_storage_dir is the late-bind hook.
    """
    log = EditLog()  # in-memory at first
    rec1 = _build_record(edit_id="early", session_id="s", path="/p")
    log.record(rec1)

    with tempfile.TemporaryDirectory() as tmpdir:
        storage = Path(tmpdir) / "edits"
        log.set_storage_dir(storage)
        # Persist after late-bind by writing a new record (the existing
        # record stays in-memory only; persistence kicks in for new writes).
        rec2 = _build_record(edit_id="late", session_id="s", path="/q")
        log.record(rec2)

        log_b = EditLog(storage_dir=storage)
        assert log_b.most_recent_for_path("s", "/q") is not None
        assert log_b.most_recent_for_path("s", "/q").edit_id == "late"
