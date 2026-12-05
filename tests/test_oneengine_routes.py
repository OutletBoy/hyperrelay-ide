"""oneengine-a -- the person can never reach the old engine (server side + the page tests).

Plan: docs/PLANS/rebuild-engine/2026-10-29-oneengine-the-new-engine-is-the-only-engine.md

Every route that ran a turn on the old engine (server/engine/) or the legacy V1
path answers one plain refusal and runs nothing; the stored engine setting from
any past version is read as the new engine and rewritten once; the new engine's
own route never points anyone back at the old one. The last test runs the page
tests (tests/test_oneengine_ui.js) so the runner's pytest check line covers them.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from server.routes import dispatch_post, one_engine
from server.routes import settings as settings_routes
from server.routes import engine_rebuild as engine_rebuild_routes
from server.routes.shared_state import state

ROOT = Path(__file__).resolve().parents[1]


class Handler:
    def __init__(self, path: str, payload=None, raw: bytes | None = None) -> None:
        body = raw if raw is not None else json.dumps(payload or {}).encode("utf-8")
        self.path = path
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status_code = None
        self.response_headers = []
        self._response_started = False

    def send_response(self, code: int) -> None:
        self.status_code = code
        self._response_started = True

    def send_header(self, name: str, value: str) -> None:
        self.response_headers.append((name, value))

    def end_headers(self) -> None:
        return None

    def body(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


@pytest.fixture
def no_old_engine(monkeypatch):
    """Any attempt to build the old engine's route handler, or run the V1 send, fails the test."""
    def _old_engine(*_a, **_k):
        raise AssertionError("the old engine was reached")

    monkeypatch.setattr(state, "create_route_handler", _old_engine, raising=False)
    import server.routes.external_ai_nonstream as nonstream
    monkeypatch.setattr(nonstream, "handle_external_ai_nonstream", _old_engine)
    import server.routes.external_ai as external_ai
    monkeypatch.setattr(external_ai, "stream_gemini_response", _old_engine)
    monkeypatch.setattr(external_ai, "stream_claude_response", _old_engine)
    monkeypatch.setattr(external_ai, "stream_openai_response", _old_engine)
    return _old_engine


# ----------------------------------------------------------------- old routes

@pytest.mark.parametrize("route", one_engine.OLD_ENGINE_ROUTES)
def test_each_old_route_refuses_with_the_plain_message(route, no_old_engine):
    h = Handler(route, {"message": "hi", "agent_id": "a1", "engine_mode": "stable", "session_id": "s"})
    assert dispatch_post(h) is True
    assert h.status_code == 410
    body = h.body()
    assert body["error"] == one_engine.OLD_ENGINE_REMOVED
    assert body["message"] == one_engine.OLD_ENGINE_REMOVED
    assert body["code"] == "old_engine_removed"
    assert body["route"] == route


@pytest.mark.parametrize("stamp", [None, "stable", "rebuild", "v1", "garbage"])
def test_the_old_chat_route_refuses_whatever_engine_the_request_names(stamp, no_old_engine):
    """A cached tab stamps 'stable'; heartbeat-era callers stamp nothing; neither runs the old engine."""
    payload = {"message": "hi"}
    if stamp is not None:
        payload["engine_mode"] = stamp
    h = Handler("/api/agent/v1/chat", payload)
    assert dispatch_post(h) is True
    assert h.status_code == 410
    assert h.body()["error"] == one_engine.OLD_ENGINE_REMOVED


@pytest.mark.parametrize("route", one_engine.OLD_ENGINE_ROUTES)
def test_a_send_in_flight_with_a_broken_body_still_ends_with_the_refusal(route, no_old_engine):
    """A send cut off at upgrade time (half a body) gets the plain refusal, never a hang or a 400."""
    h = Handler(route, raw=b'{"message": "cut off mid')
    assert dispatch_post(h) is True
    assert h.status_code == 410
    assert h.body()["error"] == one_engine.OLD_ENGINE_REMOVED


def test_the_refusal_reads_the_whole_request_body(no_old_engine):
    h = Handler("/api/agent/v1/chat", {"message": "x" * 5000})
    dispatch_post(h)
    assert h.rfile.read() == b""


def test_a_relay_trigger_with_a_query_string_is_refused_too(no_old_engine):
    h = Handler("/api/relay/trigger/stream?chat=a.json", {"target": "bee"})
    assert dispatch_post(h) is True
    assert h.status_code == 410


@pytest.mark.parametrize("path", ["/api/relay/state", "/api/relay/config", "/api/relay/triggers"])
def test_negative_other_relay_routes_are_not_refused_by_the_one_engine_module(path):
    assert one_engine.handle_post(Handler(path), path) is False


def test_negative_stopping_an_old_session_still_works(monkeypatch):
    """Stop never starts a turn; it stays open so nothing old can be left running."""
    calls = []

    class Fake:
        def handle_stop(self, session_id, **_k):
            calls.append(session_id)
            return {"success": True}

    monkeypatch.setattr(state, "create_route_handler", lambda **_k: Fake(), raising=False)
    monkeypatch.setattr(state, "get_active_project_root", lambda: "C:/proj", raising=False)
    h = Handler("/api/agent/v1/stop", {"session_id": "s1"})
    assert dispatch_post(h) is True
    assert h.status_code == 200
    assert calls == ["s1"]


def test_every_old_route_is_dispatched_to_the_refusal_not_server_py():
    """The relay trigger used to fall through dispatch_post to server.py's old-engine handler."""
    from server.routes import _POST_DISPATCH
    rows = [p for p, m in _POST_DISPATCH if m is one_engine]
    assert "/api/relay/trigger" in rows
    first_relay = next(i for i, (p, _m) in enumerate(_POST_DISPATCH) if p.startswith("/api/relay/"))
    assert _POST_DISPATCH[first_relay][1] is one_engine


def test_starting_heartbeat_is_refused_in_its_own_plain_words(monkeypatch):
    """Each beat was an old-engine turn; until it moves, the start is refused and nothing beats."""
    from server.routes import heartbeat as heartbeat_routes

    def _no_service(*_a, **_k):
        raise AssertionError("the old engine's heartbeat service was reached")

    monkeypatch.setattr(heartbeat_routes, "get_heartbeat_service", _no_service)
    h = Handler("/api/heartbeat/start", {"agent_id": "a1", "chat_file": "c.json", "config": {}})
    assert dispatch_post(h) is True
    assert h.status_code == 410
    body = h.body()
    assert body["error"] == one_engine.HEARTBEAT_ON_OLD_ENGINE
    assert body["message"] == one_engine.HEARTBEAT_ON_OLD_ENGINE
    assert "old engine" in body["error"] and "new engine" in body["error"]


def test_the_page_and_the_server_say_the_same_sentence():
    src = (ROOT / "js" / "services" / "engine-mode.js").read_text(encoding="utf-8")
    flat = src.replace("' +\n    '", "")
    assert one_engine.OLD_ENGINE_REMOVED in flat


def test_server_py_no_longer_hands_the_relay_trigger_to_the_old_engine():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "handle_relay_trigger" not in src


# ----------------------------------------------------------------- the stored setting

def _config_dir(tmp_path, monkeypatch, flags):
    cfg = {"agents": [{"id": "a1"}], "theme": "dark"}
    if flags is not None:
        cfg["feature_flags"] = flags
    (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    return tmp_path / "config.json"


def _get_config():
    h = Handler("/api/config")
    assert settings_routes.handle_get(h, "/api/config", {}) is True
    return h.body()


@pytest.mark.parametrize("stored", ["stable", "v1", "v2", "STABLE", " rebuild ", "garbage", 42, None, "", ["stable"]])
def test_a_stored_engine_from_any_past_version_reads_as_the_new_engine_and_is_rewritten(stored, tmp_path, monkeypatch):
    path = _config_dir(tmp_path, monkeypatch, {"engine_mode": stored, "other": True})
    body = _get_config()
    assert body["feature_flags"]["engine_mode"] == "rebuild"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["feature_flags"] == {"engine_mode": "rebuild", "other": True}
    assert on_disk["theme"] == "dark" and on_disk["agents"] == [{"id": "a1"}]


def test_the_rewrite_happens_once(tmp_path, monkeypatch):
    _config_dir(tmp_path, monkeypatch, {"engine_mode": "stable"})
    writes = []
    real = settings_routes.write_json_trusted
    monkeypatch.setattr(settings_routes, "write_json_trusted",
                        lambda *a, **k: (writes.append(a[0]), real(*a, **k)))
    _get_config()
    _get_config()
    _get_config()
    assert len(writes) == 1


@pytest.mark.parametrize("flags", [None, {}, {"engine_mode": "rebuild"}, {"other": 1}])
def test_negative_a_new_or_missing_setting_is_not_written(flags, tmp_path, monkeypatch):
    path = _config_dir(tmp_path, monkeypatch, flags)
    before = path.read_bytes()
    monkeypatch.setattr(settings_routes, "write_json_trusted",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrote")))
    body = _get_config()
    assert path.read_bytes() == before
    assert body.get("feature_flags", {}).get("engine_mode", "rebuild") == "rebuild"


def test_a_failed_rewrite_still_serves_the_page_the_new_engine(tmp_path, monkeypatch, capsys):
    path = _config_dir(tmp_path, monkeypatch, {"engine_mode": "stable"})
    before = path.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(settings_routes, "write_json_trusted", boom)
    h = Handler("/api/config")
    assert settings_routes.handle_get(h, "/api/config", {}) is True
    assert h.status_code == 200
    body = h.body()
    assert body["feature_flags"]["engine_mode"] == "rebuild"
    assert body["theme"] == "dark"
    assert path.read_bytes() == before            # nothing half-written
    assert "disk full" in capsys.readouterr().out  # the failure is logged, not silent


def test_negative_a_failed_read_is_still_an_error(tmp_path, monkeypatch):
    path = _config_dir(tmp_path, monkeypatch, {"engine_mode": "stable"})
    path.write_text("{ truncated", encoding="utf-8")
    h = Handler("/api/config")
    assert settings_routes.handle_get(h, "/api/config", {}) is True
    assert h.status_code == 500


def test_the_rewrite_is_atomic_no_truncated_file_is_ever_readable(tmp_path, monkeypatch):
    from server.engine_rebuild.confinement import protected_integrity
    path = _config_dir(tmp_path, monkeypatch, {"engine_mode": "stable"})
    seen = []
    real_replace = protected_integrity.os.replace

    def watching_replace(src, dst):
        if Path(dst) == path:
            # the moment before the swap: the live file is still whole JSON
            seen.append(json.loads(path.read_text(encoding="utf-8"))["feature_flags"]["engine_mode"])
        return real_replace(src, dst)
    monkeypatch.setattr(protected_integrity.os, "replace", watching_replace)
    _get_config()
    assert seen == ["stable"]                     # swapped in one step, never truncated in place
    assert json.loads(path.read_text(encoding="utf-8"))["feature_flags"]["engine_mode"] == "rebuild"
    assert not list(tmp_path.glob("*.tmp"))


def test_an_old_tab_saving_stable_is_saved_as_the_new_engine(tmp_path, monkeypatch):
    path = _config_dir(tmp_path, monkeypatch, {"engine_mode": "rebuild"})
    h = Handler("/api/config", {"feature_flags": {"engine_mode": "stable"}, "theme": "light"})
    assert settings_routes.handle_post(h, "/api/config") is True
    assert h.status_code == 200
    assert json.loads(path.read_text(encoding="utf-8"))["feature_flags"]["engine_mode"] == "rebuild"


def test_one_engine_flag_unit_both_ways():
    assert one_engine.one_engine_flag({"feature_flags": {"engine_mode": "stable"}}) is True
    assert one_engine.one_engine_flag({"feature_flags": {"engine_mode": "rebuild"}}) is False
    assert one_engine.one_engine_flag({"feature_flags": {}}) is False
    assert one_engine.one_engine_flag({"feature_flags": "x"}) is False
    assert one_engine.one_engine_flag("not a dict") is False


# ----------------------------------------------------------------- the new engine's route

@pytest.mark.parametrize("stamp", ["stable", "v1", "garbage", "rebuild", None])
def test_the_new_engine_takes_a_send_whatever_engine_it_names(stamp, monkeypatch):
    """No stamp sends anyone back to the old engine: the one route runs the send."""
    seen = []
    monkeypatch.setattr(engine_rebuild_routes, "_run_bootstrap", lambda data: None)
    monkeypatch.setattr(engine_rebuild_routes, "compile_and_serialize",
                        lambda data: (seen.append(data) or (200, {"ok": True})))
    payload = {"message": "hi"}
    if stamp is not None:
        payload["engine_mode"] = stamp
    h = Handler("/api/engine-rebuild/chat", payload)
    assert engine_rebuild_routes.handle_post(h, "/api/engine-rebuild/chat") is True
    assert h.status_code == 200
    assert len(seen) == 1
    assert "agent/v1" not in h.wfile.getvalue().decode("utf-8")


def test_the_new_engine_route_names_no_old_route():
    src = (ROOT / "server" / "routes" / "engine_rebuild.py").read_text(encoding="utf-8")
    assert "/api/agent/v1/chat" not in src


# ----------------------------------------------------------------- the page tests

def test_the_page_tests_pass():
    node = shutil.which("node")
    assert node, "node is needed to run tests/test_oneengine_ui.js"
    proc = subprocess.run([node, "--test", str(ROOT / "tests" / "test_oneengine_ui.js")],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=300,
                          env={**os.environ, "NO_COLOR": "1"})
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-4000:]
    assert "# fail 0" in out, out[-4000:]
    assert "# pass 0" not in out, out[-4000:]
