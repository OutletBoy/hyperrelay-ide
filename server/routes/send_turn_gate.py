"""The chat's hold, as /api/send takes it (``server/routes/chat.py::_post_send``).

A send begins the chat's turn: it takes the hold (``TurnGate.try_begin``) or is
refused with 409 ``turn_in_flight`` (announced to every page as
``turn_rejected``) when an answer is already arriving there. A follow-up that
carries a steer claim which is no longer live is refused too (409
``claim_expired``, the hold let go -- ``chatsync_steer_routes.refuse_dead_claim``),
before anything is saved. A send the person stopped before it was saved is
refused with 409 ``send_stopped`` (``turn_cancel.send_stopped``; stopall-e
fix round 2), checked before and again after the hold is taken, so a Stop
racing the hold never leaves it held. Otherwise every page hears ``turn_started``,
announced in one step with the hold (``chatsync.announce_turn_started``), so a
Stop that ended the hold first is never followed by it (stopall-e-fix3).

When the message is saved, ``turn_saved`` confirms the follow-up's claim:
its words were sent as this message (phonesend-3,
docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
"""
from __future__ import annotations

import json

from server.chatsync import record_mutation

BUSY_MESSAGE = "This chat is already answering. Your draft is still in the composer."
#: stopall-e-fix2: the page that sent it pressed Stop before the save; nothing is saved.
STOPPED_MESSAGE = "You stopped this message before it was saved, so it was not sent."


def _refuse(handler, error: str, message: str) -> bool:
    """Answer the send 409 with *error* and *message*; False (the route returns)."""
    payload = json.dumps({"error": error, "message": message}).encode("utf-8")
    handler.send_response(409)
    handler.send_header("Content-type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)
    return False


def begin_turn(handler, chat_file: str, data: dict, chats_dir) -> bool:
    """Take *chat_file*'s hold for this send. True when the send goes on;
    False when it was refused and answered here (the route just returns)."""
    action_id = data.get("action_id")
    device_name = data.get("device_name")
    from server.chatsync import TurnGate
    from server.engine_rebuild.turn_cancel import send_stopped
    if send_stopped(action_id, chat_file):          # stopall-e-fix2: the person stopped it first
        return _refuse(handler, "send_stopped", STOPPED_MESSAGE)
    gate = TurnGate.get_instance()
    accepted, _held = gate.try_begin(
        chat_file, action_id=action_id, device_name=device_name, persist_dir=chats_dir,
    )
    if not accepted:
        _announce(chat_file, "turn_rejected", {"error": "turn_in_flight"}, action_id, device_name,
                  chats_dir)
        return _refuse(handler, "turn_in_flight", BUSY_MESSAGE)
    if send_stopped(action_id, chat_file):          # the Stop landed while the hold was taken
        gate.end_if(chat_file, action_id)
        return _refuse(handler, "send_stopped", STOPPED_MESSAGE)
    from server.routes.chatsync_steer_routes import refuse_dead_claim
    if refuse_dead_claim(handler, chat_file, action_id, data):
        return False
    from server.chatsync import announce_turn_started, end_stopped_hold
    # stopall-e-fix3: announced in one step with the hold. The only thing that
    # ends this unstreamed hold in this window is the person's Stop, which has
    # already told every page turn_ended -- so nothing is announced after it.
    if not announce_turn_started(chat_file, action_id, device_name, chats_dir):
        return _refuse(handler, "send_stopped", STOPPED_MESSAGE)
    if send_stopped(action_id, chat_file):          # the Stop landed while it was announced
        end_stopped_hold(chat_file, action_id, chats_dir)   # turn_ended follows turn_started
        return _refuse(handler, "send_stopped", STOPPED_MESSAGE)
    return True


def turn_saved(chat_file: str, data: dict) -> None:
    """The send's message is saved: a follow-up's claimed words are sent."""
    from server.routes.chatsync_steer_routes import confirm_send_claim
    confirm_send_claim(chat_file, data)


def _announce(chat_file, kind, payload, action_id, device_name, chats_dir) -> None:
    try:
        record_mutation(chat_file, kind, payload, action_id=action_id,
                        device_name=device_name, persist_dir=chats_dir)
    except Exception:  # noqa: BLE001 -- an announcement never fails the send
        pass
