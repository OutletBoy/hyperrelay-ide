"""
Tests for server/engine_rebuild/compact_service.py

Scope (Section 13 minimum-necessary rule): run only this file.
  py -m pytest tests/test_compact_service.py -v

P7 anti-coverage discipline:
  - Tests exercise RUNTIME BEHAVIOR, not implementation internals.
  - No source-string grep for "0.85" or any threshold literal.
  - No assertion that pins TOKEN_COMPACT_RATIO to a specific numeric value.
  - 200-message mock history includes image-bearing messages AND tool_use
    messages to exercise the post-zeta token_counter overhead path.
  - compact() tests use mocked provider calls (no live API per smoke-test
    policy; Lead Architect runs one-query-per-provider at tranche-end).
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import asdict
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from server.engine_rebuild.compact_service import (
    CompactionResult,
    CompactionState,
    _reset_compaction_states_for_tests,
    compact,
    get_compaction_state,
    should_compact,
)
from server.engine_rebuild.stream_events import CompactionEvent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_text_message(role: str = "user", text: str = "hello") -> dict[str, Any]:
    return {"role": role, "content": text}


def _make_image_message() -> dict[str, Any]:
    """Image-bearing message -- exercises post-zeta image-token overhead path."""
    return {
        "role": "user",
        "content": [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                },
            }
        ],
    }


def _make_tool_use_message() -> dict[str, Any]:
    """Tool-use message -- exercises post-zeta tool_use token overhead path."""
    return {
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "tool_abc123",
                "name": "bash",
                "input": {"command": "ls -la /tmp"},
            }
        ],
    }


def _make_tool_result_message() -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "tool_abc123",
                "content": "total 0\ndrwxr-xr-x 2 root root 40 Jan 1 00:00 .\n",
            }
        ],
    }


def _build_200_message_history() -> list[dict[str, Any]]:
    """Build a 200-message history with image and tool_use messages.

    Interleaves plain text, image-bearing, and tool_use messages to ensure
    the post-zeta token overhead constants (SB-2.7 680dfba) are exercised
    by any token counting that processes this history.
    """
    history: list[dict[str, Any]] = []
    for i in range(200):
        if i % 20 == 0:
            history.append(_make_image_message())
        elif i % 15 == 0:
            history.append(_make_tool_use_message())
            history.append(_make_tool_result_message())
        else:
            role = "user" if i % 2 == 0 else "assistant"
            history.append(_make_text_message(role=role, text=f"Turn {i} content."))
    return history[:200]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_state():
    """Ensure per-session state is clean before and after each test."""
    _reset_compaction_states_for_tests()
    yield
    _reset_compaction_states_for_tests()


# ---------------------------------------------------------------------------
# should_compact -- threshold behavior (P7: runtime behavior, no pinned value)
# ---------------------------------------------------------------------------

class TestShouldCompact:
    """Verify runtime threshold behavior without pinning the ratio constant."""

    def test_returns_true_when_token_pressure_is_high(self):
        """History at 90% of limit should trigger compaction."""
        limit = 100_000
        # 90% is above whatever the threshold is (we verify direction, not value)
        token_count = int(limit * 0.90)
        history = _build_200_message_history()
        result = should_compact(history, token_count, limit)
        assert result is True, (
            "should_compact must return True when token_count is well above threshold"
        )

    def test_returns_false_when_token_pressure_is_low(self):
        """History at 50% of limit should not trigger compaction."""
        limit = 100_000
        token_count = int(limit * 0.50)
        history = _build_200_message_history()
        result = should_compact(history, token_count, limit)
        assert result is False, (
            "should_compact must return False when token_count is well below threshold"
        )

    def test_returns_false_for_zero_limit(self):
        """Zero limit must not cause division errors or unexpected True returns."""
        result = should_compact([], 0, 0)
        assert result is False

    def test_returns_false_for_negative_limit(self):
        """Negative limit is treated as non-positive; must not raise."""
        result = should_compact([], 1000, -1)
        assert result is False

    def test_at_threshold_boundary(self):
        """Token count exactly at the threshold should trigger compaction."""
        from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
        limit = 200_000
        # Compute token_count exactly at the boundary using the live ratio.
        # We do NOT hardcode 0.85; we use the catalog constant so the test
        # tracks the authoritative value rather than an independent copy.
        at_threshold = int(limit * TOKEN_COMPACT_RATIO)
        history = _build_200_message_history()
        result = should_compact(history, at_threshold, limit)
        assert result is True, (
            "should_compact must return True at exactly the threshold token count"
        )

    def test_one_below_threshold_returns_false(self):
        """One token below the threshold should not trigger compaction."""
        from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
        limit = 200_000
        just_below = int(limit * TOKEN_COMPACT_RATIO) - 1
        history = _build_200_message_history()
        result = should_compact(history, just_below, limit)
        assert result is False, (
            "should_compact must return False one token below the threshold"
        )

    def test_with_image_heavy_history(self):
        """200-message history with image messages at 90% pressure triggers compaction."""
        limit = 200_000
        history = _build_200_message_history()
        token_count = int(limit * 0.90)
        assert should_compact(history, token_count, limit) is True

    def test_with_tool_heavy_history_below_threshold(self):
        """200-message history with tool_use at 50% pressure does not trigger."""
        limit = 200_000
        history = _build_200_message_history()
        token_count = int(limit * 0.50)
        assert should_compact(history, token_count, limit) is False


# ---------------------------------------------------------------------------
# CompactionState + per-session registry
# ---------------------------------------------------------------------------

class TestCompactionState:
    """Per-session state isolation and registry behavior."""

    def test_get_compaction_state_creates_fresh_state(self):
        state = get_compaction_state("session-alpha")
        assert isinstance(state, CompactionState)
        assert state.cooldown_active is False
        assert state.last_fired_ts is None

    def test_same_session_id_returns_same_instance(self):
        s1 = get_compaction_state("session-beta")
        s2 = get_compaction_state("session-beta")
        assert s1 is s2

    def test_different_session_ids_return_distinct_instances(self):
        """Two session IDs must produce independent state objects -- no cross-bleed."""
        state_a = get_compaction_state("session-gamma")
        state_b = get_compaction_state("session-delta")
        assert state_a is not state_b

    def test_mutating_one_session_does_not_affect_another(self):
        """Verifies no cross-session state contamination."""
        state_a = get_compaction_state("session-epsilon")
        state_b = get_compaction_state("session-zeta")

        state_a.cooldown_active = True
        state_a.last_fired_ts = 12345.0

        # state_b must be unaffected
        assert state_b.cooldown_active is False
        assert state_b.last_fired_ts is None

    def test_empty_session_id_raises_value_error(self):
        with pytest.raises(ValueError, match="session_id"):
            get_compaction_state("")

    def test_none_session_id_raises_value_error(self):
        with pytest.raises(ValueError, match="session_id"):
            get_compaction_state(None)  # type: ignore[arg-type]

    def test_reset_clears_all_sessions(self):
        get_compaction_state("session-eta")
        get_compaction_state("session-theta")
        _reset_compaction_states_for_tests()
        # After reset, fresh instances are created (different objects)
        new_eta = get_compaction_state("session-eta")
        assert new_eta.cooldown_active is False


# ---------------------------------------------------------------------------
# compact() -- async orchestrator with mocked provider calls
# ---------------------------------------------------------------------------

MOCK_SUMMARY = "Condensed session summary: decisions made, files changed, errors resolved."
MOCK_SESSION_ID = "test-session-iota"


def _expected_session_hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()


class TestCompactOrchestrator:
    """compact() behavior with mocked provider dispatch."""

    @pytest.mark.asyncio
    async def test_compact_returns_success_true_with_mock(self):
        """compact() with a working mock provider returns success=True."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        assert result.success is True

    @pytest.mark.asyncio
    async def test_compact_new_history_is_shorter_than_input(self):
        """compact() must produce a replacement history shorter than the input."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        assert len(result.new_history) < len(history)

    @pytest.mark.asyncio
    async def test_compact_tokens_saved_is_positive(self):
        """tokens_saved must be > 0 when compaction succeeds."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        assert result.tokens_saved > 0

    @pytest.mark.asyncio
    async def test_compact_stub_returns_success_false(self):
        """Before Task 2 replaces the stub, compact() returns success=False gracefully."""
        history = _build_200_message_history()
        # No patch -- build_compaction_prompt raises NotImplementedError (stub)
        result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)
        assert result.success is False
        # Original history must be preserved
        assert result.new_history == history

    @pytest.mark.asyncio
    async def test_compact_provider_error_returns_success_false(self):
        """Provider API failure must return success=False, not raise to caller."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                side_effect=RuntimeError("provider API timeout"),
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        assert result.success is False
        assert result.new_history == history

    @pytest.mark.asyncio
    async def test_compact_updates_cooldown_state_on_success(self):
        """After a successful pass, CompactionState.cooldown_active must be True."""
        history = _build_200_message_history()
        session_id = "session-kappa"

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            await compact(history, "claude-haiku-4-5", session_id)

        state = get_compaction_state(session_id)
        assert state.cooldown_active is True
        assert state.last_fired_ts is not None

    @pytest.mark.asyncio
    async def test_compact_does_not_set_cooldown_on_failure(self):
        """Provider failure must not set cooldown_active (no successful pass)."""
        history = _build_200_message_history()
        session_id = "session-lambda"

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                side_effect=RuntimeError("network error"),
            ),
        ):
            await compact(history, "claude-haiku-4-5", session_id)

        state = get_compaction_state(session_id)
        assert state.cooldown_active is False


# ---------------------------------------------------------------------------
# P9 PII discipline -- CompactionEvent payload must be numeric/enum only
# ---------------------------------------------------------------------------

class TestCompactionEventPIIDiscipline:
    """Verify CompactionEvent carries no user-content or summary_text."""

    @pytest.mark.asyncio
    async def test_compaction_event_payload_excludes_summary_text(self):
        """CompactionEvent must NOT include summary_text in any form."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        event: CompactionEvent = result._compaction_event  # type: ignore[attr-defined]
        # The event must be a CompactionEvent instance
        assert isinstance(event, CompactionEvent)
        # summary_text must NOT be a field on the event
        assert not hasattr(event, "summary_text"), (
            "CompactionEvent must not carry summary_text (P9 PII discipline)"
        )
        # Verify only the four PII-safe fields are present
        event_fields = {f.name for f in event.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        allowed_fields = {"tokens_saved", "success", "model_used", "session_id_hash"}
        assert event_fields == allowed_fields, (
            f"CompactionEvent has unexpected fields: {event_fields - allowed_fields}"
        )

    @pytest.mark.asyncio
    async def test_compaction_event_field_types_are_pii_safe(self):
        """All CompactionEvent fields must be numeric or enum (string identifier)."""
        history = _build_200_message_history()

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        event: CompactionEvent = result._compaction_event  # type: ignore[attr-defined]
        assert isinstance(event.tokens_saved, int)
        assert isinstance(event.success, bool)
        assert isinstance(event.model_used, str)
        assert isinstance(event.session_id_hash, str)

    @pytest.mark.asyncio
    async def test_session_id_hash_is_non_reversible_digest(self):
        """session_id_hash must be a non-reversible hex digest of the session_id."""
        history = _build_200_message_history()
        session_id = "session-mu-pii-test"

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", session_id)

        event: CompactionEvent = result._compaction_event  # type: ignore[attr-defined]
        expected_hash = _expected_session_hash(session_id)
        assert event.session_id_hash == expected_hash
        # Raw session_id must not appear in the hash
        assert session_id not in event.session_id_hash

    @pytest.mark.asyncio
    async def test_compaction_event_does_not_contain_history_content(self):
        """CompactionEvent must carry no history messages or user text."""
        history = [
            {"role": "user", "content": "SENSITIVE_USER_MESSAGE_MARKER"},
            {"role": "assistant", "content": "SENSITIVE_ASSISTANT_REPLY_MARKER"},
        ]

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value="Summary that mentions nothing sensitive",
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", MOCK_SESSION_ID)

        event: CompactionEvent = result._compaction_event  # type: ignore[attr-defined]
        event_str = str(event)
        assert "SENSITIVE_USER_MESSAGE_MARKER" not in event_str
        assert "SENSITIVE_ASSISTANT_REPLY_MARKER" not in event_str


# ---------------------------------------------------------------------------
# Provider parametrization -- dispatcher branching across 5 providers
# ---------------------------------------------------------------------------

PROVIDER_CASES = [
    ("claude-haiku-4-5",       "server.engine_rebuild.compact_service._call_anthropic"),
    ("gpt-4o-mini",            "server.engine_rebuild.compact_service._call_openai_compatible"),
    ("deepseek-v4-flash",      "server.engine_rebuild.compact_service._call_openai_compatible"),
    ("grok-3-mini",            "server.engine_rebuild.compact_service._call_openai_compatible"),
    ("gemini-2.5-flash",       "server.engine_rebuild.compact_service._call_google"),
]


@pytest.mark.parametrize("model,expected_patch_path", PROVIDER_CASES)
@pytest.mark.asyncio
async def test_compact_dispatches_to_correct_provider_path(
    model: str,
    expected_patch_path: str,
    reset_state: None,
) -> None:
    """Verify each provider's dispatch path is exercised (no live API)."""
    history = _build_200_message_history()
    session_id = f"session-provider-test-{model}"

    with (
        patch(
            "server.engine_rebuild.compact_service.build_compaction_prompt",
            return_value="MOCK PROMPT",
        ),
        patch(
            expected_patch_path,
            new_callable=AsyncMock,
            return_value=MOCK_SUMMARY,
        ) as mock_call,
    ):
        result = await compact(history, model, session_id)

    mock_call.assert_called_once()
    assert result.success is True


# ---------------------------------------------------------------------------
# CompactionEvent SSE serialization (sse_format integration)
# ---------------------------------------------------------------------------

class TestCompactionEventSSEFormat:
    """Verify CompactionEvent round-trips through the SSE formatter."""

    def test_compaction_event_is_serializable_via_sse_format(self):
        """format_sse_event must produce a valid compaction frame for CompactionEvent."""
        from server.engine_rebuild.sse_format import format_sse_event

        event = CompactionEvent(
            tokens_saved=1500,
            success=True,
            model_used="claude-haiku-4-5",
            session_id_hash="a" * 64,
        )
        frame = format_sse_event(event)
        assert frame.startswith("event: compaction\n")
        assert "tokens_saved" in frame
        assert "session_id_hash" in frame
        # P9: summary_text must not appear in the wire frame
        assert "summary_text" not in frame

    def test_compaction_event_wire_name_is_compaction(self):
        """WireEventCatalog must map CompactionEvent -> 'compaction'."""
        from server.engine_rebuild.sse_event_catalog import WireEventCatalog

        wire_name = WireEventCatalog.wire_name_for(CompactionEvent)
        assert wire_name == "compaction"

    def test_catalog_includes_the_phase_bcde_compaction_events(self):
        """CompactionEvent (B), MicrocompactionEvent (C), ContextStatsEvent (E),
        ContextAnalysisEvent (D1), and ContextSuggestionsEvent (D2) are each
        registered in the catalog's own typed map, and their wire names appear
        in the exported schema. The expected wire names are read from the
        catalog's own registry (ADR-072: a named enforcer, never a hand-typed
        literal) -- this test never asserts a hard total, since the catalog is
        free to grow as later phases add events."""
        from server.engine_rebuild.sse_event_catalog import WireEventCatalog
        from server.engine_rebuild.stream_events import (
            CompactionEvent,
            MicrocompactionEvent,
            ContextStatsEvent,
            ContextAnalysisEvent,
            ContextSuggestionsEvent,
        )

        typed_map = WireEventCatalog._typed_map()
        phase_events = [
            CompactionEvent,
            MicrocompactionEvent,
            ContextStatsEvent,
            ContextAnalysisEvent,
            ContextSuggestionsEvent,
        ]
        missing = [cls.__name__ for cls in phase_events if cls not in typed_map]
        assert not missing, (
            f"Not registered in WireEventCatalog._build_typed_map(): {missing}"
        )

        expected_names = {typed_map[cls].wire_name for cls in phase_events}
        schema = WireEventCatalog.json_schema()
        got_names = {e["name"] for e in schema["events"]}
        unaccounted = expected_names - got_names
        assert not unaccounted, (
            f"Registered in the typed map but missing from json_schema() export: {unaccounted}"
        )
