"""
Integration tests for Heartbeat V2 — service layer wiring, feature flag,
and preemption compatibility.
"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.engine.heartbeat.config import DEFAULT_HEARTBEAT_PROMPT, HeartbeatV2Config
from server.engine.heartbeat.heartbeat import Heartbeat, _parse_sse


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_sse_chunk(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _make_heartbeat_integ(
    tmp_path,
    *,
    agent_id: str = "test",
    chat_file: str = "default.json",
    route_handler_factory=None,
    interval_seconds: int = 1800,
    event_callback=None,
) -> Heartbeat:
    """Convenience factory for integration tests."""
    config = HeartbeatV2Config(
        agent_id=agent_id,
        chat_file=chat_file,
        interval_seconds=interval_seconds,
    )
    return Heartbeat(
        config=config,
        project_root=str(tmp_path),
        relay_dir=str(tmp_path),
        chats_dir=str(tmp_path),
        route_handler_factory=route_handler_factory or _fake_route_handler_factory_capturing([]),
        event_callback=event_callback,
    )


def _fake_route_handler_factory_capturing(captured: List[Dict[str, Any]], events=None):
    """Factory that captures the request_data passed to handle_chat."""
    if events is None:
        events = [
            _make_sse_chunk("start", {"session_id": "ses-001", "chat_file": "hb.json"}),
            _make_sse_chunk("done", {"full_response": "HEARTBEAT_OK", "status": "completed"}),
        ]

    def factory(project_root, relay_dir, chats_dir):
        handler = MagicMock()
        def capture_and_yield(req):
            captured.append(dict(req))
            return iter(events)
        handler.handle_chat.side_effect = capture_and_yield
        return handler
    return factory


# ── Tests ────────────────────────────────────────────────────────────────────

class TestHeartbeatDispatchesThroughHandleChat:
    """Verify that a beat goes through handle_chat with the correct payload."""

    def test_execute_beat_calls_handle_chat(self, tmp_path):
        captured = []
        (tmp_path / "HEARTBEAT.md").write_text("- Check inbox", encoding="utf-8")

        hb = _make_heartbeat_integ(tmp_path, agent_id="architect", chat_file="heartbeat.json",
                                    route_handler_factory=_fake_route_handler_factory_capturing(captured))
        # Execute one beat manually (don't start the timer)
        hb._running = True
        hb._execute_beat()

        assert len(captured) == 1
        req = captured[0]
        assert req["agent_id"] == "architect"
        assert req["chat"] == "heartbeat.json"
        assert req["auto_approve"] is True
        assert req["interaction_mode"] == "heartbeat"
        assert req["_heartbeat_injected_message"] is True
        assert "- Check inbox" in req["message"]
        assert req["_heartbeat_stream_context"]["stream_source"] == "heartbeat"

    def test_execute_beat_increments_count(self, tmp_path):
        hb = _make_heartbeat_integ(tmp_path, route_handler_factory=_fake_route_handler_factory_capturing([]))
        assert hb._beat_count == 0
        hb._running = True  # BUG-8: abort check requires _running=True
        hb._execute_beat()
        assert hb._beat_count == 1
        hb._execute_beat()
        assert hb._beat_count == 2
        assert hb._last_beat_at is not None

    def test_execute_beat_emits_event(self, tmp_path):
        events_received = []

        def callback(name, payload):
            events_received.append((name, payload))

        hb = _make_heartbeat_integ(tmp_path, route_handler_factory=_fake_route_handler_factory_capturing([]),
                                    event_callback=callback)
        hb._running = True  # BUG-8: abort check requires _running=True
        hb._execute_beat()

        beat_events = [e for e in events_received if e[0] == "heartbeat_beat_completed"]
        assert len(beat_events) == 1
        assert beat_events[0][1]["beat_number"] == 1
        assert beat_events[0][1]["had_error"] is False


class TestPreemption:
    """Verify V2 heartbeat pause/resume works for user preemption."""

    def test_pause_resume_lifecycle(self, tmp_path):
        hb = _make_heartbeat_integ(tmp_path, agent_id="architect", chat_file="heartbeat.json", interval_seconds=3600)
        hb.start()
        assert hb.is_running() is True
        assert hb.is_paused() is False

        # Simulate user preemption
        hb.pause()
        assert hb.is_paused() is True
        assert hb.is_running() is True  # Still running, just paused

        # Simulate user turn completed
        hb.resume()
        assert hb.is_paused() is False
        assert hb.is_running() is True

        hb.stop()

    def test_stop_while_paused(self, tmp_path):
        hb = _make_heartbeat_integ(tmp_path, interval_seconds=3600)
        hb.start()
        hb.pause()
        assert hb.is_paused() is True

        # Stop should work even while paused
        status = hb.stop()
        assert status["running"] is False


class TestHeartbeatMdIntegration:
    """Verify HEARTBEAT.md content flows into the request message."""

    def test_heartbeat_md_content_in_prompt(self, tmp_path):
        captured = []
        md_content = "# Daily Checklist\n- Check email\n- Review calendar\n- Update TODO"
        (tmp_path / "HEARTBEAT.md").write_text(md_content, encoding="utf-8")

        hb = _make_heartbeat_integ(tmp_path, agent_id="architect", chat_file="heartbeat.json",
                                    route_handler_factory=_fake_route_handler_factory_capturing(captured))
        hb._running = True
        hb._execute_beat()

        req = captured[0]
        assert "# Daily Checklist" in req["message"]
        assert "- Check email" in req["message"]
        assert "Contents of HEARTBEAT.md:" in req["message"]

    def test_no_heartbeat_md_still_works(self, tmp_path):
        captured = []
        # No HEARTBEAT.md file exists

        hb = _make_heartbeat_integ(tmp_path, agent_id="architect", chat_file="heartbeat.json",
                                    route_handler_factory=_fake_route_handler_factory_capturing(captured))
        hb._running = True
        hb._execute_beat()

        req = captured[0]
        assert "Contents of HEARTBEAT.md:" not in req["message"]
        # Should still have the base prompt
        assert "HEARTBEAT_OK" in req["message"]
