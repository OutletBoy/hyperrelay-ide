"""Steer message routes (phonesend-3; the state lives in server/chatsync_steer.py).

  GET  /api/chatsync/steer?chat=       what is waiting (with each one's mode),
                                       whether an answer is arriving, and what
                                       became of recent ids (a page that was
                                       away reconciles what it shows);
  POST /api/chatsync/steer             hold a message for the answer arriving
                                       now: {chat, message, action_id,
                                       device_name}. 409 no_turn when nothing
                                       is answering: the page sends it as an
                                       ordinary message;
  POST /api/chatsync/steer/cancel      take a waiting message back: {chat, id};
  POST /api/chatsync/steer/claim       take them all to start the follow-up
                                       turn: a claim token with a lease;
  POST /api/chatsync/steer/release     that follow-up could not be sent: its
                                       words go back first in line: {chat,
                                       claim}.

/api/send carries the claim token of a follow-up (``steer_claim``):
``refuse_dead_claim`` refuses a send whose claim ran out (its words are
waiting again, or were sent by another page), and ``confirm_send_claim``
marks the words delivered once the send is saved.
"""
from __future__ import annotations

import json

from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state

POST_PATHS = ("/api/chatsync/steer", "/api/chatsync/steer/cancel",
              "/api/chatsync/steer/claim", "/api/chatsync/steer/release")


def _steer():
    from server import chatsync_steer
    chatsync_steer._inbox(getattr(state, "chats_dir", None))
    return chatsync_steer


def get_steer(handler, chat):
    """What is waiting for the answer in this chat, oldest first."""
    from server.chatsync import TurnGate, normalize_chat_id

    steer = _steer()
    chat_id = normalize_chat_id(chat)
    send_json_response(handler, {
        "chat": chat_id,
        "held": TurnGate.get_instance().live(chat_id) is not None,
        "pending": steer.pending(chat_id),
        "outcomes": steer.outcomes(chat_id),
    })
    return True


def handle_post(handler, path):
    if path not in POST_PATHS:
        return False
    data = read_json_body(handler)
    if data is None:
        return True
    steer = _steer()
    try:
        if path == "/api/chatsync/steer":
            return _post_steer(handler, steer, data)
        if path == "/api/chatsync/steer/cancel":
            result = steer.cancel(data.get("chat"), data.get("id"))
            send_json_response(handler, {"ok": True, "status": result["status"],
                                         "item": result["item"]})
            return True
        if path == "/api/chatsync/steer/claim":
            out = steer.claim(data.get("chat"))
            send_json_response(handler, dict(out, ok=True))
            return True
        back = steer.release_claim(data.get("chat"), data.get("claim"))
        send_json_response(handler, {"ok": True, "ids": [i["id"] for i in back]})
        return True
    except ValueError as err:
        send_json_error(handler, str(err), status=400)
        return True
    except OSError:
        # Nothing changed (every save rolls back): the page says so.
        send_json_response(handler, {"ok": False, "error": "could_not_save"}, status=500)
        return True


def _post_steer(handler, steer, data):
    result = steer.post(
        data.get("chat"), data.get("message"),
        steer_id=data.get("action_id"), device_name=data.get("device_name"),
        persist_dir=getattr(state, "chats_dir", None),
    )
    if result["status"] == "no_turn":
        send_json_response(handler, {"ok": False, "error": "no_turn"}, status=409)
        return True
    item = result["item"] or {}
    send_json_response(handler, {"ok": True, "status": "queued", "id": data.get("action_id"),
                                 "duplicate": result["status"] == "duplicate",
                                 "mode": item.get("mode"), "held": bool(item)})
    return True


def refuse_dead_claim(handler, chat_file, action_id, data) -> bool:
    """/api/send, right after it took the chat's hold: a follow-up whose
    claim is no longer live is refused (409 ``claim_expired``) and the hold
    it took is let go, before anything is saved or announced. True when it
    refused and answered."""
    token = (data or {}).get("steer_claim")
    if not token or _steer().hold_claim(chat_file, token):
        return False
    from server.chatsync import TurnGate
    TurnGate.get_instance().end_if(chat_file, action_id)
    body = json.dumps({"error": "claim_expired",
                       "message": "These words are waiting again in the chat."}).encode("utf-8")
    handler.send_response(409)
    handler.send_header("Content-type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return True


def confirm_send_claim(chat_file, data) -> None:
    """/api/send saved the follow-up: its claimed words are delivered."""
    token = (data or {}).get("steer_claim")
    if token:
        _steer().confirm_claim(chat_file, token)
