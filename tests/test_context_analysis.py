"""
Tests for server.engine_rebuild.context_analysis
=================================================
Covers the D1 ContextAnalysis surface:
  - usage_pct math
  - strategy threshold transitions
  - ContextStrategy enum value shape
  - ComponentEntry sorting
  - per-session state isolation
  - get_analysis_state edge cases
  - _reset_analysis_states_for_tests
  - five-provider history-shape parametrization (all canonical form)
  - ContextAnalysisEvent emission shape
  - SSE wire round-trip
  - cross-language schema parity

Run with:
  py -m pytest tests/test_context_analysis.py -v
"""

from __future__ import annotations

import hashlib
import json
import re

import pytest

from server.engine_rebuild.context_analysis import (
    ComponentEntry,
    ContextAnalysis,
    ContextAnalysisState,
    ContextStrategy,
    TOKEN_MICROCOMPACT_THRESHOLD,
    _reset_analysis_states_for_tests,
    analyze_context,
    build_context_analysis_event,
    get_analysis_state,
)
from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO, TOKEN_CRITICAL_RATIO
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import ContextAnalysisEvent


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_states():
    """Clear per-session analysis states before each test."""
    _reset_analysis_states_for_tests()
    yield
    _reset_analysis_states_for_tests()


def _make_text_message(role: str, text: str) -> dict:
    """Build a minimal Anthropic-shape message with string content."""
    return {"role": role, "content": text}


def _make_tool_result_message(tool_use_id: str, content: str) -> dict:
    """Build a tool_result content-part message in Anthropic canonical form."""
    return {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
        ],
    }


def _token_count_for_pct(model: str, target_pct: float) -> int:
    """Return a token count that achieves ~target_pct utilization for the model."""
    from server.engine_rebuild.catalog import get_context_window
    return int(get_context_window(model) * target_pct)


# ---------------------------------------------------------------------------
# 1. usage_pct math
# ---------------------------------------------------------------------------

def test_usage_pct_empty_history():
    """Empty history and no system blocks -> usage_pct is 0.0."""
    result = analyze_context([], None, "claude-sonnet-4-6")
    assert result.usage_pct == 0.0


def test_usage_pct_small_history():
    """A handful of short messages -> usage_pct is a small positive fraction."""
    history = [
        _make_text_message("user", "Hello, how are you?"),
        _make_text_message("assistant", "I am doing well, thank you."),
    ]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    assert 0.0 < result.usage_pct < 0.01, (
        f"Expected tiny usage_pct for short messages; got {result.usage_pct}"
    )


def test_usage_pct_clamped_at_one():
    """A history that exceeds the context window produces usage_pct == 1.0."""
    # Use 4 million chars: at 4 bytes/token that's ~1M tokens, which exceeds
    # claude-sonnet-4-6's 200K context window by 5x and every other supported
    # model window too.  The clamp at line 471 of context_analysis.py (min 1.0)
    # must fire regardless of which tokenizer is active.
    big_text = "x " * 2_000_000
    history = [_make_text_message("user", big_text)]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    assert result.usage_pct == 1.0, (
        f"Expected usage_pct clamped to 1.0 for oversized history; got {result.usage_pct}"
    )


def test_usage_pct_includes_system_blocks():
    """System blocks contribute to total_tokens and therefore usage_pct."""
    history = [_make_text_message("user", "hi")]
    system_blocks = [{"text": "You are a helpful assistant. " * 50}]
    with_system = analyze_context(history, system_blocks, "claude-sonnet-4-6")
    without_system = analyze_context(history, None, "claude-sonnet-4-6")
    assert with_system.usage_pct > without_system.usage_pct


def test_usage_pct_is_fraction_not_percentage():
    """usage_pct is a fraction (0.0-1.0), not a percentage (0-100)."""
    history = [_make_text_message("user", "Hello")]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    assert 0.0 <= result.usage_pct <= 1.0


# ---------------------------------------------------------------------------
# 2. Strategy threshold transitions
# ---------------------------------------------------------------------------

def test_strategy_none_below_microcompact():
    """usage_pct well below TOKEN_MICROCOMPACT_THRESHOLD -> NONE."""
    result = analyze_context([], None, "claude-sonnet-4-6")
    # Empty history has usage_pct == 0.0
    assert result.strategy == ContextStrategy.NONE
    assert result.recommendation == "no_action"


def test_strategy_microcompact_at_threshold():
    """usage_pct at exactly TOKEN_MICROCOMPACT_THRESHOLD -> MICROCOMPACT."""
    from server.engine_rebuild.catalog import get_context_window
    model = "claude-sonnet-4-6"
    cw = get_context_window(model)
    # Build a text whose token count lands right at 65% of the context window.
    # Heuristic: 4 bytes/token.  To produce target_tokens tokens we need
    # target_tokens * 4 characters.  "a " is 2 chars per repetition so we
    # need target_tokens * 2 repetitions to yield target_tokens * 4 chars.
    target_tokens = int(cw * TOKEN_MICROCOMPACT_THRESHOLD)
    text = "a " * max(1, target_tokens * 2)  # ~target_tokens tokens at 4 chars/token
    history = [_make_text_message("user", text)]
    result = analyze_context(history, None, model)
    # Allow ±1% tolerance for tokenizer variation
    assert result.usage_pct >= TOKEN_MICROCOMPACT_THRESHOLD - 0.01, (
        f"Expected usage_pct >= {TOKEN_MICROCOMPACT_THRESHOLD - 0.01}; got {result.usage_pct}"
    )
    # At or above 0.64 should be MICROCOMPACT (or higher if we overshoot to COMPACT)
    assert result.strategy in (ContextStrategy.MICROCOMPACT, ContextStrategy.COMPACT,
                               ContextStrategy.CRITICAL), (
        f"Expected MICROCOMPACT or higher; got {result.strategy}"
    )


def test_strategy_compact_above_compact_ratio():
    """usage_pct above TOKEN_COMPACT_RATIO -> COMPACT (if below CRITICAL)."""
    from server.engine_rebuild.context_analysis import _derive_strategy
    # Test the threshold logic directly on _derive_strategy
    assert _derive_strategy(TOKEN_COMPACT_RATIO) == ContextStrategy.COMPACT
    assert _derive_strategy(0.87) == ContextStrategy.COMPACT
    assert _derive_strategy(TOKEN_CRITICAL_RATIO - 0.001) == ContextStrategy.COMPACT


def test_strategy_critical_at_or_above_critical_ratio():
    """usage_pct at or above TOKEN_CRITICAL_RATIO -> CRITICAL."""
    from server.engine_rebuild.context_analysis import _derive_strategy
    assert _derive_strategy(TOKEN_CRITICAL_RATIO) == ContextStrategy.CRITICAL
    assert _derive_strategy(1.0) == ContextStrategy.CRITICAL
    assert _derive_strategy(0.99) == ContextStrategy.CRITICAL


def test_strategy_none_at_zero():
    """usage_pct == 0.0 -> NONE."""
    from server.engine_rebuild.context_analysis import _derive_strategy
    assert _derive_strategy(0.0) == ContextStrategy.NONE


def test_strategy_thresholds_order():
    """Threshold values are in the expected ascending order."""
    assert TOKEN_MICROCOMPACT_THRESHOLD < TOKEN_COMPACT_RATIO < TOKEN_CRITICAL_RATIO


# ---------------------------------------------------------------------------
# 3. ContextStrategy enum values
# ---------------------------------------------------------------------------

def test_strategy_enum_values_are_lowercase():
    """All ContextStrategy values are lowercase strings."""
    for member in ContextStrategy:
        assert member.value == member.value.lower(), (
            f"ContextStrategy.{member.name}.value must be lowercase; got {member.value!r}"
        )


def test_strategy_enum_values_json_serializable():
    """All ContextStrategy values serialize to JSON without error."""
    for member in ContextStrategy:
        serialized = json.dumps(member.value)
        assert isinstance(serialized, str)


def test_strategy_enum_has_four_members():
    """Exactly four strategy members: NONE, MICROCOMPACT, COMPACT, CRITICAL."""
    names = {m.name for m in ContextStrategy}
    assert names == {"NONE", "MICROCOMPACT", "COMPACT", "CRITICAL"}


# ---------------------------------------------------------------------------
# 4. ComponentEntry sorting
# ---------------------------------------------------------------------------

def test_largest_components_sorted_descending():
    """largest_components is sorted descending by tokens."""
    # Mix of message types: tool_result and text
    history = [
        _make_text_message("user", "short"),
        _make_tool_result_message("tid1", "long tool result " * 500),
    ]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    tokens = [e.tokens for e in result.largest_components]
    assert tokens == sorted(tokens, reverse=True), (
        f"largest_components not sorted descending; got {tokens}"
    )


def test_largest_components_at_most_five():
    """largest_components contains at most 5 entries."""
    # Create messages with many different content kinds
    history = [
        _make_text_message("user", "hello " * 10),
        _make_text_message("assistant", "response " * 10),
        _make_tool_result_message("t1", "result1 " * 50),
        _make_tool_result_message("t2", "result2 " * 50),
    ]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    assert len(result.largest_components) <= 5


def test_largest_components_percentage_sums_to_at_most_one():
    """Sum of component percentages <= 1.0 (with generous tolerance for overhead).

    _build_component_breakdown calls _count_part_tokens which adds _TOOL_PART_OVERHEAD
    (12 tokens) per tool_result / tool_use part.  count_messages (used for the
    total_tokens denominator) does not add this overhead, so the per-component
    token sum can exceed total_tokens by the number of tool-parts * 12.
    The tolerance here accommodates that known overhead discrepancy while still
    catching runaway percentage calculations (e.g. division by zero fallback).
    """
    history = [
        _make_text_message("user", "hello " * 100),
        _make_tool_result_message("t1", "tool content " * 100),
    ]
    result = analyze_context(history, None, "claude-sonnet-4-6")
    total_pct = sum(e.percentage for e in result.largest_components)
    assert total_pct <= 1.1, (
        f"Sum of component percentages greatly exceeds 1.0: {total_pct}"
    )


# ---------------------------------------------------------------------------
# 5. Per-session state isolation
# ---------------------------------------------------------------------------

def test_separate_sessions_get_separate_states():
    """Two distinct session_ids produce independent ContextAnalysisState instances."""
    state_a = get_analysis_state("session_aaa")
    state_b = get_analysis_state("session_bbb")
    assert state_a is not state_b


def test_same_session_returns_same_state():
    """Repeated calls with the same session_id return the same instance."""
    state_1 = get_analysis_state("session_xyz")
    state_2 = get_analysis_state("session_xyz")
    assert state_1 is state_2


def test_analyze_context_updates_session_cache():
    """analyze_context with session_id updates state.last_result and cache_valid."""
    session_id = "test_session_cache"
    history = [_make_text_message("user", "hello")]
    result = analyze_context(history, None, "claude-sonnet-4-6", session_id=session_id)
    state = get_analysis_state(session_id)
    assert state.last_result is result
    assert state.cache_valid is True


def test_analyze_context_without_session_id_does_not_touch_registry():
    """analyze_context with no session_id does not create registry entries."""
    analyze_context([], None, "claude-sonnet-4-6")
    # No session_id provided; registry should remain empty
    from server.engine_rebuild.context_analysis import _ANALYSIS_STATES
    assert len(_ANALYSIS_STATES) == 0


# ---------------------------------------------------------------------------
# 6. get_analysis_state edge cases
# ---------------------------------------------------------------------------

def test_get_analysis_state_empty_string_raises():
    """Empty string session_id raises ValueError."""
    with pytest.raises(ValueError, match="session_id"):
        get_analysis_state("")


def test_get_analysis_state_none_raises():
    """None session_id raises ValueError."""
    with pytest.raises(ValueError, match="session_id"):
        get_analysis_state(None)  # type: ignore[arg-type]


def test_get_analysis_state_initial_values():
    """Fresh state has last_result=None, cache_valid=False."""
    state = get_analysis_state("fresh_session")
    assert state.last_result is None
    assert state.cache_valid is False
    assert state.threshold_overrides is None


# ---------------------------------------------------------------------------
# 7. _reset_analysis_states_for_tests
# ---------------------------------------------------------------------------

def test_reset_clears_all_sessions():
    """_reset_analysis_states_for_tests clears the entire registry."""
    get_analysis_state("session_a")
    get_analysis_state("session_b")
    _reset_analysis_states_for_tests()
    from server.engine_rebuild.context_analysis import _ANALYSIS_STATES
    assert len(_ANALYSIS_STATES) == 0


# ---------------------------------------------------------------------------
# 8. Five-provider history-shape parametrization
# ---------------------------------------------------------------------------

# All five providers translate to the same Anthropic-canonical form before
# reaching analyze_context (P7 canonical-ledger coverage).  These samples
# represent what the canonical form looks like for typical interactions on
# each provider.

_ANTHROPIC_HISTORY = [
    {"role": "user", "content": "Count to five."},
    {"role": "assistant", "content": "1, 2, 3, 4, 5."},
]

_OPENAI_CANONICAL_HISTORY = [
    {"role": "user", "content": "Count to five."},
    {"role": "assistant", "content": "1, 2, 3, 4, 5."},
]

_DEEPSEEK_CANONICAL_HISTORY = [
    {"role": "user", "content": "Count to five."},
    {"role": "assistant", "content": "1, 2, 3, 4, 5."},
]

_XAI_CANONICAL_HISTORY = [
    {"role": "user", "content": "Count to five."},
    {"role": "assistant", "content": "1, 2, 3, 4, 5."},
]

_GOOGLE_CANONICAL_HISTORY = [
    {"role": "user", "content": "Count to five."},
    {"role": "assistant", "content": "1, 2, 3, 4, 5."},
]

_FIVE_PROVIDER_HISTORIES = [
    ("anthropic", _ANTHROPIC_HISTORY),
    ("openai_canonical", _OPENAI_CANONICAL_HISTORY),
    ("deepseek_canonical", _DEEPSEEK_CANONICAL_HISTORY),
    ("xai_canonical", _XAI_CANONICAL_HISTORY),
    ("google_canonical", _GOOGLE_CANONICAL_HISTORY),
]


@pytest.mark.parametrize("provider_name,history", _FIVE_PROVIDER_HISTORIES)
def test_analyze_context_consistent_across_providers(provider_name, history):
    """All five canonical history shapes produce a valid ContextAnalysis."""
    result = analyze_context(history, None, "claude-sonnet-4-6")
    assert isinstance(result, ContextAnalysis)
    assert 0.0 <= result.usage_pct <= 1.0
    assert isinstance(result.strategy, ContextStrategy)
    assert isinstance(result.recommendation, str)
    assert result.recommendation in (
        "no_action", "microcompact_advised", "compact_advised", "compact_critical"
    ), f"Unexpected recommendation for {provider_name}: {result.recommendation!r}"


# ---------------------------------------------------------------------------
# 9. ContextAnalysisEvent emission shape
# ---------------------------------------------------------------------------

def test_build_context_analysis_event_fields():
    """build_context_analysis_event produces an event with all 5 fields populated."""
    history = [_make_text_message("user", "hello")]
    analysis = analyze_context(history, None, "claude-sonnet-4-6")
    from server.engine_rebuild.catalog import get_context_window
    model = "claude-sonnet-4-6"
    cw = get_context_window(model)
    event = build_context_analysis_event(
        analysis=analysis,
        session_id="test_emit_session",
        total_tokens=42,
        context_window=cw,
    )
    assert isinstance(event, ContextAnalysisEvent)
    assert isinstance(event.usage_pct, float)
    assert isinstance(event.strategy, str)
    assert isinstance(event.total_tokens, int)
    assert isinstance(event.context_window, int)
    assert isinstance(event.session_id_hash, str)


def test_build_context_analysis_event_hash_is_64_chars():
    """session_id_hash is a 64-character lowercase hex string (SHA-256)."""
    history = [_make_text_message("user", "hi")]
    analysis = analyze_context(history, None, "claude-sonnet-4-6")
    event = build_context_analysis_event(
        analysis=analysis,
        session_id="hashed_session_id",
        total_tokens=10,
        context_window=200000,
    )
    assert len(event.session_id_hash) == 64
    assert re.match(r"^[0-9a-f]{64}$", event.session_id_hash), (
        f"session_id_hash must be lowercase hex; got {event.session_id_hash}"
    )


def test_build_context_analysis_event_hash_matches_sha256():
    """session_id_hash is the SHA-256 of the raw session_id."""
    session_id = "known_session_id_for_hash_test"
    expected = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    history = []
    analysis = analyze_context(history, None, "claude-sonnet-4-6")
    event = build_context_analysis_event(
        analysis=analysis,
        session_id=session_id,
        total_tokens=0,
        context_window=200000,
    )
    assert event.session_id_hash == expected


def test_build_context_analysis_event_strategy_is_string():
    """strategy field on the event is a string, not a ContextStrategy enum."""
    history = []
    analysis = analyze_context(history, None, "claude-sonnet-4-6")
    event = build_context_analysis_event(
        analysis=analysis,
        session_id="s",
        total_tokens=0,
        context_window=200000,
    )
    assert isinstance(event.strategy, str), (
        "ContextAnalysisEvent.strategy must be a string (enum .value); "
        f"got {type(event.strategy)}"
    )
    assert event.strategy in {"none", "microcompact", "compact", "critical"}


# ---------------------------------------------------------------------------
# 10. SSE wire round-trip
# ---------------------------------------------------------------------------

def test_sse_wire_round_trip():
    """format_sse_event produces a correctly-formatted SSE frame for ContextAnalysisEvent."""
    event = ContextAnalysisEvent(
        usage_pct=0.42,
        strategy="none",
        total_tokens=84000,
        context_window=200000,
        session_id_hash="a" * 64,
    )
    frame = format_sse_event(event)
    # SSE frame format: "event: <name>\ndata: <json>\n\n"
    assert frame.startswith("event: context_analysis\ndata: "), (
        f"Frame must start with 'event: context_analysis\\ndata: '; got {frame[:60]!r}"
    )
    assert frame.endswith("\n\n"), "SSE frame must end with double newline"
    # Parse the data payload
    data_json = frame.split("\ndata: ", 1)[1].rstrip("\n")
    data = json.loads(data_json)
    assert data["usage_pct"] == 0.42
    assert data["strategy"] == "none"
    assert data["total_tokens"] == 84000
    assert data["context_window"] == 200000
    assert data["session_id_hash"] == "a" * 64


# ---------------------------------------------------------------------------
# 11. Cross-language schema parity
# ---------------------------------------------------------------------------

def test_catalog_schema_includes_context_analysis():
    """WireEventCatalog.json_schema() must include 'context_analysis' with required fields."""
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    schema = WireEventCatalog.json_schema()
    event_names = {e["name"] for e in schema["events"]}
    assert "context_analysis" in event_names, (
        f"'context_analysis' missing from catalog schema; found: {sorted(event_names)}"
    )
    # Find the context_analysis entry and verify required fields
    ca_entry = next(e for e in schema["events"] if e["name"] == "context_analysis")
    required = set(ca_entry["payload_schema"].get("required", []))
    expected_required = {"usage_pct", "strategy", "total_tokens", "context_window", "session_id_hash"}
    assert required == expected_required, (
        f"context_analysis schema required fields mismatch; "
        f"expected {expected_required}, got {required}"
    )
