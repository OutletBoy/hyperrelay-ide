"""S2.5 ADR-026/ADR-027 web-search capability gate (Tier A behavioral + tripwire).

ADR-027 always-on: web search is OFFERED for capable providers and STRIPPED for
incapable ones.  The per-agent toggle is gone; provider capability is the SOLE
gate: ``model_supports_web_search`` (single-source per ADR-026).

THE FIX assertions: capable (gemini/anthropic) -> OFFERED; incapable
(openai/xai/deepseek/claude_code) -> STRIPPED -- regardless of any per-agent flag.
THE MUTANT: if the parser's strip stopped consulting the capability flag, an
incapable agent would keep web_search -> the source tripwire fails.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.web_search_gate import strip_disabled_web_search


def _rec(provider: str) -> dict:
    return {"id": "a", "provider": provider}


# --------------------------------------------------------------------------- #
# Layer 3 single-source capability truth (model_supports_web_search)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "model, provider",
    [
        ("gemini-2.5-pro", "google"),
        ("gemini-3-pro", "google"),
        ("claude-opus-4-8", "anthropic"),
        ("claude-sonnet-4-6", "anthropic"),
        # xAI grok-4 family: Responses-API native search landed in S2.5-b Slice 1b
        ("grok-4", "xai"),
        ("grok-4-1-fast-reasoning", "xai"),
        # OpenAI gpt-5.x: Responses-API native search landed in S2.5-b Slice 2
        ("gpt-5.2", "openai"),
    ],
)
def test_capable_models_support_web_search(model, provider):
    # Anthropic + Google ship native handlers; grok-4 family via Responses API -> TRUE.
    assert model_supports_web_search(model, _rec(provider)) is True


@pytest.mark.parametrize(
    "model, provider",
    [
        # o3 (o-series): NOT gpt-5.x/gpt-4.1 -> NOT Responses-search-capable. OVER-MOVE
        # GUARD: gpt-5.2 moved to the capable lists in S2.5-b; o3 STAYS incapable.
        ("o3", "openai"),
        # grok-3 / grok-3-mini: NOT Responses-capable (spec Sec 1 table)
        ("grok-3", "xai"),
        ("grok-3-mini", "xai"),
        ("deepseek-chat", "deepseek"),
        ("deepseek-reasoner", "deepseek"),
    ],
)
def test_incapable_models_do_not_support_web_search(model, provider):
    # No native search handler -> capability FALSE.
    assert model_supports_web_search(model, _rec(provider)) is False


def test_claude_code_gated_out_even_on_claude_model():
    # A claude_code agent's model is a Claude id (detect_provider -> ANTHROPIC),
    # but its native search is SDK-managed -> capability FALSE. The gate keys on
    # the RAW record provider field, NOT detect_provider(model).
    assert model_supports_web_search("claude-opus-4-8", _rec("claude_code")) is False


def test_vertex_prefixed_google_model_normalizes_to_capable():
    # Vertex-routed Gemini carries a publishers/ prefix; the helper bare-strips it
    # (descriptor parity) so the capability resolves off the real Gemini family.
    assert (
        model_supports_web_search(
            "publishers/google/models/gemini-2.5-pro", _rec("google")
        )
        is True
    )


def test_missing_model_is_not_capable():
    # Defensive: no model id -> not capable (never offer a tool for an unknown model).
    assert model_supports_web_search(None, _rec("anthropic")) is False
    assert model_supports_web_search("", _rec("anthropic")) is False


# --------------------------------------------------------------------------- #
# The exact composition the stream parser performs:
#   strip(enabled_tool_names, _web_search_capable)
# Proves OFFERED vs STRIPPED end-to-end through REAL gate + REAL capability logic.
# --------------------------------------------------------------------------- #

_TOOLS = ("read_file", "web_search", "bash")


def _offered(model: str | None, provider: str) -> bool:
    """ADR-027: capability is the SOLE gate -- no per-agent flag."""
    flag = model_supports_web_search(model, _rec(provider))
    return "web_search" in strip_disabled_web_search(_TOOLS, flag)


@pytest.mark.parametrize(
    "model, provider",
    [
        ("gemini-2.5-pro", "google"),
        ("claude-opus-4-8", "anthropic"),
        # grok-4 family: Responses-API native search (S2.5-b Slice 1b)
        ("grok-4", "xai"),
        ("grok-code", "xai"),        # modelsense-floor: grok-code-fast has no row of its own -> the floor
        # OpenAI gpt-5.x: Responses-API native search (S2.5-b Slice 2)
        ("gpt-5.2", "openai"),
    ],
)
def test_offered_for_capable_always_on(model, provider):
    assert _offered(model, provider) is True


@pytest.mark.parametrize(
    "model, provider",
    [
        # gpt-5.2 moved to test_offered_for_capable_always_on (S2.5-b Slice 2 capable)
        # grok-3/grok-3-mini: NOT Responses-capable
        ("grok-3", "xai"),
        ("grok-3-mini", "xai"),
        ("deepseek-chat", "deepseek"),
        ("claude-opus-4-8", "claude_code"),
    ],
)
def test_stripped_for_incapable(model, provider):
    # The capability dimension strips the tool -- this is the whole point of the gate.
    assert _offered(model, provider) is False


# --------------------------------------------------------------------------- #
# Source tripwire (mutant-proof): the parser MUST feed capability into the
# Layer-1 strip (via should_offer_web_search since ADR-029).  A mutant that drops
# `_web_search_capable` would let an incapable agent keep web_search.
# --------------------------------------------------------------------------- #

_PARSER = Path(__file__).resolve().parents[2] / "server" / "routes" / "stream_request_parser.py"


def test_parser_gates_on_capability_only():
    src = _PARSER.read_text(encoding="utf-8")
    # imports the single-source capability helpers (NOT a re-derived provider list)
    assert "from server.engine_rebuild.agent_capabilities import" in src
    assert "model_supports_web_search" in src
    assert "model_supports_tool_calling" in src
    assert "should_offer_web_search(" in src
    assert "_delegate_present" not in src
    # the old per-agent toggle kwarg is GONE (removed in always-on teardown)
    assert "web_search_enabled=_web_search_enabled" not in src


# --------------------------------------------------------------------------- #
# Behaviour (nightred19-b, replaces the literal-source pins keypool-a2 broke):
# drive parse_stream_request and read the tools it OFFERS.  The capable path is
# never re-gated (offered even with tool calling stubbed off); an incapable model
# is offered web_search only when it can emit a tool call (webfinish H3); a
# claude_code seat is offered none of ours.  model_supports_web_search runs for real.
# --------------------------------------------------------------------------- #

def _parse_offer(monkeypatch, record, *, tool_calling, extra=None):
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda d: dict(record))
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling",
                        lambda model_id, agent_record=None: tool_calling)
    config, _api_key, err = parser_mod.parse_stream_request({"message": "hi", **(extra or {})})
    assert err is None, f"parser errored for {record}: {err}"
    cc = config.compilation_config
    return "web_search" in cc.enabled_tools, cc.web_search_capable


@pytest.mark.parametrize("provider, model, tool_calling, offered, capable", [
    ("anthropic", "claude-sonnet-4-6", False, True, True),   # capable: never re-gated
    ("google", "gemini-2.5-pro", False, True, True),
    ("deepseek", "deepseek-chat", False, False, False),      # can neither search nor call
    ("deepseek", "deepseek-chat", True, True, False),        # H3: can call -> offered
])
def test_parser_offers_web_search_on_capability_through_the_parser(
        monkeypatch, provider, model, tool_calling, offered, capable):
    rec = {"provider": provider, "model": model, "api_key": "sk-real"}
    assert _parse_offer(monkeypatch, rec, tool_calling=tool_calling) == (offered, capable)
