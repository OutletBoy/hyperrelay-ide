"""approval_broker.py -- pause/resume bridge for interactive tool approval.

Mirrors question_broker, with ONE deliberate divergence (sec.4.6 advancement):
the human approval card has NO wall-clock timeout -- it waits indefinitely
while the client is connected (Claude Code permission-prompt parity). Disconnect
safety is the runner's poll-keepalive loop: this architecture's http.server pump
detects a dropped client only on a write (engine_rebuild_stream.py:415), so
wait_or_keepalive yields control every `poll` seconds for the runner to emit a
heartbeat frame.

asyncio subtlety, ENCAPSULATED here so it lives in ONE tested place:
asyncio.wait_for CANCELS its awaitable on timeout. Awaiting the approval future
directly would destroy it after the first interval. asyncio.shield() absorbs the
per-interval timeout-cancel; the underlying future survives until resolve/cancel.
"""
from __future__ import annotations

import asyncio
import enum
import logging
import threading
import weakref
from typing import Any

from server.engine_rebuild import turn_cancel

__all__ = [
    "WaitOutcome",
    "register_approval",
    "resolve_decision",
    "cancel_approval",
    "wait_or_keepalive",
]

_log = logging.getLogger(__name__)
_pending: dict[str, tuple[asyncio.Future[dict[str, Any]], asyncio.AbstractEventLoop]] = {}
# toolsfirst S5: the first answer wins. Two devices can answer one card in the same
# instant; set_result runs later on the loop, so `fut.done()` alone lets both through.
# A future is claimed under this lock by the first answer, and every later one is told
# it was already answered.
_claim_lock = threading.Lock()
_claimed: "weakref.WeakSet[asyncio.Future[dict[str, Any]]]" = weakref.WeakSet()


class WaitOutcome(enum.Enum):
    RESOLVED = "resolved"
    KEEPALIVE = "keepalive"


def register_approval(session_id: str) -> asyncio.Future[dict[str, Any]]:
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[dict[str, Any]] = loop.create_future()
    _pending[session_id] = (fut, loop)
    return fut


def resolve_decision(session_id: str, decision: dict[str, Any]) -> bool:
    # get (not pop): wait_or_keepalive owns removal on RESOLVED so the future
    # survives keepalive intervals.
    with _claim_lock:
        entry = _pending.get(session_id)
        if entry is None:
            return False
        fut, loop = entry
        if fut.done() or fut in _claimed:
            return False
        _claimed.add(fut)
    loop.call_soon_threadsafe(_set_once, fut, decision)
    return True


def _set_once(fut: asyncio.Future[dict[str, Any]], value: dict[str, Any]) -> None:
    # An answer and a Stop can both reach the loop; the first one there stands.
    if not fut.done():
        fut.set_result(value)


def cancel_approval(session_id: str, reason: str = "cancelled") -> bool:
    # Disconnect/GeneratorExit cleanup: POP is the leak-prevention (synchronous);
    # the set_result is best-effort (no one awaits after close).
    entry = _pending.pop(session_id, None)
    if entry is None:
        return False
    fut, loop = entry
    if not fut.done():
        try:
            loop.call_soon_threadsafe(_set_once, fut, {"action": "cancel", "reason": reason})
        except RuntimeError:
            pass  # loop closing -- the pop already did the cleanup
    return True


async def wait_or_keepalive(
    session_id: str, *, poll: float,
) -> tuple[WaitOutcome, dict[str, Any] | None]:
    """Await the decision for up to `poll` seconds. Returns (RESOLVED, decision)
    IMMEDIATELY on resolve (instant Accept -- catch #2: NOT a sleep-poll), else
    (KEEPALIVE, None) on the interval timeout. No total wall-clock cap.

    stopall-a-fix: a Stop that landed before the card registered (its cancel
    found no card) is heard here: the turn is stopped, so the answer is
    cancel -- the tool does not run -- at once, never after a keepalive."""
    if turn_cancel.stopped(session_id):
        _pending.pop(session_id, None)
        return (WaitOutcome.RESOLVED, {"action": "cancel", "reason": turn_cancel.STOP_REASON})
    entry = _pending.get(session_id)
    if entry is None:
        return (WaitOutcome.RESOLVED, {"action": "cancel", "reason": "no pending approval"})
    fut, _ = entry
    try:
        # SHIELD (catch #1, make-or-break): the per-interval timeout must NOT
        # cancel the approval future, or the card dies after `poll` seconds.
        decision = await asyncio.wait_for(asyncio.shield(fut), timeout=poll)
        _pending.pop(session_id, None)   # consumed
        return (WaitOutcome.RESOLVED, decision)
    except asyncio.TimeoutError:
        return (WaitOutcome.KEEPALIVE, None)
