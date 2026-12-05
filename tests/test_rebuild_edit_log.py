"""Unit tests for the Rebuild engine edit-log foundation (Wave 3d-beta-i T1).

Covers:
    * FileEditRecord dataclass shape and immutability.
    * EditLog record / most_recent_for_path / all_records_for_session
      / remove_record / reset_session semantics.
    * Session and path isolation invariants.
    * compute_content_hash determinism and known-vector verification.
    * is_create=True semantics (pre_content="" + matching empty hash).

Each test instantiates a fresh EditLog directly to avoid the
process-level singleton's cross-test contamination. Helper fixtures
construct stable FileEditRecord instances with controllable timestamps
so ordering tests are deterministic.
"""
from __future__ import annotations

import hashlib
import time

import pytest

from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# Known SHA-256 of the empty string (RFC 6234 / publicly published vector).
EMPTY_HASH = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def _make_record(
    *,
    edit_id: str = "edit-1",
    session_id: str = "session-A",
    timestamp_iso: str = "2026-05-05T10:00:00+00:00",
    path: str = "/abs/file.py",
    operation: str = "edit",
    pre_content: str = "before",
    pre_content_hash: str | None = None,
    post_content_hash: str | None = None,
    is_create: bool = False,
) -> FileEditRecord:
    """Build a FileEditRecord with sane defaults; tests override fields."""
    if pre_content_hash is None:
        pre_content_hash = compute_content_hash(pre_content)
    if post_content_hash is None:
        post_content_hash = compute_content_hash("after")
    return FileEditRecord(
        edit_id=edit_id,
        session_id=session_id,
        timestamp_iso=timestamp_iso,
        path=path,
        operation=operation,
        pre_content=pre_content,
        pre_content_hash=pre_content_hash,
        post_content_hash=post_content_hash,
        is_create=is_create,
    )


# ---------------------------------------------------------------------------
# EditLog behavior tests
# ---------------------------------------------------------------------------


def test_record_then_most_recent_returns_recorded() -> None:
    log = EditLog()
    record = _make_record()
    log.record(record)

    out = log.most_recent_for_path("session-A", "/abs/file.py")
    assert out is not None
    assert out.edit_id == "edit-1"
    assert out.path == "/abs/file.py"


def test_multiple_records_same_path_most_recent_is_last_recorded() -> None:
    log = EditLog()
    first = _make_record(
        edit_id="edit-1", timestamp_iso="2026-05-05T10:00:00+00:00"
    )
    second = _make_record(
        edit_id="edit-2", timestamp_iso="2026-05-05T10:00:01+00:00"
    )
    log.record(first)
    log.record(second)

    out = log.most_recent_for_path("session-A", "/abs/file.py")
    assert out is not None
    assert out.edit_id == "edit-2"


def test_records_for_different_sessions_isolated() -> None:
    log = EditLog()
    log.record(_make_record(session_id="session-A"))

    out = log.most_recent_for_path("session-B", "/abs/file.py")
    assert out is None


def test_records_for_different_paths_in_same_session_isolated() -> None:
    log = EditLog()
    log.record(_make_record(path="/abs/path_a.py"))

    out = log.most_recent_for_path("session-A", "/abs/path_b.py")
    assert out is None


def test_all_records_for_session_ordered_oldest_first() -> None:
    log = EditLog()
    r1 = _make_record(
        edit_id="edit-1",
        timestamp_iso="2026-05-05T10:00:00+00:00",
        path="/abs/a.py",
    )
    r2 = _make_record(
        edit_id="edit-2",
        timestamp_iso="2026-05-05T10:00:01+00:00",
        path="/abs/b.py",
    )
    r3 = _make_record(
        edit_id="edit-3",
        timestamp_iso="2026-05-05T10:00:02+00:00",
        path="/abs/c.py",
    )
    log.record(r1)
    log.record(r2)
    log.record(r3)

    out = log.all_records_for_session("session-A")
    assert [r.edit_id for r in out] == ["edit-1", "edit-2", "edit-3"]


def test_remove_record_returns_true_when_found() -> None:
    log = EditLog()
    record = _make_record(edit_id="edit-X")
    log.record(record)

    assert log.remove_record("edit-X") is True
    assert log.most_recent_for_path("session-A", "/abs/file.py") is None


def test_remove_record_returns_false_when_absent() -> None:
    log = EditLog()
    assert log.remove_record("nonexistent_id") is False


def test_reset_session_clears_only_target_session() -> None:
    log = EditLog()
    log.record(_make_record(edit_id="A1", session_id="session-A"))
    log.record(_make_record(edit_id="B1", session_id="session-B"))

    log.reset_session("session-A")

    assert log.all_records_for_session("session-A") == []
    b_records = log.all_records_for_session("session-B")
    assert len(b_records) == 1
    assert b_records[0].edit_id == "B1"


# ---------------------------------------------------------------------------
# compute_content_hash tests
# ---------------------------------------------------------------------------


def test_compute_content_hash_deterministic() -> None:
    assert compute_content_hash("abc") == compute_content_hash("abc")
    assert compute_content_hash("abc") != compute_content_hash("abd")


def test_compute_content_hash_handles_empty_string() -> None:
    assert compute_content_hash("") == EMPTY_HASH


def test_compute_content_hash_handles_unicode() -> None:
    # Independently compute the expected SHA-256 of the UTF-8 encoding so
    # the assertion is anchored to a known vector, not a self-fulfilling
    # call to the function under test.
    expected = hashlib.sha256("hello".encode("utf-8")).hexdigest()
    expected_unicode = hashlib.sha256("hello".encode("utf-8")).hexdigest()
    # Use a string with a non-ASCII character to exercise the UTF-8 path.
    payload = "héllo"  # "héllo"
    expected_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()

    assert compute_content_hash("hello") == expected
    assert compute_content_hash("hello") == expected_unicode
    assert compute_content_hash(payload) == expected_payload
    # Sanity check: ASCII-only and Unicode strings produce different hashes.
    assert compute_content_hash("hello") != compute_content_hash(payload)


# ---------------------------------------------------------------------------
# is_create semantics
# ---------------------------------------------------------------------------


def test_record_with_is_create_true_pre_content_is_empty_string() -> None:
    log = EditLog()
    record = _make_record(
        edit_id="create-1",
        operation="write",
        pre_content="",
        pre_content_hash=compute_content_hash(""),
        post_content_hash=compute_content_hash("brand new"),
        is_create=True,
    )
    log.record(record)

    out = log.most_recent_for_path("session-A", "/abs/file.py")
    assert out is not None
    assert out.is_create is True
    assert out.pre_content == ""
    assert out.pre_content_hash == EMPTY_HASH


# ---------------------------------------------------------------------------
# Singleton + immutability sanity
# ---------------------------------------------------------------------------


def test_get_default_edit_log_returns_singleton() -> None:
    a = get_default_edit_log()
    b = get_default_edit_log()
    assert a is b
    # Reset the default singleton's view of the test session to avoid
    # cross-test pollution if a future test reaches into it.
    a.reset_session("__test_singleton_probe__")


def test_file_edit_record_is_frozen() -> None:
    record = _make_record()
    with pytest.raises(Exception):
        # Frozen dataclass MUST refuse field reassignment. Either
        # FrozenInstanceError (dataclasses) or AttributeError -- either is
        # acceptable; both are subclasses of Exception.
        record.path = "/some/other/path"  # type: ignore[misc]
