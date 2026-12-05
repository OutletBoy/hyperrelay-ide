"""
Preemption tests for Heartbeat V2 — metadata stamps, session_id matching,
and force stop.

Phase 2: docs/implementation-plans/T3-core-features/3-3-3/heartbeat-phase2-config-preemption.md
"""
import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.engine.heartbeat.config import HeartbeatV2Config
from server.engine.heartbeat.heartbeat import Heartbeat
from server.engine.heartbeat.runtime_control import (
    _V2_METADATA_KEYS,
    force_stop_runtime,
    request_user_preemption,
    resume_after_user_turn,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_sse_chunk(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _make_v2_heartbeat(tmp_path, *, agent_id="test", chat_file="default.json") -> Heartbeat:
    config = HeartbeatV2Config(agent_id=agent_id, chat_file=chat_file, interval_seconds=3600)
    events = [
        _make_sse_chunk("start", {"session_id": "s1"}),
        _make_sse_chunk("done", {"full_response": "OK"}),
    ]
    def factory(project_root, relay_dir, chats_dir):
        handler = MagicMock()
        handler.handle_chat.return_value = iter(events)
        return handler
    return Heartbeat(
        config=config,
        project_root=str(tmp_path),
        relay_dir=str(tmp_path),
        chats_dir=str(tmp_path),
        route_handler_factory=factory,
    )


class _FakeSessionSnapshot:
    """Minimal stand-in for SessionSnapshot."""
    def __init__(self, session_id="ses-001", metadata=None):
        self.session_id = session_id
        self.metadata = metadata or {}

    def model_copy(self, update=None):
        new_meta = dict(self.metadata)
        if update and "metadata" in update:
            new_meta = update["metadata"]
        return _FakeSessionSnapshot(self.session_id, new_meta)


def _build_mock_service(tmp_path, *, v2_heartbeats=None, chat_session=None):
    """Build a mock HeartbeatService with V2 heartbeats pre-registered."""
    service = MagicMock()
    service.project_root = str(tmp_path)
    service.relay_dir = str(tmp_path)
    service.chats_dir = str(tmp_path)
    service._normalize_chat_file = lambda x: x or "default.json"
    service._heartbeats_v2 = dict(v2_heartbeats or {})

    def _get_v2(agent_id, chat_file=None):
        normalized = chat_file or "default.json"
        key = f"{agent_id}::{normalized}"
        if key in service._heartbeats_v2:
            return service._heartbeats_v2[key]
        for k, hb in service._heartbeats_v2.items():
            if k.startswith(f"{agent_id}::"):
                return hb
        return None
    service._get_v2_heartbeat = _get_v2

    def _stop_v2(agent_id, chat_file=None):
        normalized = chat_file or "default.json"
        key = f"{agent_id}::{normalized}"
        hb = service._heartbeats_v2.pop(key, None)
        if hb:
            return hb.stop()
        return None
    service._stop_v2 = _stop_v2

    return service


# ── Tests ────────────────────────────────────────────────────────────────────

class TestRequestUserPreemptionV2:
    """Verify request_user_preemption() pauses V2 + stamps metadata."""

    def test_preemption_pauses_v2(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        assert hb.is_running() is True

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        # Mock _resolve_bound_chat_session to return a fake session
        fake_session = _FakeSessionSnapshot()
        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=fake_session), \
             patch("server.engine.heartbeat.runtime_control._save_chat_session") as mock_save:
            result = request_user_preemption(
                service, agent_id="test", chat_file="default.json", message_id="msg-1"
            )

        assert result is not None
        assert result["v2"] is True
        assert result["paused"] is True
        assert hb.is_paused() is True

        hb.stop()

    def test_preemption_stamps_metadata(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        session_id = hb._session_id

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        fake_session = _FakeSessionSnapshot(metadata={})
        saved_metadata = {}

        def capture_save(svc, sess, meta):
            saved_metadata.update(meta)

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=fake_session), \
             patch("server.engine.heartbeat.runtime_control._save_chat_session", side_effect=capture_save):
            request_user_preemption(
                service, agent_id="test", chat_file="default.json", message_id="msg-1", reason="user_message"
            )

        assert saved_metadata["heartbeat_preempt_requested"] is True
        assert saved_metadata["heartbeat_preempt_reason"] == "user_message"
        assert saved_metadata["heartbeat_resume_after_user_turn"] is True
        assert saved_metadata["heartbeat_preempt_message_id"] == "msg-1"
        assert saved_metadata["heartbeat_runtime_session_id"] == session_id
        assert saved_metadata["heartbeat_v2"] is True

        hb.stop()

    def test_preemption_no_session_still_pauses(self, tmp_path):
        """Even if chat session can't be found, V2 should still pause."""
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=None):
            result = request_user_preemption(
                service, agent_id="test", chat_file="default.json", message_id="msg-1"
            )

        assert result["v2"] is True
        assert hb.is_paused() is True

        hb.stop()

class TestResumeAfterUserTurnV2:
    """Verify resume_after_user_turn() matches session_id and clears metadata."""

    def test_resume_matches_session_id(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        hb.pause(wait_for_in_flight=False)
        session_id = hb._session_id

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        preempt_metadata = {
            "heartbeat_v2": True,
            "heartbeat_resume_after_user_turn": True,
            "heartbeat_runtime_session_id": session_id,
            "heartbeat_preempt_requested": True,
            "heartbeat_preempt_reason": "user_message",
            "heartbeat_preempt_message_id": "msg-1",
        }
        fake_session = _FakeSessionSnapshot(metadata=dict(preempt_metadata))
        cleared_metadata = {}

        def capture_save(svc, sess, meta):
            cleared_metadata.update(meta)

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=fake_session), \
             patch("server.engine.heartbeat.runtime_control._save_chat_session", side_effect=capture_save):
            result = resume_after_user_turn(service, chat_file="default.json")

        assert result is not None
        assert result["v2"] is True
        assert result["resumed"] is True
        assert hb.is_paused() is False

        # All V2 metadata keys should be cleared
        for key in _V2_METADATA_KEYS:
            assert key not in cleared_metadata

        hb.stop()

    def test_resume_skips_stale_metadata(self, tmp_path):
        """Stale metadata with wrong session_id doesn't resume via exact match,
        but fallback chat_file match should still resume."""
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        hb.pause(wait_for_in_flight=False)

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        stale_metadata = {
            "heartbeat_v2": True,
            "heartbeat_resume_after_user_turn": True,
            "heartbeat_runtime_session_id": "hb_v2_stale_id_000",  # Wrong session_id
            "heartbeat_preempt_requested": True,
        }
        fake_session = _FakeSessionSnapshot(metadata=dict(stale_metadata))

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=fake_session), \
             patch("server.engine.heartbeat.runtime_control._save_chat_session"):
            result = resume_after_user_turn(service, chat_file="default.json")

        # Fallback: resumes by chat_file match even with stale session_id
        assert result is not None
        assert result["v2"] is True
        assert hb.is_paused() is False

        hb.stop()

class TestForceStopV2:
    """Verify force_stop_runtime() handles V2 instances."""

    def test_force_stop_v2(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        assert hb.is_running() is True

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=None):
            result = force_stop_runtime(service, agent_id="test", chat_file="default.json")

        assert result is not None
        assert hb.is_running() is False

    def test_force_stop_clears_metadata(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()

        service = _build_mock_service(tmp_path, v2_heartbeats={"test::default.json": hb})

        preempt_metadata = {
            "heartbeat_v2": True,
            "heartbeat_preempt_requested": True,
            "heartbeat_resume_after_user_turn": True,
            "heartbeat_runtime_session_id": hb._session_id,
            "other_key": "preserved",
        }
        fake_session = _FakeSessionSnapshot(metadata=dict(preempt_metadata))
        cleared_metadata = {}

        def capture_save(svc, sess, meta):
            cleared_metadata.update(meta)

        with patch("server.engine.heartbeat.runtime_control._resolve_bound_chat_session", return_value=fake_session), \
             patch("server.engine.heartbeat.runtime_control._save_chat_session", side_effect=capture_save):
            force_stop_runtime(service, agent_id="test", chat_file="default.json")

        # V2 keys cleared, other keys preserved
        for key in _V2_METADATA_KEYS:
            assert key not in cleared_metadata
        assert cleared_metadata["other_key"] == "preserved"

class TestGetStatusV2Shape:
    """Verify get_status() returns V2-compatible fields."""

    def test_status_includes_runtime_state(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        status = hb.get_status()
        assert status["runtime_state"] == "idle"
        assert status["version"] == "v2"
        assert "config" in status
        assert status["config"]["agent_id"] == "test"

    def test_status_running(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        status = hb.get_status()
        assert status["runtime_state"] == "running"
        assert status["running"] is True
        hb.stop()

    def test_status_paused(self, tmp_path):
        hb = _make_v2_heartbeat(tmp_path)
        hb.start()
        hb.pause(wait_for_in_flight=False)
        status = hb.get_status()
        assert status["runtime_state"] == "paused"
        assert status["paused"] is True
        hb.stop()

    def test_status_includes_owner_metadata(self, tmp_path):
        config = HeartbeatV2Config(
            agent_id="test",
            owner_agent_id="owner1",
            owner_agent_slug="my-slug",
        )
        events = [_make_sse_chunk("done", {"full_response": "OK"})]
        def factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            handler.handle_chat.return_value = iter(events)
            return handler
        hb = Heartbeat(
            config=config,
            project_root=str(tmp_path),
            relay_dir=str(tmp_path),
            chats_dir=str(tmp_path),
            route_handler_factory=factory,
        )
        status = hb.get_status()
        assert status["owner_agent_id"] == "owner1"
        assert status["owner_agent_slug"] == "my-slug"
