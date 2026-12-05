"""B3b tripwires -- record-aware capability surface resolves through the B1 layer.

Covers: tool_calling seed-parity (the optimistic-true gate becomes manifest DATA
without dropping tool offering), the FROZEN agent-capabilities dict contract +
its single additive `provenance` key, claude_code raw-provider web-search
suppression, and the Sec 11.7 delegate-pool authoritative boundary.

ORACLE (ADR-022): every expected value derives from KNOWN provider capability
facts (CLAUDE.md Section 14 table) and the sealed single-source contracts
(ADR-026/ADR-030 -- model_supports_tool_calling is default-True except the
DeepSeek reasoner family), NEVER from running the code under test.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.agent_capabilities import (
    get_agent_capabilities,
    model_supports_tool_calling,
    model_supports_web_search,
)


class _StubManager:
    """Minimal AgentManager stand-in: get_agent(agent_id) -> record | None.

    get_agent_capabilities takes (agent_id, agent_manager) -- NOT a record --
    so the record is exposed through the manager's lookup (the real route shape,
    engine_rebuild_agent_capabilities.py:86)."""

    def __init__(self, *records: dict) -> None:
        self._by_id = {r["id"]: r for r in records}

    def get_agent(self, agent_id: str):
        return self._by_id.get(agent_id)

    def list_agents(self):
        return list(self._by_id.values())


# ---------------------------------------------------------------------------
# Task B1 -- tool_calling seed parity (the trap: floor default is FALSE; the
# re-point must be SEEDED, never floor-bent).
# ---------------------------------------------------------------------------

_TOOL_PARITY = (
    # (model_id, raw record provider, expected tool_calling)
    ("claude-opus-4-6", "anthropic", True),      # profiled EXACT key
    # NON-profiled: longest-prefix matches the PROFILED "claude-opus-4" entry
    # (len 13), NOT the bare "claude-" family stem (len 7). Proves the seed must
    # reach every profiled entry -- a family-stem-only seed floors this to FALSE.
    ("claude-opus-4-8", "anthropic", True),
    ("gpt-5", "openai", True),
    ("gemini-3-pro", "google", True),
    ("grok-4", "xai", True),
    # Section 14 false-negative guard: a reasoner that DOES tool-call stays TRUE
    # (only the DeepSeek reasoner surface is the gap).
    ("grok-4-1-fast-reasoning", "xai", True),
    ("deepseek-chat", "deepseek", True),
    ("deepseek-reasoner", "deepseek", False),    # profiled EXACT gap
    # rule A4 (reasonday-d2): no name-prefix gap stem; an id with no row of its own takes the route's tools fact (DeepSeek's API serves no r1-lite id)
    ("deepseek-r1-lite", "deepseek", True),
)


@pytest.mark.parametrize("model,provider,expected", _TOOL_PARITY)
def test_tool_calling_parity(model, provider, expected):
    """The optimistic-true gate (default-True except the rows stating no tools)
    holds through the capability layer, sourced from seeded manifest DATA."""
    rec = {"provider": provider, "model": model}
    assert model_supports_tool_calling(model, rec) is expected, model


def test_tool_calling_empty_and_none_guard():
    """Empty/None model id is never tool-capable (preserved short-circuit)."""
    assert model_supports_tool_calling("", {"provider": "openai"}) is False
    assert model_supports_tool_calling(None, {"provider": "openai"}) is False


def test_tool_calling_record_optional_single_arg_rides():
    """The parser gate calls model_supports_tool_calling(model) single-arg
    (stream_request_parser.py:697) -- the new record param MUST be optional so
    that call site rides with NO code change (also the B0 monkeypatch contract)."""
    assert model_supports_tool_calling("claude-opus-4-6") is True
    assert model_supports_tool_calling("deepseek-reasoner") is False


# ---------------------------------------------------------------------------
# Task B2 -- the record-aware trio + route provenance.
# ---------------------------------------------------------------------------

# Pinned at pre-flight 2026-07-10 from get_agent_capabilities' return dict
# (agent_capabilities.py:211-227), which the route serializes VERBATIM
# (engine_rebuild_agent_capabilities.py:86,110). FROZEN CONTRACT.
_FROZEN_KEYS = {
    "agent_id", "model", "provider", "is_max_effort_capable",
    "supports_extended_thinking", "supports_reasoning_effort",
    "supports_thinking_config", "thinking_levels", "thinking_level_default",
    "temperature_max", "supports_web_search", "supports_web_search_max_uses",
    "max_output_tokens",
    "web_search_status",   # websearch S6 (2026-11-14): the model card's search line
    "effort_levels", "effort_default",   # reasonday-d3 fix2 caa7f6a6e: the effort list from the profile
}


def test_get_agent_capabilities_dict_shape_frozen():
    """Every pre-B3b key survives with identical semantics; `provenance` is the
    ONLY new key (no key dropped, no key added beyond provenance)."""
    mgr = _StubManager(
        {"id": "a1", "provider": "anthropic", "model": "claude-opus-4-6"}
    )
    caps = get_agent_capabilities("a1", mgr)
    assert _FROZEN_KEYS <= set(caps), _FROZEN_KEYS - set(caps)
    assert "provenance" in caps
    assert set(caps) == _FROZEN_KEYS | {"provenance"}, set(caps) - (_FROZEN_KEYS | {"provenance"})
    assert isinstance(caps["provenance"], dict) and caps["provenance"]


def test_get_agent_capabilities_semantics_preserved_anthropic():
    """Provider-gated semantics are IDENTICAL to the pre-B3b descriptor:
    extended-thinking is anthropic-only; thinking_config is google-only."""
    mgr = _StubManager(
        {"id": "a1", "provider": "anthropic", "model": "claude-opus-4-6"}
    )
    caps = get_agent_capabilities("a1", mgr)
    assert caps["model"] == "claude-opus-4-6"
    assert caps["provider"] == "anthropic"
    assert caps["supports_extended_thinking"] is True   # anthropic + thinking
    assert caps["supports_thinking_config"] is False     # not google
    assert caps["is_max_effort_capable"] is True          # opus-4 family


def test_get_agent_capabilities_thinking_config_google_only():
    mgr = _StubManager(
        {"id": "g1", "provider": "google", "model": "gemini-3-pro"}
    )
    caps = get_agent_capabilities("g1", mgr)
    assert caps["supports_thinking_config"] is True      # google + thinking
    assert caps["supports_extended_thinking"] is False   # not anthropic


def test_web_search_gate_claude_code_denied():
    """claude_code raw-provider suppression preserved: the model is a Claude id
    (detects ANTHROPIC) but its search is SDK-managed -> the descriptor must NOT
    offer it. Keyed on the RAW record provider (handler_gate), not detection."""
    mgr = _StubManager(
        {"id": "cc1", "provider": "claude_code", "model": "claude-opus-4-6"}
    )
    caps = get_agent_capabilities("cc1", mgr)
    assert caps["supports_web_search"] is False
    assert caps["supports_web_search_max_uses"] is False


def test_web_search_gate_anthropic_offers():
    """The complement: a genuine anthropic agent DOES surface native search
    (guards against the claude_code deny over-reaching to all Claude models)."""
    mgr = _StubManager(
        {"id": "a1", "provider": "anthropic", "model": "claude-opus-4-6"}
    )
    caps = get_agent_capabilities("a1", mgr)
    assert caps["supports_web_search"] is True


def test_model_supports_web_search_rides_record_provider():
    """model_supports_web_search stays the single source (ADR-026): TRUE for a
    capable anthropic model, FALSE for the same model under a claude_code record."""
    assert model_supports_web_search("claude-opus-4-6", {"provider": "anthropic"}) is True
    assert model_supports_web_search("claude-opus-4-6", {"provider": "claude_code"}) is False


def test_delegate_pool_ignores_user_widening():
    """Spec Sec 11.7 boundary: an L1 `capability_overrides:{native_search:True}`
    on a local model NEVER enters the delegate pool -- the pool reads the
    AUTHORITATIVE resolution, so a user cannot self-declare into the web-search
    delegate role. FAILS if list_web_capable_delegates read the widened value."""
    class _FakeManager:
        def list_agents(self):
            return [{
                "id": "local-1", "name": "Local", "model": "llama3-local",
                "provider": "openai_compat",
                "capability_overrides": {"native_search": True},
            }]

    from server.routes.engine_rebuild_web_search_delegate import (
        list_web_capable_delegates,
    )
    assert list_web_capable_delegates(_FakeManager()) == []


def test_the_wire_side_tool_drop_consults_the_layer():
    """reasonday-d2: the wire-side deepseek_stream drop now consults the layer
    (model_supports_tool_calling) -- the name-prefix tuple it used to share
    with this gate is gone (tests/test_reasonday_request_shape.py)."""
    from server.engine_rebuild import agent_capabilities, deepseek_stream
    assert not hasattr(agent_capabilities, "REASONER_TOOL_GAP_PREFIXES")
    for model in ("deepseek-reasoner", "deepseek-r1", "deepseek-chat"):
        assert deepseek_stream._drops_tools(model) is (not model_supports_tool_calling(model))
