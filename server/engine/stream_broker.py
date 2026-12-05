"""
Stream Broker — Server-Side SSE Event Broadcasting
====================================================
When any client (IDE frontend or Telegram bridge) triggers a chat via
/api/agent/v1/chat, the SSE events are broadcast to all connected
subscribers so every client sees the streaming response in real-time.

Architecture:
- Singleton StreamBroker with thread-safe subscriber management
- Subscribers receive events via thread-safe queue.Queue
- The /api/agent/v1/subscribe GET endpoint opens a long-lived SSE
  connection that reads from the subscriber queue
- The IDE frontend connects via EventSource on page load
- When events arrive from an external source (Telegram), the IDE
  renders them in real-time just as if the user typed locally

Thread Safety:
- All mutations protected by threading.Lock
- Subscriber queues are queue.Queue (thread-safe by design)
- Dead subscribers (full queues) are evicted automatically

Author: HyperRelay Architect
"""

import json
import queue
import threading
import time
import uuid
from typing import Any, Dict, Optional, Tuple


class StreamBroker:
    """
    Singleton broker that distributes SSE events to all connected subscribers.

    Usage:
        broker = StreamBroker.get_instance()

        # Producer (routes.py handle_chat):
        broker.broadcast(sse_string)

        # Consumer (server.py subscribe endpoint):
        sub_id, q = broker.subscribe()
        try:
            while True:
                event = q.get(timeout=15)
                wfile.write(event.encode())
        finally:
            broker.unsubscribe(sub_id)
    """

    _instance: Optional["StreamBroker"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "StreamBroker":
        """Thread-safe singleton accessor."""
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self) -> None:
        # sub_id -> (queue, chat_id filter). chat_id None means unfiltered
        # (the existing EventSource('/api/agent/v1/subscribe') shape).
        self._subscribers: Dict[str, Tuple[queue.Queue, Optional[str]]] = {}
        self._lock = threading.Lock()
        # Track the currently active session so late-joining subscribers
        # can immediately know if a stream is in progress.
        self._active_session_id: Optional[str] = None
        self._active_user_message: Optional[str] = None
        self._active_agent_name: Optional[str] = None
        self._active_chat_file: Optional[str] = None

    # ─── Producer API ───────────────────────────────────────────────

    def broadcast(self, event_str: str) -> None:
        """Push a raw SSE event string to ALL connected subscribers.

        Dead subscribers (full queues) are silently evicted.
        """
        with self._lock:
            if not self._subscribers:
                return
            dead: list = []
            for sub_id, (q, _wanted) in self._subscribers.items():
                try:
                    q.put_nowait(event_str)
                except queue.Full:
                    dead.append(sub_id)
            for sub_id in dead:
                self._subscribers.pop(sub_id, None)

    def broadcast_chat_event(self, event: Dict[str, Any]) -> None:
        """Push a chatsync event to subscribers of that chat (and to unfiltered ones).

        Reuses this broker's queues. A keyed subscriber for chat A never sees
        chat B's chatsync events. Legacy SSE (heartbeat, telegram) still uses
        broadcast() and reaches every subscriber.
        """
        chat_id = (event or {}).get("chat_id")
        event_data = json.dumps(event, ensure_ascii=False)
        sse_str = f"event: chatsync\ndata: {event_data}\n\n"
        with self._lock:
            if not self._subscribers:
                return
            dead: list = []
            for sub_id, (q, wanted) in self._subscribers.items():
                if wanted is not None and wanted != chat_id:
                    continue
                try:
                    q.put_nowait(sse_str)
                except queue.Full:
                    dead.append(sub_id)
            for sub_id in dead:
                self._subscribers.pop(sub_id, None)

    def broadcast_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        """Broadcast a typed SSE event with JSON payload."""
        event_data = json.dumps(payload, ensure_ascii=False)
        sse_str = f"event: {event_type}\ndata: {event_data}\n\n"
        self.broadcast(sse_str)

    def broadcast_state_delta(
        self,
        delta: Dict[str, Any],
        *,
        state: Optional[Dict[str, Any]] = None,
        source: str = "unknown",
    ) -> None:
        """Broadcast a Telegram bridge state-delta event on the shared stream."""
        payload: Dict[str, Any] = {
            "delta": dict(delta or {}),
            "source": source,
            "timestamp": time.time(),
        }
        if state is not None:
            payload["state"] = state
        self.broadcast_event("bridge_state_delta", payload)

    def broadcast_state_snapshot(
        self,
        *,
        running: bool,
        state: Optional[Dict[str, Any]],
        source: str = "unknown",
    ) -> None:
        """Broadcast a full Telegram bridge state snapshot."""
        payload: Dict[str, Any] = {
            "running": bool(running),
            "state": state,
            "source": source,
            "timestamp": time.time(),
        }
        self.broadcast_event("bridge_state_snapshot", payload)

    def broadcast_command_ack(
        self,
        *,
        command: str,
        ok: bool,
        source: str = "unknown",
        details: Optional[Dict[str, Any]] = None,
        error: str = "",
    ) -> None:
        """Broadcast command acknowledgement for control-plane observability."""
        payload: Dict[str, Any] = {
            "command": command,
            "ok": bool(ok),
            "source": source,
            "timestamp": time.time(),
        }
        if details is not None:
            payload["details"] = details
        if error:
            payload["error"] = str(error)
        self.broadcast_event("bridge_command_ack", payload)

    def set_active_stream(
        self,
        session_id: str,
        user_message: str = "",
        agent_name: str = "",
        chat_file: str = "",
    ) -> None:
        """Called when a new chat stream begins (from any source)."""
        with self._lock:
            self._active_session_id = session_id
            self._active_user_message = user_message
            self._active_agent_name = agent_name
            self._active_chat_file = chat_file

    def clear_active_stream(self) -> None:
        """Called when a stream ends."""
        with self._lock:
            self._active_session_id = None
            self._active_user_message = None
            self._active_agent_name = None
            self._active_chat_file = None

    # ─── Consumer API ───────────────────────────────────────────────

    def subscribe(self, chat_id: Optional[str] = None) -> Tuple[str, queue.Queue]:
        """Create a new subscriber queue.

        Args:
            chat_id: When set, chatsync events for other chats are not
                queued. None keeps the unfiltered stream the IDE already uses.

        Returns:
            (subscriber_id, queue) tuple. The queue receives raw SSE strings.
        """
        sub_id = f"sub_{uuid.uuid4().hex[:12]}"
        q: queue.Queue = queue.Queue(maxsize=2000)
        wanted = chat_id or None
        with self._lock:
            self._subscribers[sub_id] = (q, wanted)
        return sub_id, q

    def unsubscribe(self, sub_id: str) -> None:
        """Remove a subscriber when it disconnects."""
        with self._lock:
            self._subscribers.pop(sub_id, None)

    @property
    def subscriber_count(self) -> int:
        """Number of currently connected subscribers."""
        with self._lock:
            return len(self._subscribers)

    @property
    def has_subscribers(self) -> bool:
        """True if at least one subscriber is connected."""
        with self._lock:
            return len(self._subscribers) > 0

    def broadcast_user_message(
        self,
        message: str,
        chat_file: str = "",
        source: str = "desktop",
        target: str = "",
    ) -> None:
        """Broadcast a synthetic 'user_message' SSE event.

        Called from /api/send after persisting the message. Allows the
        Telegram mirror subscriber to display desktop-originated user
        messages in Telegram.

        Args:
            message: The user's message text.
            chat_file: Chat file the message was saved to.
            source: Origin client ('desktop', 'telegram', etc.).
            target: Target agent or queue.
        """
        event_data = json.dumps({
            "message": message,
            "chat_file": chat_file,
            "source": source,
            "target": target,
            "timestamp": time.time(),
        })
        sse_str = f"event: user_message\ndata: {event_data}\n\n"
        self.broadcast(sse_str)

    def get_active_stream_info(self) -> Optional[Dict]:
        """Return info about the currently active stream, if any."""
        with self._lock:
            if self._active_session_id:
                return {
                    "session_id": self._active_session_id,
                    "user_message": self._active_user_message,
                    "agent_name": self._active_agent_name,
                    "chat_file": self._active_chat_file,
                }
            return None
