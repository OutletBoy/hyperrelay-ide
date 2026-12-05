from server.routes.engine_rebuild_web_search_delegate import (
    list_web_capable_delegates,
    save_delegate_agent_id,
)


class _AM:
    def __init__(self, agents):
        self._a = agents

    def list_agents(self, redact_keys=True, include_disabled=False):
        return list(self._a.values())

    def get_agent(self, aid):
        return self._a.get(aid)


def test_list_filters_to_capable_and_supported():
    am = _AM({
        "opus": {"id": "opus", "model": "claude-opus-4-8", "api_key": "k", "name": "Researcher"},
        "ds":   {"id": "ds",   "model": "deepseek-chat",   "api_key": "k", "name": "DS"},
        "g4":   {"id": "g4",   "model": "grok-4",          "api_key": "k", "name": "Grok4"},
    })
    out = list_web_capable_delegates(am)
    ids = {d["agent_id"] for d in out}
    assert ids == {"opus", "g4"}           # deepseek incapable; grok-4 now an eligible delegate (Slice B)
    assert out[0]["display_name"] == "Researcher"


def test_save_writes_config_key(tmp_path):
    save_delegate_agent_id(str(tmp_path), "opus")
    import json
    cfg = json.loads((tmp_path / "config.json").read_text())
    assert cfg["web_search"]["delegate_agent_id"] == "opus"


def test_save_off_clears_setting(tmp_path):
    save_delegate_agent_id(str(tmp_path), "opus")
    save_delegate_agent_id(str(tmp_path), "")   # user picks "Off"
    import json
    cfg = json.loads((tmp_path / "config.json").read_text())
    assert cfg["web_search"]["delegate_agent_id"] == ""
