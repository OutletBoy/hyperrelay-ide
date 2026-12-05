"""
Tests: Fast-mode runtime state machine (SB-3.37 H1/H2/H3).

H1 coverage (cooldown state machine):
  - After notify_fast_mode_rejected(), is_fast_mode_active() returns False.
  - Cooldown expires and is_fast_mode_active() returns True again.
  - reset_fast_mode_cooldown() clears the window immediately.
  - Repeated calls to notify_fast_mode_rejected() extend (never shorten) the window.

H2 coverage (model gate):
  - Claude-family model IDs pass the gate when fast mode env var is set.
  - Non-Claude model IDs (GPT, Gemini, etc.) are blocked by the gate.
  - Short aliases (opus, sonnet, haiku, default) pass the gate.
  - model_id=None skips the gate entirely (backward compat for old call sites).

H3 coverage (429 handler in anthropic_stream):
  - When context.is_fast_mode is True and a RateLimitError fires,
    notify_fast_mode_rejected() is invoked.
  - When context.is_fast_mode is False, notify_fast_mode_rejected() is NOT invoked.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import server.engine_rebuild.fast_mode as fm_module
from server.engine_rebuild.fast_mode import (
    _COOLDOWN_SECONDS,
    _is_fast_mode_eligible_model,
    is_fast_mode_active,
    notify_fast_mode_rejected,
    reset_fast_mode_cooldown,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_cooldown_after_each():
    """Ensure the module-level cooldown is cleared before and after every test."""
    reset_fast_mode_cooldown()
    yield
    reset_fast_mode_cooldown()


# ---------------------------------------------------------------------------
# H1: Cooldown state machine
# ---------------------------------------------------------------------------

class TestCooldownStateMachine:

    def test_no_cooldown_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Fresh module state must have no active cooldown."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        assert is_fast_mode_active() is True

    def test_cooldown_suppresses_fast_mode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """After notify_fast_mode_rejected(), fast mode must read False until window expires."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        # Confirm active before triggering cooldown
        assert is_fast_mode_active() is True
        notify_fast_mode_rejected()
        assert is_fast_mode_active() is False

    def test_cooldown_expires_after_window(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Once the cooldown window passes, is_fast_mode_active() must return True again."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        notify_fast_mode_rejected()
        assert is_fast_mode_active() is False

        # Simulate time past the cooldown window by patching monotonic
        future_time = fm_module._cooldown_until + 1.0
        with patch("server.engine_rebuild.fast_mode.time") as mock_time:
            mock_time.monotonic.return_value = future_time
            result = is_fast_mode_active()
        assert result is True

    def test_reset_clears_cooldown_immediately(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """reset_fast_mode_cooldown() must restore is_fast_mode_active() to True at once."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        notify_fast_mode_rejected()
        assert is_fast_mode_active() is False
        reset_fast_mode_cooldown()
        assert is_fast_mode_active() is True

    def test_repeated_notify_extends_window(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Successive notify calls must reset the window from the current moment (extend, not shorten)."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        # First call
        notify_fast_mode_rejected()
        first_deadline = fm_module._cooldown_until

        # Advance time slightly, call again -- deadline should move forward
        with patch("server.engine_rebuild.fast_mode.time") as mock_time:
            mock_time.monotonic.return_value = first_deadline - (_COOLDOWN_SECONDS / 2)
            notify_fast_mode_rejected()
            second_deadline = fm_module._cooldown_until

        # Second deadline must be strictly later
        assert second_deadline > first_deadline

    def test_cooldown_does_not_affect_suppression_override(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Suppression env var must still win over an already-cleared cooldown."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.setenv("HYPERRELAY_DISABLE_FAST_MODE", "1")
        reset_fast_mode_cooldown()
        # Suppression wins even though cooldown is clear
        assert is_fast_mode_active() is False

    def test_cooldown_default_duration_is_positive(self) -> None:
        """_COOLDOWN_SECONDS must be a positive float (sanity check for the constant)."""
        assert _COOLDOWN_SECONDS > 0


# ---------------------------------------------------------------------------
# H2: Model gate
# ---------------------------------------------------------------------------

class TestModelGate:

    @pytest.mark.parametrize("model_id", [
        "claude-opus-4-7",
        "claude-sonnet-4-6",
        "claude-haiku-4-5",
        "claude-opus-4-7-20260101",
        "claude-haiku-4-5-20251001",
        "claude-opus-4.7",
        "claude-sonnet-4.6",
        "claude-opus-3-5-sonnet-20241022",  # older model -- still claude-*
    ])
    def test_claude_family_passes_gate(self, model_id: str) -> None:
        assert _is_fast_mode_eligible_model(model_id) is True, (
            f"Expected {model_id!r} to pass the fast-mode model gate"
        )

    @pytest.mark.parametrize("alias", ["opus", "sonnet", "haiku", "default"])
    def test_short_aliases_pass_gate(self, alias: str) -> None:
        assert _is_fast_mode_eligible_model(alias) is True, (
            f"Expected alias {alias!r} to pass the fast-mode model gate"
        )

    @pytest.mark.parametrize("model_id", [
        "gpt-4o",
        "gpt-4-turbo",
        "o1-preview",
        "gemini-2.5-pro",
        "gemini-1.5-flash",
        "deepseek-r1",
        "deepseek-v3",
        "grok-3-fast",
        "mistral-large",
    ])
    def test_non_claude_model_blocked_by_gate(self, model_id: str) -> None:
        assert _is_fast_mode_eligible_model(model_id) is False, (
            f"Expected {model_id!r} to be blocked by the fast-mode model gate"
        )

    def test_model_gate_applied_when_model_id_provided(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """is_fast_mode_active(model_id=<non-claude>) must return False even when env is active."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        assert is_fast_mode_active(model_id="gpt-4o") is False

    def test_model_gate_passes_for_claude(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """is_fast_mode_active(model_id=<claude-model>) must return True when env is active."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        assert is_fast_mode_active(model_id="claude-sonnet-4-6") is True

    def test_model_gate_skipped_when_model_id_is_none(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Legacy callers passing model_id=None must not be affected by the gate."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        # model_id=None is the default; gate is skipped so this returns True
        assert is_fast_mode_active(model_id=None) is True

    def test_model_gate_case_insensitive(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Model ID matching must be case-insensitive."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        assert is_fast_mode_active(model_id="CLAUDE-SONNET-4-6") is True


# ---------------------------------------------------------------------------
# H3: 429 handler in anthropic_stream wires cooldown
# ---------------------------------------------------------------------------

class TestRateLimitCooldownHook:
    """
    Verify that stream_anthropic calls notify_fast_mode_rejected() when a
    RateLimitError fires and is_fast_mode was True on the TurnContext.
    """

    @pytest.mark.asyncio
    async def test_rate_limit_with_fast_mode_triggers_cooldown(self) -> None:
        """RateLimitError during a fast-mode request must invoke notify_fast_mode_rejected."""
        import anthropic

        from server.engine_rebuild.anthropic_stream import stream_anthropic
        from server.engine_rebuild.stream_events import TurnError

        # Build a minimal TurnContext with is_fast_mode=True
        context = _make_fast_mode_context(is_fast_mode=True)

        # Patch only AsyncAnthropic -- the real anthropic exception classes must stay
        # intact so the `except anthropic.RateLimitError` clause in stream_anthropic
        # can match.  Patching the whole `anthropic` module replaces the exception
        # classes with MagicMocks, which causes a TypeError in the except clauses.
        real_exc = anthropic.RateLimitError(
            message="rate limit exceeded",
            response=MagicMock(status_code=429, headers={}),
            body={"error": {"type": "rate_limit_error"}},
        )
        mock_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(side_effect=real_exc)
        mock_cm.__aexit__ = AsyncMock(return_value=False)
        mock_client.messages.stream.return_value = mock_cm

        with patch("server.engine_rebuild.anthropic_stream.notify_fast_mode_rejected") as mock_notify:
            with patch("server.engine_rebuild.anthropic_stream.anthropic.AsyncAnthropic", return_value=mock_client):
                with pytest.raises(TurnError) as exc_info:
                    async for _ in stream_anthropic(context):
                        pass

                assert exc_info.value.code == "rate_limited"
                mock_notify.assert_called_once()

    @pytest.mark.asyncio
    async def test_rate_limit_without_fast_mode_skips_cooldown(self) -> None:
        """RateLimitError on a non-fast-mode request must NOT invoke notify_fast_mode_rejected."""
        import anthropic

        from server.engine_rebuild.anthropic_stream import stream_anthropic
        from server.engine_rebuild.stream_events import TurnError

        context = _make_fast_mode_context(is_fast_mode=False)

        real_exc = anthropic.RateLimitError(
            message="rate limit exceeded",
            response=MagicMock(status_code=429, headers={}),
            body={"error": {"type": "rate_limit_error"}},
        )
        mock_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(side_effect=real_exc)
        mock_cm.__aexit__ = AsyncMock(return_value=False)
        mock_client.messages.stream.return_value = mock_cm

        with patch("server.engine_rebuild.anthropic_stream.notify_fast_mode_rejected") as mock_notify:
            with patch("server.engine_rebuild.anthropic_stream.anthropic.AsyncAnthropic", return_value=mock_client):
                with pytest.raises(TurnError) as exc_info:
                    async for _ in stream_anthropic(context):
                        pass

                assert exc_info.value.code == "rate_limited"
                mock_notify.assert_not_called()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_fast_mode_context(is_fast_mode: bool):
    """Return a minimal TurnContext for testing the stream_anthropic 429 handler."""
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    model_cfg = ModelConfig(
        model_id="claude-sonnet-4-6",
        provider=Provider.ANTHROPIC,
        max_output_tokens=64000,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=200000,
    )
    thinking_spec = ThinkingSpec(mode=ThinkingMode.DISABLED)

    return TurnContext(
        messages=(),
        system_blocks=(),
        enabled_tools=(),
        model_config=model_cfg,
        thinking_spec=thinking_spec,
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=None,
        is_fast_mode=is_fast_mode,
        api_key="sk-test-key",
    )
