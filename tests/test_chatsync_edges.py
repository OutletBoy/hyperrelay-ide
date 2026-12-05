"""chatsync-core edge cases: streaming-elsewhere, concurrent-send, security.

Plan done-tests, both polarities. Playwright is not installed on this machine;
two StreamBroker subscribers (and later two Chrome CDP sessions) stand in
for two Playwright contexts.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture
def gate_mod():
    from server.chatsync import TurnGate
    TurnGate.reset_instance()
    return TurnGate()


def test_first_arrival_wins_the_turn(gate_mod):
    ok_a, _held = gate_mod.try_begin("a.json", action_id="a1", device_name="Desk")
    ok_b, held_b = gate_mod.try_begin("a.json", action_id="a2", device_name="Phone")
    assert ok_a is True
    assert ok_b is False
    assert held_b["action_id"] == "a1"


def test_a_second_chat_can_still_start_a_turn(gate_mod):
    """NEGATIVE for a global lock: chat B would be refused if the gate is not per-chat."""
    gate_mod.try_begin("a.json", action_id="a1")
    ok_b, _held = gate_mod.try_begin("b.json", action_id="b1")
    assert ok_b is True


def test_end_turn_releases_the_gate(gate_mod):
    """NEGATIVE for 'never released': the next send would stay turn_in_flight."""
    gate_mod.try_begin("a.json", action_id="a1")
    gate_mod.end("a.json")
    ok, _held = gate_mod.try_begin("a.json", action_id="a2")
    assert ok is True


class _FakeHandler:
    def __init__(self):
        import io
        self.status = None
        self.wfile = io.BytesIO()

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass


def test_send_route_rejects_with_turn_in_flight(tmp_path):
    """/api/send takes the chat's hold through send_turn_gate.begin_turn
    (moved out of routes/chat.py by phonesend-3): the first send goes on, a
    second send into the same chat is answered 409 turn_in_flight."""
    from server.chatsync import ChatEventLog, TurnGate
    from server.routes import send_turn_gate
    src = (REPO_ROOT / "server" / "routes" / "chat.py").read_text(encoding="utf-8")
    assert "send_turn_gate.begin_turn(" in src
    TurnGate.reset_instance()
    ChatEventLog.reset_instance()
    try:
        first, second = _FakeHandler(), _FakeHandler()
        assert send_turn_gate.begin_turn(first, "a.json", {"action_id": "a1"}, str(tmp_path)) is True
        assert first.status is None
        assert send_turn_gate.begin_turn(second, "a.json", {"action_id": "a2"}, str(tmp_path)) is False
        assert second.status == 409
        assert json.loads(second.wfile.getvalue())["error"] == "turn_in_flight"
    finally:
        TurnGate.reset_instance()
        ChatEventLog.reset_instance()


def test_watcher_applies_only_chunks_that_were_sent():
    """Streaming-elsewhere NEGATIVE: B never renders a chunk A did not send."""
    from server.chatsync import ChatSyncView, record_mutation, ChatEventLog
    from server.engine.stream_broker import StreamBroker

    ChatEventLog.reset_instance()
    broker = StreamBroker()
    _sub_a, q_a = broker.subscribe(chat_id="a.json")
    _sub_b, q_b = broker.subscribe(chat_id="a.json")
    event = record_mutation(
        "a.json",
        "message_chunk_streamed",
        {"message_id": "s1", "chunk": "Hello"},
        device_name="Desk",
    )
    broker.broadcast_chat_event(event)
    raw_a = q_a.get_nowait()
    raw_b = q_b.get_nowait()
    data_b = json.loads(raw_b.split("data: ", 1)[1].strip())
    watcher = ChatSyncView()
    watcher.apply(data_b)
    assert watcher.messages[0]["content"] == "Hello"
    assert "World" not in json.dumps(watcher.messages)
    assert "Hello" in raw_a


def test_note_sse_frame_records_a_text_delta_and_done_releases_the_turn():
    from server.chatsync import (
        ChatEventLog, TurnGate, note_sse_frame, last_seq_for,
    )

    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    TurnGate.get_instance().try_begin("a.json", action_id="a1", device_name="Desk")
    note_sse_frame("a.json", "event: text_delta\ndata: {\"chunk\": \"Hi\"}\n\n", device_name="Desk")
    note_sse_frame("a.json", "event: done\ndata: {}\n\n", device_name="Desk")
    log = ChatEventLog.get_instance()
    types = [e["type"] for e in log.events_after("a.json", 0)]
    assert "message_chunk_streamed" in types
    assert "turn_ended" in types
    ok, _held = TurnGate.get_instance().try_begin("a.json", action_id="next")
    assert ok is True
    assert last_seq_for("a.json") >= 2


class _FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def _clocked_gate(clock):
    from server.chatsync import ChatEventLog, TurnGate
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    gate = TurnGate.get_instance()
    gate._clock = clock
    return gate


def test_hold_with_frames_every_ten_seconds_for_five_minutes_is_not_expired():
    """Decision 4 (a): chunks keep the hold alive; removing last_seen refresh fails this."""
    from server.chatsync import note_sse_frame

    clock = _FakeClock(0.0)
    gate = _clocked_gate(clock)
    ok, _held = gate.try_begin("a.json", action_id="a1", device_name="Phone")
    assert ok is True
    note_sse_frame("a.json", "event: text_delta\ndata: {\"chunk\": \"x\"}\n\n")
    for _ in range(30):
        clock.advance(10)
        note_sse_frame("a.json", "event: text_delta\ndata: {\"chunk\": \"x\"}\n\n")
    ok2, held = gate.try_begin("a.json", action_id="a2")
    assert ok2 is False
    assert held["action_id"] == "a1"


def test_hold_just_under_the_idle_bound_is_not_expired():
    """NEGATIVE for the idle comparison operand: 119s with no frame must still hold."""
    clock = _FakeClock(0.0)
    gate = _clocked_gate(clock)
    gate.try_begin("a.json", action_id="a1")
    clock.advance(119)
    ok, held = gate.try_begin("a.json", action_id="a2")
    assert ok is False
    assert held["action_id"] == "a1"


def test_hold_with_no_frame_for_the_bound_is_expired_and_logs_stale():
    """Decision 4 (b): idle bound expires the hold, next send is accepted, log is stale."""
    import server.chatsync as chatsync
    from server.chatsync import ChatEventLog

    clock = _FakeClock(0.0)
    gate = _clocked_gate(clock)
    gate.try_begin("a.json", action_id="a1", device_name="Phone")
    clock.advance(120)
    ok, _held = gate.try_begin("a.json", action_id="a2", device_name="Desk")
    assert ok is True
    events = ChatEventLog.get_instance().events_after("a.json", 0)
    stale = [
        e for e in events
        if e.get("type") == "turn_ended" and (e.get("payload") or {}).get("reason") == "stale"
    ]
    assert stale, events
    assert getattr(chatsync, "TURN_GATE_IDLE_SECONDS", None) == 120


def test_stream_route_error_path_releases_the_gate():
    """Decision 4 (c): a frame arrived, then the route died -- error path drops the hold."""
    from server.chatsync import ChatEventLog, TurnGate, note_sse_frame

    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    TurnGate.get_instance().try_begin("a.json", action_id="a1", device_name="Desk")
    note_sse_frame("a.json", "event: text_delta\ndata: {\"chunk\": \"Hi\"}\n\n")
    note_sse_frame("a.json", "event: error\ndata: {\"message\": \"boom\"}\n\n")
    ok, _held = TurnGate.get_instance().try_begin("a.json", action_id="a2")
    assert ok is True
    src = (REPO_ROOT / "server" / "engine" / "routes.py").read_text(encoding="utf-8")
    idx = src.index("except Exception as inner_e")
    error_block = src[idx:idx + 700]
    assert "note_sse_frame" in error_block or "TurnGate" in error_block


def test_badge_and_notice_live_in_the_client():
    src = (REPO_ROOT / "js" / "features" / "chatsync" / "chat-sync.js").read_text(
        encoding="utf-8"
    )
    assert "hr-chatsync-badge" in src
    assert "streaming from" in src
    assert "hr-chatsync-notice" in src
    assert "turn_in_flight" in src or "turn_in_flight" in (
        REPO_ROOT / "js" / "features" / "streaming" / "stream-controller.js"
    ).read_text(encoding="utf-8")


def test_composer_disable_is_tied_to_turn_started_and_ended():
    """The watcher's Send/Stop follow turn_started and turn_ended (one chat,
    one turn); the text box itself stays open (phonesend-3)."""
    src = (REPO_ROOT / "js" / "features" / "chatsync" / "chat-sync.js").read_text(
        encoding="utf-8"
    )
    assert "turn_started" in src
    assert "turn_ended" in src
    assert "prompt-input" in src or "setStreamingState" in src


def test_subscribe_without_the_phoneaccess_key_is_403_and_carries_no_events():
    """Security: no access -> 403 recorded, nothing received."""
    from server.phoneaccess import PhoneAccessGate, PhoneAccessMixin, SESSION_COOKIE_NAME
    import http.server
    import socketserver
    import threading
    from test_phoneaccess_bind import raw_get, status_of

    gate = PhoneAccessGate("0.0.0.0")

    class Handler(PhoneAccessMixin, http.server.BaseHTTPRequestHandler):
        phoneaccess_gate = gate

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"event: chatsync\ndata: {\"seq\": 1}\n\n")

        def log_message(self, *args):
            pass

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as httpd:
        httpd.allow_reuse_address = True
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            raw = raw_get("127.0.0.1", port, "/api/agent/v1/subscribe")
            assert status_of(raw) == 403
            assert "event: chatsync" not in raw
        finally:
            httpd.shutdown()


def test_subscribe_with_the_phoneaccess_session_is_never_refused():
    """Security NEGATIVE: a session WITH access is never refused."""
    from server.phoneaccess import PhoneAccessGate, PhoneAccessMixin, SESSION_COOKIE_NAME
    import http.server
    import socketserver
    import threading
    from test_phoneaccess_bind import raw_get, status_of

    gate = PhoneAccessGate("0.0.0.0")

    class Handler(PhoneAccessMixin, http.server.BaseHTTPRequestHandler):
        phoneaccess_gate = gate

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"event: chatsync\ndata: {\"seq\": 1}\n\n")

        def log_message(self, *args):
            pass

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as httpd:
        httpd.allow_reuse_address = True
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            cookie = "%s=%s" % (SESSION_COOKIE_NAME, gate.session)
            raw = raw_get(
                "127.0.0.1", port, "/api/agent/v1/subscribe",
                headers={"Cookie": cookie},
            )
            assert status_of(raw) != 403
            assert status_of(raw) == 200
            assert "event: chatsync" in raw
        finally:
            httpd.shutdown()


def test_catchup_uses_the_same_phoneaccess_gate_not_a_parallel_one():
    src = (REPO_ROOT / "server" / "routes" / "chatsync.py").read_text(encoding="utf-8")
    assert "PhoneAccessGate" not in src
    assert "authorize(" not in src
