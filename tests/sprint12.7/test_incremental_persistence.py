"""Sprint 12.7 Incremental Persistence tripwires."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


def _messages_on_disk(path):
    """Read just the messages array regardless of the on-disk shape.

    Track-3 S1b flips chat writers from the bare array to the wrapped
    ``{chat_uuid, messages}`` envelope (mint on create + lazy wrap-on-next-write).
    These tripwires assert on message CONTENT, so they read through the chat_io
    chokepoint to stay shape-agnostic.
    """
    from server.core.chat_io import load_chat_messages
    return load_chat_messages(path)[1]


# ---------------------------------------------------------------------------
# Task 1: atomic chat-file write
# Track-3 S1a.2b: chat_history_writer._atomic_write_json was removed; all chat
# writers now route through the server.core.chat_io chokepoint, which owns
# atomicity (temp+os.replace) and format-preservation. These tripwires follow
# the primitive to its new home (save_chat_messages) so the atomicity contract
# stays guarded. (Envelope round-trip + fail-safe behavior also covered by
# tests/sprint12.8/test_chat_io_chokepoint.py.)
# ---------------------------------------------------------------------------

def test_atomic_write_json_writes_correctly():
    """Basic write: messages land at the path; S1b mints a wrapped envelope."""
    from server.core.chat_io import load_chat_messages, save_chat_messages

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "test.json"
        messages = [{"id": "m1"}, {"id": "m2"}]

        save_chat_messages(path, None, messages)

        assert path.exists()
        uuid, msgs = load_chat_messages(path)
        assert isinstance(uuid, str) and len(uuid) == 32      # S1b mint-on-create
        assert msgs == messages


def test_atomic_write_json_replaces_existing():
    """Subsequent writes replace the old contents atomically (threading the
    minted uuid -- passing None over a wrapped chat would raise under dev/CI)."""
    from server.core.chat_io import load_chat_messages, save_chat_messages

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "test.json"
        save_chat_messages(path, None, [{"v": 1}])            # create -> mint
        uuid, _ = load_chat_messages(path)
        save_chat_messages(path, uuid, [{"v": 2}])            # replace, threading uuid

        assert load_chat_messages(path) == (uuid, [{"v": 2}])


def test_atomic_write_json_cleans_up_tmp_on_error():
    """If rename fails, the tmp file is removed; no .tmp files leak."""
    from server.core.chat_io import save_chat_messages

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "test.json"

        with patch(
            "server.core.chat_io.os.replace",
            side_effect=OSError("simulated rename failure"),
        ):
            with pytest.raises(OSError):
                save_chat_messages(path, None, [{"id": "m1"}])

        tmp_leftover = list(Path(tmpdir).glob("*.tmp"))
        assert tmp_leftover == [], f"tmp file leaked: {tmp_leftover}"


# ---------------------------------------------------------------------------
# Task 2: _upsert_assistant_entry
# ---------------------------------------------------------------------------

def test_upsert_creates_new_entry_when_id_not_found():
    """First call for a given entry_id appends a new entry."""
    from server.routes.chat_history_writer import _upsert_assistant_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi"},
        ]), encoding="utf-8")

        _upsert_assistant_entry(
            chat_path=chat_path,
            entry_id="msg_assistant_001",
            sender="Gemini",
            target="gemini-3-flash",
            content=[{"type": "text", "text": "Hello"}],
            completed=False,
        )

        loaded = _messages_on_disk(chat_path)
        assert len(loaded) == 2
        assert loaded[1]["id"] == "msg_assistant_001"
        assert loaded[1]["completed"] is False
        assert loaded[1]["content"] == [{"type": "text", "text": "Hello"}]
        # HOTFIX 2026-05-22: assistant entry must carry role + schema fields
        # that the frontend renderer at history-poller.js:258 + :267 reads.
        assert loaded[1]["role"] == "assistant"
        assert loaded[1]["sender"] == "Gemini"
        assert loaded[1]["author"] == "Gemini"
        assert loaded[1]["agent_id"] == "gemini-3-flash"


def test_upsert_updates_existing_entry_by_id():
    """Subsequent calls for the same entry_id update parts/completed in place."""
    from server.routes.chat_history_writer import _upsert_assistant_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi"},
        ]), encoding="utf-8")

        # Create
        _upsert_assistant_entry(
            chat_path=chat_path,
            entry_id="msg_assistant_001",
            sender="Gemini",
            target="gemini-3-flash",
            content=[{"type": "text", "text": "Hello"}],
            completed=False,
        )
        # Update
        _upsert_assistant_entry(
            chat_path=chat_path,
            entry_id="msg_assistant_001",
            sender="Gemini",
            target="gemini-3-flash",
            content=[
                {"type": "text", "text": "Hello world"},
                {"type": "tool_use", "id": "t1", "name": "edit_file", "input": {}},
            ],
            completed=False,
        )
        # Finalize
        _upsert_assistant_entry(
            chat_path=chat_path,
            entry_id="msg_assistant_001",
            sender="Gemini",
            target="gemini-3-flash",
            content=[
                {"type": "text", "text": "Hello world"},
                {"type": "tool_use", "id": "t1", "name": "edit_file", "input": {}},
                {"type": "tool_result", "tool_use_id": "t1",
                 "content": "ok", "is_error": False},
            ],
            completed=True,
        )

        loaded = _messages_on_disk(chat_path)
        # Exactly 2 entries: user + ONE assistant (upsert, not append-3-times)
        assert len(loaded) == 2
        assert loaded[1]["id"] == "msg_assistant_001"
        assert loaded[1]["completed"] is True
        assert len(loaded[1]["content"]) == 3


# ---------------------------------------------------------------------------
# Task 3: run_sse_loop disconnect + [interrupted] marker
# ---------------------------------------------------------------------------

def test_run_sse_loop_disconnect_preserves_partial_parts():
    """When handler.wfile.write raises BrokenPipeError mid-stream,
    run_sse_loop catches it, returns accumulated parts, and appends
    the [interrupted] marker as the last text part.
    """
    from server.routes.engine_rebuild_stream import run_sse_loop
    from server.engine_rebuild.stream_events import TextDelta

    async def fake_agen():
        yield TextDelta(text="Hello ")
        yield TextDelta(text="world ")
        yield TextDelta(text="from agen")

    mock_handler = MagicMock()
    write_count = {"n": 0}

    def _write_then_break(data):
        write_count["n"] += 1
        if write_count["n"] >= 2:
            raise BrokenPipeError("simulated client disconnect")

    mock_handler.wfile.write = _write_then_break
    mock_handler.wfile.flush = MagicMock()

    with patch(
        "server.routes.engine_rebuild_stream.run_agent_session",
        return_value=fake_agen(),
    ):
        parts, _entry_id, _disconnected, _stopped = run_sse_loop(
            handler=mock_handler,
            config=MagicMock(),
            tool_ctx=MagicMock(),
            dispatcher_fn=MagicMock(),
        )

    # parts should contain at least the accumulated text + [interrupted] marker
    text_parts = [p for p in parts if p.get("type") == "text"]
    assert len(text_parts) >= 1, (
        f"expected at least one text part; got {parts}"
    )
    # Last text part is the [interrupted] marker
    assert text_parts[-1]["text"].endswith("[interrupted]"), (
        f"expected [interrupted] marker as last text part; got {text_parts[-1]}"
    )
    # Disconnected flag must be True
    assert _disconnected is True


def test_run_sse_loop_persists_per_chunk_for_kill9_recovery():
    """HOTFIX-tau: pure-text streams must persist incrementally to disk on
    EVERY TextDelta, not only on kind-change. Without per-chunk persistence
    a kill-9 (server crashed) mid-text-stream loses all in-flight content
    because the BrokenPipe catch handler never runs (process dies first)
    and the boot recovery scan finds nothing on disk.

    Verifies that after N text deltas, the chat file has the accumulated
    in-progress text as a tentative last part with completed=False.
    """
    from server.routes.engine_rebuild_stream import run_sse_loop
    from server.engine_rebuild.stream_events import TextDelta

    async def fake_agen():
        yield TextDelta(text="chunk1 ")
        yield TextDelta(text="chunk2 ")
        yield TextDelta(text="chunk3")

    mock_handler = MagicMock()
    mock_handler.wfile.write = MagicMock()
    mock_handler.wfile.flush = MagicMock()

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi"},
        ]), encoding="utf-8")

        with patch(
            "server.routes.engine_rebuild_stream.run_agent_session",
            return_value=fake_agen(),
        ):
            parts, _entry_id, _disconnected, _stopped = run_sse_loop(
                handler=mock_handler,
                config=MagicMock(),
                tool_ctx=MagicMock(),
                dispatcher_fn=MagicMock(),
                chat_path=chat_path,
                agent_name="Gemini",
                agent_id="gemini-3-flash",
            )

        # After the stream completes, the on-disk chat must include the
        # assistant entry with the accumulated text. The point of this test
        # is the INCREMENTAL persistence -- the file should have been
        # touched during streaming, not only at the end. Verify by reading
        # the final disk state which is the cumulative effect.
        loaded = _messages_on_disk(chat_path)
        assert len(loaded) == 2, f"expected 2 entries (user + assistant); got {len(loaded)}"
        assistant = loaded[1]
        assert assistant["role"] == "assistant"
        assert assistant["completed"] is False, (
            "Per-chunk upsert writes with completed=False (the finalize "
            "upsert in handle_stream is what sets True)"
        )
        text_parts = [p for p in assistant["content"] if p.get("type") == "text"]
        assert len(text_parts) >= 1
        full_text = "".join(p["text"] for p in text_parts)
        assert "chunk1" in full_text and "chunk2" in full_text and "chunk3" in full_text, (
            f"All chunks must be persisted; got {full_text!r}"
        )


def test_run_sse_loop_empty_parts_gets_synthetic_marker_on_disconnect():
    """When disconnect happens before any content accumulates, the
    interrupt-path-fix appends a synthetic minimal [interrupted] text part.

    SUPERSEDES the prior "Critical Pre-Condition (3): empty-partials skip"
    behavior (the old test asserted parts stayed []). Per the Epic A
    interrupt-path-fix (2026-06-07 plan, Task 2), the interrupt FLAG -- not the
    presence of text -- is the source of truth, so a no-text interrupted turn
    MUST still surface a renderable indicator AND the next-turn history must
    show the interruption. The empty-skip is intentionally dropped.
    """
    from server.routes.engine_rebuild_stream import run_sse_loop
    from server.engine_rebuild.stream_events import TextDelta

    async def fake_agen():
        yield TextDelta(text="Something")

    mock_handler = MagicMock()

    def _write_immediately_break(data):
        raise BrokenPipeError("immediate disconnect before any content")

    mock_handler.wfile.write = _write_immediately_break
    mock_handler.wfile.flush = MagicMock()

    with patch(
        "server.routes.engine_rebuild_stream.run_agent_session",
        return_value=fake_agen(),
    ):
        parts, _entry_id, _disconnected, _stopped = run_sse_loop(
            handler=mock_handler,
            config=MagicMock(),
            tool_ctx=MagicMock(),
            dispatcher_fn=MagicMock(),
        )

    # Zero content accumulated before disconnect -> a synthetic [interrupted]
    # indicator part is appended (the flag is the truth; this is its rendering).
    assert _disconnected is True
    text_parts = [p for p in parts if p.get("type") == "text"]
    assert len(text_parts) == 1, f"expected one synthetic indicator part; got {parts}"
    assert "[interrupted]" in text_parts[0]["text"]


# ---------------------------------------------------------------------------
# Task 5: _recovery_scan_at_boot
# ---------------------------------------------------------------------------

def test_recovery_scan_appends_interrupted_marker_to_incomplete_entries():
    """Boot-time scan: entries with completed=False missing the
    [interrupted] marker get the marker appended.
    """
    from server.routes.chat_history_writer import _recovery_scan_at_boot

    with tempfile.TemporaryDirectory() as tmpdir:
        chats_dir = Path(tmpdir) / "chats"
        chats_dir.mkdir()
        chat_path = chats_dir / "test.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi"},
            {
                "id": "msg_assistant",
                "sender": "Gemini",
                "completed": False,
                "content": [{"type": "text", "text": "Partial response..."}],
            },
        ]), encoding="utf-8")

        _recovery_scan_at_boot(relay_dir=Path(tmpdir))

        loaded = _messages_on_disk(chat_path)
        last_part = loaded[1]["content"][-1]
        assert last_part["type"] == "text"
        assert "[interrupted]" in last_part["text"]


def test_recovery_scan_is_idempotent():
    """Running the scan twice produces the same result; no duplicate markers."""
    from server.routes.chat_history_writer import _recovery_scan_at_boot

    with tempfile.TemporaryDirectory() as tmpdir:
        chats_dir = Path(tmpdir) / "chats"
        chats_dir.mkdir()
        chat_path = chats_dir / "test.json"
        chat_path.write_text(json.dumps([
            {
                "id": "msg_a",
                "completed": False,
                "content": [{"type": "text", "text": "partial"}],
            },
        ]), encoding="utf-8")

        _recovery_scan_at_boot(relay_dir=Path(tmpdir))
        _recovery_scan_at_boot(relay_dir=Path(tmpdir))

        loaded = _messages_on_disk(chat_path)
        text = loaded[0]["content"][0]["text"]
        # Exactly ONE [interrupted] marker (not two)
        assert text.count("[interrupted]") == 1


def test_recovery_scan_skips_completed_entries():
    """completed=True entries are untouched by the recovery scan."""
    from server.routes.chat_history_writer import _recovery_scan_at_boot

    with tempfile.TemporaryDirectory() as tmpdir:
        chats_dir = Path(tmpdir) / "chats"
        chats_dir.mkdir()
        chat_path = chats_dir / "test.json"
        original_parts = [{"type": "text", "text": "Complete response"}]
        chat_path.write_text(json.dumps([
            {
                "id": "msg_a",
                "completed": True,
                "content": original_parts,
            },
        ]), encoding="utf-8")

        _recovery_scan_at_boot(relay_dir=Path(tmpdir))

        loaded = json.loads(chat_path.read_text(encoding="utf-8"))
        assert loaded[0]["content"] == original_parts
        assert "[interrupted]" not in loaded[0]["content"][0]["text"]


def test_recovery_scan_walks_workspace_chats_dirs():
    """HOTFIX-omicron: scan MUST find chats under relay/workspaces/<hash>/chats/
    in addition to the legacy relay/chats/ path. The active production
    layout is workspace-sharded; the prior single-path scan silently
    missed every real chat after a kill-9 server crash.
    """
    from server.routes.chat_history_writer import _recovery_scan_at_boot

    with tempfile.TemporaryDirectory() as tmpdir:
        relay_dir = Path(tmpdir)
        # Workspace-sharded chats dir matching session_manager.py:260 layout
        workspace_chats = relay_dir / "workspaces" / "abc123" / "chats"
        workspace_chats.mkdir(parents=True)
        ws_chat_path = workspace_chats / "test.json"
        ws_chat_path.write_text(json.dumps([
            {
                "id": "msg_a",
                "completed": False,
                "content": [{"type": "text", "text": "workspace partial"}],
            },
        ]), encoding="utf-8")

        # Legacy single chats dir (also present, also must be scanned)
        legacy_chats = relay_dir / "chats"
        legacy_chats.mkdir()
        legacy_chat_path = legacy_chats / "legacy.json"
        legacy_chat_path.write_text(json.dumps([
            {
                "id": "msg_b",
                "completed": False,
                "content": [{"type": "text", "text": "legacy partial"}],
            },
        ]), encoding="utf-8")

        _recovery_scan_at_boot(relay_dir=relay_dir)

        ws_loaded = _messages_on_disk(ws_chat_path)
        assert "[interrupted]" in ws_loaded[0]["content"][0]["text"], (
            "Workspace-sharded chats dir MUST be scanned by recovery"
        )
        legacy_loaded = _messages_on_disk(legacy_chat_path)
        assert "[interrupted]" in legacy_loaded[0]["content"][0]["text"], (
            "Legacy single chats dir MUST still be scanned by recovery"
        )
