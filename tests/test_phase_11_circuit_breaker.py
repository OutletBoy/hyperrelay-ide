"""
Phase 11 — Circuit Breaker Verification Tests
===============================================
Tests for the centralized loop + stall detection module.

All tests are pure-function (no IO, no network, no API keys).
"""

import unittest
from server.engine.circuit_breaker import (
    CircuitBreakerConfig,
    CircuitBreakerDecision,
    CircuitBreakerTrigger,
    ToolLoopState,
    evaluate_tool_proposal,
    detect_pattern_loop,
)


# ════════════════════════════════════════════════════════════════════════════
# CircuitBreakerConfig
# ════════════════════════════════════════════════════════════════════════════

class TestCircuitBreakerConfig(unittest.TestCase):
    """Test default config values are sane."""

    def test_default_thresholds_positive(self):
        cfg = CircuitBreakerConfig()
        self.assertGreater(cfg.max_repeated_tool_calls, 0)
        self.assertGreater(cfg.max_repeated_read_tools, 0)
        self.assertGreater(cfg.max_global_tool_calls, 0)
        self.assertGreater(cfg.max_global_read_tools, 0)
        self.assertGreater(cfg.global_warning_threshold, 0)
        self.assertGreater(cfg.pattern_cycle_threshold, 0)
        self.assertGreater(cfg.min_pattern_length, 0)
        self.assertGreater(cfg.max_workflow_length, 0)
        self.assertGreater(cfg.stall_threshold, 0)
        self.assertGreater(cfg.stall_lookback, 0)

    def test_read_tools_tuple(self):
        cfg = CircuitBreakerConfig()
        self.assertIsInstance(cfg.read_tools, tuple)
        self.assertIn("read_file", cfg.read_tools)
        self.assertIn("search", cfg.read_tools)
        self.assertIn("grep_search", cfg.read_tools)

    def test_stall_threshold_reasonable(self):
        cfg = CircuitBreakerConfig()
        # Stall threshold should be higher than lookback to avoid premature triggers
        self.assertGreaterEqual(cfg.stall_threshold, cfg.stall_lookback)

    def test_read_tools_more_lenient(self):
        cfg = CircuitBreakerConfig()
        self.assertGreater(cfg.max_repeated_read_tools, cfg.max_repeated_tool_calls)
        self.assertGreater(cfg.max_global_read_tools, cfg.max_global_tool_calls)

    def test_custom_config(self):
        cfg = CircuitBreakerConfig(max_repeated_tool_calls=5, stall_threshold=10)
        self.assertEqual(cfg.max_repeated_tool_calls, 5)
        self.assertEqual(cfg.stall_threshold, 10)


# ════════════════════════════════════════════════════════════════════════════
# ToolLoopState
# ════════════════════════════════════════════════════════════════════════════

class TestToolLoopState(unittest.TestCase):
    """Test state management."""

    def test_initial_state_empty(self):
        state = ToolLoopState()
        self.assertEqual(state.per_cycle_counts, {})
        self.assertEqual(state.global_counts, {})
        self.assertEqual(state.workflow_sequence, [])
        self.assertEqual(state.stall_counter, 0)
        self.assertEqual(state.last_progress_snapshot, 0)
        self.assertEqual(state.recent_signatures, [])

    def test_reset_cycle_clears_per_cycle(self):
        state = ToolLoopState()
        state.per_cycle_counts["sig_a"] = 3
        state.global_counts["sig_a"] = 5
        state.workflow_sequence.append("sig_a")
        state.reset_cycle()
        self.assertEqual(state.per_cycle_counts, {})
        # Global and workflow should survive cycle reset
        self.assertEqual(state.global_counts["sig_a"], 5)
        self.assertEqual(state.workflow_sequence, ["sig_a"])

    def test_reset_cycle_preserves_global(self):
        state = ToolLoopState()
        state.global_counts["x"] = 10
        state.stall_counter = 3
        state.reset_cycle()
        self.assertEqual(state.global_counts["x"], 10)
        self.assertEqual(state.stall_counter, 3)

    def test_reset_all_clears_everything(self):
        state = ToolLoopState()
        state.per_cycle_counts["a"] = 1
        state.global_counts["a"] = 2
        state.workflow_sequence.append("a")
        state.stall_counter = 5
        state.last_progress_snapshot = 10
        state.recent_signatures.append("a")
        state.reset_all()
        self.assertEqual(state.per_cycle_counts, {})
        self.assertEqual(state.global_counts, {})
        self.assertEqual(state.workflow_sequence, [])
        self.assertEqual(state.stall_counter, 0)
        self.assertEqual(state.last_progress_snapshot, 0)
        self.assertEqual(state.recent_signatures, [])


# ════════════════════════════════════════════════════════════════════════════
# detect_pattern_loop
# ════════════════════════════════════════════════════════════════════════════

class TestDetectPatternLoop(unittest.TestCase):
    """Test pattern loop detection (extracted from AgentLoop)."""

    def test_no_pattern_short_sequence(self):
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        # Only 1 item — too short for any pattern
        self.assertFalse(detect_pattern_loop(["a"], "b", cfg))

    def test_detects_ab_ab_pattern(self):
        """A→B repeated 2 times, then A again → loop."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        seq = ["a", "b", "a", "b"]  # 2 full cycles
        self.assertTrue(detect_pattern_loop(seq, "a", cfg))  # Would start 3rd

    def test_detects_abc_abc_pattern(self):
        """A→B→C repeated 2 times, then A again → loop."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        seq = ["a", "b", "c", "a", "b", "c"]  # 2 full cycles
        self.assertTrue(detect_pattern_loop(seq, "a", cfg))  # Would start 3rd

    def test_no_false_positive_on_single_cycle(self):
        """A→B only once, then A again — NOT a loop (only 1 cycle)."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        seq = ["a", "b"]  # 1 cycle
        self.assertFalse(detect_pattern_loop(seq, "a", cfg))

    def test_first_element_match_required(self):
        """A→B repeated 2 times, but proposing C → not a loop start."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        seq = ["a", "b", "a", "b"]
        self.assertFalse(detect_pattern_loop(seq, "c", cfg))

    def test_different_cycles_not_pattern(self):
        """A→B then A→C — not a repeating pattern."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=2, min_pattern_length=2)
        seq = ["a", "b", "a", "c"]
        self.assertFalse(detect_pattern_loop(seq, "a", cfg))

    def test_empty_sequence(self):
        cfg = CircuitBreakerConfig()
        self.assertFalse(detect_pattern_loop([], "a", cfg))

    def test_higher_threshold_requires_more_cycles(self):
        """With threshold=3, 2 cycles is NOT enough."""
        cfg = CircuitBreakerConfig(pattern_cycle_threshold=3, min_pattern_length=2)
        seq = ["a", "b", "a", "b"]  # Only 2 cycles
        self.assertFalse(detect_pattern_loop(seq, "a", cfg))
        # 3 cycles IS enough
        seq3 = ["a", "b", "a", "b", "a", "b"]
        self.assertTrue(detect_pattern_loop(seq3, "a", cfg))


# ════════════════════════════════════════════════════════════════════════════
# evaluate_tool_proposal — L1/L2/L3 detection
# ════════════════════════════════════════════════════════════════════════════

class TestEvaluateToolProposal(unittest.TestCase):
    """Test the central decision engine."""

    def _cfg(self, **kwargs):
        return CircuitBreakerConfig(**kwargs)

    def test_first_call_never_triggers(self):
        state = ToolLoopState()
        d = evaluate_tool_proposal(state, "write_file:{}", "write_file", False, 0)
        self.assertFalse(d.triggered)

    def test_repeated_signature_triggers_l1(self):
        """Non-read tool: max_repeated_tool_calls=1, so 2nd call triggers L1."""
        cfg = self._cfg(max_repeated_tool_calls=1)
        state = ToolLoopState()
        d1 = evaluate_tool_proposal(state, "write:{}", "write", False, 0, cfg)
        self.assertFalse(d1.triggered)
        d2 = evaluate_tool_proposal(state, "write:{}", "write", False, 0, cfg)
        self.assertTrue(d2.triggered)
        self.assertEqual(d2.trigger.reason, "repeated_tool_signature")
        self.assertEqual(d2.trigger.tool_name, "write")

    def test_global_count_triggers_l2(self):
        """Global count exceeds max_global_tool_calls."""
        cfg = self._cfg(max_repeated_tool_calls=100, max_global_tool_calls=3)
        state = ToolLoopState()
        # Call 3 times in different cycles (reset per-cycle each time)
        for _ in range(3):
            state.reset_cycle()
            evaluate_tool_proposal(state, "write:{}", "write", False, 0, cfg)
        # 4th global call triggers
        state.reset_cycle()
        d = evaluate_tool_proposal(state, "write:{}", "write", False, 0, cfg)
        self.assertTrue(d.triggered)
        self.assertEqual(d.trigger.reason, "excessive_global_repeats")

    def test_pattern_loop_triggers_l3(self):
        """A→B pattern repeated threshold times, then A → triggers L3."""
        cfg = self._cfg(
            max_repeated_tool_calls=100,
            max_global_tool_calls=100,
            pattern_cycle_threshold=2,
            min_pattern_length=2,
        )
        state = ToolLoopState()
        # Build A→B × 2 cycles
        for _ in range(2):
            state.reset_cycle()
            evaluate_tool_proposal(state, "a", "tool_a", False, 0, cfg)
            evaluate_tool_proposal(state, "b", "tool_b", False, 0, cfg)
        # Next A should trigger pattern
        state.reset_cycle()
        d = evaluate_tool_proposal(state, "a", "tool_a", False, 0, cfg)
        self.assertTrue(d.triggered)
        self.assertEqual(d.trigger.reason, "repeating_workflow_pattern")

    def test_read_tool_elevated_threshold(self):
        """Read tools get max_repeated_read_tools (10), not max_repeated_tool_calls (1)."""
        cfg = self._cfg(max_repeated_tool_calls=1, max_repeated_read_tools=10, stall_threshold=100)
        state = ToolLoopState()
        # 10 calls should all pass for read tool (simulate progress to avoid stall)
        for i in range(10):
            d = evaluate_tool_proposal(state, "read:{}", "read_file", True, i, cfg)
            self.assertFalse(d.triggered, f"Triggered unexpectedly on call {i+1}")
        # 11th should trigger L1
        d = evaluate_tool_proposal(state, "read:{}", "read_file", True, 10, cfg)
        self.assertTrue(d.triggered)

    def test_read_tool_not_blocked_by_pattern(self):
        """Read tools are exempt from L3 pattern detection."""
        cfg = self._cfg(
            max_repeated_read_tools=100,
            max_global_read_tools=100,
            pattern_cycle_threshold=2,
            min_pattern_length=2,
        )
        state = ToolLoopState()
        # Build read→search × 2 cycles
        for _ in range(2):
            state.reset_cycle()
            evaluate_tool_proposal(state, "read:a", "read_file", True, 0, cfg)
            evaluate_tool_proposal(state, "search:b", "search", True, 0, cfg)
        # Next read should NOT trigger (read tools exempt from pattern)
        state.reset_cycle()
        d = evaluate_tool_proposal(state, "read:a", "read_file", True, 0, cfg)
        self.assertFalse(d.triggered)

    def test_warning_injected_above_threshold(self):
        """Global count > warning_threshold (but below trigger) should inject warning."""
        cfg = self._cfg(
            max_repeated_tool_calls=100,
            max_global_tool_calls=100,
            global_warning_threshold=2,
        )
        state = ToolLoopState()
        # First 2 calls: no warning
        d1 = evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        self.assertFalse(d1.inject_warning)
        state.reset_cycle()
        d2 = evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        self.assertFalse(d2.inject_warning)
        # 3rd call: global=3 > threshold=2, warning injected
        state.reset_cycle()
        d3 = evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        self.assertFalse(d3.triggered)
        self.assertTrue(d3.inject_warning)
        self.assertIsNotNone(d3.warning_message)
        self.assertIn("repeating", d3.warning_message.lower())

    def test_decision_is_deterministic(self):
        """Same state + same input → same decision (Invariant F)."""
        cfg = self._cfg()
        # Run identical sequences twice
        results = []
        for _ in range(2):
            state = ToolLoopState()
            d1 = evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
            d2 = evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
            results.append((d1.triggered, d2.triggered))
        self.assertEqual(results[0], results[1])


# ════════════════════════════════════════════════════════════════════════════
# evaluate_tool_proposal — Stall detection
# ════════════════════════════════════════════════════════════════════════════

class TestStallDetection(unittest.TestCase):
    """Test stall detection (Phase 11 new behavior)."""

    def _cfg(self, **kwargs):
        defaults = dict(
            max_repeated_tool_calls=100,
            max_repeated_read_tools=100,
            max_global_tool_calls=100,
            max_global_read_tools=100,
            pattern_cycle_threshold=100,
            stall_threshold=3,
            stall_lookback=2,
        )
        defaults.update(kwargs)
        return CircuitBreakerConfig(**defaults)

    def test_stall_triggers_after_n_no_progress(self):
        """N calls with no new completed operations → stall trigger."""
        cfg = self._cfg(stall_threshold=3, stall_lookback=2)
        state = ToolLoopState()
        # All calls with total_completed_ops=0 (no progress)
        # Use same signature so it appears in recent lookback
        for i in range(3):
            d = evaluate_tool_proposal(state, "tool:{}", "tool", False, 0, cfg)
        # 3 no-progress calls and sig in lookback → not yet triggered (counter only 2 at 3rd call)
        # Actually: call 1 → stall_counter=1, call 2 → stall_counter=2, call 3 → stall_counter=3
        # At call 3, counter=3 >= threshold=3 AND "tool:{}" in recent lookback → TRIGGER
        self.assertTrue(d.triggered)
        self.assertEqual(d.trigger.reason, "stall_no_progress")

    def test_stall_resets_on_progress(self):
        """When completed ops increase, stall counter resets."""
        cfg = self._cfg(stall_threshold=3, stall_lookback=2)
        state = ToolLoopState()
        # 2 no-progress calls
        evaluate_tool_proposal(state, "tool:{}", "tool", False, 0, cfg)
        evaluate_tool_proposal(state, "tool:{}", "tool", False, 0, cfg)
        self.assertEqual(state.stall_counter, 2)
        # Progress! total_completed_ops increases
        d = evaluate_tool_proposal(state, "tool:{}", "tool", False, 1, cfg)
        self.assertFalse(d.triggered)
        self.assertEqual(state.stall_counter, 0)

    def test_stall_only_triggers_if_recent_sig(self):
        """Stall only triggers if the proposed sig is in recent lookback."""
        cfg = self._cfg(stall_threshold=3, stall_lookback=2)
        state = ToolLoopState()
        # 3 no-progress calls with sig "a"
        for _ in range(3):
            evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
        # Now propose completely new sig "brand_new" — should NOT trigger stall
        # because "brand_new:{}" is not in recent_signatures lookback
        state2 = ToolLoopState()
        state2.stall_counter = 10  # Artificially high
        state2.last_progress_snapshot = 0
        state2.recent_signatures = ["old1", "old2"]
        d = evaluate_tool_proposal(state2, "brand_new:{}", "brand_new", False, 0, cfg)
        # brand_new:{} not in recent_signatures → no stall trigger
        self.assertFalse(d.triggered)

    def test_stall_does_not_trigger_on_new_sig(self):
        """A brand-new signature (not in recent lookback) bypasses stall."""
        cfg = self._cfg(stall_threshold=2, stall_lookback=2)
        state = ToolLoopState()
        # 2 no-progress calls with "a"
        evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
        evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
        # Counter is now 2, equals threshold. But propose "b" which is NOT in lookback
        d = evaluate_tool_proposal(state, "b:{}", "b", False, 0, cfg)
        # "b:{}" not in recent lookback → stall NOT triggered
        self.assertFalse(d.triggered)


# ════════════════════════════════════════════════════════════════════════════
# CircuitBreakerTrigger
# ════════════════════════════════════════════════════════════════════════════

class TestCircuitBreakerTrigger(unittest.TestCase):
    """Test trigger dataclass."""

    def test_trigger_has_reason_and_message(self):
        t = CircuitBreakerTrigger(
            reason="repeated_tool_signature",
            message="Tool 'write' called 5 times",
            tool_name="write",
        )
        self.assertEqual(t.reason, "repeated_tool_signature")
        self.assertIn("write", t.message)

    def test_trigger_has_tool_name(self):
        t = CircuitBreakerTrigger(
            reason="stall_no_progress",
            message="Stalled",
            tool_name="read_file",
        )
        self.assertEqual(t.tool_name, "read_file")

    def test_trigger_frozen(self):
        t = CircuitBreakerTrigger(reason="stall_no_progress", message="m")
        with self.assertRaises(Exception):
            t.reason = "changed"

    def test_trigger_optional_fields_default_none(self):
        t = CircuitBreakerTrigger(reason="stall_no_progress", message="m")
        self.assertIsNone(t.tool_signature)
        self.assertIsNone(t.repeat_count)
        self.assertIsNone(t.global_repeat_count)
        self.assertIsNone(t.workflow_tail)


# ════════════════════════════════════════════════════════════════════════════
# CircuitBreakerDecision
# ════════════════════════════════════════════════════════════════════════════

class TestCircuitBreakerDecision(unittest.TestCase):
    """Test decision dataclass."""

    def test_not_triggered_defaults(self):
        d = CircuitBreakerDecision(triggered=False)
        self.assertFalse(d.triggered)
        self.assertIsNone(d.trigger)
        self.assertFalse(d.inject_warning)
        self.assertIsNone(d.warning_message)

    def test_triggered_with_trigger(self):
        t = CircuitBreakerTrigger(reason="stall_no_progress", message="stuck")
        d = CircuitBreakerDecision(triggered=True, trigger=t)
        self.assertTrue(d.triggered)
        self.assertIs(d.trigger, t)

    def test_frozen(self):
        d = CircuitBreakerDecision(triggered=False)
        with self.assertRaises(Exception):
            d.triggered = True


# ════════════════════════════════════════════════════════════════════════════
# TurnMetricsCollector integration
# ════════════════════════════════════════════════════════════════════════════

class TestMetricsIntegration(unittest.TestCase):
    """Test that TurnMetricsCollector records breaker events."""

    def test_default_no_circuit_breaker(self):
        from server.engine.metrics_logger import TurnMetricsCollector
        mc = TurnMetricsCollector()
        self.assertFalse(mc._circuit_breaker_triggered)
        self.assertIsNone(mc._circuit_breaker_reason)

    def test_record_circuit_breaker(self):
        from server.engine.metrics_logger import TurnMetricsCollector
        mc = TurnMetricsCollector()
        mc.record_circuit_breaker("stall_no_progress")
        self.assertTrue(mc._circuit_breaker_triggered)
        self.assertEqual(mc._circuit_breaker_reason, "stall_no_progress")

    def test_circuit_breaker_in_build_turn_metrics(self):
        from server.engine.metrics_logger import TurnMetricsCollector
        import time
        mc = TurnMetricsCollector()
        mc.record_circuit_breaker("repeated_tool_signature")
        metrics = mc.build_turn_metrics(
            session_id="sess1",
            turn_id="turn1",
            agent_id="agent1",
            agent_name="TestAgent",
            provider="test",
            model="test-model",
            prompt_version="v2",
            request_start_ts=time.time() - 1,
            request_end_ts=time.time(),
        )
        self.assertTrue(metrics["circuit_breaker_triggered"])
        self.assertEqual(metrics["circuit_breaker_reason"], "repeated_tool_signature")

    def test_no_circuit_breaker_in_metrics(self):
        from server.engine.metrics_logger import TurnMetricsCollector
        import time
        mc = TurnMetricsCollector()
        metrics = mc.build_turn_metrics(
            session_id="sess1",
            turn_id="turn1",
            agent_id="agent1",
            agent_name="TestAgent",
            provider="test",
            model="test-model",
            prompt_version="v2",
            request_start_ts=time.time() - 1,
            request_end_ts=time.time(),
        )
        self.assertFalse(metrics["circuit_breaker_triggered"])
        self.assertIsNone(metrics["circuit_breaker_reason"])


# ════════════════════════════════════════════════════════════════════════════
# Edge cases & integration
# ════════════════════════════════════════════════════════════════════════════

class TestEdgeCases(unittest.TestCase):
    """Test edge cases and integration scenarios."""

    def test_workflow_sequence_trimmed(self):
        """Workflow sequence should not grow beyond max_workflow_length."""
        cfg = CircuitBreakerConfig(
            max_workflow_length=5,
            max_repeated_tool_calls=100,
            max_global_tool_calls=100,
        )
        state = ToolLoopState()
        for i in range(20):
            evaluate_tool_proposal(state, f"tool_{i}:{{}}", f"tool_{i}", False, i, cfg)
        self.assertLessEqual(len(state.workflow_sequence), cfg.max_workflow_length)

    def test_recent_signatures_trimmed(self):
        """Recent signatures should not grow unbounded."""
        cfg = CircuitBreakerConfig(
            stall_lookback=3,
            max_repeated_tool_calls=100,
            max_global_tool_calls=100,
        )
        state = ToolLoopState()
        for i in range(50):
            evaluate_tool_proposal(state, f"tool_{i}:{{}}", f"tool_{i}", False, i, cfg)
        # recent_signatures should be trimmed to stall_lookback + 2
        self.assertLessEqual(len(state.recent_signatures), cfg.stall_lookback + 2)

    def test_state_mutation_only_on_state(self):
        """evaluate_tool_proposal should only mutate the state object."""
        cfg = CircuitBreakerConfig()
        state = ToolLoopState()
        old_cfg_threshold = cfg.max_repeated_tool_calls
        evaluate_tool_proposal(state, "a:{}", "a", False, 0, cfg)
        # Config should be unchanged
        self.assertEqual(cfg.max_repeated_tool_calls, old_cfg_threshold)

    def test_multiple_different_tools_no_trigger(self):
        """Different tools should not trigger L1 or L2."""
        cfg = CircuitBreakerConfig()
        state = ToolLoopState()
        tools = ["read_file", "write_file", "search", "run_terminal", "patch_file"]
        for t in tools:
            d = evaluate_tool_proposal(state, f"{t}:unique_{t}", t, False, 0, cfg)
            self.assertFalse(d.triggered, f"Triggered unexpectedly on {t}")

    def test_l1_triggers_before_l2(self):
        """L1 (per-cycle) should trigger before L2 (global) when both would fire."""
        cfg = CircuitBreakerConfig(max_repeated_tool_calls=1, max_global_tool_calls=1)
        state = ToolLoopState()
        evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        d = evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        self.assertTrue(d.triggered)
        # L1 fires first because per-cycle count is checked before global
        self.assertEqual(d.trigger.reason, "repeated_tool_signature")

    def test_trigger_includes_counts(self):
        """Trigger should include repeat_count and global_repeat_count."""
        cfg = CircuitBreakerConfig(max_repeated_tool_calls=1)
        state = ToolLoopState()
        evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        d = evaluate_tool_proposal(state, "w:{}", "write", False, 0, cfg)
        self.assertTrue(d.triggered)
        self.assertEqual(d.trigger.repeat_count, 2)
        self.assertEqual(d.trigger.global_repeat_count, 2)

    def test_default_config_used_when_none(self):
        """When config is None, default config should be used."""
        state = ToolLoopState()
        d = evaluate_tool_proposal(state, "a:{}", "a", False, 0, None)
        self.assertFalse(d.triggered)


if __name__ == "__main__":
    unittest.main()
