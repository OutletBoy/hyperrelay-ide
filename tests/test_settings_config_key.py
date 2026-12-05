"""settingssave D2: POST /api/config/key saves ONE value into relay/config.json.

The route is dispatched through server.routes.settings.handle_post, the same
entry the server uses, with a stub handler (pattern of
tests/test_cleanup_sidecars_route.py). The config file is a temp copy; the
real relay/config.json is never touched.
"""
import io
import json

import server.routes.settings as settings_mod
import server.routes.settings_config_key as key_mod


class _StubHandler:
    def __init__(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.headers = {"Content-Length": str(len(body))}
        self._status = None

    def send_response(self, code):
        self._status = code

    def send_header(self, *a, **k):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _relay(tmp_path, monkeypatch, config):
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(key_mod.state, "relay_dir", str(tmp_path))
    return tmp_path / "config.json"


def _post(payload):
    h = _StubHandler(payload)
    assert settings_mod.handle_post(h, "/api/config/key") is True
    return h


def test_sets_one_key_and_keeps_every_other(tmp_path, monkeypatch):
    cfg = _relay(tmp_path, monkeypatch, {
        "tools": {"terminal_enabled": False, "other": 1},
        "providers": {"x": {"api_key": "sk-keep-me"}},
        "heartbeat": {"interval_minutes": 30},
    })
    h = _post({"path": "tools.terminal_enabled", "value": True})
    assert h._status == 200, h.reply()
    on_disk = json.loads(cfg.read_text(encoding="utf-8"))
    assert on_disk["tools"] == {"terminal_enabled": True, "other": 1}
    assert on_disk["providers"]["x"]["api_key"] == "sk-keep-me"
    assert on_disk["heartbeat"] == {"interval_minutes": 30}


def test_creates_missing_parents(tmp_path, monkeypatch):
    cfg = _relay(tmp_path, monkeypatch, {})
    h = _post({"path": "feature_flags.agentic_max_ticks", "value": 40})
    assert h._status == 200
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"feature_flags": {"agentic_max_ticks": 40}}


def test_refuses_a_secret_and_leaves_the_file_alone(tmp_path, monkeypatch):
    cfg = _relay(tmp_path, monkeypatch, {"rag": {"openai_api_key": "sk-old"}})
    before = cfg.read_text(encoding="utf-8")
    h = _post({"path": "rag.openai_api_key", "value": "sk-new"})
    assert h._status == 400
    assert h.reply()["error"] == "secrets_are_saved_elsewhere"
    assert cfg.read_text(encoding="utf-8") == before


def test_a_count_can_not_wipe_saved_tokens_through_the_route(tmp_path, monkeypatch):
    """safetyshoulds CQ round 2, item 1, through the real route: a number or an
    empty value posted over a saved token list is refused and the file is
    unchanged; a count over a count still saves."""
    cfg = _relay(tmp_path, monkeypatch, {"providers": {"github_tokens": ["ghp_a"],
                                                       "max_tokens": 10}})
    before = cfg.read_text(encoding="utf-8")
    for value in (5, None, "", "12"):
        h = _post({"path": "providers.github_tokens", "value": value})
        assert (h._status, h.reply()["error"]) == (400, "secrets_are_saved_elsewhere"), value
        assert cfg.read_text(encoding="utf-8") == before
    h = _post({"path": "providers.max_tokens", "value": 4096})
    assert h._status == 200, h.reply()
    assert json.loads(cfg.read_text(encoding="utf-8"))["providers"] == {
        "github_tokens": ["ghp_a"], "max_tokens": 4096}


def test_refuses_the_delegate_key_owned_by_its_own_route(tmp_path, monkeypatch):
    cfg = _relay(tmp_path, monkeypatch, {"web_search": {"delegate_agent_id": "a1"}})
    h = _post({"path": "web_search.delegate_agent_id", "value": "a2"})
    assert h._status == 400
    assert json.loads(cfg.read_text(encoding="utf-8"))["web_search"]["delegate_agent_id"] == "a1"


def test_refuses_the_redaction_placeholder(tmp_path, monkeypatch):
    _relay(tmp_path, monkeypatch, {})
    h = _post({"path": "tools.note", "value": "__REDACTED__"})
    assert h._status == 400


def test_refuses_a_path_through_a_scalar(tmp_path, monkeypatch):
    cfg = _relay(tmp_path, monkeypatch, {"tools": 5})
    h = _post({"path": "tools.terminal_enabled", "value": True})
    assert h._status == 400
    assert h.reply()["error"] == "path_conflict"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"tools": 5}


def test_refuses_a_malformed_path(tmp_path, monkeypatch):
    _relay(tmp_path, monkeypatch, {})
    for bad in ["", "a..b", "../x", "a b", "a." * 9 + "z", None, 3]:
        h = _post({"path": bad, "value": 1})
        assert h._status == 400, bad


def test_requires_a_value(tmp_path, monkeypatch):
    _relay(tmp_path, monkeypatch, {})
    h = _post({"path": "tools.x"})
    assert h._status == 400
    assert h.reply()["error"] == "value_required"


def test_leaves_no_temp_file_behind(tmp_path, monkeypatch):
    _relay(tmp_path, monkeypatch, {})
    _post({"path": "tools.x", "value": 1})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]
