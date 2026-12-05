"""
toolsfirst S3 (bgrun) -- Route Handlers: a chat's work (todos and background tasks)

    GET  /api/work/snapshot?chat=<chat file name>   the chat's todos and tasks
    POST /api/work/stop  {"chat": "...", "task_id": "..."}   the person's Stop for one task

The snapshot is the truth after a reload or a missed ``work_changed`` event:
``{"ok": true, "chat", "todos": [...], "tasks": [...]}`` (work_store.snapshot).
Stop ends the task and every process it started; it is the PERSON's button:
``actor=ai`` (in the query or the JSON body) is refused with a 403, as
routes/makeup.py does, and ``/api/work/`` is a person-only route
(confinement/person_only_routes.py), so the AI's terminal and web tools cannot
reach it. The AI stops its own runs with ``task_stop``. Every refusal is
``{"ok": false, "error": "<one plain sentence>"}``. Both routes name the chat by
its file name in the OPEN project's chats folder and match its tasks by the
chat's uuid there (bg_tasks keys by uuid + folder), so another project's
same-named chat is never reached and a rename keeps the chat's work.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md ("S3 bgrun").
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.
"""

from __future__ import annotations

import os
from urllib.parse import parse_qs, urlparse

from server.engine_rebuild import bg_tasks, chat_ref, work_store
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state

SNAPSHOT = "/api/work/snapshot"
STOP = "/api/work/stop"
_AI_REFUSAL = ("Only the person can press Stop here; the AI stops its own background "
               "tasks with task_stop.")


def _chat_name(raw) -> str | None:
    """The chat file name, or None when it is not a plain name in the chats folder."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    name = raw.strip()
    if os.path.basename(name) != name or name.startswith(".") or ":" in name:
        return None
    return name if name.endswith(".json") else name + ".json"


def _is_ai(actor) -> bool:
    """``actor=ai`` in any spelling or position (a repeated query key included)."""
    return isinstance(actor, str) and actor.strip().lower() == "ai"


def _no_chat(handler, raw) -> bool:
    send_json_error(handler, f"No chat named {raw!r} was found.", status=404)
    return True


def handle_get(handler, path, query):
    if path != SNAPSHOT:
        return False
    raw = (query.get("chat") or [""])[0]
    chat = _chat_name(raw)
    if chat is None:
        send_json_error(handler, "Name the chat as ?chat=<chat file name>.", status=400)
        return True
    if not state.chats_dir:
        send_json_error(handler, "No project is open, so there is no chat to read.", status=503)
        return True
    snap = work_store.snapshot(state.chats_dir, chat, state.relay_dir)
    if snap is None:
        return _no_chat(handler, raw)
    send_json_response(handler, {"ok": True, **snap})
    return True


def handle_post(handler, path):
    parsed = urlparse(path)
    if parsed.path != STOP:
        return False
    if any(_is_ai(a) for a in parse_qs(parsed.query).get("actor", [])):
        send_json_error(handler, _AI_REFUSAL, status=403)
        return True
    data = read_json_body(handler)
    if data is None:
        return True
    if not isinstance(data, dict):
        send_json_error(handler, "The request body must be a JSON object.", status=400)
        return True
    if _is_ai(data.get("actor")):
        send_json_error(handler, _AI_REFUSAL, status=403)
        return True
    chat, task_id = _chat_name(data.get("chat")), data.get("task_id")
    if chat is None or not isinstance(task_id, str) or not task_id:
        send_json_error(handler, "Send the chat and the task_id of the task to stop.", status=400)
        return True
    ref = chat_ref.ref_of(state.chats_dir, chat) if state.chats_dir else None
    reg = bg_tasks.instance(state.relay_dir)
    if reg is None or not reg.owns(task_id, ref):    # this project's chat, by its uuid
        send_json_error(handler, f"No background task {task_id!r} in chat {chat!r}.", status=404)
        return True
    result = reg.stop(task_id, by="person")
    send_json_response(handler, {"ok": True, "result": result, "task": reg.view(task_id)})
    return True
