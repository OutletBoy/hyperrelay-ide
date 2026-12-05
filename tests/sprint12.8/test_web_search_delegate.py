# tests/sprint12.8/test_web_search_delegate.py
import dataclasses
from server.engine_rebuild.tool_base import ToolContext

import json
from pathlib import Path

from server.engine_rebuild.web_search_delegate import (
    should_offer_web_search,
    resolve_web_search_delegate,
    delegate_provider_supported,
    ResolvedDelegate,
)


def _write_config(relay_dir, payload):
    Path(relay_dir, "config.json").write_text(json.dumps(payload), encoding="utf-8")


class _FakeAM:
    def __init__(self, agents):
        self._agents = agents

    def get_agent(self, agent_id):
        return self._agents.get(agent_id)


def _ctx(**kw):
    base = dict(session_id="s1", agent_id="a1", working_dir="/tmp")
    base.update(kw)
    return ToolContext(**base)


def test_toolcontext_delegate_fields_default_none():
    ctx = _ctx()
    assert ctx.web_search_delegate_model is None
    assert ctx.web_search_delegate_api_key is None


def test_toolcontext_delegate_fields_replace():
    ctx = _ctx(model="deepseek-chat", api_key="incapable-key")
    ctx2 = dataclasses.replace(
        ctx, model="claude-opus-4-8", api_key="delegate-key"
    )
    # ctx' carries the delegate identity; the incapable original is untouched.
    assert ctx2.model == "claude-opus-4-8"
    assert ctx2.api_key == "delegate-key"
    assert ctx.model == "deepseek-chat"


# --- offering-gate 3-way TRIPWIRE (LA review note 1, BINDING) ---
# webfinish H3 (2026-11-14): the source is no longer part of the offer -- every seat
# that can call a tool is offered web_search (no source = the tool's one line);
# only a claude_code seat (Claude Code's own search) is offered none of ours.
def test_offer_capable_always_offered():
    assert should_offer_web_search({"provider": "anthropic"}, True) is True


def test_offer_incapable_no_delegate_now_offered():
    assert should_offer_web_search({"provider": "deepseek"}) is True


def test_offer_claude_code_seat_not_offered():
    assert should_offer_web_search({"provider": "claude_code"}, True) is False


def test_offer_cannot_call_tools_not_offered():
    assert should_offer_web_search({"provider": "deepseek"}, False) is False


# --- honest-gate resolution ---
def test_resolve_none_when_setting_empty(tmp_path):
    _write_config(tmp_path, {})
    assert resolve_web_search_delegate(str(tmp_path), _FakeAM({})) is None


def test_resolve_none_when_agent_missing(tmp_path):
    _write_config(tmp_path, {"web_search": {"delegate_agent_id": "ghost"}})
    assert resolve_web_search_delegate(str(tmp_path), _FakeAM({})) is None


def test_resolve_none_when_delegate_incapable(tmp_path):
    _write_config(tmp_path, {"web_search": {"delegate_agent_id": "ds"}})
    am = _FakeAM({"ds": {"model": "deepseek-chat", "api_key": "k", "name": "DS"}})
    assert resolve_web_search_delegate(str(tmp_path), am) is None


def test_resolve_ok_when_delegate_capable(tmp_path):
    _write_config(tmp_path, {"web_search": {"delegate_agent_id": "opus"}})
    am = _FakeAM({"opus": {"model": "claude-opus-4-8", "api_key": "sk-x", "name": "Researcher"}})
    d = resolve_web_search_delegate(str(tmp_path), am)
    assert isinstance(d, ResolvedDelegate)
    assert d.agent_id == "opus"
    assert d.model == "claude-opus-4-8"
    assert d.api_key == "sk-x"
    assert d.display_name == "Researcher"


def test_resolve_ok_when_vertex_gemini_delegate(tmp_path):
    # Vertex Gemini delegate (LA-directed lock): capability passes via
    # model_supports_web_search's INTERNAL baring; detect_provider on the VERBATIM
    # id -> VERTEX (in the Slice-A set); the resolved model stays VERBATIM (prefix
    # intact) so the Gemini route follows. The ONE case where capability (bare) and
    # routing (verbatim) diverge -- a "helpful" _bare_model_id slip would pass
    # capability + break the route silently.
    _write_config(tmp_path, {"web_search": {"delegate_agent_id": "vgem"}})
    am = _FakeAM({"vgem": {"model": "publishers/google/models/gemini-3-pro",
                           "api_key": "k", "name": "Vertex Gemini"}})
    d = resolve_web_search_delegate(str(tmp_path), am)
    assert d is not None
    assert d.model == "publishers/google/models/gemini-3-pro"   # VERBATIM, NOT bared


def test_resolve_none_when_delegate_model_not_web_capable(tmp_path):
    # DeepSeek has no search API -> web-INCAPABLE -> never a valid delegate (honest-gate).
    # (Slice B implemented the xAI/OpenAI Responses delegate path; the remaining
    # unsupported case is an incapable model, caught by model_supports_web_search.)
    _write_config(tmp_path, {"web_search": {"delegate_agent_id": "ds"}})
    am = _FakeAM({"ds": {"model": "deepseek-chat", "api_key": "k", "name": "DeepSeek"}})
    assert resolve_web_search_delegate(str(tmp_path), am) is None


def test_delegate_provider_supported_set():
    from server.engine_rebuild.model_router import Provider
    assert delegate_provider_supported(Provider.ANTHROPIC) is True
    assert delegate_provider_supported(Provider.GOOGLE) is True
    assert delegate_provider_supported(Provider.VERTEX) is True
    assert delegate_provider_supported(Provider.XAI) is True       # Slice B: Responses delegate
    assert delegate_provider_supported(Provider.OPENAI) is True    # Slice B: Responses delegate


def test_delegate_ctx_fields_incapable_with_delegate():
    from server.engine_rebuild.web_search_delegate import delegate_ctx_fields
    d = ResolvedDelegate("opus", "claude-opus-4-8", "sk-d", "Researcher")
    model, key = delegate_ctx_fields(d, active_model_capable=False)
    assert model == "claude-opus-4-8"
    assert key == "sk-d"


def test_delegate_ctx_fields_capable_returns_none():
    from server.engine_rebuild.web_search_delegate import delegate_ctx_fields
    d = ResolvedDelegate("opus", "claude-opus-4-8", "sk-d", "Researcher")
    assert delegate_ctx_fields(d, active_model_capable=True) == (None, None)


def test_delegate_ctx_fields_no_delegate_returns_none():
    from server.engine_rebuild.web_search_delegate import delegate_ctx_fields
    assert delegate_ctx_fields(None, active_model_capable=False) == (None, None)


def test_toolcontext_carries_delegate_fields_from_helper():
    # CQ NOTE-A: directly set + read the NEW web_search_delegate_* ToolContext
    # fields, via the REAL threading helper (not a re-implemented mirror).
    import dataclasses
    from server.engine_rebuild.web_search_delegate import delegate_ctx_fields
    base = ToolContext(session_id="s", agent_id="a", working_dir="/tmp",
                       model="deepseek-chat", api_key="incapable-key")
    model, key = delegate_ctx_fields(
        ResolvedDelegate("o", "claude-opus-4-8", "sk-d", "R"), active_model_capable=False
    )
    ctx = dataclasses.replace(
        base, web_search_delegate_model=model, web_search_delegate_api_key=key
    )
    assert ctx.web_search_delegate_model == "claude-opus-4-8"
    assert ctx.web_search_delegate_api_key == "sk-d"
    assert ctx.model == "deepseek-chat"      # active identity untouched
    assert ctx.api_key == "incapable-key"
