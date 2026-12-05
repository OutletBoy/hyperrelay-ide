"""
SB-3.7 (omega+mu) regression -- retry-stream dedup + token-accounting idempotency.

Locks two related defects that share a retry-restart root cause:

  Defect omega (Cluster 9/15 V2):
    The retry wrapper in api_client.py restarts the full provider stream
    from the beginning on transient failure.  Both the pre-failure prefix
    and the replay emit ToolUseBlock events into the same collected_tools
    ledger in agent_runner.py (line ~86) without deduplication.  Without
    the guard, either the Anthropic API rejects the next request with HTTP
    400 ("duplicate tool_use_id") or the same logical tool is dispatched
    twice, corrupting session state.

  Defect mu (Cluster 5 V2 H2):
    Under retry, the token-usage += accumulators in turn_handler.py
    (stream_turn) see the usage events from BOTH the partial first attempt
    and the full replay, doubling the reported count.  UsageGate only gates
    duplicates within a single bridge call -- it resets to fresh state on
    retry because each bridge invocation instantiates its own gate.

Fix surface:
  - agent_runner.py: _seen_tool_ids set guards collected_tools append.
  - turn_handler.py: input_tokens / output_tokens use last-wins assignment.

Test architecture:
  Tests mock ``run_agent_loop`` at the agent_runner import site (same
  pattern as test_agent_runner_dispatcher_exception.py).  No live network,
  no real provider clients.  Parametrized across all five provider
  identifiers because the retry path is provider-agnostic.
"""

from __future__ import annotations

import asyncio
import dataclasses
import sys
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from server.engine_rebuild import agent_runner as _agent_runner_module
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    OutputTokensUsed,
    TextDelta,
    ToolUseBlock,
    TurnComplete,
    TurnError,
    TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry, ToolResultBlock
from server.engine_rebuild.turn_handler import TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    """Minimal stand-in for AgentLoopConfig (messages only)."""
    messages: tuple[dict, ...] = ()


def _make_terminal_complete() -> TurnComplete:
    return TurnComplete(
        result=TurnResult(
            response_text="",
            thinking_text="",
            tool_calls=(),
            input_tokens=0,
            output_tokens=0,
            stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        )
    )


def _make_tool_turn_complete() -> TurnComplete:
    return TurnComplete(
        result=TurnResult(
            response_text="",
            thinking_text="",
            tool_calls=(),
            input_tokens=0,
            output_tokens=0,
            stop_reason="tool_use",
            workload_kind=WorkloadKind.INTERACTIVE,
        )
    )


def _make_ctx() -> ToolContext:
    return ToolContext(
        session_id="sb-3.7-retry-dedup",
        agent_id="test-agent",
        working_dir=str(_PROJECT_ROOT),
        staging_area=None,
    )


def _noop_dispatcher(tool_use: ToolUseBlock, _ctx: ToolContext):
    async def _inner():
        return (
            ToolResultBlock(
                tool_use_id=tool_use.tool_use_id,
                content="ok",
                is_error=False,
            ),
            DispatchLogEntry(
                tool_name=tool_use.name,
                duration_ms=0.1,
                is_error=False,
                content_size=2,
                error_reason=None,
            ),
        )
    return _inner()


def _patch_agent_loop(events_per_call: list[list[Any]]):
    """Patch run_agent_loop to yield scripted events per call."""
    call_idx = {"i": 0}

    async def _fake_run_agent_loop(_config) -> AsyncGenerator[Any, None]:
        idx = min(call_idx["i"], len(events_per_call) - 1)
        call_idx["i"] += 1
        for ev in events_per_call[idx]:
            yield ev

    return mock.patch.object(
        _agent_runner_module, "run_agent_loop", _fake_run_agent_loop,
    )


async def _drain(gen: AsyncGenerator) -> list[Any]:
    out: list[Any] = []
    async for ev in gen:
        out.append(ev)
    return out


# ---------------------------------------------------------------------------
# Provider parametrization (omega + mu cover all 5 provider paths)
# ---------------------------------------------------------------------------

_PROVIDER_LABELS = ["anthropic", "openai", "gemini", "deepseek", "xai"]


# ---------------------------------------------------------------------------
# Test 1: Identical-ID replay -- dedup by tool_use_id
# ---------------------------------------------------------------------------

class IdenticalIDReplayDedupTests(unittest.TestCase):
    """Omega defect: same tool_use_id emitted twice (pre-failure prefix +
    full replay).  collected_tools must contain the ID exactly once."""

    def _run_provider_scenario(self, provider_label: str) -> None:
        tu_id = f"tool-{provider_label}-identical-replay"
        tu = ToolUseBlock(
            tool_use_id=tu_id,
            name="probe",
            input={"provider": provider_label},
        )
        # Simulate retry: inner loop yields the same ToolUseBlock twice
        # (pre-failure prefix replay + full attempt).
        scripted_events = [
            [tu, tu, _make_tool_turn_complete()],
            [_make_terminal_complete()],
        ]
        dispatched_ids: list[str] = []

        async def _tracking_dispatcher(tool_use, _ctx, *, approved_ids=None):
            dispatched_ids.append(tool_use.tool_use_id)
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="ok",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=0.1,
                    is_error=False,
                    content_size=2,
                    error_reason=None,
                ),
            )

        async def _go():
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(), _make_ctx(), _tracking_dispatcher,
                ))

        asyncio.run(_go())
        self.assertEqual(
            dispatched_ids.count(tu_id), 1,
            msg=(
                f"[{provider_label}] expected tool_use_id={tu_id!r} "
                f"dispatched exactly once; got {dispatched_ids!r}"
            ),
        )

    def test_identical_id_replay_anthropic(self):
        self._run_provider_scenario("anthropic")

    def test_identical_id_replay_openai(self):
        self._run_provider_scenario("openai")

    def test_identical_id_replay_gemini(self):
        self._run_provider_scenario("gemini")

    def test_identical_id_replay_deepseek(self):
        self._run_provider_scenario("deepseek")

    def test_identical_id_replay_xai(self):
        self._run_provider_scenario("xai")


# ---------------------------------------------------------------------------
# Test 2: Differing-ID replay -- dedup is by ID not by index
# ---------------------------------------------------------------------------

class DifferingIDReplayDedupTests(unittest.TestCase):
    """If the provider regenerates tool_use_ids on retry, each unique ID
    must appear in collected_tools exactly once.  Two different IDs ->
    two dispatches; duplicate ID -> one dispatch."""

    def _run_scenario(self, provider_label: str) -> None:
        id_a = f"retry-a-{provider_label}"
        id_b = f"retry-b-{provider_label}"
        tu_a = ToolUseBlock(tool_use_id=id_a, name="first", input={})
        tu_b = ToolUseBlock(tool_use_id=id_b, name="second", input={})
        # Inner loop first yields id_a (pre-failure), then on "retry"
        # the provider regenerated the id and yields id_b.  Both are
        # unique; both must be dispatched exactly once.
        scripted_events = [
            [tu_a, tu_b, _make_tool_turn_complete()],
            [_make_terminal_complete()],
        ]
        dispatched: list[str] = []

        async def _tracker(tool_use, _ctx, *, approved_ids=None):
            dispatched.append(tool_use.tool_use_id)
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="ok",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=0.1,
                    is_error=False,
                    content_size=2,
                    error_reason=None,
                ),
            )

        async def _go():
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(), _make_ctx(), _tracker,
                ))

        asyncio.run(_go())
        self.assertIn(id_a, dispatched, msg=f"[{provider_label}] id_a not dispatched")
        self.assertIn(id_b, dispatched, msg=f"[{provider_label}] id_b not dispatched")
        self.assertEqual(
            dispatched.count(id_a), 1,
            msg=f"[{provider_label}] id_a dispatched more than once: {dispatched!r}",
        )
        self.assertEqual(
            dispatched.count(id_b), 1,
            msg=f"[{provider_label}] id_b dispatched more than once: {dispatched!r}",
        )

    def test_differing_id_replay_anthropic(self):
        self._run_scenario("anthropic")

    def test_differing_id_replay_openai(self):
        self._run_scenario("openai")

    def test_differing_id_replay_gemini(self):
        self._run_scenario("gemini")

    def test_differing_id_replay_deepseek(self):
        self._run_scenario("deepseek")

    def test_differing_id_replay_xai(self):
        self._run_scenario("xai")


# ---------------------------------------------------------------------------
# Test 3: Multi-chunk stream with mid-stream retry failure simulation
# ---------------------------------------------------------------------------

class MultiChunkStreamRetryTests(unittest.TestCase):
    """Simulate a realistic scenario: several events emitted before the
    transient failure, then a full-restart replay.  The tool must be
    dispatched exactly once regardless of how many prefix events arrived
    before the failure point."""

    def test_prefix_events_plus_replay_single_dispatch(self) -> None:
        """Multiple non-tool events followed by a tool_use, then the same
        sequence replayed on retry.  Dedup ensures one dispatch."""
        tu = ToolUseBlock(tool_use_id="prefix-retry-tu", name="action", input={})
        # Stream: text delta, tool_use, turn_complete (replayed by retry)
        stream_sequence = [
            TextDelta(text="Hello "),
            TextDelta(text="world"),
            tu,
            _make_tool_turn_complete(),
        ]
        # After dispatch, the second iteration finishes cleanly
        scripted_events = [
            stream_sequence + stream_sequence,  # entire sequence repeated by retry
            [_make_terminal_complete()],
        ]
        dispatch_count = {"n": 0}

        async def _counter(tool_use, _ctx, *, approved_ids=None):
            dispatch_count["n"] += 1
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="counted",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=0.1,
                    is_error=False,
                    content_size=7,
                    error_reason=None,
                ),
            )

        async def _go():
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(), _make_ctx(), _counter,
                ))

        asyncio.run(_go())
        self.assertEqual(
            dispatch_count["n"], 1,
            msg=f"expected single dispatch; tool was invoked {dispatch_count['n']} times",
        )


# ---------------------------------------------------------------------------
# Test 4: Token accounting under retry (mu sub-defect)
# ---------------------------------------------------------------------------

class TokenAccountingRetryTests(unittest.TestCase):
    """Mu defect: input_tokens and output_tokens accumulators in stream_turn
    must NOT double-count when a retry replays the usage events.

    This test exercises stream_turn directly (rather than going through the
    full agent_runner stack) to isolate the turn_handler token-accounting
    behavior under a simulated retry scenario where the stream_fn emits
    usage events twice in a single invocation.
    """

    def _run_double_emit_scenario(self, provider_label: str) -> None:
        """Verify last-wins semantics: when usage events appear twice in the
        stream (simulating retry-induced duplication), the final TurnResult
        must carry the value from the LAST emission, not 2x the first."""
        expected_input = 100
        expected_output = 50

        async def _double_emit_stream_fn(_ctx) -> AsyncGenerator[Any, None]:
            # First emission (pre-failure prefix from attempt 1)
            yield InputTokensUsed(tokens=expected_input)
            yield OutputTokensUsed(tokens=expected_output)
            # Second emission (full replay from attempt 2 -- same values)
            yield InputTokensUsed(tokens=expected_input)
            yield OutputTokensUsed(tokens=expected_output)

        turn_ctx = TurnContext(
            messages=(),
            system_blocks=(),
            enabled_tools=(),
            model_config=mock.MagicMock(provider=mock.MagicMock(value=provider_label)),
            thinking_spec=mock.MagicMock(),
            workload_kind=WorkloadKind.INTERACTIVE,
        )

        async def _go() -> TurnResult | None:
            last_result = None
            async for event in stream_turn(turn_ctx, _double_emit_stream_fn):
                if isinstance(event, TurnComplete):
                    last_result = event.result
            return last_result

        result = asyncio.run(_go())
        self.assertIsNotNone(result, "stream_turn must yield TurnComplete")
        self.assertEqual(
            result.input_tokens,
            expected_input,
            msg=(
                f"[{provider_label}] input_tokens double-counted: "
                f"expected {expected_input}, got {result.input_tokens}"
            ),
        )
        self.assertEqual(
            result.output_tokens,
            expected_output,
            msg=(
                f"[{provider_label}] output_tokens double-counted: "
                f"expected {expected_output}, got {result.output_tokens}"
            ),
        )

    def test_token_no_double_count_anthropic(self):
        self._run_double_emit_scenario("anthropic")

    def test_token_no_double_count_openai(self):
        self._run_double_emit_scenario("openai")

    def test_token_no_double_count_gemini(self):
        self._run_double_emit_scenario("gemini")

    def test_token_no_double_count_deepseek(self):
        self._run_double_emit_scenario("deepseek")

    def test_token_no_double_count_xai(self):
        self._run_double_emit_scenario("xai")

    def test_token_differing_retry_values_last_wins(self) -> None:
        """If the retried stream reports a different token count (provider
        regenerated the value), the last-seen value must win -- not the
        sum of both."""
        first_count = 80
        retry_count = 95  # provider reports a slightly different total on retry

        async def _differing_emit_stream_fn(_ctx) -> AsyncGenerator[Any, None]:
            yield InputTokensUsed(tokens=first_count)
            # Simulate retry prefix -- retried stream emits different count
            yield InputTokensUsed(tokens=retry_count)

        turn_ctx = TurnContext(
            messages=(),
            system_blocks=(),
            enabled_tools=(),
            model_config=mock.MagicMock(provider=mock.MagicMock(value="anthropic")),
            thinking_spec=mock.MagicMock(),
            workload_kind=WorkloadKind.INTERACTIVE,
        )

        async def _go() -> TurnResult | None:
            last_result = None
            async for event in stream_turn(turn_ctx, _differing_emit_stream_fn):
                if isinstance(event, TurnComplete):
                    last_result = event.result
            return last_result

        result = asyncio.run(_go())
        self.assertIsNotNone(result)
        self.assertEqual(
            result.input_tokens,
            retry_count,
            msg=(
                f"last-wins must return {retry_count}; "
                f"got {result.input_tokens} (sum would be {first_count + retry_count})"
            ),
        )


# ---------------------------------------------------------------------------
# Test 5: No false dedup -- distinct tools in same turn all dispatched
# ---------------------------------------------------------------------------

class NoFalseDedupTests(unittest.TestCase):
    """Regression guard: the dedup logic must not over-eagerly suppress
    distinct ToolUseBlock events that happen to arrive in the same turn
    without any retry."""

    def test_two_distinct_tools_both_dispatched(self) -> None:
        id1, id2 = "distinct-a", "distinct-b"
        tu1 = ToolUseBlock(tool_use_id=id1, name="first_action", input={"n": 1})
        tu2 = ToolUseBlock(tool_use_id=id2, name="second_action", input={"n": 2})
        scripted_events = [
            [tu1, tu2, _make_tool_turn_complete()],
            [_make_terminal_complete()],
        ]
        dispatched: list[str] = []

        async def _tracker(tool_use, _ctx, *, approved_ids=None):
            dispatched.append(tool_use.tool_use_id)
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="ok",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=0.1,
                    is_error=False,
                    content_size=2,
                    error_reason=None,
                ),
            )

        async def _go():
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(), _make_ctx(), _tracker,
                ))

        asyncio.run(_go())
        self.assertIn(id1, dispatched, msg=f"distinct tool {id1!r} was not dispatched")
        self.assertIn(id2, dispatched, msg=f"distinct tool {id2!r} was not dispatched")
        self.assertEqual(len(dispatched), 2, msg=f"expected 2 dispatches; got {dispatched!r}")


if __name__ == "__main__":
    unittest.main()
