"""stop_broker.py -- the per-chat Stop signal, kept as a thin shim over turn_cancel.

Root cause this module first fixed (Epic A / interrupt-path-fix): the Rebuild
engine had NO explicit stop signal; a Stop was detectable only as a client
disconnect on a write, so a reply streamed to its end and "saved complete".

stopall-a (docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md,
plan check fold 1): the signal is now the TURN's cancel token
(``turn_cancel``). This module keeps its three functions so every caller and
test keeps working, with these meanings:

* ``set_stop(session)`` cancels every live turn of that chat AND leaves a
  pending flag (for a caller that runs without a registered turn). Returns
  the turn ids it cancelled.
* ``is_stopped(session)`` is True when the current turn of that chat is
  cancelled, or -- no turn registered for it -- the pending flag is set. A new
  turn (``turn_cancel.begin``) drops the pending flag, so it never inherits
  an old Stop.
* ``clear_stop(session)`` drops the pending flag only; it never un-cancels a
  live turn.

Keyed by the resolved session id (the stream pump and the /stop route both
derive it via ``_resolve_session_id``).
"""
from __future__ import annotations

from server.engine_rebuild import turn_cancel


def set_stop(session_id: str) -> list[str]:
    """Stop every live turn of *session_id*; leave the pending flag. Returns
    the turn ids this call cancelled (empty: nothing was running)."""
    cancelled = turn_cancel.cancel_chat(session_id)
    turn_cancel.mark_pending(session_id)
    return cancelled


def is_stopped(session_id: str) -> bool:
    """True if the current turn of *session_id* is cancelled, or no turn is
    registered for it and a Stop is pending. Unknown sessions: False."""
    token = turn_cancel.current(session_id)
    if token is not None:
        return token.cancelled
    return turn_cancel.pending(session_id)


def clear_stop(session_id: str) -> None:
    """Drop the pending flag of *session_id* (no-op if absent). A live turn's
    Stop is never undone here."""
    turn_cancel.clear_pending(session_id)
