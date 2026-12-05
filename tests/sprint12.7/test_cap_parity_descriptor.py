"""cap-parity backend descriptor tripwires (DURABLE / tracked).

Relocated from tests/test_agent_capabilities.py, which is gitignored
(.gitignore:157 `tests/*`) and therefore never committed -- a gitignored
tripwire is no tripwire. These guard the load-bearing backend behaviour this
slice ships:

  - per-model Gemini categorical thinkingLevel availability + default
    (verified 2026-05-29 against ai.google.dev/gemini-api/docs/thinking);
  - the Vertex-Google boundary normalization (the WHOLE descriptor -- provider,
    effort, max-tokens, max-tier, thinking -- resolves off the underlying Gemini
    id, while routing stays VERTEX);
  - the 3.1-Pro-omits-minimal honest hard-gate.

Self-contained: minimal AgentManager / record fakes copied here so the file does
not depend on the gitignored suite.
"""
from __future__ import annotations

from typing import Any

import pytest

from server.engine_rebuild.agent_capabilities import get_agent_capabilities
from server.engine_rebuild.model_router import get_model_config


class _FakeAgentManager:
    """Minimal AgentManager stand-in. Only ``get_agent`` is exercised."""

    def __init__(self, agents: list[dict]):
        self._agents = {a["id"]: a for a in agents}

    def get_agent(self, agent_id: str) -> dict | None:
        return self._agents.get(agent_id)


def _agent(model_id: str, *, agent_id: str = "test-agent", provider: str | None = None) -> dict:
    record: dict[str, Any] = {"id": agent_id, "model": model_id}
    if provider is not None:
        record["provider"] = provider
    return record


# --- per-model Gemini thinkingLevel availability ------------------------------


@pytest.mark.parametrize(
    ("model", "levels", "default"),
    [
        # VERIFIED 2026-05-29 (ai.google.dev/gemini-api/docs/thinking).
        ("gemini-3.1-pro-preview", ("low", "medium", "high"), "high"),   # Pro: NO minimal
        ("gemini-3-pro-preview", ("low", "medium", "high"), "high"),     # 3 Pro: conservative no-minimal
        ("gemini-3-flash-preview", ("minimal", "low", "medium", "high"), "medium"),
        ("gemini-3.5-flash", ("minimal", "low", "medium", "high"), "medium"),
        ("claude-opus-4-6", (), ""),          # non-Google -> no categorical levels
        ("deepseek-reasoner", (), ""),
        ("gemini-2.5-flash", (), ""),         # budget-era -> no categorical levels here
    ],
)
def test_model_config_thinking_levels(model, levels, default):
    config = get_model_config(model)
    assert config.thinking_levels == levels, f"{model}: levels {config.thinking_levels} != {levels}"
    assert config.thinking_level_default == default, f"{model}: default {config.thinking_level_default!r} != {default!r}"


def test_gemini_3_pro_descriptor_carries_levels():
    """The bare gemini-3-pro descriptor surfaces the new fields (relocated from the
    SB-5.23 capability matrix; the matrix test stays pristine)."""
    manager = _FakeAgentManager([_agent("gemini-3-pro", agent_id="g3p", provider="google")])
    result = get_agent_capabilities("g3p", manager)
    assert result["provider"] == "google"
    assert result["supports_thinking_config"] is True
    assert result["thinking_levels"] == ["low", "medium", "high"]
    assert result["thinking_level_default"] == "high"


# --- Vertex-Google descriptor parity (the bug this slice fixes) ---------------


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # Vertex-routed 3.1 Pro: WHOLE descriptor must resolve as Google (not Vertex).
        (
            "publishers/google/models/gemini-3.1-pro-preview",
            {
                "provider": "google",
                "supports_thinking_config": True,
                "supports_reasoning_effort": False,   # Gemini has no effort knob
                "is_max_effort_capable": False,
                "supports_extended_thinking": False,
                "thinking_levels": ["low", "medium", "high"],   # NO minimal
                "thinking_level_default": "high",
            },
        ),
        # Vertex-routed 3.5 Flash: all four levels, default medium.
        (
            "publishers/google/models/gemini-3.5-flash",
            {
                "provider": "google",
                "supports_thinking_config": True,
                "supports_reasoning_effort": False,
                "thinking_levels": ["minimal", "low", "medium", "high"],
                "thinking_level_default": "medium",
            },
        ),
    ],
)
def test_vertex_google_descriptor_parity(model, expected):
    manager = _FakeAgentManager([_agent(model, agent_id="vx", provider="google")])
    result = get_agent_capabilities("vx", manager)
    for key, value in expected.items():
        assert result[key] == value, f"{model}: {key} expected {value}, got {result[key]}"
    # max_output_tokens must equal the BARE Google computation (proves normalization
    # reached the max_output_tokens resolution, not just thinking) -- "fix the class".
    # (B3.5-iii: the old ``_resolve_max_output`` resolver is deleted; the value now
    # resolves through the capability layer / get_model_config.)
    # The SAME model's bare id (modelsense-floor attempt 3: this compared every
    # Vertex id with gemini-3.5-flash, equal only while every Gemini row held the
    # same 8192 placeholder).
    bare = get_agent_capabilities(
        "bare", _FakeAgentManager([_agent(model.rsplit("/", 1)[-1], agent_id="bare", provider="google")])
    )
    assert result["max_output_tokens"] == bare["max_output_tokens"]
    # the descriptor still reports the ACTUAL (Vertex) model id, not the bare one.
    assert result["model"] == model


def test_vertex_3_1_pro_omits_minimal():
    """The hard-gate: 3.1 Pro must NOT offer 'minimal' (a level it can't honor)."""
    manager = _FakeAgentManager(
        [_agent("publishers/google/models/gemini-3.1-pro-preview", agent_id="p", provider="google")]
    )
    result = get_agent_capabilities("p", manager)
    assert "minimal" not in result["thinking_levels"]
