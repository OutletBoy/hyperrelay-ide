"""chatsync routes -- GET /api/chatsync/events?chat=&after= (catch-up),
GET /api/chatsync/turn?chat= (is an answer arriving in this chat now), and the
phonesend-3 steer messages (GET/POST /api/chatsync/steer and its cancel,
claim and release paths; handled in server/routes/chatsync_steer_routes.py).

A gapped subscriber asks for everything after N. This is a fetch on the
event log, not a second stream. Phoneaccess already gates every request
via PhoneAccessMixin on RelayHandler.
"""

from server.routes.handler_utils import send_json_response, send_json_error
from server.routes.shared_state import state


def handle_get(handler, path, query):
    if path == "/api/chatsync/events" or path.startswith("/api/chatsync/events"):
        return _get_events(handler, query)
    if path == "/api/chatsync/turn":
        return _get_turn(handler, query)
    if path == "/api/chatsync/steer":
        from server.routes.chatsync_steer_routes import get_steer
        raw = query.get("chat") if query else None
        return get_steer(handler, raw[0] if isinstance(raw, list) and raw else raw)
    return False


def handle_post(handler, path):
    from server.routes.chatsync_steer_routes import handle_post as steer_post
    return steer_post(handler, path)


def _get_events(handler, query):
    from server.chatsync import ChatEventLog, catchup

    chat_raw = query.get("chat") if query else None
    chat_id = chat_raw[0] if isinstance(chat_raw, list) and chat_raw else (chat_raw or "")
    after_raw = query.get("after", ["0"]) if query else ["0"]
    after = after_raw[0] if isinstance(after_raw, list) and after_raw else after_raw

    persist = getattr(state, "chats_dir", None)
    ChatEventLog.get_instance(persist_dir=persist)
    try:
        body = catchup(chat_id, after, persist_dir=persist)
    except ValueError as err:
        send_json_error(handler, str(err), status=400)
        return True
    send_json_response(handler, body)
    return True


def _get_turn(handler, query):
    """GET /api/chatsync/turn?chat= -- is an answer arriving in this chat now?

    A page that loads mid-answer missed ``turn_started``; it reads this once
    to show the lock and its reason instead of letting a send fail with 409.
    A stale hold (nothing arrived for the idle bound) reads as free.
    """
    from server.chatsync import TurnGate, normalize_chat_id

    chat_raw = query.get("chat") if query else None
    chat_raw = chat_raw[0] if isinstance(chat_raw, list) and chat_raw else chat_raw
    chat_id = normalize_chat_id(chat_raw)
    held = TurnGate.get_instance().live(chat_id)
    send_json_response(handler, {
        "chat": chat_id,
        "held": held is not None,
        "device_name": (held or {}).get("device_name"),
    })
    return True
