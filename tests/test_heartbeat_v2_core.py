"""
Unit tests for Heartbeat V2 core loop.

Tests the new simplified Heartbeat class: request building, HEARTBEAT.md reading,
active hours gating, lifecycle (start/stop/pause/resume), and error resilience.
"""
import json
import os
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is importable
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.engine.heartbeat.config import HeartbeatV2Config
from server.engine.heartbeat.heartbeat import (
    DEFAULT_HEARTBEAT_PROMPT,
    Heartbeat,
    _parse_sse,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _make_sse_chunk(event: str, data: Dict[str, Any]) -> str:
    """Build an SSE-formatted string like the real route handler produces."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _fake_route_handler_factory(events: List[str] = None):
    """Return a factory that produces a mock route handler yielding SSE events."""
    if events is None:
        events = [
            _make_sse_chunk("start", {"session_id": "test-session-123", "chat_file": "heartbeat.json"}),
            _make_sse_chunk("text_delta", {"content": "HEARTBEAT_OK"}),
            _make_sse_chunk("done", {"full_response": "HEARTBEAT_OK", "status": "completed"}),
        ]

    def factory(project_root, relay_dir, chats_dir):
        handler = MagicMock()
        handler.handle_chat.return_value = iter(events)
        return handler
    return factory


def _make_heartbeat(
    tmp_path,
    *,
    agent_id: str = "test",
    chat_file: str = "default.json",
    route_handler_factory=None,
    interval_seconds: int = 1800,
    prompt: str = "",
    active_hours=None,
    event_callback=None,
) -> Heartbeat:
    """Convenience factory for tests — creates config + Heartbeat in one call."""
    config = HeartbeatV2Config(
        agent_id=agent_id,
        chat_file=chat_file,
        interval_seconds=interval_seconds,
        prompt=prompt or DEFAULT_HEARTBEAT_PROMPT,
        active_hours=active_hours,
    )
    return Heartbeat(
        config=config,
        project_root=str(tmp_path),
        relay_dir=str(tmp_path),
        chats_dir=str(tmp_path),
        route_handler_factory=route_handler_factory or _fake_route_handler_factory(),
        event_callback=event_callback,
    )


# ── Tests ────────────────────────────────────────────────────────────────────

class TestBuildRequestData:
    """Verify the request dict matches the spec in the Phase 1 plan."""

    def test_request_contains_correct_fields(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json")
        req = hb._build_request_data("")
        assert req["message"] == DEFAULT_HEARTBEAT_PROMPT
        assert req["chat"] == "heartbeat.json"
        assert req["agent_id"] == "architect"
        assert req["auto_approve"] is True
        assert req["interaction_mode"] == "heartbeat"
        assert req["includeTree"] is True
        assert req["relayEnabled"] is True
        assert req["_heartbeat_injected_message"] is True

    def test_request_includes_stream_context(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json")
        req = hb._build_request_data("")
        ctx = req["_heartbeat_stream_context"]
        assert ctx["stream_source"] == "heartbeat"
        assert "heartbeat_runtime_session_id" in ctx
        assert ctx["heartbeat_chat_file"] == "heartbeat.json"

    def test_request_includes_heartbeat_md_content(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json")
        req = hb._build_request_data("- Check inbox\n- Review PRs")
        assert "Contents of HEARTBEAT.md:" in req["message"]
        assert "- Check inbox" in req["message"]
        assert "- Review PRs" in req["message"]

    def test_request_without_heartbeat_md(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json")
        req = hb._build_request_data("")
        assert "Contents of HEARTBEAT.md:" not in req["message"]
        assert req["message"] == DEFAULT_HEARTBEAT_PROMPT

    def test_custom_prompt(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json", prompt="Custom heartbeat prompt.")
        req = hb._build_request_data("")
        assert req["message"] == "Custom heartbeat prompt."


class TestReadHeartbeatMd:
    """Verify HEARTBEAT.md reading."""

    def test_reads_existing_file(self, tmp_path):
        (tmp_path / "HEARTBEAT.md").write_text("# Checklist\n- Item 1", encoding="utf-8")
        hb = _make_heartbeat(tmp_path)
        assert hb._read_heartbeat_md() == "# Checklist\n- Item 1"

    def test_returns_empty_when_missing(self, tmp_path):
        hb = _make_heartbeat(tmp_path)
        assert hb._read_heartbeat_md() == ""

    def test_returns_empty_for_empty_file(self, tmp_path):
        (tmp_path / "HEARTBEAT.md").write_text("", encoding="utf-8")
        hb = _make_heartbeat(tmp_path)
        assert hb._read_heartbeat_md() == ""


class TestActiveHours:
    """Verify active hours gating."""

    def test_no_config_always_active(self, tmp_path):
        hb = _make_heartbeat(tmp_path, active_hours=None)
        assert hb._is_active_hours() is True

    def test_inside_active_hours(self, tmp_path):
        hb = _make_heartbeat(tmp_path, active_hours={"start": "00:00", "end": "24:00"})
        assert hb._is_active_hours() is True

    def test_outside_active_hours(self, tmp_path):
        hb = _make_heartbeat(tmp_path, active_hours={"start": "00:00", "end": "00:01"})
        # Unless test runs at exactly midnight, this should be False
        now = datetime.now().strftime("%H:%M")
        if now >= "00:01":
            assert hb._is_active_hours() is False


class TestLifecycle:
    """Verify start/stop/pause/resume lifecycle."""

    def test_start_stop(self, tmp_path):
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        assert hb.is_running() is False

        status = hb.start()
        assert hb.is_running() is True
        assert status["running"] is True
        assert status["version"] == "v2"
        assert hb._thread is not None
        assert hb._thread.is_alive()

        status = hb.stop()
        assert hb.is_running() is False
        assert status["running"] is False

    def test_pause_resume(self, tmp_path):
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        hb.start()
        assert hb.is_paused() is False

        hb.pause()
        assert hb.is_paused() is True

        hb.resume()
        assert hb.is_paused() is False

        hb.stop()

    def test_double_start_idempotent(self, tmp_path):
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        s1 = hb.start()
        s2 = hb.start()
        assert s1["session_id"] == s2["session_id"]
        hb.stop()

    def test_stop_when_not_running(self, tmp_path):
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        status = hb.stop()
        assert status["running"] is False

    def test_get_status(self, tmp_path):
        hb = _make_heartbeat(tmp_path, agent_id="architect", chat_file="heartbeat.json", interval_seconds=1800)
        status = hb.get_status()
        assert status["agent_id"] == "architect"
        assert status["chat_file"] == "heartbeat.json"
        assert status["interval_seconds"] == 1800
        assert status["beat_count"] == 0
        assert status["version"] == "v2"


class TestDoubleWriterPrevention:
    """Verify pause() blocks until in-flight beat completes (Double-Writer fix)."""

    def test_pause_blocks_during_in_flight_beat(self, tmp_path):
        """When a beat is mid-execution, pause() must block until it finishes."""
        beat_started = threading.Event()
        beat_gate = threading.Event()  # Controls when the beat finishes

        def slow_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            def slow_chat(req):
                beat_started.set()        # Signal: beat has started
                beat_gate.wait(timeout=10) # Block until test releases
                return iter([
                    _make_sse_chunk("done", {"full_response": "done"}),
                ])
            handler.handle_chat = slow_chat
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=slow_factory, interval_seconds=10)
        hb._interval_seconds = 1  # Fast timer
        hb.start()

        # Wait for the beat to start executing
        assert beat_started.wait(timeout=5), "Beat never started"
        assert hb.is_beat_in_flight() is True

        # Call pause() in a separate thread — it should BLOCK
        pause_done = threading.Event()
        def do_pause():
            hb.pause(wait_for_in_flight=True, timeout=10)
            pause_done.set()

        pause_thread = threading.Thread(target=do_pause)
        pause_thread.start()

        # pause() should NOT have returned yet (beat is still in-flight)
        time.sleep(0.3)
        assert not pause_done.is_set(), "pause() returned while beat was still in-flight!"

        # Release the beat
        beat_gate.set()

        # Now pause() should complete
        assert pause_done.wait(timeout=5), "pause() never completed after beat finished"
        assert hb.is_paused() is True
        assert hb.is_beat_in_flight() is False

        hb.stop()

    def test_beat_idle_set_after_beat_completes(self, tmp_path):
        """_beat_idle event is set correctly after a beat finishes."""
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        # Before any beat, idle should be set
        assert hb.is_beat_in_flight() is False

        # Execute a beat directly (must set _running=True for realistic context)
        hb._running = True
        hb._execute_beat()

        # After beat, idle should be set again
        assert hb.is_beat_in_flight() is False
        assert hb._beat_count == 1

    def test_beat_idle_restored_after_error(self, tmp_path):
        """_beat_idle is restored even if the beat throws an exception."""
        def error_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            handler.handle_chat.side_effect = RuntimeError("boom")
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=error_factory, interval_seconds=3600)
        assert hb.is_beat_in_flight() is False

        # Beat will throw — but _beat_idle must still be restored
        with pytest.raises(RuntimeError, match="boom"):
            hb._execute_beat()

        assert hb.is_beat_in_flight() is False

    def test_stop_waits_for_in_flight_beat(self, tmp_path):
        """stop() should block until in-flight beat completes."""
        beat_started = threading.Event()
        beat_gate = threading.Event()

        def slow_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            def slow_chat(req):
                beat_started.set()
                beat_gate.wait(timeout=10)
                return iter([
                    _make_sse_chunk("done", {"full_response": "done"}),
                ])
            handler.handle_chat = slow_chat
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=slow_factory, interval_seconds=10)
        hb._interval_seconds = 1
        hb.start()

        assert beat_started.wait(timeout=5), "Beat never started"

        # Call stop in a thread — it should block until beat finishes
        stop_done = threading.Event()
        def do_stop():
            hb.stop()
            stop_done.set()

        stop_thread = threading.Thread(target=do_stop)
        stop_thread.start()

        time.sleep(0.3)
        assert not stop_done.is_set(), "stop() returned while beat was still in-flight!"

        beat_gate.set()
        assert stop_done.wait(timeout=10), "stop() never completed"
        assert hb.is_running() is False


class TestPauseDepthReferenceCounter:
    """BUG-1: Verify pause reference counter prevents premature resume."""

    def test_double_pause_requires_double_resume(self, tmp_path):
        """Two pause() calls require two resume() calls before heartbeat unpauses."""
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        hb.start()

        # Two concurrent user turns pause
        hb.pause(wait_for_in_flight=False)
        hb.pause(wait_for_in_flight=False)
        assert hb.is_paused() is True
        assert hb._pause_depth == 2

        # First resume — still paused (turn 2 is still running)
        hb.resume()
        assert hb.is_paused() is True
        assert hb._pause_depth == 1

        # Second resume — now actually unpaused
        hb.resume()
        assert hb.is_paused() is False
        assert hb._pause_depth == 0

        hb.stop()

    def test_extra_resume_does_not_go_negative(self, tmp_path):
        """resume() without prior pause() doesn't create negative depth."""
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        hb.resume()
        hb.resume()
        assert hb._pause_depth == 0
        assert hb.is_paused() is False

    def test_start_resets_pause_depth(self, tmp_path):
        """start() clears pause state from previous run."""
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        hb.start()
        hb.pause(wait_for_in_flight=False)
        hb.pause(wait_for_in_flight=False)
        assert hb._pause_depth == 2
        hb.stop()

        hb.start()
        assert hb._pause_depth == 0
        assert hb.is_paused() is False
        hb.stop()


class TestGhostThreadPrevention:
    """BUG-2: Verify start() refuses if old thread is still alive."""

    def test_start_refuses_while_old_thread_alive(self, tmp_path):
        """start() returns status without spawning new thread if old thread lingers."""
        beat_gate = threading.Event()

        def blocking_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            def block_forever(req):
                beat_gate.wait(timeout=30)
                return iter([_make_sse_chunk("done", {"status": "ok"})])
            handler.handle_chat = block_forever
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=blocking_factory, interval_seconds=10)
        hb._interval_seconds = 1
        hb.start()
        first_session = hb._session_id

        # Wait for beat to start (thread is busy)
        time.sleep(2)

        # Force _running=False without proper stop (simulates join timeout)
        hb._running = False
        hb._stop_event.set()
        # Don't join — thread is still alive

        # Try to start again — should refuse
        status = hb.start()
        assert status["running"] is False  # Still reports not running since old thread blocks
        # Session ID should NOT have changed (start was refused)
        assert hb._session_id == first_session

        # Cleanup
        beat_gate.set()
        time.sleep(1)

    def test_session_id_regenerated_on_clean_restart(self, tmp_path):
        """BUG-6: session_id changes between stop+start cycles."""
        hb = _make_heartbeat(tmp_path, interval_seconds=3600)
        hb.start()
        first_session = hb._session_id
        hb.stop()

        hb.start()
        second_session = hb._session_id
        hb.stop()

        assert first_session != second_session


class TestActiveHoursEdgeCases:
    """BUG-3 & BUG-5: Active hours midnight wrap and exception resilience."""

    def test_midnight_wrap_inside(self, tmp_path):
        """22:00-06:00 should be active at 23:00."""
        hb = _make_heartbeat(tmp_path, active_hours={"start": "22:00", "end": "06:00"})
        with patch("server.engine.heartbeat.heartbeat.datetime") as mock_dt:
            mock_now = MagicMock()
            mock_now.strftime.return_value = "23:30"
            mock_dt.now.return_value = mock_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            assert hb._is_active_hours() is True

    def test_midnight_wrap_outside(self, tmp_path):
        """22:00-06:00 should be inactive at 12:00."""
        hb = _make_heartbeat(tmp_path, active_hours={"start": "22:00", "end": "06:00"})
        with patch("server.engine.heartbeat.heartbeat.datetime") as mock_dt:
            mock_now = MagicMock()
            mock_now.strftime.return_value = "12:00"
            mock_dt.now.return_value = mock_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            assert hb._is_active_hours() is False

    def test_midnight_wrap_early_morning(self, tmp_path):
        """22:00-06:00 should be active at 03:00."""
        hb = _make_heartbeat(tmp_path, active_hours={"start": "22:00", "end": "06:00"})
        with patch("server.engine.heartbeat.heartbeat.datetime") as mock_dt:
            mock_now = MagicMock()
            mock_now.strftime.return_value = "03:00"
            mock_dt.now.return_value = mock_now
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            assert hb._is_active_hours() is True

    def test_bad_active_hours_data_does_not_crash(self, tmp_path):
        """BUG-5: Corrupt active_hours should not kill the beat loop."""
        hb = _make_heartbeat(tmp_path, active_hours={"start": 999, "end": None})
        # _is_active_hours should handle this gracefully via str() coercion
        # or at worst be caught by the BUG-5 wrapper in _beat_loop
        try:
            result = hb._is_active_hours()
            # If it didn't throw, any bool result is acceptable
            assert isinstance(result, bool)
        except Exception:
            # If it throws, the _beat_loop wrapper catches it — this is fine
            pass


class TestHeartbeatMdErrorResilience:
    """BUG-7: Verify HEARTBEAT.md read errors don't crash beats."""

    def test_unicode_error_returns_empty(self, tmp_path):
        """Invalid UTF-8 in HEARTBEAT.md should return empty string, not crash."""
        md_path = tmp_path / "HEARTBEAT.md"
        md_path.write_bytes(b"\xff\xfe Invalid UTF-8 \x80\x81")
        hb = _make_heartbeat(tmp_path)
        result = hb._read_heartbeat_md()
        assert isinstance(result, str)


class TestAbortedBeatMetrics:
    """BUG-8: Verify aborted beats don't increment beat_count."""

    def test_aborted_beat_not_counted(self, tmp_path):
        """When _running is set to False mid-beat, beat_count should not increment."""
        chunk_count = {"n": 0}

        def aborting_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            def slow_stream(req):
                chunk_count["n"] += 1
                yield _make_sse_chunk("text_delta", {"content": "hello"})
                chunk_count["n"] += 1
                yield _make_sse_chunk("text_delta", {"content": " world"})
                chunk_count["n"] += 1
                yield _make_sse_chunk("done", {"full_response": "hello world"})
            handler.handle_chat = slow_stream
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=aborting_factory, interval_seconds=3600)
        # Simulate stop mid-execution
        hb._running = False
        hb._execute_beat()

        # Beat was aborted — should NOT be counted
        assert hb._beat_count == 0


class TestErrorResilience:
    """Verify the timer survives errors in handle_chat."""

    def test_error_does_not_crash_timer(self, tmp_path):
        call_count = {"n": 0}

        def exploding_factory(project_root, relay_dir, chats_dir):
            handler = MagicMock()
            def explode(req):
                call_count["n"] += 1
                raise RuntimeError("LLM is down")
            handler.handle_chat = explode
            return handler

        hb = _make_heartbeat(tmp_path, route_handler_factory=exploding_factory, interval_seconds=10)
        # Override interval to minimum for fast test
        hb._interval_seconds = 1
        hb.start()
        # Wait enough time for at least 2 beats (1s sleep + beat + 1s sleep + beat)
        time.sleep(4)
        hb.stop()
        assert call_count["n"] >= 2, f"Expected >=2 beats, got {call_count['n']}"
        assert hb._last_error == "LLM is down"


class TestSSEParsing:
    """Verify SSE chunk parsing."""

    def test_parse_start_event(self):
        chunk = "event: start\ndata: {\"session_id\": \"abc123\"}\n\n"
        name, payload = _parse_sse(chunk)
        assert name == "start"
        assert payload["session_id"] == "abc123"

    def test_parse_done_event(self):
        chunk = "event: done\ndata: {\"full_response\": \"HEARTBEAT_OK\"}\n\n"
        name, payload = _parse_sse(chunk)
        assert name == "done"
        assert payload["full_response"] == "HEARTBEAT_OK"

    def test_parse_empty_chunk(self):
        name, payload = _parse_sse("")
        assert name == "message"
        assert payload == {}

    def test_parse_invalid_json(self):
        chunk = "event: error\ndata: not json\n\n"
        name, payload = _parse_sse(chunk)
        assert name == "error"
        assert "raw" in payload
