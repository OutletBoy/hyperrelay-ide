"""The steer inbox -- per chat, the messages sent while an answer arrives.

phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
``server/chatsync_steer.py`` is the API the routes and the agent loop call;
this module holds the state behind it, under one lock, on disk beside the
chats (``<chats>/.steer/<chat stem>.json``; the dot keeps it off the chat
list). Every change a page must see is announced as a chatsync event from
under that lock, so no page hears of a change before it is saved.

Per chat:
  * ``pending`` -- waiting, oldest first. Each item: id (the page's action
    id), text, device_name, timestamp, and ``mode``: ``"steer"`` when the
    running answer's model reads it at its next step, ``"wait"`` when it is
    read when the reply ends (the model of that answer runs no tool steps,
    or nothing is bound to read it);
  * ``claims`` -- handed to a page for the follow-up turn, each under a
    token with a LEASE. The send that carries the token confirms it; a
    claim whose lease runs out (the page that took it went away) puts its
    words back first in line and announces them waiting again, so nothing
    is lost, and a late send with the dead token is refused, so nothing is
    sent twice;
  * ``outcomes`` -- what became of recent ids: ``delivered`` (read inside
    the answer), ``sent`` (sent as the follow-up turn, which is a message of
    its own) or ``cancelled``. A repeated id is the same message; a page that
    was away reads here what happened to what it shows.

One inbox per chats folder (per project): a switch to another project uses
that project's inbox, so a same-named chat there never sees these words.

A session is bound to a chat by the stream that owns the chat's hold, with
whether that answer's model can take a message at a step boundary
(``steers``, from its resolved capability profile). The agent loop takes
messages at the FIRST step of a binding whatever the model (nothing has been
sent to the model yet, so they are simply part of the opening), and at later
steps only when ``steers`` is true.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from server.chatsync import record_mutation
from server.core.file_replace import replace_waiting_for_readers

_log = logging.getLogger(__name__)

INBOX_DIRNAME = ".steer"
# How many outcomes per chat are remembered, so a late retry or a page that
# was away still learns what became of a message.
DONE_IDS_KEPT = 256
# How long a page that claimed waiting words has to start the follow-up with
# them. The claim and the send are back to back (well under a second on a
# slow phone), so 30 s is many times the need and still short enough that
# words claimed by a phone that went to sleep come back within a breath.
CLAIM_LEASE_S = float(os.environ.get("HR_STEER_CLAIM_LEASE_S") or 30.0)

Announce = Callable[..., None]


def announce(chat_id, kind, payload, *, action_id=None, device_name=None, persist_dir=None):
    """Record a chatsync event. A lost broadcast must not lose a message."""
    try:
        record_mutation(chat_id, kind, payload, action_id=action_id,
                        device_name=device_name,
                        persist_dir=str(persist_dir) if persist_dir else None)
    except Exception:  # noqa: BLE001
        pass


class SteerInbox:
    """Per-chat pending steer messages, claims and outcomes."""

    # The inbox of each chats folder (resolved path; None: kept in memory
    # only), and the one used last, for callers that name no folder.
    _instances: dict[Optional[str], "SteerInbox"] = {}
    _instance: Optional["SteerInbox"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def get_instance(cls, persist_dir=None) -> "SteerInbox":
        """The inbox of *persist_dir* (the project's chats folder). With no
        folder: the one used last (or an in-memory one)."""
        with cls._instance_lock:
            if not persist_dir:
                if cls._instance is None:
                    cls._instance = cls._instances.setdefault(None, cls())
                return cls._instance
            key = _folder_key(persist_dir)
            inbox = cls._instances.get(key)
            if inbox is None:
                inbox = cls._instances[key] = cls(persist_dir=persist_dir)
            cls._instance = inbox
            return inbox

    @classmethod
    def is_current(cls, inbox: "SteerInbox") -> bool:
        """False once *inbox* was reset away (a timer of an old one stops)."""
        with cls._instance_lock:
            return any(i is inbox for i in cls._instances.values())

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            cls._instances = {}
            cls._instance = None

    def __init__(self, persist_dir=None) -> None:
        self.persist_dir = Path(persist_dir) if persist_dir else None
        self.clock: Callable[[], float] = time.monotonic
        self.lease_s = CLAIM_LEASE_S
        self._lock = threading.RLock()
        self._pending: dict[str, list[dict[str, Any]]] = {}
        self._claims: dict[str, dict[str, dict[str, Any]]] = {}
        self._outcomes: dict[str, dict[str, str]] = {}
        self._bound: dict[str, dict[str, Any]] = {}
        self._claims_made: dict[str, int] = {}
        if self.persist_dir is not None:
            self._load_all()

    def _tell(self, chat_id, kind, payload, item=None) -> None:
        announce(chat_id, kind, payload,
                 action_id=(item or {}).get("id"), device_name=(item or {}).get("device_name"),
                 persist_dir=self.persist_dir)

    # -- holding and reading --------------------------------------------------

    def add(self, chat_id: str, item: dict[str, Any]):
        """Hold *item* (its ``mode`` set from the chat's binding): ``(item,
        True)``. A known id adds nothing: ``(the waiting item, False)``, or
        ``(None, False)`` once it is claimed, delivered or cancelled. A failed
        save holds nothing and raises. steer_queued is announced under the
        lock once saved, so no page hears it read before held."""
        with self._lock:
            self._expire_locked(chat_id)
            known = self._known_locked(chat_id, item["id"])
            if known is not None:
                return known
            held = dict(item, mode=self._mode_locked(chat_id))
            items = self._pending.setdefault(chat_id, [])
            items.append(held)
            try:
                self._persist_locked(chat_id)
            except BaseException:
                items.pop()
                if not items:
                    self._pending.pop(chat_id, None)
                raise
            self._tell(chat_id, "steer_queued", _public(held), held)
            return dict(held), True

    def known(self, chat_id: str, steer_id: str):
        """``(waiting item or None, False)`` when *steer_id* was seen; None
        when it is new."""
        with self._lock:
            self._expire_locked(chat_id)
            return self._known_locked(chat_id, steer_id)

    def _known_locked(self, chat_id, steer_id):
        for waiting in self._pending.get(chat_id) or []:
            if waiting.get("id") == steer_id:
                return dict(waiting), False
        if self._claim_of_locked(chat_id, steer_id) or steer_id in self._outcomes.get(chat_id, {}):
            return None, False
        return None

    def pending(self, chat_id: str) -> list[dict[str, Any]]:
        with self._lock:
            self._expire_locked(chat_id)
            return [dict(i) for i in self._pending.get(chat_id) or []]

    def outcomes(self, chat_id: str) -> dict[str, str]:
        """Recent ids and what became of them; ids in a live claim read
        ``claimed``."""
        with self._lock:
            self._expire_locked(chat_id)
            out = dict(self._outcomes.get(chat_id) or {})
            for claim in (self._claims.get(chat_id) or {}).values():
                for item in claim["items"]:
                    out[item["id"]] = "claimed"
            return out

    # -- the three ways a message leaves ------------------------------------

    def take_for_session(self, session_id, save=None) -> tuple[Optional[str], list[dict[str, Any]]]:
        """The chat bound to *session_id* and its messages for this step
        (see the module doc for when a step takes them).

        *save(chat_id, items)* writes them into the chat, under this lock, so
        a Cancel cannot slip in between. The chat is saved FIRST (losing the
        person's words is worse than a duplicate): if that save fails,
        everything is as it was -- still waiting, in order, not marked read,
        and the step not counted -- and the error is raised, so the model
        does not read words the saved chat does not hold. Once the chat holds
        them they are delivered; the inbox's own record comes second, and a
        failure there is only logged: its stale file lists them waiting, and
        a load finds them in the chat (``_load_all``) and does not send them
        again."""
        with self._lock:
            binding = self._bound.get(session_id) if session_id else None
            if not binding:
                return None, []
            chat_id = binding["chat"]
            if not (binding["takes"] == 0 or binding["steers"]):
                binding["takes"] += 1
                return chat_id, []
            items = self._pending.pop(chat_id, None) or []
            if not items:
                binding["takes"] += 1
                return chat_id, []
            try:
                if save is not None:
                    save(chat_id, [dict(i) for i in items])
            except BaseException:
                self._pending[chat_id] = items + (self._pending.get(chat_id) or [])
                raise
            binding["takes"] += 1
            self._done_locked(chat_id, items, "delivered")
            try:
                self._persist_locked(chat_id)
            except Exception:  # noqa: BLE001 -- the chat holds them: they are read
                _log.exception("Could not record the delivery of %s's steer messages", chat_id)
            return chat_id, items

    def cancel(self, chat_id: str, steer_id: str) -> dict[str, Any]:
        """Take a waiting message back. ``cancelled`` (with the item, or None
        for an id never held: it is then refused if it arrives later), or --
        when delivery won the race -- ``claimed`` / ``delivered`` and nothing
        changes. A failed save cancels nothing and raises."""
        with self._lock:
            self._expire_locked(chat_id)
            items = self._pending.get(chat_id) or []
            for index, item in enumerate(items):
                if item.get("id") != steer_id:
                    continue
                items.pop(index)
                done = self._outcomes.setdefault(chat_id, {})
                done[steer_id] = "cancelled"
                try:
                    self._persist_locked(chat_id)
                except BaseException:
                    items.insert(index, item)
                    done.pop(steer_id, None)
                    raise
                if not items:
                    self._pending.pop(chat_id, None)
                self._trim_locked(chat_id)
                self._tell(chat_id, "steer_cancelled", {"id": steer_id}, item)
                return {"status": "cancelled", "item": dict(item)}
            if self._claim_of_locked(chat_id, steer_id):
                return {"status": "claimed", "item": None}
            outcome = (self._outcomes.get(chat_id) or {}).get(steer_id)
            if outcome is not None:
                return {"status": outcome, "item": None}
            self._outcomes.setdefault(chat_id, {})[steer_id] = "cancelled"
            self._trim_locked(chat_id)
            self._persist_locked(chat_id)
            self._tell(chat_id, "steer_cancelled", {"id": steer_id})
            return {"status": "cancelled", "item": None}

    def claim(self, chat_id: str) -> dict[str, Any]:
        """Hand every waiting message to the page starting the follow-up:
        ``{"claim": token, "items": [...], "lease_s": n}``; no token and no
        items when nothing waits. Handed over once."""
        with self._lock:
            self._expire_locked(chat_id)
            items = self._pending.pop(chat_id, None) or []
            if not items:
                return {"claim": None, "items": [], "lease_s": self.lease_s}
            token = uuid.uuid4().hex
            self._claims_made[chat_id] = self._claims_made.get(chat_id, 0) + 1
            self._claims.setdefault(chat_id, {})[token] = {
                "items": items, "until": self.clock() + self.lease_s}
            try:
                self._persist_locked(chat_id)
            except BaseException:
                self._claims[chat_id].pop(token, None)
                self._pending[chat_id] = items
                raise
            self._tell(chat_id, "steer_claimed", {"ids": [i["id"] for i in items]})
            return {"claim": token, "items": [dict(i) for i in items], "lease_s": self.lease_s}

    def claims_made(self, chat_id: str) -> int:
        """How many claims were ever handed out for *chat_id*: a page (or
        the server) that took charge of its waiting words since a mark."""
        with self._lock:
            return self._claims_made.get(chat_id, 0)

    def hold_claim(self, chat_id: str, token) -> bool:
        """The send carrying *token* has begun: is its claim still live? A
        live claim's lease restarts, so it cannot run out while the send is
        saved. False for an unknown or expired token -- the send is refused."""
        with self._lock:
            self._expire_locked(chat_id)
            claim = (self._claims.get(chat_id) or {}).get(token) if token else None
            if claim is None:
                return False
            claim["until"] = self.clock() + self.lease_s
            return True

    def confirm_claim(self, chat_id: str, token) -> bool:
        """The follow-up with *token* is saved: its words were sent in it."""
        with self._lock:
            claim = (self._claims.get(chat_id) or {}).pop(token, None) if token else None
            if claim is None:
                return False
            self._done_locked(chat_id, claim["items"], "sent")
            self._persist_locked(chat_id)
            return True

    def release_claim(self, chat_id: str, token, reason: str = "given_back") -> list[dict[str, Any]]:
        """The follow-up with *token* could not be sent: its words go back
        first in line and are announced waiting again. Nothing for an unknown
        token (its words are back already, or were sent)."""
        with self._lock:
            claim = (self._claims.get(chat_id) or {}).get(token) if token else None
            if claim is None:
                return []
            self._claims[chat_id].pop(token)
            return self._put_back_locked(chat_id, [claim], reason)

    def expire(self, chat_id: str) -> float | None:
        """Put back the words of every claim whose lease ran out; returns the
        seconds until the next live claim runs out (None when none)."""
        with self._lock:
            self._expire_locked(chat_id)
            untils = [c["until"] for c in (self._claims.get(chat_id) or {}).values()]
            return max(0.0, min(untils) - self.clock()) if untils else None

    def _expire_locked(self, chat_id) -> None:
        claims = self._claims.get(chat_id)
        if not claims:
            return
        now = self.clock()
        dead = [t for t, c in claims.items() if c["until"] <= now]
        if dead:
            self._put_back_locked(chat_id, [claims.pop(t) for t in dead], "lease_expired")

    def _put_back_locked(self, chat_id, claims, reason) -> list[dict[str, Any]]:
        back = [dict(i) for c in claims for i in c["items"]]
        waiting = self._pending.get(chat_id) or []
        self._pending[chat_id] = back + waiting
        try:
            self._persist_locked(chat_id)
        except BaseException:
            # Unsaved, but held in memory: a restart is the only way to lose
            # them, and a restart returns every claim on disk anyway.
            pass
        for item in back:
            self._tell(chat_id, "steer_queued", dict(_public(item), restored=reason), item)
        return back

    # -- which running session reads which chat -----------------------------

    def bind(self, session_id: str, chat_id: str, action_id=None, steers: bool = False) -> None:
        with self._lock:
            self._bound[session_id] = {"chat": chat_id, "action_id": action_id,
                                       "steers": bool(steers), "takes": 0}

    def unbind(self, session_id: str, chat_id: str, action_id=None) -> None:
        """Only the stream that bound the session unbinds it."""
        with self._lock:
            binding = self._bound.get(session_id)
            if binding and (binding["chat"], binding["action_id"]) == (chat_id, action_id):
                self._bound.pop(session_id, None)

    def bound_chat(self, session_id) -> Optional[str]:
        with self._lock:
            binding = self._bound.get(session_id) if session_id else None
            return binding["chat"] if binding else None

    def _mode_locked(self, chat_id) -> str:
        for binding in self._bound.values():
            if binding["chat"] == chat_id:
                return "steer" if binding["steers"] else "wait"
        return "wait"

    # -- bookkeeping ----------------------------------------------------------

    def _claim_of_locked(self, chat_id, steer_id):
        for token, claim in (self._claims.get(chat_id) or {}).items():
            if any(i.get("id") == steer_id for i in claim["items"]):
                return token
        return None

    def _done_locked(self, chat_id, items, outcome) -> None:
        done = self._outcomes.setdefault(chat_id, {})
        for item in items:
            done.pop(item.get("id"), None)
            done[item.get("id")] = outcome
        self._trim_locked(chat_id)

    def _trim_locked(self, chat_id) -> None:
        done = self._outcomes.get(chat_id) or {}
        while len(done) > DONE_IDS_KEPT:
            done.pop(next(iter(done)))

    # -- disk -------------------------------------------------------------

    def _path(self, chat_id: str) -> Path:
        assert self.persist_dir is not None
        return self.persist_dir / INBOX_DIRNAME / (Path(chat_id).stem + ".json")

    def _persist_locked(self, chat_id: str) -> None:
        if self.persist_dir is None:
            return
        path = self._path(chat_id)
        items = self._pending.get(chat_id) or []
        claimed = [c["items"] for c in (self._claims.get(chat_id) or {}).values()]
        outcomes = self._outcomes.get(chat_id) or {}
        if not items and not claimed and not outcomes:
            try:
                path.unlink()
            except OSError:
                pass
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp", prefix=".steer_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"chat_id": chat_id, "pending": items, "claimed": claimed,
                           "outcomes": outcomes}, handle, indent=2, ensure_ascii=False)
            replace_waiting_for_readers(tmp, str(path))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _load_all(self) -> None:
        """A claim on disk was never confirmed (a confirmed one is removed
        before its send is answered), and the page holding it lost its server:
        its words go back first in line."""
        folder = self.persist_dir / INBOX_DIRNAME if self.persist_dir else None
        if folder is None or not folder.is_dir():
            return
        for path in folder.glob("*.json"):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            chat_id = raw.get("chat_id")
            items = raw.get("pending")
            if not isinstance(chat_id, str) or not isinstance(items, list):
                continue
            claimed = [i for group in raw.get("claimed") or [] if isinstance(group, list)
                       for i in group]
            outcomes = raw.get("outcomes")
            if isinstance(outcomes, dict):
                self._outcomes[chat_id] = {str(k): str(v) for k, v in outcomes.items()}
            waiting = [i for i in claimed + items if isinstance(i, dict)]
            # Saved into the chat, then the record's own save never happened
            # (a crash between the two): they were read; never send them twice.
            read = self._in_chat(chat_id, waiting)
            if read:
                waiting = [i for i in waiting if i.get("id") not in read]
                self._done_locked(chat_id, [{"id": i} for i in read], "delivered")
            if waiting:
                self._pending[chat_id] = waiting

    def _in_chat(self, chat_id, items) -> set:
        """Ids of *items* the chat file already holds as steer messages."""
        ids = {i.get("id") for i in items if i.get("id")}
        if not ids:
            return set()
        try:
            from server.core.chat_io import load_chat_messages
            _uuid, entries = load_chat_messages(self.persist_dir / chat_id)
        except Exception:  # noqa: BLE001 -- unreadable chat: keep them waiting
            return set()
        return {e.get("id") for e in entries
                if isinstance(e, dict) and e.get("steer") and e.get("id") in ids}


def _folder_key(persist_dir) -> str:
    try:
        return str(Path(persist_dir).resolve())
    except OSError:
        return os.path.abspath(str(persist_dir))


def _public(item: dict[str, Any]) -> dict[str, Any]:
    """What pages are told of a waiting message."""
    return {"id": item.get("id"), "text": item.get("text"),
            "device_name": item.get("device_name"), "mode": item.get("mode") or "wait"}
