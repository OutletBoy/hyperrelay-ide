"""plan_exit.py -- the AI proposes a plan; the person approves it on a card.

toolsfirst S5 (planexit). ``exit_plan_mode`` changes nothing on its own: in plan
mode it returns a marker (``card_marker``) and the agent runner hands the call to
``PlanPause``, which puts the plan on an approval card through the approval
broker's register / wait (the same seam, keepalive and Stop handling as every
approval card) and turns the person's answer into the tool result:

- Approve ("accept") -- plan mode ends; the chat returns to the mode it left
  (``mode_state.leave_plan``: never a mode that needs the person's typed consent;
  the default instead, and the card says so). A person who already switched the
  selector while the card waited keeps their choice.
- Keep planning ("steer", or "deny") -- plan mode stays; the person's words reach
  the AI verbatim.
- Stop, or the page going away -- the turn ends with plan mode kept.

Every answer is written to the card-decision audit as every approval card's is
(``audit_outcome``; fix-1). The first answer wins for every card, this one included:
approval_broker.resolve_decision's lock takes one answer and tells a second device
it came too late.

Entering and leaving tell the chat's pages through chatsync (``mode_changed``) so
the selector shows the truth on every device; a failed broadcast never loses the
mode. A card raised on one device is not drawn on another (true of every card
today); the event moves the selector only.

Guide: docs/Master-Project-Guide/rebuild/backend/plan-exit.md.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

from server.engine_rebuild import approval_broker, mode_state, plan_mode_state, turn_cancel
from server.engine_rebuild.approval_broker import WaitOutcome
from server.engine_rebuild.confinement.audit_hooks import record_card_decision
from server.engine_rebuild.stream_events import (
    ApprovalKeepAliveEvent,
    ApprovalRequestEvent,
    ToolResultBlock,
)
from server.engine_rebuild.tool_base import card_preflight

__all__ = [
    "CARD_KIND", "PlanPause", "announce_mode", "audit_outcome", "card_context", "card_marker",
    "card_open", "is_plan_card", "page_mode",
]

_log = logging.getLogger(__name__)

CARD_KIND = "plan"                  # ApprovalRequestEvent.decision_card_kind of the plan card
_MARK = "plan_approval"             # the exit tool's result kind that opens the card
_TOOL = "exit_plan_mode"

_open: set[str] = set()             # sessions whose plan card is open now
_open_lock = threading.Lock()


def page_mode(canonical: str) -> str:
    """The page's word for a canonical mode (the selector says 'semiauto')."""
    return "semiauto" if canonical == "semi_auto" else canonical


def card_marker() -> str:
    return json.dumps({"kind": _MARK})


def card_open(session_id: str) -> bool:
    with _open_lock:
        return session_id in _open


def is_plan_card(tool_name: str, block: Any) -> bool:
    """True when *block* is exit_plan_mode's ask for a plan card."""
    if tool_name != _TOOL or getattr(block, "is_error", True):
        return False
    try:
        payload = json.loads(block.content)
    except (TypeError, ValueError, AttributeError):
        return False
    return isinstance(payload, dict) and payload.get("kind") == _MARK


def card_context(session_id: str, plan: str) -> dict:
    """What the plan card shows: the plan as markdown and the mode Approve returns to."""
    target, held = mode_state.approve_target(session_id)
    return {"kind": CARD_KIND, "plan": plan, "return_mode": page_mode(target),
            "held_mode": page_mode(held) if held else ""}


def announce_mode(session_id: str, mode: str) -> bool:
    """Record ``mode_changed`` on the chat *session_id* is bound to. Never raises;
    True when recorded. No bound chat (a reply nobody watches): nothing to tell."""
    try:
        from server import chatsync, chatsync_steer
        inbox = chatsync_steer.inbox_of(session_id)
        chat = inbox.bound_chat(str(session_id))
        if not chat:
            return False
        folder = getattr(inbox, "persist_dir", None)
        chatsync.record_mutation(chat, "mode_changed", {"mode": page_mode(mode), "by": "ai"},
                                 persist_dir=str(folder) if folder else None)
        return True
    except Exception:  # noqa: BLE001 -- the mode has changed; only the pages' news is lost
        _log.warning("mode_changed not recorded for %s; the mode itself stands",
                     session_id, exc_info=True)
        return False


def _approved(session_id: str) -> str:
    mode, held, changed = mode_state.leave_plan(session_id)
    if not changed:
        return ("The person approved your plan. They had already switched this chat to "
                f"{page_mode(mode)} mode themselves; carry out the plan within it.")
    plan_mode_state.exit(session_id)
    announce_mode(session_id, mode)
    text = (f"The person approved your plan. Plan mode is off and the chat is back in "
            f"{page_mode(mode)} mode. Carry out the plan now.")
    if held:
        text += (f" It was in {page_mode(held)} mode before, which only the person can turn "
                 "on, each time, so it was not restored.")
    return text


def _keep_planning(words: str) -> str:
    if not words.strip():
        return ("The person did not approve the plan yet and plan mode is still on. "
                "Ask what they would like changed, then propose the plan again.")
    return ("The person did not approve the plan yet and plan mode is still on. "
            "Their words, exactly as they wrote them:\n" + words +
            "\nRevise the plan with them in mind and propose it again with exit_plan_mode.")


def answer_block(session_id: str, tool_use_id: str, decision: dict | None) -> ToolResultBlock:
    """The tool result the AI reads for the person's answer to the plan card."""
    decision = decision or {}
    action = decision.get("action")
    if action == "accept":
        return ToolResultBlock(tool_use_id=tool_use_id, content=_approved(session_id),
                               is_error=False)
    if action in ("steer", "deny"):
        words = decision.get("steer_text") if action == "steer" else ""
        return ToolResultBlock(tool_use_id=tool_use_id,
                               content=_keep_planning(words if isinstance(words, str) else ""),
                               is_error=False)
    stopped = decision.get("reason") == turn_cancel.STOP_REASON
    return ToolResultBlock(
        tool_use_id=tool_use_id, is_error=True,
        content=("The plan card closed before the person answered"
                 + (" (they stopped the reply)" if stopped else "")
                 + ". Plan mode is still on."))


class PlanPause:
    """One plan card: open it, wait for the answer, close it.

    The runner drives ``events()`` (the card, then a keepalive per interval) and
    always calls ``close()`` in a finally, so a dropped page leaks no card."""

    def __init__(self, tool: Any, tool_use: Any, ctx: Any) -> None:
        self._sid = ctx.session_id
        self._tu = tool_use
        self._ctx = ctx
        self._tool = tool
        self.decision: dict | None = None

    async def events(self, poll: float):
        with _open_lock:
            _open.add(self._sid)
        plan = (self._tu.input or {}).get("plan") or ""
        _refusal, context = card_preflight(self._tool, self._tu.input or {}, self._ctx)
        approval_broker.register_approval(self._sid)
        yield ApprovalRequestEvent(
            session_id=self._sid,
            tool_use_id=self._tu.tool_use_id,
            tool_name=self._tu.name,
            input=self._tu.input,
            decision_reason="The AI's plan is ready for you to review.",
            decision_card_kind=CARD_KIND,
            context=context or card_context(self._sid, plan),
        )
        while True:
            outcome, payload = await approval_broker.wait_or_keepalive(self._sid, poll=poll)
            if outcome is WaitOutcome.RESOLVED:
                self.decision = payload
                return
            yield ApprovalKeepAliveEvent(session_id=self._sid)

    def close(self) -> None:
        approval_broker.cancel_approval(self._sid)
        with _open_lock:
            _open.discard(self._sid)

    def result_block(self) -> ToolResultBlock:
        """The AI's tool result for the person's answer; the answer goes to the
        card-decision audit like every approval card's (never blocks the answer)."""
        record_card_decision(self._sid, self._tu.name, None, audit_outcome(self.decision))
        return answer_block(self._sid, self._tu.tool_use_id, self.decision)


def audit_outcome(decision: dict | None) -> str:
    """The card-decision audit's word for the person's answer to the plan card."""
    action = (decision or {}).get("action")
    return {"accept": "accepted", "steer": "steered", "deny": "denied"}.get(action, "interrupted")


def _reset_for_tests() -> None:
    """Internal test hook. Do NOT call from production code."""
    with _open_lock:
        _open.clear()
