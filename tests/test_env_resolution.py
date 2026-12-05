"""
Tests for server.engine_rebuild.env_resolution
===============================================
Verifies that each public helper:
  - returns the correct default when the env var is absent.
  - returns the correct value when the env var is set.
  - handles invalid inputs gracefully (returns None / False rather than raising).

Integration smoke tests confirm that thinking_config and effort_system
honour the overrides produced by the env layer.
"""

from __future__ import annotations

from server.engine_rebuild.env_resolution import (
    _ALWAYS_ENABLE_EFFORT_VAR,
    _DISABLE_ADAPTIVE_THINKING_VAR,
    _DISABLE_THINKING_VAR,
    _EFFORT_LEVEL_VAR,
    _MAX_THINKING_TOKENS_VAR,
    always_enable_effort_override,
    effort_level_env_override,
    max_thinking_tokens_override,
    should_disable_adaptive_thinking,
    should_disable_thinking,
)


# ===========================================================================
# "Absent env var returns default" tests  (5 tests)
# ===========================================================================

def test_disable_thinking_absent_returns_false():
    """HYPERRELAY_DISABLE_THINKING unset -> should_disable_thinking() is False."""
    assert should_disable_thinking() is False


def test_disable_adaptive_thinking_absent_returns_false():
    """HYPERRELAY_DISABLE_ADAPTIVE_THINKING unset -> False."""
    assert should_disable_adaptive_thinking() is False


def test_max_thinking_tokens_absent_returns_none():
    """HYPERRELAY_MAX_THINKING_TOKENS unset -> None."""
    assert max_thinking_tokens_override() is None


def test_effort_level_absent_returns_none():
    """HYPERRELAY_EFFORT_LEVEL unset -> None."""
    assert effort_level_env_override() is None


def test_always_enable_effort_absent_returns_false():
    """HYPERRELAY_ALWAYS_ENABLE_EFFORT unset -> False."""
    assert always_enable_effort_override() is False


# ===========================================================================
# "Env var set returns expected value" tests  (5 tests)
# ===========================================================================

def test_disable_thinking_set_returns_true(monkeypatch):
    """HYPERRELAY_DISABLE_THINKING=1 -> True."""
    monkeypatch.setenv(_DISABLE_THINKING_VAR, "1")
    assert should_disable_thinking() is True


def test_disable_adaptive_thinking_set_returns_true(monkeypatch):
    """HYPERRELAY_DISABLE_ADAPTIVE_THINKING=1 -> True."""
    monkeypatch.setenv(_DISABLE_ADAPTIVE_THINKING_VAR, "1")
    assert should_disable_adaptive_thinking() is True


def test_max_thinking_tokens_set_returns_int(monkeypatch):
    """HYPERRELAY_MAX_THINKING_TOKENS=8000 -> 8000."""
    monkeypatch.setenv(_MAX_THINKING_TOKENS_VAR, "8000")
    assert max_thinking_tokens_override() == 8000


def test_effort_level_set_returns_string(monkeypatch):
    """HYPERRELAY_EFFORT_LEVEL=high -> 'high'."""
    monkeypatch.setenv(_EFFORT_LEVEL_VAR, "high")
    assert effort_level_env_override() == "high"


def test_always_enable_effort_set_returns_true(monkeypatch):
    """HYPERRELAY_ALWAYS_ENABLE_EFFORT=1 -> True."""
    monkeypatch.setenv(_ALWAYS_ENABLE_EFFORT_VAR, "1")
    assert always_enable_effort_override() is True


# ===========================================================================
# Invalid-input tests  (2 tests)
# ===========================================================================

def test_max_thinking_tokens_invalid_string_returns_none(monkeypatch):
    """Non-numeric HYPERRELAY_MAX_THINKING_TOKENS -> None (no crash)."""
    monkeypatch.setenv(_MAX_THINKING_TOKENS_VAR, "not-a-number")
    assert max_thinking_tokens_override() is None


def test_effort_level_invalid_string_returns_none(monkeypatch):
    """Unrecognised HYPERRELAY_EFFORT_LEVEL value -> None."""
    monkeypatch.setenv(_EFFORT_LEVEL_VAR, "turbo")
    assert effort_level_env_override() is None


# ===========================================================================
# Edge cases  (3 additional tests)
# ===========================================================================

def test_disable_thinking_value_not_one_returns_false(monkeypatch):
    """HYPERRELAY_DISABLE_THINKING=true (not '1') -> False (strict gate)."""
    monkeypatch.setenv(_DISABLE_THINKING_VAR, "true")
    assert should_disable_thinking() is False


def test_effort_level_case_insensitive(monkeypatch):
    """HYPERRELAY_EFFORT_LEVEL=HIGH (uppercase) normalises to 'high'."""
    monkeypatch.setenv(_EFFORT_LEVEL_VAR, "HIGH")
    assert effort_level_env_override() == "high"


def test_max_thinking_tokens_zero_returns_none(monkeypatch):
    """HYPERRELAY_MAX_THINKING_TOKENS=0 -> None (zero is nonsensical)."""
    monkeypatch.setenv(_MAX_THINKING_TOKENS_VAR, "0")
    assert max_thinking_tokens_override() is None


# ===========================================================================
# Integration: thinking_config honours env overrides  (3 tests)
# ===========================================================================

def test_thinking_config_disable_thinking_overrides_capable_model(monkeypatch):
    """DISABLE_THINKING forces DISABLED even on a capable model."""
    monkeypatch.setenv(_DISABLE_THINKING_VAR, "1")
    from server.engine_rebuild.thinking_config import ThinkingMode, resolve_thinking_config
    result = resolve_thinking_config(model="claude-sonnet-4-6", provider="anthropic")
    assert result.mode is ThinkingMode.DISABLED
    assert result.budget_tokens is None


def test_thinking_config_disable_adaptive_forces_enabled_mode(monkeypatch):
    """DISABLE_ADAPTIVE_THINKING forces ENABLED (not ADAPTIVE) on adaptive-capable model."""
    monkeypatch.setenv(_DISABLE_ADAPTIVE_THINKING_VAR, "1")
    from server.engine_rebuild.thinking_config import ThinkingMode, resolve_thinking_config
    result = resolve_thinking_config(model="claude-opus-4-7", provider="anthropic")
    # Should be ENABLED (fixed budget), not ADAPTIVE
    assert result.mode is ThinkingMode.ENABLED
    assert result.budget_tokens is not None


def test_thinking_config_max_tokens_override_applies(monkeypatch):
    """HYPERRELAY_MAX_THINKING_TOKENS overrides the default per-model budget."""
    monkeypatch.setenv(_MAX_THINKING_TOKENS_VAR, "1234")
    from server.engine_rebuild.thinking_config import ThinkingMode, resolve_thinking_config
    # Use a model that would normally have thinking ENABLED but not adaptive
    result = resolve_thinking_config(
        model="claude-sonnet-4-6",
        provider="anthropic",
        explicit_mode=ThinkingMode.ENABLED,
    )
    assert result.mode is ThinkingMode.ENABLED
    assert result.budget_tokens == 1234


def test_thinking_config_explicit_adaptive_downgraded_when_env_suppresses_adaptive(monkeypatch):
    """When the caller passes explicit_mode=ADAPTIVE but the env-var gate
    suppresses adaptive thinking, the resolver must downgrade to ENABLED.

    Regression for the precedence-contract gap discovered during code-quality
    review of SB-3.17: the env-var override is documented as winning over
    caller intent, but the original implementation only consulted the gate
    inside the no-explicit-mode branch, silently honouring an explicit
    ADAPTIVE request even with HYPERRELAY_DISABLE_ADAPTIVE_THINKING=1.
    """
    monkeypatch.setenv(_DISABLE_ADAPTIVE_THINKING_VAR, "1")
    from server.engine_rebuild.thinking_config import ThinkingMode, resolve_thinking_config
    result = resolve_thinking_config(
        model="claude-opus-4-7",
        provider="anthropic",
        explicit_mode=ThinkingMode.ADAPTIVE,
    )
    # Must downgrade: env gate wins over explicit caller request.
    assert result.mode is ThinkingMode.ENABLED
    assert result.budget_tokens is not None  # ENABLED requires a budget


# ===========================================================================
# Integration: effort_system honours env overrides  (2 tests)
# ===========================================================================

def test_effort_system_env_level_overrides_caller(monkeypatch):
    """HYPERRELAY_EFFORT_LEVEL=minimal overrides a HIGH caller-supplied level."""
    monkeypatch.setenv(_EFFORT_LEVEL_VAR, "minimal")
    from server.engine_rebuild.effort_system import EffortLevel, resolve_effort_for_provider
    from server.engine_rebuild.model_router import get_model_config
    config = get_model_config("claude-opus-4-6")
    result = resolve_effort_for_provider(EffortLevel.HIGH, config)
    # MINIMAL maps to None budget for Anthropic -> empty dict
    assert result == {}


def test_effort_system_always_enable_bypasses_capability_gate(monkeypatch):
    """HYPERRELAY_ALWAYS_ENABLE_EFFORT forces resolution even when supports_thinking is False."""
    monkeypatch.setenv(_ALWAYS_ENABLE_EFFORT_VAR, "1")
    from server.engine_rebuild.effort_system import EffortLevel, resolve_effort_for_provider
    from server.engine_rebuild.model_router import ModelConfig, Provider
    # Construct a minimal ModelConfig with supports_thinking=False
    fake_config = ModelConfig(
        model_id="fake-model",
        provider=Provider.ANTHROPIC,
        max_output_tokens=4096,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=200_000,
    )
    # Without override, this returns {}. With override, it proceeds to resolver.
    # Resolver for ANTHROPIC + LOW -> no budget -> empty dict still, but the gate was bypassed.
    # Use HIGH to confirm it hits the resolver (non-empty return).
    result = resolve_effort_for_provider(EffortLevel.HIGH, fake_config)
    # The Anthropic resolver for HIGH returns a thinking dict
    assert "thinking" in result
