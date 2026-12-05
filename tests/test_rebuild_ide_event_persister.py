"""Tests for server.engine_rebuild.ide_event_persister.

These tests verify the ide_event persistence helper: appending structured
runtime-event messages to a chat JSON with atomic write semantics.

Each test uses a tmp_path fixture to isolate the chats directory.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild.ide_event_persister import persist_ide_event


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_chat(chat_path: Path, messages: list[dict]) -> None:
    """Write a messages list to a chat file."""
    chat_path.write_text(json.dumps(messages, indent=2), encoding="utf-8")


def _read_chat(chat_path: Path) -> list[dict]:
    # Track-3 S1b: writers mint the wrapped {chat_uuid, messages} envelope; read
    # through the chokepoint so these tests stay shape-agnostic on message content.
    return load_chat_messages(chat_path)[1]


# ---------------------------------------------------------------------------
# Test 1: appends to an empty chat file
# ---------------------------------------------------------------------------

def test_persist_ide_event_appends_to_chat(tmp_path):
    """An empty chat file gains exactly one message with the correct fields."""
    chat_file = "session1.json"
    chat_path = tmp_path / chat_file
    _write_chat(chat_path, [])

    msg_id = persist_ide_event(
        chat_filename=chat_file,
        event_type="revert",
        text="The file was reverted.",
        metadata={"path": "src/foo.py"},
        chats_dir=str(tmp_path),
    )

    assert msg_id is not None
    # sys_ on purpose: message-affordances.js hides the per-message actions
    # on sys_ ids (isEligibleHost) -- an IDE event is not a turn.
    assert msg_id.startswith("sys_")

    messages = _read_chat(chat_path)
    assert len(messages) == 1

    msg = messages[0]
    assert msg["id"] == msg_id
    assert msg["role"] == "ide_event"
    assert msg["ide_event_type"] == "revert"
    assert msg["author"] == "HyperRelay"
    assert msg["content"] == [{"type": "text", "text": "The file was reverted."}]
    assert msg["metadata"] == {"path": "src/foo.py"}
    assert "timestamp" in msg
    assert "turn_id" in msg


# ---------------------------------------------------------------------------
# Test 2: preserves existing messages, new one appended last
# ---------------------------------------------------------------------------

def test_persist_ide_event_preserves_existing_messages(tmp_path):
    """Existing messages are untouched; the new ide_event message lands last."""
    chat_file = "session2.json"
    chat_path = tmp_path / chat_file

    prior = [
        {"id": "msg_aaa", "role": "user", "content": [{"type": "text", "text": "Hello"}], "turn_id": 1},
        {"id": "msg_bbb", "role": "assistant", "content": [{"type": "text", "text": "Hi"}], "turn_id": 2},
        {"id": "msg_ccc", "role": "user", "content": [{"type": "text", "text": "Do something"}], "turn_id": 3},
    ]
    _write_chat(chat_path, prior)

    msg_id = persist_ide_event(
        chat_filename=chat_file,
        event_type="revert",
        text="Reverted last edit.",
        chats_dir=str(tmp_path),
    )

    assert msg_id is not None
    messages = _read_chat(chat_path)
    assert len(messages) == 4

    # First 3 messages unchanged
    for i, original in enumerate(prior):
        assert messages[i] == original

    # New message is last
    new_msg = messages[3]
    assert new_msg["id"] == msg_id
    assert new_msg["role"] == "ide_event"
    assert new_msg["ide_event_type"] == "revert"


# ---------------------------------------------------------------------------
# Test 3: turn_id derived from last message (NOT incremented)
# ---------------------------------------------------------------------------

def test_persist_ide_event_derives_turn_id_from_last(tmp_path):
    """The ide_event message inherits turn_id from the last message; it does NOT increment."""
    chat_file = "session3.json"
    chat_path = tmp_path / chat_file

    prior = [
        {"id": "msg_x", "role": "assistant", "turn_id": 5, "content": []},
    ]
    _write_chat(chat_path, prior)

    persist_ide_event(
        chat_filename=chat_file,
        event_type="revert",
        text="Reverted.",
        chats_dir=str(tmp_path),
    )

    messages = _read_chat(chat_path)
    assert messages[1]["turn_id"] == 5  # same as last message, NOT 6


# ---------------------------------------------------------------------------
# Test 4: returns None when chats_dir does not exist
# ---------------------------------------------------------------------------

def test_persist_ide_event_returns_none_on_missing_chats_dir(tmp_path):
    """When the specified chats directory does not exist, return None without raising."""
    nonexistent = str(tmp_path / "no_such_dir")

    result = persist_ide_event(
        chat_filename="session4.json",
        event_type="revert",
        text="Reverted.",
        chats_dir=nonexistent,
    )

    assert result is None


# ---------------------------------------------------------------------------
# Test 5: defensive metadata copy -- caller mutation does not affect stored data
# ---------------------------------------------------------------------------

def test_persist_ide_event_metadata_is_independent_dict(tmp_path):
    """Mutating the caller's metadata dict after the call does not alter the persisted file."""
    chat_file = "session5.json"
    chat_path = tmp_path / chat_file
    _write_chat(chat_path, [])

    caller_meta = {"path": "src/bar.py", "edit_id": "abc123"}

    persist_ide_event(
        chat_filename=chat_file,
        event_type="revert",
        text="Reverted bar.py.",
        metadata=caller_meta,
        chats_dir=str(tmp_path),
    )

    # Mutate the caller's dict AFTER the call
    caller_meta["extra_field"] = "injected"
    caller_meta["path"] = "CORRUPTED"

    # Persisted metadata must be unchanged
    messages = _read_chat(chat_path)
    stored_meta = messages[0]["metadata"]
    assert stored_meta == {"path": "src/bar.py", "edit_id": "abc123"}
    assert "extra_field" not in stored_meta


# ---------------------------------------------------------------------------
# Test 6: atomic write -- file unchanged when os.replace raises
# ---------------------------------------------------------------------------

def test_persist_ide_event_atomic_write(tmp_path):
    """If os.replace raises mid-write, the original chat file remains intact."""
    chat_file = "session6.json"
    chat_path = tmp_path / chat_file

    original_messages = [
        {"id": "msg_orig", "role": "user", "content": [{"type": "text", "text": "Keep me"}], "turn_id": 1}
    ]
    _write_chat(chat_path, original_messages)

    with patch("os.replace", side_effect=OSError("disk full")):
        result = persist_ide_event(
            chat_filename=chat_file,
            event_type="revert",
            text="This write will fail.",
            chats_dir=str(tmp_path),
        )

    assert result is None

    # Original file must be untouched
    messages = _read_chat(chat_path)
    assert messages == original_messages


# ===========================================================================
# Sprint 12 Wave 1A Task 1A-2: composite event_type support
# ===========================================================================
#
# The persister is opaque on event_type by design (Path A architectural
# choice -- documented in the module guide). These tests verify the three
# new Sprint 12 categories (`fork`, `rewind`, `fork_and_rewind`) round-trip
# through the helper with the composite metadata schema defined in
# spec Section 5.2: { scope, affected_files, discarded_messages }.
# Each axis may be null when its action did not run.


# ---------------------------------------------------------------------------
# TestForkOperation -- Variant 1: chat truncation only, files preserved
# ---------------------------------------------------------------------------

class TestForkOperation:
    """`event_type="fork"` persists with affected_files=None."""

    def test_fork_event_type_accepted(self, tmp_path):
        chat_file = "fork_session.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        composite_metadata = {
            "scope": "fork",
            "affected_files": None,
            "discarded_messages": {
                "user_count": 1,
                "ai_count": 1,
                "discard_from_index": 4,
            },
        }

        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="fork",
            text="fork at 2026-05-08T00:00:00Z\n- discarded 1 user + 1 assistant message (file state preserved)",
            metadata=composite_metadata,
            chats_dir=str(tmp_path),
        )

        assert msg_id is not None
        messages = _read_chat(chat_path)
        assert len(messages) == 1

        msg = messages[0]
        assert msg["role"] == "ide_event"
        assert msg["ide_event_type"] == "fork"
        assert msg["metadata"]["scope"] == "fork"
        assert msg["metadata"]["affected_files"] is None
        assert msg["metadata"]["discarded_messages"]["user_count"] == 1

    def test_fork_event_appends_after_existing_messages(self, tmp_path):
        chat_file = "fork_appended.json"
        chat_path = tmp_path / chat_file
        prior = [
            {"id": "msg_p", "role": "user", "content": [{"type": "text", "text": "Earlier"}], "turn_id": 7},
        ]
        _write_chat(chat_path, prior)

        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="fork",
            text="fork at 2026-05-08T00:00:00Z",
            metadata={"scope": "fork", "affected_files": None,
                      "discarded_messages": {"user_count": 0, "ai_count": 0, "discard_from_index": 1}},
            chats_dir=str(tmp_path),
        )

        messages = _read_chat(chat_path)
        assert len(messages) == 2
        assert messages[0] == prior[0]
        assert messages[1]["id"] == msg_id
        assert messages[1]["ide_event_type"] == "fork"
        # turn_id inherits from last existing message; ide_events do not advance.
        assert messages[1]["turn_id"] == 7


# ---------------------------------------------------------------------------
# TestRewindOperation -- Variant 2: file-only revert batch, chat preserved
# ---------------------------------------------------------------------------

class TestRewindOperation:
    """`event_type="rewind"` persists with discarded_messages=None."""

    def test_rewind_event_type_accepted(self, tmp_path):
        chat_file = "rewind_session.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        composite_metadata = {
            "scope": "rewind",
            "affected_files": [
                {"path": "src/foo.ts", "action": "edit", "diff_stats": {"added": 12, "removed": 3}},
                {"path": "src/bar.ts", "action": "delete", "diff_stats": None},
            ],
            "discarded_messages": None,
        }

        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="rewind",
            text=(
                "rewind at 2026-05-08T00:00:00Z\n"
                "- rolled back edit on src/foo.ts (+12 -3)\n"
                "- rolled back create of src/bar.ts (now deleted)\n"
                "(chat history preserved)"
            ),
            metadata=composite_metadata,
            chats_dir=str(tmp_path),
        )

        assert msg_id is not None
        messages = _read_chat(chat_path)
        msg = messages[0]
        assert msg["ide_event_type"] == "rewind"
        assert msg["metadata"]["scope"] == "rewind"
        assert msg["metadata"]["discarded_messages"] is None
        assert len(msg["metadata"]["affected_files"]) == 2
        assert msg["metadata"]["affected_files"][0]["path"] == "src/foo.ts"

    def test_rewind_with_empty_affected_files_list(self, tmp_path):
        # A rewind invoked at an index with no in-range edits is unusual but
        # legal at the persistence layer; the route gates that case at
        # preview time. The persister stores whatever the caller passes.
        chat_file = "rewind_empty.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="rewind",
            text="rewind at 2026-05-08T00:00:00Z\n(no file ops in range)",
            metadata={"scope": "rewind", "affected_files": [], "discarded_messages": None},
            chats_dir=str(tmp_path),
        )

        assert msg_id is not None
        msg = _read_chat(chat_path)[0]
        assert msg["metadata"]["affected_files"] == []


# ---------------------------------------------------------------------------
# TestForkAndRewindOperation -- Variant 3: combined chat truncation + revert
# ---------------------------------------------------------------------------

class TestForkAndRewindOperation:
    """`event_type="fork_and_rewind"` persists with both axes populated."""

    def test_fork_and_rewind_event_type_accepted(self, tmp_path):
        chat_file = "far_session.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        composite_metadata = {
            "scope": "fork_and_rewind",
            "affected_files": [
                {"path": "src/foo.ts", "action": "edit", "diff_stats": {"added": 12, "removed": 3}},
                {"path": "src/bar.ts", "action": "delete", "diff_stats": None},
            ],
            "discarded_messages": {
                "user_count": 1,
                "ai_count": 1,
                "discard_from_index": 4,
            },
        }

        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="fork_and_rewind",
            text=(
                "fork_and_rewind at 2026-05-08T00:00:00Z\n"
                "- rolled back edit on src/foo.ts (+12 -3)\n"
                "- rolled back create of src/bar.ts (now deleted)\n"
                "- discarded 1 user + 1 assistant message"
            ),
            metadata=composite_metadata,
            chats_dir=str(tmp_path),
        )

        assert msg_id is not None
        messages = _read_chat(chat_path)
        msg = messages[0]
        assert msg["ide_event_type"] == "fork_and_rewind"
        assert msg["metadata"]["scope"] == "fork_and_rewind"
        assert msg["metadata"]["affected_files"] is not None
        assert msg["metadata"]["discarded_messages"] is not None
        assert msg["metadata"]["discarded_messages"]["discard_from_index"] == 4

    def test_fork_and_rewind_round_trip_byte_identical(self, tmp_path):
        # The metadata dict the caller passes must round-trip through JSON
        # without any field reorder or value coercion. Composite payloads
        # are read back verbatim by the renderer and by Wave 2 frontend
        # log inspection -- byte-identity is the contract.
        chat_file = "far_roundtrip.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        original = {
            "scope": "fork_and_rewind",
            "affected_files": [
                {"path": "a.py", "action": "edit", "diff_stats": {"added": 1, "removed": 0}},
            ],
            "discarded_messages": {"user_count": 2, "ai_count": 2, "discard_from_index": 0},
        }

        persist_ide_event(
            chat_filename=chat_file,
            event_type="fork_and_rewind",
            text="far",
            metadata=original,
            chats_dir=str(tmp_path),
        )

        stored = _read_chat(chat_path)[0]["metadata"]
        assert stored == original


# ---------------------------------------------------------------------------
# TestRevertOperationRegression -- existing per-card path UNCHANGED
# ---------------------------------------------------------------------------

class TestRevertOperationRegression:
    """The existing `event_type="revert"` callsite at engine_rebuild_revert.py
    line 433 must continue to work identically after Sprint 12 changes."""

    def test_revert_event_type_unchanged(self, tmp_path):
        chat_file = "revert_regression.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        # This is the exact shape engine_rebuild_revert.py emits today.
        msg_id = persist_ide_event(
            chat_filename=chat_file,
            event_type="revert",
            text="The file src/foo.py was reverted.",
            metadata={"path": "src/foo.py", "edit_id": "edit_abc123"},
            chats_dir=str(tmp_path),
        )

        assert msg_id is not None
        msg = _read_chat(chat_path)[0]
        assert msg["role"] == "ide_event"
        assert msg["ide_event_type"] == "revert"
        assert msg["metadata"] == {"path": "src/foo.py", "edit_id": "edit_abc123"}

    def test_revert_metadata_is_not_composite_shape(self, tmp_path):
        # Existing per-card revert events do NOT carry the new composite
        # keys (scope / affected_files / discarded_messages). The persister
        # must not inject them. Backward compat with chats persisted before
        # Sprint 12 hinges on this.
        chat_file = "revert_no_composite.json"
        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        persist_ide_event(
            chat_filename=chat_file,
            event_type="revert",
            text="reverted",
            metadata={"path": "src/baz.py"},
            chats_dir=str(tmp_path),
        )

        stored_meta = _read_chat(chat_path)[0]["metadata"]
        assert "scope" not in stored_meta
        assert "affected_files" not in stored_meta
        assert "discarded_messages" not in stored_meta


# ---------------------------------------------------------------------------
# TestRendererCompatibility -- verify _load_chat_history accepts new event_types
# ---------------------------------------------------------------------------
#
# The renderer at server/routes/stream_request_parser.py:201 routes on
# `role == "ide_event"`, NOT on `ide_event_type`. New event categories
# therefore render through the same `[HyperRelay -- IDE event]:` user-prefix
# branch unchanged. This integration probe persists synthetic events of each
# new category and runs them through `_load_chat_history`, asserting the
# rendered output contains the prefix and the event body.

class TestRendererCompatibility:
    """End-to-end probe: persisted composite events render correctly without
    any modification to stream_request_parser._load_chat_history."""

    def _run_renderer(self, tmp_path, chat_file, event_type, text, metadata):
        """Persist an event then invoke _load_chat_history against the file.

        The renderer reads from `state.chats_dir` directly (no chats_dir
        parameter), so the test patches state.chats_dir to point at tmp_path
        for the duration of the load.
        """
        from server.routes import stream_request_parser

        chat_path = tmp_path / chat_file
        _write_chat(chat_path, [])

        persist_ide_event(
            chat_filename=chat_file,
            event_type=event_type,
            text=text,
            metadata=metadata,
            chats_dir=str(tmp_path),
        )

        with patch.object(stream_request_parser.state, "chats_dir", str(tmp_path)):
            rendered = stream_request_parser._load_chat_history(
                chat_file, target_agent_id="any_agent"
            )

        return rendered

    def test_fork_event_renders_with_ide_event_prefix(self, tmp_path):
        rendered = self._run_renderer(
            tmp_path,
            chat_file="fork_render.json",
            event_type="fork",
            text="fork at 2026-05-08T00:00:00Z\n- discarded 1 user + 1 assistant message",
            metadata={"scope": "fork", "affected_files": None,
                      "discarded_messages": {"user_count": 1, "ai_count": 1, "discard_from_index": 0}},
        )

        assert len(rendered) == 1
        assert rendered[0]["role"] == "user"
        assert "[HyperRelay -- IDE event]:" in rendered[0]["content"]
        assert "fork at 2026-05-08T00:00:00Z" in rendered[0]["content"]

    def test_rewind_event_renders_with_ide_event_prefix(self, tmp_path):
        rendered = self._run_renderer(
            tmp_path,
            chat_file="rewind_render.json",
            event_type="rewind",
            text="rewind at 2026-05-08T00:00:00Z\n- rolled back edit on src/foo.ts (+12 -3)",
            metadata={"scope": "rewind",
                      "affected_files": [{"path": "src/foo.ts", "action": "edit",
                                          "diff_stats": {"added": 12, "removed": 3}}],
                      "discarded_messages": None},
        )

        assert len(rendered) == 1
        assert rendered[0]["role"] == "user"
        assert "[HyperRelay -- IDE event]:" in rendered[0]["content"]
        assert "rolled back edit on src/foo.ts" in rendered[0]["content"]

    def test_fork_and_rewind_event_renders_with_ide_event_prefix(self, tmp_path):
        rendered = self._run_renderer(
            tmp_path,
            chat_file="far_render.json",
            event_type="fork_and_rewind",
            text=(
                "fork_and_rewind at 2026-05-08T00:00:00Z\n"
                "- rolled back edit on src/foo.ts (+12 -3)\n"
                "- discarded 1 user + 1 assistant message"
            ),
            metadata={"scope": "fork_and_rewind",
                      "affected_files": [{"path": "src/foo.ts", "action": "edit",
                                          "diff_stats": {"added": 12, "removed": 3}}],
                      "discarded_messages": {"user_count": 1, "ai_count": 1, "discard_from_index": 0}},
        )

        assert len(rendered) == 1
        assert rendered[0]["role"] == "user"
        assert "[HyperRelay -- IDE event]:" in rendered[0]["content"]
        assert "fork_and_rewind at 2026-05-08T00:00:00Z" in rendered[0]["content"]

    def test_revert_event_still_renders_unchanged(self, tmp_path):
        # Regression probe: pre-Sprint-12 revert events keep rendering through
        # the same branch. This is the proof that the renderer routes on
        # `role`, not on `ide_event_type`.
        rendered = self._run_renderer(
            tmp_path,
            chat_file="revert_render.json",
            event_type="revert",
            text="The file src/foo.py was reverted.",
            metadata={"path": "src/foo.py", "edit_id": "abc"},
        )

        assert len(rendered) == 1
        assert rendered[0]["role"] == "user"
        assert "[HyperRelay -- IDE event]:" in rendered[0]["content"]
        assert "src/foo.py" in rendered[0]["content"]
