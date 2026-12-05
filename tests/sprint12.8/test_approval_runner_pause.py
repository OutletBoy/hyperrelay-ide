"""test_approval_runner_pause.py -- Epic A / A2a runner pause-before-execute.

First-class verification of the four approval invariants at the
``run_agent_session`` level (not just the broker primitive):

  1. one-shot by tool_use_id   -- broker test owns this directly.
  2. payload-pin               -- the ApprovalRequestEvent.input == tu.input,
                                  and the Accept re-dispatch executes that same
                                  input.
  3. no-re-block               -- Accept grants the id; the re-dispatch executes
                                  without re-blocking (spy honours approved_ids).
  4. accept-only-executes      -- Accept -> execute; Deny/Steer/Cancel -> no
                                  execute; the result_block matches the action.

Plus the catch-#3 + shield disconnect guard: aclose() during the keepalive
pause cleans the broker (GeneratorExit -> finally -> cancel_approval pops it)
and returns promptly (no hang).

The agent loop and the dispatcher are both faked so the runner is exercised in
isolation: ASK_USER is FORCED by the spy returning error_reason=
"permission_ask_user", matching the dispatcher's real ASK_USER-tier shape.
"""
import asyncio
import dataclasses

import pytest

from server.engine_rebuild import agent_runner, approval_broker
from server.engine_rebuild.stream_events import (
    ApprovalKeepAliveEvent,
    ApprovalRequestEvent,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
from server.engine_rebuild.workload import WorkloadKind


@dataclasses.dataclass(frozen=True)
class _FakeConfig:
    """Minimal stand-in for AgentLoopConfig: the runner only reads .messages
    and dataclasses.replace(...) it; run_agent_loop is faked so the rest of the
    real config is never touched."""
    messages: tuple = ()


def _turn_complete(stop_reason: str) -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=(),
        input_tokens=0, output_tokens=0, stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


def _make_fake_loop(tool_block: ToolUseBlock):
    """Turn 1 yields the tool_use + a tool_use TurnComplete; every later turn
    yields only an end_turn TurnComplete (no tools) so the session terminates."""
    state = {"calls": 0}

    async def fake_loop(config):
        state["calls"] += 1
        if state["calls"] == 1:
            yield tool_block
            yield _turn_complete("tool_use")
        else:
            yield _turn_complete("end_turn")

    return fake_loop


def _make_spy():
    """A dispatcher that FORCES ASK_USER on the un-granted call and executes
    only when the id is granted (mirrors the real approved_ids skip-the-gate
    contract). Records every executed (id, input) pair for invariant checks."""
    executed: list[tuple[str, dict]] = []

    async def spy(tu, ctx, *, approved_ids=None):
        if approved_ids and tu.tool_use_id in approved_ids:
            executed.append((tu.tool_use_id, tu.input))
            block = ToolResultBlock(
                tool_use_id=tu.tool_use_id, content="EXECUTED", is_error=False)
            log = DispatchLogEntry(
                tool_name=tu.name, duration_ms=0.0, is_error=False,
                content_size=8, error_reason=None)
            return block, log
        block = ToolResultBlock(
            tool_use_id=tu.tool_use_id, content="needs approval", is_error=True)
        log = DispatchLogEntry(
            tool_name=tu.name, duration_ms=0.0, is_error=True,
            content_size=14, error_reason="permission_ask_user")
        return block, log

    return spy, executed


def _ctx(session_id: str) -> ToolContext:
    return ToolContext(session_id=session_id, agent_id="agent", working_dir=".")


async def _drain_until(agen, event_type):
    """Pull events until the first of *event_type*; return it."""
    while True:
        ev = await agen.__anext__()
        if isinstance(ev, event_type):
            return ev


async def _drain_all(agen) -> list:
    out = []
    try:
        while True:
            out.append(await agen.__anext__())
    except StopAsyncIteration:
        pass
    return out


def _tool(session_input: dict) -> ToolUseBlock:
    return ToolUseBlock(tool_use_id="tu1", name="file_write", input=session_input)


# ---------------------------------------------------------------------------
# Invariant 4 (+ 2): Accept executes the carded input verbatim
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_accept_executes_carded_input(monkeypatch):
    payload = {"path": "a.txt", "content": "hello"}
    tool = _tool(payload)
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(_FakeConfig(), _ctx("sess-accept"), spy)

    req = await _drain_until(agen, ApprovalRequestEvent)
    # payload-pin (invariant 2): the card shows the REAL tu.input.
    assert req.tool_use_id == "tu1"
    assert req.tool_name == "file_write"
    assert req.input == payload

    approval_broker.resolve_decision("sess-accept", {"action": "accept"})
    rest = await _drain_all(agen)

    results = [e for e in rest if isinstance(e, ToolResultBlock)]
    assert len(results) == 1
    assert results[0].content == "EXECUTED" and results[0].is_error is False
    # payload-pin on execute (invariant 2) + no-re-block (invariant 3):
    # exactly one execute, receiving the SAME input shown on the card.
    assert executed == [("tu1", payload)]
    # broker cleaned up.
    assert "sess-accept" not in approval_broker._pending


# ---------------------------------------------------------------------------
# Invariant 4: Deny does not execute
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_deny_does_not_execute(monkeypatch):
    tool = _tool({"path": "a.txt"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(_FakeConfig(), _ctx("sess-deny"), spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-deny", {"action": "deny"})
    rest = await _drain_all(agen)

    results = [e for e in rest if isinstance(e, ToolResultBlock)]
    assert len(results) == 1
    assert results[0].is_error is True
    assert executed == []          # NO execute
    assert "sess-deny" not in approval_broker._pending


# ---------------------------------------------------------------------------
# Invariant 4: Steer does not execute; carries the steer text
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_steer_does_not_execute_and_carries_text(monkeypatch):
    tool = _tool({"path": "a.txt"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(_FakeConfig(), _ctx("sess-steer"), spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision(
        "sess-steer", {"action": "steer", "steer_text": "use file_edit instead"})
    rest = await _drain_all(agen)

    results = [e for e in rest if isinstance(e, ToolResultBlock)]
    assert len(results) == 1
    assert results[0].is_error is False
    assert "use file_edit instead" in results[0].content
    assert executed == []          # NO execute


# ---------------------------------------------------------------------------
# Invariant 4: Cancel/stop does not execute; emits a "not run" result
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cancel_does_not_execute_and_pairs_result(monkeypatch):
    tool = _tool({"path": "a.txt"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(_FakeConfig(), _ctx("sess-cancel"), spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-cancel", {"action": "cancel"})
    rest = await _drain_all(agen)

    results = [e for e in rest if isinstance(e, ToolResultBlock)]
    assert len(results) == 1
    assert results[0].is_error is True
    assert "did not execute" in results[0].content
    assert executed == []          # NO execute (graceful interrupt)


# ---------------------------------------------------------------------------
# catch #3 + shield: disconnect during the pause cleans up, does not hang
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_disconnect_during_pause_cleans_up_no_hang(monkeypatch):
    # Drop the keepalive interval so the generator suspends INSIDE the try (at
    # the ApprovalKeepAliveEvent yield) quickly -- the realistic disconnect
    # point in the synchronous pump (a failed keepalive write -> aclose()).
    monkeypatch.setattr(agent_runner, "APPROVAL_KEEPALIVE_SECONDS", 0.01)
    tool = _tool({"path": "a.txt"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(_FakeConfig(), _ctx("sess-discon"), spy)

    await _drain_until(agen, ApprovalRequestEvent)
    # Pull one keepalive: now suspended inside the try/finally region.
    ka = await agen.__anext__()
    assert isinstance(ka, ApprovalKeepAliveEvent)
    assert "sess-discon" in approval_broker._pending   # registered + pending

    # Simulate the stream loop's disconnect path; must not hang.
    await asyncio.wait_for(agen.aclose(), timeout=2.0)

    # GeneratorExit -> finally -> cancel_approval popped it (no leak).
    assert "sess-discon" not in approval_broker._pending
    assert executed == []          # never executed


# ---------------------------------------------------------------------------
# catch #3 (the EXACT leak window): aclose AT the ApprovalRequestEvent yield,
# BEFORE any keepalive is pulled. Pre-fix the register+yield sat OUTSIDE the
# try, so a GeneratorExit thrown at this yield skipped the finally -> _pending
# leaked. Post-fix both are INSIDE the try -> the finally still pops.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_disconnect_at_request_yield_before_keepalive_cleans_up(monkeypatch):
    tool = _tool({"path": "a.txt"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, executed = _make_spy()
    agen = agent_runner.run_agent_session(
        _FakeConfig(), _ctx("sess-gap"), spy)

    # Suspend EXACTLY at the ApprovalRequestEvent yield; do NOT pull a keepalive.
    await _drain_until(agen, ApprovalRequestEvent)
    assert "sess-gap" in approval_broker._pending      # registered + pending

    # Disconnect AT the request-yield gap; must not hang.
    await asyncio.wait_for(agen.aclose(), timeout=2.0)

    # GeneratorExit at the request yield -> finally -> cancel_approval popped it.
    # Pre-fix (register+yield outside the try) this leaked; this is the tripwire.
    assert "sess-gap" not in approval_broker._pending
    assert executed == []          # never executed
