"""The chat's one-answer hold, as a Rebuild stream sees it.

``/api/send`` takes a per-chat hold (``TurnGate.try_begin``) under the
``action_id`` the page sent, and every open page locks its composer on
``turn_started``. Only ``turn_ended`` unlocks them. This module is how the
Rebuild stream route (``handle_stream`` in ``engine_rebuild_stream.py``) keeps
its side of that contract -- for the ONE stream that owns the hold, named by
the same ``action_id`` in the stream request:

* while the owning stream writes frames, its hold is kept fresh
  (``TurnGate.touch_if``) so a long answer is never treated as stale and
  taken over by another page;
* when the owning stream ends -- normally, on error, on the person's Stop,
  because the client went away, or because the request was refused -- its
  hold is released and ``turn_ended`` is broadcast through
  ``note_sse_frame``, which ends the hold only while the ``action_id`` still
  matches (``TurnGate.end_if``).

A stream that owns no hold -- Regenerate, Edit and Resume skip ``/api/send``
and send no ``action_id``, or an id that is not the holder's -- neither
touches nor releases anything and broadcasts nothing. So it can never unlock
the pages while another device's answer is arriving, and an old stream that
lost its hold to a stale takeover cannot release the newer one.

While the owning stream runs, its agent session is also bound to the chat
(``chatsync_steer.bind``, keyed on this stream's action id so that an older
stream ending late cannot unbind it), with whether its model can read a
message at a step boundary: that is how the agent loop finds the messages
the person sends while this answer arrives (phonesend-3 steer messages).
When it ends, words still waiting are watched for a few seconds; if no page
takes them, the server sends the follow-up (``chatsync_steer_followup``) --
except after the person's Stop (stopall-a): then the words wait for the
person, and ``turn_ended`` carries the reason ``stopped``, so every page --
not only the one that pressed Stop -- knows the answer was stopped.

Frames are NOT routed through ``note_sse_frame`` one by one: that would
broadcast ``message_chunk_streamed`` and paint a second copy of the answer
in every other window (phonesend PS-1 handback, section 6).

A Continue (``continue_of``, keypool-c1d) skips ``/api/send`` but is an answer
all the same, so it takes the chat's hold itself (``take_continue_hold``)
unless it already owns it: every page locks its composer while the reply goes
on, and a Continue while the chat is answering -- a new send, or a Continue
from another device -- is refused with 409 in plain words. The follow-up for
steer words never replays a Continue: it is sent as a new message.
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import contextmanager

from server.chatsync import TurnGate, announce_turn_started, normalize_chat_id, note_sse_frame
from server import chatsync_steer
from server.engine_rebuild import turn_cancel
from server.routes.shared_state import state

_log = logging.getLogger(__name__)


class _TouchingWriter:
    """The handler's output stream, unchanged, except that every write
    counts as the owning answer still arriving."""

    def __init__(self, inner, chat_id: str, action_id) -> None:
        self._inner = inner
        self._chat_id = chat_id
        self._action_id = action_id

    def write(self, data):
        TurnGate.get_instance().touch_if(self._chat_id, self._action_id)
        return self._inner.write(data)

    def __getattr__(self, name):
        return getattr(self._inner, name)


#: The words a Continue refused while the chat is answering reads (409).
CONTINUE_BUSY = ("This chat is already answering. Press Continue again when that answer "
                 "has finished.")

#: The request fields that make a stream a Continue (never carried into the
#: steer follow-up, which is a new message).
_CONTINUE_FIELDS = ("continue_of", "continue_key")


def take_continue_hold(handler, data: dict):
    """``(data, refused)``. A Continue that does not own its chat's hold
    takes it under a new action id (``data`` comes back carrying it, so
    ``turn_scope`` keeps and releases it) and every page hears
    ``turn_started``. When the chat is already answering, the 409 is
    answered here and ``refused`` is True. Any other request: unchanged."""
    data = data or {}
    if not data.get("continue_of"):
        return data, False
    chat_id = normalize_chat_id(data.get("chat"))
    gate = TurnGate.get_instance()
    held = gate.current(chat_id)
    if data.get("action_id") and held and held.get("action_id") == data.get("action_id"):
        return data, False                       # the page took the hold for it
    action_id = "continue_%s" % uuid.uuid4().hex[:12]
    persist_dir = getattr(state, "chats_dir", None)
    accepted, _held = gate.try_begin(chat_id, action_id=action_id,
                                     device_name=data.get("device_name"), persist_dir=persist_dir)
    if not accepted:
        from server.routes.handler_utils import send_json_response
        send_json_response(handler, {"error": "turn_in_flight", "field": "continue_of",
                                     "reason": "answering", "message": CONTINUE_BUSY}, status=409)
        return data, True
    # stopall-e-fix3: announced in one step with the hold; a Stop that ended it
    # first has told every page turn_ended, and its stream starts cancelled.
    announce_turn_started(chat_id, action_id, data.get("device_name"), persist_dir)
    return dict(data, action_id=action_id), False


def release(chat_id: str, action_id, kind: str = "done", reason: str = "stream_end") -> None:
    """Drop the chat's hold and tell every page -- only if ``action_id``
    still owns it."""
    if not action_id:
        return
    frame = "event: %s\ndata: %s\n\n" % (kind, json.dumps({"reason": reason, "chat_file": chat_id}))
    try:
        note_sse_frame(chat_id, frame, persist_dir=getattr(state, "chats_dir", None),
                       action_id=action_id)
    except Exception:  # noqa: BLE001 -- a failed broadcast must not fail the stream
        _log.exception("Could not release the turn hold for %s", chat_id)
        TurnGate.get_instance().end_if(chat_id, action_id)


@contextmanager
def turn_scope(handler, data: dict):
    """Wrap one Rebuild stream: when it carries the ``action_id`` of its
    chat's hold, keep that hold fresh while it writes and release it however
    the stream ends. Yields the normalised chat id."""
    data = data or {}
    chat_id = normalize_chat_id(data.get("chat"))
    action_id = data.get("action_id") or None
    original = getattr(handler, "wfile", None)
    if action_id is None:
        yield chat_id            # owns no hold: touches nothing, releases nothing
        return
    if original is not None:
        handler.wfile = _TouchingWriter(original, chat_id, action_id)
    session_id = _bind_session(data, chat_id, action_id)
    from server import chatsync_steer_followup
    if session_id:   # a new send: an earlier Stop's no-follow-up mark is spent
        chatsync_steer_followup.send_began(chatsync_steer.inbox_of(session_id), chat_id)
    kind, reason = "done", "stream_end"
    turns: list = []
    try:
        with turn_cancel.collect() as turns:   # the turn(s) this stream ran
            yield chat_id
    except BaseException:
        kind, reason = "error", "stream_error"
        raise
    finally:
        if original is not None:
            handler.wfile = original
        stopped = any(t.cancelled for t in turns)
        if session_id:
            # The inbox this answer was bound in: its project, even if the
            # person switched project meanwhile.
            inbox = chatsync_steer.inbox_of(session_id)
            chatsync_steer.unbind(session_id, chat_id, action_id)
            # Words still waiting when it ends, with no page to send them,
            # get their follow-up from the server (before the hold goes, so
            # a page's claim always counts as the page taking charge) --
            # unless the person stopped it: then they wait for the person.
            if stopped:
                chatsync_steer_followup.mark_stopped(inbox, chat_id)
            else:
                follow = {k: v for k, v in data.items() if k not in _CONTINUE_FIELDS}
                chatsync_steer_followup.after_turn(chat_id, follow, inbox)
        # stopall-a-fix: a Stop kept for this send before its stream began is
        # spent or moot once the send is over.
        turn_cancel.drop_pending(action_id)
        release(chat_id, action_id, kind, "stopped" if stopped and kind == "done" else reason)


def _bind_session(data: dict, chat_id: str, action_id):
    """Bind this stream's agent session to the chat when the stream owns the
    chat's hold. Returns the bound session id, or None."""
    held = TurnGate.get_instance().current(chat_id)
    if not held or held.get("action_id") != action_id:
        return None
    try:
        from server.routes.stream_request_parser import _resolve_session_id
        session_id = _resolve_session_id(data)
    except Exception:  # noqa: BLE001 -- no binding costs a follow-up turn, not this one
        _log.exception("Could not bind the steer messages of %s", chat_id)
        return None
    # Whether this answer's model reads a message at its next step comes from
    # its resolved capability profile (steer_capability), never a name list.
    from server.engine_rebuild.steer_capability import request_can_steer
    chatsync_steer.bind(session_id, chat_id, action_id, steers=request_can_steer(data))
    return session_id
