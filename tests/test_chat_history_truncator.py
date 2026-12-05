"""Tests for server.engine_rebuild.chat_history_truncator.

Covers the public `truncate` function across happy-path, idempotency,
backup-sidecar correctness, atomicity under simulated rename failure,
and the spec-listed edge cases (index 0, index = last, index out of
bounds, negative index, missing file, malformed JSON).

Each test uses tmp_path to isolate the chat directory.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild.chat_history_truncator import truncate


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_chat(tmp_path: Path, count: int) -> Path:
    """Create a chat JSON file with ``count`` synthetic messages and return its path."""
    chat_path = tmp_path / "session.json"
    messages = [
        {"id": f"msg_{i:03d}", "role": "user" if i % 2 == 0 else "assistant",
         "content": [{"type": "text", "text": f"message {i}"}]}
        for i in range(count)
    ]
    chat_path.write_text(json.dumps(messages, indent=2), encoding="utf-8")
    return chat_path


def _read_chat(chat_path: Path) -> list[dict]:
    # Track-3 S1b: the truncator now mints the wrapped envelope; read through the
    # chokepoint so these tests stay shape-agnostic on message content.
    return load_chat_messages(chat_path)[1]


def _list_backups(chat_dir: Path) -> list[Path]:
    return sorted(chat_dir.glob(".fork-backup-*.json"))


# ---------------------------------------------------------------------------
# Happy-path truncation
# ---------------------------------------------------------------------------

def test_truncate_at_middle_index_retains_prefix(tmp_path):
    """Truncating at index 4 of a 10-message chat retains messages 0..4 (5 msgs)."""
    chat_path = _make_chat(tmp_path, 10)

    result = truncate(str(chat_path), retain_through_index=4)

    assert result["retained_count"] == 5
    assert result["discarded_count"] == 5
    assert result["backup_path"] != ""

    remaining = _read_chat(chat_path)
    assert len(remaining) == 5
    assert remaining[0]["id"] == "msg_000"
    assert remaining[-1]["id"] == "msg_004"


def test_truncate_at_index_zero_keeps_only_first_message(tmp_path):
    """Edge case: index 0 retains exactly one message; rest discarded."""
    chat_path = _make_chat(tmp_path, 5)

    result = truncate(str(chat_path), retain_through_index=0)

    assert result["retained_count"] == 1
    assert result["discarded_count"] == 4

    remaining = _read_chat(chat_path)
    assert len(remaining) == 1
    assert remaining[0]["id"] == "msg_000"


def test_truncate_at_last_index_is_no_op(tmp_path):
    """Edge case: index = last index produces no-op (no discards, no backup written)."""
    chat_path = _make_chat(tmp_path, 7)

    result = truncate(str(chat_path), retain_through_index=6)

    assert result["retained_count"] == 7
    assert result["discarded_count"] == 0
    assert result["backup_path"] == ""

    remaining = _read_chat(chat_path)
    assert len(remaining) == 7
    # No backup sidecar for no-op truncation.
    assert _list_backups(tmp_path) == []


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

def test_truncate_is_idempotent_on_repeated_call(tmp_path):
    """Two calls with the same retain_through_index produce identical chat state.

    First call truncates 10 -> 5 messages. After truncation, retain_through_index=4
    is now the last message, so the second call is a no-op (returns
    discarded_count=0, no new backup written).
    """
    chat_path = _make_chat(tmp_path, 10)

    first = truncate(str(chat_path), retain_through_index=4)
    state_after_first = _read_chat(chat_path)
    backups_after_first = _list_backups(tmp_path)

    second = truncate(str(chat_path), retain_through_index=4)
    state_after_second = _read_chat(chat_path)
    backups_after_second = _list_backups(tmp_path)

    assert first["discarded_count"] == 5
    assert second["discarded_count"] == 0
    assert second["backup_path"] == ""
    assert state_after_first == state_after_second
    # Second call did NOT create another backup sidecar.
    assert backups_after_first == backups_after_second


# ---------------------------------------------------------------------------
# Backup sidecar
# ---------------------------------------------------------------------------

def test_backup_sidecar_contains_discarded_suffix(tmp_path):
    """The .fork-backup-*.json sidecar holds exactly the discarded messages."""
    chat_path = _make_chat(tmp_path, 10)

    result = truncate(str(chat_path), retain_through_index=4)

    backup_path = Path(result["backup_path"])
    assert backup_path.exists()
    assert backup_path.parent == chat_path.parent
    assert backup_path.name.startswith(".fork-backup-")
    assert backup_path.name.endswith(".json")

    backup_content = json.loads(backup_path.read_text(encoding="utf-8"))
    assert len(backup_content) == 5
    assert backup_content[0]["id"] == "msg_005"
    assert backup_content[-1]["id"] == "msg_009"


def test_backup_filename_carries_iso8601_timestamp(tmp_path):
    """Sidecar filename includes a sortable timestamp for forensic ordering."""
    chat_path = _make_chat(tmp_path, 6)

    result = truncate(str(chat_path), retain_through_index=2)

    backup_path = Path(result["backup_path"])
    # Strip prefix/suffix to recover the timestamp segment.
    middle = backup_path.name[len(".fork-backup-"):-len(".json")]
    # Format: YYYYMMDDTHHMMSS<microseconds>Z (UTC).
    assert "T" in middle
    assert middle.endswith("Z")
    assert len(middle) >= 16  # YYYYMMDDTHHMMSS plus at least one micro digit + Z


# ---------------------------------------------------------------------------
# Atomicity under simulated mid-write crash
# ---------------------------------------------------------------------------

def test_atomic_write_failure_leaves_chat_intact(tmp_path):
    """If os.replace fails during the truncated-chat write, original chat is untouched.

    The backup sidecar may have been written successfully before the chat
    rewrite was attempted; that is acceptable -- preservation favored over
    cleanliness.
    """
    chat_path = _make_chat(tmp_path, 8)
    original_content = _read_chat(chat_path)

    # Patch os.replace to fail only on the chat-file rename. The first
    # os.replace call writes the backup sidecar (succeeds); the second
    # rewrites the chat file (we force it to fail).
    real_replace = __import__("os").replace
    call_count = {"n": 0}

    def selective_failure(src, dst):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise OSError("simulated mid-write crash")
        real_replace(src, dst)

    # Track-3 S1a.2b: the truncated-chat write now routes through the
    # server.core.chat_io chokepoint (save_chat_messages), so its os.replace
    # lives in chat_io. The sidecar write still uses the truncator's module-local
    # _atomic_write_json (truncator.os.replace) and succeeds first; patching the
    # chokepoint's os.replace makes the chat rewrite fail after the sidecar lands.
    with patch("server.core.chat_io.os.replace", side_effect=OSError("simulated mid-write crash")):
        with pytest.raises(OSError, match="simulated mid-write crash"):
            truncate(str(chat_path), retain_through_index=3)

    # Original chat file MUST be intact.
    assert _read_chat(chat_path) == original_content


def test_backup_write_failure_leaves_chat_intact(tmp_path):
    """If the backup sidecar write fails first, chat file is never rewritten."""
    chat_path = _make_chat(tmp_path, 8)
    original_content = _read_chat(chat_path)

    with patch(
        "server.engine_rebuild.chat_history_truncator.os.replace",
        side_effect=OSError("backup write failed"),
    ):
        with pytest.raises(OSError, match="backup write failed"):
            truncate(str(chat_path), retain_through_index=3)

    # Chat untouched.
    assert _read_chat(chat_path) == original_content
    # No backup sidecar persisted (the temp file is cleaned up).
    assert _list_backups(tmp_path) == []


# ---------------------------------------------------------------------------
# Edge cases: invalid input
# ---------------------------------------------------------------------------

def test_index_out_of_bounds_raises_indexerror(tmp_path):
    """Index >= len(messages) raises IndexError; chat untouched."""
    chat_path = _make_chat(tmp_path, 3)
    original_content = _read_chat(chat_path)

    with pytest.raises(IndexError, match="out of range"):
        truncate(str(chat_path), retain_through_index=3)

    assert _read_chat(chat_path) == original_content


def test_negative_index_raises_indexerror(tmp_path):
    """Negative indexes are rejected; Python's negative-index semantics are not supported."""
    chat_path = _make_chat(tmp_path, 5)
    original_content = _read_chat(chat_path)

    with pytest.raises(IndexError, match="non-negative"):
        truncate(str(chat_path), retain_through_index=-1)

    assert _read_chat(chat_path) == original_content


def test_empty_chat_raises_indexerror(tmp_path):
    """An empty chat list cannot be truncated at any non-negative index."""
    chat_path = tmp_path / "empty.json"
    chat_path.write_text("[]", encoding="utf-8")

    with pytest.raises(IndexError, match="out of range"):
        truncate(str(chat_path), retain_through_index=0)


def test_missing_chat_file_raises_filenotfounderror(tmp_path):
    chat_path = tmp_path / "absent.json"
    with pytest.raises(FileNotFoundError):
        truncate(str(chat_path), retain_through_index=0)


def test_malformed_json_raises(tmp_path):
    # Track-3 S1a.2b: the read now routes through load_chat_messages(strict=True),
    # which re-raises a decode failure as a plain ValueError (json.JSONDecodeError
    # is itself a ValueError subclass). The refuse-on-malformed contract holds;
    # the exception type widens from JSONDecodeError to ValueError.
    chat_path = tmp_path / "bad.json"
    chat_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        truncate(str(chat_path), retain_through_index=0)


def test_top_level_not_list_raises_valueerror(tmp_path):
    # Track-3 S1a.2b: under the wrapped-envelope format, ``{"messages": []}`` is a
    # VALID (empty) wrapped chat, not malformed -- so the obsolete fixture is
    # replaced by a genuinely-malformed top-level value (a dict that is neither a
    # list nor a {chat_uuid, messages} envelope), which strict=True still refuses.
    chat_path = tmp_path / "wrongshape.json"
    chat_path.write_text('{"role": "not a chat"}', encoding="utf-8")
    with pytest.raises(ValueError, match="envelope"):
        truncate(str(chat_path), retain_through_index=0)


# ---------------------------------------------------------------------------
# Return-value contract
# ---------------------------------------------------------------------------

def test_return_dict_keys_present(tmp_path):
    """The return dict carries exactly the three documented keys."""
    chat_path = _make_chat(tmp_path, 5)

    result = truncate(str(chat_path), retain_through_index=2)

    assert set(result.keys()) == {"retained_count", "discarded_count", "backup_path"}
    assert isinstance(result["retained_count"], int)
    assert isinstance(result["discarded_count"], int)
    assert isinstance(result["backup_path"], str)


# ---------------------------------------------------------------------------
# Bytes, not text (compaction spec M-5 / C22; slice C-2)
# ---------------------------------------------------------------------------

def _expected_bytes(payload) -> bytes:
    """The one byte form every chat write must produce, on every platform."""
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def test_truncate_writes_lf_bytes_on_windows(tmp_path):
    """The truncated chat AND its backup sidecar are LF-only UTF-8 bytes.

    Text mode on Windows turned every '\n' of the indented JSON into '\r\n',
    so a chat's bytes depended on the machine that wrote it and a revert could
    not reproduce an earlier sha256. The positive arm asserts the exact bytes;
    the negative arm proves the probe sees a CRLF when one is there.
    """
    chat_path = _make_chat(tmp_path, 6)
    # A non-ASCII value must survive as raw UTF-8 (ensure_ascii=False).
    messages = _read_chat(chat_path)
    messages[1]["content"][0]["text"] = "caf\u00e9 \u2014 \u65e5\u672c"
    chat_path.write_text(json.dumps(messages, indent=2), encoding="utf-8")

    result = truncate(str(chat_path), retain_through_index=2)

    chat_uuid, retained = load_chat_messages(chat_path)
    chat_bytes = chat_path.read_bytes()
    assert b"\r\n" not in chat_bytes
    assert chat_bytes == _expected_bytes({"chat_uuid": chat_uuid, "messages": retained})
    assert "caf\u00e9".encode("utf-8") in chat_bytes

    backup_bytes = Path(result["backup_path"]).read_bytes()
    assert b"\r\n" not in backup_bytes
    assert backup_bytes == _expected_bytes(json.loads(backup_bytes.decode("utf-8")))

    # Negative arm: the same probe on a CRLF file reports it.
    crlf = tmp_path / "crlf.json"
    crlf.write_bytes(chat_bytes.replace(b"\n", b"\r\n"))
    assert b"\r\n" in crlf.read_bytes()
    assert crlf.read_bytes() != _expected_bytes({"chat_uuid": chat_uuid, "messages": retained})


def test_save_chat_messages_writes_lf_bytes_and_leaves_no_temp_on_failure(tmp_path):
    """chat_io.save_chat_messages writes the same LF bytes; a value that cannot
    be encoded fails the write with the old chat intact and no temp file left."""
    from server.core.chat_io import save_chat_messages

    chat_path = tmp_path / "c.json"
    messages = [{"id": "m1", "sender": "User", "message": "line one\nline two"}]
    save_chat_messages(chat_path, "u-1", messages)
    before = chat_path.read_bytes()
    assert before == _expected_bytes({"chat_uuid": "u-1", "messages": messages})
    assert b"\r\n" not in before

    # A lone surrogate cannot be UTF-8 encoded: the write fails (as it did in
    # text mode) and nothing changes on disk.
    with pytest.raises(UnicodeEncodeError):
        save_chat_messages(chat_path, "u-1", [{"id": "m2", "message": "\ud800"}])
    assert chat_path.read_bytes() == before
    assert list(tmp_path.glob("*.tmp")) == []
