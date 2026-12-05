"""
Tests for server.engine_rebuild.context_suggestions (Sprint 4 Phase D D2).

Coverage:
  - Each of the 5 threshold conditions in isolation (parametrized).
  - Combined-threshold scenarios (multiple thresholds firing simultaneously).
  - Sort order (warnings first; savings_tokens descending within severity).
  - Empty history -> empty suggestion list.
  - ContextSuggestion enum value shape (severity / kind constraints).
  - numeric_context value types are all int.
  - ContextSuggestionsEvent emission shape (build_context_suggestions_event).
  - SSE wire round-trip (format_sse_event produces a parseable frame).
  - P4 Tier-3 grep-gate verification (LA P4 ratified 2026-04-28).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from server.engine_rebuild.context_suggestions import (
    SEVERITY_INFO,
    SEVERITY_WARNING,
    SUGGESTION_KIND_AUTO_COMPACT_DISABLED,
    SUGGESTION_KIND_CONTEXT_CAPACITY,
    SUGGESTION_KIND_FILE_READ_GROUP,
    SUGGESTION_KIND_MEMORY_INJECTION,
    SUGGESTION_KIND_SINGLE_TOOL_RESULT,
    ContextData,
    ContextSuggestionConfig,
    build_context_suggestions_event,
    generate_context_suggestions,
)
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import ContextSuggestion, ContextSuggestionsEvent


# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------

def _make_tool_result_msg(content: str, tool_use_id: str = "tu1") -> dict[str, Any]:
    """Return an Anthropic-shape user message containing a tool_result block."""
    return {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": content,
            }
        ],
    }


def _make_tool_use_msg(name: str, tool_use_id: str = "tu1") -> dict[str, Any]:
    """Return an Anthropic-shape assistant message containing a tool_use block."""
    return {
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "tool_use_id": tool_use_id,
                "name": name,
                "input": {},
            }
        ],
    }


def _make_text_msg(text: str, role: str = "user") -> dict[str, Any]:
    return {"role": role, "content": text}


def _make_system_memory_msg(text: str) -> dict[str, Any]:
    """Return a system-role message simulating a memory injection."""
    return {"role": "system", "content": text}


def _large_text(tokens_approx: int) -> str:
    """Generate a string that approximates the given token count (4 chars ~ 1 token)."""
    return "x " * (tokens_approx * 2)


# ---------------------------------------------------------------------------
# 1. Empty history
# ---------------------------------------------------------------------------

def test_empty_history_returns_empty_list():
    data = ContextData(history=[], total_tokens=0, context_window=100_000)
    result = generate_context_suggestions(data)
    assert result == []


def test_zero_context_window_returns_empty_list():
    data = ContextData(
        history=[_make_text_msg("hello")],
        total_tokens=100,
        context_window=0,
    )
    result = generate_context_suggestions(data)
    assert result == []


# ---------------------------------------------------------------------------
# 2. single_tool_result threshold
# ---------------------------------------------------------------------------

class TestSingleToolResultThreshold:
    """The single_tool_result suggestion fires when a tool result is oversized."""

    def _data_with_tool_result(
        self,
        content_size_chars: int,
        total_tokens: int,
        context_window: int = 200_000,
        **cfg_kwargs,
    ) -> ContextData:
        content = "a" * content_size_chars
        history = [
            _make_tool_use_msg("bash", "tu1"),
            _make_tool_result_msg(content, "tu1"),
        ]
        cfg = ContextSuggestionConfig(**cfg_kwargs)
        return ContextData(
            history=history,
            total_tokens=total_tokens,
            context_window=context_window,
            config=cfg,
        )

    def test_fires_on_absolute_token_floor(self):
        """Fires when tool_result tokens >= single_tool_result_tokens."""
        # ~10000 tokens via the absolute floor (not percentage-based)
        data = self._data_with_tool_result(
            content_size_chars=40_000,      # ~10k tokens (4 chars/token approx)
            total_tokens=200_000,           # 10k / 200k = 5% < 15% pct threshold
            single_tool_result_pct=0.15,    # pct threshold won't fire at 5%
            single_tool_result_tokens=5_000,  # absolute floor; 10k > 5k -> fires
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_SINGLE_TOOL_RESULT in kinds

    def test_fires_on_percentage_threshold(self):
        """Fires when tool_result tokens / total_tokens >= single_tool_result_pct."""
        # 4000 chars -> ~500 tokens (verified via count_text); total = 3000 tokens;
        # pct = 500/3000 ~ 16.7% > 15%; absolute floor = 10000 (won't fire at 500 tokens)
        data = self._data_with_tool_result(
            content_size_chars=4_000,
            total_tokens=3_000,
            context_window=200_000,
            single_tool_result_pct=0.15,
            single_tool_result_tokens=10_000,  # absolute floor won't fire (500 < 10k)
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_SINGLE_TOOL_RESULT in kinds

    def test_does_not_fire_below_both_thresholds(self):
        """Does not fire when the tool result is within budget."""
        data = self._data_with_tool_result(
            content_size_chars=400,     # ~100 tokens
            total_tokens=10_000,        # 100 / 10000 = 1% < 15%
            single_tool_result_pct=0.15,
            single_tool_result_tokens=10_000,  # 100 < 10000 absolute
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_SINGLE_TOOL_RESULT not in kinds

    def test_suggestion_is_warning_severity(self):
        """single_tool_result suggestions carry severity=warning."""
        data = self._data_with_tool_result(
            content_size_chars=40_000,
            total_tokens=200_000,
            single_tool_result_tokens=1_000,
        )
        result = generate_context_suggestions(data)
        matches = [s for s in result if s.kind == SUGGESTION_KIND_SINGLE_TOOL_RESULT]
        assert matches, "Expected at least one single_tool_result suggestion"
        assert all(s.severity == SEVERITY_WARNING for s in matches)

    def test_numeric_context_keys_are_int(self):
        """numeric_context values must be int."""
        data = self._data_with_tool_result(
            content_size_chars=40_000,
            total_tokens=200_000,
            single_tool_result_tokens=1_000,
        )
        result = generate_context_suggestions(data)
        for s in result:
            if s.kind == SUGGESTION_KIND_SINGLE_TOOL_RESULT:
                for k, v in s.numeric_context.items():
                    assert isinstance(v, int), f"numeric_context[{k!r}] must be int, got {type(v)}"


# ---------------------------------------------------------------------------
# 3. file_read_group threshold
# ---------------------------------------------------------------------------

class TestFileReadGroupThreshold:
    """The file_read_group suggestion fires when cumulative file reads are oversized."""

    def _data_with_file_reads(
        self,
        n_reads: int,
        chars_each: int,
        total_tokens: int,
        context_window: int = 200_000,
        **cfg_kwargs,
    ) -> ContextData:
        history: list[dict[str, Any]] = []
        for i in range(n_reads):
            uid = f"fr{i}"
            history.append(_make_tool_use_msg("read", uid))
            history.append(_make_tool_result_msg("r" * chars_each, uid))
        cfg = ContextSuggestionConfig(**cfg_kwargs)
        return ContextData(
            history=history,
            total_tokens=total_tokens,
            context_window=context_window,
            config=cfg,
        )

    def test_fires_when_group_exceeds_pct(self):
        """Fires when accumulated file-read tokens / total_tokens >= file_read_group_pct."""
        # 5 reads x 2000 chars each ~ 5 x 500 tokens = 2500 tokens;
        # total = 10000; pct = 25% > 5%
        data = self._data_with_file_reads(
            n_reads=5, chars_each=2_000, total_tokens=10_000,
            file_read_group_pct=0.05,
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_FILE_READ_GROUP in kinds

    def test_does_not_fire_below_pct(self):
        """Does not fire when file-read group is within budget."""
        # 1 read x 200 chars ~ 50 tokens; total = 100000; pct = 0.05% < 5%
        data = self._data_with_file_reads(
            n_reads=1, chars_each=200, total_tokens=100_000,
            file_read_group_pct=0.05,
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_FILE_READ_GROUP not in kinds

    def test_suggestion_is_info_severity(self):
        """file_read_group suggestions carry severity=info."""
        data = self._data_with_file_reads(
            n_reads=5, chars_each=2_000, total_tokens=10_000,
            file_read_group_pct=0.05,
        )
        result = generate_context_suggestions(data)
        matches = [s for s in result if s.kind == SUGGESTION_KIND_FILE_READ_GROUP]
        assert matches, "Expected at least one file_read_group suggestion"
        assert all(s.severity == SEVERITY_INFO for s in matches)


# ---------------------------------------------------------------------------
# 4. memory_injection threshold
# ---------------------------------------------------------------------------

class TestMemoryInjectionThreshold:
    """The memory_injection suggestion fires when memory blocks are oversized."""

    def _data_with_memory(
        self,
        memory_chars: int,
        total_tokens: int,
        context_window: int = 200_000,
        **cfg_kwargs,
    ) -> ContextData:
        history = [_make_system_memory_msg("m" * memory_chars)]
        cfg = ContextSuggestionConfig(**cfg_kwargs)
        return ContextData(
            history=history,
            total_tokens=total_tokens,
            context_window=context_window,
            config=cfg,
        )

    def test_fires_on_absolute_token_floor(self):
        """Fires when memory tokens >= memory_injection_tokens."""
        # 20000 chars ~ 5000 tokens; total = 200000; pct = 2.5% < 5%
        # absolute floor = 2000; 5000 > 2000 -> fires
        data = self._data_with_memory(
            memory_chars=20_000, total_tokens=200_000,
            memory_injection_pct=0.05,
            memory_injection_tokens=2_000,
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_MEMORY_INJECTION in kinds

    def test_fires_on_percentage_threshold(self):
        """Fires when memory tokens / total_tokens >= memory_injection_pct."""
        # 4000 chars ~ 1000 tokens; total = 10000; pct = 10% > 5%
        data = self._data_with_memory(
            memory_chars=4_000, total_tokens=10_000,
            memory_injection_pct=0.05,
            memory_injection_tokens=100_000,  # absolute floor won't fire
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_MEMORY_INJECTION in kinds

    def test_does_not_fire_below_both_thresholds(self):
        """Does not fire when memory is within both floors."""
        data = self._data_with_memory(
            memory_chars=400, total_tokens=100_000,
            memory_injection_pct=0.05,
            memory_injection_tokens=10_000,
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_MEMORY_INJECTION not in kinds

    def test_suggestion_is_info_severity(self):
        """memory_injection suggestions carry severity=info."""
        data = self._data_with_memory(
            memory_chars=4_000, total_tokens=10_000,
            memory_injection_pct=0.05,
            memory_injection_tokens=100_000,
        )
        result = generate_context_suggestions(data)
        matches = [s for s in result if s.kind == SUGGESTION_KIND_MEMORY_INJECTION]
        assert matches, "Expected at least one memory_injection suggestion"
        assert all(s.severity == SEVERITY_INFO for s in matches)


# ---------------------------------------------------------------------------
# 5. context_capacity threshold
# ---------------------------------------------------------------------------

class TestContextCapacityThreshold:
    """The context_capacity suggestion fires when utilization is high."""

    def test_fires_when_usage_exceeds_pct(self):
        """Fires when total_tokens / context_window >= context_capacity_pct."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(context_capacity_pct=0.80),
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_CONTEXT_CAPACITY in kinds

    def test_does_not_fire_below_pct(self):
        """Does not fire when utilization is below the capacity threshold."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=50_000,
            context_window=100_000,
            config=ContextSuggestionConfig(context_capacity_pct=0.80),
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_CONTEXT_CAPACITY not in kinds

    def test_suggestion_is_warning_severity(self):
        """context_capacity suggestions carry severity=warning."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(context_capacity_pct=0.80),
        )
        result = generate_context_suggestions(data)
        matches = [s for s in result if s.kind == SUGGESTION_KIND_CONTEXT_CAPACITY]
        assert matches, "Expected at least one context_capacity suggestion"
        assert all(s.severity == SEVERITY_WARNING for s in matches)

    def test_savings_tokens_is_none(self):
        """context_capacity savings_tokens should be None (not applicable)."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(context_capacity_pct=0.80),
        )
        result = generate_context_suggestions(data)
        for s in result:
            if s.kind == SUGGESTION_KIND_CONTEXT_CAPACITY:
                assert s.savings_tokens is None


# ---------------------------------------------------------------------------
# 6. auto_compact_disabled threshold
# ---------------------------------------------------------------------------

class TestAutoCompactDisabledThreshold:
    """The auto_compact_disabled suggestion fires when compaction is off and usage is high."""

    def test_fires_when_disabled_and_usage_high(self):
        """Fires when auto_compact_enabled=False AND usage >= context_capacity_pct."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                auto_compact_enabled=False,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_AUTO_COMPACT_DISABLED in kinds

    def test_does_not_fire_when_enabled(self):
        """Does not fire when auto_compact_enabled=True, even with high usage."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                auto_compact_enabled=True,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_AUTO_COMPACT_DISABLED not in kinds

    def test_does_not_fire_when_disabled_but_usage_low(self):
        """Does not fire when compaction is disabled but usage is below the threshold."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=50_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                auto_compact_enabled=False,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        kinds = [s.kind for s in result]
        assert SUGGESTION_KIND_AUTO_COMPACT_DISABLED not in kinds

    def test_suggestion_is_warning_severity(self):
        """auto_compact_disabled suggestions carry severity=warning."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                auto_compact_enabled=False,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        matches = [s for s in result if s.kind == SUGGESTION_KIND_AUTO_COMPACT_DISABLED]
        assert matches, "Expected at least one auto_compact_disabled suggestion"
        assert all(s.severity == SEVERITY_WARNING for s in matches)


# ---------------------------------------------------------------------------
# 7. Combined-threshold scenarios
# ---------------------------------------------------------------------------

class TestCombinedThresholds:
    """Multiple thresholds may fire simultaneously."""

    def test_capacity_and_auto_compact_fire_together(self):
        """Both context_capacity and auto_compact_disabled fire when conditions met."""
        data = ContextData(
            history=[_make_text_msg("hello")],
            total_tokens=85_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                auto_compact_enabled=False,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        kinds = {s.kind for s in result}
        assert SUGGESTION_KIND_CONTEXT_CAPACITY in kinds
        assert SUGGESTION_KIND_AUTO_COMPACT_DISABLED in kinds

    def test_all_suggestions_have_valid_fields(self):
        """Every returned suggestion satisfies the basic field contracts."""
        data = ContextData(
            history=[
                _make_tool_use_msg("bash", "tu1"),
                _make_tool_result_msg("x" * 40_000, "tu1"),
            ],
            total_tokens=5_000,
            context_window=100_000,
            config=ContextSuggestionConfig(
                single_tool_result_tokens=100,
                single_tool_result_pct=0.01,
            ),
        )
        result = generate_context_suggestions(data)
        assert len(result) >= 1
        for s in result:
            assert s.severity in (SEVERITY_INFO, SEVERITY_WARNING)
            assert isinstance(s.kind, str) and len(s.kind) > 0
            assert s.savings_tokens is None or isinstance(s.savings_tokens, int)
            assert isinstance(s.numeric_context, dict)


# ---------------------------------------------------------------------------
# 8. Sort order
# ---------------------------------------------------------------------------

class TestSortOrder:
    """Suggestions must be sorted warnings-first, then savings_tokens descending."""

    def test_warnings_before_info(self):
        """All warning-severity items precede all info-severity items."""
        # context_capacity (warning) + file_read_group (info) both fire
        history: list[dict[str, Any]] = []
        for i in range(5):
            uid = f"fr{i}"
            history.append(_make_tool_use_msg("read", uid))
            history.append(_make_tool_result_msg("r" * 2_000, uid))

        data = ContextData(
            history=history,
            total_tokens=10_000,
            context_window=11_000,  # 10000/11000 ~ 91% > 80%
            config=ContextSuggestionConfig(
                file_read_group_pct=0.05,
                context_capacity_pct=0.80,
            ),
        )
        result = generate_context_suggestions(data)
        if len(result) < 2:
            pytest.skip("Need at least 2 suggestions to test sort order")

        saw_info = False
        for s in result:
            if s.severity == SEVERITY_INFO:
                saw_info = True
            elif s.severity == SEVERITY_WARNING:
                assert not saw_info, (
                    f"warning suggestion appeared after an info suggestion in sort order"
                )

    def test_within_same_severity_higher_savings_first(self):
        """Within the same severity band, higher savings_tokens comes first."""
        # Produce two info suggestions with different savings by manipulating
        # the suggestion list directly via build_context_suggestions_event.
        s1 = ContextSuggestion(
            severity=SEVERITY_INFO,
            kind=SUGGESTION_KIND_FILE_READ_GROUP,
            savings_tokens=5_000,
            numeric_context={"group_tokens": 5_000, "group_count": 3, "threshold_pct_bp": 500},
        )
        s2 = ContextSuggestion(
            severity=SEVERITY_INFO,
            kind=SUGGESTION_KIND_MEMORY_INJECTION,
            savings_tokens=1_000,
            numeric_context={"actual_tokens": 1_000, "threshold_tokens": 500, "threshold_pct_bp": 500},
        )
        # Sort them in worst-order first, then verify generate produces correct order
        # We can't inject directly; just verify that a scenario that fires both
        # produces them in savings-descending order.
        # Shortcut: verify using a fresh ContextData that exercises both.
        data = ContextData(
            history=[
                _make_tool_use_msg("read", "fr0"),
                _make_tool_result_msg("r" * 20_000, "fr0"),   # ~ 5000 tokens, file_read
                _make_system_memory_msg("m" * 4_000),          # ~ 1000 tokens, memory
            ],
            total_tokens=10_000,
            context_window=200_000,
            config=ContextSuggestionConfig(
                file_read_group_pct=0.05,
                memory_injection_pct=0.05,
                memory_injection_tokens=500,
            ),
        )
        result = generate_context_suggestions(data)
        info_results = [s for s in result if s.severity == SEVERITY_INFO]
        if len(info_results) >= 2:
            for i in range(len(info_results) - 1):
                a = info_results[i].savings_tokens or 0
                b = info_results[i + 1].savings_tokens or 0
                assert a >= b, (
                    f"Info suggestion at position {i} has savings {a} "
                    f"< position {i+1} savings {b} -- sort order violated"
                )


# ---------------------------------------------------------------------------
# 9. ContextSuggestionsEvent emission shape
# ---------------------------------------------------------------------------

class TestContextSuggestionsEventShape:
    """build_context_suggestions_event wraps suggestions correctly."""

    def test_session_id_hash_is_64_hex_chars(self):
        """session_id_hash must be a 64-character SHA-256 hex string."""
        event = build_context_suggestions_event([], "test-session-123")
        assert isinstance(event.session_id_hash, str)
        assert len(event.session_id_hash) == 64
        assert all(c in "0123456789abcdef" for c in event.session_id_hash)

    def test_event_carries_suggestions_list(self):
        """Suggestions list is correctly embedded in the event."""
        s = ContextSuggestion(
            severity=SEVERITY_WARNING,
            kind=SUGGESTION_KIND_CONTEXT_CAPACITY,
            savings_tokens=None,
            numeric_context={"actual_tokens": 85_000, "context_window": 100_000,
                             "threshold_tokens": 80_000, "usage_pct_bp": 8_500},
        )
        event = build_context_suggestions_event([s], "sess-abc")
        assert len(event.suggestions) == 1
        assert event.suggestions[0] is s

    def test_empty_suggestions_list_is_valid(self):
        """Empty suggestions list is a valid event."""
        event = build_context_suggestions_event([], "sess-empty")
        assert event.suggestions == []
        assert isinstance(event, ContextSuggestionsEvent)

    def test_different_sessions_produce_different_hashes(self):
        """Distinct session IDs produce distinct session_id_hash values."""
        e1 = build_context_suggestions_event([], "session-A")
        e2 = build_context_suggestions_event([], "session-B")
        assert e1.session_id_hash != e2.session_id_hash


# ---------------------------------------------------------------------------
# 10. SSE wire round-trip
# ---------------------------------------------------------------------------

class TestSSEWireRoundTrip:
    """format_sse_event produces a parseable frame for ContextSuggestionsEvent."""

    def test_wire_frame_parses_correctly(self):
        """SSE frame has the correct event name and a parseable JSON payload."""
        s = ContextSuggestion(
            severity=SEVERITY_WARNING,
            kind=SUGGESTION_KIND_CONTEXT_CAPACITY,
            savings_tokens=None,
            numeric_context={"actual_tokens": 85_000, "context_window": 100_000,
                             "threshold_tokens": 80_000, "usage_pct_bp": 8_500},
        )
        event = build_context_suggestions_event([s], "round-trip-session")
        frame = format_sse_event(event)

        lines = frame.strip().split("\n")
        event_line = next(l for l in lines if l.startswith("event:"))
        data_line = next(l for l in lines if l.startswith("data:"))

        assert event_line.strip() == "event: context_suggestions"
        payload = json.loads(data_line[len("data:"):].strip())
        assert "suggestions" in payload
        assert "session_id_hash" in payload
        assert len(payload["suggestions"]) == 1
        first = payload["suggestions"][0]
        assert first["severity"] == SEVERITY_WARNING
        assert first["kind"] == SUGGESTION_KIND_CONTEXT_CAPACITY
        assert first["savings_tokens"] is None
        assert isinstance(first["numeric_context"], dict)

    def test_numeric_context_values_in_wire_payload_are_int(self):
        """numeric_context values in the serialized payload are integers."""
        s = ContextSuggestion(
            severity=SEVERITY_INFO,
            kind=SUGGESTION_KIND_FILE_READ_GROUP,
            savings_tokens=3_000,
            numeric_context={"group_tokens": 3_000, "group_count": 2, "threshold_pct_bp": 500},
        )
        event = build_context_suggestions_event([s], "int-check-session")
        frame = format_sse_event(event)
        data_line = next(l for l in frame.split("\n") if l.startswith("data:"))
        payload = json.loads(data_line[len("data:"):].strip())
        nc = payload["suggestions"][0]["numeric_context"]
        for k, v in nc.items():
            assert isinstance(v, int), f"numeric_context[{k!r}] in wire payload is {type(v)}, expected int"


# ---------------------------------------------------------------------------
# 11. P4 Tier-3 grep-gate -- LA P4 ratified 2026-04-28 (MANDATORY)
# ---------------------------------------------------------------------------

def test_p4_tier3_hard_contract_no_free_form_english():
    """Asserts ContextSuggestion fields are strictly numeric/enum-only.

    LA P4 ratified 2026-04-28 (Phase D plan §5):
      - severity: enum literal in {"info", "warning"}
      - kind: enum literal in the 5-element valid-kinds set
      - savings_tokens: None or non-negative int
      - numeric_context: dict[str, int] (int values only; enum-style string keys)
    NO free-form English in any field; rendering uses kind as i18n key.

    This test drives each of the 5 suggestion kinds via dedicated scenarios and
    verifies that every emitted suggestion across all kind paths satisfies the
    Tier-3 hard contract. All 5 kinds must be exercised.
    """
    valid_severities = {"info", "warning"}
    valid_kinds = {
        SUGGESTION_KIND_SINGLE_TOOL_RESULT,
        SUGGESTION_KIND_FILE_READ_GROUP,
        SUGGESTION_KIND_MEMORY_INJECTION,
        SUGGESTION_KIND_CONTEXT_CAPACITY,
        SUGGESTION_KIND_AUTO_COMPACT_DISABLED,
    }

    # Scenario 1: single_tool_result -- large bash result
    scenario_tool_result = ContextData(
        history=[
            _make_tool_use_msg("bash", "bash1"),
            _make_tool_result_msg("x" * 40_000, "bash1"),
        ],
        total_tokens=5_000,
        context_window=200_000,
        config=ContextSuggestionConfig(
            single_tool_result_tokens=100,
            single_tool_result_pct=0.01,
        ),
    )

    # Scenario 2: file_read_group -- multiple read results
    file_history: list[dict[str, Any]] = []
    for i in range(5):
        uid = f"fr{i}"
        file_history.append(_make_tool_use_msg("read", uid))
        file_history.append(_make_tool_result_msg("r" * 2_000, uid))
    scenario_file_read = ContextData(
        history=file_history,
        total_tokens=10_000,
        context_window=200_000,
        config=ContextSuggestionConfig(file_read_group_pct=0.05),
    )

    # Scenario 3: memory_injection -- system memory message
    scenario_memory = ContextData(
        history=[_make_system_memory_msg("m" * 20_000)],
        total_tokens=10_000,
        context_window=200_000,
        config=ContextSuggestionConfig(
            memory_injection_pct=0.05,
            memory_injection_tokens=200,
        ),
    )

    # Scenario 4: context_capacity -- high utilization
    scenario_capacity = ContextData(
        history=[_make_text_msg("hello")],
        total_tokens=85_000,
        context_window=100_000,
        config=ContextSuggestionConfig(context_capacity_pct=0.80),
    )

    # Scenario 5: auto_compact_disabled -- compaction off + high usage
    scenario_disabled = ContextData(
        history=[_make_text_msg("hello")],
        total_tokens=85_000,
        context_window=100_000,
        config=ContextSuggestionConfig(
            auto_compact_enabled=False,
            context_capacity_pct=0.80,
        ),
    )

    all_suggestions: list[ContextSuggestion] = []
    for scenario in [
        scenario_tool_result,
        scenario_file_read,
        scenario_memory,
        scenario_capacity,
        scenario_disabled,
    ]:
        all_suggestions.extend(generate_context_suggestions(scenario))

    assert len(all_suggestions) > 0, "test scenarios must produce >=1 suggestion"

    for s in all_suggestions:
        assert s.severity in valid_severities, (
            f"severity must be one of {valid_severities}; got {s.severity!r}"
        )
        assert s.kind in valid_kinds, (
            f"kind must be one of {valid_kinds}; got {s.kind!r}"
        )
        assert s.savings_tokens is None or (
            isinstance(s.savings_tokens, int) and s.savings_tokens >= 0
        ), (
            f"savings_tokens must be None or non-negative int; got {s.savings_tokens!r}"
        )
        assert isinstance(s.numeric_context, dict), (
            f"numeric_context must be dict; got {type(s.numeric_context)}"
        )
        for k, v in s.numeric_context.items():
            assert isinstance(k, str) and (k.replace("_", "").isalnum()), (
                f"numeric_context key must be an enum-style identifier; got {k!r}"
            )
            assert isinstance(v, int), (
                f"numeric_context[{k!r}] must be int; got {type(v)}"
            )

    # Ensure all 5 kinds are exercised across scenarios
    observed_kinds = {s.kind for s in all_suggestions}
    missing = valid_kinds - observed_kinds
    assert not missing, (
        f"test scenarios did not exercise all 5 suggestion kinds; missing: {missing}"
    )
