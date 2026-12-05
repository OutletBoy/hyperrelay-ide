"""Tests for server/engine_rebuild/fork_engine.py (Sprint 12.6 Slice 3).

Coverage maps to checklist Domain 6.1-6.7 (backend fork model):
  6.1  Auto-naming: first fork, second fork, gap-fill
  6.2  Collision with user-named chat
  6.4  Flat structure (fork at same dir level as parent)
  6.5  Fork content initialization: messages before anchor; anchor_text; no attachments
  6.6  Atomic persistence (simulated mid-write failure)
  Parent reference: fork_provenance sentinel contains parent_chat_id
  Integration: fork-the-same-anchor-twice -> FORK + FORK2 both persisted

All tests use tmp_path for filesystem isolation.  The chats_dir= keyword arg
bypasses state.chats_dir so no server startup is required.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild.fork_engine import ForkResult, create_fork


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_chat(chats_dir: Path, filename: str, messages: list[dict]) -> Path:
    """Write a chat JSON file and return its path."""
    path = chats_dir / filename
    path.write_text(json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _make_messages(*texts: str) -> list[dict]:
    """Build a minimal message list with sequential ids and text content."""
    msgs = []
    for i, text in enumerate(texts):
        msgs.append({
            "id": f"msg_{i:06d}",
            "role": "user" if i % 2 == 0 else "assistant",
            "content": [{"type": "text", "text": text}],
            "timestamp": f"2026-05-14T00:00:0{i}.000000+00:00",
            "turn_id": i,
        })
    return msgs


def _conversation(fork_path):
    """Non-provenance messages persisted in a fork file."""
    fork_data = load_chat_messages(fork_path)[1]
    return [m for m in fork_data if m.get("role") != "fork_provenance"]


def _msg(msg_id: str, role: str, text: str, **extra) -> dict:
    """One chat turn with a stable id, role, and text part."""
    row = {
        "id": msg_id,
        "role": role,
        "content": [{"type": "text", "text": text}],
        "timestamp": "2026-09-18T00:00:00.000000+00:00",
        "turn_id": 0,
    }
    row.update(extra)
    return row


# ---------------------------------------------------------------------------
# Domain 6.1 -- Auto-naming: first fork
# ---------------------------------------------------------------------------


def test_auto_naming_first_fork(tmp_path):
    """Parent 'My Chat.json' with no existing forks -> fork name 'My Chat FORK'."""
    messages = _make_messages("hello", "world", "anchor text here")
    _write_chat(tmp_path, "My Chat.json", messages)

    result = create_fork("My Chat.json", "msg_000002", chats_dir=str(tmp_path))

    assert isinstance(result, ForkResult)
    assert result.fork_chat_name == "My Chat FORK"
    assert result.fork_chat_id == "My Chat FORK.json"
    assert Path(result.fork_chat_path).exists()
    assert result.parent_chat_id == "My Chat.json"


# ---------------------------------------------------------------------------
# Domain 6.1 -- Auto-naming: second fork (slot 1 occupied)
# ---------------------------------------------------------------------------


def test_auto_naming_second_fork(tmp_path):
    """'My Chat FORK.json' already exists -> next fork is 'My Chat FORK2'."""
    messages = _make_messages("hello", "world", "anchor text here")
    _write_chat(tmp_path, "My Chat.json", messages)
    _write_chat(tmp_path, "My Chat FORK.json", [])  # slot 1 occupied

    result = create_fork("My Chat.json", "msg_000002", chats_dir=str(tmp_path))

    assert result.fork_chat_name == "My Chat FORK2"
    assert result.fork_chat_id == "My Chat FORK2.json"


# ---------------------------------------------------------------------------
# Domain 6.1 -- Auto-naming: gap-fill (slot 1 + slot 3 occupied)
# ---------------------------------------------------------------------------


def test_auto_naming_gap_fill(tmp_path):
    """FORK + FORK3 exist -> gap fill picks FORK2 (lowest available slot)."""
    messages = _make_messages("hello", "world", "anchor text here")
    _write_chat(tmp_path, "My Chat.json", messages)
    _write_chat(tmp_path, "My Chat FORK.json", [])   # slot 1
    _write_chat(tmp_path, "My Chat FORK3.json", [])  # slot 3 (slot 2 is gap)

    result = create_fork("My Chat.json", "msg_000002", chats_dir=str(tmp_path))

    assert result.fork_chat_name == "My Chat FORK2"


# ---------------------------------------------------------------------------
# Domain 6.2 -- Collision with user-named chat occupying slot 1
# ---------------------------------------------------------------------------


def test_collision_with_user_named_chat(tmp_path):
    """User-created 'My Chat FORK.json' triggers collision avoidance -> FORK2."""
    messages = _make_messages("hello", "world", "anchor text here")
    _write_chat(tmp_path, "My Chat.json", messages)
    # Simulates a user who manually named a chat "My Chat FORK"
    _write_chat(tmp_path, "My Chat FORK.json", [{"id": "user_created"}])

    result = create_fork("My Chat.json", "msg_000002", chats_dir=str(tmp_path))

    assert result.fork_chat_name == "My Chat FORK2"
    assert result.fork_chat_id == "My Chat FORK2.json"


# ---------------------------------------------------------------------------
# Domain 6.4 -- Flat structure: fork at same dir level as parent
# ---------------------------------------------------------------------------


def test_flat_structure(tmp_path):
    """Fork file lives in the same directory as the parent, not nested."""
    messages = _make_messages("alpha", "beta", "anchor")
    _write_chat(tmp_path, "deep.json", messages)

    result = create_fork("deep.json", "msg_000002", chats_dir=str(tmp_path))

    fork_path = Path(result.fork_chat_path)
    assert fork_path.parent == tmp_path
    assert fork_path.name.endswith(".json")


# ---------------------------------------------------------------------------
# Domain 6.5 -- Fork content: messages BEFORE anchor (exclusive)
# ---------------------------------------------------------------------------


def test_fork_content_excludes_anchor_and_after(tmp_path):
    """User-message anchor: copy before it; seed composer with its text."""
    messages = _make_messages("msg0", "msg1", "msg2_anchor", "msg3", "msg4")
    _write_chat(tmp_path, "chat.json", messages)
    anchor_id = messages[2]["id"]  # msg2 is the user-role anchor (even index)

    result = create_fork("chat.json", anchor_id, chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert len(conversation) == 2  # msg0 + msg1
    assert conversation[0]["id"] == messages[0]["id"]
    assert conversation[1]["id"] == messages[1]["id"]
    assert result.message_count == 2
    assert result.anchor_text == "msg2_anchor"


# ---------------------------------------------------------------------------
# Domain 6.5 -- Anchor text extracted correctly
# ---------------------------------------------------------------------------


def test_anchor_text_extracted(tmp_path):
    """ForkResult.anchor_text contains the text content of the anchor message."""
    messages = _make_messages("first msg", "second msg")
    messages.append({
        "id": "msg_anchor",
        "role": "user",
        "content": [{"type": "text", "text": "Please review this code snippet"}],
        "timestamp": "2026-05-14T00:00:03.000000+00:00",
        "turn_id": 2,
    })
    _write_chat(tmp_path, "chat.json", messages)

    result = create_fork("chat.json", "msg_anchor", chats_dir=str(tmp_path))

    assert result.anchor_text == "Please review this code snippet"


# ---------------------------------------------------------------------------
# Domain 6.5 -- Attachments NOT in anchor_text (§11.3 v1 scope)
# ---------------------------------------------------------------------------


def test_anchor_text_excludes_attachments(tmp_path):
    """Image and tool_use content parts are excluded from anchor_text."""
    messages = _make_messages("first msg")
    messages.append({
        "id": "msg_with_attachment",
        "role": "user",
        "content": [
            {"type": "text", "text": "Look at this image"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "abc"}},
            {"type": "tool_use", "id": "tu_001", "name": "Read", "input": {}},
        ],
        "timestamp": "2026-05-14T00:00:02.000000+00:00",
        "turn_id": 1,
    })
    _write_chat(tmp_path, "chat.json", messages)

    result = create_fork("chat.json", "msg_with_attachment", chats_dir=str(tmp_path))

    assert result.anchor_text == "Look at this image"


# ---------------------------------------------------------------------------
# Domain 6.6 -- Atomic persistence: simulated mid-write failure leaves no partial
# ---------------------------------------------------------------------------


def test_atomic_persistence_no_partial_file(tmp_path):
    """If the final atomic rename fails, no partial fork file exists."""
    messages = _make_messages("alpha", "beta", "anchor")
    _write_chat(tmp_path, "chat.json", messages)

    original_replace = os.replace

    def _failing_replace(src: str, dst: str) -> None:
        # Simulate rename failure on the fork chat file write (not the backup)
        if "FORK" in dst and not dst.endswith(".tmp"):
            os.unlink(src)  # clean up temp file as the real rename would not happen
            raise OSError("Simulated disk failure")
        return original_replace(src, dst)

    with patch("os.replace", side_effect=_failing_replace):
        with pytest.raises(OSError):
            create_fork("chat.json", "msg_000002", chats_dir=str(tmp_path))

    # No FORK file should exist after the failure
    fork_files = [f for f in tmp_path.iterdir() if "FORK" in f.name and f.name.endswith(".json")]
    assert fork_files == []


# ---------------------------------------------------------------------------
# Parent reference -- fork_provenance sentinel persisted
# ---------------------------------------------------------------------------


def test_parent_chat_id_persisted(tmp_path):
    """Fork file's first message is a fork_provenance sentinel with parent_chat_id."""
    messages = _make_messages("hello", "world", "anchor here")
    _write_chat(tmp_path, "parent.json", messages)

    result = create_fork("parent.json", "msg_000002", chats_dir=str(tmp_path))

    fork_data = load_chat_messages(result.fork_chat_path)[1]
    assert len(fork_data) >= 1
    provenance = fork_data[0]
    assert provenance["role"] == "fork_provenance"
    assert provenance["metadata"]["parent_chat_id"] == "parent.json"


# ---------------------------------------------------------------------------
# Integration -- fork the same anchor twice -> FORK + FORK2
# ---------------------------------------------------------------------------


def test_integration_fork_twice_same_anchor(tmp_path):
    """Two sequential forks of the same anchor produce FORK and FORK2."""
    messages = _make_messages("hello", "world", "anchor")
    _write_chat(tmp_path, "base.json", messages)
    anchor_id = messages[2]["id"]

    result1 = create_fork("base.json", anchor_id, chats_dir=str(tmp_path))
    result2 = create_fork("base.json", anchor_id, chats_dir=str(tmp_path))

    assert result1.fork_chat_name == "base FORK"
    assert result2.fork_chat_name == "base FORK2"

    # Both exist on disk
    assert Path(result1.fork_chat_path).exists()
    assert Path(result2.fork_chat_path).exists()

    # Both reference the correct parent
    data1 = load_chat_messages(result1.fork_chat_path)[1]
    data2 = load_chat_messages(result2.fork_chat_path)[1]
    assert data1[0]["metadata"]["parent_chat_id"] == "base.json"
    assert data2[0]["metadata"]["parent_chat_id"] == "base.json"

    # Both contain the same conversation prefix (msgs 0+1, not the user anchor)
    conv1 = [m for m in data1 if m.get("role") != "fork_provenance"]
    conv2 = [m for m in data2 if m.get("role") != "fork_provenance"]
    assert len(conv1) == 2
    assert len(conv2) == 2


# ---------------------------------------------------------------------------
# PF-7 fork-must-include-the-anchor-reply -- role-aware slice
# ---------------------------------------------------------------------------


def test_fork_assistant_anchor_includes_anchor_and_clears_composer(tmp_path):
    """Odd _make_messages index is assistant: copy 0..anchor inclusive, empty composer."""
    messages = _make_messages("u0", "a1", "u2", "a3", "u4")
    _write_chat(tmp_path, "chat.json", messages)
    anchor = messages[3]  # odd index, role assistant
    assert anchor["role"] == "assistant"

    result = create_fork("chat.json", anchor["id"], chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == [messages[i]["id"] for i in range(4)]
    assert result.message_count == 4
    assert result.anchor_text == ""


def test_fork_handoff_attributed_anchor_is_inclusive(tmp_path):
    """Assistant after assistant (handoff-attributed turn) is inclusive too."""
    messages = _make_messages("u0", "a1")
    messages.append(_msg(
        "handoff_a2",
        "assistant",
        "handoff reply",
        sender="helper-agent",
        author="helper-agent",
    ))
    _write_chat(tmp_path, "chat.json", messages)
    assert messages[1]["role"] == "assistant"
    assert messages[2]["role"] == "assistant"

    result = create_fork("chat.json", "handoff_a2", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == [m["id"] for m in messages]
    assert conversation[-1]["sender"] == "helper-agent"
    assert result.anchor_text == ""


def test_fork_last_reply_a3_includes_through_anchor(tmp_path):
    """Fork of a3 from u1,a1,u2,a2,a3 is exactly those five turns; parent untouched."""
    messages = [
        _msg("u1", "user", "u1"),
        _msg("a1", "assistant", "a1", model="sonnet"),
        _msg("u2", "user", "u2"),
        _msg("a2", "assistant", "a2", model="sonnet"),
        _msg("a3", "assistant", "a3", model="sonnet"),
    ]
    parent = _write_chat(tmp_path, "source.json", messages)
    before = parent.read_bytes()

    result = create_fork("source.json", "a3", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == ["u1", "a1", "u2", "a2", "a3"]
    assert conversation[-1]["model"] == "sonnet"
    assert result.anchor_text == ""
    assert result.fork_chat_name == "source FORK"
    assert parent.read_bytes() == before


def test_fork_mid_chat_reply_includes_anchor_not_after(tmp_path):
    """Mid-chat assistant a1: copy through a1, drop u2,a2,a3."""
    messages = [
        _msg("u1", "user", "u1"),
        _msg("a1", "assistant", "a1"),
        _msg("u2", "user", "u2"),
        _msg("a2", "assistant", "a2"),
        _msg("a3", "assistant", "a3"),
    ]
    _write_chat(tmp_path, "mid.json", messages)

    result = create_fork("mid.json", "a1", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == ["u1", "a1"]
    assert result.anchor_text == ""


def test_fork_file_diff_reply_includes_anchor(tmp_path):
    """A reply carrying a live file-diff card is copied through, composer empty."""
    messages = [
        _msg("u1", "user", "please patch hello.py"),
        {
            "id": "a-file",
            "role": "assistant",
            "content": [
                {"type": "text", "text": "patched the file"},
                {
                    "type": "tool_result",
                    "tool_use_id": "tu_patch_1",
                    "summary": "patched hello.py",
                    "summary_struct": {
                        "tool_name": "patch_file",
                        "op": "patch",
                        "primary_path": "hello.py",
                    },
                },
            ],
            "timestamp": "2026-09-18T00:00:01.000000+00:00",
            "turn_id": 1,
        },
    ]
    _write_chat(tmp_path, "filecard.json", messages)

    result = create_fork("filecard.json", "a-file", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == ["u1", "a-file"]
    parts = conversation[-1]["content"]
    assert any(
        isinstance(p, dict) and p.get("type") == "tool_result" for p in parts
    )
    assert result.anchor_text == ""


def test_fork_model_role_anchor_is_inclusive(tmp_path):
    """role == 'model' is not user: inclusive slice. Fails if the guard is assistant-only."""
    messages = [
        _msg("u1", "user", "u1"),
        _msg("m1", "model", "gemini reply"),
    ]
    _write_chat(tmp_path, "model.json", messages)

    result = create_fork("model.json", "m1", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == ["u1", "m1"]
    assert result.anchor_text == ""


def test_fork_lead_role_anchor_is_inclusive(tmp_path):
    """role == 'lead' is not user: inclusive slice. Fails if the guard is assistant-only."""
    messages = [
        _msg("u1", "user", "u1"),
        _msg("lead1", "lead", "lead reply"),
    ]
    _write_chat(tmp_path, "lead.json", messages)

    result = create_fork("lead.json", "lead1", chats_dir=str(tmp_path))

    conversation = _conversation(result.fork_chat_path)
    assert [m["id"] for m in conversation] == ["u1", "lead1"]
    assert result.anchor_text == ""


def test_fork_missing_anchor_raises_valueerror(tmp_path):
    """Unknown anchor id still raises ValueError; the not-found branch is untouched."""
    messages = _make_messages("hello", "world")
    _write_chat(tmp_path, "chat.json", messages)

    with pytest.raises(ValueError, match="not found"):
        create_fork("chat.json", "no-such-id", chats_dir=str(tmp_path))
