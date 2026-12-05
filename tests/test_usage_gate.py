"""
Unit tests for server.engine_rebuild.usage_gate.UsageGate.

Verifies that the per-turn single-shot barrier:
  - initialises with both flags clear.
  - allows the first emission and gates subsequent ones per counter.
  - keeps the two flags independent (one set does not bleed to the other).
"""

import pytest

from server.engine_rebuild.usage_gate import UsageGate


class TestUsageGateInit:
    """Freshly constructed gate has both flags False."""

    def test_prompt_emitted_starts_false(self) -> None:
        gate = UsageGate()
        assert gate.prompt_emitted is False

    def test_completion_emitted_starts_false(self) -> None:
        gate = UsageGate()
        assert gate.completion_emitted is False


class TestUsageGatePromptFlag:
    """prompt_emitted behaves as a single-shot latch."""

    def test_caller_sets_flag(self) -> None:
        gate = UsageGate()
        gate.prompt_emitted = True
        assert gate.prompt_emitted is True

    def test_flag_gates_subsequent_check(self) -> None:
        gate = UsageGate()
        gate.prompt_emitted = True
        # Simulate a second chunk: gate already set, so caller must skip.
        assert gate.prompt_emitted is True  # guard holds

    def test_flag_can_be_read_before_set(self) -> None:
        gate = UsageGate()
        # First chunk: not yet emitted.
        if not gate.prompt_emitted:
            gate.prompt_emitted = True
        assert gate.prompt_emitted is True


class TestUsageGateCompletionFlag:
    """completion_emitted behaves as a single-shot latch."""

    def test_caller_sets_flag(self) -> None:
        gate = UsageGate()
        gate.completion_emitted = True
        assert gate.completion_emitted is True

    def test_flag_gates_subsequent_check(self) -> None:
        gate = UsageGate()
        gate.completion_emitted = True
        assert gate.completion_emitted is True


class TestUsageGateFlagIndependence:
    """Setting one flag must not affect the other."""

    def test_prompt_set_does_not_bleed_to_completion(self) -> None:
        gate = UsageGate()
        gate.prompt_emitted = True
        assert gate.completion_emitted is False

    def test_completion_set_does_not_bleed_to_prompt(self) -> None:
        gate = UsageGate()
        gate.completion_emitted = True
        assert gate.prompt_emitted is False

    def test_both_independent_round_trip(self) -> None:
        gate = UsageGate()
        gate.prompt_emitted = True
        gate.completion_emitted = True
        assert gate.prompt_emitted is True
        assert gate.completion_emitted is True
