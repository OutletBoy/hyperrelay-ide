"""
Regression test -- SB-3.2: Gemini token double-count via missing UsageGate.

Verifies that when multiple Gemini streaming chunks all carry usage_metadata
(rolling totals), only ONE InputTokensUsed and ONE OutputTokensUsed event are
produced across all chunks for a single turn.

Before the fix: each chunk produced its own pair of events, causing the
turn-handler's += accumulator to multiply the real count by chunk count.
After the fix: a shared UsageGate blocks emission after the first hit.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.stream_events import InputTokensUsed, OutputTokensUsed


# ---------------------------------------------------------------------------
# Stub helpers
# ---------------------------------------------------------------------------

def _make_chunk(
    prompt_token_count: int | None,
    candidates_token_count: int | None,
) -> Any:
    """Return a minimal object shaped like a Gemini GenerateContentResponse
    for the fields that _extract_usage inspects."""
    meta = SimpleNamespace(
        prompt_token_count=prompt_token_count,
        candidates_token_count=candidates_token_count,
    )
    return SimpleNamespace(usage_metadata=meta)


def _make_empty_chunk() -> Any:
    """Chunk with usage_metadata=None (should always produce no events)."""
    return SimpleNamespace(usage_metadata=None)


# ---------------------------------------------------------------------------
# Import the function under test (post-fix signature requires gate arg)
# ---------------------------------------------------------------------------

from server.engine_rebuild.google_stream import _extract_usage  # noqa: E402


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestGeminiSingleChunk:
    """Baseline: a single chunk with usage_metadata emits exactly one pair."""

    def test_single_chunk_emits_one_input_event(self) -> None:
        gate = UsageGate()
        chunk = _make_chunk(prompt_token_count=100, candidates_token_count=50)
        events = _extract_usage(chunk, gate)
        input_events = [e for e in events if isinstance(e, InputTokensUsed)]
        assert len(input_events) == 1
        assert input_events[0].tokens == 100

    def test_single_chunk_emits_one_output_event(self) -> None:
        gate = UsageGate()
        chunk = _make_chunk(prompt_token_count=100, candidates_token_count=50)
        events = _extract_usage(chunk, gate)
        output_events = [e for e in events if isinstance(e, OutputTokensUsed)]
        assert len(output_events) == 1
        assert output_events[0].tokens == 50

    def test_chunk_with_none_meta_emits_nothing(self) -> None:
        gate = UsageGate()
        chunk = _make_empty_chunk()
        events = _extract_usage(chunk, gate)
        assert events == []


class TestGeminiMultiChunkGating:
    """Core regression: three identical chunks share a gate; exactly one
    InputTokensUsed and one OutputTokensUsed event survive across all three."""

    def _run_three_chunks(self) -> list[Any]:
        gate = UsageGate()
        chunks = [
            _make_chunk(prompt_token_count=100, candidates_token_count=50),
            _make_chunk(prompt_token_count=100, candidates_token_count=50),
            _make_chunk(prompt_token_count=100, candidates_token_count=50),
        ]
        all_events: list[Any] = []
        for chunk in chunks:
            all_events.extend(_extract_usage(chunk, gate))
        return all_events

    def test_exactly_one_input_tokens_used_event(self) -> None:
        events = self._run_three_chunks()
        input_events = [e for e in events if isinstance(e, InputTokensUsed)]
        assert len(input_events) == 1, (
            f"Expected 1 InputTokensUsed; got {len(input_events)}. "
            "SB-3.2 regression: gate not applied."
        )

    def test_exactly_one_output_tokens_used_event(self) -> None:
        events = self._run_three_chunks()
        output_events = [e for e in events if isinstance(e, OutputTokensUsed)]
        assert len(output_events) == 1, (
            f"Expected 1 OutputTokensUsed; got {len(output_events)}. "
            "SB-3.2 regression: gate not applied."
        )

    def test_input_token_count_is_correct(self) -> None:
        events = self._run_three_chunks()
        input_events = [e for e in events if isinstance(e, InputTokensUsed)]
        assert input_events[0].tokens == 100

    def test_output_token_count_is_correct(self) -> None:
        events = self._run_three_chunks()
        output_events = [e for e in events if isinstance(e, OutputTokensUsed)]
        assert output_events[0].tokens == 50


class TestGeminiMixedChunks:
    """Realistic stream: first chunk has no usage, middle chunks empty,
    last chunk carries the usage_metadata totals."""

    def test_late_usage_chunk_still_emits_correctly(self) -> None:
        gate = UsageGate()
        # Chunks 1-2: no usage_metadata at all
        chunk_no_meta = _make_empty_chunk()
        # Chunks 3: carries usage
        chunk_with_usage = _make_chunk(
            prompt_token_count=200,
            candidates_token_count=80,
        )

        all_events: list[Any] = []
        for chunk in [chunk_no_meta, chunk_no_meta, chunk_with_usage]:
            all_events.extend(_extract_usage(chunk, gate))

        input_events = [e for e in all_events if isinstance(e, InputTokensUsed)]
        output_events = [e for e in all_events if isinstance(e, OutputTokensUsed)]

        assert len(input_events) == 1
        assert input_events[0].tokens == 200
        assert len(output_events) == 1
        assert output_events[0].tokens == 80

    def test_zero_count_field_does_not_set_gate(self) -> None:
        """A chunk with count=0 must not consume the gate -- the first
        chunk with a non-zero count should still pass through."""
        gate = UsageGate()
        chunk_zero = _make_chunk(prompt_token_count=0, candidates_token_count=0)
        chunk_real = _make_chunk(prompt_token_count=150, candidates_token_count=60)

        all_events: list[Any] = []
        for chunk in [chunk_zero, chunk_real]:
            all_events.extend(_extract_usage(chunk, gate))

        input_events = [e for e in all_events if isinstance(e, InputTokensUsed)]
        output_events = [e for e in all_events if isinstance(e, OutputTokensUsed)]

        assert len(input_events) == 1
        assert input_events[0].tokens == 150
        assert len(output_events) == 1
        assert output_events[0].tokens == 60

    def test_each_turn_gets_fresh_gate(self) -> None:
        """A new UsageGate per turn means turn N+1 is not blocked by turn N."""
        def run_turn(prompt: int, output: int) -> list[Any]:
            gate = UsageGate()
            chunk = _make_chunk(
                prompt_token_count=prompt,
                candidates_token_count=output,
            )
            return _extract_usage(chunk, gate)

        turn1 = run_turn(100, 40)
        turn2 = run_turn(200, 80)

        assert len([e for e in turn1 if isinstance(e, InputTokensUsed)]) == 1
        assert len([e for e in turn2 if isinstance(e, InputTokensUsed)]) == 1
        assert [e for e in turn2 if isinstance(e, InputTokensUsed)][0].tokens == 200
