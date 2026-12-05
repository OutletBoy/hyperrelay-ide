"""sf-4 capability: the settings section is named Routines, and its heartbeat
endpoints answer. oneengine-a: each beat was a turn of the old engine, so
start is now refused in plain words and no beat runs; status and stop stay
open. (Before oneengine-a this file proved beats fired on a schedule.)

This drives the SAME endpoints the section's "Heartbeat runtime" card calls
(POST /api/heartbeat/start, GET /api/heartbeat/status, POST
/api/heartbeat/stop through server/routes/heartbeat.py), with the request
body shape that card sends. Only the model call is scripted: the route
handler factory returns a fake that answers HEARTBEAT_OK, so no provider is
contacted. The project, relay and chats folders are pytest temp dirs.

Plan: docs/PLANS/done/loop-cost-and-ops/2026-09-19-sf4-retire-the-loop-settings-section-move-the-heartbeat.md
Run:  py -m pytest tests/test_sf4_routines_heartbeat.py -v
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server.engine.heartbeat.heartbeat_service import reset_heartbeat_service_cache  # noqa: E402
from server.routes import heartbeat as heartbeat_route  # noqa: E402

CATALOG = ROOT / "js" / "components" / "settings" / "settings-catalog.js"
FIXTURE = ROOT / "tests" / "settings_redesign" / "sf4-routines-section-rows.json"
AGENT = "sf4-routines-agent"
CHAT = "sf4-routines-chat.json"


def section_label(section_id: str) -> str:
    text = CATALOG.read_text(encoding="utf-8")
    # Today's catalog form: section('<id>', '<label>', '<icon>', '<sentence>')
    # (settings-catalog.js; the older `{ id: ..., label: ... }` literal is gone).
    match = re.search(r"""section\(\s*(['"])%s\1\s*,\s*(['"])(.*?)\2""" % re.escape(section_id), text)
    assert match, "section %s is missing from settings-catalog.js" % section_id
    return match.group(3)


class FakeHttp:
    """The slice of BaseHTTPRequestHandler the heartbeat route touches."""

    def __init__(self, body=None):
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _sse(event, data):
    return "event: %s\ndata: %s\n\n" % (event, json.dumps(data))


@pytest.fixture
def routed(tmp_path, monkeypatch):
    calls = []

    def factory(project_root=None, relay_dir=None, chats_dir=None):
        handler = MagicMock()

        def handle_chat(*args, **kwargs):
            calls.append(1)
            return iter([
                _sse("start", {"session_id": "sf4", "chat_file": CHAT}),
                _sse("text_delta", {"content": "HEARTBEAT_OK"}),
                _sse("done", {"full_response": "HEARTBEAT_OK", "status": "completed"}),
            ])

        handler.handle_chat.side_effect = handle_chat
        return handler

    for sub in ("project", "relay", "chats"):
        (tmp_path / sub).mkdir()
    state = heartbeat_route.state
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(tmp_path / "project"), raising=False)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"), raising=False)
    monkeypatch.setattr(state, "chats_dir", str(tmp_path / "chats"), raising=False)
    monkeypatch.setattr(state, "create_route_handler", factory, raising=False)
    reset_heartbeat_service_cache()
    yield calls
    reset_heartbeat_service_cache()


def _post(path, body):
    http = FakeHttp(body)
    assert heartbeat_route.handle_post(http, path) is True
    return http


def _status():
    http = FakeHttp()
    assert heartbeat_route.handle_get(http, "/api/heartbeat/status",
                                      {"agent_id": [AGENT], "chat_file": [CHAT]}) is True
    return http.json()


def _wait_for_beat(seconds):
    deadline = time.time() + seconds
    beats = 0
    while time.time() < deadline:
        beats = int(_status().get("beat_count") or 0)
        if beats >= 1:
            break
        time.sleep(0.05)
    return beats


def test_the_section_that_carries_the_heartbeat_rows_is_labelled_routines():
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ids = [row["id"] for row in payload["rows"]]
    assert payload["sectionId"] == "loop"
    assert "loop.heartbeat-enabled" in ids and "loop.heartbeat-runtime" in ids
    assert section_label(payload["sectionId"]) == "Routines"


def test_heartbeat_start_is_refused_in_plain_words_and_never_beats_status_and_stop_stay_open(routed):
    """oneengine-a (ruled by SUPERVISOR 2026-10-29): each beat ran a turn of the OLD engine, so
    starting Heartbeat is refused until it is rebuilt as Routines on the new engine. Before
    oneengine-a this test proved the start ran beats; it now proves the start runs none, says why
    in words the Routines card shows, and leaves status and stop answering."""
    from server.routes.one_engine import HEARTBEAT_ON_OLD_ENGINE

    assert section_label("loop") == "Routines"
    assert _status().get("running") in (None, False), "runtime running before start"

    # The body the Routines section's runtime card sends (heartbeat-runtime-section.js).
    started = _post("/api/heartbeat/start", {
        "agent_id": AGENT, "chat_file": CHAT,
        "config": {"interval_minutes": 30, "task_dispatch_enabled": True},
    })
    assert started.status == 410, started.wfile.getvalue()
    body = started.json()
    assert body["ok"] is False
    assert body["error"] == HEARTBEAT_ON_OLD_ENGINE
    assert "new engine" in body["error"] and body["code"] == "old_engine_removed"

    # No beat runs: the old engine's turn (the scripted model call) is never reached.
    assert _wait_for_beat(1.5) == 0
    assert routed == [], "a refused start still reached the old engine's model call"
    live = _status()
    assert live["ok"] is True and live.get("running") in (None, False)

    # Stop stays open (nothing is left that cannot be stopped); it finds nothing to stop.
    stopped = _post("/api/heartbeat/stop", {"agent_id": AGENT, "chat_file": CHAT})
    assert stopped.status == 200, stopped.wfile.getvalue()
    assert stopped.json()["ok"] is True and stopped.json()["session"] is None


def test_start_without_an_agent_is_refused(routed):
    http = _post("/api/heartbeat/start", {"chat_file": CHAT})
    assert http.status == 410 and http.json()["ok"] is False
    assert routed == []


def test_stop_without_an_agent_still_asks_for_one(routed):
    """Negative neighbour: only start is closed; stop keeps its own validation."""
    http = _post("/api/heartbeat/stop", {"chat_file": CHAT})
    assert http.status == 400 and http.json()["ok"] is False


def test_negative_a_heartbeat_that_never_beats_is_caught(routed, monkeypatch):
    """The beat wait is not vacuous: with the beat body disabled it reads 0."""
    from server.engine.heartbeat.heartbeat import Heartbeat
    monkeypatch.setattr(Heartbeat, "_execute_beat", lambda self, **kw: None)
    _post("/api/heartbeat/start", {"agent_id": AGENT, "chat_file": CHAT, "config": {}})
    try:
        assert _wait_for_beat(1.5) == 0
        assert routed == [], "a disabled beat still reached the model call"
    finally:
        _post("/api/heartbeat/stop", {"agent_id": AGENT, "chat_file": CHAT})
