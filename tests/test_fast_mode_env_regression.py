"""
Tests: Fast-mode env-detection regression (SB-3.38 H6).

Asserts that the env-detected fast-mode state correctly threads through the
full call chain into HeaderContext construction at anthropic_stream._build_request_params.

Regression surfaces (all must hold simultaneously):
  - HYPERRELAY_FAST_MODE=1 set  -> fast-mode header present in request params.
  - HYPERRELAY_FAST_MODE unset  -> fast-mode header absent.
  - HYPERRELAY_DISABLE_FAST_MODE=1 set (suppression) -> fast-mode header absent.
  - Cooldown active (from notify_fast_mode_rejected) -> fast-mode header absent.
  - Non-Claude model_id at agent_loop call site -> is_fast_mode_active returns False,
    header absent in HeaderContext.

The threading path is:
  agent_loop._build_turn_context
    -> is_fast_mode_active(model_id=config.model_config.model_id)
    -> TurnContext.is_fast_mode
  anthropic_stream._build_request_params
    -> HeaderContext(is_fast_mode=context.is_fast_mode)
    -> assemble_beta_headers(header_ctx)
    -> params["extra_headers"]["anthropic-beta"]
"""

from __future__ import annotations

import pytest

from server.engine_rebuild.api_headers import FAST_MODE_HEADER
from server.engine_rebuild.fast_mode import (
    notify_fast_mode_rejected,
    reset_fast_mode_cooldown,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_params_for_model(
    model_id: str = "claude-sonnet-4-6",
    api_key: str = "sk-test-key",
) -> dict:
    """Construct request params via anthropic_stream._build_request_params
    using a minimal TurnContext.  Returns the assembled params dict so tests
    can inspect the extra_headers anthropic-beta value.
    """
    from server.engine_rebuild.anthropic_stream import _build_request_params
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    model_cfg = ModelConfig(
        model_id=model_id,
        provider=Provider.ANTHROPIC,
        max_output_tokens=64000,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=200000,
    )
    thinking_spec = ThinkingSpec(mode=ThinkingMode.DISABLED)

    # is_fast_mode is already computed upstream by agent_loop; here we simulate
    # what agent_loop._build_turn_context does -- call is_fast_mode_active with
    # the model_id so the model gate and env-var gate are both exercised.
    from server.engine_rebuild.fast_mode import is_fast_mode_active
    fast_mode = is_fast_mode_active(model_id=model_id)

    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=(),
        enabled_tools=(),
        model_config=model_cfg,
        thinking_spec=thinking_spec,
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=None,
        is_fast_mode=fast_mode,
        api_key=api_key,
    )
    return _build_request_params(ctx)


def _has_fast_mode_header(params: dict) -> bool:
    """Return True if the assembled params carry the fast-mode beta header."""
    headers_str: str = (
        params.get("extra_headers", {}).get("anthropic-beta", "")
    )
    return FAST_MODE_HEADER in headers_str


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_cooldown():
    reset_fast_mode_cooldown()
    yield
    reset_fast_mode_cooldown()


# ---------------------------------------------------------------------------
# SB-3.38: env-detection regression
# ---------------------------------------------------------------------------

class TestFastModeEnvRegression:

    def test_fast_mode_active_with_env_set(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """HYPERRELAY_FAST_MODE=1 must result in the fast-mode header in request params."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        params = _build_params_for_model("claude-sonnet-4-6")
        assert _has_fast_mode_header(params), (
            f"Expected '{FAST_MODE_HEADER}' in anthropic-beta header but got: "
            f"{params.get('extra_headers', {})}"
        )

    def test_fast_mode_absent_when_env_unset(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Without HYPERRELAY_FAST_MODE set, fast-mode header must be absent."""
        monkeypatch.delenv("HYPERRELAY_FAST_MODE", raising=False)
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        params = _build_params_for_model("claude-sonnet-4-6")
        assert not _has_fast_mode_header(params), (
            f"Expected no fast-mode header but found one in: "
            f"{params.get('extra_headers', {})}"
        )

    def test_fast_mode_suppressed_by_disable_var(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """HYPERRELAY_DISABLE_FAST_MODE=1 must suppress the header even when activation var is set."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.setenv("HYPERRELAY_DISABLE_FAST_MODE", "1")

        params = _build_params_for_model("claude-sonnet-4-6")
        assert not _has_fast_mode_header(params), (
            "Fast-mode header must be absent when suppression env var is set"
        )

    def test_fast_mode_suppressed_by_cooldown(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Active cooldown must suppress the fast-mode header end-to-end."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        notify_fast_mode_rejected()  # enter cooldown

        params = _build_params_for_model("claude-sonnet-4-6")
        assert not _has_fast_mode_header(params), (
            "Fast-mode header must be absent while cooldown is active"
        )

    def test_fast_mode_absent_for_non_claude_model(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Non-Claude model ID must be blocked by the model gate.

        The TurnContext.is_fast_mode flag is computed at turn-construction time
        via is_fast_mode_active(model_id=...).  When the model_id is not a
        Claude-family identifier the gate returns False, so the flag is False
        and the header is absent in the assembled params.
        """
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        from server.engine_rebuild.fast_mode import is_fast_mode_active
        # Verify the gate fires at the is_fast_mode_active level (the call site
        # in agent_loop uses model_id=config.model_config.model_id).
        assert is_fast_mode_active(model_id="gpt-4o") is False, (
            "is_fast_mode_active must return False for non-Claude model IDs"
        )

    def test_fast_mode_header_correct_value(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The emitted fast-mode beta header value must be the documented Anthropic identifier."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        params = _build_params_for_model("claude-sonnet-4-6")
        beta_value: str = params.get("extra_headers", {}).get("anthropic-beta", "")
        assert "fast-mode-2026-02-01" in beta_value

    def test_fast_mode_coexists_with_other_beta_headers(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When fast mode is active alongside another feature, both headers appear."""
        from server.engine_rebuild.anthropic_stream import _build_request_params
        from server.engine_rebuild.api_headers import INTERLEAVED_THINKING_HEADER
        from server.engine_rebuild.model_router import ModelConfig, Provider
        from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
        from server.engine_rebuild.turn_handler import TurnContext
        from server.engine_rebuild.workload import WorkloadKind

        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)

        # Use a pre-GA model so interleaved-thinking header is also emitted
        model_cfg = ModelConfig(
            model_id="claude-opus-4-1-20250805",
            provider=Provider.ANTHROPIC,
            max_output_tokens=32000,
            supports_thinking=True,
            supports_vision=False,
            supports_effort=False,
            context_window=200000,
        )
        thinking_spec = ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=1024)
        ctx = TurnContext(
            messages=({"role": "user", "content": "hello"},),
            system_blocks=(),
            enabled_tools=(),
            model_config=model_cfg,
            thinking_spec=thinking_spec,
            effort_level=None,
            workload_kind=WorkloadKind.INTERACTIVE,
            session_id=None,
            is_fast_mode=True,  # force True so we don't need env var threading here
            api_key="sk-test-key",
        )
        params = _build_request_params(ctx)
        beta_value = params.get("extra_headers", {}).get("anthropic-beta", "")
        assert FAST_MODE_HEADER in beta_value
        assert INTERLEAVED_THINKING_HEADER in beta_value
