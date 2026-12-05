"""auto_blocked.py -- per-session Recently Blocked store and one-shot approval passes (R4, ADR-177).

In auto mode, every action blocked by the A3 reviewer is recorded here under a
single lock (shared with auto_walls.py's pause counters so recording and counting
are atomic). Each session keeps at most the newest 50 blocks; action text and
reasons are scrubbed with audit_log._scrub before truncation (300 chars) so no
secret fragment can leak.

Approving a listed block by id in its own session stores a one-shot pass keyed by
the exact action fingerprint (the same sha256 fingerprint PermissionEngine.record_denial
uses). The next identical call in that session consumes the pass and runs once
without consulting the reviewer; a different action or a second call does not match.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

from server.engine_rebuild.confinement.audit_log import _scrub as _scrub_text

__all__ = [
    "MAX_RECENT_BLOCKS",
    "MAX_ACTION_TEXT_CHARS",
    "BlockedAction",
    "action_fingerprint",
    "scrub_action_text",
    "record_block",
    "list_blocked",
    "approve",
    "has_pass",
    "consume_pass",
    "clear_session",
    "_reset_for_tests",
    "_LOCK",
]

MAX_RECENT_BLOCKS = 50
MAX_ACTION_TEXT_CHARS = 300

# Single process lock shared with auto_walls.py so recording a block and
# advancing the pause counters happen together atomically.
_LOCK = threading.RLock()

_BLOCKS: dict[str, list["BlockedAction"]] = {}
_PASSES: dict[str, set[str]] = {}
_SEQ = 0


@dataclass(frozen=True)
class BlockedAction:
    id: str
    session_id: str
    tool_name: str
    action_text: str
    reason: str
    category: str
    timestamp: float
    fingerprint: str


def action_fingerprint(tool_name: str, params: Any) -> str:
    """Exact same action fingerprint as PermissionEngine.record_denial."""
    from server.engine_rebuild.permission_engine import _fingerprint

    p = params if isinstance(params, dict) else {}
    return _fingerprint(str(tool_name or ""), p)


def scrub_action_text(tool_name: str, params: Any, effect_set: Any = None) -> str:
    """Render a short human-readable summary of the action, scrubbed BEFORE
    cutting to MAX_ACTION_TEXT_CHARS so no secret straddling the boundary survives."""
    raw = ""
    if isinstance(params, dict):
        for key in ("command", "code", "path", "file_path", "url"):
            val = params.get(key)
            if isinstance(val, str) and val.strip():
                raw = val.strip()
                break
        if not raw and params:
            try:
                raw = json.dumps(params, sort_keys=True, default=str)
            except Exception:
                raw = repr(params)
    if not raw and effect_set is not None:
        argv = getattr(effect_set, "spawn_argv", ()) or ()
        if argv:
            raw = " ".join(str(a) for a in argv)
        else:
            effects = getattr(effect_set, "effects", ()) or ()
            if effects:
                raw = ", ".join(f"{e.effect_class} {e.path}" for e in effects)
    if not raw:
        raw = str(tool_name or "")
    scrubbed = _scrub_text(raw)
    return scrubbed[:MAX_ACTION_TEXT_CHARS]


def record_block(
    session_id: str,
    tool_name: str,
    params: Any,
    *,
    reason: str,
    category: str = "",
    effect_set: Any = None,
) -> BlockedAction:
    """Append one reviewer block to *session_id*'s bounded Recently Blocked list."""
    global _SEQ
    sid = str(session_id or "")
    tname = str(tool_name or "")
    clean_reason = _scrub_text(reason or "").strip() or "no reason given"
    clean_cat = (category or "reviewer_block").strip()
    action_text = scrub_action_text(tname, params, effect_set)
    fp = action_fingerprint(tname, params)
    now = time.time()

    with _LOCK:
        _SEQ += 1
        entry = BlockedAction(
            id=f"blk-{_SEQ}",
            session_id=sid,
            tool_name=tname,
            action_text=action_text,
            reason=clean_reason,
            category=clean_cat,
            timestamp=now,
            fingerprint=fp,
        )
        bucket = _BLOCKS.setdefault(sid, [])
        bucket.append(entry)
        if len(bucket) > MAX_RECENT_BLOCKS:
            del bucket[:-MAX_RECENT_BLOCKS]
        return entry


def list_blocked(session_id: str) -> list[BlockedAction]:
    """Return a snapshot of *session_id*'s bounded Recently Blocked list."""
    sid = str(session_id or "")
    with _LOCK:
        return list(_BLOCKS.get(sid, ()))


def approve(session_id: str, block_id: str) -> tuple[bool, str]:
    """Approve *block_id* for a one-shot retry in *session_id* only.

    Unknown ids or ids belonging to another session return (False, 'not found')
    and store nothing. Approving the same block twice leaves a single pass.
    """
    sid = str(session_id or "")
    bid = str(block_id or "").strip()
    if not bid:
        return False, "not found"
    with _LOCK:
        bucket = _BLOCKS.get(sid, ())
        target: Optional[BlockedAction] = None
        for item in bucket:
            if item.id == bid:
                target = item
                break
        if target is None:
            return False, "not found"
        _PASSES.setdefault(sid, set()).add(target.fingerprint)
        return True, target.id


def has_pass(session_id: str, tool_name: str, params: Any) -> bool:
    """Read-only check for an unused one-shot pass matching (tool_name, params)."""
    sid = str(session_id or "")
    fp = action_fingerprint(tool_name, params)
    with _LOCK:
        return fp in _PASSES.get(sid, ())


def consume_pass(session_id: str, tool_name: str, params: Any) -> bool:
    """Consume a one-shot pass matching (tool_name, params) in *session_id*.

    Returns True once and removes the pass so a second identical call does not match.
    """
    sid = str(session_id or "")
    fp = action_fingerprint(tool_name, params)
    with _LOCK:
        passes = _PASSES.get(sid)
        if passes and fp in passes:
            passes.remove(fp)
            return True
        return False


def clear_session(session_id: str = "") -> None:
    """Clear stored blocks and passes for one session, or all sessions when empty."""
    with _LOCK:
        if session_id:
            _BLOCKS.pop(session_id, None)
            _PASSES.pop(session_id, None)
        else:
            _BLOCKS.clear()
            _PASSES.clear()


def _reset_for_tests(session_id: str = "") -> None:
    global _SEQ
    with _LOCK:
        clear_session(session_id)
        if not session_id:
            _SEQ = 0
