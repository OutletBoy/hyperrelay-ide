"""
CAPA-1 T2 -- thread interaction_mode + web_search_capable into compilation.

Proves the two new PromptCompilationConfig fields default so EVERY pre-existing
caller is bit-identical (interaction_mode='code' -> agentic, web_search_capable
=False -> plain), and that the three live constructors thread the request truth:
  * the streaming parser (parse_stream_request :720) -- the live strict_chat fix
    site -- carries the normalized offered_mode AND the model_supports_web_search
    bool it already computes;
  * the compile-only/preview route (compile_and_serialize :164) reads+normalizes
    data['interaction_mode'] so a preview never compiles a different persona than
    streaming would; it has no agent_record -> web_search_capable defaults False;
  * the summarizer (brief_tool) DELIBERATELY rides the 'code' agentic default.

Oracle: the FIRE dispatch T2 + PLANNER-VERIFIED ANCHORS; spec sec-2.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig


# ---------------------------------------------------------------------------
# The new fields default so every existing caller stays bit-identical
# ---------------------------------------------------------------------------

def test_config_defaults_are_agentic_and_non_search():
    cfg = PromptCompilationConfig(
        agent_name="a", agent_id="a", provider="anthropic",
        model="claude-sonnet-4-6", project_root="/tmp/p", relay_dir="/tmp/r",
        enabled_tools=(), session_context={},
    )
    assert cfg.interaction_mode == "code"
    assert cfg.web_search_capable is False


# ---------------------------------------------------------------------------
# Streaming parser threads the LIVE mode + the capability bool (the fix site)
# ---------------------------------------------------------------------------

def _drive_parser(monkeypatch, data, *, provider="anthropic", api_key="sk-real",
                  web_capable=False):
    """Drive parse_stream_request for a resolved cloud record, isolating the
    disk-touching delegate resolve (test_b6_a1 idiom) and pinning the
    capability bool so threading -- not capability logic -- is under test."""
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda d: {"provider": provider, "model": "claude-sonnet-4-6",
                   "api_key": api_key},
    )
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling",
                        lambda model_id, agent_record=None: False)
    monkeypatch.setattr(parser_mod, "model_supports_web_search",
                        lambda model, cfg: web_capable)
    config, _api_key, err = parser_mod.parse_stream_request(data)
    assert err is None, f"parser errored: {err}"
    return config.compilation_config


@pytest.mark.parametrize("raw,expected", [
    ("strict_chat", "strict_chat"),
    ("web_chat", "web_chat"),
    ("chat", "chat"),
    ("semiauto", "semi_auto"),   # frontend alias normalizes
    ("code", "code"),
])
def test_parser_threads_normalized_mode(monkeypatch, raw, expected):
    cc = _drive_parser(monkeypatch, {"message": "hi", "interaction_mode": raw})
    assert cc.interaction_mode == expected


def test_parser_defaults_mode_to_code_when_absent(monkeypatch):
    cc = _drive_parser(monkeypatch, {"message": "hi"})
    assert cc.interaction_mode == "code"


def test_parser_threads_web_search_capable_both_ways(monkeypatch):
    cap = _drive_parser(monkeypatch, {"message": "hi", "interaction_mode": "web_chat"},
                        web_capable=True)
    assert cap.web_search_capable is True
    incap = _drive_parser(monkeypatch, {"message": "hi", "interaction_mode": "web_chat"},
                          web_capable=False)
    assert incap.web_search_capable is False


# ---------------------------------------------------------------------------
# Compile-only / preview route reads + normalizes the mode (preview parity)
# ---------------------------------------------------------------------------

def _capture_route_config(monkeypatch, data):
    """Capture the config the compile-only route builds without asserting on the
    (T3) persona output -- threading is what T2 proves."""
    import server.routes.engine_rebuild as route_mod
    captured = {}
    real = route_mod.compile_prompt

    def _cap(cfg):
        captured["cfg"] = cfg
        return real(cfg)

    monkeypatch.setattr(route_mod, "compile_prompt", _cap)
    status, _body = route_mod.compile_and_serialize(data)
    assert status == 200, f"route did not compile: {status} {_body}"
    return captured["cfg"]


@pytest.mark.parametrize("raw,expected", [
    ("strict_chat", "strict_chat"),
    ("semiauto", "semi_auto"),
    (None, "code"),          # absent normalizes to the agentic default
    ("bogus", "code"),       # unknown fails safe to agentic
])
def test_route_reads_and_normalizes_interaction_mode(monkeypatch, raw, expected):
    data = {"provider": "anthropic", "model": "claude-sonnet-4-6"}
    if raw is not None:
        data["interaction_mode"] = raw
    cfg = _capture_route_config(monkeypatch, data)
    assert cfg.interaction_mode == expected


def test_route_defaults_web_search_capable_false(monkeypatch):
    """The compile-only site has no agent_record -> plain persona (comment-noted)."""
    cfg = _capture_route_config(
        monkeypatch,
        {"provider": "anthropic", "model": "claude-sonnet-4-6",
         "interaction_mode": "web_chat"},
    )
    assert cfg.web_search_capable is False


# ---------------------------------------------------------------------------
# brief_tool deliberately rides the agentic default
# ---------------------------------------------------------------------------

def test_brief_tool_rides_agentic_default():
    from server.engine_rebuild.tools.brief_tool import _build_summarizer_config
    from server.engine_rebuild.tool_base import ToolContext

    ctx = ToolContext(session_id="s", agent_id="a", working_dir="/tmp/p")
    loop_cfg = _build_summarizer_config("some passage", 40, "claude-haiku-4-5", ctx)
    cc = loop_cfg.compilation_config
    assert cc.interaction_mode == "code"
    assert cc.web_search_capable is False
