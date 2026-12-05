"""
SB-5.23 Task 1 -- Agent Capability Resolver Tests
=================================================
Verifies the per-agent cognitive-capability descriptor produced by
``server.engine_rebuild.agent_capabilities.get_agent_capabilities`` plus
the route handler at ``GET /api/engine-rebuild/agent-capabilities/{id}``.

Per Section 13.1 default scope: only this file is run for SB-5.23 Task 1.
"""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any
from unittest import mock

import pytest

from server.engine_rebuild.agent_capabilities import (
    AgentLookupError,
    AgentMissingModelError,
    get_agent_capabilities,
)
from server.routes import engine_rebuild_agent_capabilities as route
from server.routes.shared_state import state


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeAgentManager:
    """Minimal AgentManager stand-in.  Only ``get_agent`` is exercised."""

    def __init__(self, agents: list[dict]):
        self._agents = {a["id"]: a for a in agents}

    def get_agent(self, agent_id: str) -> dict | None:
        return self._agents.get(agent_id)


class _CapturingHandler:
    """HTTP handler stub that records the response status, headers, body."""

    def __init__(self):
        self.status: int | None = None
        self.headers_sent: list[tuple[str, str]] = []
        self.headers_ended: bool = False
        self.wfile = BytesIO()
        self.path = ""

    # --- BaseHTTPRequestHandler-compatible stubs ---
    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self.headers_sent.append((name, value))

    def end_headers(self) -> None:
        self.headers_ended = True

    # --- Helpers for the test ---
    def get_body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _agent(model_id: str, *, agent_id: str = "test-agent", provider: str | None = None) -> dict:
    record: dict[str, Any] = {"id": agent_id, "model": model_id}
    if provider is not None:
        record["provider"] = provider
    return record


# ---------------------------------------------------------------------------
# Module-level (no HTTP) -- per-provider capability matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # Anthropic Opus 4-7: full MAX-tier eligibility, extended thinking,
        # effort knob via output_config.
        (
            "claude-opus-4-7",
            {
                "provider": "anthropic",
                "is_max_effort_capable": True,
                "supports_extended_thinking": True,
                "supports_reasoning_effort": True,
                "supports_thinking_config": False,
            },
        ),
        # Anthropic Sonnet 4-6: thinking + effort, but capped at HIGH (no MAX).
        (
            "claude-sonnet-4-6",
            {
                "provider": "anthropic",
                "is_max_effort_capable": False,
                "supports_extended_thinking": True,
                "supports_reasoning_effort": True,
                "supports_thinking_config": False,
            },
        ),
        # OpenAI GPT-5.1: reasoning_effort surface, no Anthropic-specific
        # extended_thinking, no Gemini thinking_config.
        (
            "gpt-5.1",
            {
                "provider": "openai",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": True,
                "supports_thinking_config": False,
            },
        ),
        # Google Gemini 3 Pro: thinking_config surface, no reasoning_effort.
        (
            "gemini-3-pro",
            {
                "provider": "google",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": False,
                "supports_thinking_config": True,
            },
        ),
        # xAI Grok-3: its row lists no reasoning levels (modelsense-floor
        # attempt 3, item 5: levels come from effort_tiers, not the name), so
        # no level is sent and the effort dropdown is hidden.
        (
            "grok-3",
            {
                "provider": "xai",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": False,
                "supports_thinking_config": False,
            },
        ),
        # xAI Grok-4: auto-reasons, no exposed knob -- effort dropdown hidden.
        (
            "grok-4",
            {
                "provider": "xai",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": False,
                "supports_thinking_config": False,
            },
        ),
        # xAI Grok-4.5 (B5-iii-b2): the sole grok-4.x id exposing a discrete
        # reasoning_effort knob {low, medium, high} (docs.x.ai 2026-07-13) --
        # effort dropdown SHOWN (contrast grok-4 above, which stays hidden).
        (
            "grok-4.5",
            {
                "provider": "xai",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": True,
                "supports_thinking_config": False,
            },
        ),
        # DeepSeek R1 (model_id: deepseek-reasoner): no exposed effort knob.
        (
            "deepseek-reasoner",
            {
                "provider": "deepseek",
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "supports_reasoning_effort": False,
                "supports_thinking_config": False,
            },
        ),
    ],
)
def test_capability_matrix_per_provider(model, expected):
    manager = _FakeAgentManager([_agent(model, agent_id="agent-x")])
    result = get_agent_capabilities("agent-x", manager)

    assert result["agent_id"] == "agent-x"
    assert result["model"] == model
    for key, value in expected.items():
        assert result[key] == value, (
            f"{model}: {key} expected {value}, got {result[key]}"
        )

    # max_output_tokens always populated as a positive int.
    assert isinstance(result["max_output_tokens"], int)
    assert result["max_output_tokens"] > 0


def test_max_output_tokens_anthropic_opus():
    """Opus models receive the 16,384-token Anthropic ceiling."""
    manager = _FakeAgentManager([_agent("claude-opus-4-7", agent_id="opus")])
    result = get_agent_capabilities("opus", manager)
    assert result["max_output_tokens"] == 16_384


def test_unknown_model_falls_back_to_record_provider():
    """Custom/unknown model IDs should pick up the roster's ``provider`` field."""
    manager = _FakeAgentManager([
        _agent("custom-model-xyz", agent_id="custom", provider="anthropic"),
    ])
    result = get_agent_capabilities("custom", manager)
    assert result["provider"] == "anthropic"


def test_unknown_model_no_record_provider_yields_unknown():
    manager = _FakeAgentManager([_agent("custom-model-xyz", agent_id="custom")])
    result = get_agent_capabilities("custom", manager)
    assert result["provider"] == "unknown"


def test_missing_agent_raises_lookup_error():
    manager = _FakeAgentManager([])
    with pytest.raises(AgentLookupError):
        get_agent_capabilities("ghost", manager)


def test_agent_without_model_raises():
    manager = _FakeAgentManager([{"id": "broken"}])  # no "model" key
    with pytest.raises(AgentMissingModelError):
        get_agent_capabilities("broken", manager)


# ---------------------------------------------------------------------------
# Route handler -- GET /api/engine-rebuild/agent-capabilities/{id}
# ---------------------------------------------------------------------------


def _invoke_get(path: str, agents: list[dict]):
    """Drive the route's ``handle_get`` end-to-end with a captured response."""
    handler = _CapturingHandler()
    handler.path = path
    fake_manager = _FakeAgentManager(agents)
    with mock.patch.object(
        state, "get_agent_manager", return_value=fake_manager,
    ), mock.patch.object(state, "relay_dir", "/tmp/relay-test"):
        handled = route.handle_get(handler, path, query={})
    return handled, handler


def test_route_returns_payload_for_valid_agent():
    handled, handler = _invoke_get(
        "/api/engine-rebuild/agent-capabilities/opus-agent",
        [_agent("claude-opus-4-7", agent_id="opus-agent")],
    )
    assert handled is True
    assert handler.status == 200
    body = handler.get_body()
    assert body["agent_id"] == "opus-agent"
    assert body["model"] == "claude-opus-4-7"
    assert body["provider"] == "anthropic"
    assert body["is_max_effort_capable"] is True
    assert body["supports_extended_thinking"] is True


def test_route_returns_404_for_unknown_agent():
    handled, handler = _invoke_get(
        "/api/engine-rebuild/agent-capabilities/no-such-agent",
        [],
    )
    assert handled is True
    assert handler.status == 404
    body = handler.get_body()
    assert body["error"] == "agent not found"
    assert body["agent_id"] == "no-such-agent"


def test_route_returns_500_for_agent_missing_model():
    handled, handler = _invoke_get(
        "/api/engine-rebuild/agent-capabilities/broken",
        [{"id": "broken"}],
    )
    assert handled is True
    assert handler.status == 500
    body = handler.get_body()
    assert body["error"] == "agent missing model field"


def test_route_400_for_empty_agent_id():
    """Trailing-slash request with empty agent_id must short-circuit at 400."""
    handled, handler = _invoke_get(
        "/api/engine-rebuild/agent-capabilities/",
        [_agent("claude-opus-4-7", agent_id="opus")],
    )
    assert handled is True
    assert handler.status == 400


def test_route_returns_false_for_unrelated_path():
    """Wrong prefix must be a no-op (dispatcher falls through)."""
    handler = _CapturingHandler()
    assert route.handle_get(handler, "/api/some/other/path", {}) is False
    assert handler.status is None  # nothing written


# ---------------------------------------------------------------------------
# reasonday-d3 fix 2 -- D1, D2, D4: profile effort_levels / effort_default,
# no-knob suppression (o1-mini + overrides), and bare haiku alias parity
# ---------------------------------------------------------------------------


def test_d1_o1_mini_and_no_knob_overrides_report_no_effort():
    """D1: o1-mini and any model whose profile or capability_overrides declares
    no reasoning knob (['none'] or []) shows no effort control and sends none."""
    from server.engine_rebuild.agent_capabilities import preview_capabilities
    from server.engine_rebuild.effort_system import EffortLevel, resolve_effort_for_provider
    from server.engine_rebuild.model_router import get_model_config

    assert resolve_effort_for_provider(EffortLevel.HIGH, get_model_config("o1-mini")) == {}
    o1_mini = preview_capabilities("openai", "o1-mini")
    assert o1_mini["supports_reasoning_effort"] is False
    assert o1_mini["effort_levels"] == []
    assert o1_mini["effort_default"] == ""

    for model, provider in (("gpt-5", "openai"), ("claude-opus-5-5", "anthropic"), ("grok-4.5", "xai")):
        for empty_tiers in (["none"], []):
            rec = {
                "id": "ovr-agent",
                "provider": provider,
                "model": model,
                "capability_overrides": {"effort_tiers": empty_tiers},
            }
            cap = get_agent_capabilities("ovr-agent", _FakeAgentManager([rec]))
            assert cap["supports_reasoning_effort"] is False, (model, empty_tiers, cap)
            assert cap["effort_levels"] == [], (model, empty_tiers, cap)
            assert cap["effort_default"] == "", (model, empty_tiers, cap)


def test_d2_descriptor_carries_profile_effort_levels_and_default():
    """D2: the descriptor carries effort_levels (in order) and effort_default
    for every effort-taking model, and [] / '' for models without an effort knob."""
    cases = [
        ("claude-opus-5-5", ["low", "medium", "high", "xhigh", "max"], "medium"),
        ("claude-opus-4-7", ["low", "medium", "high", "max"], "high"),
        ("claude-sonnet-4-6", ["low", "medium", "high"], "high"),
        ("claude-sonnet-4.5", ["low", "medium", "high"], "high"),
        ("gpt-5.5", ["none", "low", "medium", "high", "xhigh"], "medium"),
        ("gpt-5", ["minimal", "low", "medium", "high"], "medium"),
        ("o3", ["low", "medium", "high"], "medium"),
        ("grok-4.5", ["low", "medium", "high", "xhigh"], "medium"),
        ("gemini-3-pro", [], ""),
        ("deepseek-reasoner", [], ""),
        ("gpt-4o", [], ""),
    ]
    for model, want_levels, want_default in cases:
        cap = get_agent_capabilities("a", _FakeAgentManager([_agent(model, agent_id="a")]))
        assert cap["effort_levels"] == want_levels, (model, cap.get("effort_levels"))
        assert cap["effort_default"] == want_default, (model, cap.get("effort_default"))

    handled, handler = _invoke_get(
        "/api/engine-rebuild/agent-capabilities/opus55",
        [_agent("claude-opus-5-5", agent_id="opus55")],
    )
    assert handled is True and handler.status == 200
    body = handler.get_body()
    assert body["effort_levels"] == ["low", "medium", "high", "xhigh", "max"]
    assert body["effort_default"] == "medium"


def test_d2_override_narrowing_and_unknown_floor():
    """D2: capability_overrides narrowing effort_tiers narrows effort_levels,
    is_max_effort_capable, and clamps effort_default; unknown/empty ids get floor."""
    from server.engine_rebuild.agent_capabilities import preview_capabilities

    narrowed = {
        "id": "narrow",
        "provider": "anthropic",
        "model": "claude-opus-4-7",
        "capability_overrides": {"effort_tiers": ["low", "medium"]},
    }
    cap = get_agent_capabilities("narrow", _FakeAgentManager([narrowed]))
    assert cap["supports_reasoning_effort"] is True
    assert cap["effort_levels"] == ["low", "medium"]
    assert cap["effort_default"] == "medium"
    assert cap["is_max_effort_capable"] is False

    for prov in ("anthropic", "openai", "xai", "google", "deepseek", ""):
        for mid in ("zz-unknown-1", ""):
            floor_cap = preview_capabilities(prov, mid)
            assert floor_cap["supports_reasoning_effort"] is False, (prov, mid)
            assert floor_cap["effort_levels"] == [], (prov, mid)
            assert floor_cap["effort_default"] == "", (prov, mid)


def test_d4_haiku_alias_agrees_with_claude_haiku_4_5_on_effort():
    """D4: the bare alias row 'haiku' in manifest_data.json agrees with
    'claude-haiku-4-5' on effort (effort_supported False, no effort_tiers)."""
    from server.engine_rebuild.capabilities.resolver import resolve

    p_alias = resolve("haiku", {"provider": "anthropic", "model": "haiku"})
    p_row = resolve("claude-haiku-4-5", {"provider": "anthropic", "model": "claude-haiku-4-5"})
    assert p_alias.effort_supported is False
    assert p_alias.effort_supported == p_row.effort_supported
    assert p_alias.effort_tiers == p_row.effort_tiers == ()

