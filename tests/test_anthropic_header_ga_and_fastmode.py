"""
Tests: GA model classification + fast-mode header wiring (SB-1.2 delta + epsilon).

delta coverage:
  - GA models (claude-opus-4-7, claude-opus-4-6, claude-sonnet-4-6, claude-haiku-4-5
    and their snapshot / dot-format variants) must NOT receive the
    interleaved-thinking beta header when thinking is enabled.
  - Pre-GA models (claude-opus-4-5, claude-sonnet-4-5, claude-opus-4-1) MUST
    receive the interleaved-thinking header when thinking is enabled.
  - GA alias tokens ("opus", "sonnet", "haiku", "default") must be recognized.

epsilon coverage:
  - TurnContext.is_fast_mode field is present and defaults to False.
  - HeaderContext(is_fast_mode=True) causes assemble_beta_headers to emit
    the fast-mode beta header; False suppresses it.
  - HYPERRELAY_FAST_MODE env-var round-trip: is_fast_mode_active() returns True
    when the activation var is set and suppression var is absent.
"""

from __future__ import annotations

import dataclasses
import os

import pytest

from server.engine_rebuild.api_headers import (
    FAST_MODE_HEADER,
    INTERLEAVED_THINKING_HEADER,
    HeaderContext,
    assemble_beta_headers,
)
from server.engine_rebuild.fast_mode import is_fast_mode_active
from server.engine_rebuild.turn_handler import TurnContext


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _thinking_headers(model: str) -> list[str]:
    """Return beta headers for a thinking-enabled Anthropic request."""
    ctx = HeaderContext(
        model=model,
        provider="anthropic",
        has_thinking=True,
        has_budget_control=False,
        is_fast_mode=False,
    )
    return assemble_beta_headers(ctx)


def _fast_mode_headers(is_fast: bool, model: str = "claude-opus-4-7") -> list[str]:
    """Return beta headers for a request with the given fast-mode flag."""
    ctx = HeaderContext(
        model=model,
        provider="anthropic",
        has_thinking=False,
        has_budget_control=False,
        is_fast_mode=is_fast,
    )
    return assemble_beta_headers(ctx)


# ---------------------------------------------------------------------------
# delta: GA model classification
# ---------------------------------------------------------------------------

class TestGAModelClassification:
    """GA models must not receive the interleaved-thinking beta header."""

    @pytest.mark.parametrize("model_id", [
        # 4.7 generation
        "claude-opus-4-7",
        "claude-opus-4-7-20260101",
        "claude-opus-4.7",
        # 4.6 generation
        "claude-opus-4-6",
        "claude-sonnet-4-6",
        "claude-opus-4.6",
        "claude-sonnet-4.6",
        # 4.5 generation -- Haiku only graduated
        "claude-haiku-4-5",
        "claude-haiku-4-5-20251001",
        "claude-haiku-4.5",
    ])
    def test_ga_model_no_interleaved_thinking_header(self, model_id: str) -> None:
        """GA model with thinking enabled must not receive interleaved-thinking header."""
        headers = _thinking_headers(model_id)
        assert INTERLEAVED_THINKING_HEADER not in headers, (
            f"{model_id} is GA but received interleaved-thinking header: {headers}"
        )

    @pytest.mark.parametrize("alias", ["opus", "sonnet", "haiku", "default"])
    def test_ga_alias_no_interleaved_thinking_header(self, alias: str) -> None:
        """Short GA alias tokens must also be recognized as GA."""
        headers = _thinking_headers(alias)
        assert INTERLEAVED_THINKING_HEADER not in headers, (
            f"Alias '{alias}' should be GA but received interleaved-thinking header"
        )

    @pytest.mark.parametrize("model_id", [
        "claude-opus-4-5-20251101",
        "claude-sonnet-4-5-20250929",
        "claude-opus-4-1-20250805",
        "claude-sonnet-4-20250514",
        "claude-opus-3-5-sonnet-20241022",
    ])
    def test_pre_ga_model_receives_interleaved_thinking_header(self, model_id: str) -> None:
        """Pre-GA models with thinking enabled must still receive the interleaved-thinking header."""
        headers = _thinking_headers(model_id)
        assert INTERLEAVED_THINKING_HEADER in headers, (
            f"{model_id} is pre-GA but did not receive interleaved-thinking header: {headers}"
        )

    def test_non_anthropic_provider_returns_empty(self) -> None:
        """Non-Anthropic providers must receive an empty header list regardless of model."""
        ctx = HeaderContext(
            model="gemini-2.5-pro",
            provider="google",
            has_thinking=True,
            has_budget_control=False,
            is_fast_mode=True,
        )
        assert assemble_beta_headers(ctx) == []


# ---------------------------------------------------------------------------
# epsilon: fast-mode wiring
# ---------------------------------------------------------------------------

class TestFastModeWiring:
    """Fast-mode flag must propagate from TurnContext through to beta headers."""

    def test_turn_context_has_is_fast_mode_field(self) -> None:
        """TurnContext dataclass must expose an is_fast_mode boolean field."""
        field_names = {f.name for f in dataclasses.fields(TurnContext)}
        assert "is_fast_mode" in field_names, (
            "TurnContext is missing the is_fast_mode field (epsilon defect not fixed)"
        )

    def test_turn_context_is_fast_mode_defaults_false(self) -> None:
        """is_fast_mode must default to False so existing callers are unaffected."""
        field_map = {f.name: f for f in dataclasses.fields(TurnContext)}
        assert field_map["is_fast_mode"].default is False or \
               field_map["is_fast_mode"].default == False, (
            "TurnContext.is_fast_mode must default to False"
        )

    def test_header_context_fast_mode_false_no_header(self) -> None:
        """is_fast_mode=False must not produce the fast-mode beta header."""
        headers = _fast_mode_headers(is_fast=False)
        assert FAST_MODE_HEADER not in headers

    def test_header_context_fast_mode_true_emits_header(self) -> None:
        """is_fast_mode=True must cause the fast-mode beta header to appear."""
        headers = _fast_mode_headers(is_fast=True)
        assert FAST_MODE_HEADER in headers, (
            f"Expected '{FAST_MODE_HEADER}' in headers but got: {headers}"
        )

    def test_fast_mode_header_value_is_correct(self) -> None:
        """The fast-mode header constant must match the official Anthropic beta value."""
        assert FAST_MODE_HEADER == "fast-mode-2026-02-01"

    def test_env_var_round_trip_activation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Setting HYPERRELAY_FAST_MODE=1 must cause is_fast_mode_active() to return True."""
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        assert is_fast_mode_active() is True

    def test_env_var_suppression_takes_priority(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """HYPERRELAY_DISABLE_FAST_MODE=1 must suppress fast mode even when activation var is set."""
        monkeypatch.setenv("HYPERRELAY_FAST_MODE", "1")
        monkeypatch.setenv("HYPERRELAY_DISABLE_FAST_MODE", "1")
        assert is_fast_mode_active() is False

    def test_env_var_inactive_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Fast mode must be off when neither env var is set."""
        monkeypatch.delenv("HYPERRELAY_FAST_MODE", raising=False)
        monkeypatch.delenv("HYPERRELAY_DISABLE_FAST_MODE", raising=False)
        assert is_fast_mode_active() is False

    def test_fast_mode_header_emitted_for_ga_model(self) -> None:
        """Fast-mode header must emit for GA models (independent of the GA thinking classification)."""
        headers = _fast_mode_headers(is_fast=True, model="claude-opus-4-7")
        assert FAST_MODE_HEADER in headers

    def test_fast_mode_and_thinking_headers_are_independent(self) -> None:
        """A GA model with both fast_mode and thinking enabled: fast-mode header present,
        interleaved-thinking header absent."""
        ctx = HeaderContext(
            model="claude-opus-4-7",
            provider="anthropic",
            has_thinking=True,
            has_budget_control=False,
            is_fast_mode=True,
        )
        headers = assemble_beta_headers(ctx)
        assert FAST_MODE_HEADER in headers
        assert INTERLEAVED_THINKING_HEADER not in headers
