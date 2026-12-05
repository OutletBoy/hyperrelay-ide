"""test_approval_broker.py -- Epic A / A2a broker pause/resume guarantees.

The make-or-break property is the SHIELD (catch #1): a per-interval poll
timeout must NOT cancel the pending approval future. Without asyncio.shield
the future is cancelled after the first interval and the later resolve no-ops,
killing the card after one keepalive tick. test_keepalive_does_NOT_cancel is
the guard.
"""
import asyncio

import pytest

from server.engine_rebuild import approval_broker as ab


@pytest.mark.asyncio
async def test_resolve_returns_immediately():
    # catch #2: wait_or_keepalive(shield) is NOT a sleep-poll; it returns the
    # instant the decision resolves (instant Accept).
    ab.register_approval("s1")

    async def resolver():
        await asyncio.sleep(0.01)
        assert ab.resolve_decision("s1", {"action": "accept"}) is True

    asyncio.create_task(resolver())
    outcome, decision = await ab.wait_or_keepalive("s1", poll=5.0)
    assert outcome is ab.WaitOutcome.RESOLVED and decision["action"] == "accept"


@pytest.mark.asyncio
async def test_keepalive_does_NOT_cancel_the_future_then_resolves():
    # THE SHIELD GUARANTEE (catch #1): a poll-interval timeout must NOT destroy
    # the pending approval. Without asyncio.shield this fails -- the future is
    # cancelled after the first interval and the later resolve no-ops.
    ab.register_approval("s2")
    outcome, _ = await ab.wait_or_keepalive("s2", poll=0.02)   # times out first
    assert outcome is ab.WaitOutcome.KEEPALIVE
    assert ab.resolve_decision("s2", {"action": "deny"}) is True   # future survived
    outcome2, decision2 = await ab.wait_or_keepalive("s2", poll=5.0)
    assert outcome2 is ab.WaitOutcome.RESOLVED and decision2["action"] == "deny"


@pytest.mark.asyncio
async def test_duplicate_resolve_no_ops():           # invariant 1 (one-shot)
    ab.register_approval("s3")
    assert ab.resolve_decision("s3", {"action": "accept"}) is True
    await ab.wait_or_keepalive("s3", poll=5.0)        # consumes + pops
    assert ab.resolve_decision("s3", {"action": "accept"}) is False


@pytest.mark.asyncio
async def test_cancel_pops_and_no_pending():         # disconnect-cleanup primitive
    # cancel_approval is the GeneratorExit/disconnect cleanup primitive: it POPS
    # synchronously (leak prevention) and best-effort resolves the future.
    ab.register_approval("s4")
    assert ab.cancel_approval("s4") is True
    assert "s4" not in ab._pending
    # A second cancel no-ops (already popped).
    assert ab.cancel_approval("s4") is False


@pytest.mark.asyncio
async def test_wait_on_unregistered_returns_cancel():
    # No pending approval registered -> wait resolves as a cancel, never hangs.
    outcome, decision = await ab.wait_or_keepalive("nope", poll=5.0)
    assert outcome is ab.WaitOutcome.RESOLVED
    assert decision["action"] == "cancel"
