"""auto_walls.py -- single seam, pause counters, and person-request reader for auto mode (R2-R6, ADR-177).

In auto mode: (a) BLOCK stays BLOCK; (b) bypass's walls refuse plainly through the
ONE wall check both modes call (`bypass_walls.wall_outcome`, the home-key zone
included), while unnamed/unclassified tools still card; a call whose effect step
failed is never promoted (H5); (c) in-project reads and in-project edits outside
protected folders run at once with no reviewer call (derived from
`mode_policy.tool_tier` and `protected_paths.is_protected_path`, never copied
lists; no git shortcut), while outside or unplaceable reads go to the reviewer;
(d) everything else -- never_auto included -- runs only after the reviewer allows it
(R1), never unreviewed.

Per-session pause counters (R3: 3 blocks in a row or 20 in a chat) share
`auto_blocked._LOCK` so recording a block and advancing counters are atomic, are
cleared when a chat is deleted (`chat_gc.gc_deleted_chat` -> `clear_session`), and
evict only the oldest UNPAUSED session when over `_MAX_AUTO_SESSIONS` (going over
the cap rather than unpausing a paused chat, J5). Person-request construction (R5,
J1) uses ONLY `permission_engine.config.user_turn_text` plus any mid-turn steers
delivered via `SteerDelivered`, newest last, cut at 2,000 chars keeping the newest
text -- never mining `config.messages` or guessing chat files on disk.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
import os
from typing import Any, Callable, Iterator, Optional

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import auto_blocked, bypass_walls, protected_paths
from server.engine_rebuild.confinement.audit_log import _scrub as _scrub_text
from server.engine_rebuild.confinement.bypass_delete_wall import working_dir as _working_dir
from server.engine_rebuild.confinement.path_spelling import plain_spelling, resolve_plain
from server.engine_rebuild.confinement.reach import is_under
from server.engine_rebuild.mode_policy import (
    RELAY_TOOL_NAMES, Tier, UNGATED_CONTROL_TOOLS, approval_posture, tool_tier,
)

_log = logging.getLogger(__name__)

__all__ = [
    "AUTO_PAUSE_STREAK_LIMIT", "AUTO_PAUSE_TOTAL_LIMIT", "AUTO_PAUSE_PREFIX",
    "PERSON_REQUEST_CHAR_LIMIT", "AUTO_REVIEWER_OFF_REASON", "NO_PERSON_MESSAGE_LABEL",
    "PROTECTED_PROJECT_FOLDERS", "BlockRecordResult",
    "is_auto_mode", "apply_auto_yolo", "needs_auto_review", "is_everyday_auto_work",
    "is_unnamed_tool", "consume_approved_pass_for_review", "pre_review",
    "format_auto_block_reason", "format_pause_reason", "make_pause_card",
    "record_auto_block", "record_auto_allow", "is_auto_paused", "current_pause_reason",
    "pause_counts", "answer_pause_card", "clear_session",
    "extract_steer_text", "build_person_request", "turn_steers_context",
    "resolve_turn_person_request", "format_person_request", "_reset_for_tests",
]

AUTO_PAUSE_STREAK_LIMIT = 3
AUTO_PAUSE_TOTAL_LIMIT = 20
AUTO_PAUSE_PREFIX = "Auto mode paused:"
PERSON_REQUEST_CHAR_LIMIT = 2000
_MAX_AUTO_SESSIONS = 256

AUTO_REVIEWER_OFF_REASON = "Auto mode needs the reviewer to decide this; it is off in Settings."
NO_PERSON_MESSAGE_LABEL = "no request from the person"

# Workspace-relative IDE/VCS dot-folders that require reviewer approval in auto mode,
# sitting directly beside protected_paths.is_protected_path (relay safety-state files)
# and bypass_walls.path_hits_protected_or_relay (tied together by parity test).
PROTECTED_PROJECT_FOLDERS = frozenset({
    ".git", ".vscode", ".idea", ".claude", ".hyperrelay", ".hyperrelay-shared", ".pinpals",
})


@dataclasses.dataclass
class _AutoSessionState:
    streak: int = 0
    total: int = 0
    next_total_limit: int = AUTO_PAUSE_TOTAL_LIMIT
    paused: bool = False
    pause_count: int = 0
    pause_limit_label: str = ""
    last_block_reason: str = ""


@dataclasses.dataclass(frozen=True)
class BlockRecordResult:
    entry: auto_blocked.BlockedAction
    streak: int
    total: int
    paused: bool
    pause_reason: str = ""


_SESSIONS: dict[str, _AutoSessionState] = {}
_PASS_CONSUMED_FOR_CALL: contextvars.ContextVar[Optional[tuple[str, str]]] = (
    contextvars.ContextVar("auto_pass_consumed", default=None)
)
_TURN_STEERS: contextvars.ContextVar[tuple[str, ...]] = (
    contextvars.ContextVar("auto_turn_steers", default=())
)


def is_auto_mode(session_id: str) -> bool:
    """True only when *session_id*'s live stored mode is 'auto'."""
    if not session_id or not isinstance(session_id, str):
        return False
    raw = mode_state.get_mode(session_id)
    return isinstance(raw, str) and raw.strip().lower() == "auto"


def format_auto_block_reason(reason: str, category: str = "") -> str:
    """Model-facing refusal text when auto mode's reviewer blocks an action (R1)."""
    scrubbed = _scrub_text(reason or "").strip() or "no reason given"
    cat = (category or "reviewer_block").strip()
    return (
        f"Auto mode's reviewer blocked this: {scrubbed} [{cat}]. "
        "The person can approve it under Recently blocked."
    )


def format_pause_reason(count: int, limit_label: str, last_reason: str = "") -> str:
    """Card text when auto mode pauses after consecutive or session blocks (R3, H8)."""
    base = (
        f"{AUTO_PAUSE_PREFIX} the reviewer blocked {count} actions ({limit_label}). "
        "Approve or refuse this one; auto resumes after."
    )
    clean = _scrub_text(last_reason or "").strip()
    if not clean:
        return base
    return f"{base} Last reason: {clean}"


def make_pause_card(session_id: str, decision: Any, *, reason: str = "") -> Any:
    """Single constructor for an auto-mode pause card (H8)."""
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    return PermissionDecision(
        tier=PermissionTier.ASK_USER,
        reason=reason or current_pause_reason(session_id),
        resolved_path=getattr(decision, "resolved_path", None),
        never_auto=True,
    )


def _get_session_state(session_id: str) -> _AutoSessionState:
    """Return or create *session_id*'s state (caller holds auto_blocked._LOCK).

    When over _MAX_AUTO_SESSIONS, evicts the oldest UNPAUSED session; if every
    session is paused, the table goes over the cap so a paused chat never
    silently unpauses (J5).
    """
    sid = str(session_id or "")
    st = _SESSIONS.get(sid)
    if st is not None:
        _SESSIONS[sid] = _SESSIONS.pop(sid)
        return st
    st = _AutoSessionState()
    _SESSIONS[sid] = st
    while len(_SESSIONS) > _MAX_AUTO_SESSIONS:
        victim = next((k for k, v in _SESSIONS.items() if k != sid and not v.paused), None)
        if victim is None:
            break
        _SESSIONS.pop(victim, None)
        auto_blocked.clear_session(victim)
    return st


def record_auto_block(
    session_id: str,
    tool_name: str,
    params: Any,
    *,
    reason: str,
    category: str = "",
    effect_set: Any = None,
) -> BlockRecordResult:
    """Record a reviewer block in auto_blocked AND increment pause counters under ONE lock."""
    sid = str(session_id or "")
    with auto_blocked._LOCK:
        entry = auto_blocked.record_block(
            sid, tool_name, params, reason=reason, category=category, effect_set=effect_set,
        )
        st = _get_session_state(sid)
        st.streak += 1
        st.total += 1
        st.last_block_reason = entry.reason
        pause_reason = ""
        if st.total >= st.next_total_limit:
            st.paused = True
            st.pause_count = st.total
            st.pause_limit_label = f"{st.total} this chat"
            pause_reason = format_pause_reason(
                st.pause_count, st.pause_limit_label, st.last_block_reason,
            )
        elif st.streak >= AUTO_PAUSE_STREAK_LIMIT:
            st.paused = True
            st.pause_count = st.streak
            st.pause_limit_label = f"{AUTO_PAUSE_STREAK_LIMIT} in a row"
            pause_reason = format_pause_reason(
                st.pause_count, st.pause_limit_label, st.last_block_reason,
            )
        return BlockRecordResult(
            entry=entry, streak=st.streak, total=st.total,
            paused=st.paused, pause_reason=pause_reason,
        )


def record_auto_allow(session_id: str) -> None:
    """Reset the consecutive-block streak after a reviewer allow (R3)."""
    with auto_blocked._LOCK:
        st = _SESSIONS.get(str(session_id or ""))
        if st is not None:
            st.streak = 0


def is_auto_paused(session_id: str) -> bool:
    with auto_blocked._LOCK:
        st = _SESSIONS.get(str(session_id or ""))
        return bool(st and st.paused)


def current_pause_reason(session_id: str) -> str:
    with auto_blocked._LOCK:
        st = _SESSIONS.get(str(session_id or ""))
        if not st or not st.paused:
            return ""
        return format_pause_reason(st.pause_count, st.pause_limit_label, st.last_block_reason)


def pause_counts(session_id: str) -> dict[str, Any]:
    with auto_blocked._LOCK:
        st = _SESSIONS.get(str(session_id or ""))
        if st is None:
            return {"streak": 0, "total": 0, "paused": False}
        return {"streak": st.streak, "total": st.total, "paused": st.paused}


def answer_pause_card(session_id: str, *, action: str = "accept", source: str = "user") -> bool:
    """Resume auto mode when the person answers a pause card (either way).

    Only genuine user answers (source == 'user') are accepted; a tool result
    or prompt injection claiming approval is ignored and returns False.
    """
    if source != "user" or action not in ("accept", "deny", "steer"):
        return False
    with auto_blocked._LOCK:
        st = _SESSIONS.get(str(session_id or ""))
        if st is None or not st.paused:
            return False
        if st.total >= st.next_total_limit:
            st.next_total_limit = st.total + AUTO_PAUSE_TOTAL_LIMIT
        st.paused = False
        st.streak = 0
        st.pause_count = 0
        st.pause_limit_label = ""
        st.last_block_reason = ""
        return True


def clear_session(session_id: str) -> None:
    """Drop per-chat pause counters and Recently Blocked state on chat close/delete (H9)."""
    sid = str(session_id or "")
    if not sid:
        return
    with auto_blocked._LOCK:
        _SESSIONS.pop(sid, None)
        auto_blocked.clear_session(sid)


def is_unnamed_tool(effect_set: Any) -> bool:
    """True for unnamed or unclassified tools that must stay carded in auto mode."""
    tname = (getattr(effect_set, "tool_name", "") or "").strip().lower()
    if not tname:
        return True
    return (
        tname not in RELAY_TOOL_NAMES
        and tname not in UNGATED_CONTROL_TOOLS
        and tool_tier(tname) is None
    )


def _workspace_root_for(effect_set: Any = None, workspace_root: str = "") -> str:
    if workspace_root:
        return workspace_root
    from_es = _working_dir(effect_set) if effect_set is not None else None
    return from_es or ""


def _is_in_project(raw_path: str, workspace_root: str) -> bool:
    if not raw_path or not workspace_root:
        return False
    try:
        plain = plain_spelling(str(raw_path))
        if plain is None:
            return False
        res_p = os.path.normcase(str(resolve_plain(plain)))
        res_ws = os.path.normcase(str(resolve_plain(workspace_root)))
        return res_p == res_ws or is_under(res_p, res_ws)
    except Exception:
        return False


def _hits_protected_folder(raw_path: str, workspace_root: str = "") -> bool:
    if not raw_path:
        return False
    try:
        if protected_paths.is_protected_path(raw_path) or bypass_walls.path_hits_protected_or_relay(raw_path):
            return True
        plain = plain_spelling(str(raw_path))
        if plain is None:
            return True
        resolved = resolve_plain(plain)
        parts = [p.lower() for p in resolved.parts]
        if workspace_root:
            try:
                parts = [p.lower() for p in resolved.relative_to(resolve_plain(workspace_root)).parts]
            except ValueError:
                pass
        return any(seg in PROTECTED_PROJECT_FOLDERS for seg in parts)
    except Exception:
        return True


def _is_oversized_source(tool_name: str, params: Any) -> bool:
    if not params:
        return False
    from server.engine_rebuild.confinement.a3_client import (
        A3_SOURCE_CHAR_LIMIT, extract_reviewable_source,
    )
    src = extract_reviewable_source(tool_name, params)
    return bool(src and len(src) > A3_SOURCE_CHAR_LIMIT)


def _is_everyday_work(
    decision: Any, effect_set: Any, tool: Any, call: tuple[str, dict], workspace_root: str,
) -> bool:
    """R2(c): in-project reads and in-project edits outside protected folders (H7: via tool_tier)."""
    if getattr(decision, "never_auto", False) or (tool is not None and getattr(tool, "requires_approval", False)):
        return False
    tname = bypass_walls.call_tool_name(tool, effect_set, call)
    if not tname:
        return False
    if tname in RELAY_TOOL_NAMES or tname in UNGATED_CONTROL_TOOLS:
        return True

    effects = ()
    if effect_set is not None:
        if getattr(effect_set, "resolution_incomplete", False) or getattr(effect_set, "hosts", ()):
            return False
        effects = getattr(effect_set, "effects", ()) or ()
        if any(getattr(e, "effect_class", "") == "DELETE" for e in effects):
            return False
        if getattr(effect_set, "analysis_skipped", False):
            return False

    tier = tool_tier(tname)
    if tier is Tier.READ:
        paths = [str(e.path) for e in effects if getattr(e, "path", None)]
        res_path = getattr(decision, "resolved_path", None)
        if res_path:
            paths.append(str(res_path))
        return bool(paths and workspace_root and all(_is_in_project(p, workspace_root) for p in paths))

    if tier is Tier.EDIT:
        paths = [str(e.path) for e in effects if getattr(e, "effect_class", "") == "WRITE" and getattr(e, "path", None)]
        res_path = getattr(decision, "resolved_path", None)
        if res_path and str(res_path) not in paths:
            paths.append(str(res_path))
        if not paths:
            return False
        if workspace_root:
            return all(_is_in_project(p, workspace_root) and not _hits_protected_folder(p, workspace_root) for p in paths)
        if (getattr(decision, "card_kind", "") or "").lower() == "reach":
            return False
        if "outside" in (getattr(decision, "reason", "") or "").lower():
            return False
        return all(not _hits_protected_folder(p) for p in paths)

    is_ro_shell = getattr(getattr(decision, "tier", None), "name", "") == "SAFE_AUTO"
    if is_ro_shell and tier is Tier.EXECUTE:
        if _is_oversized_source(tname, call[1]):
            return False
        for rr in getattr(effect_set, "recursive_reads", ()) or ():
            root = getattr(rr, "root", None) or getattr(rr, "path", None)
            if not root or not _is_in_project(str(root), workspace_root):
                return False
        non_cwd = [str(e.path) for e in effects if getattr(e, "source", "") != "cwd" and getattr(e, "path", None)]
        if non_cwd and (not workspace_root or not all(_is_in_project(p, workspace_root) for p in non_cwd)):
            return False
        return True
    return False


def is_everyday_auto_work(
    effect_set: Any, pre_decision: Any, final_decision: Any,
    *, session_id: str = "", tool_input: Optional[dict] = None, workspace_root: str = "",
) -> bool:
    ws = _workspace_root_for(effect_set, workspace_root)
    tname = (getattr(effect_set, "tool_name", "") or "").strip().lower()
    call = (tname, tool_input if isinstance(tool_input, dict) else {})
    return _is_everyday_work(pre_decision, effect_set, None, call, ws)


def _is_outside_or_unplaceable_read(effect_set: Any, workspace_root: str) -> bool:
    if effect_set is None:
        return False
    if getattr(effect_set, "resolution_incomplete", False):
        return True
    for rr in getattr(effect_set, "recursive_reads", ()) or ():
        root = getattr(rr, "root", None) or getattr(rr, "path", None)
        if not root or (workspace_root and not _is_in_project(str(root), workspace_root)):
            return True
    if not workspace_root:
        return False
    effects = getattr(effect_set, "effects", ()) or ()
    read_paths = [str(e.path) for e in effects if getattr(e, "effect_class", "") == "READ" and getattr(e, "path", None)]
    return bool(read_paths and not all(_is_in_project(p, workspace_root) for p in read_paths))


def needs_auto_review(
    effect_set: Any, pre_decision: Any, final_decision: Any,
    *, session_id: str = "", tool_input: Optional[dict] = None, workspace_root: str = "",
) -> bool:
    """True when an auto-mode action belongs to R2(d) and requires a reviewer verdict."""
    from server.engine_rebuild.permission_engine import PermissionTier

    if getattr(final_decision, "tier", None) is PermissionTier.BLOCK:
        return False
    if is_unnamed_tool(effect_set):
        return False
    if getattr(pre_decision, "never_auto", False) or getattr(final_decision, "never_auto", False):
        return True
    ws = _workspace_root_for(effect_set, workspace_root)
    tname = (getattr(effect_set, "tool_name", "") or "").strip().lower()
    if _is_oversized_source(tname, tool_input):
        return True
    if (
        getattr(pre_decision, "tier", None) is PermissionTier.SAFE_AUTO
        and getattr(final_decision, "tier", None) is PermissionTier.SAFE_AUTO
    ):
        return _is_outside_or_unplaceable_read(effect_set, ws)
    if is_everyday_auto_work(
        effect_set, pre_decision, final_decision,
        session_id=session_id, tool_input=tool_input, workspace_root=ws,
    ):
        return False
    return True


def consume_approved_pass_for_review(
    session_id: str, effect_set: Any, tool_input: Optional[dict] = None,
) -> bool:
    sid = str(session_id or "")
    tname = (getattr(effect_set, "tool_name", "") or "").strip().lower()
    marked = _PASS_CONSUMED_FOR_CALL.get()
    if marked is not None and marked == (sid, tname):
        _PASS_CONSUMED_FOR_CALL.set(None)
        return True
    if tname and isinstance(tool_input, dict):
        return auto_blocked.consume_pass(sid, tname, tool_input)
    return False


def pre_review(
    effect_set: Any, pre_decision: Any, final_decision: Any, *,
    session_id: str, promotion: bool, advisory: bool, config: Any,
    load_config: Callable[[], Any], consult_decision: Callable[[Any, Any], tuple[bool, str]],
    tool_input: Optional[dict] = None, workspace_root: str = "",
) -> tuple[Any, Any, bool, bool]:
    """H8/J4: auto-mode prelude, pause card, reviewer-off card, and consult override for review()."""
    from server.engine_rebuild.confinement.a3_overseer import (
        CONSULT_STATUS_DISABLED, CONSULT_STATUS_MARKER_FREE, CONSULT_STATUS_NOT_IN_BAND,
    )
    from server.engine_rebuild.confinement.a3_verdict_application import A3ReviewResult
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    cfg = config

    def _stop(dec: Any, status: str) -> tuple[Any, Any, bool, bool]:
        return A3ReviewResult(dec, None, None, consulted=False, a3_consult_status=status), cfg, promotion, advisory

    if final_decision.tier is PermissionTier.BLOCK or is_unnamed_tool(effect_set):
        return _stop(final_decision, CONSULT_STATUS_NOT_IN_BAND)
    if consume_approved_pass_for_review(session_id, effect_set, tool_input):
        allowed = final_decision
        if allowed.tier is not PermissionTier.SAFE_AUTO:
            allowed = dataclasses.replace(
                allowed, tier=PermissionTier.SAFE_AUTO,
                reason=f"auto-approved (recently-blocked pass: {allowed.reason})", never_auto=False,
            )
        return _stop(allowed, CONSULT_STATUS_NOT_IN_BAND)

    auto_needs = needs_auto_review(
        effect_set, pre_decision, final_decision,
        session_id=session_id, tool_input=tool_input, workspace_root=workspace_root,
    )
    if auto_needs:
        promotion, advisory = True, False
    if not (promotion or advisory):
        return _stop(final_decision, CONSULT_STATUS_NOT_IN_BAND)

    cfg = config if config is not None else load_config()
    if auto_needs:
        if is_auto_paused(session_id):
            return _stop(make_pause_card(session_id, final_decision), CONSULT_STATUS_NOT_IN_BAND)
        if not cfg.enabled:
            off_card = PermissionDecision(
                tier=PermissionTier.ASK_USER, reason=AUTO_REVIEWER_OFF_REASON,
                resolved_path=final_decision.resolved_path, never_auto=True,
            )
            return _stop(off_card, CONSULT_STATUS_DISABLED)
    elif not cfg.enabled:
        return _stop(final_decision, CONSULT_STATUS_DISABLED)

    should_consult, skip_status = consult_decision(cfg, effect_set)
    if auto_needs:
        if not should_consult and (
            skip_status == CONSULT_STATUS_MARKER_FREE or getattr(pre_decision, "never_auto", False)
        ):
            should_consult, skip_status = True, ""
    elif cfg.sensitivity != "strict":
        should_consult, skip_status = False, CONSULT_STATUS_MARKER_FREE
    if not should_consult:
        return _stop(final_decision, skip_status)
    return None, cfg, promotion, advisory


def apply_auto_yolo(
    decision: Any, tool: Any = None, session_id: str = "", *, workspace_root: str = "",
) -> Any:
    """Single auto-mode seam called from PermissionEngine.apply_yolo (R2)."""
    from server.engine_rebuild.permission_engine import PermissionTier

    _PASS_CONSUMED_FOR_CALL.set(None)
    handed = bypass_walls.handed_call()
    call: tuple[str, dict] = (handed[0], handed[1]) if handed is not None else ("", {})
    effect_set = handed[2] if handed is not None else None
    ws = _workspace_root_for(effect_set, workspace_root)

    try:   # H2: bypass's own wall check, in its order (zone included); fail closed on error
        walled = bypass_walls.wall_outcome(decision, effect_set, tool, session_id, call=call)
    except Exception:
        _log.warning("auto_walls: wall check errored; refusing fail-closed", exc_info=True)
        walled = bypass_walls.refuse(bypass_walls.format_wall_refusal(
            bypass_walls.WALL_CATASTROPHIC, part="wall_check_error"), wall=bypass_walls.WALL_CATASTROPHIC)
    if walled is not None:   # a wall refuses; cut 2 (PowerShell naming a key file) stays as decided
        return bypass_walls.refusal_decision(walled, decision) if walled.kind == "refuse" else decision
    if getattr(decision, "tier", None) is PermissionTier.BLOCK:
        return decision
    if handed is not None and effect_set is None:   # H5: the effect step failed -- no reviewer
        return decision                             # will see this call, so nothing is promoted

    name = getattr(tool, "name", None)
    if name is None or not str(name).strip():
        return decision
    tname = str(name).strip()
    if tname in RELAY_TOOL_NAMES or tname in UNGATED_CONTROL_TOOLS:
        if decision.tier is PermissionTier.ASK_USER and not decision.never_auto:
            return dataclasses.replace(decision, tier=PermissionTier.SAFE_AUTO, reason=f"auto-approved ({decision.reason})")
        return decision

    tier = tool_tier(tname)
    if tier is None:
        return decision

    if handed is not None and auto_blocked.consume_pass(session_id, tname, call[1]):
        _PASS_CONSUMED_FOR_CALL.set((str(session_id or ""), tname.lower()))
        return dataclasses.replace(
            decision, tier=PermissionTier.SAFE_AUTO,
            reason=f"auto-approved (recently-blocked pass: {decision.reason})", never_auto=False,
        )

    if _is_everyday_work(decision, effect_set, tool, call, ws):
        if decision.tier is PermissionTier.ASK_USER:
            return dataclasses.replace(decision, tier=PermissionTier.SAFE_AUTO, reason=f"auto-approved ({decision.reason})")
        return decision

    # never_auto and requires_approval stay ASK_USER here so they can never run unreviewed;
    # a3_overseer.review promotes them ONLY after an explicit reviewer allow.
    if getattr(decision, "never_auto", False) or getattr(tool, "requires_approval", False):
        return decision

    if is_auto_paused(session_id):
        return make_pause_card(session_id, decision)
    if decision.tier is not PermissionTier.ASK_USER or approval_posture("auto", tier) != "auto":
        return decision
    return dataclasses.replace(decision, tier=PermissionTier.SAFE_AUTO, reason=f"auto-approved ({decision.reason})")


# --------------------------------------------------------------------------- #
# R5 / J1 -- Person's typed words from user_turn_text + mid-turn steers only  #
# --------------------------------------------------------------------------- #

def extract_steer_text(before_messages: Any, event: Any) -> str:
    """Return ONLY the newly delivered steer text from a SteerDelivered event, or ''."""
    from server.engine_rebuild.steer_delivery import STEER_SEPARATOR, SteerDelivered

    if not isinstance(event, SteerDelivered):
        return ""
    before = tuple(before_messages or ())
    after = tuple(event.messages or ())
    if not after:
        return ""
    if len(after) > len(before):
        last = after[-1]
        if isinstance(last, dict) and last.get("role") == "user" and isinstance(last.get("content"), str):
            return last["content"].strip()
        return ""
    if len(after) == len(before):
        old_c = before[-1].get("content") if isinstance(before[-1], dict) else None
        new_c = after[-1].get("content") if isinstance(after[-1], dict) else None
        if isinstance(old_c, list) and isinstance(new_c, list) and len(new_c) > len(old_c):
            parts = [
                b["text"].strip() for b in new_c[len(old_c):]
                if isinstance(b, dict) and b.get("type") == "text"
                and isinstance(b.get("text"), str) and b["text"].strip()
            ]
            return STEER_SEPARATOR.join(parts)
        if isinstance(old_c, str) and isinstance(new_c, str):
            if old_c and new_c.startswith(old_c + STEER_SEPARATOR):
                return new_c[len(old_c) + len(STEER_SEPARATOR):].strip()
            if not old_c:
                return new_c.strip()
    return ""


def build_person_request(user_turn_text: Any, steers: Any = ()) -> str:
    """Combine this turn's typed user_turn_text + mid-turn steers (newest last),
    cut to 2,000 chars keeping the NEWEST text. Non-strings read as empty (J1)."""
    parts: list[str] = []
    if isinstance(user_turn_text, str) and user_turn_text.strip():
        parts.append(user_turn_text.strip())
    if isinstance(steers, (list, tuple)):
        for s in steers:
            if isinstance(s, str) and s.strip():
                parts.append(s.strip())
    if not parts:
        return ""
    combined = "\n\n".join(parts)
    if len(combined) > PERSON_REQUEST_CHAR_LIMIT:
        return combined[-PERSON_REQUEST_CHAR_LIMIT:]
    return combined


@contextlib.contextmanager
def turn_steers_context(steers: tuple[str, ...]) -> Iterator[None]:
    """Carry this turn's SteerDelivered texts through dispatch into review() (J1)."""
    token = _TURN_STEERS.set(tuple(steers or ()))
    try:
        yield
    finally:
        _TURN_STEERS.reset(token)


def resolve_turn_person_request(user_turn_text: Any = "") -> Optional[str]:
    """Build the person's request from user_turn_text + this turn's steers (J1).

    Returns str (<=2000, newest kept), '' when both are empty, or None on error
    (so the review still runs without words, never unreviewed).
    """
    try:
        return build_person_request(user_turn_text, _TURN_STEERS.get())
    except Exception:
        _log.warning("auto_walls: could not build person request; reviewing without it", exc_info=True)
        return None


def format_person_request(person_request: Optional[str]) -> list[str]:
    """Format the person's request as indented lines inside BEGIN/END ACTION DATA."""
    if person_request is None:
        return []
    text = str(person_request).strip()
    if len(text) > PERSON_REQUEST_CHAR_LIMIT:
        text = text[-PERSON_REQUEST_CHAR_LIMIT:]
    if not text:
        return [f"person_request: {NO_PERSON_MESSAGE_LABEL}"]
    out = ["person_request:"]
    out.extend(f"  {ln}" for ln in text.splitlines())
    return out


def _reset_for_tests(session_id: str = "") -> None:
    _PASS_CONSUMED_FOR_CALL.set(None)
    _TURN_STEERS.set(())
    with auto_blocked._LOCK:
        if session_id:
            _SESSIONS.pop(session_id, None)
        else:
            _SESSIONS.clear()
