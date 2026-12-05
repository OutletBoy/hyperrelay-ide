"""mode_state.py -- thread-safe per-session current-interaction-mode registry.

Holds each session's CURRENT chat mode. Unlike SessionPermConfig (frozen, built
once per request), this broker is mutable and read LIVE inside the permission
engine, so a mode change during a stream takes effect at the NEXT tool decision
(AXIS-2). Structurally cloned from plan_mode_state.py. Sessions are independent:
setting a mode for session A has no effect on session B.

Written from the HTTP request thread (the /set-mode route, the per-request seed)
and from the streaming pump thread (the plan tools), read from the pump thread
(check_permission) -- the threading.Lock makes that safe, matching the
plan_mode_state / stop_broker discipline.

toolsfirst S5 (planexit): the registry also remembers WHO set the mode, so the AI
can enter plan mode itself without the page's next request silently undoing it:

- ``set_mode``        -- the person's own live switch (the /set-mode route).
- ``seed_from_page``  -- each request's page mode. It replaces a mode the AI set
                         only when the person changed the selector since. The page
                         sends a person-change counter (``{"page", "seq"}``), bumped
                         only by the person's own selector commit; a counter that rose
                         is the person's change, a new mode word alone never is (fix-1:
                         a stale second device or another window cannot end plan mode).
                         A request with no counter compares the mode word as before.
- ``enter_plan``      -- the AI's enter_plan_mode; saves the mode it left. Refused where
                         the chat's mode allows less than plan does (derived from
                         mode_policy.availability_tiers): plan mode never widens.
- ``leave_plan``      -- the person's Approve on the plan card; returns to the saved
                         mode (else the mode before plan the page last committed, else
                         the default) and never to a mode that needs the person's typed
                         consent on every entry (``CONSENT_MODES``).

Guide: docs/Master-Project-Guide/rebuild/backend/plan-exit.md.
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from server.engine_rebuild.mode_policy import availability_tiers, normalize_interaction_mode

__all__ = [
    "set_mode", "get_mode", "clear", "seed_from_page", "seed_preview",
    "enter_plan", "approve_target", "leave_plan", "describe", "unattended",
    "CONSENT_MODES", "UNATTENDED_MODES",
]

_DEFAULT_MODE = "code"
_PLAN = "plan"

# The modes only the person may enter, each time, with their typed consent
# (bypass: the per-entry consent modal and the /set-mode `consent` field). The
# plan card's Approve never returns to one of these; it returns to the default.
CONSENT_MODES = frozenset({"bypass"})

# The modes that run with nobody watching: a card there waits for no one, so the plan
# card is refused (exit_plan_mode). Closed set: heartbeat is the one unattended mode
# (mode_policy: "heartbeat is fully UNATTENDED"); a new one joins it here.
UNATTENDED_MODES = frozenset({"heartbeat"})

# Who set a session's current mode.
_BY_PERSON = "person"   # the live selector switch
_BY_PAGE = "page"       # a request's page mode
_BY_AI = "ai"           # the AI's enter_plan_mode, or its plan approved on the card

_sessions: dict[str, str] = {}
_setter: dict[str, str] = {}
_page_seen: dict[str, str] = {}        # the last mode the page sent
_before_plan: dict[str, str] = {}      # the last non-plan mode the page committed
_saved: dict[str, str] = {}            # the mode the AI left when it entered plan
# Every page's last person-change count (page id -> seq), across chats: a pick made in
# one chat is not news in the next. Bounded; the longest-quiet page is forgotten first.
_page_marks: "OrderedDict[str, int]" = OrderedDict()
_MAX_PAGES = 512
_MAX_PAGE_ID = 64
_registry_lock = threading.Lock()


def _mark(raw) -> tuple[str, int] | None:
    """A request's person-change counter as (page, seq); None when absent or torn."""
    if not isinstance(raw, dict):
        return None
    page, seq = raw.get("page"), raw.get("seq")
    if not isinstance(page, str) or not page or len(page) > _MAX_PAGE_ID:
        return None
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return None
    return page, seq


def _moved(mark: tuple[str, int]) -> bool:
    """True when the person picked a mode on that page since it last told us (lock held)."""
    page, seq = mark
    return seq > _page_marks.get(page, 0)


def _remember(mark: tuple[str, int]) -> None:
    page, seq = mark
    _page_marks[page] = max(seq, _page_marks.get(page, 0))
    _page_marks.move_to_end(page)
    while len(_page_marks) > _MAX_PAGES:
        _page_marks.popitem(last=False)


def _page_told(session_id: str, canonical: str) -> None:
    """Record that the page committed *canonical* (callers hold the lock)."""
    _page_seen[session_id] = canonical
    if canonical != _PLAN:
        _before_plan[session_id] = canonical


def set_mode(session_id: str, mode: str) -> str:
    """The person's own change. Returns the stored canonical mode."""
    canonical = normalize_interaction_mode(mode)
    with _registry_lock:
        _sessions[session_id] = canonical
        _setter[session_id] = _BY_PERSON
        _saved.pop(session_id, None)
        _page_told(session_id, canonical)
        return canonical


def get_mode(session_id: str) -> str:
    """The current mode for *session_id*, or the safe default ('code') when unset."""
    with _registry_lock:
        return _sessions.get(session_id, _DEFAULT_MODE)


def _seed_result(session_id: str, raw, mark) -> tuple[str, bool]:
    """(the mode a request seeds, whether the AI's mode is kept). Callers hold the lock."""
    canonical = normalize_interaction_mode(raw)
    if raw is None:   # no mode in the request: as before this slice, the safe default
        return canonical, False
    current = _sessions.get(session_id)
    if current == canonical:
        return canonical, _setter.get(session_id) == _BY_AI
    if _setter.get(session_id) == _BY_AI:
        if mark is not None and not _moved(mark):
            return current, True   # the person has not picked a mode on that page since
        if mark is None and canonical == _page_seen.get(session_id):
            return current, True   # no counter: the page's word has not changed
    return canonical, False


def seed_preview(session_id: str, raw, change=None) -> str:
    """The mode ``seed_from_page`` would set, changing nothing (the offered tools read it)."""
    with _registry_lock:
        return _seed_result(session_id, raw, _mark(change))[0]


def seed_from_page(session_id: str, raw, change=None) -> str:
    """Seed the session from a request's page mode and person-change counter (*change*:
    ``{"page": str, "seq": int}``, or None). Returns the mode now in effect."""
    with _registry_lock:
        mark = _mark(change)
        mode, ai_kept = _seed_result(session_id, raw, mark)
        if mark is not None:
            _remember(mark)
        if raw is not None:
            _page_told(session_id, normalize_interaction_mode(raw))
        if not ai_kept:
            _sessions[session_id] = mode
            _setter[session_id] = _BY_PAGE
            if mode != _PLAN:
                _saved.pop(session_id, None)
        return mode


def enter_plan(session_id: str) -> tuple[str, str]:
    """The AI asks for plan mode. Returns (outcome, mode):

    ``("entered", left)`` -- plan mode is on; *left* is saved for the Approve;
    ``("already", "plan")`` -- it was on; nothing saved is overwritten;
    ``("person_chose", mode)`` -- the person switched the selector during this reply,
    and their last change wins: the mode stays *mode*;
    ``("narrower", mode)`` -- *mode* allows less than plan mode does (a talk mode, or
    heartbeat), so plan mode would widen what the person allowed: the mode stays.
    """
    with _registry_lock:
        current = _sessions.get(session_id, _DEFAULT_MODE)
        if current == _PLAN:
            return "already", _PLAN
        if _setter.get(session_id) == _BY_PERSON:
            return "person_chose", current
        if not availability_tiers(_PLAN) <= availability_tiers(current):
            return "narrower", current
        _saved[session_id] = current
        _sessions[session_id] = _PLAN
        _setter[session_id] = _BY_AI
        return "entered", current


def _target(session_id: str) -> tuple[str, str]:
    """(the mode Approve returns to, the consent mode it will not restore or "")."""
    wanted = _saved.get(session_id) or _before_plan.get(session_id) or _DEFAULT_MODE
    if wanted in CONSENT_MODES:
        return _DEFAULT_MODE, wanted
    if wanted == _PLAN:
        return _DEFAULT_MODE, ""
    return wanted, ""


def approve_target(session_id: str) -> tuple[str, str]:
    """What the plan card's Approve would do now: (return mode, held consent mode or "")."""
    with _registry_lock:
        return _target(session_id)


def leave_plan(session_id: str) -> tuple[str, str, bool]:
    """The person approved the plan. Returns (mode now, held consent mode or "", changed).

    If the person already left plan mode with their own selector while the card
    waited, their choice stands and nothing changes."""
    with _registry_lock:
        current = _sessions.get(session_id, _DEFAULT_MODE)
        if current != _PLAN:
            return current, "", False
        target, held = _target(session_id)
        _sessions[session_id] = target
        _setter[session_id] = _BY_AI
        _saved.pop(session_id, None)
        return target, held, True


def describe(session_id: str) -> tuple[str | None, str]:
    """(the session's mode, or None when unknown; who set it: "person", "page", "ai" or "")."""
    with _registry_lock:
        return _sessions.get(session_id), _setter.get(session_id, "")


def unattended(session_id: str) -> bool:
    """True when nobody is there to answer a card: the session's mode, or the mode its
    last request was sent in, is unattended (a heartbeat run keeps an AI plan mode)."""
    with _registry_lock:
        return (_sessions.get(session_id) in UNATTENDED_MODES
                or _page_seen.get(session_id) in UNATTENDED_MODES)


def clear(session_id: str) -> bool:
    """Forget *session_id*'s mode. Returns True if it had one, False otherwise."""
    with _registry_lock:
        was_set = session_id in _sessions
        for store in (_sessions, _setter, _page_seen, _before_plan, _saved):
            store.pop(session_id, None)
        return was_set


def _reset_for_tests(session_id: str = "") -> None:
    """Internal test hook. Do NOT call from production code.

    Empty session_id (default) clears ALL sessions; non-empty clears only that one.
    """
    with _registry_lock:
        for store in (_sessions, _setter, _page_seen, _before_plan, _saved):
            if session_id:
                store.pop(session_id, None)
            else:
                store.clear()
        if not session_id:
            _page_marks.clear()
