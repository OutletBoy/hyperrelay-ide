"""
Event Bus for HyperRelay Agentic Core
======================================
The "Nervous System" - Real-time SSE pipeline for instant UI updates.
Replaces polling with push-based event streaming.

Author: HyperRelay Architect
Phase: 4 (The Nervous System - Real-Time Event Bus)
"""

import asyncio
import json
import time
from datetime import datetime
from enum import Enum
from typing import Optional, Dict, Any, List, Callable, Set
from uuid import UUID, uuid4
from dataclasses import dataclass, field, asdict
from collections import defaultdict

from server.core import AgentState, StateTransition


class EventType(str, Enum):
    """Granular event types for the UI."""
    # State events
    STATUS_UPDATE = "status_update"     # Agent state changed
    STATE_TRANSITION = "state_transition"  # Detailed transition info
    
    # Tool events
    TOOL_START = "tool_start"           # Tool execution starting
    TOOL_LOG = "tool_log"               # Streaming output from tool
    TOOL_PROGRESS = "tool_progress"     # Progress update (e.g., 50%)
    TOOL_FINISH = "tool_finish"         # Tool execution completed
    
    # Thought events
    THOUGHT_STREAM = "thought_stream"   # Streaming LLM thoughts
    THOUGHT_COMPLETE = "thought_complete"  # Thinking finished
    
    # Session events
    SESSION_START = "session_start"     # New session created
    SESSION_END = "session_end"         # Session completed/stopped
    
    # Error events
    ERROR = "error"                      # Error occurred
    WARNING = "warning"                  # Warning/notice
    
    # UI control events
    APPROVAL_REQUIRED = "approval_required"  # User approval needed
    HEARTBEAT = "heartbeat"             # Keep-alive ping


@dataclass
class Event:
    """
    Structured event for SSE transmission.
    
    Follows SSE format: event: {type}\ndata: {json}\n\n
    """
    type: EventType
    data: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)
    event_id: str = field(default_factory=lambda: str(uuid4())[:8])
    session_id: Optional[str] = None
    
    def to_sse(self) -> str:
        """Format as Server-Sent Event string."""
        payload = {
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "session_id": self.session_id,
            **self.data
        }
        return f"event: {self.type.value}\ndata: {json.dumps(payload)}\n\n"
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": self.type.value,
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "session_id": self.session_id,
            "data": self.data
        }


class EventBus:
    """
    Central event bus for real-time UI updates.
    
    Features:
    - Async event emission
    - Multiple subscriber support (one per client connection)
    - Event filtering by type and session
    - Auto-cleanup of disconnected subscribers
    - Event history for late-joining clients
    
    Usage:
        bus = EventBus()
        
        # Subscribe to events
        async for event in bus.subscribe(session_id):
            yield event.to_sse()
        
        # Emit events
        bus.emit(EventType.STATUS_UPDATE, {"state": "THINKING"}, session_id)
    """
    
    def __init__(self, history_size: int = 50):
        """
        Initialize the event bus.
        
        Args:
            history_size: Number of recent events to keep per session
        """
        # Subscribers: session_id -> list of async queues
        self._subscribers: Dict[str, List[asyncio.Queue]] = defaultdict(list)
        
        # Global subscribers (receive all events)
        self._global_subscribers: List[asyncio.Queue] = []
        
        # Event history per session
        self._history: Dict[str, List[Event]] = defaultdict(list)
        self._history_size = history_size
        
        # Event callbacks (for internal integrations)
        self._callbacks: List[Callable[[Event], None]] = []
        
        # Stats
        self._total_events = 0
        self._start_time = time.time()
    
    def emit(
        self,
        event_type: EventType,
        data: Dict[str, Any],
        session_id: Optional[str] = None
    ) -> Event:
        """
        Emit an event to all subscribers.
        
        Args:
            event_type: Type of event
            data: Event payload
            session_id: Optional session to target
            
        Returns:
            The created Event object
        """
        event = Event(
            type=event_type,
            data=data,
            session_id=session_id
        )
        
        self._total_events += 1
        
        # Add to history
        if session_id:
            history = self._history[session_id]
            history.append(event)
            if len(history) > self._history_size:
                self._history[session_id] = history[-self._history_size:]
        
        # Notify session subscribers
        if session_id and session_id in self._subscribers:
            for queue in self._subscribers[session_id]:
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass  # Drop event if queue is full
        
        # Notify global subscribers
        for queue in self._global_subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        
        # Notify callbacks
        for callback in self._callbacks:
            try:
                callback(event)
            except Exception:
                pass  # Don't let callback errors break emission
        
        return event
    
    async def subscribe(
        self,
        session_id: Optional[str] = None,
        include_history: bool = True,
        event_filter: Optional[Set[EventType]] = None
    ):
        """
        Subscribe to events as an async generator.
        
        Args:
            session_id: Session to subscribe to (None for global)
            include_history: If True, yield recent events first
            event_filter: Optional set of event types to receive
            
        Yields:
            Event objects as they arrive
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        
        # Register subscriber
        if session_id:
            self._subscribers[session_id].append(queue)
        else:
            self._global_subscribers.append(queue)
        
        try:
            # Yield history first if requested
            if include_history and session_id and session_id in self._history:
                for event in self._history[session_id]:
                    if event_filter is None or event.type in event_filter:
                        yield event
            
            # Yield new events as they arrive
            while True:
                event = await queue.get()
                if event_filter is None or event.type in event_filter:
                    yield event
                    
        finally:
            # Cleanup on disconnect
            if session_id and session_id in self._subscribers:
                try:
                    self._subscribers[session_id].remove(queue)
                except ValueError:
                    pass
            else:
                try:
                    self._global_subscribers.remove(queue)
                except ValueError:
                    pass
    
    def add_callback(self, callback: Callable[[Event], None]) -> None:
        """Add a callback to be called on every event."""
        self._callbacks.append(callback)
    
    def remove_callback(self, callback: Callable[[Event], None]) -> None:
        """Remove an event callback."""
        if callback in self._callbacks:
            self._callbacks.remove(callback)
    
    def get_history(self, session_id: str) -> List[Event]:
        """Get event history for a session."""
        return list(self._history.get(session_id, []))
    
    def clear_history(self, session_id: str) -> None:
        """Clear event history for a session."""
        if session_id in self._history:
            del self._history[session_id]
    
    def get_stats(self) -> Dict[str, Any]:
        """Get event bus statistics."""
        return {
            "total_events": self._total_events,
            "active_sessions": len(self._subscribers),
            "global_subscribers": len(self._global_subscribers),
            "uptime_seconds": time.time() - self._start_time
        }
    
    # Convenience methods for common events
    
    def emit_status(self, state: AgentState, step: int = 0, total_steps: int = 0, session_id: Optional[str] = None) -> Event:
        """Emit a status update event."""
        return self.emit(
            EventType.STATUS_UPDATE,
            {
                "state": state.value,
                "step": step,
                "total_steps": total_steps
            },
            session_id
        )
    
    def emit_transition(self, transition: StateTransition, session_id: Optional[str] = None) -> Event:
        """Emit a state transition event."""
        return self.emit(
            EventType.STATE_TRANSITION,
            {
                "from_state": transition.from_state.value,
                "to_state": transition.to_state.value,
                "reason": transition.reason
            },
            session_id
        )
    
    def emit_tool_start(self, tool: str, params: Dict[str, Any], session_id: Optional[str] = None) -> Event:
        """Emit a tool start event."""
        # Extract file path if present for display
        display_params = {}
        if "path" in params:
            display_params["file"] = params["path"]
        if "command" in params:
            display_params["command"] = params["command"][:100]
        
        return self.emit(
            EventType.TOOL_START,
            {
                "tool": tool,
                **display_params
            },
            session_id
        )
    
    def emit_tool_log(self, chunk: str, session_id: Optional[str] = None) -> Event:
        """Emit a tool log/output chunk."""
        return self.emit(
            EventType.TOOL_LOG,
            {"chunk": chunk},
            session_id
        )
    
    def emit_tool_finish(self, tool: str, success: bool, duration_ms: int, session_id: Optional[str] = None) -> Event:
        """Emit a tool finish event."""
        return self.emit(
            EventType.TOOL_FINISH,
            {
                "tool": tool,
                "status": "success" if success else "failed",
                "duration": f"{duration_ms}ms"
            },
            session_id
        )
    
    def emit_thought(self, delta: str, session_id: Optional[str] = None) -> Event:
        """Emit a streaming thought chunk."""
        return self.emit(
            EventType.THOUGHT_STREAM,
            {"delta": delta},
            session_id
        )
    
    def emit_error(self, message: str, code: Optional[str] = None, session_id: Optional[str] = None) -> Event:
        """Emit an error event."""
        return self.emit(
            EventType.ERROR,
            {
                "message": message,
                "code": code
            },
            session_id
        )
    
    def emit_approval_required(self, tool: str, params: Dict[str, Any], session_id: Optional[str] = None) -> Event:
        """Emit an approval required event."""
        return self.emit(
            EventType.APPROVAL_REQUIRED,
            {
                "tool": tool,
                "params": params,
                "message": f"Tool '{tool}' requires your approval"
            },
            session_id
        )
    
    async def emit_heartbeat(self, session_id: Optional[str] = None) -> Event:
        """Emit a heartbeat event."""
        return self.emit(
            EventType.HEARTBEAT,
            {"ping": time.time()},
            session_id
        )


class EventBusIntegration:
    """
    Helper class to integrate EventBus with AgentLoop.
    
    Automatically emits events for state transitions and tool operations.
    """
    
    def __init__(self, event_bus: EventBus, session_id: str):
        self.bus = event_bus
        self.session_id = session_id
    
    def on_state_change(self, state: AgentState, reason: str) -> None:
        """Called when agent state changes."""
        self.bus.emit_status(state, session_id=self.session_id)
    
    def on_thought(self, thought: str) -> None:
        """Called when agent produces a thought."""
        self.bus.emit_thought(thought, session_id=self.session_id)
    
    def on_tool_start(self, tool: str, params: Dict[str, Any]) -> None:
        """Called when tool execution starts."""
        self.bus.emit_tool_start(tool, params, session_id=self.session_id)
    
    def on_tool_output(self, chunk: str) -> None:
        """Called when tool produces output."""
        self.bus.emit_tool_log(chunk, session_id=self.session_id)
    
    def on_tool_finish(self, tool: str, success: bool, duration_ms: int) -> None:
        """Called when tool execution finishes."""
        self.bus.emit_tool_finish(tool, success, duration_ms, session_id=self.session_id)


# Module-level singleton
_event_bus: Optional[EventBus] = None


def get_event_bus() -> EventBus:
    """Get or create the global event bus instance."""
    global _event_bus
    if _event_bus is None:
        _event_bus = EventBus()
    return _event_bus
