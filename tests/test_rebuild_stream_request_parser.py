"""
Hotfix-9 Task 3 -- Tests for the ide_event classifier branch in _load_chat_history.

_load_chat_history (referred to as _compile_team_messages in the orchestrator MD)
is the §3 history-builder inside stream_request_parser.py.  These tests cover:

  - Correct classification of ide_event role messages to user-role with prefix
  - Empty/whitespace ide_event messages are dropped
  - ide_event + user messages merge correctly (consecutive same-role collapse)
  - §3 alternation is preserved across assistant / ide_event / user sequences
  - Unknown roles remain dropped (regression guard)

The module is imported directly: its dependency chain is intra-``engine_rebuild``
and imports standalone, so no stub scaffolding is required.  Only
``state.chats_dir`` is redirected at a real tmp_path directory so the function's
file-read path exercises actual JSON parsing.
"""

import json
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Repo root resolution + real-module import
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.routes import stream_request_parser as _parser_mod  # noqa: E402

_load_chat_history = _parser_mod._load_chat_history


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def chat_dir(tmp_path, monkeypatch):
    """Provide a temporary chats directory; point state.chats_dir at it.

    ``monkeypatch`` restores the real ``ServerState.chats_dir`` at teardown, so
    the redirect cannot leak into any later test.
    """
    monkeypatch.setattr(_parser_mod.state, "chats_dir", str(tmp_path))
    return tmp_path


def _write_chat(chat_dir: Path, filename: str, messages: list) -> Path:
    """Write a list of message dicts as JSON into chat_dir/filename."""
    path = chat_dir / filename
    path.write_text(json.dumps(messages), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Test 1: ide_event classified to user-role with prefix
# ---------------------------------------------------------------------------

def test_compile_classifies_ide_event_to_user_with_prefix(chat_dir):
    """An ide_event message with text content becomes a user-role message
    prefixed with '[HyperRelay -- IDE event]:\\n'.
    """
    _write_chat(chat_dir, "test.json", [
        {"role": "ide_event", "content": [{"type": "text", "text": "Hello world"}]},
    ])
    result = _load_chat_history("test.json", target_agent_id="any-id")
    assert len(result) == 1
    msg = result[0]
    assert msg["role"] == "user"
    assert msg["content"] == "[HyperRelay -- IDE event]:\nHello world"


# ---------------------------------------------------------------------------
# Test 2: empty ide_event is dropped
# ---------------------------------------------------------------------------

def test_compile_skips_empty_ide_event(chat_dir):
    """An ide_event whose text content resolves to empty/whitespace is dropped."""
    _write_chat(chat_dir, "test.json", [
        {"role": "ide_event", "content": [{"type": "text", "text": "   "}]},
    ])
    result = _load_chat_history("test.json", target_agent_id="any-id")
    assert result == ()


# ---------------------------------------------------------------------------
# Test 3: user message followed by ide_event merges into one user message
# ---------------------------------------------------------------------------

def test_compile_merges_user_then_ide_event_into_one_user_message(chat_dir):
    """A user message immediately followed by an ide_event are merged into a
    single user-role message because both classify to role='user'.
    The merge separator is '\\n\\n'.
    """
    _write_chat(chat_dir, "test.json", [
        {"sender": "User", "message": "Hi"},
        {"role": "ide_event", "content": [{"type": "text", "text": "X"}]},
    ])
    result = _load_chat_history("test.json", target_agent_id="any-id")
    assert len(result) == 1
    msg = result[0]
    assert msg["role"] == "user"
    assert msg["content"] == "Hi\n\n[HyperRelay -- IDE event]:\nX"


# ---------------------------------------------------------------------------
# Test 4: ide_event followed by user message merges into one user message
# ---------------------------------------------------------------------------

def test_compile_merges_ide_event_then_user_into_one_user_message(chat_dir):
    """An ide_event followed immediately by a user message are merged into a
    single user-role message (same-role merge, separator '\\n\\n').
    """
    _write_chat(chat_dir, "test.json", [
        {"role": "ide_event", "content": [{"type": "text", "text": "Event text"}]},
        {"sender": "User", "message": "Hi"},
    ])
    result = _load_chat_history("test.json", target_agent_id="any-id")
    assert len(result) == 1
    msg = result[0]
    assert msg["role"] == "user"
    assert msg["content"] == "[HyperRelay -- IDE event]:\nEvent text\n\nHi"


# ---------------------------------------------------------------------------
# Test 5: assistant -> ide_event -> user preserves §3 alternation
# ---------------------------------------------------------------------------

def test_compile_alternation_assistant_ide_event_user(chat_dir):
    """An assistant message followed by an ide_event followed by a user message
    produces (assistant, user_merged) -- the ide_event and user collapse into
    one user-role message, maintaining strict role alternation.
    """
    _write_chat(chat_dir, "test.json", [
        {
            "role": "assistant",
            "agent_id": "target-agent",
            "content": [{"type": "text", "text": "I did the thing."}],
        },
        {"role": "ide_event", "content": [{"type": "text", "text": "X"}]},
        {"sender": "User", "message": "Hi"},
    ])
    result = _load_chat_history("test.json", target_agent_id="target-agent")
    assert len(result) == 2
    assistant_msg, user_msg = result
    assert assistant_msg["role"] == "assistant"
    assert assistant_msg["content"] == "I did the thing."
    assert user_msg["role"] == "user"
    assert user_msg["content"] == "[HyperRelay -- IDE event]:\nX\n\nHi"


# ---------------------------------------------------------------------------
# Test 6: unknown roles are still dropped (regression guard)
# ---------------------------------------------------------------------------

def test_compile_drops_unknown_roles(chat_dir):
    """Messages with unrecognized role values are silently dropped.
    Adding the ide_event branch must not weaken the default catch-all behavior.
    """
    _write_chat(chat_dir, "test.json", [
        {"role": "unknown", "content": "should be dropped"},
        {"sender": "User", "message": "visible"},
    ])
    result = _load_chat_history("test.json", target_agent_id="any-id")
    assert len(result) == 1
    assert result[0]["role"] == "user"
    assert result[0]["content"] == "visible"
