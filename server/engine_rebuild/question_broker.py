"""question_broker.py -- pause/resume bridge for AskUserQuestion.

Holds per-session asyncio Futures so the agent runner can block on a
user question while the SSE stream stays open to deliver the question
card.  The answer endpoint resolves the Future from a different thread.

Thread-safety: all mutations go through ``loop.call_soon_threadsafe``
so the Future is resolved on the event loop that owns it.

stopall-a: the wait also hears the turn's Stop (``turn_cancel``) at once,
whatever the timeout (none included), and a question ended by Stop is
answered as stopped -- never "continue without the requested input".
``open_question`` / ``answer_block`` are the agent runner's pause and resume.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from server.engine_rebuild import turn_cancel
from server.engine_rebuild.stream_events import ToolResultBlock, UserQuestionEvent
from server.engine_rebuild.timeout_config import resolve_timeout

__all__ = [
    "register_question",
    "resolve_answer",
    "cancel_question",
    "wait_for_answer",
    "is_question",
    "open_question",
    "answer_block",
]

_log = logging.getLogger(__name__)

_pending: dict[str, tuple[asyncio.Future[dict[str, Any]], asyncio.AbstractEventLoop]] = {}

# The ceiling is the USER'S -- its shipped default (300s) lives in
# timeout_config's registry. No module constant here, and the wait below does NOT
# take it as a default argument: Python evaluates a default argument once at
# import, so a resolver behind one would answer with whatever was stored when the
# module first loaded and never change again. Persisted-but-ignored is a worse
# failure than a fixed ceiling, because the panel would show a setting that does
# nothing.
_UNSET = object()


def register_question(session_id: str) -> asyncio.Future[dict[str, Any]]:
    loop = asyncio.get_running_loop()
    future: asyncio.Future[dict[str, Any]] = loop.create_future()
    _pending[session_id] = (future, loop)
    return future


def resolve_answer(session_id: str, answer: dict[str, Any]) -> bool:
    entry = _pending.pop(session_id, None)
    if entry is None:
        return False
    future, loop = entry
    if future.done():
        return False
    loop.call_soon_threadsafe(future.set_result, answer)
    return True


def cancel_question(session_id: str, reason: str = "cancelled") -> bool:
    entry = _pending.pop(session_id, None)
    if entry is None:
        return False
    future, loop = entry
    if future.done():
        return False
    loop.call_soon_threadsafe(
        future.set_result,
        {"cancelled": True, "reason": reason},
    )
    return True


async def wait_for_answer(
    session_id: str,
    *,
    timeout: float | None = _UNSET,
) -> dict[str, Any]:
    """Wait for the user's answer. ``timeout`` defaults to the user's resolved
    setting; None means wait indefinitely (asyncio.wait_for already reads None
    that way, so the unbounded state needs no special case here).

    The sentinel distinguishes "caller said nothing" from "caller said None" --
    without it, an explicit no-limit request from a caller would be indistinguish-
    able from an omitted argument and would silently pick up the stored value."""
    if timeout is _UNSET:
        timeout = resolve_timeout("question")
    entry = _pending.get(session_id)
    if entry is None:   # a Stop between the card and this wait took the entry
        reason = turn_cancel.STOP_REASON if turn_cancel.stopped(session_id) else "no pending question"
        return {"cancelled": True, "reason": reason}
    future, _ = entry
    stop = turn_cancel.stop_waiter(session_id)
    try:
        try:  # the limit stays on asyncio.wait_for (sprint_timeouts pins it)
            await asyncio.wait_for(asyncio.wait(
                {future} if stop is None else {future, stop},
                return_when=asyncio.FIRST_COMPLETED), timeout)
        except asyncio.TimeoutError:
            pass
        if future.done() and not future.cancelled():
            return future.result()
        if stop is not None and stop.done():
            return {"cancelled": True, "reason": turn_cancel.STOP_REASON}
        return {"cancelled": True, "reason": "timeout"}
    finally:
        if stop is not None and not stop.done():
            stop.cancel()
        _pending.pop(session_id, None)


def _payload(result_block: Any) -> dict:
    try:
        payload = json.loads(result_block.content)
    except (json.JSONDecodeError, TypeError, AttributeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def is_question(result_block: Any) -> bool:
    """True when *result_block* is an ``ask_user_question`` card to show."""
    return (not getattr(result_block, "is_error", True)
            and _payload(result_block).get("kind") == "user_question")


def open_question(session_id: str, result_block: Any) -> UserQuestionEvent:
    """Register the session's question; the card event the runner yields."""
    register_question(session_id)
    return UserQuestionEvent(session_id=session_id,
                             questions=_payload(result_block).get("questions", []))


def answer_text(answer: dict[str, Any]) -> str:
    """The tool result the model reads for *answer*."""
    if answer.get("cancelled"):
        if answer.get("reason") == turn_cancel.STOP_REASON:
            return turn_cancel.QUESTION_STOPPED
        return ("The user did not respond to the question. "
                "Reason: " + answer.get("reason", "unknown") + ". "
                "Continue without the requested input.")
    parts = ['"%s" = "%s"' % (q_text, a_val)
             for q_text, a_val in answer.get("answers", {}).items()]
    if not parts:
        return "User submitted an empty response."
    return ("User has answered your questions: " + "; ".join(parts)
            + ". You can now continue with the user's answers in mind.")


async def answer_block(session_id: str, result_block: Any) -> ToolResultBlock:
    """Wait for the answer to the open question; its tool result (an error
    when Stop ended the wait, so the call reads as interrupted)."""
    answer = await wait_for_answer(session_id)
    stopped = bool(answer.get("cancelled")) and answer.get("reason") == turn_cancel.STOP_REASON
    return ToolResultBlock(tool_use_id=result_block.tool_use_id,
                           content=answer_text(answer), is_error=stopped)
