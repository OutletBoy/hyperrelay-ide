"""
plan_mode_state.py -- thread-safe per-session registry for HyperRelay plan mode.

Plan mode is a short-lived operating mode in which the model is drafting
strategy rather than executing changes. While it is active for a session,
the permission engine refuses tools that would mutate the filesystem for
that session. Entering plan mode is idempotent: the first reason wins until
exit() is called for the same session.

Each session is identified by a string session_id. Sessions are fully
independent: activating plan mode for session A has no effect on session B.

C2 F2 single-source note: the plan-active TRUTH now lives in mode_state (the
C2 mode broker); ``is_active`` is a pure read-through of
``mode_state.get_mode()=="plan"`` (ADR-026 single-source). The enter/exit/
snapshot reason-registry below is retained as a DIAGNOSTIC store (the entry
reason + timestamp surfaced in the activity panel); it no longer gates writes.
"""

from __future__ import annotations

import dataclasses
import threading
from datetime import datetime, timezone
from typing import Optional

__all__ = ["PlanModeSnapshot", "enter", "exit", "is_active", "snapshot"]


@dataclasses.dataclass(frozen=True)
class PlanModeSnapshot:
    reason: str
    entered_at: datetime


_sessions: dict[str, PlanModeSnapshot] = {}
_registry_lock = threading.Lock()


def enter(session_id: str, reason: str) -> PlanModeSnapshot:
    """Activate plan mode for *session_id* with *reason*. Idempotent -- first reason wins."""
    with _registry_lock:
        if session_id not in _sessions:
            _sessions[session_id] = PlanModeSnapshot(
                reason=reason or "",
                entered_at=datetime.now(timezone.utc),
            )
        return _sessions[session_id]


def exit(session_id: str) -> bool:
    """Deactivate plan mode for *session_id*. Returns True if it was active, False otherwise."""
    with _registry_lock:
        was_active = session_id in _sessions
        _sessions.pop(session_id, None)
        return was_active


def is_active(session_id: str) -> bool:
    """C2 F2: SINGLE SOURCE -- plan-active is derived from the live mode broker, not a
    parallel store. (The enter()/exit()/snapshot() reason-registry below is diagnostic
    only; the gate truth is mode_state.)"""
    from server.engine_rebuild import mode_state
    return mode_state.get_mode(session_id) == "plan"


def snapshot(session_id: str) -> Optional[PlanModeSnapshot]:
    with _registry_lock:
        return _sessions.get(session_id)


def _reset_for_tests(session_id: str = "") -> None:
    """Internal test hook. Do NOT call from production code.

    When session_id is empty string (default), clears ALL sessions.
    When session_id is non-empty, clears only that session.
    """
    with _registry_lock:
        if session_id:
            _sessions.pop(session_id, None)
        else:
            _sessions.clear()
