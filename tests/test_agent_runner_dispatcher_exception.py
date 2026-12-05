"""
SB-3.11 (Cluster 6 V2 / I4) regression -- agent_runner error recovery wiring.

Locks two error-recovery contracts in
``server/engine_rebuild/agent_runner.py``:

    1. The dispatcher_fn try/except (lines 147-155): if the injected
       dispatcher contract is violated and a raised exception escapes,
       the runner MUST yield a TurnError(code='dispatcher_exception',
       retriable=False) and terminate the generator cleanly. Without
       this guard, an exception would propagate up the async generator
       and break the SSE stream / route handler.

    2. The staging.commit() try/except (lines 176-184): when the staging
       area's atomic commit raises StagingCommitError, the runner MUST
       yield a TurnError(code='staging_commit_failed', retriable=False)
       carrying the human-readable failure-path / rollback-status
       message produced by _compose_staging_commit_failure(). Again,
       silent escape would corrupt the SSE stream.

The runner's wiring should also be regression-protected on:

    3. The dispatcher_fn happy path (lines 161-167): a returned
       (ToolResultBlock, DispatchLogEntry) pair must be yielded as a
       ToolResultBlock event AND appended to the next-turn user message
       as a tool_result dict carrying the same is_error polarity.

This test file mocks ``run_agent_loop`` at the agent_runner import site
so the inner loop produces a controlled event sequence without any
provider, prompt-builder, or token-budget machinery.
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
from server.engine_rebuild.staging import StagingArea, StagingCommitError
from server.engine_rebuild.stream_events import (
    ToolUseBlock, TurnComplete, TurnError, TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import (
    DispatchLogEntry, ToolResultBlock,
)
from server.engine_rebuild.workload import WorkloadKind


# ----------------------------------------------------------------------
# Test fixtures
# ----------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    """Minimal stand-in for AgentLoopConfig.

    The runner only reads ``current_config.messages`` and feeds the
    config back to ``run_agent_loop`` (which we mock). Substituting a
    smaller frozen dataclass keeps the test free of the full
    PromptCompilationConfig / ModelConfig / TokenBudget construction
    cost, while still satisfying ``dataclasses.replace`` -- the runner
    builds its updated config via that helper.
    """
    messages: tuple[dict, ...] = ()


def _make_terminal_turn_complete() -> TurnComplete:
    """Construct a minimal TurnComplete with no tool calls collected."""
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


def _make_tool_complete_turn() -> TurnComplete:
    """Construct a TurnComplete signalling the model wants a tool call.

    Note: agent_runner does not actually consult ``terminal.result.tool_calls``
    -- it collects ToolUseBlock events from the inner loop directly. The
    stop_reason 'tool_use' is the conventional marker.
    """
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


def _make_ctx(staging_dir: str | None = None) -> ToolContext:
    return ToolContext(
        session_id="sb-3.11-runner-test",
        agent_id="test-agent",
        working_dir=str(_PROJECT_ROOT),
        staging_area=StagingArea(staging_dir) if staging_dir else None,
    )


def _patch_agent_loop(events_per_call: list[list[Any]]):
    """Patch ``run_agent_loop`` to yield a scripted event sequence per call.

    ``events_per_call[N]`` is the list of stream events the Nth invocation
    of ``run_agent_loop`` will yield, in order. After the events are
    exhausted, the inner generator returns -- which is the canonical
    "turn finished" signal for the runner. If the runner re-invokes the
    inner loop more times than scripts are provided, the last script is
    re-played (covers tests that loop arbitrarily until budget hits).
    """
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


# ----------------------------------------------------------------------
# Regression suite
# ----------------------------------------------------------------------

class AgentRunnerDispatcherExceptionTests(unittest.TestCase):
    """Lock the dispatcher_exception, staging_commit_failed, and
    happy-path tool_result wiring contracts."""

    def test_dispatcher_exception_yields_typed_turn_error(self) -> None:
        """A raising dispatcher_fn produces TurnError('dispatcher_exception')
        and the generator returns -- it does NOT propagate the raw exception.
        """
        tu = ToolUseBlock(tool_use_id="t1", name="probe_tool", input={"x": 1})
        scripted_events = [
            [tu, _make_tool_complete_turn()],
            # Second iteration would loop, but the dispatcher exception
            # short-circuits before the runner re-enters the inner loop.
            [_make_terminal_turn_complete()],
        ]

        async def _raising_dispatcher(_tu, _ctx, *, approved_ids=None):
            raise RuntimeError("dispatcher contract violation")

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                events = await _drain(run_agent_session(
                    _StubLoopConfig(),
                    _make_ctx(),
                    _raising_dispatcher,
                ))
            return events

        events = asyncio.run(_go())

        # The first yielded event is the inner loop's TurnComplete (the
        # runner re-yields TurnComplete events). The second event is the
        # TurnError this regression locks in.
        turn_errors = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(
            len(turn_errors), 1,
            msg=f"expected exactly one TurnError, got events={events!r}",
        )
        err = turn_errors[0]
        self.assertEqual(err.code, "dispatcher_exception")
        self.assertFalse(err.retriable)
        self.assertIn("dispatcher", err.message.lower())

        # No ToolResultBlock should have been yielded (dispatch never produced one).
        self.assertFalse(
            any(isinstance(e, ToolResultBlock) for e in events),
            msg=f"unexpected ToolResultBlock yielded; events={events!r}",
        )

    def test_dispatcher_happy_path_yields_tool_result_and_loops(self) -> None:
        """A successful dispatch yields the ToolResultBlock and the runner
        re-enters the inner loop for the next turn (which terminates).
        """
        tu = ToolUseBlock(tool_use_id="hp-1", name="probe_tool", input={})
        scripted_events = [
            [tu, _make_tool_complete_turn()],
            [_make_terminal_turn_complete()],
        ]

        # Capture the (tool_use, ctx) seen by the dispatcher and return a
        # canned success result.
        seen: list[tuple[ToolUseBlock, ToolContext]] = []

        async def _ok_dispatcher(tool_use, ctx, *, approved_ids=None):
            seen.append((tool_use, ctx))
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="dispatch ok",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=1.5,
                    is_error=False,
                    content_size=len("dispatch ok"),
                    error_reason=None,
                ),
            )

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(),
                    _make_ctx(),
                    _ok_dispatcher,
                ))

        events = asyncio.run(_go())

        # Dispatcher was invoked exactly once for the single tool_use.
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0].tool_use_id, "hp-1")

        # Runner yielded a ToolResultBlock between the two TurnComplete events.
        result_blocks = [e for e in events if isinstance(e, ToolResultBlock)]
        self.assertEqual(len(result_blocks), 1)
        self.assertFalse(result_blocks[0].is_error)
        self.assertEqual(result_blocks[0].content, "dispatch ok")

        # No TurnError should have been emitted on the happy path.
        self.assertFalse(
            any(isinstance(e, TurnError) for e in events),
            msg=f"unexpected TurnError on happy path: events={events!r}",
        )

    def test_dispatcher_error_block_propagates_is_error_through_runner(self) -> None:
        """A dispatcher returning is_error=True must surface the same
        polarity in the yielded ToolResultBlock event -- the agent loop
        relies on this to render an error tool-card and on the next
        provider invocation to receive the failure as a tool_result."""
        tu = ToolUseBlock(tool_use_id="err-1", name="probe_tool", input={})
        scripted_events = [
            [tu, _make_tool_complete_turn()],
            [_make_terminal_turn_complete()],
        ]

        async def _err_dispatcher(tool_use, _ctx, *, approved_ids=None):
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="The tool crashed while running: RuntimeError('boom').",
                    is_error=True,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=2.0,
                    is_error=True,
                    content_size=42,
                    error_reason="execute_raise",
                ),
            )

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(),
                    _make_ctx(),
                    _err_dispatcher,
                ))

        events = asyncio.run(_go())

        result_blocks = [e for e in events if isinstance(e, ToolResultBlock)]
        self.assertEqual(len(result_blocks), 1)
        self.assertTrue(result_blocks[0].is_error)
        # No runner-level TurnError -- a dispatcher-emitted error block is
        # a normal tool_result, not a session-level fault.
        self.assertFalse(
            any(isinstance(e, TurnError) for e in events),
            msg=(
                f"unexpected TurnError when dispatcher returned is_error=True; "
                f"events={events!r}"
            ),
        )

    def test_staging_commit_failure_yields_typed_turn_error(self) -> None:
        """When staging.commit() raises StagingCommitError after a
        successful tool dispatch, the runner yields
        TurnError('staging_commit_failed') with the failed path and
        rollback status embedded in the message."""
        import tempfile

        tu = ToolUseBlock(
            tool_use_id="stg-1", name="write_probe",
            input={"path": "afile.txt", "content": "x"},
        )
        scripted_events = [
            [tu, _make_tool_complete_turn()],
            [_make_terminal_turn_complete()],
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            staging = StagingArea(tmpdir)

            failed_path = Path(tmpdir) / "afile.txt"

            class _FakeCommitFailure(StagingCommitError):
                pass

            async def _ok_dispatcher_with_staging(tool_use, _ctx, *, approved_ids=None):
                # Stage a write operation so the runner sees len(staging) > 0.
                staging.stage_write("afile.txt", "x")
                return (
                    ToolResultBlock(
                        tool_use_id=tool_use.tool_use_id,
                        content="staged",
                        is_error=False,
                    ),
                    DispatchLogEntry(
                        tool_name=tool_use.name,
                        duration_ms=0.5,
                        is_error=False,
                        content_size=6,
                        error_reason=None,
                    ),
                )

            ctx = ToolContext(
                session_id="sb-3.11-staging",
                agent_id="test-agent",
                working_dir=tmpdir,
                staging_area=staging,
            )

            # Replace the staging area's commit method so it raises a
            # StagingCommitError carrying a known failed_path / cause /
            # rollback status. We monkey-patch on the instance, not the
            # class, so other tests are unaffected.
            commit_cause = OSError("disk full")

            def _exploding_commit(self=staging):
                raise StagingCommitError(
                    failed_path=failed_path,
                    cause=commit_cause,
                    rolled_back=True,
                )

            staging.commit = _exploding_commit  # type: ignore[method-assign]

            async def _go() -> list[Any]:
                with _patch_agent_loop(scripted_events):
                    return await _drain(run_agent_session(
                        _StubLoopConfig(),
                        ctx,
                        _ok_dispatcher_with_staging,
                    ))

            events = asyncio.run(_go())

        turn_errors = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(
            len(turn_errors), 1,
            msg=f"expected one staging_commit_failed TurnError; events={events!r}",
        )
        err = turn_errors[0]
        self.assertEqual(err.code, "staging_commit_failed")
        self.assertFalse(err.retriable)
        # Message must surface the failed path so the model knows which
        # file blocked the commit, and must indicate rollback status.
        # SB-3.3 omicron: the rollback-success signal is asserted by
        # behavioral content (any token that conveys consistency /
        # rollback-success), not pinned phrasing -- per BCG (§4.5.7) the
        # exact wording is owned by the composing session and may shift.
        self.assertIn(str(failed_path), err.message)
        rollback_lowered = err.message.lower()
        self.assertTrue(
            any(token in rollback_lowered for token in (
                "restored",
                "rollback succeeded",
                "match the state",
                "consistent",
            )),
            msg=(
                "rolled_back=True message must convey rollback-success "
                f"signal; got: {err.message!r}"
            ),
        )

        # stopall-d (minor 3 of stopall-a's 15:44 reviews): the commit runs
        # BEFORE the batch's last result is yielded, and a failed commit is
        # the error IN PLACE of that result -- the same as on a stopped turn --
        # so no result saying "staged" is kept for a write that did not happen.
        self.assertFalse(
            any(isinstance(e, ToolResultBlock) for e in events),
            msg=f"the failed commit's result must not be yielded; events={events!r}",
        )
        self.assertIsInstance(events[-1], TurnError, msg=f"events={events!r}")

    def test_no_tool_calls_returns_cleanly_without_dispatch(self) -> None:
        """A turn that completes with no tool calls must NOT invoke the
        dispatcher -- and must not emit any TurnError."""
        scripted_events = [[_make_terminal_turn_complete()]]
        called = {"count": 0}

        async def _never_called_dispatcher(_tu, _ctx, *, approved_ids=None):
            called["count"] += 1
            raise AssertionError("dispatcher must not run when no tool_use was emitted")

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(),
                    _make_ctx(),
                    _never_called_dispatcher,
                ))

        events = asyncio.run(_go())

        self.assertEqual(called["count"], 0)
        self.assertFalse(any(isinstance(e, TurnError) for e in events))
        self.assertFalse(any(isinstance(e, ToolResultBlock) for e in events))


if __name__ == "__main__":
    unittest.main()
