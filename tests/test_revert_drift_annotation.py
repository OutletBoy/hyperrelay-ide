"""Unit tests for the shared preview drift-annotation helper (Track-3 S6c)."""
from __future__ import annotations

import pytest

from server.engine_rebuild.edit_log import compute_content_hash
from server.engine_rebuild.revert_engine_redux import (
    drift_skip_annotation,
    _SKIP_REASON_USER_EDITED,
    _SKIP_REASON_BINARY,
)


def test_drifted_text_file_is_user_edited(tmp_path):
    p = tmp_path / "code.py"
    p.write_text("user's newer edit\n", encoding="utf-8")
    ai_last_left = compute_content_hash("the AI's last-left content\n")
    will_skip, reason = drift_skip_annotation(str(p), ai_last_left)
    assert will_skip is True
    assert reason == _SKIP_REASON_USER_EDITED


def test_clean_file_not_skipped(tmp_path):
    content = "the AI's last-left content\n"
    p = tmp_path / "code.py"
    p.write_text(content, encoding="utf-8")
    will_skip, reason = drift_skip_annotation(str(p), compute_content_hash(content))
    assert will_skip is False
    assert reason is None


def test_binary_file_is_binary(tmp_path):
    p = tmp_path / "blob.bin"
    p.write_bytes(b"\x00\x01\x02\xff\xfe")
    will_skip, reason = drift_skip_annotation(str(p), compute_content_hash("anything"))
    assert will_skip is True
    assert reason == _SKIP_REASON_BINARY


def test_missing_baseline_cannot_verify(tmp_path):
    p = tmp_path / "code.py"
    p.write_text("content\n", encoding="utf-8")
    # Empty-string baseline (test fixtures default post_content_hash="") must
    # NOT false-drift -- can't-verify yields no annotation.
    assert drift_skip_annotation(str(p), "") == (False, None)
    assert drift_skip_annotation(str(p), None) == (False, None)


def test_deleted_file_never_user_edited(tmp_path):
    # File absent (user deleted out-of-band). Read failure -> advisory no-op,
    # NEVER "user_edited" (the reason-blind funnel guard).
    missing = str(tmp_path / "gone.py")
    will_skip, reason = drift_skip_annotation(missing, compute_content_hash("x\n"))
    assert will_skip is False
    assert reason is None


def test_invalid_utf8_past_probe_window_is_binary_not_crash(tmp_path):
    # >8192-byte file: first _BINARY_SCAN_BYTES bytes are valid UTF-8 (so the
    # _is_binary probe returns False), but invalid UTF-8 lies PAST the window.
    # The helper must NOT raise on raw.decode() -- it must degrade to
    # (True, "binary"). This MATCHES execute's _drift_check, which catches
    # UnicodeDecodeError and returns True (skip): preview/execute parity on the
    # exact file class. An unguarded decode would raise here (crashing the
    # advisory preview compute).
    p = tmp_path / "big_mostly_text.dat"
    p.write_bytes(b"a" * 20000 + b"\xff\xfe")
    will_skip, reason = drift_skip_annotation(str(p), compute_content_hash("anything"))
    assert will_skip is True
    assert reason == _SKIP_REASON_BINARY
