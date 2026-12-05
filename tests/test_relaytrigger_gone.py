"""POST /api/relay/trigger and /api/relay/trigger/stream are refused in plain words.

The non-stream route never could answer (it once called an undefined name;
then it was deleted to 404). oneengine-a closed the stream route too: it ran
the old engine. Both now answer the plain old-engine refusal (410) through
the real RelayHandler.do_POST in server.py, and the old engine is never reached.
"""
from __future__ import annotations

import ast
import json
import textwrap
import types
from io import BytesIO
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PY = REPO_ROOT / "server.py"


def _load_do_post(*, extra_globals=None):
    """Bind the real RelayHandler.do_POST from server.py, not a retyped copy."""
    src = SERVER_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    segment = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "RelayHandler":
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and child.name == "do_POST":
                    segment = ast.get_source_segment(src, child)
                    break
    assert segment, "RelayHandler.do_POST not found in server.py"
    ns = {
        "origin_guard": types.SimpleNamespace(guard=lambda handler: False),
        "json": json,
    }
    if extra_globals:
        ns.update(extra_globals)
    exec(textwrap.dedent(segment), ns)
    return ns["do_POST"]


class _Handler:
    """Minimal POST target: path, body, and the status do_POST actually sent."""

    def __init__(self, path, body=b"{}"):
        self.path = path
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status = None
        self._response_started = False

    def send_response(self, code, message=None):
        self.status = code
        self._response_started = True

    def send_header(self, name, value):
        pass

    def end_headers(self):
        pass


def _post(path, body=b"{}", extra_globals=None):
    calls = []

    def create_route_handler(**kwargs):
        calls.append(("create_route_handler", kwargs))
        raise AssertionError("the old engine's route handler was reached")

    ns = {
        "create_route_handler": create_route_handler,
        "get_active_project_root": lambda: "/tmp/project",
        "RELAY_DIR": "/tmp/relay",
        "workspace": types.SimpleNamespace(get_chats_dir=lambda: "/tmp/chats"),
    }
    ns.update(extra_globals or {})
    handler = _Handler(path, body)
    _load_do_post(extra_globals=ns)(handler)
    return handler, calls


def _refusal(handler):
    return json.loads(handler.wfile.getvalue().decode("utf-8"))


def test_post_relay_trigger_is_refused_in_plain_words():
    """oneengine-a: the old non-stream route (once 404) now answers the plain old-engine refusal."""
    from server.routes.one_engine import OLD_ENGINE_REMOVED

    handler, calls = _post("/api/relay/trigger")
    assert handler.status == 410, "POST /api/relay/trigger must be refused; got %s" % handler.status
    body = _refusal(handler)
    assert body["ok"] is False and body["error"] == OLD_ENGINE_REMOVED
    assert calls == []


def test_post_relay_trigger_stream_is_refused_and_never_reaches_the_old_engine():
    """oneengine-a: before, this route handed the request to the old engine's
    AgentRouteHandler.handle_relay_trigger. The page's relay hop now runs on
    /api/engine-rebuild/chat, so an old cached tab posting here gets the plain
    refusal (never silence) and the old engine is never reached."""
    from server.routes.one_engine import OLD_ENGINE_REMOVED

    handler, calls = _post("/api/relay/trigger/stream", b'{"prompt":"hi"}')
    assert handler.status == 410, handler.status
    body = _refusal(handler)
    assert body["error"] == OLD_ENGINE_REMOVED and body["route"] == "/api/relay/trigger/stream"
    assert "new engine" in body["error"]
    assert calls == [], "the old engine's route handler was reached: %s" % calls


def test_negative_an_unknown_route_still_falls_through_to_404():
    """The refusal is for the old engine's routes only; the fall-through is unchanged."""
    handler, calls = _post("/api/relay/triggerx")
    assert handler.status == 404
    assert calls == []
