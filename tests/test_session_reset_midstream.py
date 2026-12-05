"""
Regression test: Context stats must NOT reset a THINKING session mid-stream.

Bug:  /api/context/stats fires while the LLM is streaming (session in THINKING).
      resolve_history_session() called get_or_create_session_for_chat() which
      force-reset the session to IDLE, killing the live stream and losing the
      AI response.

Fix:  resolve_history_session() now uses a read-only peek
      (get_session_id_for_chat + get_session) that never mutates state.
"""

import json
import os
import sys
import tempfile
import shutil
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, MagicMock
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from server.core.state_schema import AgentState, SessionSnapshot


# ── helpers ──────────────────────────────────────────────────────────


def _make_session(state: AgentState = AgentState.THINKING) -> SessionSnapshot:
    return SessionSnapshot(
        session_id=uuid4(),
        project_id="test",
        current_state=state,
        created_at=datetime.now(),
        updated_at=datetime.now(),
    )


def _write_chat(chats_dir: str, chat_file: str, count: int = 4) -> None:
    msgs = []
    for i in range(count):
        role = "user" if i % 2 == 0 else "assistant"
        if role == "user":
            msgs.append({"role": "user", "message": f"msg {i}", "timestamp": str(i)})
        else:
            msgs.append({"role": "assistant", "content": [{"type": "text", "text": f"reply {i}"}], "timestamp": str(i)})
    path = os.path.join(chats_dir, chat_file)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(msgs, f)


# ── tests ────────────────────────────────────────────────────────────


class TestResolveHistorySessionReadOnly:
    """resolve_history_session must never call get_or_create_session_for_chat."""

    def test_returns_explicit_session_immediately(self):
        """When a session is passed explicitly, return it without touching the manager."""
        from server.engine.context_engine.runtime_history import resolve_history_session

        session = _make_session(AgentState.THINKING)
        result = resolve_history_session(
            chat_file="test.json",
            project_root="/tmp/test",
            relay_dir="/tmp/relay",
            session=session,
        )
        assert result is session
        assert result.current_state == AgentState.THINKING

    def test_read_only_peek_does_not_reset_thinking_session(self):
        """
        Simulates the context-stats path: no explicit session is passed,
        so resolve_history_session falls back to the SessionManager.
        It must use the read-only peek, NOT get_or_create_session_for_chat.
        """
        from server.engine.context_engine.runtime_history import resolve_history_session

        thinking_session = _make_session(AgentState.THINKING)
        sid = thinking_session.session_id

        mock_manager = MagicMock()
        mock_manager.get_session_id_for_chat.return_value = sid
        mock_manager.get_session.return_value = thinking_session

        with patch(
            "server.engine.context_engine.runtime_history.get_session_manager",
            return_value=mock_manager,
        ):
            result = resolve_history_session(
                chat_file="test.json",
                project_root="/tmp/test",
                relay_dir="/tmp/relay",
                session=None,
            )

        # Must have used the read-only path
        mock_manager.get_session_id_for_chat.assert_called_once_with("test.json", "/tmp/test")
        mock_manager.get_session.assert_called_once_with(sid)

        # Must NEVER call the mutating method
        mock_manager.get_or_create_session_for_chat.assert_not_called()

        # Session state must be preserved
        assert result is thinking_session
        assert result.current_state == AgentState.THINKING

    def test_returns_none_when_no_session_exists(self):
        """If no session is mapped for the chat, return None gracefully."""
        from server.engine.context_engine.runtime_history import resolve_history_session

        mock_manager = MagicMock()
        mock_manager.get_session_id_for_chat.return_value = None

        with patch(
            "server.engine.context_engine.runtime_history.get_session_manager",
            return_value=mock_manager,
        ):
            result = resolve_history_session(
                chat_file="nonexistent.json",
                project_root="/tmp/test",
                relay_dir="/tmp/relay",
                session=None,
            )

        assert result is None
        mock_manager.get_or_create_session_for_chat.assert_not_called()


class TestContextStatsDoesNotMutateSession:
    """
    End-to-end: build_context_wheel_history_stats must leave a THINKING
    session untouched.
    """

    def test_context_wheel_stats_preserves_thinking_state(self, tmp_path):
        """
        Full integration: create a chat file and a THINKING session, call
        build_context_wheel_history_stats, verify session was not reset.
        """
        relay_dir = str(tmp_path / "relay")
        chats_dir = os.path.join(relay_dir, "chats")
        os.makedirs(chats_dir, exist_ok=True)
        project_root = str(tmp_path / "project")
        os.makedirs(project_root, exist_ok=True)

        chat_file = "test_stream.json"
        _write_chat(chats_dir, chat_file, count=6)

        thinking_session = _make_session(AgentState.THINKING)
        sid = thinking_session.session_id

        mock_manager = MagicMock()
        mock_manager.get_session_id_for_chat.return_value = sid
        mock_manager.get_session.return_value = thinking_session

        with patch(
            "server.engine.context_engine.runtime_history.get_session_manager",
            return_value=mock_manager,
        ):
            from server.engine.context_engine.history_stats import (
                build_context_wheel_history_stats,
            )

            stats = build_context_wheel_history_stats(
                project_root=project_root,
                relay_dir=relay_dir,
                chat_file=chat_file,
                model_name="gemini-2.0-flash-exp",
                system_prompt_tokens=1000,
                chats_dir=chats_dir,
            )

        # Session must not have been mutated
        mock_manager.get_or_create_session_for_chat.assert_not_called()
        mock_manager.force_reset.assert_not_called()

        # Stats must still return valid data
        assert "history_result" in stats
        assert stats["raw_history_tokens"] >= 0
