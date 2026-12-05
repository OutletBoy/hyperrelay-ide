"""ADR-027 always-on web-search: capability is the SOLE gate (Task 4 replacement test).

After the teardown the per-agent web_search_enabled flag is gone.  A CAPABLE
provider (Anthropic / Google, incl. a Vertex-pathed Gemini) ALWAYS receives the
web_search tool -- no per-agent flag required.  An INCAPABLE provider (OpenAI /
xAI / DeepSeek / claude_code) is ALWAYS stripped.

Mutant proof: if the parser re-introduced a per-agent flag AND condition
(``enabled and capable``), a capable agent with no stored flag would be stripped
because the absent flag would resolve to the old ON-by-default True -- but the
STRUCTURAL tripwire below catches the AND re-introduction directly in source.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.web_search_gate import strip_disabled_web_search

_TOOLS = ("read_file", "web_search", "bash")


def _rec(provider: str) -> dict:
    return {"id": "test-agent", "provider": provider}


def _offered(model: str | None, provider: str) -> bool:
    """Simulates the exact parser composition: strip(names, capable).  No flag."""
    capable = model_supports_web_search(model, _rec(provider))
    return "web_search" in strip_disabled_web_search(_TOOLS, capable)


# --------------------------------------------------------------------------- #
# Capable providers are ALWAYS offered web_search (no per-agent flag needed)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "model, provider",
    [
        ("claude-opus-4-8", "anthropic"),
        ("claude-sonnet-4-6", "anthropic"),
        ("gemini-2.5-pro", "google"),
        ("gemini-3-flash", "google"),
        # xAI grok-4 family: Responses-API native search (S2.5-b Slice 1b)
        ("grok-4", "xai"),
        ("grok-4-1-fast-reasoning", "xai"),
        ("grok-code", "xai"),        # modelsense-floor: grok-code-fast has no row of its own -> the floor
        # OpenAI gpt-5.x: Responses-API native search (S2.5-b Slice 2)
        ("gpt-5.2", "openai"),
    ],
)
def test_capable_always_offered_no_flag(model, provider):
    """Always-on: capable agents get web_search with NO per-agent flag at all."""
    assert _offered(model, provider) is True


def test_vertex_gemini_always_offered():
    """Vertex-routed Gemini (publishers/ prefix) is capable and always offered."""
    assert _offered("publishers/google/models/gemini-2.5-pro", "google") is True


# --------------------------------------------------------------------------- #
# Incapable providers are ALWAYS stripped
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "model, provider",
    [
        # o3 (o-series): NOT gpt-5.x/gpt-4.1 -> incapable. OVER-MOVE GUARD: gpt-5.2
        # moved to the capable lists in S2.5-b; o3 STAYS incapable.
        ("o3", "openai"),
        # grok-3/grok-3-mini: NOT Responses-capable (spec Sec 1 table)
        ("grok-3", "xai"),
        ("grok-3-mini", "xai"),
        ("deepseek-chat", "deepseek"),
        ("deepseek-reasoner", "deepseek"),
        ("claude-opus-4-8", "claude_code"),  # SDK-managed; no native search
    ],
)
def test_incapable_always_stripped(model, provider):
    """Always-on: incapable providers get web_search stripped regardless."""
    assert _offered(model, provider) is False


# --------------------------------------------------------------------------- #
# Structural tripwire (ADR-029): capability is the PRIMARY gate, OR-extended by
# an INCAPABLE-ONLY delegate -- no per-agent toggle; the capable path is unchanged
# --------------------------------------------------------------------------- #

_PARSER = Path(__file__).resolve().parents[2] / "server" / "routes" / "stream_request_parser.py"


def test_parser_uses_capability_only_no_toggle_and():
    src = _PARSER.read_text(encoding="utf-8")
    assert "should_offer_web_search(" in src
    assert "_delegate_present" not in src
    # The per-agent toggle is GONE -- no web_search_enabled kwarg on AgentLoopConfig
    assert "web_search_enabled=_web_search_enabled" not in src
    # And the old per-agent param resolution is gone too
    assert "is_web_search_enabled" not in src


# --------------------------------------------------------------------------- #
# Behaviour (nightred19-b, replaces the literal-source pins keypool-a2 broke):
# a stale per-agent web_search_enabled flag -- on the record or in the request --
# changes nothing; capability (and tool calling, webfinish H3) alone decides.
# --------------------------------------------------------------------------- #

def _parse_offer(monkeypatch, record, *, tool_calling, extra=None):
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda d: dict(record))
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling",
                        lambda model_id, agent_record=None: tool_calling)
    config, _api_key, err = parser_mod.parse_stream_request({"message": "hi", **(extra or {})})
    assert err is None, f"parser errored for {record}: {err}"
    return "web_search" in config.compilation_config.enabled_tools


@pytest.mark.parametrize("flag", [False, True])
def test_parser_ignores_a_stale_toggle_both_ways(monkeypatch, flag):
    capable = {"provider": "anthropic", "model": "claude-sonnet-4-6",
               "api_key": "sk-real", "web_search_enabled": flag}
    incapable = {"provider": "deepseek", "model": "deepseek-chat",
                 "api_key": "sk-real", "web_search_enabled": flag}
    extra = {"web_search_enabled": flag}
    assert _parse_offer(monkeypatch, capable, tool_calling=False, extra=extra) is True
    assert _parse_offer(monkeypatch, incapable, tool_calling=False, extra=extra) is False
