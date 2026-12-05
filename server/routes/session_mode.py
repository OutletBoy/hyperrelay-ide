"""
toolsfirst S5 fix-1 -- Route Handler: a chat's mode on the server, and who set it

    GET /api/engine-rebuild/session-mode?chat=<chat file name>[&agent_id=<id>]

Answers ``{"ok": true, "mode": "<the page's word, or ''>", "by": "person" | "page" |
"ai" | ""}`` for the session the chat's sends run in (the same key the stream, the
/set-mode route and Stop resolve: stream_request_parser._resolve_session_id). The page
reads it each time it opens a chat, so a device that missed a ``mode_changed`` event
(it was asleep, or opened the chat after the AI entered plan mode) shows the chat's
true mode; ``by == "ai"`` is the only answer the page follows. Read-only: nothing here
changes a mode. A request without a chat is refused with ``{"ok": false, "error"}``.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S5 fix-1"). Guide: docs/Master-Project-Guide/rebuild/backend/plan-exit.md.
"""

from __future__ import annotations

from server.engine_rebuild import mode_state, plan_exit
from server.routes.handler_utils import send_json_response
from server.routes.stream_request_parser import _resolve_session_id

PATH = "/api/engine-rebuild/session-mode"
_MAX_NAME = 512
_NO_CHAT = "Name the chat as ?chat=<chat file name>."


def _first(query: dict, key: str) -> str:
    values = query.get(key) or [""]
    return values[0] if isinstance(values[0], str) else ""


def mode_body(query: dict) -> tuple[int, dict]:
    """(status, body) for a parsed query string. Pure, so the tests call it directly."""
    chat = _first(query, "chat").strip()
    if not chat or len(chat) > _MAX_NAME:
        return 400, {"ok": False, "error": _NO_CHAT}
    agent = _first(query, "agent_id").strip()[:_MAX_NAME]
    session_id = _resolve_session_id({"chat": chat, "agent_id": agent or None})
    mode, by = mode_state.describe(session_id)
    return 200, {"ok": True, "mode": plan_exit.page_mode(mode) if mode else "", "by": by}


def handle_get(handler, path, query):
    if path != PATH:
        return False
    status, body = mode_body(query)
    send_json_response(handler, body, status=status)
    return True
