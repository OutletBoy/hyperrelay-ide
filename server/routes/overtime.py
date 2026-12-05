"""
Overtime V2 — HTTP Routes (Phase A stub)
==========================================
Phase A exposes status/health only.
Full job lifecycle routes (create, start, stop, pause, revert) added in Phase D.

GET  /api/overtime/status   -- availability + version
GET  /api/overtime/sessions -- list of active V2 sessions

Created: Phase A -- 2026-03-28
"""

from __future__ import annotations

import logging
from http.server import BaseHTTPRequestHandler

from server.engine.overtime.runtime import OvertimeRuntime
from server.routes.handler_utils import send_json_response
from server.routes.shared_state import state

logger = logging.getLogger(__name__)


def _get_runtime() -> OvertimeRuntime:
    """Return the OvertimeRuntime singleton, initializing it lazily if needed."""
    if state.overtime_runtime is None and state.relay_dir:
        state.overtime_runtime = OvertimeRuntime(relay_dir=state.relay_dir)
        logger.info("[Overtime] Runtime initialized (lazy): relay_dir=%s", state.relay_dir)
    return state.overtime_runtime


def handle_get(handler: BaseHTTPRequestHandler, path: str, query: dict) -> bool:
    if path == "/api/overtime/status":
        _handle_status(handler)
        return True
    if path == "/api/overtime/sessions":
        _handle_sessions(handler)
        return True
    return False


def handle_post(handler: BaseHTTPRequestHandler, path: str) -> bool:
    return False  # Phase D adds POST handlers


# ─────────────────────────────────────────────────────────────────────────────
# Internal handlers
# ─────────────────────────────────────────────────────────────────────────────


def _handle_status(handler: BaseHTTPRequestHandler) -> None:
    runtime = _get_runtime()
    send_json_response(handler, {
        "available": runtime is not None,
        "version": "v2",
        "active_sessions": 0,   # Phase D adds real count via list_sessions()
    })


def _handle_sessions(handler: BaseHTTPRequestHandler) -> None:
    send_json_response(handler, {"sessions": []})   # Phase D fills this in
