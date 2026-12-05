"""test_stop_broker.py -- Epic A / interrupt-path-fix Task 1.

Covers the explicit per-session stop signal (stop_broker), the pump-level halt
semantics (a pump-equivalent loop breaks the instant is_stopped flips), and the
/api/engine-rebuild/stop route (raises the flag AND resolves a paused approval
into agent_runner's graceful ("cancel","stop") branch).
"""
import asyncio
import io
import json

import pytest

from server.engine_rebuild import stop_broker
from server.engine_rebuild import approval_broker as ab
from server.routes import engine_rebuild


# ---------------------------------------------------------------------------
# stop_broker primitives (GIL-safe dict flag)
# ---------------------------------------------------------------------------

def test_set_then_is_stopped():
    stop_broker.clear_stop("s1")
    stop_broker.set_stop("s1")
    assert stop_broker.is_stopped("s1") is True
    stop_broker.clear_stop("s1")


def test_clear_resets_flag():
    stop_broker.set_stop("s2")
    stop_broker.clear_stop("s2")
    assert stop_broker.is_stopped("s2") is False


def test_unknown_session_is_not_stopped():
    assert stop_broker.is_stopped("never-seen-session") is False


def test_clear_unknown_session_is_noop():
    # Must not raise when clearing a session that was never set.
    stop_broker.clear_stop("never-seen-session")
    assert stop_broker.is_stopped("never-seen-session") is False


# ---------------------------------------------------------------------------
# Pump-level halt semantics
# ---------------------------------------------------------------------------

def test_pump_equivalent_loop_halts_at_last_token_when_stop_flips():
    """A pump-equivalent loop (check-flag BEFORE pulling the next event) breaks
    the instant a /stop flips the flag mid-stream, cutting the response off at
    the last delivered token -- NOT letting it stream to its natural end.
    """
    sid = "pump-sess"
    stop_broker.clear_stop(sid)
    events = iter(["e0", "e1", "e2", "e3", "e4"])
    consumed = []
    stopped = False
    while True:
        if stop_broker.is_stopped(sid):   # the pump's pre-pull stop-check
            stopped = True
            break
        try:
            ev = next(events)
        except StopIteration:
            break
        consumed.append(ev)
        if ev == "e1":
            stop_broker.set_stop(sid)      # /stop arrives mid-stream after e1

    assert stopped is True
    # Halted on the NEXT iteration after e1 -- e2+ were never pulled (cut off at
    # the last delivered token, not streamed to the natural end at e4).
    assert consumed == ["e0", "e1"]
    stop_broker.clear_stop(sid)


def test_pump_equivalent_loop_runs_to_end_when_no_stop():
    """No /stop -> the pump-equivalent loop consumes every event (no spurious
    halt). Guards against the late-/stop race swallowing a clean turn.
    """
    sid = "pump-clean"
    stop_broker.clear_stop(sid)
    events = iter(["a", "b", "c"])
    consumed = []
    while True:
        if stop_broker.is_stopped(sid):
            break
        try:
            consumed.append(next(events))
        except StopIteration:
            break
    assert consumed == ["a", "b", "c"]


# ---------------------------------------------------------------------------
# /api/engine-rebuild/stop route
# ---------------------------------------------------------------------------

class _FakeHandler:
    """Minimal stand-in for the http.server handler the route consumes."""

    def __init__(self, body: bytes):
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *args, **kwargs):
        pass

    def end_headers(self):
        pass


def test_post_stop_route_sets_flag_and_returns_stopped():
    sid = "route-sess"
    stop_broker.clear_stop(sid)
    body = json.dumps({"session_id": sid}).encode("utf-8")
    handler = _FakeHandler(body)

    handled = engine_rebuild._post_stop(handler)

    assert handled is True
    resp = json.loads(handler.wfile.getvalue().decode("utf-8"))
    # stopall-a fold 2: the answer also names the turns it cancelled.
    assert resp["stopped"] is True and isinstance(resp["turns"], list)
    # _resolve_session_id leaves an [A-Za-z0-9_-] id untouched, so the flag is
    # keyed by exactly the id we passed.
    assert stop_broker.is_stopped(sid) is True
    stop_broker.clear_stop(sid)


def test_post_stop_route_uses_synthetic_session_id_fallback():
    """When session_id is omitted, the route resolves the SAME synthetic
    chat__agent id the stream pump uses, so the flag keys match.
    """
    body = json.dumps({"chat": "mychat.json", "agent_id": "claude"}).encode("utf-8")
    handler = _FakeHandler(body)

    engine_rebuild._post_stop(handler)

    # _resolve_session_id -> "mychat__claude"
    assert stop_broker.is_stopped("mychat__claude") is True
    stop_broker.clear_stop("mychat__claude")


@pytest.mark.asyncio
async def test_stop_cancel_resolves_paused_approval_to_graceful_cancel():
    """The /stop route's approval_broker.cancel_approval call resolves a paused
    approval with action="cancel" -- the value agent_runner's ("cancel","stop")
    branch keys off to emit the "not run" tool_result (no dangling tool_use).
    """
    sid = "approval-stop"
    fut = ab.register_approval(sid)
    assert ab.cancel_approval(sid) is True
    await asyncio.sleep(0)  # let call_soon_threadsafe deliver the result
    assert fut.done()
    assert fut.result()["action"] == "cancel"
