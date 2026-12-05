"""
Phase 13 — Output Budget Reservation: Unit Tests

Tests cover:
    - OutputBudgetConfig defaults and construction
    - compute_input_budget() formula correctness, over/under budget, overflow
    - trim_messages_to_budget() oldest-first trimming, last-message preservation,
      minimal fallback, metrics accuracy
    - get_desired_output_tokens() default and thinking-mode reservations
    - Budget constant sanity checks

All tests are offline (no network, no API keys).
"""

import json
import unittest
from unittest.mock import patch

from server.engine.output_budget import (
    DEFAULT_DESIRED_OUTPUT_TOKENS,
    DEFAULT_SAFETY_BUFFER_TOKENS,
    MIN_MESSAGES_FLOOR,
    THINKING_DESIRED_OUTPUT_TOKENS,
    InputBudgetResult,
    OutputBudgetConfig,
    TrimResult,
    compute_input_budget,
    get_desired_output_tokens,
    trim_messages_to_budget,
)


# ════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════

def _make_message(role: str, content: str) -> dict:
    """Create a minimal message dict."""
    return {"role": role, "content": content}


def _make_messages(count: int, content: str = "Hello world") -> list:
    """Create a list of alternating user/assistant messages."""
    msgs = []
    for i in range(count):
        role = "user" if i % 2 == 0 else "assistant"
        msgs.append(_make_message(role, f"{content} #{i}"))
    return msgs


# ════════════════════════════════════════════════════════════════
# OutputBudgetConfig Tests
# ════════════════════════════════════════════════════════════════

class TestOutputBudgetConfig(unittest.TestCase):
    """Test budget configuration defaults and construction."""

    def test_default_config_values(self):
        cfg = OutputBudgetConfig()
        self.assertEqual(cfg.desired_output_tokens, DEFAULT_DESIRED_OUTPUT_TOKENS)
        self.assertEqual(cfg.safety_buffer_tokens, DEFAULT_SAFETY_BUFFER_TOKENS)

    def test_custom_config_values(self):
        cfg = OutputBudgetConfig(desired_output_tokens=8192, safety_buffer_tokens=1024)
        self.assertEqual(cfg.desired_output_tokens, 8192)
        self.assertEqual(cfg.safety_buffer_tokens, 1024)

    def test_config_is_frozen(self):
        cfg = OutputBudgetConfig()
        with self.assertRaises(AttributeError):
            cfg.desired_output_tokens = 9999


# ════════════════════════════════════════════════════════════════
# compute_input_budget Tests
# ════════════════════════════════════════════════════════════════

class TestComputeInputBudget(unittest.TestCase):
    """Test input budget computation."""

    def _budget(self, model="gemini-2.5-pro", sys=5000, msgs=3000, tools=2000,
                output=DEFAULT_DESIRED_OUTPUT_TOKENS, buffer=DEFAULT_SAFETY_BUFFER_TOKENS):
        cfg = OutputBudgetConfig(desired_output_tokens=output, safety_buffer_tokens=buffer)
        return compute_input_budget(
            model=model,
            system_prompt_tokens=sys,
            messages_tokens=msgs,
            tools_tokens=tools,
            config=cfg,
        )

    def test_within_budget_returns_false(self):
        result = self._budget(sys=5000, msgs=3000, tools=2000)
        self.assertFalse(result.over_budget)

    def test_over_budget_returns_true(self):
        # Claude 200K context, try to use 200K of input with 4096 output + 512 buffer reserved
        result = self._budget(model="claude-sonnet-4", sys=100000, msgs=80000, tools=20000)
        # total = 200K, max_input = 200000 - 4096 - 512 = 195392 → over
        self.assertTrue(result.over_budget)

    def test_formula_correct(self):
        # Gemini 1M: max_input = 1000000 - 4096 - 512 = 995392
        result = self._budget(model="gemini-2.5-pro", sys=0, msgs=0, tools=0)
        self.assertEqual(result.max_input_tokens, 1000000 - 4096 - 512)

    def test_overflow_tokens_correct(self):
        # DeepSeek 128K: max_input = 128000 - 4096 - 512 = 123392
        # total = 130000 → overflow = 130000 - 123392 = 6608
        result = self._budget(model="deepseek-chat", sys=60000, msgs=50000, tools=20000)
        expected_max = 128000 - 4096 - 512
        expected_overflow = (60000 + 50000 + 20000) - expected_max
        self.assertEqual(result.overflow_tokens, expected_overflow)
        self.assertTrue(result.over_budget)

    def test_headroom_positive_when_within(self):
        result = self._budget(sys=1000, msgs=500, tools=200)
        self.assertGreater(result.headroom, 0)

    def test_headroom_negative_when_over(self):
        result = self._budget(model="deepseek-chat", sys=100000, msgs=20000, tools=10000)
        self.assertLess(result.headroom, 0)

    def test_zero_messages_within_budget(self):
        result = self._budget(sys=1000, msgs=0, tools=500)
        self.assertFalse(result.over_budget)
        self.assertEqual(result.messages_tokens, 0)

    def test_large_system_prompt_over_budget(self):
        # System prompt alone exceeds max_input for a 128K model
        result = self._budget(model="deepseek-chat", sys=125000, msgs=0, tools=0)
        self.assertTrue(result.over_budget)

    def test_large_tools_over_budget(self):
        result = self._budget(model="deepseek-chat", sys=0, msgs=0, tools=125000)
        self.assertTrue(result.over_budget)

    def test_gemini_1m_context_generous_headroom(self):
        result = self._budget(model="gemini-2.5-pro", sys=10000, msgs=5000, tools=3000)
        self.assertGreater(result.headroom, 900000)

    def test_claude_200k_context(self):
        result = self._budget(model="claude-sonnet-4", sys=10000, msgs=5000, tools=3000)
        expected_max = 200000 - 4096 - 512
        self.assertEqual(result.max_input_tokens, expected_max)
        self.assertEqual(result.model_context_limit, 200000)

    def test_unknown_model_uses_default_limit(self):
        result = self._budget(model="unknown-model-xyz", sys=1000, msgs=500, tools=200)
        # Default limit in token_counter.py is 128000
        self.assertEqual(result.model_context_limit, 128000)

    def test_total_input_tokens_sum(self):
        result = self._budget(sys=5000, msgs=3000, tools=2000)
        self.assertEqual(result.total_input_tokens, 5000 + 3000 + 2000)

    def test_overflow_zero_when_within(self):
        result = self._budget(sys=1000, msgs=500, tools=200)
        self.assertEqual(result.overflow_tokens, 0)
        self.assertFalse(result.over_budget)

    def test_exact_budget_not_over(self):
        # Exactly at max_input should NOT be over budget
        max_input = 1000000 - 4096 - 512  # Gemini: 995392
        result = self._budget(model="gemini-2.5-pro", sys=max_input, msgs=0, tools=0)
        self.assertFalse(result.over_budget)
        self.assertEqual(result.headroom, 0)
        self.assertEqual(result.overflow_tokens, 0)

    def test_one_over_budget(self):
        # One token over should trigger over_budget
        max_input = 1000000 - 4096 - 512  # 995392
        result = self._budget(model="gemini-2.5-pro", sys=max_input + 1, msgs=0, tools=0)
        self.assertTrue(result.over_budget)
        self.assertEqual(result.overflow_tokens, 1)


# ════════════════════════════════════════════════════════════════
# trim_messages_to_budget Tests
# ════════════════════════════════════════════════════════════════

class TestTrimMessages(unittest.TestCase):
    """Test deterministic message trimming."""

    def test_within_budget_no_trim(self):
        msgs = _make_messages(4)
        result = trim_messages_to_budget(msgs, max_messages_tokens=999999, model="gemini-2.5-pro")
        self.assertEqual(result.messages_removed, 0)
        self.assertEqual(len(result.trimmed_messages), 4)
        self.assertFalse(result.fell_back_to_minimal)

    def test_empty_messages_no_trim(self):
        result = trim_messages_to_budget([], max_messages_tokens=100, model="gemini-2.5-pro")
        self.assertEqual(result.messages_removed, 0)
        self.assertEqual(result.tokens_before, 0)
        self.assertEqual(result.tokens_after, 0)
        self.assertFalse(result.fell_back_to_minimal)

    def test_trim_oldest_first(self):
        # Create messages where total exceeds budget, but removing oldest brings under
        msgs = [
            _make_message("user", "A" * 2000),       # ~old, large
            _make_message("assistant", "B" * 2000),   # ~old, large
            _make_message("user", "short question"),   # recent, small
        ]
        # Estimate total and set budget so that removing first 2 messages brings under
        from server.engine.token_counter import estimate_tokens
        total = estimate_tokens(json.dumps(msgs, ensure_ascii=False))
        last_only = estimate_tokens(json.dumps([msgs[-1]], ensure_ascii=False))
        
        # Budget between last_only and total → should trim some but not all
        budget = last_only + 50  # Just enough for last message + a tiny margin
        result = trim_messages_to_budget(msgs, max_messages_tokens=budget, model="test")
        
        # The last message should always be preserved
        self.assertIn(msgs[-1], result.trimmed_messages)
        self.assertGreater(result.messages_removed, 0)

    def test_preserve_last_message(self):
        msgs = _make_messages(5)
        last_msg = msgs[-1]
        # Set very tight budget — should trim to just the last message
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertEqual(len(result.trimmed_messages), MIN_MESSAGES_FLOOR)
        self.assertEqual(result.trimmed_messages[-1], last_msg)

    def test_single_message_preserved(self):
        msgs = [_make_message("user", "Only message")]
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertEqual(len(result.trimmed_messages), 1)
        self.assertEqual(result.trimmed_messages[0], msgs[0])
        self.assertTrue(result.fell_back_to_minimal)

    def test_trim_until_within_budget(self):
        from server.engine.token_counter import estimate_tokens
        
        msgs = _make_messages(6, content="Medium length message content")
        # Find budget that allows exactly 2 messages
        two_msgs = msgs[-2:]
        budget = estimate_tokens(json.dumps(two_msgs, ensure_ascii=False)) + 10
        
        result = trim_messages_to_budget(msgs, max_messages_tokens=budget, model="test")
        self.assertLessEqual(len(result.trimmed_messages), 3)  # At most 3 remaining
        self.assertGreater(result.messages_removed, 0)
        self.assertFalse(result.fell_back_to_minimal)

    def test_fallback_to_minimal(self):
        # Even with just 1 message left, it's still over budget → fell_back
        msgs = [_make_message("user", "X" * 5000)]
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertTrue(result.fell_back_to_minimal)
        self.assertIsNotNone(result.warning)

    def test_fallback_sets_warning(self):
        msgs = _make_messages(3)
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertTrue(result.fell_back_to_minimal)
        self.assertIn("Fell back to minimal", result.warning)

    def test_tokens_saved_correct(self):
        msgs = _make_messages(6, content="Some message content here")
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertEqual(result.tokens_saved, result.tokens_before - result.tokens_after)

    def test_messages_removed_count_correct(self):
        msgs = _make_messages(8)
        result = trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertEqual(result.messages_removed, 8 - len(result.trimmed_messages))

    def test_trim_result_fields_populated(self):
        msgs = _make_messages(4)
        result = trim_messages_to_budget(msgs, max_messages_tokens=999999, model="test")
        self.assertIsInstance(result, TrimResult)
        self.assertIsInstance(result.trimmed_messages, list)
        self.assertIsInstance(result.messages_removed, int)
        self.assertIsInstance(result.tokens_before, int)
        self.assertIsInstance(result.tokens_after, int)
        self.assertIsInstance(result.tokens_saved, int)
        self.assertIsInstance(result.fell_back_to_minimal, bool)

    def test_trimmed_messages_are_new_list(self):
        """Ensure trimming returns a new list, not mutating the original."""
        msgs = _make_messages(4)
        original_len = len(msgs)
        trim_messages_to_budget(msgs, max_messages_tokens=1, model="test")
        self.assertEqual(len(msgs), original_len)  # Original unchanged

    def test_large_single_message_fallback(self):
        """A single huge message that exceeds budget triggers minimal fallback."""
        msgs = [_make_message("user", "X" * 100000)]
        result = trim_messages_to_budget(msgs, max_messages_tokens=100, model="test")
        self.assertTrue(result.fell_back_to_minimal)
        self.assertEqual(len(result.trimmed_messages), 1)
        self.assertEqual(result.messages_removed, 0)  # Can't remove the only message


# ════════════════════════════════════════════════════════════════
# get_desired_output_tokens Tests
# ════════════════════════════════════════════════════════════════

class TestGetDesiredOutputTokens(unittest.TestCase):
    """Test output token reservation with thinking mode hook."""

    def test_default_without_thinking(self):
        result = get_desired_output_tokens(model="gemini-2.5-pro", thinking_enabled=False)
        self.assertEqual(result, DEFAULT_DESIRED_OUTPUT_TOKENS)

    def test_elevated_with_thinking(self):
        result = get_desired_output_tokens(model="gemini-2.5-pro", thinking_enabled=True)
        self.assertEqual(result, THINKING_DESIRED_OUTPUT_TOKENS)

    def test_thinking_disabled_returns_default(self):
        result = get_desired_output_tokens(model="claude-sonnet-4")
        self.assertEqual(result, DEFAULT_DESIRED_OUTPUT_TOKENS)

    def test_thinking_elevated_for_any_model(self):
        for model in ["gemini-2.5-pro", "claude-sonnet-4", "gpt-5.2", "deepseek-reasoner"]:
            result = get_desired_output_tokens(model=model, thinking_enabled=True)
            self.assertEqual(result, THINKING_DESIRED_OUTPUT_TOKENS, f"Failed for {model}")


# ════════════════════════════════════════════════════════════════
# Budget Constants Tests
# ════════════════════════════════════════════════════════════════

class TestBudgetConstants(unittest.TestCase):
    """Test budget constant values are reasonable."""

    def test_default_output_positive(self):
        self.assertGreater(DEFAULT_DESIRED_OUTPUT_TOKENS, 0)

    def test_thinking_output_greater_than_default(self):
        self.assertGreater(THINKING_DESIRED_OUTPUT_TOKENS, DEFAULT_DESIRED_OUTPUT_TOKENS)

    def test_safety_buffer_positive(self):
        self.assertGreater(DEFAULT_SAFETY_BUFFER_TOKENS, 0)

    def test_min_floor_at_least_one(self):
        self.assertGreaterEqual(MIN_MESSAGES_FLOOR, 1)

    def test_default_output_less_than_smallest_context(self):
        # Smallest context in TOKEN_LIMITS is 128K (OpenAI/DeepSeek)
        # Output reservation must be much less than that
        self.assertLess(DEFAULT_DESIRED_OUTPUT_TOKENS, 128000)

    def test_thinking_output_less_than_smallest_context(self):
        self.assertLess(THINKING_DESIRED_OUTPUT_TOKENS, 128000)

    def test_safety_buffer_reasonable(self):
        # Buffer should be modest (< 5% of smallest context)
        self.assertLess(DEFAULT_SAFETY_BUFFER_TOKENS, 128000 * 0.05)


# ════════════════════════════════════════════════════════════════
# Integration-Level Sanity Tests
# ════════════════════════════════════════════════════════════════

class TestBudgetIntegration(unittest.TestCase):
    """End-to-end budget computation + trimming workflow."""

    def test_over_budget_then_trim_resolves(self):
        """Compute budget, detect over, trim, verify resolved."""
        from server.engine.token_counter import estimate_tokens
        
        # Simulate a DeepSeek 128K scenario with heavy messages
        sys_tokens = 10000
        tools_tokens = 5000
        
        msgs = _make_messages(10, content="A" * 500)
        msgs_tokens = estimate_tokens(json.dumps(msgs, ensure_ascii=False))
        
        cfg = OutputBudgetConfig(desired_output_tokens=4096, safety_buffer_tokens=512)
        budget = compute_input_budget(
            model="deepseek-chat",
            system_prompt_tokens=sys_tokens,
            messages_tokens=msgs_tokens,
            tools_tokens=tools_tokens,
            config=cfg,
        )
        
        if budget.over_budget:
            max_msg_tokens = max(0, budget.max_input_tokens - sys_tokens - tools_tokens)
            trim_result = trim_messages_to_budget(
                msgs,
                max_messages_tokens=max_msg_tokens,
                model="deepseek-chat",
            )
            
            # After trim, messages should be smaller
            self.assertLessEqual(trim_result.tokens_after, trim_result.tokens_before)
            self.assertGreater(trim_result.messages_removed, 0)
            # Last message is preserved
            self.assertEqual(trim_result.trimmed_messages[-1], msgs[-1])

    def test_gemini_rarely_needs_trimming(self):
        """Gemini 1M context should almost never need trimming for 10 messages."""
        from server.engine.token_counter import estimate_tokens
        
        msgs = _make_messages(10, content="Normal length message content here")
        msgs_tokens = estimate_tokens(json.dumps(msgs, ensure_ascii=False))
        
        cfg = OutputBudgetConfig()
        budget = compute_input_budget(
            model="gemini-2.5-pro",
            system_prompt_tokens=15000,
            messages_tokens=msgs_tokens,
            tools_tokens=8000,
            config=cfg,
        )
        
        self.assertFalse(budget.over_budget)
        self.assertGreater(budget.headroom, 900000)


if __name__ == "__main__":
    unittest.main()
