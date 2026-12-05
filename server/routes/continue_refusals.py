"""
Continue Refusals -- why a Continue is refused, in words
========================================================
keypool-c1g item 6 (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-
c1g-continue-server-tidy.md). Moved out of ``chat_history_writer`` (sec-9:
the writer was at 700 lines) unchanged but for ``model_changed`` (item 10);
the writer re-exports every name, so callers do not change.

* ``CONTINUE_REFUSALS`` -- each refusal's reason and the words the person
  reads (keypool-c1d, c1f, c1f-fix, c1g).
* ``continue_refusal`` -- the refusal body for one reason.
* ``CONTINUE_REFUSAL_STATUS`` / ``refusal_status`` -- the one table that
  decides each refusal's HTTP status (keypool-c1f fold 4).

Imports nothing from the server, so the writer and the parser both read it
without a cycle.
"""
from __future__ import annotations

from typing import Any

__all__ = ["CONTINUE_REFUSALS", "CONTINUE_REFUSAL_STATUS", "continue_refusal", "refusal_status"]

#: Why a Continue is refused, in words the person can act on.
CONTINUE_REFUSALS = {
    "not_found": "This reply is no longer in the chat, so it cannot be continued. "
                 "Send your message again to start over.",
    "error_entry": "This is an error notice, not a reply, so there is nothing to continue. "
                   "Send your message again to start over.",
    "not_last": "Only the last reply in a chat can be continued. Send your message again to "
                "ask it afresh.",
    "other_agent": "Another agent wrote this reply. Switch to that agent to continue it, or "
                   "send your message again.",
    "busy": "This reply is already being continued. Wait for it to finish.",
    "unfinished": "This reply is not paused: it is still being written, or it was cut off. "
                  "Send your message again to start over.",
    "finished": "This reply already finished, so there is nothing to continue. Send a new "
                "message to go on.",
    "old_reply": "This reply was paused by an older version and cannot be continued; send your "
                 "question again.",
    "tools_changed": "This agent's tools or provider changed since the reply paused, so it cannot "
                     "be continued. Send your question again to start over.",
    "no_question": "There is no message before this reply to continue from. Send your message "
                   "again to start over.",
    "no_pool": "This model no longer sends through a key pool, so this reply cannot be "
               "continued. Send your message again to start over.",
    "tool_limit": "This reply used all of its tool steps, so it cannot go on. Send your question "
                  "again to start a new reply.",
    "settings_changed": "This agent's settings changed since the reply paused (its thinking is "
                        "now on), so it cannot go on. Send your question again.",
    # keypool-c1g item 10: the refusal names the paused model where the card
    # saved it (``stream_request_continue.model_changed``); these words stand
    # where it cannot.
    "model_changed": "This agent now uses a different model from the one this reply paused on, "
                     "so it cannot go on. Switch the agent back to that model to continue it, or "
                     "send your question again.",
}


def continue_refusal(reason: str) -> dict[str, Any]:
    """The refusal body for ``reason`` (a ``CONTINUE_REFUSALS`` key)."""
    return {"error": "continue_refused", "field": "continue_of", "reason": reason,
            "message": CONTINUE_REFUSALS[reason]}


#: keypool-c1f fold 4: the one table that decides every Continue refusal's
#: status, for the parser's read-only check and the locked claim alike -- the
#: reply gone is 404; every other refusal (and ``key_removed``, whose words
#: name the pool) is a conflict with the chat as it is now, 409, so a second
#: device gets the same answer whoever checks first. Derived from
#: ``CONTINUE_REFUSALS``, so a new refusal is 409 unless it is listed here.
CONTINUE_REFUSAL_STATUS = {reason: 409 for reason in (*CONTINUE_REFUSALS, "key_removed")}
CONTINUE_REFUSAL_STATUS["not_found"] = 404


def refusal_status(body: Any) -> int:
    """The HTTP status of a refused stream request: a Continue refusal by the
    table, anything else (a malformed request) 400."""
    if isinstance(body, dict) and body.get("error") == "continue_refused":
        return CONTINUE_REFUSAL_STATUS.get(body.get("reason"), 409)
    return 400
