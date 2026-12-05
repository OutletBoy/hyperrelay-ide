"""
aimakeup part b1 (need 3, 4, 10) -- Route Handlers: the person's prompts library

    GET    /api/prompts         the library  {"ok", "prompts": [...], "limit", "max_prompts"}
    POST   /api/prompts         add (an import too)  {"prompt": {"text", "name"?,
                                "source_name"?, "id"?}}  -> {"ok", "prompt": {...}}
    POST   /api/prompts/<id>    change or re-import  {"prompt": {"text"?, "name"?,
                                "source_name"?}}  -> {"ok", "prompt": {...}}
    DELETE /api/prompts/<id>    remove  -> {"ok", "deleted": "<id>"}

An entry is ``{id, name, text, source_name, saved_at}`` (makeup/prompts.py). The page
checks an imported file's bytes and type before reading it (b2); this route takes its
text and its name, and the store refuses over 50,000 characters naming the limit.

Person-only, as routes/makeup.py: ``actor=ai`` (the query or the JSON body) is refused
with a 403, and ``/api/prompts`` is a person-only route
(confinement/person_only_routes.py). Every refusal is ``{"ok": false, "error": "<the
store's sentence>"}`` -- a 400 for what the request got wrong, a 503 while the relay
folder or the library cannot be read (the panel's failure state), never a traceback.
No sentence is written here: each lives in makeup/store.py or makeup/prompts.py.
"""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, unquote, urlparse

from server.engine_rebuild.makeup import prompts as _prompts
from server.engine_rebuild.makeup.model import MAX_PROMPT_CHARS
from server.engine_rebuild.makeup.store import (
    AI_ROUTE_REFUSAL,
    NO_RELAY_ROUTE_REFUSAL,
    ROUTE_BROKEN,
    MakeupRefused,
)
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state

_log = logging.getLogger(__name__)

_LIBRARY = "/api/prompts"


def _target(route: str):
    """'' for the library itself, the id for one entry, None when neither."""
    if route == _LIBRARY:
        return ""
    if route.startswith(_LIBRARY + "/"):
        rest = route[len(_LIBRARY) + 1:]
        return unquote(rest) if rest and "/" not in rest else None
    return None


def _refuse(handler, message: str, status: int = 400) -> bool:
    send_json_error(handler, message, status=status)
    return True


def _guarded(handler, work) -> bool:
    """Run *work*; a refusal is its sentence, anything else a plain 500."""
    try:
        return work()
    except MakeupRefused as refused:
        return _refuse(handler, str(refused))
    except Exception:
        _log.exception("prompts route failed")
        return _refuse(handler, ROUTE_BROKEN, status=500)


def _ai(query: str, data) -> bool:
    if parse_qs(query).get("actor", ["user"])[0] == "ai":
        return True
    return isinstance(data, dict) and data.get("actor", "user") == "ai"


def handle_get(handler, path, query):
    if _target(path) != "":
        return False
    return _guarded(handler, lambda: _get_library(handler))


def _get_library(handler):
    if not state.relay_dir:
        return _refuse(handler, NO_RELAY_ROUTE_REFUSAL, status=503)
    store = _prompts.PromptStore(state.relay_dir)
    entries = store.list()
    if store.unreadable:   # never "no prompts" in place of the person's own
        return _refuse(handler, _prompts.PROMPTS_UNREADABLE, status=503)
    if store.corrupt:
        return _refuse(handler, _prompts.PROMPTS_DAMAGED, status=503)
    send_json_response(handler, {"ok": True, "prompts": entries, "limit": MAX_PROMPT_CHARS,
                                 "max_prompts": _prompts.MAX_PROMPTS})
    return True


def _body(handler):
    """The JSON object body, or None after a 400 has been sent."""
    data = read_json_body(handler)
    if data is None:
        return None
    if not isinstance(data, dict):
        _refuse(handler, _prompts.PROMPT_NOT_OBJECT)
        return None
    return data


def handle_post(handler, path):
    parsed = urlparse(path)
    pid = _target(parsed.path)
    if pid is None:
        return False
    data = _body(handler)
    if data is None:
        return True
    if _ai(parsed.query, data):
        return _refuse(handler, AI_ROUTE_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, NO_RELAY_ROUTE_REFUSAL, status=503)

    def work():
        store = _prompts.PromptStore(state.relay_dir)
        fields = data.get("prompt")
        entry = store.add(fields) if pid == "" else store.update(pid, fields)
        send_json_response(handler, {"ok": True, "prompt": entry})
        return True

    return _guarded(handler, work)


def handle_delete(handler, path):
    parsed = urlparse(path)
    pid = _target(parsed.path)
    if not pid:
        return False
    data = _body(handler)
    if data is None:
        return True
    if _ai(parsed.query, data):
        return _refuse(handler, AI_ROUTE_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, NO_RELAY_ROUTE_REFUSAL, status=503)

    def work():
        _prompts.PromptStore(state.relay_dir).delete(pid)
        send_json_response(handler, {"ok": True, "deleted": pid})
        return True

    return _guarded(handler, work)
