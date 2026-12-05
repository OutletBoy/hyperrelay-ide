"""
aimakeup part a (A6) -- Route Handlers: the AI's make-up documents and personalities

    GET    /api/makeup/<agent_id>/doc/<soul|dreams>   read a document
    POST   /api/makeup/<agent_id>/doc/<soul|dreams>   save it   {"text": "..."}
    GET    /api/personalities                         the library (+ "corrupt")
    POST   /api/personalities                         add       {"personality": {...}}
    POST   /api/personalities/<id>                    update    {"personality": {...}}
    DELETE /api/personalities/<id>                    delete
    GET    /api/makeup/diary[?agent_id=<id>]          the diary's switch and folder (part c2;
                                                      per profile since b1, "own": its own?)
    POST   /api/makeup/diary                          save them {"on": bool, "folder": "...",
                                                      "agent_id": "<id>" (optional)}
    POST   /api/makeup/<agent_id>/doc/<kind>/undo-ai  undo the AI's last edit (b1; 409 when
                                                      nothing is kept or it changed since)
    GET    /api/makeup/<agent_id>/effective[?chat=]   the make-up in force and where each
                                                      layer came from (b1)

Saves are POST: this server answers GET, POST, DELETE and OPTIONS only (there
is no PUT verb), and POST and DELETE pass the origin guard in server.py first.

``actor=ai`` (in the query or the JSON body) is refused with a 403, as
routes/roles.py does: the AI changes its make-up through its own tool
(aimakeup part c), never these routes. Any non-empty profile id works (store.py
keeps an id outside the role pattern in a hashed folder). Every refusal is
``{"ok": false, "error": "<one plain sentence>"}`` -- a 400 for anything the
request got wrong, a 503 while the relay folder or the library cannot be read,
never a traceback. The sentences live in store.py (and diary.py), once.
The person's prompts library has its own routes: routes/makeup_prompts.py.

The diary's switch and folder are the person's alone: the AI writes in its
diary through its own ``diary_write`` tool, and ``/api/makeup/`` is a
person-only route (confinement/person_only_routes.py), so the AI's terminal
and web tools cannot reach this one in auto or bypass either.
"""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, unquote, urlparse

from server.engine_rebuild.makeup import (
    MAX_ENTRY_CHARS,
    DOC_KINDS,
    LIBRARY_UNREADABLE_REFUSAL,
    MAX_DOC_CHARS,
    NO_PROFILE_REFUSAL,
    MakeupRefused,
    PersonalityStore,
    check_folder,
    doc_folder_name,
    read_diary,
    read_doc,
    set_diary,
    write_doc,
)
from server.engine_rebuild.makeup.diary import has_own_diary
from server.engine_rebuild.makeup.resolve import effective_makeup
from server.engine_rebuild.makeup.store import (
    AI_ROUTE_REFUSAL,
    NO_RELAY_ROUTE_REFUSAL,
    NO_SUCH_PROFILE,
    ROUTE_BROKEN,
    ai_edit_view,
    undo_ai_edit,
)
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state

_log = logging.getLogger(__name__)

_DOC_PREFIX = "/api/makeup/"
_LIBRARY = "/api/personalities"
_DIARY = "/api/makeup/diary"

_AI_REFUSAL = AI_ROUTE_REFUSAL          # the sentences live in store.py (aimakeup b1)
_NO_RELAY = NO_RELAY_ROUTE_REFUSAL
_BAD_KIND = "Only the soul and the dreams can be read or saved here."
_BROKEN = ROUTE_BROKEN
_DIARY_AI_REFUSAL = ("The AI writes in its diary through its own diary tool; the diary's "
                     "switch and folder are the person's to set, not this route's.")
_DIARY_BODY = ("Send the diary setting as a JSON object: on (true or false) and, "
               "optionally, folder (text).")
_DIARY_NOT_OBJECT = "The request body must be a JSON object."


def _doc_target(route: str, tail: str = ""):
    """(agent_id, kind) for a document URL, or None when the URL is not one.
    A URL of the right shape with a bad id or kind is still a document URL
    (it is refused, never passed on). URL strings, not file paths: store.py
    turns an id outside the role pattern into a hashed folder name before any
    file path is built. *tail* "undo-ai" reads ``.../doc/<kind>/undo-ai``."""
    if not route.startswith("/api/makeup/"):
        return None
    parts = route[len(_DOC_PREFIX):].split("/")
    if tail:
        if len(parts) != 4 or parts[3] != tail:
            return None
        parts = parts[:3]
    if len(parts) != 3 or parts[1] != "doc":
        return None
    return unquote(parts[0]), unquote(parts[2])


def _effective_target(route: str):
    """The profile id of ``/api/makeup/<agent_id>/effective``, else None."""
    parts = route[len(_DOC_PREFIX):].split("/") if route.startswith(_DOC_PREFIX) else []
    return unquote(parts[0]) if len(parts) == 2 and parts[1] == "effective" else None


def _is_ai(query: str, data: dict | None = None) -> bool:
    """``actor=ai`` in the query or the JSON body."""
    if parse_qs(query).get("actor", ["user"])[0] == "ai":
        return True
    return isinstance(data, dict) and data.get("actor", "user") == "ai"


def _library_target(route: str):
    """'' for the library itself, the id for one entry, None when neither."""
    if route == _LIBRARY:
        return ""
    if route.startswith("/api/personalities/"):
        rest = route[len(_LIBRARY) + 1:]
        return unquote(rest) if rest and "/" not in rest else None
    return None


def _refuse(handler, message: str, status: int = 400) -> bool:
    send_json_error(handler, message, status=status)
    return True


def _refused_doc(agent_id, kind):
    if kind not in DOC_KINDS:
        return _BAD_KIND
    if doc_folder_name(agent_id) is None:
        return NO_PROFILE_REFUSAL
    return None


def _guarded(handler, work) -> bool:
    """Run *work*; a refusal is its sentence, anything else a plain 500."""
    try:
        return work()
    except MakeupRefused as refused:
        return _refuse(handler, str(refused))
    except Exception:
        _log.exception("make-up route failed")
        return _refuse(handler, _BROKEN, status=500)


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------

def handle_get(handler, path, query):
    if path == _DIARY:   # before _doc_target, which leaves a one-part path alone
        return _guarded(handler, lambda: _get_diary(handler, query))
    doc = _doc_target(path)
    if doc is not None:
        return _guarded(handler, lambda: _get_doc(handler, *doc))
    profile = _effective_target(path)
    if profile is not None:
        return _guarded(handler, lambda: _get_effective(handler, profile, query))
    if _library_target(path) == "":
        return _guarded(handler, lambda: _get_library(handler))
    return False


def _get_doc(handler, agent_id, kind):
    problem = _refused_doc(agent_id, kind)
    if problem:
        return _refuse(handler, problem)
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    send_json_response(handler, {"ok": True, "agent_id": agent_id, "kind": kind,
                                 "text": read_doc(state.relay_dir, agent_id, kind),
                                 "limit": MAX_DOC_CHARS,
                                 "ai_edit": ai_edit_view(state.relay_dir, agent_id, kind)})
    return True


def _get_effective(handler, agent_id, query):
    """The make-up in force for one profile, in one chat when ``?chat=`` names it."""
    if doc_folder_name(agent_id) is None:
        return _refuse(handler, NO_PROFILE_REFUSAL)
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    record = state.get_agent_manager(state.relay_dir).get_agent(agent_id)
    if not isinstance(record, dict):
        return _refuse(handler, NO_SUCH_PROFILE, status=404)
    chat = (query.get("chat") or [""])[0]
    view = effective_makeup(record, state.relay_dir, state.chats_dir, chat, agent_id)
    send_json_response(handler, {"ok": True, "agent_id": agent_id, "chat_file": chat, **view})
    return True


def _diary_profile(raw):
    """(the profile id or None for the old global setting, a refusal or None)."""
    if raw is None:
        return None, None
    return (raw, None) if doc_folder_name(raw) is not None else (None, NO_PROFILE_REFUSAL)


def _get_diary(handler, query):
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    agent_id, problem = _diary_profile((query.get("agent_id") or [None])[0])
    if problem:
        return _refuse(handler, problem)
    saved = read_diary(state.relay_dir, agent_id)
    problem = (check_folder(saved["folder"], state.relay_dir, probe=False) or ""
               if saved["on"] else "")
    send_json_response(handler, {"ok": True, "on": saved["on"], "folder": saved["folder"],
                                 "problem": problem, "limit": MAX_ENTRY_CHARS,
                                 "own": has_own_diary(state.relay_dir, agent_id)})
    return True


def _get_library(handler):
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    store = PersonalityStore(state.relay_dir)
    entries = store.list()
    if store.unreadable:  # never the seeds in place of the person's own library
        return _refuse(handler, LIBRARY_UNREADABLE_REFUSAL, status=503)
    send_json_response(handler, {"ok": True, "personalities": entries,
                                 "corrupt": store.corrupt})
    return True


# ---------------------------------------------------------------------------
# POST / DELETE
# ---------------------------------------------------------------------------

def _body(handler):
    """The JSON object body, or None after a 400 has been sent."""
    data = read_json_body(handler)
    if data is None:
        return None
    if not isinstance(data, dict):
        _refuse(handler, "The request body must be a JSON object.")
        return None
    return data


def handle_post(handler, path):
    parsed = urlparse(path)
    if parsed.path == _DIARY:   # before _doc_target, which leaves a one-part path alone
        return _guarded(handler, lambda: _post_diary(handler, parsed.query))
    doc = _doc_target(parsed.path)
    undo = _doc_target(parsed.path, "undo-ai")
    target = _library_target(parsed.path)
    if doc is None and undo is None and target is None:
        return False
    data = _body(handler)
    if data is None:
        return True
    if _is_ai(parsed.query, data):
        return _refuse(handler, _AI_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    if doc is not None:
        return _guarded(handler, lambda: _post_doc(handler, *doc, data))
    if undo is not None:
        return _guarded(handler, lambda: _post_undo_ai(handler, *undo))
    return _guarded(handler, lambda: _post_library(handler, target, data))


def _post_undo_ai(handler, agent_id, kind):
    """The person's Undo of the AI's last edit; 409 when it cannot be undone now
    (nothing kept, or the document changed since -- left as it is)."""
    problem = _refused_doc(agent_id, kind)
    if problem:
        return _refuse(handler, problem)
    try:
        message = undo_ai_edit(state.relay_dir, agent_id, kind)
    except MakeupRefused as refused:
        return _refuse(handler, str(refused), status=409)
    send_json_response(handler, {"ok": True, "agent_id": agent_id, "kind": kind,
                                 "text": read_doc(state.relay_dir, agent_id, kind),
                                 "message": message})
    return True


def _post_doc(handler, agent_id, kind, data):
    problem = _refused_doc(agent_id, kind)
    if problem:
        return _refuse(handler, problem)
    write_doc(state.relay_dir, agent_id, kind, data.get("text"))
    send_json_response(handler, {"ok": True, "agent_id": agent_id, "kind": kind})
    return True


def _post_library(handler, pid, data):
    fields = data.get("personality")
    store = PersonalityStore(state.relay_dir)
    entry = store.add(fields) if pid == "" else store.update(pid, fields)
    send_json_response(handler, {"ok": True, "personality": entry})
    return True


def _diary_body(handler):
    """The JSON object body, or None after a 400 with one plain sentence."""
    try:
        length = int(handler.headers.get("Content-Length", 0) or 0)
        raw = handler.rfile.read(length) if length > 0 else b""
        data = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except (ValueError, UnicodeDecodeError):
        data = None
    if data is None:
        _refuse(handler, _DIARY_BODY)
        return None
    if not isinstance(data, dict):
        _refuse(handler, _DIARY_NOT_OBJECT)
        return None
    return data


def _post_diary(handler, query: str):
    if parse_qs(query).get("actor", ["user"])[0] == "ai":
        return _refuse(handler, _DIARY_AI_REFUSAL, status=403)
    data = _diary_body(handler)
    if data is None:
        return True
    if data.get("actor", "user") == "ai":
        return _refuse(handler, _DIARY_AI_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)
    agent_id, problem = _diary_profile(data.get("agent_id"))
    if problem:
        return _refuse(handler, problem)
    saved = set_diary(state.relay_dir, data.get("on"), data.get("folder"), agent_id=agent_id)
    send_json_response(handler, {"ok": True, **saved})
    return True


def handle_delete(handler, path):
    parsed = urlparse(path)
    pid = _library_target(parsed.path)
    if not pid:
        return False
    actor = parse_qs(parsed.query).get("actor", ["user"])[0]
    # The body's actor counts too, as routes/roles.py reads it (review cq 8).
    data = _body(handler)
    if data is None:
        return True
    if actor == "ai" or data.get("actor", "user") == "ai":
        return _refuse(handler, _AI_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, _NO_RELAY, status=503)

    def work():
        PersonalityStore(state.relay_dir).delete(pid)
        send_json_response(handler, {"ok": True, "deleted": pid})
        return True

    return _guarded(handler, work)
