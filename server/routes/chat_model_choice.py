"""Route handlers for GET and POST /api/chat-model-choice (modeldefaults b + b2).

Validates inputs and delegates all storage and chat-identity logic to
`server.chat_model_choice`.

persona c2a: ``persona`` / ``role`` (this chat's picks) and ``seat_persona`` / ``seat_role``
(the seat override's) take an id that names a real persona or role, or null to clear; the
AI never sets them here (``actor=ai`` -> 403; its switch is makeup_write ``use_persona`` /
role_write ``use_role``). A pick's reply carries ``words`` for the panel to say.

persona d1: ``params`` (an object, or null to clear them all) is this chat's own model
settings -- temperature, top-p, extended thinking, thinking level (service ``PARAMS``); a
key set to null clears that one. Each value is checked (``param_ok``); the AI never sets
them here.

persona d1: POST ``/defaults`` {chat, agent_id} is Make these my defaults (this chat's own
settings copied to the profile, all or nothing; makeup/chat_defaults.py) and POST
``/defaults/undo`` {undo} its Undo. The AI never calls either.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from server import chat_model_choice as service
from server.engine_rebuild.makeup import resolve as makeup_resolve
from server.engine_rebuild.makeup import store as makeup_store
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state

_ROUTE = "/api/chat-model-choice"
# aimakeup b1: the chat's own make-up and the seat override, beside model and effort.
_MAKEUP_ARGS = {"makeup": "makeup", "seat_override": "seat_on", "seat_makeup": "seat_makeup"}
# persona c2a: this chat's persona and role, and the seat override's.
_PICK_KEYS = ("persona", "role", "seat_persona", "seat_role")
_MAKEUP_KEYS = frozenset(_MAKEUP_ARGS) | frozenset(_PICK_KEYS) | {"params"}
NO_PERSONA = "There is no persona with that id."
NO_ROLE = "There is no role with that id."


def _pick_name(key: str, value) -> str | None:
    """The display name of the persona or role *value* names, else None."""
    if not isinstance(value, str) or not value:
        return None
    if key.endswith("persona"):
        return makeup_resolve.persona_name(state.relay_dir, value)
    return makeup_resolve.role_name(state.relay_dir, value)


def _pick_refusal(data: dict) -> str | None:
    """The sentence for a pick naming no persona or role (null clears; an id must exist)."""
    for key in _PICK_KEYS:
        if key in data and data[key] is not None and _pick_name(key, data[key]) is None:
            return NO_PERSONA if key.endswith("persona") else NO_ROLE
    return None


def _pick_words(data: dict) -> str:
    """What the panel says after a pick: one sentence per pick sent."""
    words = []
    for key in _PICK_KEYS:
        if key not in data:
            continue
        kind = "persona" if key.endswith("persona") else "role"
        where = "this chat" if not key.startswith("seat_") else "this seat"
        name = _pick_name(key, data[key])
        if name is None:
            words.append(f"{where[0].upper()}{where[1:]} uses the seat's own {kind} again."
                         if where == "this chat" else
                         f"This seat uses its usual {kind} again.")
        elif kind == "persona":
            words.append(f"Using {name} in {where}.")
        elif data[key] == "default":
            words.append(f"Using no role in {where}.")
        else:
            words.append(f"Using the role {name} in {where}.")
    return " ".join(words)


def _makeup_refusal(data: dict, keys) -> tuple[int, str] | None:
    """(status, the store's sentence) for a make-up save this route refuses, else None.
    The AI never sets a make-up here (``actor=ai``, as routes/makeup.py)."""
    if not keys:
        return None
    if data.get("actor", "user") == "ai":
        return 403, makeup_store.AI_ROUTE_REFUSAL
    if "seat_override" in data and not isinstance(data["seat_override"], bool):
        return 400, makeup_store.SEAT_SWITCH_NOT_BOOL
    for key in ("makeup", "seat_makeup"):
        if key in data and data[key] is not None and not isinstance(data[key], dict):
            return 400, makeup_store.CHAT_MAKEUP_NOT_OBJECT
    params = data.get("params")
    if "params" in data and params is not None and (not isinstance(params, dict) or any(
            v is not None and not service.param_ok(k, v) for k, v in params.items())
            or any(k not in service.PARAMS for k in params)):
        return 400, service.PARAM_BAD
    return None


def handle_get(handler, path, query):
    """GET /api/chat-model-choice?chat=<filename>"""
    if path.rstrip("/") != _ROUTE:
        return False
    raw_chat = (query.get("chat") or [""])[0]
    chat_file = service.safe_chat_filename(raw_chat)
    if not chat_file:
        send_json_error(handler, "Valid chat filename is required", status=400)
        return True
    try:
        result = service.read_choices(state.chats_dir, chat_file)
        send_json_response(handler, result, status=200)
    except Exception as exc:
        send_json_error(handler, str(exc), status=500)
    return True


def _defaults(handler, sub: str, data: dict) -> bool:
    """persona d1: Make these my defaults, and its Undo."""
    from server.engine_rebuild.makeup import chat_defaults
    if data.get("actor", "user") == "ai":
        send_json_error(handler, makeup_store.AI_ROUTE_REFUSAL, status=403)
        return True
    manager = state.get_agent_manager(state.relay_dir)
    try:
        if sub == "/defaults/undo":
            reply = chat_defaults.undo_defaults(manager, state.relay_dir, state.chats_dir,
                                                data.get("undo"))
        else:
            chat_file = service.safe_chat_filename(data.get("chat"))
            if not chat_file:
                send_json_error(handler, "Valid chat filename is required", status=400)
                return True
            reply = chat_defaults.make_defaults(manager, state.relay_dir, state.chats_dir,
                                                chat_file, data.get("agent_id"))
    except chat_defaults.DefaultsRefused as exc:
        send_json_error(handler, str(exc), status=exc.status)
        return True
    send_json_response(handler, reply, status=200)
    return True


def handle_post(handler, path):
    """POST /api/chat-model-choice"""
    parsed = urlparse(path)
    sub = {_ROUTE: "", _ROUTE + "/defaults": "/defaults",
           _ROUTE + "/defaults/undo": "/defaults/undo"}.get(parsed.path.rstrip("/"))
    if sub is None:
        return False
    data = read_json_body(handler)
    if data is None:
        return True
    if not isinstance(data, dict):
        send_json_error(handler, "JSON object body is required", status=400)
        return True
    if parse_qs(parsed.query).get("actor", ["user"])[0] == "ai":
        data = dict(data, actor="ai")   # the query's actor counts as the body's
    if sub:
        return _defaults(handler, sub, data)

    chat_file = service.safe_chat_filename(data.get("chat"))
    if not chat_file:
        send_json_error(handler, "Valid chat filename is required", status=400)
        return True

    try:
        if "choices" in data:
            incoming = data.get("choices")
            if not isinstance(incoming, dict):
                send_json_error(handler, "choices must be an object", status=400)
                return True
            ok, result = service.write_choices_bulk(
                state.chats_dir,
                chat_file,
                incoming,
                if_missing=bool(data.get("if_missing", False)),
            )
        else:
            agent_id = data.get("agent_id")
            if not isinstance(agent_id, str) or not agent_id.strip():
                send_json_error(handler, "agent_id is required", status=400)
                return True
            has_model = "model" in data
            has_effort = "effort" in data
            makeup_keys = _MAKEUP_KEYS & set(data)
            if not has_model and not has_effort and not makeup_keys:
                send_json_error(handler, "model or effort is required", status=400)
                return True
            refused = _makeup_refusal(data, makeup_keys)
            if refused:
                send_json_error(handler, refused[1], status=refused[0])
                return True
            pick_refused = _pick_refusal(data)
            if pick_refused:
                send_json_error(handler, pick_refused, status=400)
                return True
            model = data.get("model") if has_model else service.UNSET
            if has_model and model is not None and not isinstance(model, str):
                send_json_error(handler, "model must be a string or null", status=400)
                return True
            # Non-string effort is dropped to Default by service.clean_effort (E1).
            effort = data.get("effort") if has_effort else service.UNSET
            try:
                ok, result = service.write_choice(
                    state.chats_dir, chat_file, agent_id, model=model, effort=effort,
                    **{arg: data[key] for key, arg in _MAKEUP_ARGS.items() if key in data},
                    **{key: data[key] for key in _PICK_KEYS if key in data},
                    **({"params": data["params"]} if "params" in data else {}),
                )
            except OSError:
                send_json_error(handler, makeup_resolve.SAVE_FAILED, status=500)
                return True
            if ok and any(key in data for key in _PICK_KEYS):
                result = dict(result, words=_pick_words(data))

        if ok:
            send_json_response(handler, result, status=200)
        else:
            code = int(result.get("code") or 400)
            send_json_error(handler, str(result.get("error") or "Invalid request"), status=code)
    except Exception as exc:
        send_json_error(handler, str(exc), status=500)
    return True
