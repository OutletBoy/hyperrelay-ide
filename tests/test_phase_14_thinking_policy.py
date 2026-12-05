"""
Phase 14 — Thinking Protocol (System 2 Toggle) — Verification Tests

Pure-function tests with zero I/O, zero network, zero heavy imports.
Tests cover:
  - ThinkingPolicy dataclass (frozen, defaults)
  - ThinkingDecision dataclass (frozen, fields)
  - resolve_thinking_mode() extraction and validation
  - decide_thinking() for off/on/auto modes
  - AUTO keyword detection and edge cases
  - Integration: resolve → decide → verify
"""

import pytest

from server.engine.thinking_policy import (
    ThinkingMode,
    ThinkingPolicy,
    ThinkingDecision,
    resolve_thinking_mode,
    decide_thinking,
    _COMPLEXITY_KEYWORDS,
    _VALID_MODES,
)


# ═══════════════════════════════════════════════════════════════════
# ThinkingPolicy Dataclass
# ═══════════════════════════════════════════════════════════════════

class TestThinkingPolicy:
    """Verify ThinkingPolicy is frozen with correct defaults."""

    def test_default_mode_is_off(self):
        policy = ThinkingPolicy()
        assert policy.mode == "off"

    def test_explicit_mode_on(self):
        policy = ThinkingPolicy(mode="on")
        assert policy.mode == "on"

    def test_explicit_mode_auto(self):
        policy = ThinkingPolicy(mode="auto")
        assert policy.mode == "auto"

    def test_frozen(self):
        policy = ThinkingPolicy()
        with pytest.raises(AttributeError):
            policy.mode = "on"  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════
# ThinkingDecision Dataclass
# ═══════════════════════════════════════════════════════════════════

class TestThinkingDecision:
    """Verify ThinkingDecision is frozen with correct fields."""

    def test_enabled_true(self):
        d = ThinkingDecision(enabled=True, reason="test")
        assert d.enabled is True
        assert d.reason == "test"
        assert d.reasoning_effort is None

    def test_enabled_false(self):
        d = ThinkingDecision(enabled=False, reason="off")
        assert d.enabled is False

    def test_reasoning_effort(self):
        d = ThinkingDecision(enabled=True, reason="on", reasoning_effort="high")
        assert d.reasoning_effort == "high"

    def test_frozen(self):
        d = ThinkingDecision(enabled=True, reason="test")
        with pytest.raises(AttributeError):
            d.enabled = False  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════
# resolve_thinking_mode()
# ═══════════════════════════════════════════════════════════════════

class TestResolveThinkingMode:
    """Verify extraction and validation of thinking_mode from agent params."""

    def test_missing_key_returns_none(self):
        assert resolve_thinking_mode({}) is None

    def test_none_value_returns_none(self):
        assert resolve_thinking_mode({"thinking_mode": None}) is None

    def test_valid_off(self):
        assert resolve_thinking_mode({"thinking_mode": "off"}) == "off"

    def test_valid_on(self):
        assert resolve_thinking_mode({"thinking_mode": "on"}) == "on"

    def test_valid_auto(self):
        assert resolve_thinking_mode({"thinking_mode": "auto"}) == "auto"

    def test_case_insensitive(self):
        assert resolve_thinking_mode({"thinking_mode": "ON"}) == "on"
        assert resolve_thinking_mode({"thinking_mode": "Auto"}) == "auto"
        assert resolve_thinking_mode({"thinking_mode": "OFF"}) == "off"

    def test_whitespace_stripped(self):
        assert resolve_thinking_mode({"thinking_mode": "  on  "}) == "on"

    def test_invalid_value_returns_none(self):
        assert resolve_thinking_mode({"thinking_mode": "turbo"}) is None
        assert resolve_thinking_mode({"thinking_mode": "always"}) is None
        assert resolve_thinking_mode({"thinking_mode": ""}) is None

    def test_non_string_value(self):
        assert resolve_thinking_mode({"thinking_mode": 123}) is None
        assert resolve_thinking_mode({"thinking_mode": True}) is None

    def test_other_params_ignored(self):
        result = resolve_thinking_mode({
            "thinking_enabled": True,
            "temperature": 0.7,
        })
        assert result is None


# ═══════════════════════════════════════════════════════════════════
# decide_thinking() — OFF mode
# ═══════════════════════════════════════════════════════════════════

class TestDecideThinkingOff:
    """OFF mode: always disabled regardless of context signals."""

    def test_off_simple(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="off"),
            user_message="Fix the bug",
            active_file="main.py",
            force_tool_use=True,
        )
        assert d.enabled is False
        assert "off" in d.reason

    def test_off_with_complexity_keywords(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="off"),
            user_message="refactor the entire codebase",
            active_file="app.py",
            force_tool_use=True,
        )
        assert d.enabled is False

    def test_off_empty_message(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="off"),
            user_message="",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is False


# ═══════════════════════════════════════════════════════════════════
# decide_thinking() — ON mode
# ═══════════════════════════════════════════════════════════════════

class TestDecideThinkingOn:
    """ON mode: always enabled regardless of context signals."""

    def test_on_simple(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="on"),
            user_message="Hello",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is True
        assert "on" in d.reason

    def test_on_no_file_no_tools(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="on"),
            user_message="What is 2+2?",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_on_empty_message(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="on"),
            user_message="",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is True


# ═══════════════════════════════════════════════════════════════════
# decide_thinking() — AUTO mode
# ═══════════════════════════════════════════════════════════════════

class TestDecideThinkingAuto:
    """AUTO mode: enabled only when complexity signals are present."""

    # ── Trigger 1: force_tool_use ──

    def test_auto_force_tool_use_enables(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="edit the config",
            active_file="config.py",
            force_tool_use=True,
        )
        assert d.enabled is True
        assert "force_tool_use" in d.reason

    def test_auto_force_tool_use_no_file(self):
        """force_tool_use alone is sufficient (Phase 41 already validated both conditions)."""
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="something",
            active_file=None,
            force_tool_use=True,
        )
        assert d.enabled is True

    # ── Trigger 2: active_file + complexity keyword ──

    def test_auto_active_file_plus_keyword_fix(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="fix the login handler",
            active_file="auth.py",
            force_tool_use=False,
        )
        assert d.enabled is True
        assert "fix" in d.reason

    def test_auto_active_file_plus_keyword_debug(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="debug this issue please",
            active_file="main.py",
            force_tool_use=False,
        )
        assert d.enabled is True
        assert "debug" in d.reason

    def test_auto_active_file_plus_keyword_refactor(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="refactor the payment module",
            active_file="payment.py",
            force_tool_use=False,
        )
        assert d.enabled is True
        assert "refactor" in d.reason

    def test_auto_active_file_plus_keyword_implement(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="implement the new API endpoint",
            active_file="routes.py",
            force_tool_use=False,
        )
        assert d.enabled is True
        assert "implement" in d.reason

    def test_auto_active_file_plus_keyword_optimize(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="optimize the database queries",
            active_file="db.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_auto_active_file_plus_keyword_multi_step(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="this is a multi-step task",
            active_file="app.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    # ── No triggers → disabled ──

    def test_auto_no_file_no_force(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="fix the bug",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is False
        assert "no complexity" in d.reason

    def test_auto_file_but_no_keyword(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="Hello, how are you?",
            active_file="main.py",
            force_tool_use=False,
        )
        assert d.enabled is False

    def test_auto_keyword_but_no_file(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="fix this bug please",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is False

    def test_auto_empty_message(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="",
            active_file=None,
            force_tool_use=False,
        )
        assert d.enabled is False

    def test_auto_empty_message_with_file(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="",
            active_file="main.py",
            force_tool_use=False,
        )
        assert d.enabled is False


# ═══════════════════════════════════════════════════════════════════
# AUTO keyword edge cases
# ═══════════════════════════════════════════════════════════════════

class TestAutoKeywords:
    """Edge cases for keyword detection in AUTO mode."""

    def test_keyword_case_insensitive(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="FIX the login handler",
            active_file="auth.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_keyword_at_start(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="fix this",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_keyword_mid_sentence(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="please fix the issue",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_prefix_substring_match_is_accepted(self):
        """'fix ' matches inside 'prefix ' — this is accepted by design.
        Substring matching is intentionally broad (no regex, per spec).
        Better to enable thinking unnecessarily than to miss genuine intent."""
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="the prefix is wrong",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True  # Accepted false positive

    def test_suffix_substring_match_is_accepted(self):
        """'bug ' matches inside 'ladybug is' — accepted by design.
        The trailing space in 'bug ' is in the sentence, so 'bug ' matches.
        This is an acceptable false positive for deterministic matching."""
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="ladybug is cute",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True  # Accepted false positive

    def test_multi_step_with_hyphen(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="this is a multi-step refactor",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True

    def test_multi_step_with_space(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="this is a multi step process",
            active_file="x.py",
            force_tool_use=False,
        )
        assert d.enabled is True


# ═══════════════════════════════════════════════════════════════════
# Constants Validation
# ═══════════════════════════════════════════════════════════════════

class TestConstants:
    """Validate module-level constants."""

    def test_valid_modes_frozenset(self):
        assert isinstance(_VALID_MODES, frozenset)
        assert _VALID_MODES == {"off", "auto", "on"}

    def test_complexity_keywords_is_tuple(self):
        assert isinstance(_COMPLEXITY_KEYWORDS, tuple)
        assert len(_COMPLEXITY_KEYWORDS) > 0

    def test_all_keywords_have_space_or_hyphen(self):
        """Every keyword should end with a space or contain a hyphen to avoid false matches."""
        for kw in _COMPLEXITY_KEYWORDS:
            assert kw.endswith(" ") or "-" in kw or " " in kw, (
                f"Keyword '{kw}' missing trailing space or delimiter"
            )


# ═══════════════════════════════════════════════════════════════════
# Integration: resolve → decide → verify
# ═══════════════════════════════════════════════════════════════════

class TestIntegration:
    """End-to-end: resolve_thinking_mode → ThinkingPolicy → decide_thinking."""

    def test_full_pipeline_on(self):
        mode = resolve_thinking_mode({"thinking_mode": "on"})
        assert mode == "on"
        policy = ThinkingPolicy(mode=mode)
        decision = decide_thinking(
            policy=policy,
            user_message="Hello",
            active_file=None,
            force_tool_use=False,
        )
        assert decision.enabled is True

    def test_full_pipeline_off(self):
        mode = resolve_thinking_mode({"thinking_mode": "off"})
        assert mode == "off"
        policy = ThinkingPolicy(mode=mode)
        decision = decide_thinking(
            policy=policy,
            user_message="fix everything",
            active_file="main.py",
            force_tool_use=True,
        )
        assert decision.enabled is False

    def test_full_pipeline_auto_enabled(self):
        mode = resolve_thinking_mode({"thinking_mode": "auto"})
        assert mode == "auto"
        policy = ThinkingPolicy(mode=mode)
        decision = decide_thinking(
            policy=policy,
            user_message="fix the login bug",
            active_file="auth.py",
            force_tool_use=False,
        )
        assert decision.enabled is True

    def test_full_pipeline_auto_disabled(self):
        mode = resolve_thinking_mode({"thinking_mode": "auto"})
        assert mode == "auto"
        policy = ThinkingPolicy(mode=mode)
        decision = decide_thinking(
            policy=policy,
            user_message="Hello there",
            active_file=None,
            force_tool_use=False,
        )
        assert decision.enabled is False

    def test_legacy_passthrough(self):
        """No thinking_mode → None → no decision produced (legacy behavior)."""
        mode = resolve_thinking_mode({"thinking_enabled": True})
        assert mode is None

    def test_invalid_mode_legacy_passthrough(self):
        """Invalid thinking_mode → None → legacy passthrough."""
        mode = resolve_thinking_mode({"thinking_mode": "turbo"})
        assert mode is None


# ═══════════════════════════════════════════════════════════════════
# ThinkingDecision reason string quality
# ═══════════════════════════════════════════════════════════════════

class TestReasonStrings:
    """Ensure reason strings are informative and non-empty."""

    def test_off_reason(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="off"),
            user_message="x",
            active_file=None,
            force_tool_use=False,
        )
        assert len(d.reason) > 0
        assert "off" in d.reason

    def test_on_reason(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="on"),
            user_message="x",
            active_file=None,
            force_tool_use=False,
        )
        assert len(d.reason) > 0
        assert "on" in d.reason

    def test_auto_enabled_reason_mentions_trigger(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="fix it",
            active_file="x.py",
            force_tool_use=True,
        )
        assert len(d.reason) > 0
        assert "auto" in d.reason

    def test_auto_disabled_reason(self):
        d = decide_thinking(
            policy=ThinkingPolicy(mode="auto"),
            user_message="hello",
            active_file=None,
            force_tool_use=False,
        )
        assert len(d.reason) > 0
        assert "no complexity" in d.reason
