# server/engine_rebuild/confinement/audit_hooks.py
"""User-consent audit writers -- the single home for recording CONSENT EVENTS on
the per-session audit stream.

SINGLE RESPONSIBILITY: turn a consent event into one audit line. Two events
qualify -- the user resolving an approval card (`record_card_decision`) and the
user naming a path in their own message, which IS the grant (`record_pointed_grant`).
Both widen or close a confinement boundary by human authority, and both need the
same forensic treatment; neither belongs to the classifier or to the session loop
that happens to fire it.

SCOPE, PRECISELY (T1-R1 CQ observation, 2026-07-24): "single home" means the
consent-EVENT writers -- pure observers that only describe what the human chose.
It does NOT mean every audit write in the codebase. `_apply_grant_on_accept`
(agent_runner) deliberately stays where it is and keeps writing its own
`grant_applied` line: it MINTS the grant, and a mutation belongs on the grant
path, not inside an audit module. Audit surfaces observe; they do not mutate.

WHY IT SITS HERE (sec.9 Extraction Mandate): the two writers were born inside
`permission_engine.py` (1447 lines -- ~45% past the hard ceiling) and
`agent_runner.py`. Adding a standalone feature to a file already over the ceiling
requires extracting the touched logic first, and an agent may not self-exempt.
Housing them with the audit stream they write to keeps both engine modules from
growing, and gives consent-event auditing one place to evolve.

POSTURE -- every writer here is BEST-EFFORT / NEVER-RAISE (lens 6): an audit
failure must never block or alter the decision (or the grant) it records.
Recording a deny can never change the deny. Engine imports are deferred inside
each function (as they were at their original sites) so this module stays free of
import cycles with `tool_dispatcher` / `mode_state`.
"""
from __future__ import annotations

import logging

_log = logging.getLogger(__name__)


def record_pointed_grant(session_id: str, path: str) -> None:
    """Record a POINTED grant on the audit stream (spec Half A2). Pointing
    widens the jail for the whole session with no card and no click, and it
    never routes through the accept path -- so before this it left NO forensic
    record, and the decision-history panel would show a standing grant with no
    corresponding event. Best-effort/never-raise (lens 6): auditing must never
    break pointing."""
    try:
        from server.engine_rebuild.tool_dispatcher import _get_audit_log
        from server.engine_rebuild import mode_state
        log = _get_audit_log()
        if log is None:
            return
        log.record(
            session_id,
            mode=mode_state.get_mode(session_id),
            tool_name="(pointed)",
            tier="ASK_USER",
            never_auto=False,
            promoted=False,
            reason="user named this path in their message -- pointing IS the grant",
            resolved_path=path,
            grant_applied="reach:session",
            decision_outcome="granted:pointed",
        )
    except Exception:
        _log.warning("pointed-grant audit record failed", exc_info=True)


def record_card_decision(session_id: str, tool_name: str, card_entry, outcome: str) -> None:
    """Record the USER'S resolution of an approval card (accept / deny / steer /
    interrupt) on the audit stream. Before this, only the CARD event and
    grant-bearing accepts were recorded -- a Deny left no trace at all, so the
    history could not answer "what did I decide?". Best-effort, like every audit
    call (lens 6): an audit failure must never block or alter the decision it
    records. ``card_entry`` is the pre-execute ASK_USER DispatchLogEntry (the
    accept path rebinds ``log_entry`` to the post-execute one, so the caller
    captures the card row first)."""
    try:
        from server.engine_rebuild.tool_dispatcher import _get_audit_log
        from server.engine_rebuild import mode_state
        log = _get_audit_log()
        if log is None:
            return
        log.record(
            session_id,
            mode=mode_state.get_mode(session_id),
            tool_name=tool_name,
            tier="ASK_USER",
            never_auto=bool(getattr(card_entry, "decision_never_auto", False)),
            promoted=False,
            reason=f"user resolved the approval card: {outcome}",
            resolved_path=getattr(card_entry, "decision_resolved_path", None),
            decision_outcome=outcome,
        )
    except Exception:
        _log.warning("decision audit record failed", exc_info=True)
