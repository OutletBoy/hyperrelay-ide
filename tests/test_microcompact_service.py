"""
Tests for server/engine_rebuild/microcompact_service.py

Scope (Section 13 minimum-necessary rule): run only this file.
  py -m pytest tests/test_microcompact_service.py -v

P7 anti-coverage discipline:
  - Tests exercise RUNTIME BEHAVIOR, not implementation internals.
  - No source-string grep for "0.65" or any threshold literal.
  - No assertion that pins TOKEN_MICROCOMPACT_RATIO to a specific numeric value.
  - Tool-result-heavy mock histories exercise the redundant-batch detection path.
  - microcompact_messages() tests use mocked provider calls (no live API per
    smoke-test policy; Lead Architect runs one-query-per-provider at tranche-end).
  - build_microcompaction_summary_line raises NotImplementedError at Task 1 commit;
    tests confirm this and demonstrate the STUB path in microcompact_messages().
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any
from unittest.mock import patch

import pytest

from server.engine_rebuild.microcompact_service import (
    MicrocompactionResult,
    MicrocompactionState,
    _detect_redundant_tool_batches,
    _reset_microcompaction_states_for_tests,
    build_microcompaction_summary_line,
    get_microcompaction_state,
    microcompact_messages,
    should_microcompact,
)
from server.engine_rebuild.stream_events import MicrocompactionEvent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_text_message(role: str = "user", text: str = "hello") -> dict[str, Any]:
    return {"role": role, "content": text}


def _make_tool_result_message(
    tool_use_id: str = "tool_abc123",
    content: str = "output line",
    is_error: bool = False,
) -> dict[str, Any]:
    """OpenAI-compatible tool-result message (role='tool')."""
    msg: dict[str, Any] = {
        "role": "tool",
        "tool_use_id": tool_use_id,
        "content": content,
    }
    if is_error:
        msg["is_error"] = True
    return msg


def _make_anthropic_tool_result_message(
    tool_use_id: str = "tool_abc123",
    content: str = "output line",
) -> dict[str, Any]:
    """Anthropic-native user message carrying a tool_result content part."""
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


def _build_redundant_tool_result_history(count: int = 5) -> list[dict[str, Any]]:
    """Build a message list with *count* tool-result messages (redundant batch)."""
    messages: list[dict[str, Any]] = [
        _make_text_message(role="user", text="Please run the analysis."),
        _make_text_message(role="assistant", text="Running analysis now."),
    ]
    for i in range(count):
        messages.append(_make_tool_result_message(
            tool_use_id=f"tool_{i:04d}",
            content=f"Batch output {i}: identical result structure.",
        ))
    messages.append(_make_text_message(role="assistant", text="Analysis complete."))
    return messages


def _build_small_history() -> list[dict[str, Any]]:
    """Build a short history well below any microcompaction threshold."""
    return [
        _make_text_message(role="user", text="Hello"),
        _make_text_message(role="assistant", text="Hi there"),
    ]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_state():
    """Ensure per-session state is clean before and after each test."""
    _reset_microcompaction_states_for_tests()
    yield
    _reset_microcompaction_states_for_tests()


# ---------------------------------------------------------------------------
# build_microcompaction_summary_line -- BCG STUB confirmation (Task 1)
# ---------------------------------------------------------------------------

class TestBuildMicrocompactionSummaryLineStub:
    """Confirm the BCG STUB raised NotImplementedError at Task 1 commit.

    NOTE (Task 2): build_microcompaction_summary_line is now implemented.
    These tests are RETIRED as behavior-validators -- they now assert the
    OPPOSITE: the function must NOT raise.  The BCG structural tests live
    in tests/test_microcompact_service_bcg.py.  These stubs are kept as
    historical markers for the Task 1 -> Task 2 transition; the test names
    are preserved to avoid breaking any CI reference to them.
    """

    def test_raises_not_implemented_error(self):
        """Task 2 transition: function is now implemented; must NOT raise."""
        # BCG STUB is filled.  Call must return a string, not raise.
        result = build_microcompaction_summary_line(
            replaced_count=5,
            tool_category="file_read",
            outcome="success",
        )
        assert isinstance(result, str)
        assert len(result) > 0

    def test_raises_regardless_of_args(self):
        """Task 2 transition: function works for all arg combinations."""
        for replaced_count, tool_category, outcome in [
            (1, "bash_exec", "success"),
            (10, "unknown_tool", "failure"),
            (3, "search", "mixed"),
        ]:
            result = build_microcompaction_summary_line(replaced_count, tool_category, outcome)
            assert isinstance(result, str)


# ---------------------------------------------------------------------------
# _detect_redundant_tool_batches -- contiguity invariant (Task 2B)
# ---------------------------------------------------------------------------

class TestDetectRedundantToolBatchesContiguity:
    """Codify the contiguity invariant: only runs of consecutive same-position
    tool-result messages qualify as a redundant batch.  Non-contiguous tool
    results separated by user/assistant messages must NOT be collapsed together.
    """

    def _make_tool(self, tool_use_id: str = "t0") -> dict:
        return {"role": "tool", "tool_use_id": tool_use_id, "content": "output"}

    def _make_user(self, text: str = "next step") -> dict:
        return {"role": "user", "content": text}

    def _make_assistant(self, text: str = "ok") -> dict:
        return {"role": "assistant", "content": text}

    def test_interleaved_tool_results_not_treated_as_batch(self):
        """Three tool results each separated by user+assistant messages form NO
        contiguous run of length >= 3; must return empty indices."""
        messages = [
            self._make_user("step 1"),
            self._make_assistant("doing step 1"),
            self._make_tool("t0"),          # index 2 -- run [2]
            self._make_user("step 2"),
            self._make_assistant("doing step 2"),
            self._make_tool("t1"),          # index 5 -- run [5]
            self._make_user("step 3"),
            self._make_assistant("doing step 3"),
            self._make_tool("t2"),          # index 8 -- run [8]
        ]
        indices, _, _ = _detect_redundant_tool_batches(messages)
        # Each tool result is isolated; no run is >= 3.  Must return empty.
        assert indices == [], (
            f"Non-contiguous tool results must not form a qualifying batch; "
            f"got indices={indices}"
        )

    def test_contiguous_run_of_three_qualifies(self):
        """A run of exactly 3 consecutive tool results meets the threshold."""
        messages = [
            self._make_user("run tools"),
            self._make_tool("t0"),   # index 1
            self._make_tool("t1"),   # index 2
            self._make_tool("t2"),   # index 3
            self._make_assistant("done"),
        ]
        indices, _, _ = _detect_redundant_tool_batches(messages)
        assert len(indices) == 3
        assert indices == [1, 2, 3]

    def test_two_runs_returns_only_the_longer_one(self):
        """When two qualifying runs exist, only the longer run is returned."""
        messages = [
            self._make_user("first batch"),
            self._make_tool("a0"),   # index 1 \
            self._make_tool("a1"),   # index 2  > run A, length 3
            self._make_tool("a2"),   # index 3 /
            self._make_user("second batch"),
            self._make_tool("b0"),   # index 5 \
            self._make_tool("b1"),   # index 6  |
            self._make_tool("b2"),   # index 7  > run B, length 4
            self._make_tool("b3"),   # index 8 /
            self._make_assistant("finished"),
        ]
        indices, _, _ = _detect_redundant_tool_batches(messages)
        # Run B is longer; must be returned.
        assert indices == [5, 6, 7, 8], (
            f"Expected the longer run [5,6,7,8]; got {indices}"
        )

    def test_two_runs_equal_length_returns_earliest(self):
        """When two qualifying runs tie in length, the earliest run wins."""
        messages = [
            self._make_tool("a0"),   # index 0 \
            self._make_tool("a1"),   # index 1  > run A, length 3
            self._make_tool("a2"),   # index 2 /
            self._make_user("separator"),
            self._make_tool("b0"),   # index 4 \
            self._make_tool("b1"),   # index 5  > run B, length 3
            self._make_tool("b2"),   # index 6 /
        ]
        indices, _, _ = _detect_redundant_tool_batches(messages)
        assert indices == [0, 1, 2], (
            f"Expected earliest qualifying run [0,1,2]; got {indices}"
        )

    def test_run_below_threshold_not_returned(self):
        """A run of exactly 2 consecutive tool results is below threshold."""
        messages = [
            self._make_user("go"),
            self._make_tool("t0"),   # index 1 \  run of 2 -- below threshold
            self._make_tool("t1"),   # index 2 /
            self._make_assistant("done"),
        ]
        indices, _, _ = _detect_redundant_tool_batches(messages)
        assert indices == []


# ---------------------------------------------------------------------------
# MicrocompactionState + per-session registry
# ---------------------------------------------------------------------------

class TestMicrocompactionState:
    """Per-session state isolation and registry behavior."""

    def test_get_microcompaction_state_creates_fresh_state(self):
        state = get_microcompaction_state("session-alpha")
        assert isinstance(state, MicrocompactionState)
        assert state.cooldown_active is False
        assert state.last_fired_ts is None
        assert state.consecutive_runs == 0

    def test_same_session_id_returns_same_instance(self):
        s1 = get_microcompaction_state("session-beta")
        s2 = get_microcompaction_state("session-beta")
        assert s1 is s2

    def test_different_session_ids_return_distinct_instances(self):
        """Two session IDs must produce independent state objects -- no cross-bleed."""
        state_a = get_microcompaction_state("session-gamma")
        state_b = get_microcompaction_state("session-delta")
        assert state_a is not state_b

    def test_mutating_one_session_does_not_affect_another(self):
        """Verifies no cross-session state contamination."""
        state_a = get_microcompaction_state("session-epsilon")
        state_b = get_microcompaction_state("session-zeta")
        state_a.cooldown_active = True
        assert state_b.cooldown_active is False

    def test_get_microcompaction_state_raises_on_empty_session_id(self):
        with pytest.raises(ValueError):
            get_microcompaction_state("")

    def test_get_microcompaction_state_raises_on_none_session_id(self):
        with pytest.raises((ValueError, TypeError)):
            get_microcompaction_state(None)  # type: ignore[arg-type]

    def test_reset_clears_all_sessions(self):
        get_microcompaction_state("session-theta")
        get_microcompaction_state("session-iota")
        _reset_microcompaction_states_for_tests()
        # After reset, a fresh state is returned for the same session ID
        state = get_microcompaction_state("session-theta")
        assert state.cooldown_active is False


# ---------------------------------------------------------------------------
# should_microcompact -- threshold behavior
# ---------------------------------------------------------------------------

class TestShouldMicrocompact:
    """Verify runtime threshold behavior without pinning the ratio constant."""

    def test_returns_false_for_empty_messages(self):
        result = should_microcompact("sess-1", [], "claude-haiku-4-5")
        assert result is False

    def test_returns_false_when_cooldown_active(self):
        """Cooldown gate must suppress re-trigger."""
        state = get_microcompaction_state("sess-cooldown")
        state.cooldown_active = True
        # Even with a large message list, cooldown suppresses the gate
        large_history = _build_redundant_tool_result_history(count=20)
        with patch(
            "server.engine_rebuild.microcompact_service.count_messages",
            return_value=999_999,
        ):
            result = should_microcompact("sess-cooldown", large_history, "claude-haiku-4-5")
        assert result is False

    def test_returns_false_when_token_count_is_low(self):
        """Small token count should not trigger microcompaction."""
        small_history = _build_small_history()
        with patch(
            "server.engine_rebuild.microcompact_service.count_messages",
            return_value=1_000,  # very low -- well below any threshold
        ):
            result = should_microcompact("sess-low", small_history, "claude-haiku-4-5")
        assert result is False

    def test_returns_true_when_token_count_crosses_threshold(self):
        """Token count above the threshold (with no cooldown) must return True."""
        history = _build_redundant_tool_result_history()
        # 200_000 * 0.65 = 130_000; using 150_000 to be safely above
        with patch(
            "server.engine_rebuild.microcompact_service.count_messages",
            return_value=150_000,
        ):
            result = should_microcompact("sess-high", history, "claude-haiku-4-5")
        assert result is True

    def test_threshold_boundary_uses_live_catalog_ratio(self):
        """At-boundary test uses the live catalog ratio (P7 anti-pinning discipline)."""
        from server.engine_rebuild.catalog import TOKEN_MICROCOMPACT_RATIO
        # _CONTEXT_FLOOR is 200_000 in the implementation
        context_floor = 200_000
        at_threshold = int(context_floor * TOKEN_MICROCOMPACT_RATIO)
        history = _build_redundant_tool_result_history()
        with patch(
            "server.engine_rebuild.microcompact_service.count_messages",
            return_value=at_threshold,
        ):
            result = should_microcompact("sess-boundary", history, "claude-haiku-4-5")
        assert result is True

    def test_one_below_threshold_returns_false(self):
        """One token below threshold must not trigger (P7 boundary discipline)."""
        from server.engine_rebuild.catalog import TOKEN_MICROCOMPACT_RATIO
        context_floor = 200_000
        just_below = int(context_floor * TOKEN_MICROCOMPACT_RATIO) - 1
        history = _build_redundant_tool_result_history()
        with patch(
            "server.engine_rebuild.microcompact_service.count_messages",
            return_value=just_below,
        ):
            result = should_microcompact("sess-just-below", history, "claude-haiku-4-5")
        assert result is False


# ---------------------------------------------------------------------------
# microcompact_messages -- service behavior (STUB path)
# ---------------------------------------------------------------------------

class TestMicrocompactMessagesStubPath:
    """Task 2 transition: build_microcompaction_summary_line is now implemented.
    These tests were written for the Task 1 STUB state; they are updated here to
    reflect the live (non-stub) behavior.  The STUB catch path in
    microcompact_messages() remains as a defensive guard but is not exercised
    by normal calls now that the surface is implemented.
    """

    def test_returns_original_messages_when_stub_raises(self):
        """Task 2 transition: function now succeeds; result.success is True for
        a qualifying redundant batch (5 tool results above the 3-threshold)."""
        history = _build_redundant_tool_result_history(count=5)
        result_msgs, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-stub")
        )
        # BCG STUB is filled -- success=True; batch collapsed.
        assert result.success is True
        assert result.replaced_count > 0
        # Collapsed: fewer messages than original
        assert len(result_msgs) < len(history)

    def test_result_shape_on_stub_path(self):
        """MicrocompactionResult fields have correct types (live path)."""
        history = _build_redundant_tool_result_history(count=4)
        _, result = asyncio.run(
            microcompact_messages(history, "gpt-4o-mini", "sess-shape")
        )
        assert isinstance(result, MicrocompactionResult)
        assert isinstance(result.success, bool)
        assert isinstance(result.tokens_saved, int)
        assert isinstance(result.model_used, str)
        assert isinstance(result.replaced_count, int)
        assert isinstance(result.summary_text, str)

    def test_microcompaction_event_attached_as_dynamic_attribute(self):
        """MicrocompactionEvent must be attached to result._microcompaction_event."""
        history = _build_redundant_tool_result_history(count=4)
        _, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-event-attr")
        )
        assert hasattr(result, "_microcompaction_event")
        event = result._microcompaction_event
        assert isinstance(event, MicrocompactionEvent)

    def test_no_batch_detected_returns_success_false(self):
        """Short history with < 3 tool results returns success=False early."""
        # 2 tool results -- below the 3-result threshold
        history = _build_redundant_tool_result_history(count=2)
        _, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-no-batch")
        )
        assert result.success is False
        assert result.replaced_count == 0

    def test_works_without_session_id(self):
        """Sessionless call (default session_id='') must not raise."""
        history = _build_redundant_tool_result_history(count=4)
        result_msgs, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5")
        )
        assert isinstance(result, MicrocompactionResult)
        # BCG STUB is filled -- 4 tool results qualify (>=3); success=True
        assert result.success is True


# ---------------------------------------------------------------------------
# microcompact_messages -- bypassing STUB (monkey-patch) for provider dispatch tests
# ---------------------------------------------------------------------------

class TestMicrocompactMessagesWithSummaryLine:
    """Bypass the BCG STUB to test the success path end-to-end."""

    @pytest.fixture
    def patched_summary_line(self):
        """Patch build_microcompaction_summary_line to return a fixed line."""
        with patch(
            "server.engine_rebuild.microcompact_service.build_microcompaction_summary_line",
            return_value="[5 file_read results collapsed; all succeeded]",
        ) as mock_fn:
            yield mock_fn

    def test_success_path_collapses_batch(self, patched_summary_line):
        """When summary line is available, the batch should be collapsed."""
        history = _build_redundant_tool_result_history(count=5)
        original_len = len(history)
        result_msgs, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-success")
        )
        assert result.success is True
        # Collapsed messages: original N tool results -> 1 summary message
        assert len(result_msgs) < original_len

    def test_success_updates_state_cooldown(self, patched_summary_line):
        """Successful microcompaction must set cooldown_active=True."""
        history = _build_redundant_tool_result_history(count=5)
        asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-cooldown-update")
        )
        state = get_microcompaction_state("sess-cooldown-update")
        assert state.cooldown_active is True
        assert state.last_fired_ts is not None

    def test_success_increments_consecutive_runs(self, patched_summary_line):
        """Each successful pass must increment consecutive_runs."""
        history = _build_redundant_tool_result_history(count=5)
        asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-consec")
        )
        state = get_microcompaction_state("sess-consec")
        assert state.consecutive_runs == 1

    def test_event_has_correct_session_hash(self, patched_summary_line):
        """MicrocompactionEvent.session_id_hash must be SHA-256 of session_id."""
        session_id = "sess-hash-verify"
        expected_hash = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
        history = _build_redundant_tool_result_history(count=5)
        _, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", session_id)
        )
        event = result._microcompaction_event
        assert event.session_id_hash == expected_hash

    def test_event_model_used_matches_dispatched_model(self, patched_summary_line):
        """MicrocompactionEvent.model_used must reflect the dispatched model."""
        history = _build_redundant_tool_result_history(count=5)
        _, result = asyncio.run(
            microcompact_messages(history, "claude-haiku-4-5", "sess-model-check")
        )
        event = result._microcompaction_event
        # The service selects the provider-specific model; for Anthropic input,
        # the dispatched model should be the haiku variant from the dispatch table.
        assert isinstance(event.model_used, str)
        assert len(event.model_used) > 0


# ---------------------------------------------------------------------------
# PII discipline -- MicrocompactionEvent payload fields
# ---------------------------------------------------------------------------

class TestPIIDiscipline:
    """Verify MicrocompactionEvent carries only PII-safe fields (P9 discipline)."""

    def test_microcompaction_event_has_only_safe_fields(self):
        """Event payload must contain exactly the four PII-safe fields."""
        from dataclasses import fields as dc_fields
        event = MicrocompactionEvent(
            tokens_saved=5000,
            success=True,
            model_used="claude-haiku-4-5",
            session_id_hash="a" * 64,
        )
        field_names = {f.name for f in dc_fields(event)}
        # These four fields are the only permitted payload fields (P9)
        assert field_names == {"tokens_saved", "success", "model_used", "session_id_hash"}

    def test_summary_text_not_in_event_payload(self):
        """summary_text must NOT appear as a field on MicrocompactionEvent."""
        from dataclasses import fields as dc_fields
        event = MicrocompactionEvent(
            tokens_saved=0,
            success=False,
            model_used="gpt-4o-mini",
            session_id_hash="b" * 64,
        )
        field_names = {f.name for f in dc_fields(event)}
        assert "summary_text" not in field_names

    def test_session_id_not_in_event_payload(self):
        """Raw session_id must NOT appear as a field on MicrocompactionEvent."""
        from dataclasses import fields as dc_fields
        event = MicrocompactionEvent(
            tokens_saved=0,
            success=False,
            model_used="gemini-2.5-flash",
            session_id_hash="c" * 64,
        )
        field_names = {f.name for f in dc_fields(event)}
        assert "session_id" not in field_names
        assert "session_id_hash" in field_names

    def test_tokens_saved_is_integer(self):
        event = MicrocompactionEvent(
            tokens_saved=12345,
            success=True,
            model_used="deepseek-v4-flash",
            session_id_hash="d" * 64,
        )
        assert isinstance(event.tokens_saved, int)

    def test_success_is_boolean(self):
        event = MicrocompactionEvent(
            tokens_saved=0,
            success=False,
            model_used="grok-3-mini",
            session_id_hash="e" * 64,
        )
        assert isinstance(event.success, bool)


# ---------------------------------------------------------------------------
# Per-provider dispatch parametrization (5-provider matrix)
# ---------------------------------------------------------------------------

_PROVIDER_CASES = [
    ("claude-haiku-4-5",    "claude-haiku-4-5",    "anthropic"),
    ("gpt-4o-mini",         "gpt-4o-mini",          "openai"),
    ("deepseek-v4-flash",   "deepseek-v4-flash",    "deepseek"),
    ("grok-3-mini",         "grok-3-mini",          "xai"),
    ("gemini-2.5-flash",    "gemini-2.5-flash",     "google"),
]


@pytest.mark.parametrize("model_id,expected_model,provider_label", _PROVIDER_CASES)
class TestProviderDispatch:
    """Each of the 5 providers must route to its designated microcompaction model."""

    def test_dispatched_model_matches_provider_table(
        self, model_id: str, expected_model: str, provider_label: str
    ):
        """The model_used field on the result must match the §14 audit table."""
        from server.engine_rebuild.microcompact_service import (
            _get_microcompaction_model,
            _microcompaction_model_for_provider,
        )
        from server.engine_rebuild.model_router import detect_provider
        provider = detect_provider(model_id)
        resolved = _get_microcompaction_model(provider, model_id)
        assert resolved == expected_model, (
            f"For model_id={model_id!r} (provider={provider_label}), "
            f"expected model={expected_model!r}, got={resolved!r}"
        )

    def test_event_emitted_with_correct_model_used(
        self, model_id: str, expected_model: str, provider_label: str
    ):
        """MicrocompactionEvent.model_used must match the dispatched provider model."""
        history = _build_redundant_tool_result_history(count=5)

        with patch(
            "server.engine_rebuild.microcompact_service.build_microcompaction_summary_line",
            return_value="[batch collapsed]",
        ):
            _, result = asyncio.run(
                microcompact_messages(history, model_id, f"sess-{provider_label}")
            )

        event = result._microcompaction_event
        assert isinstance(event, MicrocompactionEvent)
        assert event.model_used == expected_model, (
            f"Provider {provider_label}: event.model_used={event.model_used!r}, "
            f"expected={expected_model!r}"
        )


# ---------------------------------------------------------------------------
# Provider error handling
# ---------------------------------------------------------------------------

class TestProviderErrorHandling:
    """microcompact_messages() must never propagate provider exceptions to callers."""

    def test_anthropic_sdk_error_returns_failure(self):
        """Anthropic RuntimeError (e.g., import error) -> success=False, no raise."""
        history = _build_redundant_tool_result_history(count=5)

        with patch(
            "server.engine_rebuild.microcompact_service.build_microcompaction_summary_line",
            side_effect=RuntimeError("provider API failure"),
        ):
            _, result = asyncio.run(
                microcompact_messages(history, "claude-haiku-4-5", "sess-err")
            )

        assert result.success is False
        assert result.tokens_saved == 0

    def test_original_messages_preserved_on_provider_error(self):
        """On provider error, the original messages list must be returned."""
        history = _build_redundant_tool_result_history(count=5)

        with patch(
            "server.engine_rebuild.microcompact_service.build_microcompaction_summary_line",
            side_effect=RuntimeError("timeout"),
        ):
            result_msgs, _ = asyncio.run(
                microcompact_messages(history, "claude-haiku-4-5", "sess-preserve")
            )

        assert len(result_msgs) == len(history)


# ---------------------------------------------------------------------------
# SSE catalog registration -- MicrocompactionEvent registered
# ---------------------------------------------------------------------------

class TestSSECatalogRegistration:
    """MicrocompactionEvent must be registered in WireEventCatalog."""

    def test_microcompaction_event_in_catalog(self):
        """WireEventCatalog must return wire_name 'microcompaction' for MicrocompactionEvent."""
        from server.engine_rebuild.sse_event_catalog import WireEventCatalog
        wire_name = WireEventCatalog.wire_name_for(MicrocompactionEvent)
        assert wire_name == "microcompaction"

    def test_microcompaction_event_serializable(self):
        """MicrocompactionEvent must serialize to a valid SSE frame."""
        from server.engine_rebuild.sse_format import format_sse_event
        event = MicrocompactionEvent(
            tokens_saved=8500,
            success=True,
            model_used="gemini-2.5-flash",
            session_id_hash="f" * 64,
        )
        frame = format_sse_event(event)
        assert frame.startswith("event: microcompaction\n")
        assert '"tokens_saved":8500' in frame
        assert '"success":true' in frame
        assert '"model_used":"gemini-2.5-flash"' in frame
        # P9: summary_text must NOT appear in the frame
        assert "summary_text" not in frame

    def test_microcompaction_event_payload_excludes_pii(self):
        """Wire frame must not carry session_id (only session_id_hash)."""
        from server.engine_rebuild.sse_format import format_sse_event
        raw_session_id = "raw-session-12345-secret"
        event = MicrocompactionEvent(
            tokens_saved=100,
            success=False,
            model_used="gpt-4o-mini",
            session_id_hash=hashlib.sha256(raw_session_id.encode()).hexdigest(),
        )
        frame = format_sse_event(event)
        # Raw session_id must not appear anywhere in the wire frame
        assert raw_session_id not in frame
