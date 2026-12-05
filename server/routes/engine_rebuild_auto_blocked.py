"""engine_rebuild_auto_blocked.py -- Recently Blocked list & approval routes (realauto-b, ADR-177).

Endpoints:
  * GET  /api/engine-rebuild/auto/blocked?chat=<chat id>[&session_id=...&agent_id=...]
    Returns this chat's Recently Blocked entries (newest first: id, tool, scrubbed
    action_text, scrubbed reason, category, time, status) and the single-source
    prefixes (`block_prefix` derived from `auto_walls.format_auto_block_reason`,
    `pause_prefix` from `auto_walls.AUTO_PAUSE_PREFIX`).
    `approve_token` is included ONLY when the request carries the browser's
    same-origin fetch header (`Sec-Fetch-Site: same-origin`, or same-host Referer
    plus `X-HR-Page-Request: 1` for plain HTTP LAN access when Sec-Fetch-Site is
    absent). A foreign `session_id` not belonging to `chat` is refused (404).
  * POST /api/engine-rebuild/auto/blocked/approve  { "chat": ..., "id": ... }
    Approves a block ONLY when the request passes origin_guard, carries the
    per-process token header (`X-HR-Auto-Approve-Token`), supplies valid bounded
    strings, uses no foreign `session_id`, and names a block belonging to THIS
    chat whose one-shot pass has not already been spent.

Honest boundary for the token (K1, L6):
  The per-process token stops other browser pages (cross-origin/cross-site) and
  stale tabs after a server restart from approving a block. It does NOT stop a
  program running on this PC, which can send the same headers. The AI's own
  terminal and web tools are refused by the fifth wall in `bypass_walls.py`
  (`person_only_routes.py`) when the call names either route here, the list too
  (so the token is not read through it) -- as written in the call. That wall
  does not catch an address a program builds while it runs, an address inside a
  file the AI wrote and then runs, or a port that forwards to this one (socat,
  ssh -L); the next job (selfapprove) has this server refuse a person-only
  request from a program the AI started.
"""
from __future__ import annotations

import hmac
import logging
import secrets
from typing import Any, Optional
from urllib.parse import urlparse

from server import origin_guard
from server.engine_rebuild.confinement import auto_blocked, auto_walls
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.stream_request_parser import _resolve_session_id

_log = logging.getLogger(__name__)

GET_BLOCKED_PATH = "/api/engine-rebuild/auto/blocked"
POST_APPROVE_PATH = "/api/engine-rebuild/auto/blocked/approve"
AUTO_APPROVE_TOKEN_HEADER = "X-HR-Auto-Approve-Token"
PAGE_REQUEST_HEADER = "X-HR-Page-Request"

MAX_BLOCK_ID_CHARS = 128
MAX_CHAT_ID_CHARS = 512

# Process-local browser token (never persisted, never exposed to tool subprocesses).
_APPROVE_TOKEN = secrets.token_urlsafe(24)

# Keys of blocks already approved: (session_id, block_id, timestamp).
# Protected by auto_blocked._LOCK so concurrent approvals and spent-pass checks
# are atomic with auto_blocked._BLOCKS and auto_blocked._PASSES.
_APPROVED_KEYS: set[tuple[str, str, float]] = set()
_MAX_TRACKED_APPROVALS = 1024


def block_reason_prefix() -> str:
    """Derive the opening words of auto_walls.format_auto_block_reason without duplicating them."""
    sample = auto_walls.format_auto_block_reason("x", "y")
    head, sep, _ = sample.partition(":")
    return (head + sep) if sep else sample


def _q1(query: Any, key: str) -> str:
    if not isinstance(query, dict):
        return ""
    vals = query.get(key)
    if isinstance(vals, (list, tuple)):
        return str(vals[0]) if vals and vals[0] is not None else ""
    return str(vals) if isinstance(vals, str) else ""


def _chat_own_sessions(chat: str, agent_id: str = "") -> tuple[str, ...]:
    """Return ONLY the session key(s) belonging to *chat* (never a caller-supplied foreign id)."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        s = (val or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    if chat:
        _add(chat)
        _add(_resolve_session_id({"chat": chat}))
        if agent_id:
            _add(_resolve_session_id({"chat": chat, "agent_id": agent_id}))
    return tuple(out)


def _resolve_chat_sessions(
    chat: str, agent_id: str = "", session_id: str = "",
) -> Optional[tuple[str, ...]]:
    """Resolve *chat*'s own sessions; return None if *session_id* is foreign to *chat* (K3)."""
    own = _chat_own_sessions(chat, agent_id)
    if not session_id:
        return own
    if not own:
        return None
    norm_sid = _resolve_session_id({"session_id": session_id})
    if session_id in own or norm_sid in own:
        return own
    return None


def _is_same_origin_page_fetch(handler) -> bool:
    """True only when GET came with the browser's same-origin fetch header (K1).

    In trustworthy origins (localhost, 127.0.0.1, HTTPS), browsers send
    `Sec-Fetch-Site: same-origin` on same-origin fetch(). For plain HTTP LAN
    access where browsers omit Sec-Fetch-Site, accept an explicit same-host
    Referer paired with `X-HR-Page-Request: 1`. Plain curl / no-header requests
    receive False and never get `approve_token`.
    """
    headers = getattr(handler, "headers", None)
    if headers is None:
        return False
    sfs = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sfs:
        return sfs == "same-origin"
    page_req = (headers.get(PAGE_REQUEST_HEADER) or "").strip()
    referer = (headers.get("Referer") or "").strip()
    host = (headers.get("Host") or "").strip().lower()
    if page_req == "1" and referer and host:
        try:
            ref_netloc = (urlparse(referer).netloc or "").lower()
            if ref_netloc and ref_netloc == host:
                return True
        except Exception:
            return False
    return False


def _has_valid_approve_token(handler) -> bool:
    """True only when the request carries this process's browser approval token."""
    headers = getattr(handler, "headers", None)
    if headers is None:
        return False
    supplied = (headers.get(AUTO_APPROVE_TOKEN_HEADER) or "").strip()
    if not supplied:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), _APPROVE_TOKEN.encode("utf-8"))


def _prune_approved_locked() -> None:
    if len(_APPROVED_KEYS) <= _MAX_TRACKED_APPROVALS:
        return
    live: set[tuple[str, str, float]] = set()
    for sid, bucket in auto_blocked._BLOCKS.items():
        for item in bucket:
            live.add((sid, item.id, item.timestamp))
    _APPROVED_KEYS.intersection_update(live)


def _entry_status_locked(sid: str, item: auto_blocked.BlockedAction) -> str:
    key = (sid, item.id, item.timestamp)
    if key not in _APPROVED_KEYS:
        return "pending"
    passes = auto_blocked._PASSES.get(sid)
    if passes and item.fingerprint in passes:
        return "allowed"
    return "used"


def _serialize_entry(sid: str, item: auto_blocked.BlockedAction) -> dict[str, Any]:
    with auto_blocked._LOCK:
        status = _entry_status_locked(sid, item)
    return {
        "id": item.id,
        "tool": item.tool_name,
        "action_text": item.action_text,
        "reason": item.reason,
        "category": item.category,
        "time": item.timestamp,
        "status": status,
    }


def _list_blocked_payload(
    chat: str, agent_id: str = "", session_id: str = "", *, include_token: bool = False,
) -> tuple[int, dict[str, Any]]:
    sessions = _resolve_chat_sessions(chat, agent_id, session_id)
    if sessions is None:
        return 404, {
            "ok": False,
            "error": "session_mismatch",
            "message": "That session does not belong to this chat.",
        }
    entries: list[tuple[str, auto_blocked.BlockedAction]] = []
    seen_ids: set[tuple[str, str]] = set()
    try:
        for sid in sessions:
            for item in auto_blocked.list_blocked(sid):
                pair = (sid, item.id)
                if pair not in seen_ids:
                    seen_ids.add(pair)
                    entries.append((sid, item))
    except Exception:
        _log.warning("auto blocked list: read failed", exc_info=True)
        return 500, {
            "ok": False,
            "error": "list_unavailable",
            "message": "Blocked actions could not load.",
        }

    # Newest first (highest timestamp / latest appended first).
    entries.reverse()
    payload: dict[str, Any] = {
        "ok": True,
        "chat": chat,
        "blocked": [_serialize_entry(sid, item) for sid, item in entries],
        "block_prefix": block_reason_prefix(),
        "pause_prefix": auto_walls.AUTO_PAUSE_PREFIX,
    }
    if include_token:
        payload["approve_token"] = _APPROVE_TOKEN
    return 200, payload


def _find_block_locked(chat_sessions: tuple[str, ...], block_id: str):
    """Find *block_id* and verify it belongs to *chat_sessions* (caller holds _LOCK)."""
    for sid, bucket in auto_blocked._BLOCKS.items():
        for item in bucket:
            if item.id == block_id:
                if sid not in chat_sessions:
                    return None, None
                return sid, item
    return None, None


def _apply_approve(data: Any) -> tuple[int, dict[str, Any]]:
    """Validate and approve one blocked action in its own chat only."""
    if not isinstance(data, dict):
        return 400, {
            "ok": False,
            "error": "invalid_body",
            "message": "Approval request must be a JSON object.",
        }

    raw_chat = data.get("chat")
    raw_id = data.get("id")
    raw_agent = data.get("agent_id")
    raw_sid = data.get("session_id")

    if not isinstance(raw_chat, str) or not raw_chat.strip() or not isinstance(raw_id, str) or not raw_id.strip():
        return 400, {
            "ok": False,
            "error": "missing_fields",
            "message": "Both chat and id are required to approve a blocked action.",
        }

    chat = raw_chat.strip()
    block_id = raw_id.strip()
    if len(block_id) > MAX_BLOCK_ID_CHARS or len(chat) > MAX_CHAT_ID_CHARS:
        return 400, {
            "ok": False,
            "error": "field_too_long",
            "message": "That block id or chat name is too long.",
        }

    agent_id = raw_agent.strip() if isinstance(raw_agent, str) else ""
    session_id = raw_sid.strip() if isinstance(raw_sid, str) else ""
    if len(session_id) > MAX_CHAT_ID_CHARS or len(agent_id) > MAX_BLOCK_ID_CHARS:
        return 400, {
            "ok": False,
            "error": "field_too_long",
            "message": "Session identifier is too long.",
        }

    chat_sessions = _resolve_chat_sessions(chat, agent_id, session_id)
    if chat_sessions is None:
        return 404, {
            "ok": False,
            "error": "session_mismatch",
            "message": "That session does not belong to this chat.",
        }
    with auto_blocked._LOCK:
        sid, item = _find_block_locked(chat_sessions, block_id)
        if sid is None or item is None:
            return 404, {
                "ok": False,
                "error": "not_found",
                "message": "That blocked action was not found in this chat.",
            }

        key = (sid, item.id, item.timestamp)
        if key in _APPROVED_KEYS:
            passes = auto_blocked._PASSES.get(sid)
            if passes and item.fingerprint in passes:
                return 200, {
                    "ok": True,
                    "approved": True,
                    "already_approved": True,
                    "id": item.id,
                    "action_text": item.action_text,
                }
            return 409, {
                "ok": False,
                "error": "already_spent",
                "message": "That one-time approval was already used.",
            }

        ok, detail = auto_blocked.approve(sid, block_id)
        if not ok:
            return 404, {
                "ok": False,
                "error": "not_found",
                "message": "That blocked action was not found in this chat.",
            }
        _APPROVED_KEYS.add(key)
        _prune_approved_locked()
        return 200, {
            "ok": True,
            "approved": True,
            "id": detail,
            "action_text": item.action_text,
        }


def handle_get(handler, path: str, query: Any) -> bool:
    if path != GET_BLOCKED_PATH:
        return False
    if origin_guard.guard(handler):
        return True
    chat = _q1(query, "chat").strip()
    agent_id = _q1(query, "agent_id").strip()
    session_id = _q1(query, "session_id").strip()
    if len(chat) > MAX_CHAT_ID_CHARS or len(session_id) > MAX_CHAT_ID_CHARS:
        send_json_response(
            handler,
            {"ok": False, "error": "field_too_long", "message": "Chat identifier is too long."},
            status=400,
        )
        return True
    status, body = _list_blocked_payload(
        chat, agent_id, session_id, include_token=_is_same_origin_page_fetch(handler),
    )
    send_json_response(handler, body, status=status)
    return True


def handle_post(handler, path: str) -> bool:
    if path != POST_APPROVE_PATH:
        return False
    if origin_guard.guard(handler):
        return True
    if not _has_valid_approve_token(handler):
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "browser_token_required",
                "message": "Approval requires the browser session token, so nothing was allowed.",
            },
            status=403,
        )
        return True
    data = read_json_body(handler)
    if data is None:
        return True
    status, body = _apply_approve(data)
    send_json_response(handler, body, status=status)
    return True


def _reset_for_tests() -> None:
    with auto_blocked._LOCK:
        _APPROVED_KEYS.clear()
