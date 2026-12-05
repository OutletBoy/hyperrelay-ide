"""Steer messages -- what the person sends while an answer is still arriving.

phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
A send during a turn in flight neither waits nor restarts the answer. It is
held (``server/chatsync_steer_inbox.py``, on disk beside the chats) until one
of three things takes it:

  * the running turn reaches its next step and its model can take it there
    -- decided from the RESOLVED capability profile of that answer's model
    (``server/engine_rebuild/steer_capability.py``: a model that runs tool
    steps has a step boundary), never from a list of names. The agent loop
    asks for the messages of its session (``take_for_session``) before it
    compiles the next request; the model reads them inside the SAME turn.
    They are saved to the chat as the person's messages and every page is
    told (``steer_delivered``). A message is marked ``mode: "steer"`` then;
  * the turn ends with it still here (a model with no step boundary --
    ``mode: "wait"`` --, a reply with no further step, or Stop). A page on
    the chat claims it (``claim``: a token with a lease) and sends the
    follow-up turn with it at once; the send confirms the claim. A claim
    nobody confirms in time comes back waiting, and a late send with it is
    refused, so the words are neither lost nor sent twice;
  * the person cancels it (``cancel``), atomically with delivery: a cancel
    that loses the race changes nothing.

The agent loop knows sessions, not chats: the Rebuild stream that owns the
chat's hold binds its session to the chat for as long as it runs
(``server/routes/engine_rebuild_turn.py``), keyed on that stream's action id
so an older stream ending late cannot unbind a newer one, with whether its
model steers. A session that is not bound takes nothing.

A message is held only while the answer is live, checked and added under the
turn hold's own lock (``TurnGate.while_live``), so the answer cannot end in
between. Its action id is its identity: a repeated id is the same message,
never a second copy, also after it was read, handed over or cancelled. A save
that fails holds nothing, and a delivery the chat cannot save reads nothing
(the words stay waiting and the pages hear ``steer_not_read``). The chat is
saved before the inbox's record of the delivery: losing the words is worse
than a duplicate, and a crash in between leaves them in the chat, where a
restart finds them and does not send them again.

Each project (chats folder) has its own inbox; a running answer keeps the
inbox it was bound in, even if the person switches project meanwhile. An
answer that ends with words waiting and no page to take them gets its
follow-up from the server (``server/chatsync_steer_followup.py``).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from server.chatsync import TurnGate, normalize_chat_id
from server.chatsync_steer_inbox import (  # noqa: F401 -- re-exported for callers and tests
    CLAIM_LEASE_S, DONE_IDS_KEPT, INBOX_DIRNAME, SteerInbox, announce as _announce,
)

# The page's action id: crypto.randomUUID() or the "act-<ms>-<hex>" fallback
# (js/features/chatsync/chat-sync.js newActionId). 128 is far above both.
STEER_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_log = logging.getLogger(__name__)


def check_steer_id(steer_id) -> str:
    """The action id, or ValueError when it is not one a page makes."""
    if not isinstance(steer_id, str) or not STEER_ID_PATTERN.fullmatch(steer_id):
        raise ValueError("action_id must be 1-128 letters, digits, '-', '_', '.' or ':'")
    return steer_id


# Which inbox each bound session reads: the one of the project it was bound
# in, whatever project is open when it next takes a step.
_sessions: dict[str, SteerInbox] = {}
_sessions_lock = threading.Lock()


def _inbox(persist_dir=None) -> SteerInbox:
    """The inbox of *persist_dir*, or of the open project's chats folder."""
    if persist_dir is None:
        try:
            from server.routes.shared_state import state
            persist_dir = getattr(state, "chats_dir", None)
        except Exception:
            persist_dir = None
    return SteerInbox.get_instance(persist_dir=persist_dir)


def inbox_of(session_id) -> SteerInbox:
    """The inbox *session_id* was bound in (its answer's project), or the
    open project's when it is not bound."""
    return _session_inbox(session_id)


def _session_inbox(session_id) -> SteerInbox:
    with _sessions_lock:
        inbox = _sessions.get(str(session_id)) if session_id else None
    if inbox is not None and SteerInbox.is_current(inbox):
        return inbox
    return _inbox()


def post(chat, text, *, steer_id, device_name=None, persist_dir=None) -> dict[str, Any]:
    """Hold *text* for the answer arriving in *chat* now.

    ``{"status": "queued", "item": ...}`` (the item's ``mode`` says whether
    that answer reads it at its next step or when its reply ends);
    ``{"status": "duplicate", "item": <the waiting item, or None once claimed,
    delivered or cancelled>}`` for an id seen already; or ``{"status":
    "no_turn"}`` when nothing is answering in the chat (a stale hold counts as
    nothing) -- then nothing is held and the page sends it as an ordinary
    message. Raises ValueError on empty or blank text or a bad id, and the
    save's own error when the inbox cannot be written (nothing held). There
    is no length limit beyond the one every send has (none of its own).
    """
    chat_id = normalize_chat_id(chat)
    words = text if isinstance(text, str) else ""
    if not words.strip():
        raise ValueError("message is required")
    steer_id = check_steer_id(steer_id)
    inbox = _inbox(persist_dir)
    known = inbox.known(chat_id, steer_id)
    if known is not None:
        return {"status": "duplicate", "item": known[0]}
    item = {
        "id": steer_id,
        "text": words,
        "device_name": device_name if isinstance(device_name, str) else None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ts": time.time(),
    }
    live, result = TurnGate.get_instance().while_live(chat_id, lambda: inbox.add(chat_id, item))
    if not live:
        return {"status": "no_turn"}
    held, fresh = result
    return {"status": "queued" if fresh else "duplicate", "item": held}


def cancel(chat, steer_id) -> dict[str, Any]:
    """Take a waiting message back, atomically with its delivery: ``{"status":
    "cancelled", "item": ...}`` (every page removes it; ``steer_cancelled``),
    or ``claimed`` / ``delivered`` when delivery won and nothing changed. An
    id the server never held is refused from then on (its send may still be
    on its way). ValueError on a bad id."""
    return _inbox().cancel(normalize_chat_id(chat), check_steer_id(steer_id))


def pending(chat) -> list[dict[str, Any]]:
    return _inbox().pending(normalize_chat_id(chat))


def outcomes(chat) -> dict[str, str]:
    """Recent ids of *chat* and what became of them (``claimed``,
    ``delivered``, ``cancelled``), for a page that was away."""
    return _inbox().outcomes(normalize_chat_id(chat))


def claim(chat) -> dict[str, Any]:
    """Hand every pending message of *chat* to the page starting the
    follow-up turn: ``{"claim": token, "items": [...], "lease_s": n}``.
    Handed over once. The send that carries the token confirms it
    (``hold_claim`` then ``confirm_claim``, in /api/send); if none does before
    the lease runs out, the words come back waiting (``steer_queued`` with
    ``restored: "lease_expired"``)."""
    chat_id = normalize_chat_id(chat)
    inbox = _inbox()
    out = inbox.claim(chat_id)
    if out["claim"]:
        _watch_lease(inbox, chat_id, inbox.lease_s)
    return out


def hold_claim(chat, token) -> bool:
    """True when *token* is a live claim of *chat* (its lease restarts)."""
    return bool(token) and _inbox().hold_claim(normalize_chat_id(chat), str(token))


def confirm_claim(chat, token) -> bool:
    return bool(token) and _inbox().confirm_claim(normalize_chat_id(chat), str(token))


def release_claim(chat, token) -> list[dict[str, Any]]:
    """Words of a follow-up that could not be sent go back first in line,
    shown waiting on every page. Nothing for a token no longer live."""
    if not isinstance(token, str) or not token:
        raise ValueError("claim is required")
    return _inbox().release_claim(normalize_chat_id(chat), token)


def _watch_lease(inbox: SteerInbox, chat_id: str, delay: float) -> None:
    """Put back the words of a claim nobody confirmed when its lease runs out
    (every read also does it, this makes it happen with no read at all)."""
    def fire():
        if not SteerInbox.is_current(inbox):
            return
        try:
            left = inbox.expire(chat_id)
        except Exception:  # noqa: BLE001
            _log.exception("Could not put back the claimed words of %s", chat_id)
            return
        if left is not None:
            _watch_lease(inbox, chat_id, left)
        elif inbox.pending(chat_id):
            # Back and waiting: if no page takes them, the server sends them.
            from server import chatsync_steer_followup
            chatsync_steer_followup.after_lease(inbox, chat_id)
    timer = threading.Timer(max(0.0, delay) + 0.05, fire)
    timer.daemon = True
    timer.start()


def bind(session_id, chat, action_id=None, steers: bool = False) -> None:
    """Bind the answer's agent session to *chat*. *steers*: its model reads a
    message at a step boundary (``steer_capability.turn_can_steer``); the
    default is the safe floor, read when the reply ends."""
    if session_id:
        inbox = _inbox()
        inbox.bind(str(session_id), normalize_chat_id(chat), action_id, steers)
        with _sessions_lock:
            _sessions[str(session_id)] = inbox


def unbind(session_id, chat, action_id=None) -> None:
    if session_id:
        inbox = _session_inbox(session_id)
        inbox.unbind(str(session_id), normalize_chat_id(chat), action_id)
        if inbox.bound_chat(str(session_id)) is None:
            with _sessions_lock:
                if _sessions.get(str(session_id)) is inbox:
                    _sessions.pop(str(session_id), None)


def bound_chat(session_id) -> Optional[str]:
    return _session_inbox(session_id).bound_chat(session_id)


def take_for_session(session_id) -> list[str]:
    """``take_noted_for_session``'s messages as typed, with no clock note."""
    return [text for text, _note in _take_items(session_id)]


def take_noted_for_session(session_id) -> list[str]:
    """The messages as the running turn reads them (``steer_delivery``):
    each behind the clock note of the entry it was saved as (toolsfirst S1),
    the same bytes the history builder gives that entry on every later
    request, so the next request replays what this one sent. Words kept only
    in memory (no chat on disk) take their own posted time."""
    from server.engine_rebuild.model_notes import join_note
    return [join_note(note, text) for text, note in _take_items(session_id)]


def _take_items(session_id) -> list[tuple[str, str]]:
    """``(text, clock note)`` for each message the running turn of
    *session_id* reads at this step, oldest first: at its first step
    always, at later steps only when its model steers. Saved to the chat as the person's messages and announced as
    delivered. Empty when the session is not bound or nothing is taken --
    and when the words could not be saved into the chat: then they stay
    waiting, unread, and the pages are told (``steer_not_read``), since the
    saved chat must match what the model read. The chat is saved first; a
    failure of the inbox's own record after it only costs a log line (the
    words are in the chat, and a restart does not send them again)."""
    inbox = _session_inbox(session_id)
    saved: dict[str, dict] = {}

    def save(chat_id, items):
        if inbox.persist_dir is None or not (inbox.persist_dir / chat_id).is_file():
            return                      # no chat on disk (a chat kept in memory only)
        from server.routes import chat_history_writer
        for entry in chat_history_writer._append_user_entries(inbox.persist_dir / chat_id, items):
            saved[entry["id"]] = entry

    try:
        chat_id, items = inbox.take_for_session(session_id, save=save)
    except Exception:  # noqa: BLE001 -- this turn goes on; the words wait
        chat_id = inbox.bound_chat(session_id)
        _log.exception("Could not save the steer messages of %s; they stay waiting", chat_id)
        if chat_id:
            waiting = inbox.pending(chat_id)
            _announce(chat_id, "steer_not_read", {"ids": [i["id"] for i in waiting]},
                      persist_dir=inbox.persist_dir)
        return []
    if not items:
        return []
    for item in items:
        message = saved.get(item["id"]) or {"id": item["id"], "sender": "User",
                                            "message": item["text"], "steer": True}
        _announce(chat_id, "message_added", {"message": message}, action_id=item["id"],
                  device_name=item.get("device_name"), persist_dir=inbox.persist_dir)
    _announce(chat_id, "steer_delivered", {"ids": [i["id"] for i in items]},
              persist_dir=inbox.persist_dir)
    from server.engine_rebuild.model_notes import clock_note
    return [(i["text"], clock_note((saved.get(i["id"]) or i).get("timestamp"))) for i in items]
