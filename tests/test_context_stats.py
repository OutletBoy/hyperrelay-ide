"""
Tests for server.engine_rebuild.context_stats (Phase E E1)

Covers:
  - ContextPressureStrategy enum shape and string values
  - ContextStats frozen dataclass shape
  - ContextStatsStore per-session accumulation and snapshot
  - get_session_stats_store resolver: isolation, creation, thread-safety shape
  - _reset_stats_stores_for_tests: clears all state
  - compute_dynamic_soft_limit_min: threshold math
  - get_baseline_overhead: component-counts summation
  - derive_strategy: threshold boundary conditions
  - _hash_session_id: PII-safe digest
"""

import math
import threading

import pytest

# ---------------------------------------------------------------------------
# Import guard -- module must exist before any test runs
# ---------------------------------------------------------------------------

import server.engine_rebuild.context_stats as cs


# ---------------------------------------------------------------------------
# Test: ContextPressureStrategy enum
# ---------------------------------------------------------------------------

class TestContextPressureStrategy:
    def test_strategy_members_present(self):
        """All four strategy members must exist with correct string values."""
        assert cs.ContextPressureStrategy.NORMAL.value == "normal"
        assert cs.ContextPressureStrategy.APPROACHING_SOFT.value == "approaching_soft"
        assert cs.ContextPressureStrategy.OVER_SOFT.value == "over_soft"
        assert cs.ContextPressureStrategy.APPROACHING_HARD.value == "approaching_hard"

    def test_strategy_is_str_enum(self):
        """Strategy enum must be a str subclass for SSE serialization."""
        import enum
        assert isinstance(cs.ContextPressureStrategy.NORMAL, str)
        # Confirm the enum also inherits from Enum
        assert isinstance(cs.ContextPressureStrategy.NORMAL, enum.Enum)

    def test_exactly_four_members(self):
        """Enum must have exactly four members -- no extras."""
        assert len(cs.ContextPressureStrategy) == 4


# ---------------------------------------------------------------------------
# Test: derive_strategy
# ---------------------------------------------------------------------------

class TestDeriveStrategy:
    def setup_method(self):
        """Use a fixed context_limit for reproducible boundary tests."""
        self.limit = 100_000

    def test_normal_below_warning(self):
        """Below warning ratio (0.75) -> NORMAL."""
        # 70% of limit is below the 0.75 warning threshold
        tokens = int(self.limit * 0.70)
        result = cs.derive_strategy(tokens, self.limit)
        assert result == cs.ContextPressureStrategy.NORMAL

    def test_approaching_soft_at_warning(self):
        """At or above warning ratio (0.75), below compact ratio (0.85) -> APPROACHING_SOFT."""
        tokens = int(self.limit * 0.80)
        result = cs.derive_strategy(tokens, self.limit)
        assert result == cs.ContextPressureStrategy.APPROACHING_SOFT

    def test_over_soft_at_compact_threshold(self):
        """At or above compact ratio (0.85), below critical ratio (0.95) -> OVER_SOFT."""
        tokens = int(self.limit * 0.90)
        result = cs.derive_strategy(tokens, self.limit)
        assert result == cs.ContextPressureStrategy.OVER_SOFT

    def test_approaching_hard_at_critical_threshold(self):
        """At or above critical ratio (0.95) -> APPROACHING_HARD."""
        tokens = int(self.limit * 0.96)
        result = cs.derive_strategy(tokens, self.limit)
        assert result == cs.ContextPressureStrategy.APPROACHING_HARD

    def test_zero_tokens(self):
        """Zero tokens must return NORMAL, not crash."""
        result = cs.derive_strategy(0, self.limit)
        assert result == cs.ContextPressureStrategy.NORMAL

    def test_zero_limit_returns_normal(self):
        """Zero context limit must not raise -- return NORMAL as safe default."""
        result = cs.derive_strategy(1000, 0)
        assert result == cs.ContextPressureStrategy.NORMAL


# ---------------------------------------------------------------------------
# Test: ContextStats frozen dataclass
# ---------------------------------------------------------------------------

class TestContextStats:
    def _make_stats(self, **overrides):
        # Constructs a ContextStats with the full 11-field (j) contract shape
        # (Phase E REWRITE §11). Phase F-owned fields default to 0 as they would
        # in E2/E3 before Phase F integration wires the per-component breakdown.
        defaults = dict(
            input_tokens=1000,
            output_tokens=500,
            thinking_tokens=0,
            tool_result_tokens=0,
            system_tokens=0,
            history_tokens=0,
            manifest_tokens=0,
            soft_limit=85_000,
            hard_limit=100_000,
            strategy=cs.ContextPressureStrategy.NORMAL,
            session_id_hash="abc123",
        )
        defaults.update(overrides)
        return cs.ContextStats(**defaults)

    def test_fields_accessible(self):
        stats = self._make_stats()
        assert stats.input_tokens == 1000
        assert stats.output_tokens == 500
        assert stats.thinking_tokens == 0
        assert stats.tool_result_tokens == 0
        assert stats.system_tokens == 0
        assert stats.history_tokens == 0
        assert stats.manifest_tokens == 0
        assert stats.soft_limit == 85_000
        assert stats.hard_limit == 100_000
        assert stats.strategy == cs.ContextPressureStrategy.NORMAL
        assert stats.session_id_hash == "abc123"

    def test_is_frozen(self):
        """ContextStats must be immutable -- assignment must raise FrozenInstanceError."""
        from dataclasses import FrozenInstanceError
        stats = self._make_stats()
        with pytest.raises(FrozenInstanceError):
            stats.input_tokens = 9999

    def test_j_contract_field_set_lock(self):
        """Structural lock: ContextStats carries exactly the 11 (j) contract fields.

        This is the regression guard for the E2/E3 (j)-contract restoration.
        Adding, removing, or renaming a field here is a breaking SSE wire change
        and must be coordinated with ContextStatsEvent + the catalog + the
        frontend route handler in the same task.
        """
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        expected = {
            "input_tokens",
            "output_tokens",
            "thinking_tokens",
            "tool_result_tokens",
            "system_tokens",
            "history_tokens",
            "manifest_tokens",
            "soft_limit",
            "hard_limit",
            "strategy",
            "session_id_hash",
        }
        assert field_names == expected, (
            f"ContextStats field set drift.\n"
            f"Expected (j contract): {sorted(expected)}\n"
            f"Got: {sorted(field_names)}\n"
            f"Extra: {sorted(field_names - expected)}\n"
            f"Missing: {sorted(expected - field_names)}"
        )

    def test_total_tokens_not_stored_on_frozen_stats(self):
        """total_tokens must NOT be a field on the frozen snapshot.

        Per the (j) contract, callers compute total = input + output on demand;
        the frozen snapshot stores only the components.
        """
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        assert "total_tokens" not in field_names, (
            "total_tokens leaked back onto ContextStats. "
            "It is intentionally absent from the (j) wire payload -- "
            "callers compute input_tokens + output_tokens themselves."
        )

    def test_turn_count_not_on_frozen_stats(self):
        """turn_count is internal Store state -- never on the frozen snapshot.

        ContextStatsStore.turn_count exists as the (b)-binding accumulator;
        ContextStats (the wire payload) intentionally omits it because a
        session-progress counter is not a token-pressure measurement.
        """
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        assert "turn_count" not in field_names, (
            "turn_count leaked onto frozen ContextStats. "
            "It belongs on the mutable ContextStatsStore only."
        )
        # The mutable accumulator must still carry it, however.
        store = cs.ContextStatsStore()
        assert hasattr(store, "turn_count")

    def test_hard_limit_field_replaces_context_limit(self):
        """The (j) contract names the hard ceiling 'hard_limit', not 'context_limit'."""
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        assert "hard_limit" in field_names
        assert "context_limit" not in field_names, (
            "context_limit must be renamed to hard_limit per the (j) contract."
        )


# ---------------------------------------------------------------------------
# Test: ContextStatsStore accumulation
# ---------------------------------------------------------------------------

class TestContextStatsStore:
    def setup_method(self):
        # Each test gets a fresh store to avoid state bleed
        self.store = cs.ContextStatsStore()

    def test_initial_state_zero(self):
        """A freshly created store starts at zero for all accumulators."""
        assert self.store.accumulated_input_tokens == 0
        assert self.store.accumulated_output_tokens == 0
        assert self.store.turn_count == 0

    def test_record_turn_accumulates_tokens(self):
        """record_turn adds to running totals on each call."""
        self.store.record_turn(input_tokens=100, output_tokens=50)
        assert self.store.accumulated_input_tokens == 100
        assert self.store.accumulated_output_tokens == 50
        assert self.store.turn_count == 1

    def test_multiple_turns_cumulative(self):
        """Multiple record_turn calls accumulate correctly."""
        self.store.record_turn(input_tokens=100, output_tokens=50)
        self.store.record_turn(input_tokens=200, output_tokens=80)
        assert self.store.accumulated_input_tokens == 300
        assert self.store.accumulated_output_tokens == 130
        assert self.store.turn_count == 2

    def test_compute_stats_returns_correct_snapshot(self):
        """compute_stats returns a frozen ContextStats reflecting current state."""
        self.store.record_turn(input_tokens=1000, output_tokens=500)
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="test-session")
        assert stats.input_tokens == 1000
        assert stats.output_tokens == 500
        # total_tokens is derived on demand, not stored on the (j) snapshot.
        assert stats.input_tokens + stats.output_tokens == 1500
        # turn_count lives on the mutable Store, not the frozen snapshot.
        assert self.store.turn_count == 1
        assert isinstance(stats.strategy, cs.ContextPressureStrategy)
        # session_id_hash must be non-empty and not the raw session_id
        assert stats.session_id_hash != "test-session"
        assert len(stats.session_id_hash) == 64  # SHA-256 hex is 64 chars

    def test_compute_stats_hard_limit_set(self):
        """compute_stats must set hard_limit from the model's catalog entry."""
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="s1")
        assert stats.hard_limit > 0

    def test_compute_stats_soft_limit_derived_from_compact_ratio(self):
        """soft_limit must equal int(hard_limit * TOKEN_COMPACT_RATIO)."""
        from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="s1")
        expected_soft = int(stats.hard_limit * TOKEN_COMPACT_RATIO)
        assert stats.soft_limit == expected_soft

    def test_compute_stats_phase_f_owned_fields_default_to_zero(self):
        """system / history / manifest tokens are 0 in E2/E3.

        Phase F integration owns populating these from the per-component
        baseline-overhead and tiered-history breakdowns. Until then, the
        compute_stats call site emits honest zeros for these three fields.
        """
        self.store.record_turn(input_tokens=1000, output_tokens=500)
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="phase-f-zeros")
        assert stats.system_tokens == 0
        assert stats.history_tokens == 0
        assert stats.manifest_tokens == 0

    def test_compute_stats_is_frozen(self):
        """The returned ContextStats must be frozen."""
        from dataclasses import FrozenInstanceError
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="s1")
        with pytest.raises(FrozenInstanceError):
            stats.input_tokens = 99

    # -- chatsize-c: the sums are billing; the size is last_fill ----------------

    def test_a_new_store_has_no_reading(self):
        assert self.store.last_fill is None

    def test_record_fill_replaces_never_adds(self):
        from server.engine_rebuild.context_fill import BASIS_PROMPT, FillReading
        first = FillReading(5_000, 200_000, True, BASIS_PROMPT, 1.0)
        second = FillReading(5_200, 200_000, True, BASIS_PROMPT, 2.0)
        self.store.record_fill(first)
        self.store.record_fill(second)
        assert self.store.last_fill is second
        # The billed sums are their own thing: a reading adds nothing to them.
        assert self.store.accumulated_input_tokens == 0 and self.store.turn_count == 0

    def test_record_turn_ignores_a_torn_count(self):
        """A non-number count adds nothing to the billed sums instead of
        crashing the turn (it raised a TypeError before chatsize-c)."""
        for torn in ("5000", None, True, 2.5):
            self.store.record_turn(torn, 10)
        assert self.store.accumulated_input_tokens == 0
        assert self.store.accumulated_output_tokens == 40
        assert self.store.turn_count == 4


# ---------------------------------------------------------------------------
# Test: _REGISTRIES resolver -- get_session_stats_store
# ---------------------------------------------------------------------------

class TestGetSessionStatsStore:
    def setup_method(self):
        cs._reset_stats_stores_for_tests()

    def teardown_method(self):
        cs._reset_stats_stores_for_tests()

    def test_creates_fresh_store_on_first_access(self):
        """First call with a new session_id creates and returns a ContextStatsStore."""
        store = cs.get_session_stats_store("session-001")
        assert isinstance(store, cs.ContextStatsStore)

    def test_same_session_returns_same_instance(self):
        """Repeated calls with the same session_id return the identical object."""
        s1 = cs.get_session_stats_store("session-xyz")
        s2 = cs.get_session_stats_store("session-xyz")
        assert s1 is s2

    def test_different_sessions_return_different_instances(self):
        """Different session_ids produce independent store instances."""
        sa = cs.get_session_stats_store("session-A")
        sb = cs.get_session_stats_store("session-B")
        assert sa is not sb

    def test_mutation_is_isolated_between_sessions(self):
        """Recording turns for one session does not affect another."""
        sa = cs.get_session_stats_store("session-A")
        sb = cs.get_session_stats_store("session-B")
        sa.record_turn(input_tokens=500, output_tokens=200)
        assert sb.accumulated_input_tokens == 0
        assert sb.turn_count == 0

    def test_empty_session_id_raises_value_error(self):
        """Empty session_id must raise ValueError -- mirrors compact_service contract."""
        with pytest.raises(ValueError):
            cs.get_session_stats_store("")

    def test_none_session_id_raises_value_error(self):
        """None session_id must raise ValueError."""
        with pytest.raises(ValueError):
            cs.get_session_stats_store(None)

    def test_reset_clears_all_sessions(self):
        """_reset_stats_stores_for_tests wipes all session state."""
        s_before = cs.get_session_stats_store("session-reset-test")
        s_before.record_turn(input_tokens=100, output_tokens=50)
        cs._reset_stats_stores_for_tests()
        s_after = cs.get_session_stats_store("session-reset-test")
        # A fresh instance -- not the same object, and starts at zero
        assert s_after is not s_before
        assert s_after.accumulated_input_tokens == 0

    def test_concurrent_same_session_id_creates_single_instance(self):
        """Two threads requesting the same fresh session_id produce exactly one store."""
        cs._reset_stats_stores_for_tests()
        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            results.append(cs.get_session_stats_store("concurrent-session"))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(results) == 2
        # Both threads must receive the same instance
        assert results[0] is results[1]


# ---------------------------------------------------------------------------
# Test: compute_dynamic_soft_limit_min
# ---------------------------------------------------------------------------

class TestComputeDynamicSoftLimitMin:
    def test_returns_absolute_minimum_when_baseline_tiny(self):
        """With near-zero overhead, result must not fall below ABSOLUTE_MIN_SOFT_LIMIT."""
        result = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=0,
            model_limit=200_000,
        )
        assert result >= cs.ABSOLUTE_MIN_SOFT_LIMIT

    def test_large_baseline_yields_higher_limit(self):
        """With a large baseline_overhead, the result must exceed ABSOLUTE_MIN_SOFT_LIMIT."""
        result = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=30_000,
            model_limit=200_000,
        )
        assert result > cs.ABSOLUTE_MIN_SOFT_LIMIT

    def test_result_is_multiple_of_round_step(self):
        """Result must be rounded up to the nearest SOFT_LIMIT_ROUND_STEP."""
        result = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=12_000,
            model_limit=200_000,
        )
        assert result % cs.SOFT_LIMIT_ROUND_STEP == 0

    def test_custom_recent_budget_affects_result(self):
        """Passing a custom recent_budget changes the dynamic minimum."""
        result_low = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=10_000,
            model_limit=200_000,
            recent_budget=1_000,
        )
        result_high = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=10_000,
            model_limit=200_000,
            recent_budget=20_000,
        )
        assert result_high >= result_low

    def test_zero_model_limit_does_not_crash(self):
        """Zero model_limit must not raise -- clamps or returns the minimum."""
        result = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=0,
            model_limit=0,
        )
        assert result >= cs.ABSOLUTE_MIN_SOFT_LIMIT

    def test_negative_baseline_treated_as_zero(self):
        """Negative baseline_overhead should not produce a value below the absolute min."""
        result = cs.compute_dynamic_soft_limit_min(
            baseline_overhead=-9999,
            model_limit=200_000,
        )
        assert result >= cs.ABSOLUTE_MIN_SOFT_LIMIT


# ---------------------------------------------------------------------------
# Test: get_baseline_overhead
# ---------------------------------------------------------------------------

class TestGetBaselineOverhead:
    def test_empty_component_counts_returns_base_overhead(self):
        """With no component counts, returns the built-in base overhead constant."""
        result = cs.get_baseline_overhead({})
        # The base overhead for system prompt infrastructure must be positive
        assert result > 0

    def test_component_counts_are_summed(self):
        """All values in component_counts must be added to the result."""
        base = cs.get_baseline_overhead({})
        with_components = cs.get_baseline_overhead({
            "rules": 1000,
            "memories": 500,
        })
        assert with_components == base + 1500

    def test_unknown_component_keys_are_still_summed(self):
        """Arbitrary component keys must be accepted and summed."""
        base = cs.get_baseline_overhead({})
        result = cs.get_baseline_overhead({"custom_block": 300})
        assert result == base + 300

    def test_zero_component_values_preserved(self):
        """Components with zero token counts do not inflate the total."""
        base = cs.get_baseline_overhead({})
        result = cs.get_baseline_overhead({"empty_memory": 0})
        assert result == base

    def test_none_component_counts_uses_defaults(self):
        """Passing None as component_counts should behave like empty dict."""
        result_empty = cs.get_baseline_overhead({})
        result_none = cs.get_baseline_overhead(None)
        assert result_none == result_empty


# ---------------------------------------------------------------------------
# Test: _hash_session_id
# ---------------------------------------------------------------------------

class TestHashSessionId:
    def test_returns_64_char_hex_string(self):
        """SHA-256 hex digest must be exactly 64 lowercase hex chars."""
        digest = cs._hash_session_id("test-session-123")
        assert len(digest) == 64
        assert all(c in "0123456789abcdef" for c in digest)

    def test_deterministic(self):
        """Same input must always produce the same digest."""
        d1 = cs._hash_session_id("my-session")
        d2 = cs._hash_session_id("my-session")
        assert d1 == d2

    def test_different_inputs_produce_different_digests(self):
        """Distinct session_ids must produce distinct digests (no trivial collision)."""
        d1 = cs._hash_session_id("session-A")
        d2 = cs._hash_session_id("session-B")
        assert d1 != d2

    def test_does_not_return_raw_session_id(self):
        """The returned value must not equal the input -- PII safety."""
        sid = "my-raw-session-id"
        digest = cs._hash_session_id(sid)
        assert digest != sid


# ---------------------------------------------------------------------------
# Test: E2 -- compute_thinking_tokens (multi-provider matrix)
# ---------------------------------------------------------------------------
#
# Synthetic message ledgers -- no real provider API calls.
#
# Anthropic shape: assistant content list with {"type": "thinking", "thinking": "<text>"}
# Google shape: content list with {"type": "text", "text": "<text>", "thought": True}
# OpenAI/DeepSeek/xAI: reasoning in delta.reasoning_content during streaming,
#   not persisted to canonical message ledger -> honest 0 from ledger-based computation
# No-reasoning models: honest 0 by contract (no fabrication per §14)

from server.engine_rebuild.model_router import Provider


class TestComputeThinkingTokens:
    """Provider matrix coverage for compute_thinking_tokens module function."""

    @staticmethod
    def _anthropic_messages_with_thinking(thinking_text: str) -> list[dict]:
        return [
            {"role": "user", "content": "Hello"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": thinking_text},
                    {"type": "text", "text": "Answer"},
                ],
            },
        ]

    @staticmethod
    def _anthropic_messages_no_thinking() -> list[dict]:
        return [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Plain answer, no thinking block."},
        ]

    @staticmethod
    def _google_messages_with_thought(thought_text: str) -> list[dict]:
        return [
            {"role": "user", "content": "Hello"},
            {
                "role": "model",
                "content": [
                    {"type": "text", "text": thought_text, "thought": True},
                    {"type": "text", "text": "Final answer"},
                ],
            },
        ]

    # Anthropic tests
    def test_anthropic_thinking_tokens_nonzero_for_thinking_blocks(self):
        """Anthropic: thinking content blocks must yield a positive thinking_token count."""
        messages = self._anthropic_messages_with_thinking("This is my reasoning.")
        result = cs.compute_thinking_tokens(
            messages=messages,
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result > 0

    def test_anthropic_thinking_tokens_zero_when_no_thinking_blocks(self):
        """Anthropic: ledger without thinking blocks must return 0."""
        result = cs.compute_thinking_tokens(
            messages=self._anthropic_messages_no_thinking(),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result == 0

    def test_anthropic_longer_thinking_text_yields_more_tokens(self):
        """Anthropic: longer thinking text produces more tokens than shorter."""
        short_text = "Brief."
        long_text = "Extended reasoning that spans many tokens and words. " * 10
        result_short = cs.compute_thinking_tokens(
            messages=self._anthropic_messages_with_thinking(short_text),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        result_long = cs.compute_thinking_tokens(
            messages=self._anthropic_messages_with_thinking(long_text),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result_long > result_short

    def test_anthropic_multiple_thinking_blocks_accumulate(self):
        """Anthropic: two thinking blocks in one turn accumulate to a higher total."""
        single = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "First step."},
                {"type": "text", "text": "Answer"},
            ]},
        ]
        doubled = [
            {"role": "user", "content": "Q"},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "First step."},
                {"type": "thinking", "thinking": "Second step."},
                {"type": "text", "text": "Answer"},
            ]},
        ]
        result_single = cs.compute_thinking_tokens(
            messages=single, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        result_doubled = cs.compute_thinking_tokens(
            messages=doubled, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        assert result_doubled > result_single

    # OpenAI tests -- honest zero (reasoning_tokens in usage block, not in canonical ledger)
    def test_openai_returns_honest_zero_from_ledger(self):
        """OpenAI: canonical message ledger does not carry reasoning tokens -> 0."""
        messages = [
            {"role": "user", "content": "Solve this."},
            {"role": "assistant", "content": "The answer is 42."},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.OPENAI, model="gpt-5",
        )
        assert result == 0

    def test_openai_no_fabrication_from_visible_text(self):
        """OpenAI: must NOT extract thinking tokens from visible assistant text."""
        messages = [
            {"role": "user", "content": "Explain."},
            {"role": "assistant", "content": "Let me think... the answer is 42."},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.OPENAI, model="o3",
        )
        assert result == 0

    # DeepSeek tests -- honest zero
    def test_deepseek_returns_honest_zero(self):
        """DeepSeek: reasoning_tokens not in canonical ledger -> honest 0."""
        messages = [
            {"role": "user", "content": "2+2?"},
            {"role": "assistant", "content": "4"},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.DEEPSEEK, model="deepseek-reasoner",
        )
        assert result == 0

    # xAI tests -- honest zero
    def test_xai_returns_honest_zero(self):
        """xAI: reasoning_tokens not in canonical ledger -> honest 0."""
        messages = [
            {"role": "user", "content": "Analyze this."},
            {"role": "assistant", "content": "Analysis complete."},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.XAI, model="grok-4",
        )
        assert result == 0

    # Google tests -- thought=True parts
    def test_google_thought_parts_yield_nonzero(self):
        """Google: parts with thought=True must contribute to thinking_token count."""
        messages = self._google_messages_with_thought("Step-by-step reasoning here.")
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.GOOGLE, model="gemini-2.5-flash",
        )
        assert result > 0

    def test_google_no_thought_parts_yields_zero(self):
        """Google: messages without thought=True parts return 0."""
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "model", "content": [
                {"type": "text", "text": "Plain response without thought flag"},
            ]},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.GOOGLE, model="gemini-2.5-flash",
        )
        assert result == 0

    def test_google_only_thought_flagged_parts_counted(self):
        """Google: non-thought parts must not inflate the thinking_token count."""
        thought_text = "My reasoning."
        from server.engine_rebuild.tokenizers import tokenizer_for
        tok = tokenizer_for(Provider.GOOGLE)
        thought_only_count = tok.count(thought_text)
        messages = [
            {"role": "user", "content": "Q"},
            {"role": "model", "content": [
                {"type": "text", "text": thought_text, "thought": True},
                # Much longer non-thought text -- must NOT be counted
                {"type": "text", "text": "Verbose answer " * 50},
            ]},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.GOOGLE, model="gemini-2.5-flash",
        )
        # Result should be close to thought_only_count, not bloated by the non-thought text
        assert result <= thought_only_count + 5

    # No-reasoning-channel models / UNKNOWN / BEDROCK
    def test_unknown_provider_honest_zero(self):
        """UNKNOWN provider: no native reasoning channel -> honest 0."""
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages, provider=Provider.UNKNOWN, model="some-model",
        )
        assert result == 0

    def test_bedrock_provider_honest_zero(self):
        """BEDROCK hosted proxy: honest 0 (no native reasoning channel exposed)."""
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hi back"},
        ]
        result = cs.compute_thinking_tokens(
            messages=messages,
            provider=Provider.BEDROCK,
            model="arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-3",
        )
        assert result == 0

    # Edge cases
    def test_empty_messages_returns_zero_for_all_providers(self):
        """Empty message list must return 0 for every provider."""
        for provider in [
            Provider.ANTHROPIC, Provider.OPENAI, Provider.GOOGLE,
            Provider.DEEPSEEK, Provider.XAI, Provider.UNKNOWN,
        ]:
            assert cs.compute_thinking_tokens(
                messages=[], provider=provider, model="claude-sonnet-4-6",
            ) == 0, f"Failed for provider {provider}"

    def test_none_messages_returns_zero(self):
        """None messages must return 0 without raising."""
        result = cs.compute_thinking_tokens(
            messages=None, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        assert result == 0


# ---------------------------------------------------------------------------
# Test: E2 -- compute_tool_result_tokens (canonical-ledger view)
# ---------------------------------------------------------------------------
#
# Canonical Anthropic-shape: user messages with content list where items have
# type=="tool_result".  Per Phase E §7, provider branching is eliminated because
# the canonical ledger normalizes all providers to this shape.

class TestComputeToolResultTokens:
    """Covers compute_tool_result_tokens against the canonical Anthropic-shape ledger."""

    @staticmethod
    def _messages_with_tool_result(tool_content: str) -> list[dict]:
        return [
            {"role": "user", "content": "Run this."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "bash",
                 "input": {"command": "ls"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": tool_content},
            ]},
        ]

    @staticmethod
    def _messages_no_tool_results() -> list[dict]:
        return [
            {"role": "user", "content": "Tell me about Python."},
            {"role": "assistant", "content": "Python is a programming language."},
        ]

    def test_no_tool_results_returns_zero(self):
        """Ledger without tool_result blocks must return 0."""
        result = cs.compute_tool_result_tokens(
            messages=self._messages_no_tool_results(),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result == 0

    def test_returns_positive_for_tool_result_content(self):
        """Non-empty tool_result content must yield a positive token count."""
        result = cs.compute_tool_result_tokens(
            messages=self._messages_with_tool_result("File listing: a.py b.py"),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result > 0

    def test_longer_tool_result_yields_more_tokens(self):
        """Longer tool result content must produce more tokens than shorter."""
        short = "OK"
        long = "Line 1\nLine 2\nLine 3\n" * 20
        assert (
            cs.compute_tool_result_tokens(
                messages=self._messages_with_tool_result(long),
                provider=Provider.ANTHROPIC,
                model="claude-sonnet-4-6",
            )
            >
            cs.compute_tool_result_tokens(
                messages=self._messages_with_tool_result(short),
                provider=Provider.ANTHROPIC,
                model="claude-sonnet-4-6",
            )
        )

    def test_two_tool_results_accumulate(self):
        """Two tool_result blocks must produce more tokens than one."""
        messages_two = [
            {"role": "user", "content": "Use tools."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "read",
                 "input": {"path": "a.py"}},
                {"type": "tool_use", "id": "t2", "name": "read",
                 "input": {"path": "b.py"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1",
                 "content": "Result data here."},
                {"type": "tool_result", "tool_use_id": "t2",
                 "content": "Result data here."},
            ]},
        ]
        result_one = cs.compute_tool_result_tokens(
            messages=self._messages_with_tool_result("Result data here."),
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        result_two = cs.compute_tool_result_tokens(
            messages=messages_two,
            provider=Provider.ANTHROPIC,
            model="claude-sonnet-4-6",
        )
        assert result_two >= result_one * 2

    def test_provider_param_accepted_for_all_providers(self):
        """provider parameter accepted without error for all providers (canonical ledger is provider-neutral)."""
        messages = self._messages_with_tool_result("some output")
        for provider in [Provider.ANTHROPIC, Provider.OPENAI, Provider.GOOGLE,
                         Provider.DEEPSEEK, Provider.XAI]:
            result = cs.compute_tool_result_tokens(
                messages=messages, provider=provider, model="claude-sonnet-4-6",
            )
            assert isinstance(result, int) and result >= 0

    def test_empty_tool_result_content_returns_zero(self):
        """Empty string tool_result content must not raise and must return 0."""
        messages = [
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": ""},
            ]},
        ]
        result = cs.compute_tool_result_tokens(
            messages=messages, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        assert result == 0

    def test_none_messages_returns_zero(self):
        """None messages must return 0."""
        assert cs.compute_tool_result_tokens(
            messages=None, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        ) == 0

    def test_empty_messages_returns_zero(self):
        """Empty message list must return 0."""
        assert cs.compute_tool_result_tokens(
            messages=[], provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        ) == 0

    # -----------------------------------------------------------------------
    # FIX D -- list-shaped tool_result content (Anthropic canonical shape)
    # -----------------------------------------------------------------------
    # Phase E REWRITE §7: tool_result.content may be a string OR a list of
    # typed parts (text + image).  These tests lock the regression guard.

    def test_tool_result_list_content_text_parts_counted(self):
        """tool_result.content as a list of text parts must sum each part's tokens."""
        messages = [
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": [
                    {"type": "text", "text": "First chunk of tool output."},
                    {"type": "text", "text": "Second chunk follows here."},
                ]},
            ]},
        ]
        result_list = cs.compute_tool_result_tokens(
            messages=messages, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        # Result must be positive (text content present) and equal to the sum
        # of the two parts measured independently via the same tokenizer path.
        from server.engine_rebuild.token_counter import count_text
        expected = (
            count_text("First chunk of tool output.", "claude-sonnet-4-6")
            + count_text("Second chunk follows here.", "claude-sonnet-4-6")
        )
        assert result_list > 0
        assert result_list == expected

    def test_tool_result_list_content_image_parts_apply_overhead(self):
        """tool_result.content list with one image part must add _IMAGE_PART_OVERHEAD."""
        from server.engine_rebuild.token_counter import _IMAGE_PART_OVERHEAD
        messages = [
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": [
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/png", "data": "..."
                    }},
                ]},
            ]},
        ]
        result = cs.compute_tool_result_tokens(
            messages=messages, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        assert result == _IMAGE_PART_OVERHEAD

    def test_tool_result_list_content_mixed_parts_summed(self):
        """tool_result.content list with text + image must sum text count + image overhead."""
        from server.engine_rebuild.token_counter import _IMAGE_PART_OVERHEAD, count_text
        text_value = "Mixed-content tool output text."
        messages = [
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": [
                    {"type": "text", "text": text_value},
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/png", "data": "..."
                    }},
                ]},
            ]},
        ]
        result = cs.compute_tool_result_tokens(
            messages=messages, provider=Provider.ANTHROPIC, model="claude-sonnet-4-6",
        )
        expected = count_text(text_value, "claude-sonnet-4-6") + _IMAGE_PART_OVERHEAD
        assert result == expected


# ---------------------------------------------------------------------------
# Test: E2 -- compute_stats extended with messages parameter
# ---------------------------------------------------------------------------
#
# Verifies that compute_stats(model, session_id, messages=None) backward-compats
# (returns 0 for new fields when messages=None) and populates thinking_tokens /
# tool_result_tokens when messages are provided.

class TestComputeStatsWithMessages:
    """ContextStatsStore.compute_stats extended with optional messages parameter."""

    def setup_method(self):
        self.store = cs.ContextStatsStore()
        self.store.record_turn(input_tokens=1000, output_tokens=500)

    def test_backward_compat_no_messages_returns_zeros(self):
        """compute_stats without messages must work exactly as E1 (thinking/tool_result = 0)."""
        stats = self.store.compute_stats(model="claude-sonnet-4-6", session_id="e2-bkcompat")
        assert stats.thinking_tokens == 0
        assert stats.tool_result_tokens == 0
        # E1-owned fields unaffected
        assert stats.input_tokens == 1000
        assert stats.output_tokens == 500

    def test_compute_stats_with_thinking_messages_populates_thinking_tokens(self):
        """compute_stats with Anthropic thinking messages must populate thinking_tokens > 0."""
        messages = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "Reasoning through this step by step."},
                {"type": "text", "text": "Answer here."},
            ]},
        ]
        stats = self.store.compute_stats(
            model="claude-sonnet-4-6",
            session_id="e2-thinking-wire",
            messages=messages,
        )
        assert stats.thinking_tokens > 0

    def test_compute_stats_with_tool_result_messages_populates_tool_result_tokens(self):
        """compute_stats with tool_result messages must populate tool_result_tokens > 0."""
        messages = [
            {"role": "user", "content": "Use the tool."},
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "bash",
                 "input": {"command": "pwd"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1",
                 "content": "/home/user/project"},
            ]},
        ]
        stats = self.store.compute_stats(
            model="claude-sonnet-4-6",
            session_id="e2-tool-result-wire",
            messages=messages,
        )
        assert stats.tool_result_tokens > 0

    def test_compute_stats_plain_messages_yields_zeros_for_new_fields(self):
        """Plain messages with no thinking or tool_result yield 0 for both new fields."""
        messages = [
            {"role": "user", "content": "Plain conversation."},
            {"role": "assistant", "content": "Plain response."},
        ]
        stats = self.store.compute_stats(
            model="claude-sonnet-4-6",
            session_id="e2-plain",
            messages=messages,
        )
        assert stats.thinking_tokens == 0
        assert stats.tool_result_tokens == 0

    def test_e1_fields_unaffected_when_messages_provided(self):
        """E1 fields (input/output/hard_limit/soft_limit/strategy/session_id_hash)
        must remain correct when messages parameter is supplied.

        Note: total_tokens is derived on demand (input + output); turn_count
        lives on the mutable Store -- both intentionally absent from the (j)
        contract on the frozen snapshot.
        """
        messages = [{"role": "user", "content": "Hello"}]
        stats = self.store.compute_stats(
            model="claude-sonnet-4-6",
            session_id="e2-e1-fields",
            messages=messages,
        )
        assert stats.input_tokens == 1000
        assert stats.output_tokens == 500
        assert stats.input_tokens + stats.output_tokens == 1500
        assert stats.hard_limit > 0
        assert stats.soft_limit > 0
        assert isinstance(stats.strategy, cs.ContextPressureStrategy)
        assert self.store.turn_count == 1
        assert len(stats.session_id_hash) == 64

    def test_contextstatss_has_thinking_tokens_field(self):
        """ContextStats dataclass must expose thinking_tokens field (E2 addition)."""
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        assert "thinking_tokens" in field_names

    def test_contextstatss_has_tool_result_tokens_field(self):
        """ContextStats dataclass must expose tool_result_tokens field (E2 addition)."""
        from dataclasses import fields
        field_names = {f.name for f in fields(cs.ContextStats)}
        assert "tool_result_tokens" in field_names
