"""S2.5-B1 web-search capability descriptor tripwires (DURABLE / tracked).

Guards the two flat per-model flags this slice ships -- supports_web_search +
supports_web_search_max_uses -- against the spec Section 3 oracle (the §14/§25
matrix, official-docs-verified 2026-05-30). B1 is the descriptor ONLY; the
server-side gate is B2.
"""
from __future__ import annotations

from typing import Any

import pytest

# B3.5-iii (ADR-029 tripwire evolution): the private ``_resolve_web_search`` /
# ``_resolve_web_search_max_uses`` resolvers were DELETED; they were imported but
# never used here (every assertion below already reads the surviving public view
# ``get_model_config(...).supports_web_search[_max_uses]``). Dead import removed.
from server.engine_rebuild.model_router import (
    ModelConfig,
    Provider,
    get_model_config,
)
from server.engine_rebuild.agent_capabilities import get_agent_capabilities


# --- resolver + config values (spec Section 3 oracle) -------------------------

@pytest.mark.parametrize(
    ("model", "search", "max_uses"),
    [
        # Anthropic: native web_search_20250305 + max_uses -> TRUE / TRUE
        ("claude-opus-4-8", True, True),
        ("claude-sonnet-4-6", True, True),
        # Google/Gemini: google_search grounding (config-less, no cap) -> TRUE / FALSE
        ("gemini-3-flash-preview", True, False),
        ("gemini-3.1-pro-preview", True, False),
        # OpenAI: Responses-capable models (gpt-5.x/4.1) -> TRUE / FALSE.
        # ADR-029 evolution 2026-07-10 (B3.5 design-refresh): the original FALSE
        # rows were authored pre-Slice-2 ("handler lands in Slice 2"); Slice 2
        # SEALED the OpenAI Responses search handler, making them stale. Oracle
        # chain: old routing gate True (gpt-5 prefix) + capability layer True
        # (manifest family) + OpenAI current model doc "Web search: Supported"
        # (verified 2026-07-10 per ADR-022). max_uses stays FALSE (no per-request
        # cap on Responses search -- same as grok-4).
        ("gpt-5.5", True, False),
        # xAI: grok-4 family -- Responses-API native search (S2.5-b Slice 1b) -> TRUE / FALSE
        # (TRUE: web search offered; FALSE: no per-request max_uses cap on Responses search)
        ("grok-4", True, False),
        # DeepSeek: no API web search (web-app only) -> FALSE / FALSE
        ("deepseek-chat", False, False),
        ("deepseek-reasoner", False, False),
    ],
)
def test_web_search_descriptor_values(model, search, max_uses):
    config = get_model_config(model)
    assert config.supports_web_search is search, (
        f"{model}: supports_web_search {config.supports_web_search} != {search}"
    )
    assert config.supports_web_search_max_uses is max_uses, (
        f"{model}: supports_web_search_max_uses {config.supports_web_search_max_uses} != {max_uses}"
    )


def test_max_uses_rides_the_search_axis():
    """The max_uses axis is FALSE wherever search is FALSE (a cap on nothing is incoherent)."""
    for model in ("gpt-5.5", "grok-4", "deepseek-chat"):
        c = get_model_config(model)
        assert (not c.supports_web_search_max_uses) or c.supports_web_search


def test_model_config_trailing_default_web_search():
    """Legacy/external constructors that predate the new fields keep working (no-regression)."""
    c = ModelConfig(
        model_id="x",
        provider=Provider.UNKNOWN,
        max_output_tokens=4096,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=8192,
    )
    assert c.supports_web_search is False
    assert c.supports_web_search_max_uses is False


# --- descriptor surfacing + Vertex inheritance --------------------------------

class _FakeAgentManager:
    """Minimal AgentManager stand-in (mirrors test_cap_parity_descriptor.py)."""

    def __init__(self, agents: list[dict]):
        self._agents = {a["id"]: a for a in agents}

    def get_agent(self, agent_id: str) -> dict | None:
        return self._agents.get(agent_id)


def _agent(model_id: str, *, agent_id: str = "t", provider: str | None = None) -> dict:
    record: dict[str, Any] = {"id": agent_id, "model": model_id}
    if provider is not None:
        record["provider"] = provider
    return record


@pytest.mark.parametrize(
    ("model", "provider", "search", "max_uses"),
    [
        ("claude-opus-4-8", "anthropic", True, True),
        ("gemini-3-flash-preview", "google", True, False),
        # ADR-029 evolution 2026-07-10: FALSE->TRUE, same oracle chain as the
        # resolver-values table above (Slice 2 sealed; stale pre-Slice-2 row).
        ("gpt-5.5", "openai", True, False),
    ],
)
def test_descriptor_surfaces_web_search(model, provider, search, max_uses):
    mgr = _FakeAgentManager([_agent(model, agent_id="a", provider=provider)])
    d = get_agent_capabilities("a", mgr)
    assert d["supports_web_search"] is search
    assert d["supports_web_search_max_uses"] is max_uses


def test_vertex_gemini_web_search_inherits_boundary_normalization():
    """Vertex-routed Gemini (publishers/google/models/...) lights supports_web_search via
    the cap-parity _bare_model_id normalization -- no repeat of the supports_thinking_config
    Vertex gap. supports_web_search_max_uses stays FALSE (Gemini has no cap)."""
    mgr = _FakeAgentManager(
        [_agent("publishers/google/models/gemini-3.1-pro-preview", agent_id="v", provider="google")]
    )
    d = get_agent_capabilities("v", mgr)
    assert d["supports_web_search"] is True
    assert d["supports_web_search_max_uses"] is False
