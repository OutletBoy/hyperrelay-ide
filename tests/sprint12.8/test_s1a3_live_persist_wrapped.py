"""Track-3 S1a.3 -- live-streaming chat-persist bypassers routed through chat_io.

The two live-streaming write paths -- ``ide_event_persister.persist_ide_event``
and ``stream_persistence._persist_assistant_response`` -- today read a chat with
a raw ``json.loads`` and ``dict.append`` on the parsed value, so a wrapped
``{chat_uuid, messages}`` envelope raises ``AttributeError`` BEFORE any write
(the turn/event is lost, the file untouched). Routing both through the
``chat_io`` chokepoint makes them tolerate wrapped-on-read AND preserve the
chat_uuid on write, inside their existing per-chat lock.

Run with:
    py -m pytest tests/sprint12.8/test_s1a3_live_persist_wrapped.py -v
"""
from __future__ import annotations

import json
import types

import pytest

from server.engine_rebuild.ide_event_persister import persist_ide_event


# ===========================================================================
# Task 1 -- persist_ide_event
# ===========================================================================

def test_ide_event_wrapped_chat_persists_and_preserves_uuid(tmp_path):
    """A wrapped chat gains the ide_event message and keeps its chat_uuid.

    RED today: ``json.loads`` returns the envelope DICT; ``messages.append``
    on a dict raises AttributeError at :162 and the event is LOST."""
    p = tmp_path / "c.json"
    p.write_text(
        json.dumps({"chat_uuid": "u1", "messages": [{"id": "m1", "turn_id": 3}]}),
        encoding="utf-8",
    )

    msg_id = persist_ide_event("c.json", "revert", "reverted X", chats_dir=str(tmp_path))

    assert msg_id is not None
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == "u1"                          # uuid PRESERVED (not flattened)
    assert len(on_disk["messages"]) == 2
    assert any(m["id"] == msg_id for m in on_disk["messages"])   # event appended


def test_ide_event_bare_chat_mints(tmp_path):
    """S1b: a legacy bare chat gains the ide_event AND MINTS a wrapped envelope on
    write (lazy wrap-on-next-write)."""
    p = tmp_path / "c.json"
    p.write_text(json.dumps([{"id": "m1", "turn_id": 3}]), encoding="utf-8")

    persist_ide_event("c.json", "revert", "x", chats_dir=str(tmp_path))

    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                              # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert len(on_disk["messages"]) == 2          # CQ M2: the event was actually appended


# ===========================================================================
# Task 2 -- _persist_assistant_response
# ===========================================================================

def _stub_config(model: str = "test-model"):
    """Minimal stand-in for AgentLoopConfig.

    ``_persist_assistant_response`` only reads ``config.compilation_config.model``
    -- mirrors the established ``_StubLoopConfig`` precedent in
    tests/test_agent_runner_dispatcher_exception.py rather than constructing the
    full PromptCompilationConfig / ModelConfig stack."""
    return types.SimpleNamespace(
        compilation_config=types.SimpleNamespace(model=model)
    )


def test_assistant_persist_wrapped_chat_preserves_uuid(tmp_path, monkeypatch):
    """A wrapped chat gains the assistant message and keeps its chat_uuid.

    RED today: ``json.loads`` returns the envelope DICT; ``messages.append``
    on a dict raises AttributeError at :97 and the turn is LOST."""
    from server.routes import stream_persistence

    monkeypatch.setattr(stream_persistence.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(
        json.dumps({"chat_uuid": "u1", "messages": [{"id": "m1", "turn_id": 1}]}),
        encoding="utf-8",
    )

    result = stream_persistence._persist_assistant_response(
        {"chat": "c.json", "agent_id": "a"},
        _stub_config(),
        [{"type": "text", "text": "hi"}],
    )

    assert result is not None                                    # metadata dict returned
    assert result["msg_id"]
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == "u1"                          # uuid PRESERVED
    assert len(on_disk["messages"]) == 2
    assert on_disk["messages"][1]["content"] == [{"type": "text", "text": "hi"}]


def test_assistant_persist_bare_chat_mints(tmp_path, monkeypatch):
    """S1b: a legacy bare chat gains the assistant turn AND MINTS a wrapped
    envelope on write (lazy wrap-on-next-write)."""
    from server.routes import stream_persistence

    monkeypatch.setattr(stream_persistence.state, "chats_dir", str(tmp_path))
    p = tmp_path / "c.json"
    p.write_text(json.dumps([{"id": "m1", "turn_id": 1}]), encoding="utf-8")

    result = stream_persistence._persist_assistant_response(
        {"chat": "c.json", "agent_id": "a"},
        _stub_config(),
        [{"type": "text", "text": "hi"}],
    )

    assert result is not None
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)                              # minted wrapped
    assert isinstance(on_disk["chat_uuid"], str) and len(on_disk["chat_uuid"]) == 32
    assert len(on_disk["messages"]) == 2          # CQ M2: the turn was actually appended
