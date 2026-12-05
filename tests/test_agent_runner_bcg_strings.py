"""
SB-3.3 (omicron + SB-3.9 SUBSUMED) regression -- BCG-Tier-1 string content.

Cluster 9 V2 narrowing identified four model-facing instructional strings
in ``server/engine_rebuild/agent_runner.py`` that pre-dated the §4.5.7
Blind Composition Gate protocol. After recomposition under §4.5.9 Context
Isolation, these tests lock in the BEHAVIORAL CONTENT of each string --
that is, the variables interpolated and the concepts conveyed. They DO
NOT pin specific phrasing; the spec reviewer's §4.5.7 Stage 2 audit
covers structural divergence from the original.

The four surfaces:

    Surface 1A -- ``_compose_staging_commit_failure`` rolled_back=True
        fragment. Must convey that on-disk state is consistent with the
        pre-batch view.

    Surface 1B -- ``_compose_staging_commit_failure`` rolled_back=False
        fragment. Must convey that on-disk state is potentially
        inconsistent AND that the model should re-read before further
        writes.

    Surface 2 -- ``_compose_staging_commit_failure`` final returned
        message. Must contain the failed path, the cause repr, and the
        appropriate rollback fragment (1A or 1B).

    Surface 3 -- ``TurnError(code='max_tool_iterations').message``. Must
        contain the configured ceiling value and identify the budget-
        exhaustion termination cause distinctly from other termination
        causes (e.g., distinguishable from a per-tool error, from a
        provider error, from a normal session end).

    Surface 4 -- ``TurnError(code='dispatcher_exception').message``.
        Must contain the exception repr and identify the failure as
        originating in the dispatch layer (not a per-tool error) --
        i.e., a contract / protocol violation distinct from a normal
        tool failure.

Surface 1A / 1B / 2 are exercised by directly calling
``_compose_staging_commit_failure`` with synthetic ``StagingCommitError``
instances. Surface 3 and Surface 4 are exercised by driving
``run_agent_session`` through scripted-event fakes that force the
budget-exhaustion path and the dispatcher-raises path respectively.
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

from server.engine_rebuild import agent_runner as _agent_runner_module
from server.engine_rebuild.agent_runner import (
    _compose_staging_commit_failure, run_agent_session,
)
from server.engine_rebuild.staging import StagingArea, StagingCommitError
from server.engine_rebuild.stream_events import (
    ToolUseBlock, TurnComplete, TurnError, TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.workload import WorkloadKind


# ----------------------------------------------------------------------
# Shared fakes
# ----------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    messages: tuple[dict, ...] = ()


def _terminal_turn(stop_reason: str = "tool_use") -> TurnComplete:
    return TurnComplete(
        result=TurnResult(
            response_text="",
            thinking_text="",
            tool_calls=(),
            input_tokens=0,
            output_tokens=0,
            stop_reason=stop_reason,
            workload_kind=WorkloadKind.INTERACTIVE,
        )
    )


def _patch_agent_loop(events_per_call: list[list[Any]]):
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
# Surface 1A -- rolled_back=True rollback_note fragment
# ----------------------------------------------------------------------

class StagingCommitFailureSurface1ATests(unittest.TestCase):
    """The composed message for the rolled_back=True branch must signal
    that on-disk state matches the pre-batch view."""

    def _build(self) -> str:
        path = Path("/tmp/sb33_surface1a_probe.txt")
        cause = OSError("disk error during commit")
        exc = StagingCommitError(
            failed_path=path, cause=cause, rolled_back=True,
        )
        return _compose_staging_commit_failure(exc)

    def test_message_signals_disk_state_is_consistent(self) -> None:
        msg = self._build()
        # The rolled_back=True branch must convey that on-disk state is
        # consistent / restored. "rollback" or "restored" or "match" --
        # any term that conveys consistency is acceptable; the test
        # asserts at least one signal.
        lowered = msg.lower()
        self.assertTrue(
            any(token in lowered for token in (
                "rollback succeeded",
                "restored",
                "match",
                "consistent",
                "pre-batch",
                "pre batch",
            )),
            msg=(
                "rolled_back=True message must signal on-disk consistency; "
                f"got: {msg!r}"
            ),
        )

    def test_message_does_not_signal_partial_mutation_in_success_branch(
        self,
    ) -> None:
        msg = self._build().lower()
        self.assertNotIn(
            "partially mutated", msg,
            msg=(
                "rolled_back=True branch must not warn about partial "
                "mutation -- that is the rolled_back=False contract"
            ),
        )


# ----------------------------------------------------------------------
# Surface 1B -- rolled_back=False rollback_note fragment
# ----------------------------------------------------------------------

class StagingCommitFailureSurface1BTests(unittest.TestCase):
    """The composed message for the rolled_back=False branch must
    warn about possible inconsistency AND instruct the model to re-read
    before further writes."""

    def _build(self) -> str:
        path = Path("/tmp/sb33_surface1b_probe.txt")
        cause = OSError("disk error during rollback")
        exc = StagingCommitError(
            failed_path=path, cause=cause, rolled_back=False,
        )
        return _compose_staging_commit_failure(exc)

    def test_message_warns_about_partial_mutation(self) -> None:
        msg = self._build().lower()
        self.assertTrue(
            any(token in msg for token in (
                "partially mutated",
                "partially modified",
                "inconsistent",
                "may be partial",
            )),
            msg=(
                "rolled_back=False message must warn that on-disk state "
                f"may be partial / inconsistent; got: {msg!r}"
            ),
        )

    def test_message_instructs_reread_before_writes(self) -> None:
        msg = self._build().lower()
        # Must instruct read-before-write, in some phrasing.
        has_read_signal = any(token in msg for token in (
            "re-read", "re read", "reread",
            "read before",
            "verify",
            "fresh read",
        ))
        has_write_signal = any(token in msg for token in (
            "write", "writes", "mutating", "mutation", "additional writes",
        ))
        self.assertTrue(
            has_read_signal and has_write_signal,
            msg=(
                "rolled_back=False message must instruct model to re-read "
                f"before further writes; got: {self._build()!r}"
            ),
        )


# ----------------------------------------------------------------------
# Surface 2 -- final composed return
# ----------------------------------------------------------------------

class StagingCommitFailureSurface2Tests(unittest.TestCase):
    """The final returned message must contain the failed path, the
    cause repr, and the appropriate rollback fragment."""

    def test_message_contains_failed_path_string(self) -> None:
        path = Path("/some/working/dir/locked_file.json")
        cause = PermissionError("insufficient permissions on parent dir")
        exc = StagingCommitError(
            failed_path=path, cause=cause, rolled_back=True,
        )
        msg = _compose_staging_commit_failure(exc)
        self.assertIn(
            str(path), msg,
            msg=(
                "Surface 2 must include the failed_path stringification "
                f"so the model can target a recovery; got: {msg!r}"
            ),
        )

    def test_message_contains_cause_repr(self) -> None:
        path = Path("/tmp/cause_repr_probe.txt")
        cause = PermissionError("insufficient permissions on parent dir")
        exc = StagingCommitError(
            failed_path=path, cause=cause, rolled_back=True,
        )
        msg = _compose_staging_commit_failure(exc)
        # !r conversion produces the class name plus its args; assert
        # the class name is present (PermissionError) -- the strongest
        # signal that the !r conversion was applied.
        self.assertIn("PermissionError", msg)
        # And the args content -- some portion of the args string should
        # be present in the repr output.
        self.assertIn("insufficient permissions", msg)

    def test_message_includes_rollback_signal(self) -> None:
        path = Path("/tmp/rollback_signal_probe.txt")
        cause = OSError("filesystem failure")

        success = _compose_staging_commit_failure(
            StagingCommitError(failed_path=path, cause=cause, rolled_back=True)
        ).lower()
        failure = _compose_staging_commit_failure(
            StagingCommitError(failed_path=path, cause=cause, rolled_back=False)
        ).lower()
        # The two branches must produce visibly different messages --
        # the rollback_note differentiator is the whole point of the
        # 1A/1B split.
        self.assertNotEqual(
            success, failure,
            msg=(
                "Surface 2 must produce different messages for "
                "rolled_back=True vs False; rollback_note differentiator "
                "is missing"
            ),
        )

    def test_message_distinguishes_atomic_commit_from_per_tool_error(
        self,
    ) -> None:
        """Per intent, the message must locate the failure in the
        atomic-commit phase rather than in any individual tool. A
        signal like 'commit', 'batch', or 'atomic' must appear."""
        path = Path("/tmp/atomic_commit_probe.txt")
        cause = OSError("filesystem failure")
        exc = StagingCommitError(
            failed_path=path, cause=cause, rolled_back=True,
        )
        msg = _compose_staging_commit_failure(exc).lower()
        self.assertTrue(
            any(token in msg for token in ("atomic commit", "commit", "batch")),
            msg=(
                "Surface 2 must locate the failure in the atomic-commit "
                f"phase; got: {msg!r}"
            ),
        )


# ----------------------------------------------------------------------
# Surface 3 -- max_tool_iterations TurnError.message
# ----------------------------------------------------------------------

class MaxToolIterationsTurnErrorMessageTests(unittest.TestCase):
    """Driving run_agent_session to budget exhaustion exposes the
    Surface 3 message via the TurnError.message attribute."""

    def _drive_to_budget_exhaustion(
        self, max_tool_iterations: int,
    ) -> TurnError:
        # Each scripted call yields a single tool_use plus a
        # tool_use-stop terminal -- this re-enters the loop indefinitely
        # until the budget guard fires.
        tu = ToolUseBlock(tool_use_id="bx-1", name="probe", input={})
        scripted_events = [[tu, _terminal_turn("tool_use")]]

        async def _ok_dispatcher(tool_use, _ctx, *, approved_ids=None):
            from server.engine_rebuild.tool_dispatcher import (
                DispatchLogEntry, ToolResultBlock,
            )
            return (
                ToolResultBlock(
                    tool_use_id=tool_use.tool_use_id,
                    content="ok",
                    is_error=False,
                ),
                DispatchLogEntry(
                    tool_name=tool_use.name,
                    duration_ms=0.5,
                    is_error=False,
                    content_size=2,
                    error_reason=None,
                ),
            )

        ctx = ToolContext(
            session_id="bx-test",
            agent_id="test",
            working_dir=str(_PROJECT_ROOT),
            staging_area=None,
        )

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(),
                    ctx,
                    _ok_dispatcher,
                    max_tool_iterations=max_tool_iterations,
                ))

        events = asyncio.run(_go())
        turn_errors = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(
            len(turn_errors), 1,
            msg=f"expected exactly one TurnError on budget exhaustion; got events={events!r}",
        )
        err = turn_errors[0]
        self.assertEqual(err.code, "max_tool_iterations")
        return err

    def test_message_contains_configured_ceiling_value(self) -> None:
        for ceiling in (1, 3, 7):
            with self.subTest(ceiling=ceiling):
                err = self._drive_to_budget_exhaustion(ceiling)
                self.assertIn(
                    str(ceiling), err.message,
                    msg=(
                        f"Surface 3 message must include the configured "
                        f"ceiling value {ceiling}; got: {err.message!r}"
                    ),
                )

    def test_message_identifies_budget_termination_distinctly(self) -> None:
        err = self._drive_to_budget_exhaustion(2)
        lowered = err.message.lower()
        # The message must convey 'budget exhausted' / 'guard' / 'ceiling'
        # / 'tool-invocation' style framing -- some signal that this is
        # the budget-exhaustion termination, not a per-tool error or
        # provider failure.
        self.assertTrue(
            any(token in lowered for token in (
                "tool-invocation",
                "tool invocation",
                "guard",
                "ceiling",
                "budget",
                "runaway",
            )),
            msg=(
                "Surface 3 must distinctly identify budget-exhaustion "
                f"termination; got: {err.message!r}"
            ),
        )

    def test_message_does_not_misrepresent_as_individual_tool_error(
        self,
    ) -> None:
        err = self._drive_to_budget_exhaustion(2)
        lowered = err.message.lower()
        # The message must NOT phrase this as if a particular tool
        # raised. Negative assertion: the message should not contain
        # phrasing that suggests a single tool's logic failed.
        self.assertNotIn("the tool failed", lowered)
        self.assertNotIn("a tool raised", lowered)


# ----------------------------------------------------------------------
# Surface 4 -- dispatcher_exception TurnError.message
# ----------------------------------------------------------------------

class DispatcherExceptionTurnErrorMessageTests(unittest.TestCase):
    """A raising dispatcher_fn produces a TurnError whose message must
    include the exception repr AND identify the failure as a dispatch-
    layer (contract) violation distinct from a normal tool failure."""

    def _drive_dispatcher_exception(self, exc_to_raise: Exception) -> TurnError:
        tu = ToolUseBlock(tool_use_id="dx-1", name="probe", input={})
        scripted_events = [[tu, _terminal_turn("tool_use")]]

        async def _raising_dispatcher(_tu, _ctx, *, approved_ids=None):
            raise exc_to_raise

        ctx = ToolContext(
            session_id="dx-test",
            agent_id="test",
            working_dir=str(_PROJECT_ROOT),
            staging_area=None,
        )

        async def _go() -> list[Any]:
            with _patch_agent_loop(scripted_events):
                return await _drain(run_agent_session(
                    _StubLoopConfig(),
                    ctx,
                    _raising_dispatcher,
                ))

        events = asyncio.run(_go())
        turn_errors = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(len(turn_errors), 1)
        err = turn_errors[0]
        self.assertEqual(err.code, "dispatcher_exception")
        return err

    def test_message_contains_exception_class_name(self) -> None:
        # Use a distinctive exception class so we can assert its name
        # appears in the !r output.
        err = self._drive_dispatcher_exception(
            RuntimeError("dispatcher contract violation -- probe")
        )
        self.assertIn("RuntimeError", err.message)

    def test_message_contains_exception_args(self) -> None:
        err = self._drive_dispatcher_exception(
            ValueError("a-specific-marker-string-92834")
        )
        self.assertIn("a-specific-marker-string-92834", err.message)

    def test_message_identifies_dispatch_layer_contract_violation(
        self,
    ) -> None:
        err = self._drive_dispatcher_exception(
            RuntimeError("any dispatcher error")
        )
        lowered = err.message.lower()
        # Must convey that the failure originated in the dispatch layer
        # AND that this is a contract / protocol-level violation.
        self.assertTrue(
            any(token in lowered for token in (
                "dispatch", "dispatcher",
            )),
            msg=(
                "Surface 4 must locate failure in the dispatch layer; "
                f"got: {err.message!r}"
            ),
        )
        self.assertTrue(
            any(token in lowered for token in (
                "contract", "protocol", "violat",
            )),
            msg=(
                "Surface 4 must identify the failure as a contract / "
                f"protocol violation; got: {err.message!r}"
            ),
        )

    def test_message_distinguishes_from_normal_tool_error(self) -> None:
        """Surface 4 must NOT phrase this like a tool simply returned
        is_error=True -- this is a dispatch-layer fault, not a normal
        tool failure."""
        err = self._drive_dispatcher_exception(
            RuntimeError("any dispatcher error")
        )
        lowered = err.message.lower()
        # The message references 'tool_result' or 'is_error' specifically
        # to contrast with the normal tool-failure path. We assert a
        # contrast signal is present (either explicit reference or a
        # contract / propagat signal).
        self.assertTrue(
            any(token in lowered for token in (
                "tool_result",
                "is_error",
                "rather than propagating",
                "instead of",
                "contract",
            )),
            msg=(
                "Surface 4 should distinguish from normal tool-failure "
                f"path; got: {err.message!r}"
            ),
        )


if __name__ == "__main__":
    unittest.main()
