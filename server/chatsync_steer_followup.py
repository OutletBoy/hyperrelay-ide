"""The server's own follow-up -- for words left waiting with no page to send them.

phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md,
slice A item 3). When an answer ends with steer messages still waiting, a page
showing the chat claims them and starts the follow-up turn at once
(``js/features/chatsync/chat-steer.js``). No page may be showing it: the
phone that sent them went to sleep and the computer shows another chat. Then
the words must not wait until somebody next writes in that chat -- hours
later, perhaps on another model.

So when an answer that owned the chat's hold ends (``after_turn``, from
``server/routes/engine_rebuild_turn.py``), and when a claim's lease runs out
with its words back waiting (``after_lease``), the server looks again after
``GRACE_S`` seconds. It sends the follow-up itself, on the SAME agent as the
answer that ended, only if all of these still hold:

  * no page or server claimed the chat's waiting words since (a page that
    took charge -- even one whose send then failed -- decides; never twice);
  * no answer is running in the chat (that answer's first step reads them);
  * the words are still waiting, and the open project is still the one they
    were written in (a switch leaves them for their own project);
  * the server has not tried twice already since that answer ended (a send
    that keeps failing leaves the words waiting; it never loops).

It goes through the same two routes a page uses: ``/api/send`` (the hold,
the saved message, every page told, the claim confirmed) and then the Rebuild
stream (``handle_stream``), with no page on the other end (``_Unattended``).
Every page of the chat sees it the way it sees an answer from another device.
Nobody is there to answer a tool approval or a question, so the unattended
answer ends at one (saved as interrupted, the hold let go) rather than
holding the chat for nobody; the person continues it from the chat.

stopall-a: an answer the person STOPPED sends no follow-up (``mark_stopped``,
from ``engine_rebuild_turn``): its waiting words stay waiting, visible, and
are never sent on their own -- not at its end, not when a claim's lease runs
out -- until the chat's next send begins (``send_began``).
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import uuid
from typing import Any, Optional

_log = logging.getLogger(__name__)

# How long after the answer ends the server waits for a page to take the
# words (a page that shows the chat takes them within about a second).
GRACE_S = float(os.environ.get("HR_STEER_SERVER_FOLLOWUP_S") or 5.0)
# The device an unattended follow-up is shown as, when the words carry none.
DEVICE = "HyperRelay"
# Stream frames that wait for the person: nobody is there to answer them.
_NEEDS_PERSON = re.compile(rb"^event:\s*(approval_request|user_question)\b", re.MULTILINE)
# What of the ended answer's request the follow-up does not carry over.
_NOT_CARRIED = ("message", "action_id", "session_id", "content_parts", "attachments", "images")

_lock = threading.Lock()
_last: dict[tuple[int, str], dict[str, Any]] = {}
_timers: set[threading.Timer] = set()
_tries: dict[tuple[int, str], int] = {}
_stopped: set[tuple[int, str]] = set()   # chats whose answer the person stopped
MAX_TRIES = 2


def after_turn(chat_id: str, data: dict, inbox=None) -> None:
    """An answer that owned *chat_id*'s hold is ending (called before its
    hold is let go, so no page's claim can come before the mark). *inbox* is
    the one the answer was bound in (``chatsync_steer.inbox_of``): only ITS
    words are followed up, with this answer's request, and only while its
    project is open -- never another project's same-named chat."""
    try:
        inbox = inbox if inbox is not None else _inbox()
        with _lock:
            _last[(id(inbox), chat_id)] = {k: v for k, v in (data or {}).items()
                                           if k not in _NOT_CARRIED}
            _tries[(id(inbox), chat_id)] = 0
        _schedule(inbox, chat_id, inbox.claims_made(chat_id))
    except Exception:  # noqa: BLE001 -- never fail the answer that is ending
        _log.exception("Could not watch the waiting words of %s", chat_id)


def after_lease(inbox, chat_id: str) -> None:
    """A claim's lease ran out and its words are waiting again (a chat whose
    answer the person stopped: they wait for the person)."""
    with _lock:
        if (id(inbox), chat_id) in _stopped:
            return
    _schedule(inbox, chat_id, inbox.claims_made(chat_id))


def mark_stopped(inbox, chat_id: str) -> None:
    """The person stopped *chat_id*'s answer: no follow-up is sent for its
    waiting words until the chat's next send begins. A look already
    scheduled finds the mark and sends nothing."""
    with _lock:
        _stopped.add((id(inbox), chat_id))


def send_began(inbox, chat_id: str) -> None:
    """A new answer in *chat_id* owns the hold: the Stop mark is spent."""
    with _lock:
        _stopped.discard((id(inbox), chat_id))


def cancel_all() -> None:
    """Stop every pending look (tests; a server shutting down)."""
    with _lock:
        timers = list(_timers)
        _timers.clear()
        _last.clear()
        _tries.clear()
        _stopped.clear()
    for timer in timers:
        timer.cancel()


def _inbox():
    from server import chatsync_steer
    return chatsync_steer._inbox()


def _schedule(inbox, chat_id: str, mark: int) -> None:
    timer = threading.Timer(GRACE_S, lambda: _check(inbox, chat_id, mark, timer))
    timer.daemon = True
    with _lock:
        _timers.add(timer)
    timer.start()


def _check(inbox, chat_id: str, mark: int, timer=None) -> None:
    with _lock:
        _timers.discard(timer)
        data = _last.get((id(inbox), chat_id))
    try:
        claimed = _claim_if_nobody_did(inbox, chat_id, mark, data)
    except Exception:  # noqa: BLE001
        _log.exception("Could not start the follow-up of %s", chat_id)
        return
    if claimed:
        worker = threading.Thread(target=_run, args=(inbox, chat_id, claimed, data),
                                  name="steer-follow-up", daemon=True)
        worker.start()


def _claim_if_nobody_did(inbox, chat_id, mark, data) -> Optional[dict]:
    from server.chatsync import TurnGate
    from server.chatsync_steer import SteerInbox, _watch_lease
    if data is None or not SteerInbox.is_current(inbox) or _inbox() is not inbox:
        return None                     # another project is open: they wait for theirs
    if inbox.claims_made(chat_id) != mark:
        return None                     # a page took charge of them
    if TurnGate.get_instance().live(chat_id) is not None:
        return None                     # an answer runs: its first step reads them
    key = (id(inbox), chat_id)
    with _lock:
        if key in _stopped:
            return None                 # the person stopped the answer: they wait
        if _tries.get(key, 0) >= MAX_TRIES:
            return None                 # it failed twice: the words wait for the person
        _tries[key] = _tries.get(key, 0) + 1
    claimed = inbox.claim(chat_id)
    if not claimed["claim"]:
        return None
    _watch_lease(inbox, chat_id, inbox.lease_s)
    return claimed


def _run(inbox, chat_id: str, claimed: dict, data: dict) -> None:
    """Send the claimed words as the next message of the chat, then answer
    it: /api/send first (it confirms the claim), then the Rebuild stream."""
    items = claimed["items"]
    words = "\n\n".join(item["text"] for item in items)
    action_id = "follow-up-" + uuid.uuid4().hex
    send = _Unattended({
        "message": words, "target": data.get("agent_id") or "", "chat": chat_id,
        "action_id": action_id, "steer_claim": claimed["claim"],
        "device_name": items[0].get("device_name") or DEVICE,
    })
    try:
        from server.routes.chat import _post_send
        _post_send(send)
    except Exception:  # noqa: BLE001
        _log.exception("The follow-up of %s could not be sent", chat_id)
    if send.status != 200:
        inbox.release_claim(chat_id, claimed["claim"])      # waiting again, never lost
        return
    stream = dict(data, message=words, action_id=action_id, session_id=None)
    try:
        from server.routes.engine_rebuild_stream import handle_stream
        handle_stream(_Unattended(), stream)
    except Exception:  # noqa: BLE001 -- the stream saved and released what it could
        _log.exception("The follow-up answer of %s failed", chat_id)


class _Sink:
    """Where an unattended answer's frames go: nowhere, until one asks the
    person for something -- then the answer is told nobody is there."""

    def __init__(self) -> None:
        self.frames = 0

    def write(self, data) -> int:
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        if _NEEDS_PERSON.search(raw):
            raise BrokenPipeError("nobody is here to answer")
        self.frames += 1
        return len(raw)

    def flush(self) -> None:
        pass


class _Unattended:
    """The request/response surface the routes use, with no page behind it."""

    def __init__(self, body: Optional[dict] = None) -> None:
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = _Sink()
        self.status: Optional[int] = None
        self.client_address = ("127.0.0.1", 0)
        self.path = ""

    def send_response(self, status, message=None) -> None:
        self.status = status

    def send_header(self, *_args) -> None:
        pass

    def end_headers(self) -> None:
        pass
