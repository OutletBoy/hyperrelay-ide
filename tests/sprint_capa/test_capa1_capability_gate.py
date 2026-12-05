"""
CAPA-1 T5 -- capability-gated web_chat search persona (the MUTANT PROOF).

The web_chat search persona (CONVERSATIONAL_INTRO_WEB_SEARCH) must render ONLY
when the active model is web-search-capable, and the gate must consume the
ADR-026 ``model_supports_web_search`` axis (Anthropic/Google/OpenAI/xAI capable;
DeepSeek + all keyless/local classes not) -- NEVER ``model_web_search_capable``,
which returns False for Anthropic/Google (the documented Slice-1b landmine that
would strip Claude + Gemini from the search persona).

This drives the WHOLE chain with the REAL capability function -- parser computes
model_supports_web_search -> threads web_search_capable -> assemble() resolves
the persona -- so it catches the landmine end to end.

Mutant, both directions (LA ruling 2026-07-15):
  POSITIVE (catches the landmine): claude-* web_chat AND gemini-* web_chat ->
    the SEARCH persona.  (model_web_search_capable would FAIL this.)
  NEGATIVE: deepseek web_chat AND an ollama-class web_chat -> the PLAIN persona.

Oracle: spec sec-3 (capability gate) + sec-14 (honest gap > fake feature).
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.assembler import assemble
from server.engine_rebuild.persona_copy import (
    CONVERSATIONAL_INTRO,
    CONVERSATIONAL_INTRO_WEB_SEARCH,
)


def _compile_web_chat_via_parser(monkeypatch, provider, model):
    """Drive parse_stream_request for a web_chat turn on a REAL capability
    resolution, then assemble the compiled config.  Only the record resolution
    and the disk-touching delegate resolve are isolated; model_supports_web_search
    runs for real (that is the axis under test)."""
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(
        parser_mod, "_resolve_agent_config",
        lambda d: {"provider": provider, "model": model, "api_key": "sk-real"},
    )
    # keep the incapable-path delegate resolve off disk; does NOT touch the
    # :698 model_supports_web_search computation that sets web_search_capable.
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling",
                        lambda model_id, agent_record=None: False)
    config, _api_key, err = parser_mod.parse_stream_request(
        {"message": "hi", "interaction_mode": "web_chat"}
    )
    assert err is None, f"parser errored for {provider}/{model}: {err}"
    cc = config.compilation_config
    payload = assemble(cc)
    return cc.web_search_capable, "\n".join(payload.segments)


# ---------------------------------------------------------------------------
# POSITIVE -- capable providers get the search persona (the landmine catch)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider,model", [
    ("anthropic", "claude-sonnet-4-6"),   # model_web_search_capable would say False here
    ("google", "gemini-3-flash"),         # ...and here -- the stripped pair
])
def test_capable_web_chat_renders_search_persona(monkeypatch, provider, model):
    capable, combined = _compile_web_chat_via_parser(monkeypatch, provider, model)
    assert capable is True, (
        f"{provider}/{model} must be web-search-capable "
        "(model_supports_web_search); if False, the gate regressed to "
        "model_web_search_capable -- the landmine"
    )
    assert CONVERSATIONAL_INTRO_WEB_SEARCH in combined
    assert combined.count("search the web") >= 1


# ---------------------------------------------------------------------------
# NEGATIVE -- non-capable providers get the plain persona (no fake capability)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider,model", [
    ("deepseek", "deepseek-chat"),        # no API search
    ("ollama", "llama3.2:1b"),            # keyless/local -- never search-capable
])
def test_non_capable_web_chat_renders_plain_persona(monkeypatch, provider, model):
    capable, combined = _compile_web_chat_via_parser(monkeypatch, provider, model)
    assert capable is False, f"{provider}/{model} must NOT be web-search-capable"
    assert CONVERSATIONAL_INTRO_WEB_SEARCH not in combined, (
        f"{provider}/{model} got a fake search promise (§14 violation)"
    )
    assert CONVERSATIONAL_INTRO in combined
