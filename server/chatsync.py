"""Chat event log -- every chat mutation is a sequenced event.

The stored chat is the fold of its events. A client that knows sequence N
asks for everything after N. Sequence numbers are per-chat.

This is the one append path chatsync writers use. Persistence is a sidecar
next to the chat file (``foo.json`` -> ``foo.chatsync.json``) so the chat
envelope in ``chat_io`` stays format-preserving.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from server.core.file_replace import replace_waiting_for_readers

# Mechanism section of the parent chatsync plan: every named mutation is
# an event. turn_* are the in-flight lock this slice needs for concurrent
# send and streaming-elsewhere; they are chat state, not a second log.
MUTATION_TYPES = frozenset({
    "message_added",
    "message_chunk_streamed",
    "tool_card_opened",
    "tool_card_updated",
    "tool_card_closed",
    "message_edited",
    "revert_applied",
    "fork_applied",
    "message_deleted",
    "compaction_applied",
    "title_changed",
    "model_changed",
    "mode_changed",
    "effort_changed",
    "chat_deleted",
    "chat_restored",
    "turn_started",
    "turn_ended",
    "turn_rejected",
    # phonesend-3: a message sent while an answer arrives (server/chatsync_steer.py)
    "steer_queued",
    "steer_delivered",
    "steer_claimed",
    "steer_cancelled",
    "steer_not_read",
    # toolsfirst S3: a chat's todos or background tasks changed (server/engine_rebuild/work_store.py)
    "work_changed",
})

CHATSYNC_SSE_EVENT = "chatsync"
SIDECAR_SUFFIX = ".chatsync.json"


def _sidecar_name(chat_id: str) -> str:
    stem = Path(str(chat_id)).stem
    return stem + SIDECAR_SUFFIX


class ChatEventLog:
    """Append-only per-chat event log with monotonic sequence numbers."""

    _instance: Optional["ChatEventLog"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def get_instance(cls, persist_dir: Optional[str] = None) -> "ChatEventLog":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls(persist_dir=persist_dir)
            elif persist_dir and cls._instance.persist_dir is None:
                cls._instance.persist_dir = Path(persist_dir)
                cls._instance._load_all()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            cls._instance = None

    def __init__(self, persist_dir=None) -> None:
        self.persist_dir = Path(persist_dir) if persist_dir else None
        self._lock = threading.Lock()
        self._by_chat: dict[str, list[dict[str, Any]]] = {}
        if self.persist_dir is not None:
            self._load_all()

    def last_seq(self, chat_id: str) -> int:
        with self._lock:
            events = self._by_chat.get(chat_id) or []
            return int(events[-1]["seq"]) if events else 0

    def events_after(self, chat_id: str, seq: int) -> list[dict[str, Any]]:
        with self._lock:
            events = self._by_chat.get(chat_id) or []
            return [dict(e) for e in events if int(e["seq"]) > int(seq)]

    def append(
        self,
        chat_id: str,
        event_type: str,
        payload: Optional[dict] = None,
        *,
        action_id: Optional[str] = None,
        device_name: Optional[str] = None,
    ) -> dict[str, Any]:
        if not chat_id:
            raise ValueError("chat_id is required")
        if not event_type:
            raise ValueError("event_type is required")
        if event_type not in MUTATION_TYPES:
            raise ValueError("unknown event type: %s" % event_type)

        event = {
            "chat_id": chat_id,
            "type": event_type,
            "payload": dict(payload or {}),
            "action_id": action_id,
            "device_name": device_name,
            "ts": time.time(),
        }
        with self._lock:
            bucket = self._by_chat.setdefault(chat_id, [])
            event["seq"] = (int(bucket[-1]["seq"]) + 1) if bucket else 1
            stored = dict(event)
            bucket.append(stored)
            self._persist_locked(chat_id)
            return dict(stored)

    def fold(self, chat_id: str) -> list[dict[str, Any]]:
        with self._lock:
            events = [dict(e) for e in (self._by_chat.get(chat_id) or [])]
        return _fold_events(events)

    def _sidecar_path(self, chat_id: str) -> Path:
        assert self.persist_dir is not None
        return self.persist_dir / _sidecar_name(chat_id)

    def _persist_locked(self, chat_id: str) -> None:
        if self.persist_dir is None:
            return
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        path = self._sidecar_path(chat_id)
        payload = {"chat_id": chat_id, "events": self._by_chat[chat_id]}
        fd, tmp_path = tempfile.mkstemp(
            dir=str(self.persist_dir), suffix=".tmp", prefix=".chatsync_"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            replace_waiting_for_readers(tmp_path, str(path))
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _load_all(self) -> None:
        if self.persist_dir is None or not self.persist_dir.is_dir():
            return
        for path in self.persist_dir.glob("*" + SIDECAR_SUFFIX):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            chat_id = raw.get("chat_id")
            events = raw.get("events")
            if not isinstance(chat_id, str) or not isinstance(events, list):
                continue
            self._by_chat[chat_id] = [e for e in events if isinstance(e, dict)]


def _fold_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for event in events:
        kind = event.get("type")
        payload = event.get("payload") or {}
        if kind == "message_added":
            msg = dict(payload.get("message") or {})
            messages.append(msg)
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                by_id[mid] = msg
        elif kind == "message_chunk_streamed":
            mid = payload.get("message_id")
            chunk = payload.get("chunk") or ""
            if not isinstance(mid, str) or not mid:
                continue
            msg = by_id.get(mid)
            if msg is None:
                msg = {"id": mid, "role": "assistant", "content": ""}
                messages.append(msg)
                by_id[mid] = msg
            existing = msg.get("content")
            if isinstance(existing, list):
                if existing and existing[-1].get("type") == "text":
                    existing[-1]["text"] = (existing[-1].get("text") or "") + chunk
                else:
                    existing.append({"type": "text", "text": chunk})
            else:
                msg["content"] = (existing or "") + chunk
        elif kind == "revert_applied":
            raw_from = payload.get("truncate_from")
            try:
                from_idx = int(raw_from)
            except (TypeError, ValueError):
                continue
            if from_idx < 0:
                continue
            messages[:] = messages[:from_idx]
            by_id.clear()
            for msg in messages:
                mid = msg.get("id")
                if isinstance(mid, str) and mid:
                    by_id[mid] = msg
        elif kind == "message_deleted":
            mid = payload.get("message_id")
            if isinstance(mid, str) and mid:
                messages[:] = [m for m in messages if m.get("id") != mid]
                by_id.pop(mid, None)
    return messages


def is_seq_gap(last_seq: int, incoming_seq: int) -> bool:
    """True when the client received N+2 (or more) without N+1.

    Catch-up then fetches events_after(last_seq). Never guess the missing seq.
    """
    return int(incoming_seq) > int(last_seq) + 1


def catchup(chat_id: str, after, log: Optional[ChatEventLog] = None, persist_dir=None) -> dict[str, Any]:
    """Everything after *after* for *chat_id*. Exclusive. Never invents events."""
    if not chat_id:
        raise ValueError("chat is required")
    try:
        after_n = int(after)
    except (TypeError, ValueError):
        raise ValueError("after must be an integer") from None
    store = log if log is not None else ChatEventLog.get_instance(persist_dir=persist_dir)
    events = store.events_after(chat_id, after_n)
    return {
        "chat": chat_id,
        "after": after_n,
        "events": events,
        "last_seq": store.last_seq(chat_id),
    }


def record_mutation(
    chat_id: str,
    event_type: str,
    payload: Optional[dict] = None,
    *,
    action_id: Optional[str] = None,
    device_name: Optional[str] = None,
    persist_dir: Optional[str] = None,
) -> dict[str, Any]:
    """The one append entry writers call. Broadcast is Decision 2."""
    log = ChatEventLog.get_instance(persist_dir=persist_dir)
    event = log.append(
        chat_id,
        event_type,
        payload,
        action_id=action_id,
        device_name=device_name,
    )
    try:
        from server.engine.stream_broker import StreamBroker
        StreamBroker.get_instance().broadcast_chat_event(event)
    except Exception:
        pass
    return event


def last_seq_for(chat_id: str, persist_dir=None) -> int:
    return ChatEventLog.get_instance(persist_dir=persist_dir).last_seq(chat_id)


# Idle bound for TurnGate: a hold with no SSE frame for this long is stale.
TURN_GATE_IDLE_SECONDS = 120


class TurnGate:
    """One chat, one turn in flight. First arrival wins."""

    _instance: Optional["TurnGate"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "TurnGate":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            cls._instance = None

    def __init__(self, clock=None) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, dict[str, Any]] = {}
        self._clock = clock or time.monotonic

    def try_begin(self, chat_id: str, action_id=None, device_name=None, persist_dir=None):
        if not chat_id:
            raise ValueError("chat_id is required")
        stale_held = None
        with self._lock:
            held = self._inflight.get(chat_id)
            if held is not None:
                last_seen = float(held.get("last_seen") or 0)
                if (self._clock() - last_seen) < TURN_GATE_IDLE_SECONDS:
                    return False, dict(held)
                stale_held = dict(held)
                self._inflight.pop(chat_id, None)
            self._inflight[chat_id] = {
                "action_id": action_id,
                "device_name": device_name,
                "last_seen": self._clock(),
            }
        if stale_held is not None:
            try:
                record_mutation(
                    chat_id,
                    "turn_ended",
                    {"reason": "stale"},
                    action_id=stale_held.get("action_id"),
                    device_name=stale_held.get("device_name"),
                    persist_dir=persist_dir,
                )
            except Exception:
                pass
        return True, None

    def touch(self, chat_id: str) -> None:
        if not chat_id:
            return
        with self._lock:
            held = self._inflight.get(chat_id)
            if held is not None:
                held["last_seen"] = self._clock()
                held["streamed"] = True

    def touch_if(self, chat_id: str, action_id) -> bool:
        """touch, only for the turn that owns the hold (same action_id)."""
        if not chat_id or not action_id:
            return False
        with self._lock:
            held = self._inflight.get(chat_id)
            if held is None or held.get("action_id") != action_id:
                return False
            held["last_seen"] = self._clock()
            held["streamed"] = True
            return True

    def end_if_unstreamed(self, chat_id: str, action_id):
        """end_if, only while no stream has written a frame for the hold (a
        stream that writes releases the hold itself). The hold it ended, or None."""
        if not chat_id or not action_id:
            return None
        with self._lock:
            held = self._inflight.get(chat_id)
            if held is None or held.get("action_id") != action_id or held.get("streamed"):
                return None
            self._inflight.pop(chat_id, None)
            return dict(held)

    def end(self, chat_id: str) -> None:
        with self._lock:
            self._inflight.pop(chat_id, None)

    def end_if(self, chat_id: str, action_id):
        """end, only for the turn that owns the hold (same action_id).
        Returns the hold it ended, or None when it ended nothing."""
        if not chat_id or not action_id:
            return None
        with self._lock:
            held = self._inflight.get(chat_id)
            if held is None or held.get("action_id") != action_id:
                return None
            self._inflight.pop(chat_id, None)
            return dict(held)

    def current(self, chat_id: str):
        with self._lock:
            held = self._inflight.get(chat_id)
            return dict(held) if held else None

    def live(self, chat_id: str):
        """The hold as a page loading now should see it: None when nobody
        holds the chat OR the hold has gone stale (try_begin would take it)."""
        with self._lock:
            return self._live_locked(chat_id)

    def while_live(self, chat_id: str, fn):
        """Run ``fn()`` only while the chat's hold is live, and keep the hold
        from ending (or being taken over) until it returns. ``(True, fn())``,
        or ``(False, None)`` when nothing is answering. phonesend-3: a steer
        message is held and announced before the answer can end, so every
        page hears steer_queued before turn_ended."""
        with self._lock:
            if self._live_locked(chat_id) is None:
                return False, None
            return True, fn()

    def while_held(self, chat_id: str, action_id, fn):
        """Run ``fn()`` only while *action_id* owns the chat's hold, and keep
        the hold from ending until it returns. ``(True, fn())``, or
        ``(False, None)`` when the hold is no longer that turn's (stopall-e-fix3:
        a turn is announced in one step with its hold, so a Stop that ends the
        hold is heard either after the announcement or instead of it). A hold
        taken with no action_id (an older page) is matched by none."""
        if not chat_id:
            return False, None
        with self._lock:
            held = self._live_locked(chat_id)
            if held is None or held.get("action_id") != action_id:
                return False, None
            return True, fn()

    def _live_locked(self, chat_id: str):
        held = self._inflight.get(chat_id)
        if held is None:
            return None
        if (self._clock() - float(held.get("last_seen") or 0)) >= TURN_GATE_IDLE_SECONDS:
            return None
        return dict(held)


def announce_turn_started(chat_id: str, action_id, device_name=None, persist_dir=None) -> bool:
    """Tell every page *action_id*'s turn has begun -- only while it still owns
    the chat's hold, in one step with that hold (``TurnGate.while_held``), so
    ``turn_started`` never lands after the ``turn_ended`` of a Stop that ended
    the hold first (stopall-e-fix3). False when the hold was already gone and
    nothing was announced; a failed broadcast still counts as announced."""
    def _record():
        try:
            record_mutation(chat_id, "turn_started", {"device_name": device_name},
                            action_id=action_id, device_name=device_name,
                            persist_dir=persist_dir)
        except Exception:  # noqa: BLE001 -- an announcement never fails the turn
            pass
        return True
    held, _ = TurnGate.get_instance().while_held(chat_id, action_id, _record)
    return held


def end_stopped_hold(chat_id: str, action_id, persist_dir=None):
    """stopall-e-fix2: the person stopped the send *action_id* before any
    stream wrote for it: its hold ends now and every page hears
    ``turn_ended`` (reason ``stopped``), so the chat is free for the next
    send at once. Returns the event, or None when it ended nothing."""
    held = TurnGate.get_instance().end_if_unstreamed(chat_id, action_id)
    if held is None:
        return None
    try:   # words queued for it wait for the person, as after a stopped answer
        from server import chatsync_steer, chatsync_steer_followup
        chatsync_steer_followup.mark_stopped(chatsync_steer._inbox(persist_dir), chat_id)
    except Exception:  # noqa: BLE001 -- the hold is gone either way
        pass
    try:
        return record_mutation(chat_id, "turn_ended", {"reason": "stopped", "chat_file": chat_id},
                               action_id=action_id, device_name=held.get("device_name"),
                               persist_dir=persist_dir)
    except Exception:  # noqa: BLE001 -- the hold is gone either way; a lost broadcast heals by readHold
        return None


def normalize_chat_id(name) -> str:
    """The key a chat's hold is taken on: the rule /api/send applies
    (server/routes/chat.py), so every release and read hits that same key."""
    chat = os.path.basename("default.json" if name is None else str(name))
    if not chat.endswith(".json"):
        chat += ".json"
    return chat


def _parse_sse(sse_str: str) -> tuple[str, dict]:
    event_type = ""
    data_line = "{}"
    for line in str(sse_str or "").splitlines():
        if line.startswith("event:"):
            event_type = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_line = line.split(":", 1)[1].strip()
    try:
        payload = json.loads(data_line) if data_line else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return event_type, payload


def note_sse_frame(chat_id: str, sse_str: str, device_name=None, persist_dir=None, action_id=None):
    """Mirror a streaming SSE frame onto the chatsync log (the one write path).

    With ``action_id`` the frame comes from the stream that owns that hold:
    it keeps fresh and ends the hold only while the held action_id matches
    (a stream that lost its hold to a stale takeover touches nothing).
    Without it the hold is keyed by chat alone (the Stable route)."""
    if not chat_id or not sse_str:
        return None
    gate = TurnGate.get_instance()
    event_type, payload = _parse_sse(sse_str)
    if event_type in ("text_delta", "delta", "done"):
        if action_id is None:
            gate.touch(chat_id)
        else:
            gate.touch_if(chat_id, action_id)
    if event_type in ("text_delta", "delta"):
        chunk = payload.get("chunk") or payload.get("text") or ""
        mid = payload.get("message_id") or payload.get("id") or "stream"
        return record_mutation(
            chat_id,
            "message_chunk_streamed",
            {"message_id": mid, "chunk": chunk},
            device_name=device_name,
            persist_dir=persist_dir,
        )
    if event_type in ("done", "error"):
        if action_id is None:
            held = gate.current(chat_id)
            gate.end(chat_id)
        else:
            held = gate.end_if(chat_id, action_id)
        if held is None:
            return None
        return record_mutation(
            chat_id,
            "turn_ended",
            payload,
            action_id=action_id,
            device_name=device_name or held.get("device_name"),
            persist_dir=persist_dir,
        )
    return None


class ChatSyncView:
    """One window's chat state. Optimistic render, then adopt the server event."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.pending: dict[str, dict[str, Any]] = {}
        self.last_seq = 0
        self._seen: set[int] = set()

    def optimistic(self, action_id: str, message: dict) -> None:
        if not action_id:
            raise ValueError("action_id is required")
        slot = dict(message)
        self.pending[str(action_id)] = slot
        self.messages.append(slot)

    def apply(self, event: dict) -> None:
        seq = int(event.get("seq") or 0)
        if seq and seq in self._seen:
            return
        kind = event.get("type")
        payload = event.get("payload") or {}
        action_id = event.get("action_id")
        if kind == "message_added":
            msg = dict(payload.get("message") or {})
            if action_id and action_id in self.pending:
                slot = self.pending.pop(action_id)
                slot.clear()
                slot.update(msg)
            else:
                self.messages.append(msg)
        elif kind == "message_chunk_streamed":
            folded = _fold_events([event])
            if folded:
                mid = folded[0].get("id")
                existing = next((m for m in self.messages if m.get("id") == mid), None)
                if existing is not None:
                    existing["content"] = (
                        (existing.get("content") or "") + (payload.get("chunk") or "")
                    )
                else:
                    self.messages.append(folded[0])
        elif kind == "revert_applied":
            raw_from = payload.get("truncate_from")
            try:
                from_idx = int(raw_from)
            except (TypeError, ValueError):
                from_idx = None
            if from_idx is not None and from_idx >= 0:
                self.messages = self.messages[:from_idx]
        elif kind == "message_deleted":
            mid = payload.get("message_id")
            if isinstance(mid, str) and mid:
                self.messages = [m for m in self.messages if m.get("id") != mid]
        if seq:
            self._seen.add(seq)
            if seq > self.last_seq:
                self.last_seq = seq
