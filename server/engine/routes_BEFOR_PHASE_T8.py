"""
Route Handlers for HyperRelay Agentic Core
==========================================
The "Switch-Over" - HTTP endpoint handlers that bridge legacy server to new AgentLoop.
Provides `/api/agent/v1/chat` endpoint with SSE streaming.

Author: HyperRelay Architect
Phase: 8 (The Great Switch-Over - Strangler Fig Pattern)
"""

import asyncio
import json
import os
import re
import time
import mimetypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, Callable, Generator, Union, List
from uuid import uuid4

from server.core import (
    AgentState, SessionSnapshot, ToolCall, ToolResult,
    SessionManager, get_session_manager
)
from server.agent_manager import get_agent_manager
from server.engine.loop import AgentLoop, TickResult, LLMResponse, create_agent_loop
from server.engine.tools import ToolExecutor, create_tool_executor
from server.engine.events import EventBus, EventType, get_event_bus
from server.engine.stream_broker import StreamBroker
from server.engine.context import ContextAggregator, create_context_aggregator
from server.engine.llm_bridge import create_llm_callback, AgentConfig, ActionNarrator, abort_xai_stream, abort_active_stream, get_xai_partial_snapshot
from server.session_memory import SessionMemory, get_session_memory
from server.core.locks import FileLockManager
from server.engine.relay_context import (
    RelayContextBuilder,
    HandoffMetadata,
    build_turns_from_chat_history,
)
from server.engine.debug_logger import get_debug_logger
from server.engine.memory_store import MemoryStore
from server.engine.checkpoint_manager import CheckpointManager  # P0: Token shredding
from server.engine.checkpoint_orchestrator import CheckpointOrchestrator  # T1.5: Compaction pipeline
from server.engine.context_utils import token_budget_slice, model_recent_budget, ensure_context_fits_target  # T1.5: Token-based windowing + handoff gate
from server.engine.token_counter import estimate_tokens, get_token_limit  # P0: Raw chat token estimation
from server.engine.context_stats import estimate_chat_tokens  # T1.6: Per-message estimation for trigger/wheel parity
from server.engine.staging import get_staging_area, StagingArea  # Phase 29: Staged file changes
from server.engine.relay_state import is_relay_enabled as _live_relay_check, set_relay_enabled as _live_relay_set  # Phase 29 Bug Fix: Live relay state
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr  # Phase 29: For staging checkpoint creation
from server.engine.metrics_logger import TurnMetricsCollector, append_turn_metrics  # Phase 9
from server.engine.prompt_diff import diff_reports as _diff_reports, summarize_diff as _summarize_diff  # Phase 10
import threading


# ════════════════════════════════════════════════════════════════════════════
# PROVIDER-AGNOSTIC STREAMING ACCUMULATOR (Stop Persistence Fix)
# ════════════════════════════════════════════════════════════════════════════
# Purpose: Capture ALL streamed content (text, thoughts, tools) for ANY LLM
# provider during streaming, enabling handle_stop() to persist partial
# responses when user presses Stop.
#
# Problem Solved: The old XAI-only snapshot (`_XAI_PARTIAL_SNAPSHOTS` in
# llm_bridge.py) only worked for Grok. Gemini, DeepSeek, OpenAI, Claude
# had NO snapshot mechanism, causing all content to vanish on Stop.
#
# Usage:
#   - sse_sender() calls update_streaming_accumulator() on each delta
#   - handle_stop() calls get_streaming_accumulator() to persist
#   - Normal completion calls clear_streaming_accumulator()
#
# Future-Proof: Works for ANY provider - accumulator is at the SSE layer,
# not provider layer. New LLMs automatically benefit.
# ════════════════════════════════════════════════════════════════════════════

_STREAMING_ACCUMULATORS: Dict[str, List[Dict[str, Any]]] = {}
_ACCUMULATOR_LOCK = threading.RLock()


def update_streaming_accumulator(session_id: str, content_parts: List[Dict[str, Any]]) -> None:
    """
    Thread-safe update of streaming content for a session.
    
    Called by sse_sender() on each delta/thought/tool_use event.
    The accumulator stores the FULL content-parts array, not diffs.
    """
    if not session_id:
        return
    with _ACCUMULATOR_LOCK:
        _STREAMING_ACCUMULATORS[str(session_id)] = list(content_parts)


def get_streaming_accumulator(session_id: str) -> Optional[List[Dict[str, Any]]]:
    """
    Get accumulated streaming content for stop persistence.
    
    Called by handle_stop() to retrieve partial response for saving.
    Returns a copy to prevent mutation issues.
    """
    if not session_id:
        return None
    with _ACCUMULATOR_LOCK:
        parts = _STREAMING_ACCUMULATORS.get(str(session_id))
        return list(parts) if parts else None


def clear_streaming_accumulator(session_id: str) -> None:
    """
    Clear accumulator after successful persist or normal completion.
    
    Called after:
    - Normal response completion (in _handle_chat_async)
    - Successful stop persistence (in handle_stop)
    """
    if not session_id:
        return
    with _ACCUMULATOR_LOCK:
        _STREAMING_ACCUMULATORS.pop(str(session_id), None)


@dataclass
class AgentRequest:
    """Structured request for the agentic endpoint."""
    message: str
    session_id: Optional[str] = None
    chat_file: Optional[str] = None
    agent_id: Optional[str] = None
    active_file: Optional[str] = None
    cursor_line: Optional[int] = None
    include_tree: bool = True
    attachments: list = None
    auto_approve: bool = False
    agent_config: Optional[Dict[str, Any]] = None  # Phase A: Agent config for LLM Bridge
    relay_enabled: bool = True  # PHASE 35.6: Control relay instructions in system prompt
    prompt_version: Optional[str] = None  # Phase 5: Prompt build mode (v1, v1_slim)
    interaction_mode: str = 'code'  # Interaction mode: 'strict_chat', 'chat', 'code', 'semiauto', 'auto'
    
    def __post_init__(self):
        if self.attachments is None:
            self.attachments = []
        if not self.session_id:
            self.session_id = str(uuid4())


@dataclass 
class SSEEvent:
    """Server-Sent Event structure."""
    event: str
    data: Dict[str, Any]
    id: Optional[str] = None
    
    def to_sse(self) -> str:
        """Format as SSE string."""
        lines = []
        if self.id:
            lines.append(f"id: {self.id}")
        lines.append(f"event: {self.event}")
        lines.append(f"data: {json.dumps(self.data)}")
        lines.append("")
        lines.append("")
        return "\n".join(lines)


class AgentRouteHandler:
    """
    HTTP route handler for the new agentic endpoint.
    
    Bridges HTTP requests to the async AgentLoop and streams responses via SSE.
    
    Usage (in server.py):
        from server.engine.routes import AgentRouteHandler
        
        handler = AgentRouteHandler(project_root, relay_dir)
        
        # In do_POST:
        if path == '/api/agent/v1/chat':
            for sse_chunk in handler.handle_chat(request_data):
                wfile.write(sse_chunk.encode())
    """
    
    def __init__(
        self,
        project_root: str,
        relay_dir: str,
        llm_caller: Optional[Callable] = None,
        tool_executor: Optional[ToolExecutor] = None,
        chats_dir: Optional[str] = None
    ):
        """
        Initialize the route handler.
        
        Args:
            project_root: Root directory for file operations
            relay_dir: Directory for relay data (chats, config)
            llm_caller: Optional custom LLM caller function
            tool_executor: Optional custom tool executor
        """
        self.project_root = Path(project_root).resolve()
        self.relay_dir = Path(relay_dir).resolve()
        # Use provided chats_dir or fall back to relay_dir/chats
        self.chats_dir = Path(chats_dir).resolve() if chats_dir else self.relay_dir / "chats"
        self._workspace_dir = None  # Will be set dynamically
        
        # Components
        self.session_manager = get_session_manager()
        self.event_bus = get_event_bus()
        self.session_memory = get_session_memory()
        self.agent_manager = get_agent_manager(str(self.relay_dir))
        self.feature_flags = get_feature_flags(str(self.relay_dir))
        
        # Custom or default components
        self._llm_caller = llm_caller
        self._tool_executor = tool_executor or create_tool_executor(
            project_root=str(self.project_root)
        )
        
        # Phase Ghost-2: Memory Store
        try:
            self.memory_store = MemoryStore(str(self.project_root))
        except Exception as e:
            print(f"⚠️ [Routes] MemoryStore init failed: {e}")
            self.memory_store = None
        
        # Track active sessions
        self._active_requests: Dict[str, datetime] = {}
        
        # PHASE 5.18: Baton Lock - Prevent duplicate relays
        self._relayed_message_ids = set()
    
    def handle_chat(
        self,
        request_data: Dict[str, Any],
        send_headers_callback: Optional[Callable] = None
    ) -> Generator[str, None, None]:
        """
        Handle a chat request and yield SSE events.
        
        This is a synchronous generator that wraps the async AgentLoop.
        
        Args:
            request_data: Request payload from client
            send_headers_callback: Optional callback to send HTTP headers
            
        Yields:
            SSE-formatted strings
        """
        # Parse request
        request = self._parse_request(request_data)
        
        # Check for duplicate requests
        request_key = f"{request.chat_file}:{request.agent_id}"
        if request_key in self._active_requests:
            yield SSEEvent("error", {
                "message": "A request is already in progress for this chat"
            }).to_sse()
            return
        
        self._active_requests[request_key] = datetime.now()
        print(f"🔍 [Routes DEBUG] handle_chat starting for {request_key}", flush=True)
        
        # Stream Broker: broadcast events to IDE subscribers (Telegram parity)
        broker = StreamBroker.get_instance()
        broker.set_active_stream(
            session_id=request_key,
            user_message=request.message or "",
            agent_name=request.agent_id or "",
            chat_file=request.chat_file or "",
        )

        try:
            # Run the async handler in a new event loop
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            try:
                # Create async generator and iterate
                async_gen = self._handle_chat_async(request)
                print(f"🔍 [Routes DEBUG] async_gen created, starting iteration", flush=True)
                event_count = 0
                
                while True:
                    try:
                        event = loop.run_until_complete(async_gen.__anext__())
                        event_count += 1
                        # Minimal log to maintain flush behavior (prevents buffering issues)
                        if event_count % 50 == 0:  # Log every 50th event
                            print(f"📤 [Routes] Event count: {event_count}", flush=True)
                        # Stream Broker: broadcast to IDE subscribers
                        broker.broadcast(event)
                        yield event
                    except StopAsyncIteration:
                        print(f"🔍 [Routes DEBUG] StopAsyncIteration after {event_count} events", flush=True)
                        break
                    except Exception as inner_e:
                        import traceback
                        print(f"❌ [Routes] Inner error: {inner_e}", flush=True)
                        traceback.print_exc()  # <--- CRITICAL: Print full stack trace
                        err_event = SSEEvent("error", {"message": str(inner_e)}).to_sse()
                        broker.broadcast(err_event)
                        yield err_event
                        break
            finally:
                print(f"🔍 [Routes DEBUG] Closing event loop", flush=True)
                loop.close()
                
        finally:
            # Cleanup
            broker.clear_active_stream()
            if request_key in self._active_requests:
                del self._active_requests[request_key]
    
    async def _handle_chat_async(self, request: AgentRequest) -> Generator[str, None, None]:
        """
        Async implementation of chat handling.
        
        Yields SSE events as the AgentLoop processes the request.
        """
        print(f" [Routes] Module path: {__file__}", flush=True)
        print(f" [Routes DEBUG] _handle_chat_async ENTERED for chat={request.chat_file}, agent={request.agent_id}", flush=True)
        print(f" [Routes DEBUG] agent_config present: {request.agent_config is not None}", flush=True)
        start_time = time.time()
        full_response = ""
        is_resumption = False
        
        try:
            # Build context
            context = None
            if request.active_file:
                aggregator = create_context_aggregator(str(self.project_root))
                context = aggregator.build_context(
                    prompt=request.message,
                    active_file=request.active_file,
                    cursor_line=request.cursor_line,
                    include_structure=request.include_tree
                )
            
            # Phase D: Get or create session for this chat (enables persistence)
            session = self.session_manager.get_or_create_session_for_chat(
                chat_file=request.chat_file,
                project_path=str(self.project_root),
                active_file=request.active_file
            )
            actual_session_id = session.session_id
            
            # CLEAN ROOM: Clear any stale streaming accumulator from previous
            # (possibly orphaned) requests on this session. Without this, an
            # orphaned provider thread from a stopped request can write content
            # into the shared accumulator, contaminating the next request.
            try:
                clear_streaming_accumulator(str(actual_session_id))
            except Exception:
                pass
            
            # Phase 9: Per-request metrics collector
            metrics_collector = TurnMetricsCollector()
            
            try:
                if session.current_state == AgentState.IDLE:
                    meta = getattr(session, 'metadata', None) or {}
                    if meta.get('stop_requested') is True:
                        meta = dict(meta)
                        meta.pop('stop_requested', None)
                        meta.pop('stop_persisted', None)
                        meta.pop('stop_message_id', None)
                        session = session.model_copy(update={
                            "metadata": meta,
                            "updated_at": datetime.now(),
                        })
                        self.session_manager.save_session(session)
            except Exception:
                pass
            
            # Phase Ghost-2: Start session tracking & Log User Message
            if self.memory_store:
                try:
                    self.memory_store.start_session(str(actual_session_id))
                    self.memory_store.log_message(
                        session_id=str(actual_session_id),
                        role="user",
                        content=request.message,
                        agent_name="User"
                    )
                except Exception as e:
                    print(f" [Ghost] Failed to log user message: {e}")

            def _guess_mime(path_str: str) -> str:
                guessed, _ = mimetypes.guess_type(path_str)
                return guessed or "image/png"

            def _extract_image_mentions(message_text: str) -> List[Dict[str, Any]]:
                if not isinstance(message_text, str) or not message_text:
                    return []

                # Matches @path/to/file.ext until whitespace/newline
                matches = re.findall(r'@([^\s\n\r]+)', message_text)
                if not matches:
                    return []

                image_exts = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg', '.ico'}
                out: List[Dict[str, Any]] = []
                seen = set()

                for raw in matches:
                    candidate = raw.strip().strip('"').strip("'").strip()
                    # Common case: @assets/img.png) or @assets/img.png, -> strip trailing punctuation
                    candidate = candidate.rstrip(').,;:')
                    if not candidate:
                        continue
                    # Normalize slashes
                    rel = candidate.replace('\\\\', '/').replace('\\', '/')

                    suffix = Path(rel).suffix.lower()
                    if suffix not in image_exts:
                        continue

                    try:
                        full_path = (self.project_root / rel).resolve()
                        # Security: must be within project root
                        if not str(full_path).startswith(str(self.project_root)):
                            continue
                        if not full_path.exists() or not full_path.is_file():
                            continue
                    except Exception:
                        continue

                    key = rel.lower()
                    if key in seen:
                        continue
                    seen.add(key)

                    out.append({
                        'type': 'image',
                        'path': rel,
                        'mime': _guess_mime(rel)
                    })

                return out
            
            # =====================================================================
            # PHASE 4.7 FIX: Smart Session Resumption
            # Check IMMEDIATELY after fetching session. If session is already in
            # EXECUTING, TOOL_APPROVAL, or THINKING state, this is a RESUMPTION
            # request (e.g., after tool approval or tool rejection).
            # We must NOT reset to IDLE.
            # =====================================================================
            is_resumption = False
            if session.current_state in [AgentState.EXECUTING, AgentState.TOOL_APPROVAL, AgentState.THINKING]:
                print(f" [Routes] Resuming ACTIVE session {actual_session_id} in state {session.current_state.value}")
                is_resumption = True
                # Just update the last_active timestamp, preserve state
                self.session_manager.update_session(actual_session_id)
            elif session.current_state == AgentState.IDLE:
                # Session is already IDLE - leave it IDLE for AgentLoop.start() to transition
                print(f" [Routes] Session {actual_session_id} is IDLE - ready for start()")
            else:
                # Other states (PLANNING, OBSERVING, ERROR) - reset to IDLE for a clean start()
                print(f" [SessionManager] Resetting session {actual_session_id} from {session.current_state.value} to IDLE")
                try:
                    self.session_manager.transition_to(
                        actual_session_id,
                        AgentState.IDLE,
                        "[FORCE RESET] New request in same chat"
                    )
                except Exception as reset_err:
                    # Defense-in-depth: if direct→IDLE fails, route through ERROR→IDLE
                    print(f"⚠️ [SessionManager] Direct IDLE reset failed ({reset_err}), routing through ERROR")
                    try:
                        self.session_manager.transition_to(
                            actual_session_id, AgentState.ERROR,
                            f"[FORCE RESET] Intermediate error state: {reset_err}"
                        )
                        self.session_manager.transition_to(
                            actual_session_id, AgentState.IDLE,
                            "[FORCE RESET] Recovery from error state"
                        )
                    except Exception:
                        pass  # Session will be force-reset again at line 968
                # Re-fetch session after reset
                session = self.session_manager.get_session(actual_session_id)
            
            print(f" [SessionManager] Using session {actual_session_id} for chat {request.chat_file} (State: {session.current_state.value}, Resumption: {is_resumption})")

            # =====================================================================
            # PHASE 8.1 FIX: Hot-Swap Logic (Windsurf-Style)
            # Detect if the incoming request is for a different agent than the session owner.
            # If so, perform a "Hot-Swap" - update the session's agent_id so the history shows the switch.
            # =====================================================================
            session_agent_id = session.metadata.get('agent_id') if session.metadata else None
            
            # BUG 2 FIX: INITIAL CLAIM
            # If the session has NO owner (e.g. just created), claim it for the current agent.
            if not session_agent_id and request.agent_id:
                print(f" [Routes] Initializing session ownership: {request.agent_id}")
                session = self.session_manager.update_session_agent(actual_session_id, request.agent_id)
                session_agent_id = request.agent_id

            # BUG 2 FIX: Backend Policy Enforcement
            # If resuming (EXECUTING/TOOL_APPROVAL), the SESSION is the authority, not the frontend.
            if is_resumption and session_agent_id:
                if request.agent_id != session_agent_id:
                    # SAVE the frontend's requested agent BEFORE overwriting
                    frontend_requested_agent = request.agent_id
                    
                    # [THE BOUNCER] VERIFIED (Block 3)
                    # Resumption Guard: Prevents "Identity Hijacking" during approval/execution.
                    # If frontend sends wrong agent_id, we FORCE the session owner.
                    print(f" [Routes] Resumption Guard: Ignoring frontend agent '{frontend_requested_agent}', enforcing session agent '{session_agent_id}'")
                    # Force the request to use the session's agent ID
                    request.agent_id = session_agent_id
                    
                    # BUG 2 FIX: CRITICAL - RELOAD CONFIG
                    # We must update the agent_config so the Bridge initializes with the CORRECT agent (Gemini),
                    # not the stale one (Sonnet) requested by the frontend.
                    enforced_agent_config = self.agent_manager.get_agent(session_agent_id)
                    if enforced_agent_config:
                        request.agent_config = enforced_agent_config
                        print(f" [Routes] Resumption Guard: Reloaded config for {enforced_agent_config.get('name')}")
                        
                        # BUG 2 UI FIX: Force Frontend to correct itself
                        # The frontend optimistically showed the wrong agent. Tell it the correct one.
                        yield SSEEvent("hot_swap", {
                            "previous_agent": frontend_requested_agent,  # The one they asked for
                            "new_agent": session_agent_id,               # The one we are enforcing
                            "message": f" Resumption Guard: Continuing with {enforced_agent_config.get('name')}"
                        }).to_sse()
                        
                    else:
                        print(f" [Routes] Resumption Guard: Failed to load config for {session_agent_id}")
            
            # Standard Hot-Swap (Only if NOT resuming)
            elif request.agent_id and session_agent_id and request.agent_id != session_agent_id:
                print(f" [Routes] Agent mismatch - Performing Hot-Swap: {session_agent_id} -> {request.agent_id}")
                # Update session ownership
                session = self.session_manager.update_session_agent(actual_session_id, request.agent_id)
                # Emit meta-event for frontend
                yield SSEEvent("hot_swap", {
                    "previous_agent": session_agent_id,
                    "new_agent": request.agent_id,
                    "message": f"Hot-swapping execution to {request.agent_id}..."
                }).to_sse()
            
            # Emit start event with actual session ID and CORRECT agent info
            # BUG 2 UI FIX: Frontend uses this to update the bubble label immediately
            yield SSEEvent("start", {
                "session_id": str(actual_session_id),
                "agent_id": request.agent_id,
                "agent_name": request.agent_config.get('name') if request.agent_config else request.agent_id,
                "timestamp": datetime.now().isoformat(),
                "user_message": request.message or "",
                "chat_file": request.chat_file or "",
            }).to_sse()
            
            # Phase A: Create LLM callback from agent config
            # PHASE 4 FIX: Resolve agent_id to config if not provided
            agent_config = request.agent_config
            
            if not agent_config and request.agent_id:
                agent = self.agent_manager.get_agent(request.agent_id)
                if agent:
                    # Map config to AgentConfig expected format if needed
                    # AgentManager returns dict with keys like 'api_key', 'model'
                    print(f" [Routes] Resolved agent '{request.agent_id}' from roster")
                    agent_config = agent
                else:
                    print(f" [Routes] Agent '{request.agent_id}' not found in roster")
            
            # Use resolved config or fall back to defaults (which might fail)
            request.agent_config = agent_config
            
            # T1.4 DIAGNOSTIC: Log web_search_enabled state at route level
            if agent_config:
                _params = agent_config.get('parameters', {}) if isinstance(agent_config, dict) else getattr(agent_config, 'parameters', {})
                _ws = _params.get('web_search_enabled') if _params else 'NO_PARAMS'
                print(f"🔍 [Routes T1.4] agent_id={request.agent_id}, web_search_enabled={_ws!r}, provider={agent_config.get('provider') if isinstance(agent_config, dict) else getattr(agent_config, 'provider', '?')}")
            
            llm_callback = self._llm_caller  # Default to legacy caller
            
            # Create async queue for real-time streaming
            stream_queue = asyncio.Queue()
            
            # FIX Issue A: Capture the running event loop ONCE here (main thread)
            # so sse_sender can use it safely from ThreadPoolExecutor workers
            main_loop = asyncio.get_running_loop()
            
            if request.agent_config:
                # ════════════════════════════════════════════════════════════════
                # STOP PERSISTENCE FIX: Local content accumulator for this request
                # We capture ALL streaming content here so handle_stop() can persist
                # partial responses for ANY provider (Gemini, DeepSeek, OpenAI, etc.)
                # ════════════════════════════════════════════════════════════════
                accumulated_content_parts = []  # Local accumulator for this request
                
                # Create SSE sender that puts events on the queue for real-time streaming
                def sse_sender(event_type: str, data: dict):
                    nonlocal accumulated_content_parts
                    
                    try:
                        # Use the captured main_loop reference (thread-safe)
                        # This works from any thread including ThreadPoolExecutor workers
                        main_loop.call_soon_threadsafe(
                            stream_queue.put_nowait,
                            SSEEvent(event_type, data).to_sse()
                        )
                    except RuntimeError as e:
                        # Loop closed - swallow silently (request already finishing)
                        if "closed" in str(e).lower():
                            pass
                        else:
                            print(f" [Routes] Queue put error: {e}")
                    except Exception as e:
                        # Never crash the request - log and continue
                        print(f" [Routes] Queue put error: {e}")
                    
                    # Phase 9: Capture time-to-first-token on first visible stream event
                    try:
                        if event_type in ('text_delta', 'delta', 'thought_delta', 'tool_start'):
                            metrics_collector.record_first_stream_event(time.time())
                    except Exception:
                        pass  # Non-fatal
                    
                    # Phase 11: Record circuit breaker events in metrics + debug log
                    try:
                        if event_type == "warning" and isinstance(data, dict) and data.get("type") == "circuit_breaker":
                            cb_reason = data.get("reason", "unknown")
                            metrics_collector.record_circuit_breaker(cb_reason)
                            try:
                                _cb_debug = get_debug_logger(str(self.relay_dir))
                                _cb_debug.log_warning(
                                    f"Circuit breaker triggered: {cb_reason} "
                                    f"(tool={data.get('tool')}, "
                                    f"repeats={data.get('repeat_count')}, "
                                    f"global={data.get('global_repeat_count')})"
                                )
                            except Exception:
                                pass
                    except Exception:
                        pass  # Non-fatal
                    
                    # ════════════════════════════════════════════════════════════════
                    # STOP PERSISTENCE: Accumulate content parts for all providers
                    # This is the key fix - we capture EVERYTHING that streams through
                    # NOTE: Event types must match what LLM bridge emits!
                    # LLM bridge emits: text_delta, thought_start/delta/end, tool_start/delta/end
                    # ════════════════════════════════════════════════════════════════
                    try:
                        # TEXT DELTAS - actual event type is 'text_delta' or 'delta'
                        if event_type in ('text_delta', 'delta'):
                            text_chunk = data.get('text', data.get('chunk', ''))
                            if text_chunk:
                                if accumulated_content_parts and accumulated_content_parts[-1].get('type') == 'text':
                                    accumulated_content_parts[-1]['text'] += text_chunk
                                else:
                                    accumulated_content_parts.append({'type': 'text', 'text': text_chunk})
                        
                        # THOUGHT START - marks beginning of thought block
                        elif event_type == 'thought_start':
                            accumulated_content_parts.append({
                                'type': 'thought',
                                'text': '',
                                'thinking_label': data.get('thinking_label', 'Thinking'),
                                '_streaming': True  # Mark as in-progress
                            })
                        
                        # THOUGHT DELTA - streaming thought content
                        elif event_type == 'thought_delta':
                            chunk = data.get('chunk', data.get('text', ''))
                            if accumulated_content_parts and accumulated_content_parts[-1].get('type') == 'thought':
                                accumulated_content_parts[-1]['text'] += chunk
                            else:
                                accumulated_content_parts.append({
                                    'type': 'thought',
                                    'text': chunk,
                                    '_streaming': True
                                })
                        
                        # THOUGHT END - close thought block with duration
                        elif event_type == 'thought_end':
                            if accumulated_content_parts and accumulated_content_parts[-1].get('type') == 'thought':
                                accumulated_content_parts[-1]['duration_ms'] = data.get('duration_ms')
                                accumulated_content_parts[-1].pop('_streaming', None)
                        
                        # Fallback for 'thought' event type (some providers may use this)
                        elif event_type == 'thought':
                            accumulated_content_parts.append({
                                'type': 'thought',
                                'text': data.get('text', data.get('content', '')),
                                'duration_ms': data.get('duration_ms'),
                                'thinking_label': data.get('thinking_label', 'Thinking')
                            })
                        
                        # TOOL START - marks beginning of tool call
                        elif event_type == 'tool_start':
                            tool_call_id = data.get('id') or data.get('call_id') or data.get('tool_use_id')
                            accumulated_content_parts.append({
                                'type': 'tool_use',
                                'id': tool_call_id,
                                'tool': data.get('tool') or data.get('name'),
                                'params': data.get('params', {}),
                                '_streaming': True
                            })
                        
                        # TOOL DELTA - streaming tool call progress
                        elif event_type == 'tool_delta':
                            # Tool delta usually contains progress/drafting info
                            # Update last tool_use if exists
                            if accumulated_content_parts and accumulated_content_parts[-1].get('type') == 'tool_use':
                                # Merge any new params
                                if data.get('params'):
                                    existing_params = accumulated_content_parts[-1].get('params', {})
                                    existing_params.update(data.get('params', {}))
                                    accumulated_content_parts[-1]['params'] = existing_params
                        
                        # TOOL END - close tool block with result
                        elif event_type == 'tool_end':
                            if accumulated_content_parts and accumulated_content_parts[-1].get('type') == 'tool_use':
                                accumulated_content_parts[-1].pop('_streaming', None)
                                if data.get('result'):
                                    accumulated_content_parts[-1]['result'] = data.get('result')
                        
                        # TOOL USE - direct tool_use events (Anthropic format)
                        elif event_type == 'tool_use':
                            accumulated_content_parts.append({
                                'type': 'tool_use',
                                'id': data.get('id'),
                                'tool': data.get('tool') or data.get('name'),
                                'params': data.get('params', data.get('input', {}))
                            })
                        
                        # TOOL RESULT - result from tool execution
                        elif event_type == 'tool_result':
                            tool_call_id = data.get('tool_use_id') or data.get('id') or data.get('call_id')
                            tool_output = data.get('output')
                            if tool_output is None:
                                tool_output = data.get('content')
                            if tool_output is None:
                                tool_output = data.get('result')
                            if tool_output is None:
                                tool_output = ''
                            _p22_tr_part = {
                                'type': 'tool_result',
                                'tool_use_id': tool_call_id,
                                'content': tool_output,
                                'is_error': (not bool(data.get('success', True))),
                                'artifacts': list(data.get('artifacts', []) or [])
                            }
                            # Phase 22: Persist diff data for inline diff viewer
                            if data.get('diff'):
                                _p22_tr_part['diff_data'] = data['diff']
                            if data.get('staged'):
                                _p22_tr_part['staged'] = True
                                _p22_tr_part['staged_filepath'] = data.get('staged_filepath') or data.get('filepath') or ''
                                _p22_tr_part['change_type'] = data.get('change_type', 'modify')
                                _p22_tr_part['pending_count'] = data.get('pending_count', 0)
                            accumulated_content_parts.append(_p22_tr_part)
                        
                        # FUNCTION CALL - OpenAI function call format
                        elif event_type == 'function_call':
                            accumulated_content_parts.append({
                                'type': 'tool_use',
                                'id': data.get('id') or data.get('call_id'),
                                'tool': data.get('name') or data.get('function'),
                                'params': data.get('arguments', data.get('params', {}))
                            })
                        
                        # Update global accumulator for handle_stop() to access
                        # We update after EVERY delta to ensure stop captures current state
                        if accumulated_content_parts:
                            update_streaming_accumulator(str(actual_session_id), accumulated_content_parts)
                    
                    except Exception as e:
                        # Non-fatal - never crash streaming for accumulator issues
                        print(f"⚠️ [Routes] Accumulator error (non-fatal): {e}")
                
                # Load chat history for AI memory
                chat_history = self._load_chat_history(request.chat_file) if request.chat_file else []
                
                # P0: TOKEN SHREDDING (History Truncation)
                # ════════════════════════════════════════════════════════════════
                # T1.5: COMPACTION PIPELINE (replaces inline checkpoint logic)
                # Orchestrator handles: threshold check, memory flush, SRE manifest,
                # adaptive token-based windowing, emergency truncation at 95%.
                # ════════════════════════════════════════════════════════════════
                orchestrator = None  # M2 Fix: Explicit sentinel (replaces 'in dir()' check)
                if chat_history and len(chat_history) > 2:
                    try:
                        workspace_path = str(self.project_root)
                        agent_model = request.agent_config.get("model", "gpt-5.1") if request.agent_config else "gpt-5.1"
                        chat_file = request.chat_file or "default.json"
                        
                        # Initialize CheckpointOrchestrator (per-request, no shared state)
                        orchestrator = CheckpointOrchestrator(
                            project_root=workspace_path,
                            model=agent_model,
                            chat_file=chat_file,
                        )
                        
                        # Compute chat token count using per-message content estimation.
                        # This matches the context wheel's calculation (context_stats.py)
                        # so the trigger fires at the same % the user sees on the wheel.
                        # Previous approach (estimate_tokens on raw JSON string) inflated
                        # counts with JSON structural overhead, causing premature triggers.
                        raw_chat_tokens = None
                        try:
                            _chat_path = None
                            if self._workspace_dir:
                                _ws_chats = Path(self._workspace_dir) / "chats"
                                _ws_chat_f = _ws_chats / chat_file
                                if _ws_chat_f.exists():
                                    _chat_path = _ws_chat_f
                            if not _chat_path:
                                _chat_path = self.chats_dir / chat_file
                            if _chat_path and _chat_path.exists():
                                _raw_msgs = json.loads(_chat_path.read_text(encoding='utf-8-sig'))
                                if isinstance(_raw_msgs, list):
                                    raw_chat_tokens = estimate_chat_tokens(_raw_msgs)
                        except Exception as _e:
                            print(f"⚠️ [T1.5] Raw token count failed: {_e}")
                        
                        # T1.5: Pre-user-message token check (Gap #5)
                        # M1 Fix: Use raw file tokens when available (more accurate
                        # for tool-heavy chats where _load_chat_history strips content).
                        if raw_chat_tokens and raw_chat_tokens > 0:
                            orchestrator.token_monitor._accumulated_tokens = raw_chat_tokens
                            orchestrator.token_monitor._usage_pct = (
                                raw_chat_tokens / orchestrator.token_monitor.token_limit
                                if orchestrator.token_monitor.token_limit > 0 else 1.0
                            )
                            if orchestrator.token_monitor._usage_pct >= orchestrator.token_monitor.force_threshold:
                                orchestrator.token_monitor._pending_compact = True
                                orchestrator.token_monitor._force_truncate = True
                            elif orchestrator.token_monitor._usage_pct >= orchestrator.token_monitor.compact_threshold:
                                orchestrator.token_monitor._pending_compact = True
                        else:
                            orchestrator.token_monitor.update(chat_history)
                        
                        # T1.5 C1-Fix: Create a temporary flush callback for
                        # memory flush before the main LLM callback is created.
                        # This uses the same agent config to invoke the active model.
                        _flush_callback = None
                        try:
                            _flush_callback = await create_llm_callback(
                                agent_config=request.agent_config,
                                relay_dir=str(self.relay_dir),
                                project_root=str(self.project_root),
                                send_event=None,  # Silent — no SSE during flush
                                chat_history=[],   # Flush doesn't need chat history
                                chat_file=request.chat_file or "default.json"
                            )
                        except Exception as _flush_err:
                            print(f"⚠️ [T1.5] Flush callback creation failed (flush will be skipped): {_flush_err}")

                        # Run compaction pipeline (check + flush + SRE + rebuild)
                        compaction_result = await orchestrator.check_and_act(
                            messages=chat_history,
                            send_event=sse_sender,
                            llm_callback=_flush_callback,
                            raw_chat_tokens=raw_chat_tokens,
                            target_model=agent_model,
                        )
                        
                        if compaction_result.compacted:
                            chat_history = compaction_result.messages
                            orchestrator.token_monitor.reset()
                            # H4 Fix: Recompute from compacted history for accurate baseline
                            orchestrator.token_monitor.update(chat_history)
                            orchestrator.token_monitor.reset()  # Clear any signals from recompute
                            print(f" [T1.5] Compacted: {compaction_result.tokens_saved:,} tokens saved, "
                                  f"stage={compaction_result.stage_reached}, "
                                  f"{compaction_result.duration_ms}ms")
                        else:
                            # If a manifest already exists, inject it with adaptive window
                            existing_manifest = orchestrator.checkpoint_mgr.state.get("current_manifest")
                            if existing_manifest:
                                manifest_tokens = estimate_tokens(existing_manifest)
                                recent_window, recent_tok = orchestrator.adaptive_window.calculate_recent_window(
                                    chat_history, agent_model, manifest_tokens
                                )
                                chat_history = orchestrator.checkpoint_mgr.build_condensed_context(
                                    manifest=existing_manifest,
                                    recent_messages=recent_window,
                                    breadcrumb=""
                                )
                                print(f" [T1.5] Existing manifest + {len(recent_window)} recent ({recent_tok:,} tokens)")
                    except Exception as e:
                        # Non-fatal: Fall back to full history if orchestrator fails
                        print(f" [T1.5] Orchestrator failed (using full history): {e}")
                
                # Create LLM callback using the bridge, passing chat history
                # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
                llm_callback = await create_llm_callback(
                    agent_config=request.agent_config,
                    relay_dir=str(self.relay_dir),
                    project_root=str(self.project_root),
                    send_event=sse_sender,
                    chat_history=chat_history,
                    chat_file=request.chat_file or "default.json"
                )
                print(f" [Routes] LLM Bridge callback created for {request.agent_config.get('name', 'AI')} with {len(chat_history)} history messages")
                # Interaction Mode: propagate frontend mode to bridge for tool filtering + system prompt hint
                if hasattr(llm_callback, '_bridge'):
                    llm_callback._bridge._interaction_mode = request.interaction_mode
                    print(f"⚙️ [Routes] Interaction mode set on bridge: {request.interaction_mode}")
            
            # Create AgentLoop with the LLM callback
            
            # PHASE 7.5 FIX: Session-Aware Tool Execution
            # Create a bound wrapper that injects the current session_id into every tool call.
            # This ensures SessionMemory logs events to the correct session buffer.
            # GHOST-9: Create per-chat isolated tool executor
            # Phase 29: Create per-session staging area for staged file changes
            _p29_staging = get_staging_area(
                session_id=str(actual_session_id),
                project_root=self.project_root,
                checkpoint_manager=_p29_get_ckpt_mgr(str(self.project_root)),
                session_memory=self.session_memory,
            )
            chat_tool_executor = create_tool_executor(
                project_root=str(self.project_root),
                chat_file=request.chat_file or "default.json",
                staging_area=_p29_staging,
            )
            async def bound_tool_executor(tool_call: ToolCall, message_id: Optional[str] = None) -> ToolResult:
                # Phase 9: Record tool call for metrics
                try:
                    metrics_collector.record_tool_call(
                        tool_call.tool,
                        tool_call.params if hasattr(tool_call, 'params') else {}
                    )
                except Exception:
                    pass  # Non-fatal
                
                mid = message_id
                try:
                    s = self.session_manager.get_session(actual_session_id)
                    meta = getattr(s, 'metadata', None) or {}
                    mid = mid or meta.get('turn_message_id')
                    if not mid:
                        mid = f"msg_{uuid4().hex[:12]}"
                        meta = dict(meta)
                        meta['turn_message_id'] = mid
                        s = s.model_copy(update={
                            "metadata": meta,
                            "updated_at": datetime.now(),
                        })
                        self.session_manager.save_session(s)
                except Exception:
                    pass

                return await chat_tool_executor.execute(
                    tool_call=tool_call,
                    message_id=mid,
                    session_id=str(actual_session_id)
                )

            loop = create_agent_loop(
                session_id=actual_session_id,
                llm_callback=llm_callback,
                tool_executor=bound_tool_executor,
                send_event=sse_sender,
                auto_approve=request.auto_approve,
                code_tracker_state=getattr(session, 'code_tracker_state', None),  # Bug 4 Fix: Hydrate tracker
                vfs_cache_state=getattr(session, 'vfs_cache_state', None),  # Phase 9.4.2: Hydrate VFS cache
                project_root=self.project_root,  # Phase 9.4.3: For relative path resolution
                feature_flags=self.feature_flags  # Phase 03.01.A
            )
            
            # T1.5: Wire orchestrator into loop for mid-stream compaction monitoring
            if orchestrator is not None:
                loop.set_orchestrator(orchestrator)
                # Set baseline snapshot = chat history tokens at loop entry
                orchestrator.token_monitor._baseline_snapshot = orchestrator.token_monitor._accumulated_tokens
            
            # Set initial agent slug for self-handoff detection
            loop.current_agent_slug = request.agent_config.get('slug') if request.agent_config else None
            loop.current_agent_name = request.agent_config.get('name') if request.agent_config else None
            loop.current_agent_id = request.agent_config.get('id') if request.agent_config else None
            loop.original_user_request = request.message  # Store the original user request
            loop.relay_enabled = request.relay_enabled  # PHASE 35.6: Pass relay toggle to loop
            _live_relay_set(str(self.project_root), request.relay_enabled)  # Phase 29 Bug Fix: Seed live relay state
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 6: PROMPT VERSION SESSION PERSISTENCE (A/B Testing)
            # - Resumption: reuse session's stored prompt_version (sticky)
            # - Override: use request.prompt_version if allowed by config
            # - Default: use config default, fallback to 'v1'
            # ════════════════════════════════════════════════════════════════
            effective_prompt_version = 'v1'  # Safe default
            prompt_version_source = 'default'
            
            # Ensure session has metadata dict
            if not hasattr(session, 'metadata') or session.metadata is None:
                session.metadata = {}
            
            if is_resumption and session.metadata.get('prompt_version'):
                # Resumption: ALWAYS use session's stored version (invariant B: stickiness)
                effective_prompt_version = session.metadata['prompt_version']
                prompt_version_source = 'session'
                print(f"📋 [Phase 6] Resumption - using session prompt_version: {effective_prompt_version}")
            else:
                # Fresh request: check for override or use config default
                config_default = self.feature_flags.get('prompt_version', 'v1')
                allow_override = self.feature_flags.get('prompt_version_allow_override', True)
                
                if request.prompt_version and allow_override:
                    # Frontend requested a specific version and overrides are allowed
                    if request.prompt_version in ('v1', 'v1_slim', 'v2'):
                        effective_prompt_version = request.prompt_version
                        prompt_version_source = 'override'
                    else:
                        # Invalid version string - fall back to config default
                        effective_prompt_version = config_default if config_default in ('v1', 'v1_slim', 'v2') else 'v1'
                        prompt_version_source = 'config'
                        print(f"⚠️ [Phase 6] Invalid prompt_version '{request.prompt_version}', using: {effective_prompt_version}")
                else:
                    # Use config default
                    effective_prompt_version = config_default if config_default in ('v1', 'v1_slim', 'v2') else 'v1'
                    prompt_version_source = 'config'
                
                print(f"📋 [Phase 6] Fresh request - prompt_version: {effective_prompt_version} (source: {prompt_version_source})")
            
            # Persist to session metadata (invariant B: stickiness across ticks)
            session.metadata['prompt_version'] = effective_prompt_version
            session.metadata['prompt_version_source'] = prompt_version_source
            
            # Pass effective version to loop
            loop.prompt_version = effective_prompt_version
            
            # PHASE 35.6 FIX: ALWAYS set last_handoff_source to current agent
            # This prevents stale metadata from previous chats causing wrong agent issues
            if loop.current_agent_slug and session:
                if not hasattr(session, 'metadata') or session.metadata is None:
                    session.metadata = {}
                # ALWAYS update - don't check if exists (fixes stale session bug)
                session.metadata['last_handoff_source'] = loop.current_agent_slug
                # Clear stale handoff chain on new user message
                session.metadata['handoff_chain'] = [loop.current_agent_slug]
                print(f" [Routes] Set last_handoff_source: '{loop.current_agent_slug}' (chain reset)")
            
            # PHASE 9.5: Start debug session logging
            try:
                debug_logger = get_debug_logger(str(self.relay_dir))
                agent_name = request.agent_config.get('name', 'Unknown') if request.agent_config else 'Unknown'
                model = request.agent_config.get('model', 'unknown') if request.agent_config else 'unknown'
                provider = request.agent_config.get('provider', 'unknown') if request.agent_config else 'unknown'
                debug_logger.start_session(
                    session_id=str(actual_session_id),
                    agent_name=agent_name,
                    model=model,
                    provider=provider
                )
                debug_logger.log_info(f"User message: {request.message[:100]}..." if len(request.message) > 100 else f"User message: {request.message}")
            except Exception as e:
                print(f" [Routes] Debug logger init failed (non-fatal): {e}")
            
            # Start the loop with user message
            yield SSEEvent("status", {
                "state": "THINKING",
                "message": "Processing request..."
            }).to_sse()
            
            # Phase 36 FIX: Extract attachments from SAVED chat history (not frontend request)
            # The frontend sends attachments without paths (base64 only). The paths are only
            # added AFTER /api/send saves the file to disk. So we read from the saved history.
            resolved_attachments = request.attachments or []
            if chat_history:
                # Find the last user message in history (should have saved attachment paths)
                for msg in reversed(chat_history):
                    if msg.get('sender') == 'User' or msg.get('role') == 'user':
                        saved_attachments = msg.get('attachments', [])
                        if saved_attachments:
                            # Use the saved attachments which have disk paths
                            resolved_attachments = saved_attachments
                            print(f"🖼️ [Routes] Resolved {len(resolved_attachments)} attachment(s) from chat history")
                            for i, att in enumerate(resolved_attachments):
                                print(f"  [{i}] type={att.get('type')}, path={att.get('path')}")
                        break

            # Also treat @-mentioned image files as attachments so vision-capable models can see them.
            try:
                mentioned_images = _extract_image_mentions(request.message)
                if mentioned_images:
                    if not isinstance(resolved_attachments, list):
                        resolved_attachments = []

                    existing_paths = set()
                    for att in resolved_attachments:
                        if isinstance(att, dict) and isinstance(att.get('path'), str):
                            existing_paths.add(att['path'].replace('\\\\', '/').replace('\\', '/').lower())

                    added = 0
                    for att in mentioned_images:
                        p = att.get('path', '')
                        if isinstance(p, str) and p.replace('\\\\', '/').replace('\\', '/').lower() not in existing_paths:
                            resolved_attachments.append(att)
                            added += 1
                    print(f"🖼️ [Routes] Added {added} @-mentioned image(s) as attachments")
            except Exception as e:
                print(f"⚠️ [Routes] Failed to process @-mentioned images: {e}")
            
            # Start or Resume based on is_resumption flag (calculated BEFORE state transitions)
            # BUG FIX: Do NOT use loop.current_state here - it reads from SESSION which is already THINKING
            # This caused tick() to be called instead of start(), breaking artifact loading
            if not is_resumption:
                # Ensure session is IDLE; AgentLoop.start() enforces this invariant.
                try:
                    current_session = self.session_manager.get_session(actual_session_id)
                    if current_session and current_session.current_state != AgentState.IDLE:
                        self.session_manager.transition_to(
                            actual_session_id,
                            AgentState.IDLE,
                            "[FORCE RESET] Preparing for AgentLoop.start()"
                        )
                except Exception:
                    pass

                try:
                    current_session = self.session_manager.get_session(actual_session_id)
                    meta = getattr(current_session, 'metadata', None) or {}
                    meta = dict(meta)
                    meta['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                    current_session = current_session.model_copy(update={
                        "metadata": meta,
                        "updated_at": datetime.now(),
                    })
                    self.session_manager.save_session(current_session)
                except Exception:
                    pass

                llm_task = asyncio.create_task(loop.start(request.message, attachments=resolved_attachments))
            else:
                 # Resuming existing session (e.g. after tool approval/rejection)
                 print(f" [Routes] Resuming session {actual_session_id} in state {loop.current_state}")

                 # After a REJECTION, the original message already contains the
                 # tool_use + tool_result(denied) parts.  The AI's continuation
                 # must be a NEW assistant message, not overwrite the original.
                 # Generate a fresh turn_message_id so _save_ai_response_to_chat
                 # creates a new entry instead of replacing the existing one.
                 # Detection: set_tool_result() stores the rejection on
                 # session.last_tool_result with success=False.
                 try:
                     _rs = self.session_manager.get_session(actual_session_id)
                     _ltr = getattr(_rs, 'last_tool_result', None)
                     if _ltr and not getattr(_ltr, 'success', True):
                         # Rejection detected — new message needed
                         _rm = dict(getattr(_rs, 'metadata', None) or {})
                         _rm['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                         _rs = _rs.model_copy(update={"metadata": _rm, "updated_at": datetime.now()})
                         self.session_manager.save_session(_rs)
                         print(f" [Routes] Rejection-resume: new turn_message_id={_rm['turn_message_id']}")
                 except Exception:
                     pass

                 llm_task = asyncio.create_task(loop.tick())
            
            # PHASE 5.17: SSE HEARTBEAT / KEEP-ALIVE
            # Prevent Windows socket timeout (WinError 10053) during long LLM thinking.
            # Emit a heartbeat event every 5 seconds to keep the connection alive.
            # ════════════════════════════════════════════════════════════════
            last_heartbeat = time.time()
            heartbeat_interval = 5.0  # seconds
            
            # Drain queue while LLM runs. We purposely yield each SSE chunk
            # as soon as it arrives, but include a tiny sleep in the timeout
            # path so the event loop is never starved.
            while not llm_task.done():
                try:
                    # Wait for queue event with timeout
                    event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                    yield event
                except asyncio.TimeoutError:
                    # No event ready yet; briefly yield control so other tasks
                    # (including the LLM thread callbacks) can progress.
                    await asyncio.sleep(0.01)
                    
                    # PHASE 5.17: Emit heartbeat if enough time has passed
                    current_tick_time = time.time()
                    if current_tick_time - last_heartbeat >= heartbeat_interval:
                        yield SSEEvent("heartbeat", {"status": "keep-alive"}).to_sse()
                        last_heartbeat = current_tick_time
            
            # Drain remaining events after LLM task completes
            while not stream_queue.empty():
                try:
                    event = stream_queue.get_nowait()
                    yield event
                except asyncio.QueueEmpty:
                    break
            
            result = llm_task.result()
            
            # Process ticks until complete
            # PHASE 9.9.4: MAX TICKS IS USER-CONFIGURABLE
            # Default behavior is effectively unlimited (10000) unless the user
            # explicitly enables an override in relay/config.json.
            try:
                user_override = bool(self.feature_flags.get("agentic_max_ticks_user_override", False))
                enabled = bool(self.feature_flags.get("agentic_max_ticks_enabled", True))
                configured = self.feature_flags.get("agentic_max_ticks", 10000)
                configured_int = int(configured) if configured is not None else 10000
            except Exception:
                user_override = False
                enabled = True
                configured_int = 10000

            base_limit = configured_int if user_override else 10000

            # If disabled, use a very large number instead of infinity to keep comparisons simple.
            max_ticks = 1000000 if not enabled else max(1, min(base_limit, 1000000))
            tick_count = 0

            _relay_guard_saved = False  # Phase 29 Bug Fix: prevents double-save when relay guard blocks handoff
            _p29_had_handoff = False    # Phase 29.1: Track if any handoff occurred (for final-agent auto-accept)

            while (result == TickResult.CONTINUE or result == TickResult.HANDOFF or result == TickResult.COMPACT_NEEDED) and tick_count < max_ticks:
                tick_count += 1
                
                # ════════════════════════════════════════════════════════════════
                # STOP GUARD: Check stop_requested at the top of every iteration.
                # Without this, /stop from Telegram or IDE only aborts the current
                # LLM HTTP request (via abort_active_stream) but the tick loop
                # continues to the next handoff agent — making /stop ineffective
                # against multi-agent relay chains.
                # ════════════════════════════════════════════════════════════════
                try:
                    _stop_session = self.session_manager.get_session(actual_session_id)
                    _stop_meta = getattr(_stop_session, 'metadata', None) or {}
                    if _stop_meta.get('stop_requested') is True:
                        print(f"🛑 [Routes] stop_requested detected at tick {tick_count} — aborting loop (including pending handoffs)")
                        result = TickResult.DONE
                        break
                except Exception:
                    pass
                
                # ════════════════════════════════════════════════════════════════
                # T1.5: MID-STREAM COMPACTION HANDLER
                # When the agentic loop signals COMPACT_NEEDED, run the full
                # compaction pipeline, then continue the loop.
                # ════════════════════════════════════════════════════════════════
                if result == TickResult.COMPACT_NEEDED:
                    try:
                        _orch = getattr(loop, '_checkpoint_orchestrator', None)
                        if _orch:
                            print(f"🔄 [T1.5] Mid-stream compaction triggered at tick {tick_count}")
                            _compact_result = await _orch.check_and_act(
                                messages=chat_history,
                                send_event=sse_sender,
                                llm_callback=getattr(loop, 'llm_callback', None),
                                force=True,
                            )
                            if _compact_result.compacted:
                                chat_history = _compact_result.messages
                                # T1.5 C2-Fix: Propagate compacted history to the
                                # LLM callback so next model call uses fresh context
                                _live_cb = getattr(loop, 'llm_callback', None)
                                if _live_cb and hasattr(_live_cb, '_update_history'):
                                    _live_cb._update_history(chat_history)
                                # H4 Fix: Recompute from compacted history for accurate baseline
                                _orch.token_monitor.reset()
                                _orch.token_monitor.update(chat_history)
                                _orch.token_monitor.reset()  # Clear any signals from recompute
                                _orch.token_monitor._baseline_snapshot = _orch.token_monitor._accumulated_tokens
                                print(f"✅ [T1.5] Mid-stream compaction: saved {_compact_result.tokens_saved:,} tokens")
                    except Exception as _compact_err:
                        print(f"⚠️ [T1.5] Mid-stream compaction failed (continuing): {_compact_err}")
                    result = TickResult.CONTINUE
                    continue
                
                # Check for HANDOFF result
                if result == TickResult.HANDOFF:
                    # ════════════════════════════════════════════════════════════════
                    # PHASE 29 BUG FIX: LIVE relay guard (replaces stale snapshot)
                    # Previously checked request.relay_enabled — a snapshot from the
                    # initial HTTP request. During multi-hop chains (A→B→C), toggling
                    # relay OFF in the UI had no effect because the snapshot never
                    # updated. Now checks the live relay state store, which the
                    # frontend updates via POST /api/relay/state on every toggle.
                    # ════════════════════════════════════════════════════════════════
                    _relay_live = _live_relay_check(str(self.project_root))
                    if not _relay_live:
                        print(f"⛔ [RELAY GUARD] Handoff to '{loop.handoff_slug}' blocked — relay disabled (live check)")
                        # Also update loop's detection flag so future ticks don't detect new handoffs
                        loop.relay_enabled = False

                        # ════════════════════════════════════════════════════════════
                        # CRITICAL: Save the current agent's response BEFORE exiting.
                        # Without this, the streamed text vanishes on pollHistory
                        # because nothing was persisted to the chat file.
                        # ════════════════════════════════════════════════════════════
                        _guard_session = self.session_manager.get_session(actual_session_id)
                        if _guard_session and _guard_session.last_response:
                            _guard_agent_id = loop.current_agent_id or request.agent_id or 'unknown'
                            _guard_agent_name = loop.current_agent_name or (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')

                            _guard_mid = None
                            try:
                                _guard_meta = getattr(_guard_session, 'metadata', None) or {}
                                _guard_mid = _guard_meta.get('turn_message_id')
                            except Exception:
                                _guard_mid = None

                            _guard_save_id, _guard_save_content = self._save_ai_response_to_chat(
                                chat_file=request.chat_file,
                                response=_guard_session.last_response,
                                agent_id=_guard_agent_id,
                                agent_name=_guard_agent_name,
                                message_id=_guard_mid
                            )
                            if _guard_save_id:
                                full_response = _guard_save_content or _guard_session.last_response
                                _relay_guard_saved = True  # Prevent post-loop double-save
                                print(f"💾 [RELAY GUARD] Saved blocked agent's response (id={_guard_save_id})")

                                # Record the blocked handoff as a system event for UI transparency
                                try:
                                    self._append_system_event_to_chat(
                                        chat_file=request.chat_file,
                                        event_type="relay",
                                        payload={
                                            "relay_action": "blocked",
                                            "from_agent": _guard_agent_name,
                                            "from_agent_id": _guard_agent_id,
                                            "to_slug": loop.handoff_slug,
                                            "relay_tag": f"[!{loop.handoff_slug}]",
                                            "reason": "relay_disabled_live",
                                            "trigger_message_id": _guard_save_id,
                                        }
                                    )
                                except Exception:
                                    pass
                            else:
                                print(f"⚠️ [RELAY GUARD] Failed to save blocked agent's response")
                        else:
                            print(f"⚠️ [RELAY GUARD] No response to save (session empty)")

                        result = TickResult.DONE
                        continue

                    # ════════════════════════════════════════════════════════════════
                    # T6.8c FIX 1: SELF-HANDOFF GUARD (IDE Agentic Path)
                    # Prevents A→A loops. The Telegram relay path (line ~4056) has
                    # this guard, but it was missing from the agentic loop HANDOFF
                    # handler — causing infinite self-summon loops in Semi-Auto/Auto.
                    # ════════════════════════════════════════════════════════════════
                    _current_slug = (loop.current_agent_slug or '').lower().strip()
                    _target_slug = (loop.handoff_slug or '').lower().strip()
                    if _current_slug and _target_slug and _current_slug == _target_slug:
                        print(f"⛔ [SELF-HANDOFF GUARD] {_current_slug} tried to summon itself — blocking")
                        yield SSEEvent("warning", {
                            "type": "self_handoff_blocked",
                            "message": f"Agent '{loop.handoff_slug}' cannot hand off to itself. Ignoring handoff request.",
                            "source_slug": loop.current_agent_slug,
                            "target_slug": loop.handoff_slug
                        }).to_sse()

                        _sh_session = self.session_manager.get_session(actual_session_id)
                        if _sh_session and _sh_session.last_response:
                            _sh_agent_id = loop.current_agent_id or request.agent_id or 'unknown'
                            _sh_agent_name = loop.current_agent_name or (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')
                            _sh_mid = None
                            try:
                                _sh_meta = getattr(_sh_session, 'metadata', None) or {}
                                _sh_mid = _sh_meta.get('turn_message_id')
                            except Exception:
                                _sh_mid = None
                            _sh_save_id, _sh_save_content = self._save_ai_response_to_chat(
                                chat_file=request.chat_file,
                                response=_sh_session.last_response,
                                agent_id=_sh_agent_id,
                                agent_name=_sh_agent_name,
                                message_id=_sh_mid
                            )
                            if _sh_save_id:
                                full_response = _sh_save_content or _sh_session.last_response
                                _relay_guard_saved = True
                                print(f"💾 [SELF-HANDOFF GUARD] Saved blocked agent's response (id={_sh_save_id})")

                        result = TickResult.DONE
                        continue

                    # ════════════════════════════════════════════════════════════════
                    # T6.8c SOFTENED: TOOL ERROR STATUS REPORT (was: HARD BLOCK)
                    # Previously blocked relay handoff on any tool error. Now builds
                    # a server-side tool status report and injects it into the
                    # handoff context so the receiving agent knows exactly which
                    # tools succeeded and which failed. Mirrors the frontend's
                    # _buildToolStatusReport behavior for parity.
                    # ════════════════════════════════════════════════════════════════
                    _tool_status_lines = []
                    _has_tool_error = False
                    _tool_use_map = {}  # call_id -> {tool, params}
                    try:
                        for _part in getattr(loop, '_content_part_fragments', []):
                            if not isinstance(_part, dict):
                                continue
                            if _part.get('type') == 'tool_use':
                                _tool_use_map[_part.get('id', '')] = {
                                    'tool': _part.get('tool', 'unknown'),
                                    'params': _part.get('params', {})
                                }
                            elif _part.get('type') == 'tool_result':
                                _call_id = _part.get('tool_use_id', '')
                                _tool_info = _tool_use_map.get(_call_id, {})
                                _tool_name = _tool_info.get('tool', 'unknown')
                                _params = _tool_info.get('params', {})
                                _path = _params.get('path', _params.get('file', ''))
                                _is_err = _part.get('is_error', False)
                                _content = _part.get('content', '')
                                if _is_err:
                                    _has_tool_error = True
                                    _err_preview = str(_content)[:120] if _content else 'unknown error'
                                    _tool_status_lines.append(f"\u274c {_tool_name}({_path}) \u2014 {_err_preview}")
                                else:
                                    _tool_status_lines.append(f"\u2705 {_tool_name}({_path}) \u2014 success")
                    except Exception:
                        pass

                    _server_tool_status_report = ''
                    if _tool_status_lines:
                        _server_tool_status_report = '\n'.join(['Tool Status Report:'] + _tool_status_lines)

                    if _has_tool_error:
                        _fail_count = sum(1 for l in _tool_status_lines if '\u274c' in l)
                        _total_count = len(_tool_status_lines)
                        print(f"\u26a0\ufe0f [TOOL STATUS] {_fail_count}/{_total_count} tool(s) failed \u2014 error context injected into handoff to '{loop.handoff_slug}'")
                        yield SSEEvent("warning", {
                            "type": "tool_error_handoff_warning",
                            "message": f"{_fail_count} tool(s) failed \u2014 error context injected into handoff to '{loop.handoff_slug}'.",
                            "target_slug": loop.handoff_slug,
                            "tool_status_report": _server_tool_status_report
                        }).to_sse()

                    print(f"🔄 [Routes] Processing HANDOFF to slug: {loop.handoff_slug}")
                    
                    # 1. Force save of the "I'm handing off" message to disk
                    # This ensures the chat history is up-to-date for the NEXT agent to read
                    session = self.session_manager.get_session(actual_session_id)
                    save_success = False
                    response_message_id = None
                    if session and session.last_response:
                        # ════════════════════════════════════════════════════════════════
                        # BUG 1a FIX: Use CURRENT agent (loop.current_agent_*) not request agent
                        # request.agent_id is the ORIGINAL sender; loop.current_agent_id
                        # is updated after each handoff to reflect the CURRENT speaker.
                        # ════════════════════════════════════════════════════════════════
                        current_agent_id = loop.current_agent_id or request.agent_id or 'unknown'
                        current_agent_name = loop.current_agent_name or (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')

                        message_id_override = None
                        try:
                            meta = getattr(session, 'metadata', None) or {}
                            message_id_override = meta.get('turn_message_id')
                        except Exception:
                            message_id_override = None

                        response_message_id, _ = self._save_ai_response_to_chat(
                            chat_file=request.chat_file,
                            response=session.last_response,
                            agent_id=current_agent_id,
                            agent_name=current_agent_name,
                            message_id=message_id_override
                        )
                        save_success = bool(response_message_id)
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 8.4.7: PER-AGENT DONE EVENT (Chime Per Response)
                        # Emit a "done" event after each agent completes so the frontend
                        # can play the chime sound, not just at the end of the chain.
                        # ════════════════════════════════════════════════════════════════
                        if save_success:
                            yield SSEEvent("agent_done", {
                                "status": "success",
                                "agent": current_agent_name,
                                "agent_id": current_agent_id,
                                "handoff_to": loop.handoff_slug,
                                "full_content": session.last_response
                            }).to_sse()
                            print(f"🔔 [Routes] Emitted agent_done for {current_agent_name} (handoff to {loop.handoff_slug})")
                            
                            # ════════════════════════════════════════════════════════════════
                            # BUG 1b FIX: RESET response buffers for the NEXT agent
                            # This prevents the new agent from inheriting the old agent's text
                            # which caused "identity theft" / content duplication bugs.
                            # ════════════════════════════════════════════════════════════════
                            full_response = ""  # Reset local accumulator
                            session.last_response = ""  # Reset session buffer
                            print(f"🧹 [Routes] Reset response buffers after handoff save")
                            
                            # ════════════════════════════════════════════════════════════════
                            # BUG 4 FIX: SYNC CODE TRACKER to session before handoff
                            # Ensures each agent's file interaction history is persisted
                            # before the chime plays (data safety if browser closes)
                            # ════════════════════════════════════════════════════════════════
                            if hasattr(loop, '_code_tracker') and loop._code_tracker:
                                session.code_tracker_state = loop._code_tracker.to_dict()
                                self.session_manager.update_session(session.session_id)
                                print(f"💾 [Routes] Synced code tracker ({len(loop._code_tracker.edited_files)} edits, {len(loop._code_tracker.viewed_files)} views)")

                            try:
                                refreshed = self.session_manager.get_session(actual_session_id)
                                meta = getattr(refreshed, 'metadata', None) or {}
                                meta = dict(meta)
                                meta['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                                refreshed = refreshed.model_copy(update={
                                    "metadata": meta,
                                    "updated_at": datetime.now(),
                                })
                                self.session_manager.save_session(refreshed)
                            except Exception:
                                pass

                    _p29_had_handoff = True  # Phase 29.1: At least one handoff in this chain

                    # ════════════════════════════════════════════════════════════════
                    # PHASE 29.1: AUTO-ACCEPT STAGED CHANGES ON HANDOFF (MANDATORY)
                    # Outgoing LLM's turn is complete. Auto-accept all pending staged
                    # changes so the incoming LLM reads correct disk state.
                    # Each accept() creates a per-file checkpoint (undo preserved).
                    # Non-fatal: errors are logged but handoff proceeds (Invariant E).
                    # Timing: synchronous within the coroutine, guaranteed to complete
                    # before the next LLM's first tick() call (see plan §3 proof).
                    # ════════════════════════════════════════════════════════════════
                    try:
                        _p29_handoff_staging = get_staging_area(
                            session_id=str(actual_session_id),
                            project_root=self.project_root,
                            checkpoint_manager=_p29_get_ckpt_mgr(str(self.project_root)),
                            session_memory=self.session_memory,
                        )
                        # BUG 27 FIX: Check stop_requested before handoff auto-accept.
                        # Without this guard, files could be written to disk even after
                        # the user clicked Stop/Reject All (race condition).
                        _p29_handoff_stop = False
                        try:
                            _p29_hs = self.session_manager.get_session(actual_session_id)
                            _p29_hm = getattr(_p29_hs, 'metadata', None) or {}
                            _p29_handoff_stop = (_p29_hm.get('stop_persisted') is True) or (_p29_hm.get('stop_requested') is True)
                        except Exception:
                            pass
                        _p29_pending = _p29_handoff_staging.get_pending_count()
                        if _p29_pending > 0 and not _p29_handoff_stop:
                            _accepted, _undo_map, _undo_map_by_call_id, _accepted_records, _errors = _p29_handoff_staging.accept_all_with_metadata()
                            _accepted_files = []
                            _seen_files = set()
                            for _rec in _accepted_records:
                                _fp = _rec.get("filepath")
                                if _fp and _fp not in _seen_files:
                                    _seen_files.add(_fp)
                                    _accepted_files.append(_fp)
                            print(f"📋 [Phase 29.1] Handoff auto-accept: {_accepted}/{_p29_pending} files"
                                  f" ({len(_errors)} errors)")
                            yield SSEEvent("staging_flush", {
                                "reason": "handoff",
                                "accepted_count": _accepted,
                                "accepted_files": _accepted_files,
                                "accepted_records": _accepted_records,
                                "undo_map": _undo_map,
                                "undo_map_by_call_id": _undo_map_by_call_id,
                                "error_count": len(_errors),
                                "errors": _errors,
                                "from_agent": loop.current_agent_name or "Unknown",
                                "to_slug": loop.handoff_slug,
                            }).to_sse()
                            if _errors:
                                print(f"⚠️ [Phase 29.1] Auto-accept errors: {_errors}")
                    except Exception as _p29_err:
                        print(f"⚠️ [Phase 29.1] Handoff auto-accept failed (non-fatal): {_p29_err}")

                    # 2. Resolve Target Agent (CASE-AGNOSTIC)
                    # Normalize to lowercase immediately - bulletproof parser
                    target_slug = loop.handoff_slug.lower().strip()

                    try:
                        from_agent_name = loop.current_agent_name or "Unknown"
                        from_agent_id = loop.current_agent_id or "unknown"
                        self._append_system_event_to_chat(
                            chat_file=request.chat_file,
                            event_type="relay",
                            payload={
                                "relay_action": "requested",
                                "from_agent": from_agent_name,
                                "from_agent_id": from_agent_id,
                                "to_slug": target_slug,
                                "relay_tag": f"[!{target_slug}]",
                                "trigger_message_id": response_message_id,
                            }
                        )
                    except Exception:
                        pass
                    agents = self.agent_manager.list_agents(redact_keys=False) # Get full config
                    target_agent = next((a for a in agents if a.get('slug', '').lower() == target_slug), None)
                    
                    if not target_agent:
                        print(f"❌ [Routes] Invalid handoff slug: {target_slug}")
                        
                        # THE BOUNCER: FUZZY MATCH & AUTO-CORRECT
                        # Attempt to find the correct agent by name similarity or partial slug match.
                        
                        potential_match = None
                        best_agent = None
                        
                        for agent in agents:
                            a_name = agent.get('name', '').lower()
                            a_slug = agent.get('slug', '').lower()
                            t_slug = target_slug.lower().replace(" ", "").replace("!", "").replace("[", "").replace("]", "")
                            
                            # Check: Is the invalid slug actually the agent's NAME? (e.g. "Gemini 3 Pro")
                            if t_slug in a_name.replace(" ", "") or a_name.replace(" ", "") in t_slug:
                                best_agent = agent
                                break
                            
                        if best_agent:
                            print(f"✅ [Routes] The Bouncer Auto-Corrected '{target_slug}' -> '{best_agent['slug']}'")
                            target_slug = best_agent['slug']
                            target_agent = best_agent
                            
                            # Inject Hidden Nudge
                            nudge_msg = f"SYSTEM: You used an invalid tag format '[!{loop.handoff_slug}]'. I have corrected it to [!{target_slug}], but please use the exact SUMMON TAG next time."
                            
                            system_nudge = {
                                "role": "system",
                                "content": nudge_msg
                            }
                            
                            with FileLockManager.lock(str(request.chat_file)):
                                with open(request.chat_file, 'r+', encoding='utf-8') as f:
                                    hist = json.load(f)
                                    hist.append(system_nudge)
                                    f.seek(0)
                                    json.dump(hist, f, indent=2)
                                    f.truncate()
                        else:
                            # Genuine failure - Stop
                            print("⛔ [Routes] The Bouncer found NO match. Aborting.")
                            yield SSEEvent("error", {
                                "error": "Invalid Summon Tag",
                                "details": f"Slug '{target_slug}' not found and no close match."
                            }).to_sse()
                            result = TickResult.COMPLETE
                            break
                    
                    # PROCEED with (possibly corrected) target_agent
                    if target_agent:
                        print(f"✅ [Routes] Handoff Target: {target_agent['name']} ({target_agent['model']})")
                        
                        # 3. SEMANTIC DEDUPLICATION (LOOP PROTECTION)
                        # Check if this agent just repeated what the previous agent said.
                        new_history = self._load_chat_history(request.chat_file)
                        if len(new_history) >= 2:
                            current_content = new_history[-1].get('content', '')
                            # Find last assistant message that is NOT the current one
                            previous_content = ""
                            for text_msg in reversed(new_history[:-1]):
                                if text_msg.get('role') == 'assistant':
                                    previous_content = text_msg.get('content', '')
                                    break
                            
                            if previous_content:
                                import difflib
                                similarity = difflib.SequenceMatcher(None, current_content, previous_content).ratio()
                                print(f"🔍 [Routes] Loop Check: Similarity = {similarity:.2f}")
                                
                                if similarity > 0.8:
                                    print(f"⛔ [Routes] INFINITE LOOP DETECTED. Similarity {similarity:.2f} > 0.8. Aborting Relay.")
                                    # Force Stop
                                    yield SSEEvent("error", {
                                        "error": "Infinite Loop Detected",
                                        "details": "Agents are repeating redundant success messages."
                                    }).to_sse()
                                    # Write system message to chat to inform user/AI
                                    loop_msg = {
                                        "role": "system",
                                        "content": "SYSTEM: Loop Detected. Agents are repeating each other (Success Echo). Chain terminated to save tokens."
                                    }
                                    with FileLockManager.lock(str(request.chat_file)):
                                        with open(request.chat_file, 'r+', encoding='utf-8') as f:
                                            hist = json.load(f)
                                            hist.append(loop_msg)
                                            f.seek(0)
                                            json.dump(hist, f, indent=2)
                                            f.truncate()
                                            
                                    result = TickResult.COMPLETE
                                    break

                        # 4. Emit Handoff Event (Frontend UI Update)
                        try:
                            from_agent_name = loop.current_agent_name or "Unknown"
                            from_agent_id = loop.current_agent_id or "unknown"
                            self._append_system_event_to_chat(
                                chat_file=request.chat_file,
                                event_type="relay",
                                payload={
                                    "relay_action": "executed",
                                    "from_agent": from_agent_name,
                                    "from_agent_id": from_agent_id,
                                    "to_agent": target_agent.get('name', ''),
                                    "to_agent_id": target_agent.get('id', ''),
                                    "to_slug": target_slug,
                                    "relay_tag": f"[!{target_slug}]",
                                    "trigger_message_id": response_message_id,
                                }
                            )
                        except Exception:
                            pass

                        yield SSEEvent("handoff", {
                            "to_agent": target_agent['name'],
                            "slug": target_slug,
                            "message": f"Handing off to {target_agent['name']}..."
                        }).to_sse()
                        
                        # PHASE 9.5: Log handoff to debug logger
                        try:
                            debug_logger = get_debug_logger(str(self.relay_dir))
                            from_agent = loop.current_agent_name or "Unknown"
                            debug_logger.log_handoff(
                                from_agent=from_agent,
                                to_agent=target_agent['name'],
                                tag=target_slug,
                                message_id=response_message_id
                            )
                        except Exception:
                            pass  # Non-fatal
                        
                        # 5. Construct Relay Message (The "Summons")
                        # Load updated history (now includes the previous agent's handoff message)
                        new_history = self._load_chat_history(request.chat_file)
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 8.4.2: Content-Part Text Extraction (Turn 8 Fix)
                        # When content is a Content-Part array (list), we MUST extract
                        # only text parts. Using content[:100] on an array serializes
                        # tool IDs and thoughts, causing identity contamination.
                        # ════════════════════════════════════════════════════════════════
                        def _extract_text_from_content(content) -> str:
                            """Extract human-readable text from Content-Part arrays or strings.
                            BUG-8 EVOLUTION: Now includes tool_result summaries so the
                            receiving agent can see what succeeded and what failed."""
                            if isinstance(content, str):
                                return content[:300]
                            elif isinstance(content, list):
                                text_parts = []
                                tool_summaries = []
                                for part in content:
                                    if not isinstance(part, dict):
                                        continue
                                    ptype = part.get('type', '')
                                    if ptype == 'text':
                                        text = part.get('text', '')
                                        if text:
                                            text_parts.append(text[:150])
                                    elif ptype == 'tool_result':
                                        result = part.get('content', '')
                                        is_err = part.get('is_error', False)
                                        if isinstance(result, str) and result:
                                            prefix = '❌' if (is_err or 'Error' in result) else '✅'
                                            tool_summaries.append(f"{prefix} {result[:120]}")
                                combined = ' '.join(text_parts)
                                if tool_summaries:
                                    combined += (' | ' if combined else '') + ' | '.join(tool_summaries)
                                return combined[:500] if combined else "(tool actions)"
                            return str(content)[:300]
                        
                        # Build summary using text extraction (not raw content slicing)
                        history_summary = "\\n".join([
                            f"{msg.get('author', msg.get('role', 'unknown'))}: {_extract_text_from_content(msg.get('content', ''))}"
                            for msg in new_history[-5:]
                        ])
                        original_context = f"Original Request: {request.message}"
                        if _server_tool_status_report:
                            original_context += f"\n\n{_server_tool_status_report}"
                        
                        relay_message = self.agent_manager.build_relay_message(
                            target_agent_name=target_agent['name'],
                            history_summary=history_summary,
                            original_context=original_context,
                            provider=target_agent['provider'],
                            model_name=target_agent['model'],
                            target_slug=target_slug
                        )
                        
                        # Update Loop Context with this new "User Message"
                        loop._current_context["user_message"] = relay_message
                        
                        # ════════════════════════════════════════════════════════════════
                        # P1 FIX: MANIFEST-AWARE HANDOFF (Context Wheel Integration)
                        # Instead of empty history, pass condensed context with manifest.
                        # This ensures handoff agents have full summarized context knowledge.
                        # ════════════════════════════════════════════════════════════════
                        handoff_chat_history = []
                        handoff_checkpoint_mgr = None  # M2 Fix: Explicit sentinel
                        try:
                            # Initialize CheckpointManager for this chat
                            workspace_path = str(self.project_root)
                            agent_model = target_agent.get("model", "gpt-5.1")
                            handoff_checkpoint_mgr = CheckpointManager(
                                workspace_path, 
                                model=agent_model, 
                                chat_file=request.chat_file
                            )
                            
                            # Check if we have a manifest to inject
                            current_manifest = handoff_checkpoint_mgr.state.get("current_manifest")
                            # T1.5: Token-based windowing for handoff (replaces [-8:])
                            _target_limit = get_token_limit(agent_model)
                            _recent_budget = model_recent_budget(_target_limit)
                            if current_manifest:
                                print(f"🏛️ [T1.5] Injecting manifest into handoff context for {target_agent['name']}")
                                _manifest_tokens = estimate_tokens(current_manifest)
                                _handoff_recent, _handoff_tok = token_budget_slice(
                                    new_history, max_tokens=max(_recent_budget - _manifest_tokens, 400), min_messages=2
                                )
                                handoff_chat_history = handoff_checkpoint_mgr.build_condensed_context(
                                    manifest=current_manifest,
                                    recent_messages=_handoff_recent,
                                    breadcrumb=f"Checkpoint #{handoff_checkpoint_mgr.state.get('current_checkpoint', 0)}"
                                )
                                print(f"🏛️ [T1.5] Condensed context: {len(handoff_chat_history)} items (manifest + {len(_handoff_recent)} recent, {_handoff_tok:,} tokens)")
                            else:
                                # ════════════════════════════════════════════════════
                                # A5 FIX: ON-DEMAND SRE COMPACTION FOR ASYMMETRICAL HANDOFF
                                # When no manifest exists and context exceeds the target
                                # model's safe threshold, trigger a forced compaction to
                                # generate a manifest. Without this, 142K+ tokens would
                                # be silently dropped during cross-model handoffs.
                                # ════════════════════════════════════════════════════
                                _raw_tokens = sum(
                                    estimate_tokens(json.dumps(m, default=str))
                                    for m in new_history
                                )
                                _a5_threshold = _target_limit * 0.85
                                _needs_ondemand = _raw_tokens > _a5_threshold

                                if _needs_ondemand:
                                    print(f"🛡️ [A5] On-demand compaction needed: "
                                          f"{_raw_tokens:,} tokens > {int(_a5_threshold):,} "
                                          f"(85% of {_target_limit:,}) — no manifest exists")
                                    if sse_sender:
                                        try:
                                            sse_sender("progress", {
                                                "message": (
                                                    f"🛡️ Compacting context for handoff to "
                                                    f"{target_agent.get('name', agent_model)} "
                                                    f"({_target_limit:,} token limit)..."
                                                ),
                                                "phase": "handoff_compaction"
                                            })
                                        except Exception:
                                            pass
                                    try:
                                        _a5_orch = CheckpointOrchestrator(
                                            project_root=str(self.project_root),
                                            model=agent_model,
                                            chat_file=request.chat_file or "default.json",
                                        )
                                        _a5_result = await _a5_orch.check_and_act(
                                            messages=new_history,
                                            send_event=sse_sender,
                                            llm_callback=None,  # Skip flush (no callback during handoff)
                                            force=True,
                                            target_model=agent_model,
                                        )
                                        if _a5_result.compacted and _a5_result.messages:
                                            handoff_chat_history = _a5_result.messages
                                            print(f"🛡️ [A5] On-demand compaction complete: "
                                                  f"{len(handoff_chat_history)} messages, "
                                                  f"saved {_a5_result.tokens_saved:,} tokens")
                                            if sse_sender:
                                                try:
                                                    sse_sender("progress", {
                                                        "message": "✅ Context compacted for handoff",
                                                        "phase": "handoff_compaction_done"
                                                    })
                                                except Exception:
                                                    pass
                                        else:
                                            # Compaction produced no useful output — recent-only fallback
                                            handoff_chat_history, _handoff_tok = token_budget_slice(
                                                new_history, max_tokens=_recent_budget, min_messages=2
                                            )
                                            print(f"⚠️ [A5] Compaction produced no result — "
                                                  f"using {len(handoff_chat_history)} recent "
                                                  f"({_handoff_tok:,} tokens)")
                                    except Exception as _a5_err:
                                        # Graceful fallback: on-demand compaction failed
                                        print(f"⚠️ [A5] On-demand compaction failed: {_a5_err}")
                                        handoff_chat_history, _handoff_tok = token_budget_slice(
                                            new_history, max_tokens=_recent_budget, min_messages=2
                                        )
                                        print(f"⚠️ [A5] Falling back to {len(handoff_chat_history)} "
                                              f"recent messages ({_handoff_tok:,} tokens)")
                                else:
                                    # Context fits target — no compaction needed
                                    handoff_chat_history, _handoff_tok = token_budget_slice(
                                        new_history, max_tokens=_recent_budget, min_messages=2
                                    )
                                    print(f"🏛️ [T1.5] No manifest, using "
                                          f"{len(handoff_chat_history)} recent messages "
                                          f"({_handoff_tok:,} tokens)")
                        except Exception as checkpoint_err:
                            # Non-fatal: Fall back to token-based recent if checkpoint fails
                            print(f"⚠️ [T1.5] CheckpointManager failed (using recent history): {checkpoint_err}")
                            _fallback_budget = model_recent_budget(get_token_limit(target_agent.get("model", "gpt-5.1")))
                            handoff_chat_history, _ = token_budget_slice(
                                new_history, max_tokens=_fallback_budget, min_messages=2
                            )
                        
                        # ════════════════════════════════════════════════════════════
                        # T1.5 CDD-4: PRE-HANDOFF CONTEXT GATE (Invariant J)
                        # Guarantee handoff_chat_history fits the TARGET model.
                        # Catches cross-model overflow (1M Gemini → 128K GPT-4o).
                        # ════════════════════════════════════════════════════════════
                        try:
                            _gate_manifest = handoff_checkpoint_mgr.state.get("current_manifest") if handoff_checkpoint_mgr is not None else None
                            _gate_fits, handoff_chat_history, _gate_reason = ensure_context_fits_target(
                                messages=handoff_chat_history,
                                target_model=agent_model,
                                manifest=_gate_manifest,
                                project_root=str(self.project_root),
                            )
                            if not _gate_fits:
                                print(f"🛡️ [T1.5 Gate] {_gate_reason}")
                                if sse_sender:
                                    sse_sender("checkpoint_stage", {
                                        "stage": "handoff_gate",
                                        "message": f"Context compacted for {target_agent.get('name', agent_model)}",
                                    })
                            else:
                                print(f"✅ [T1.5 Gate] {_gate_reason}")
                        except Exception as _gate_err:
                            print(f"⚠️ [T1.5 Gate] Pre-handoff check failed (proceeding): {_gate_err}")

                        # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
                        new_llm_callback = await create_llm_callback(
                            agent_config=target_agent,
                            relay_dir=str(self.relay_dir),
                            project_root=str(self.project_root),
                            send_event=sse_sender,
                            chat_history=handoff_chat_history,  # T1.5: Gate-verified context
                            chat_file=request.chat_file or "default.json"
                        )
                        
                        # Propagate interaction_mode to handoff agent's bridge
                        # Without this, handoff agents default to 'code' and ignore chat mode restrictions
                        if hasattr(new_llm_callback, '_bridge'):
                            new_llm_callback._bridge._interaction_mode = request.interaction_mode
                            print(f"⚙️ [Routes] Handoff: interaction_mode='{request.interaction_mode}' propagated to {target_agent['name']}")
                        
                        # Apply Swap
                        loop.llm_callback = new_llm_callback
                        loop.current_agent_slug = target_slug  # Enable self-handoff detection
                        loop.current_agent_name = target_agent.get('name')  # PHASE 8.3: Track for handoff metadata
                        loop.current_agent_id = target_agent.get('id')      # PHASE 8.3: Track for handoff metadata
                        
                        # BUG 2 FIX: Persist new agent identity to session metadata IMMEDIATELY
                        if loop.current_agent_id:
                            self.session_manager.update_session_agent(session.session_id, loop.current_agent_id)
                            print(f"💾 [Routes] Persisted handoff agent '{loop.current_agent_id}' to session")
                            
                        # Note: original_user_request persists from initial loop creation
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 5.16: CLEAN ROOM PROTOCOL
                        # Complete buffer wipe before new agent starts
                        # Prevents ghost fragments from previous agent causing loops
                        # ════════════════════════════════════════════════════════════════
                        print(f"🧹 [CLEAN ROOM] Wiping all buffers before handoff to {target_agent['name']}")
                        
                        # ════════════════════════════════════════════════════════════════
                        # STOP PERSISTENCE FIX: Clear streaming accumulator for handoffs
                        # Prevents previous agent's content from polluting new agent's
                        # stopped response (e.g., Grok text appearing in Gemini's message)
                        # ════════════════════════════════════════════════════════════════
                        accumulated_content_parts.clear()  # Clear local accumulator
                        clear_streaming_accumulator(str(actual_session_id))  # Clear global snapshot
                        print(f"🧹 [CLEAN ROOM] Cleared streaming accumulator for handoff")
                        
                        # ═══════════════════════════════════════════════════════════════
                        # PHASE 2.7 DIAGNOSTIC - DISABLED FOR CLEAN LOGS (uncomment for debugging)
                        # ═══════════════════════════════════════════════════════════════
                        # print(f"═══════════════════════════════════════════════════════════════")
                        # print(f"🔍 [DIAGNOSTIC] PRE-WIPE BUFFER STATE")
                        # print(f"   Source Agent: {request.agent_config.get('name', 'Unknown') if request.agent_config else 'Unknown'}")
                        # print(f"   Target Agent: {target_agent['name']}")
                        # print(f"   Content Fragments: {len(loop._content_part_fragments)} parts")
                        # if loop._content_part_fragments:
                        #     for i, frag in enumerate(loop._content_part_fragments[-3:]):  # Last 3
                        #         frag_type = frag.get('type', '?')
                        #         frag_preview = ""
                        #         if frag_type == 'text':
                        #             frag_preview = frag.get('text', '')[:80]
                        #         elif frag_type == 'tool_use':
                        #             frag_preview = f"tool={frag.get('tool', '?')} id={frag.get('id', '?')}"
                        #         elif frag_type == 'tool_result':
                        #             frag_preview = f"result_id={frag.get('tool_use_id', '?')}"
                        #         print(f"      Fragment {len(loop._content_part_fragments) - 3 + i}: {frag_type} → {frag_preview[:60]}")
                        # print(f"   Answer Fragments: {len(loop._answer_fragments)} chars total")
                        # print(f"   Pending Response: {'Yes' if loop._pending_response else 'No'}")
                        # print(f"   Deferred Handoff Slug: {loop.deferred_handoff_slug}")
                        # print(f"═══════════════════════════════════════════════════════════════")
                        # ═══════════════════════════════════════════════════════════════
                        
                        # Core content buffers
                        loop._content_part_fragments = []
                        loop._answer_fragments = []
                        
                        # Handoff state 
                        loop.deferred_handoff_slug = None
                        loop._handoff_processed = False
                        loop.handoff_slug = None  # Clear the completed handoff
                        
                        # LLM response state
                        loop._pending_response = None
                        if hasattr(loop, "_clear_context_signals"):
                            loop._clear_context_signals()
                        loop._last_thinking_blocks = []
                        
                        # Tool tracking (Phase 5.14 semantic hashing)
                        loop._completed_operation_hashes = set()  # Allow new agent to do "same" operations
                        loop._completed_operations = {
                            'read_file': set(),
                            'write_file': set(),
                            'patch_file': set(),
                            'run_terminal': set(),
                            'search': set()
                        }
                        
                        # Loop detection (prevent false positives from previous agent)
                        loop._tool_call_history = {}
                        loop._global_tool_history = {}
                        loop._workflow_sequence = []
                        
                        # Tool execution tracking
                        loop._last_executed_tool_name = ""
                        loop._last_executed_tool_params = {}
                        
                        # PHASE 8.4.7 STEP 2.8: Clear turn context buffer for new agent
                        loop._turn_context_buffer = []
                        
                        # CRITICAL FIX: Reset thought counter to prevent inheritance
                        # BUG: Gemini's 13+ thoughts were counting against Claude!
                        loop._consecutive_thought_count = 0
                        
                        print(f"✅ [CLEAN ROOM] All buffers wiped. Agent '{target_agent['name']}' has clean slate.")
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 2.7: RESET FULL_RESPONSE TO PREVENT IDENTITY THEFT
                        # The local `full_response` variable may still hold the PREVIOUS
                        # agent's content. If the NEW agent crashes or never reaches COMPLETE,
                        # this stale data would be saved under the new agent's name.
                        # ════════════════════════════════════════════════════════════════
                        full_response = None
                        print(f"🔄 [CLEAN ROOM] Reset full_response to prevent identity contamination")
                        
                        # Update Agent ID in request for subsequent logging
                        request.agent_id = target_agent['id']
                        request.agent_config = target_agent
                        
                        # Reset Result to CONTINUE to trigger next tick with new agent
                        result = TickResult.CONTINUE
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 9.9.3: RESET TICK COUNTER ON HANDOFF
                        # Ticks should count PER AGENT, not across the entire relay chain.
                        # Without this, a 5-agent chain would exhaust the 50-tick limit
                        # even if each agent only used 10 ticks (reasonable).
                        # ════════════════════════════════════════════════════════════════
                        tick_count = 0
                        print(f"🔄 [Routes] Reset tick_count for new agent '{target_agent['name']}'")
                        
                        # Transition to THINKING for new agent
                        self.session_manager.transition_to(
                            actual_session_id,
                            AgentState.THINKING,
                            f"Relay Handoff: {target_agent['name']} summoned"
                        )
                        
                        # Define source agent name for previous_agent field
                        source_agent_name = request.agent_config.get('name', 'AI') if request.agent_config else 'AI'

                        # EMIT AGENT CHANGE EVENT: Tell frontend the agent has changed
                        yield SSEEvent("agent_change", {
                            "agent_id": target_agent['id'],
                            "agent_name": target_agent['name'],
                            "agent_slug": target_slug,
                            "previous_agent": source_agent_name if source_agent_name else "Unknown"
                        }).to_sse()

                # Get current session state
                session = self.session_manager.get_session(actual_session_id)
                
                # Emit status update
                yield SSEEvent("status", {
                    "state": session.current_state.value if session else "UNKNOWN",
                    "tick": tick_count,
                    "chain_depth": session.chain_depth if session else 0
                }).to_sse()
                
                # Check for pending tool that needs approval
                if session and session.pending_tool:
                    if session.current_state == AgentState.TOOL_APPROVAL:
                        yield SSEEvent("approval_required", {
                            "tool": session.pending_tool.tool,
                            "params": session.pending_tool.params,
                            "message": f"Tool '{session.pending_tool.tool}' requires approval",
                            "session_id": str(actual_session_id),
                            "agent_id": request.agent_id
                        }).to_sse()
                        
                        if request.auto_approve:
                            await loop.approve_tool()
                        else:
                            # ── APPROVAL WAIT: Keep SSE alive (Cascade-parity) ──
                            # Poll session state while emitting heartbeats.
                            # Frontend approve/reject API calls change session
                            # state; we detect the change and continue the loop.
                            # Capture pending tool ID before wait (handle_reject clears it)
                            _pending_tool_id = getattr(session.pending_tool, 'id', None) if session and session.pending_tool else None
                            _pending_tool_name = session.pending_tool.tool if session and session.pending_tool else "unknown"
                            _atimeout = 300  # 5 minutes max
                            _astart = time.time()
                            while time.time() - _astart < _atimeout:
                                await asyncio.sleep(0.5)
                                _now = time.time()
                                if _now - last_heartbeat >= heartbeat_interval:
                                    yield SSEEvent("heartbeat", {"status": "awaiting-approval"}).to_sse()
                                    last_heartbeat = _now
                                _poll = self.session_manager.get_session(actual_session_id)
                                if not _poll:
                                    result = TickResult.COMPLETE
                                    break
                                _ps = _poll.current_state
                                if _ps == AgentState.EXECUTING:
                                    print(f"✅ [Routes] Tool approved, continuing SSE stream")
                                    yield SSEEvent("status", {"state": "EXECUTING", "message": "Tool approved, executing..."}).to_sse()
                                    result = TickResult.CONTINUE
                                    break
                                elif _ps == AgentState.THINKING:
                                    print(f"🚫 [Routes] Tool rejected, continuing SSE stream")
                                    # Inject synthetic tool_result for the denied tool_use
                                    # so Ghost Hunter won't flag it as unpaired (prevents
                                    # duplicate response text from false-positive retries).
                                    if _pending_tool_id and hasattr(loop, '_content_part_fragments'):
                                        loop._content_part_fragments.append({
                                            "type": "tool_result",
                                            "tool_use_id": _pending_tool_id,
                                            "content": f"Error: User rejected this tool call.",
                                            "is_error": True,
                                            "artifacts": []
                                        })
                                        print(f"📦 [Routes] Injected rejection tool_result for {_pending_tool_name} (id={_pending_tool_id})")
                                    yield SSEEvent("status", {"state": "THINKING", "message": "Tool rejected, continuing..."}).to_sse()
                                    result = TickResult.CONTINUE
                                    break
                                elif _ps in (AgentState.IDLE, AgentState.ERROR):
                                    result = TickResult.COMPLETE
                                    break
                            else:
                                print(f"⏰ [Routes] Approval timeout after {_atimeout}s")
                                result = TickResult.COMPLETE
                            if result != TickResult.CONTINUE:
                                break
                
                # Execute next tick (may call LLM again)
                tick_task = asyncio.create_task(loop.tick())
                
                # Drain queue while tick runs (for streaming subsequent LLM calls)
                while not tick_task.done():
                    try:
                        event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                        yield event
                    except asyncio.TimeoutError:
                        # Allow other tasks to run even when no new SSE event
                        # is immediately available.
                        await asyncio.sleep(0.01)
                        
                        # PHASE 5.17: Emit heartbeat during tick processing
                        current_tick_time = time.time()
                        if current_tick_time - last_heartbeat >= heartbeat_interval:
                            yield SSEEvent("heartbeat", {"status": "keep-alive"}).to_sse()
                            last_heartbeat = current_tick_time
                        continue
                
                # Drain remaining events
                while not stream_queue.empty():
                    try:
                        event = stream_queue.get_nowait()
                        yield event
                    except asyncio.QueueEmpty:
                        break
                
                result = tick_task.result()

                # CRITICAL: If this tick transitioned into TOOL_APPROVAL, emit approval_required
                # The check at the top of the loop only sees the *pre-tick* state.
                session_after_tick = self.session_manager.get_session(actual_session_id)
                if session_after_tick and session_after_tick.pending_tool and session_after_tick.current_state == AgentState.TOOL_APPROVAL:
                    yield SSEEvent("approval_required", {
                        "tool": session_after_tick.pending_tool.tool,
                        "params": session_after_tick.pending_tool.params,
                        "message": f"Tool '{session_after_tick.pending_tool.tool}' requires approval",
                        "session_id": str(actual_session_id),
                        "agent_id": request.agent_id
                    }).to_sse()
                    if request.auto_approve:
                        result = await loop.approve_tool()
                    else:
                        # ── APPROVAL WAIT: Keep SSE alive (Cascade-parity) ──
                        # Capture pending tool ID before wait (handle_reject clears it)
                        _pending_tool_id2 = getattr(session_after_tick.pending_tool, 'id', None) if session_after_tick and session_after_tick.pending_tool else None
                        _pending_tool_name2 = session_after_tick.pending_tool.tool if session_after_tick and session_after_tick.pending_tool else "unknown"
                        _atimeout2 = 300
                        _astart2 = time.time()
                        while time.time() - _astart2 < _atimeout2:
                            await asyncio.sleep(0.5)
                            _now2 = time.time()
                            if _now2 - last_heartbeat >= heartbeat_interval:
                                yield SSEEvent("heartbeat", {"status": "awaiting-approval"}).to_sse()
                                last_heartbeat = _now2
                            _poll2 = self.session_manager.get_session(actual_session_id)
                            if not _poll2:
                                result = TickResult.COMPLETE
                                break
                            _ps2 = _poll2.current_state
                            if _ps2 == AgentState.EXECUTING:
                                print(f"✅ [Routes] Tool approved (post-tick), continuing SSE stream")
                                yield SSEEvent("status", {"state": "EXECUTING", "message": "Tool approved, executing..."}).to_sse()
                                result = TickResult.CONTINUE
                                break
                            elif _ps2 == AgentState.THINKING:
                                print(f"🚫 [Routes] Tool rejected (post-tick), continuing SSE stream")
                                # Inject synthetic tool_result for the denied tool_use
                                # so Ghost Hunter won't flag it as unpaired (prevents
                                # duplicate response text from false-positive retries).
                                if _pending_tool_id2 and hasattr(loop, '_content_part_fragments'):
                                    loop._content_part_fragments.append({
                                        "type": "tool_result",
                                        "tool_use_id": _pending_tool_id2,
                                        "content": f"Error: User rejected this tool call.",
                                        "is_error": True,
                                        "artifacts": []
                                    })
                                    print(f"📦 [Routes] Injected rejection tool_result for {_pending_tool_name2} (id={_pending_tool_id2})")
                                yield SSEEvent("status", {"state": "THINKING", "message": "Tool rejected, continuing..."}).to_sse()
                                result = TickResult.CONTINUE
                                break
                            elif _ps2 in (AgentState.IDLE, AgentState.ERROR):
                                result = TickResult.COMPLETE
                                break
                        else:
                            print(f"⏰ [Routes] Approval timeout (post-tick) after {_atimeout2}s")
                            result = TickResult.COMPLETE
                        if result != TickResult.CONTINUE:
                            break
                    continue
                
                # Stream any tool output
                # Stream any tool output
                # PHASE 5.0.4 FIX: Removed redundant tool_result emission.
                # AgentLoop now emits this event with proper tool name via send_event.
                # if session and session.last_tool_result: ...
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 9.9.3: GRACEFUL MAX-TICK EXIT
            # If we exited the loop due to max_ticks, inject a meaningful
            # error message instead of letting RC-2 SYNTHESIS create a cryptic log.
            # ════════════════════════════════════════════════════════════════
            if tick_count >= max_ticks:
                print(f"⚠️ [Routes] Agent exhausted max_ticks ({max_ticks}) - injecting graceful exit message")
                current_agent_name = loop.current_agent_name or (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')
                
                # ✅ FIX: PRESERVE accumulated work, don't discard it!
                # Get any work that was already accumulated in the session
                session_before_limit = self.session_manager.get_session(actual_session_id)
                accumulated_work = []
                if session_before_limit and session_before_limit.last_response:
                    if isinstance(session_before_limit.last_response, list):
                        accumulated_work = session_before_limit.last_response.copy()
                    elif isinstance(session_before_limit.last_response, str) and session_before_limit.last_response.strip():
                        accumulated_work = [{"type": "text", "text": session_before_limit.last_response}]

                # If session.last_response isn't populated yet (common with very low max_ticks),
                # fall back to the live loop buffers (same strategy used for TOOL_APPROVAL partial saves).
                if not accumulated_work:
                    try:
                        if loop and hasattr(loop, 'content_parts') and loop.content_parts:
                            accumulated_work.extend(loop.content_parts)
                            print(f"📝 [Routes] Max-ticks preservation: captured {len(loop.content_parts)} loop content parts")

                        if loop and hasattr(loop, '_answer_fragments') and loop._answer_fragments:
                            combined_text = "".join(loop._answer_fragments).strip()
                            if combined_text:
                                accumulated_work.append({"type": "text", "text": combined_text})
                                print(f"📝 [Routes] Max-ticks preservation: captured {len(loop._answer_fragments)} answer fragments")

                        if (not accumulated_work) and loop and hasattr(loop, '_turn_context_buffer') and loop._turn_context_buffer:
                            accumulated_work.extend(loop._turn_context_buffer)
                            print(f"📝 [Routes] Max-ticks preservation: captured {len(loop._turn_context_buffer)} turn buffer items")
                    except Exception as e:
                        print(f"⚠️ [Routes] Max-ticks preservation failed: {e}")
                
                # Append the safety limit message to any existing work
                safety_message = {
                    "type": "text",
                    "text": f"⚠️ **Safety Limit Reached**\n\nI ({current_agent_name}) used {max_ticks} iterations without completing the task. This usually means:\n- The task is very complex and needs to be broken into smaller steps\n- I may be stuck in a retry loop\n\nPlease review the work done so far and provide guidance on how to proceed."
                }
                
                if accumulated_work:
                    accumulated_work.append(safety_message)
                    full_response = accumulated_work
                    print(f"📝 [Routes] Preserved {len(accumulated_work)-1} content items + safety message")
                else:
                    full_response = [safety_message]
                    print(f"⚠️ [Routes] No accumulated work found - only safety message")
                
                yield SSEEvent("warning", {
                    "type": "max_ticks_reached",
                    "ticks": tick_count,
                    "agent": current_agent_name,
                    "message": f"Agent used all {max_ticks} iterations"
                }).to_sse()
            
            # Get final session state
            session = self.session_manager.get_session(actual_session_id)
            
            # Get full response from session (already streamed in real-time above)
            # Prefer last_response when present; otherwise fall back to the
            # last_tool_result output so that pure tool runs (e.g. terminal
            # commands) still produce a canonical chat message.
            if session:
                # PHASE 2.5: Fix - Properly handle structured content (list) vs text (str)
                # IMPORTANT: If full_response already has content (e.g. max-tick safety append),
                # do not overwrite it from session.last_response.
                if (not full_response) and session.last_response:
                    # Check if it's a non-empty list or a non-empty string
                    if isinstance(session.last_response, list):
                        if len(session.last_response) > 0:
                            full_response = session.last_response
                    elif isinstance(session.last_response, str):
                        if session.last_response.strip():
                            full_response = session.last_response

                # Fallback: if the session did not populate last_response (common around approvals
                # or tool-only turns), hydrate from the live loop buffers so we don't lose
                # tool_use/tool_result parts (critical for frontend widgets).
                if not full_response:
                    try:
                        if loop and hasattr(loop, 'content_parts') and loop.content_parts:
                            full_response = list(loop.content_parts)
                            print(f"📦 [Routes] Hydrated full_response from loop.content_parts ({len(loop.content_parts)} parts)")

                        if (not full_response) and loop and hasattr(loop, '_answer_fragments') and loop._answer_fragments:
                            combined_text = "".join(loop._answer_fragments).strip()
                            if combined_text:
                                full_response = [{"type": "text", "text": combined_text}]
                                print(f"📦 [Routes] Hydrated full_response from loop._answer_fragments ({len(loop._answer_fragments)} fragments)")

                        if (not full_response) and loop and hasattr(loop, '_turn_context_buffer') and loop._turn_context_buffer:
                            full_response = self._normalize_turn_buffer_to_content_parts(loop._turn_context_buffer)
                            print(f"📦 [Routes] Hydrated full_response from loop._turn_context_buffer ({len(loop._turn_context_buffer)} items, normalized to content-parts)")
                    except Exception as e:
                        print(f"⚠️ [Routes] Failed hydrating from loop buffers: {e}")
                
                # ═══════════════════════════════════════════════════════════
                # RC-2: DYNAMIC SYNTHESIS - ActionNarrator for Silent Turns
                # If full_response is empty, we synthesize a descriptive log.
                # Uses system_log type for distinct frontend styling.
                # ═══════════════════════════════════════════════════════════
                if not full_response:
                    print(f"🔴 [RC-2 SYNTHESIS] Empty response buffer detected! Generating descriptive log.")
                    
                    # Get agent name for narrative
                    agent_name = "Unknown Agent"
                    if session and hasattr(session, 'agent_id'):
                        agent_manager = get_agent_manager()
                        agent = agent_manager.get_agent(session.agent_id)
                        if agent:
                            agent_name = agent.get('name', session.agent_id)
                    
                    # Try to get tool results from session for narrative synthesis
                    tool_results = []
                    if session and hasattr(session, 'last_tool_result') and session.last_tool_result:
                        result = session.last_tool_result
                        
                        # FIX BUG-001 (Part 2): Ensure result is a dict before using .get()
                        if hasattr(result, 'model_dump'):
                            result = result.model_dump()
                        elif hasattr(result, 'dict'):
                            result = result.dict()
                            
                        tool_results.append({
                            'tool': result.get('tool', result.get('name', 'unknown')),
                            'path': result.get('path', result.get('file', '')),
                            'success': result.get('success', True),
                            'bytes': len(str(result.get('content', '')))
                        })
                    
                    # Generate narrative using ActionNarrator
                    narrative = ActionNarrator.synthesize(agent_name, tool_results)
                    
                    # Inject as system_log type for distinct frontend styling
                    full_response = [{
                        "type": "system_log",
                        "text": narrative
                    }]
                    print(f"📝 [RC-2 SYNTHESIS] Generated: {narrative}")
                
                if not full_response:
                     print(f"❌ [Routes PERSIST] full_response IS EMPTY! session.last_response type={type(session.last_response)}")
            
            # If we're awaiting approval, we MUST save the partial response (thoughts + tool call)
            # otherwise a subsequent crash/reload loses the context of WHY we are asking for approval.
            if session and session.current_state == AgentState.TOOL_APPROVAL and session.pending_tool:
                
                # ✅ FIX: Consolidate from LOOP's accumulators, not self
                # The loop object has: content_parts, _answer_fragments, _turn_context_buffer
                if not full_response:
                    content_parts = []
                    
                    # Add collected content from loop (Phase 1.7 content parts)
                    if loop and hasattr(loop, 'content_parts') and loop.content_parts:
                        content_parts.extend(loop.content_parts)
                        print(f"📦 [Routes PARTIAL] Found {len(loop.content_parts)} content parts from loop")
                    
                    # Add answer fragments as text if any
                    if loop and hasattr(loop, '_answer_fragments') and loop._answer_fragments:
                        combined_text = "".join(loop._answer_fragments).strip()
                        if combined_text:
                            content_parts.append({"type": "text", "text": combined_text})
                            print(f"📦 [Routes PARTIAL] Found {len(loop._answer_fragments)} answer fragments")
                    
                    # Fallback: check turn context buffer (normalize to content-part format)
                    if not content_parts and loop and hasattr(loop, '_turn_context_buffer') and loop._turn_context_buffer:
                        content_parts.extend(self._normalize_turn_buffer_to_content_parts(loop._turn_context_buffer))
                        print(f"📦 [Routes PARTIAL] Found {len(loop._turn_context_buffer)} items in turn context buffer (normalized to content-parts)")
                    
                    if content_parts:
                        full_response = content_parts
                        print(f"📦 [Routes PARTIAL] Total content parts for save: {len(content_parts)}")
                
                # CRITICAL: Append pending tool_use to full_response regardless of
                # whether full_response came from the normal hydration path (lines
                # 1700-1717) or the PARTIAL consolidation above.  Without this, the
                # chat JSON has no tool_use part, so handle_reject's persistence
                # loop silently fails to attach the rejection tool_result.
                if session.pending_tool:
                    if not isinstance(full_response, list):
                        full_response = [full_response] if full_response else []
                    # Deduplicate: only append if no matching tool_use already present
                    has_tool_use = any(
                        isinstance(p, dict) and p.get('type') == 'tool_use'
                        and p.get('id') == session.pending_tool.id
                        for p in full_response
                    )
                    if not has_tool_use:
                        full_response.append({
                            "type": "tool_use",
                            "id": session.pending_tool.id,
                            "name": session.pending_tool.tool,
                            "input": session.pending_tool.params
                        })
                        print(f"📦 [Routes PARTIAL] Appended tool_use for '{session.pending_tool.tool}' (id={session.pending_tool.id})")

                print(f"💾 [Routes PERSIST] Saving PARTIAL response before approval. Type: {type(full_response)}")
                if request.chat_file:
                    # PHASE 9.6: Use current agent identity, not stale request
                    approval_agent_id = loop.current_agent_id if (loop and loop.current_agent_id) else (request.agent_id or 'unknown')
                    approval_agent_name = loop.current_agent_name if (loop and loop.current_agent_name) else (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')
                    message_id_override = None
                    try:
                        meta = getattr(session, 'metadata', None) or {}
                        message_id_override = meta.get('turn_message_id')
                    except Exception:
                        message_id_override = None
                    self._save_ai_response_to_chat(
                        chat_file=request.chat_file,
                        response=full_response,
                        agent_id=approval_agent_id,
                        agent_name=approval_agent_name,
                        message_id=message_id_override
                    )

                yield SSEEvent("status", {
                    "state": session.current_state.value,
                    "message": "Awaiting user approval"
                }).to_sse()
                return

            # ════════════════════════════════════════════════════════════════
            # PHASE 03.01.D: CANONICALIZE TOOL EVENTS BEFORE GHOST HUNTER
            # ════════════════════════════════════════════════════════════════
            # Prune orphan/duplicate tool_use blocks before Ghost Hunter sees them.
            # This prevents Ghost Hunter from chasing persistence artifacts.
            if isinstance(full_response, list):
                session_state = session.current_state.value if session else ""
                pending_tool_id = session.pending_tool.id if (session and session.pending_tool) else None
                full_response = self._canonicalize_tool_events(
                    full_response, 
                    session_state=session_state,
                    pending_tool_id=pending_tool_id
                )
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 5.12: GHOST HUNTER - TOOL EXECUTION GATING
            # ════════════════════════════════════════════════════════════════
            # Check for "ghost tools" - tool_use parts with no matching tool_result
            # This prevents premature finalization when Gemini sends text+tool together
            # Uses a while loop to recursively hunt until all ghosts are executed
            #
            # PHASE 8.2 FIX: HANDOFF BYPASS
            # Skip Ghost Hunter entirely when handoff was triggered. After handoff,
            # state transitions to IDLE; forcing a tick would cause "Invalid transition".
            # Ghost tools in handoff scenarios are irrelevant - the next agent handles them.
            
            ghost_hunt_iterations = 0
            max_ghost_hunts = 10  # Safety limit
            
            # Skip Ghost Hunter if handoff was triggered
            if result == TickResult.HANDOFF:
                print(f"🔄 [GHOST HUNTER] Skipping - handoff in progress (state={session.current_state.value if session else 'UNKNOWN'})")
            else:
                # Phase 9.4.8: Ghost Hunter - Check for missed tool calls
                # In streaming mode, sometimes tools are extracted but the tick doesn't fire
                # This loop ensures we don't leave tools in limbo
                ghost_hunt_iterations = 0
                max_ghost_hunts = 3
                handled_ghost_tool_ids = set()
                
                while ghost_hunt_iterations < max_ghost_hunts:
                    ghost_hunt_iterations += 1
                    
                    # REFRESH SESSION: Crucial to see state changes from previous ticks
                    session = self.session_manager.get_session(actual_session_id)
                    if not session:
                        break

                    ghost_tool_detected = False
                    
                    # Check for orphaned tool_use parts in full_response
                    if isinstance(full_response, list):
                        tool_use_ids = set()
                        tool_result_ids = set()
                        
                        for part in full_response:
                            if isinstance(part, dict):
                                if part.get('type') == 'tool_use':
                                    tool_use_ids.add(part.get('id'))
                                elif part.get('type') == 'tool_result':
                                    tool_result_ids.add(part.get('tool_use_id'))
                        
                        # Ghost tools = tool_use without matching tool_result
                        # AND not already handled in this loop
                        ghost_tools = (tool_use_ids - tool_result_ids) - handled_ghost_tool_ids
                        
                        if ghost_tools:
                            ghost_tool_detected = True
                            print(f"👻 [GHOST HUNTER] Iter {ghost_hunt_iterations}: Detected {len(ghost_tools)} ghost tool(s): {ghost_tools}")

                    # PHASE 03.01.D: Restrict Ghost Hunter revival from IDLE (strong form)
                    # If we're IDLE and there is no real pending_tool, do NOT hydrate one
                    # from orphan tool_use parts. Those are persistence/streaming artifacts.
                    if session.current_state == AgentState.IDLE and self.feature_flags.get("p3_01_ghost_hunter_no_revive_after_idle"):
                        if ghost_tools and not session.pending_tool:
                            print(f"🛑 [GHOST HUNTER] Skipping IDLE orphan hydration - no pending_tool (ghost_tools={len(ghost_tools)})")
                            break
                    
                    # Also check session.pending_tool - if a tool is pending, it hasn't executed yet
                    if session.pending_tool:
                        ghost_tool_detected = True
                        print(f"👻 [GHOST HUNTER] Iter {ghost_hunt_iterations}: Session has pending tool: {session.pending_tool.tool}")
                    
                    # If no ghost tools, we're done hunting
                    if not ghost_tool_detected:
                        if ghost_hunt_iterations > 1:
                            print(f"✅ [GHOST HUNTER] All ghost tools executed after {ghost_hunt_iterations - 1} hunt(s)")
                        break
                    
                    print(f"🔄 [GHOST HUNTER] Forcing tick to execute ghost tools...")

                    # HYDRATION: If we have ghost tools but NO pending_tool, we MUST hydrate it
                    if ghost_tools and not session.pending_tool:
                         # Find the tool definition
                        ghost_tool_def = None
                        if isinstance(full_response, list):
                            for part in full_response:
                                if part.get('type') == 'tool_use' and part.get('id') in ghost_tools:
                                    ghost_tool_def = part
                                    break
                        
                        if ghost_tool_def:
                            from server.core.state_schema import ToolCall
                            tool_call = ToolCall(
                                tool=ghost_tool_def.get('name', ghost_tool_def.get('tool')),
                                params=ghost_tool_def.get('parameters', ghost_tool_def.get('params', {})),
                                id=ghost_tool_def.get('id')
                            )
                            print(f"👻 [GHOST HUNTER] Hydrating pending tool: {tool_call.tool}")
                            self.session_manager.set_pending_tool(actual_session_id, tool_call)
                            # Mark as handled
                            handled_ghost_tool_ids.add(tool_call.id)
                            # Refresh session again to get the pending_tool set
                            session = self.session_manager.get_session(actual_session_id)
                        else:
                            print(f"⚠️ [GHOST HUNTER] Failed to find definition for ghost tool IDs: {ghost_tools} - Aborting hunt")
                            break
                    
                    elif session.pending_tool:
                        # If tool was already pending, mark it as handled to avoid loops (though pending_tool should clear on success)
                        if session.pending_tool.id:
                            handled_ghost_tool_ids.add(session.pending_tool.id)

                    # TRANSITION LOGIC
                    if session.current_state == AgentState.IDLE:
                        # PHASE 03.01.D: Restrict Ghost Hunter revival from IDLE
                        # Only revive if there's a REAL pending_tool (server scheduled it)
                        # Don't revive just because full_response has orphan tool_use parts
                        if self.feature_flags.get("p3_01_ghost_hunter_no_revive_after_idle"):
                            if not session.pending_tool:
                                print(f"🛑 [GHOST HUNTER] Skipping IDLE revival - no pending_tool (orphan tool_use in response)")
                                break
                        
                        # PHASE 9.9 FIX: GHOST HUNTER REVIVAL
                        print(f"👻 [GHOST HUNTER] Reviving session from IDLE to process ghost tools...")
                        self.session_manager.transition_to(
                            actual_session_id,
                            AgentState.THINKING,
                            "Ghost Hunter: Reviving for pending tools"
                        )
                        self.session_manager.transition_to(
                            actual_session_id,
                            AgentState.EXECUTING,
                            "Ghost Hunter: Forcing tool execution"
                        )

                    elif session.current_state == AgentState.OBSERVING:
                        # Valid transition: OBSERVING -> EXECUTING (processing next tool)
                         print(f"👻 [GHOST HUNTER] Promoting OBSERVING -> EXECUTING for next tool...")
                         self.session_manager.transition_to(
                                actual_session_id,
                                AgentState.EXECUTING,
                                "Ghost Hunter: Forcing next tool execution"
                            )

                    elif session.can_transition_to(AgentState.EXECUTING):
                         # Generic valid transition
                        self.session_manager.transition_to(
                            actual_session_id,
                            AgentState.EXECUTING,
                            "Ghost Hunter: Forcing tool execution"
                        )
                    else:
                        # Invalid transition (e.g. ERROR -> EXECUTING)
                        print(f"⚠️ [GHOST HUNTER] Invalid transition from {session.current_state.value} to EXECUTING - skipping")
                        break
                    
                    # FORCE TICK
                    try:
                        # FIX: Refresh session to get latest state (EXECUTING)
                        session = self.session_manager.get_session(actual_session_id)
                        
                        # FIX: Pass the SESSION OBJECT, not the ID
                        # PHASE 9.9.3: Ghost Streaming - Run as task to drain events (e.g. tool_start) immediately
                        # This prevents "Released in-flight lock" timeouts on frontend
                        ghost_exec_task = asyncio.create_task(loop._tick_executing(session))
                        
                        while not ghost_exec_task.done():
                            try:
                                event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                                yield event
                            except asyncio.TimeoutError:
                                # Keep connection alive
                                pass
                        
                        # Drain remaining events
                        while not stream_queue.empty():
                            try:
                                yield stream_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                break

                        tick_result = ghost_exec_task.result()
                        print(f"👻 [GHOST HUNTER] Post-execution tick result: {tick_result}")
                        if tick_result == list: 
                             pass
                    except Exception as e:
                         print(f"❌ [GHOST HUNTER] Crash during forced tick: {e}")
                         import traceback
                         traceback.print_exc()
                         break
                    # Execute tick to process the pending tool
                    tick_task = asyncio.create_task(loop.tick())
                    while not tick_task.done():
                        try:
                            event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                            yield event
                        except asyncio.TimeoutError:
                            await asyncio.sleep(0.01)
                    
                    # Drain any remaining events
                    while not stream_queue.empty():
                        try:
                            event = stream_queue.get_nowait()
                            yield event
                        except asyncio.QueueEmpty:
                            break
                    
                    ghost_result = tick_task.result()
                    print(f"👻 [GHOST HUNTER] Post-execution tick result: {ghost_result}")
                    
                    # Refresh session and full_response after ghost tool execution
                    session = self.session_manager.get_session(actual_session_id)
                    if session and session.last_response:
                        if isinstance(session.last_response, list) and len(session.last_response) > 0:
                            full_response = session.last_response
                        elif isinstance(session.last_response, str) and session.last_response.strip():
                            full_response = session.last_response
                    
                    # Loop will continue to check for more ghost tools
            
            # ════════════════════════════════════════════════════════════════
            # END GHOST HUNTER
            # ════════════════════════════════════════════════════════════════

            # ════════════════════════════════════════════════════════════════
            # PHASE 29.1: AUTO-ACCEPT ON NORMAL TURN COMPLETION
            # Fires when EITHER:
            #   (a) Auto-Pilot is ON (request.auto_approve), OR
            #   (b) This session had at least one handoff (_p29_had_handoff)
            #       — the final agent in a chain must also auto-accept for
            #       consistency; intermediate handoffs already auto-accepted.
            # Invariant C: Never fires on stop/abort.
            # Skipped if relay guard already saved (that path has its own logic).
            # ════════════════════════════════════════════════════════════════
            _p29_autopilot_flushed = False
            if (request.auto_approve or _p29_had_handoff) and not _relay_guard_saved:
                _p29_stop_check = False
                try:
                    _p29_s = self.session_manager.get_session(actual_session_id)
                    _p29_m = getattr(_p29_s, 'metadata', None) or {}
                    _p29_stop_check = (_p29_m.get('stop_persisted') is True) or (_p29_m.get('stop_requested') is True)
                except Exception:
                    _p29_stop_check = False

                if not _p29_stop_check:
                    try:
                        _p29_ap_staging = get_staging_area(
                            session_id=str(actual_session_id),
                            project_root=self.project_root,
                            checkpoint_manager=_p29_get_ckpt_mgr(str(self.project_root)),
                            session_memory=self.session_memory,
                        )
                        _p29_ap_pending = _p29_ap_staging.get_pending_count()
                        if _p29_ap_pending > 0:
                            _ap_accepted, _ap_undo_map, _ap_undo_map_by_call_id, _ap_accepted_records, _ap_errors = _p29_ap_staging.accept_all_with_metadata()
                            _ap_accepted_files = []
                            _ap_seen_files = set()
                            for _ap_rec in _ap_accepted_records:
                                _ap_fp = _ap_rec.get("filepath")
                                if _ap_fp and _ap_fp not in _ap_seen_files:
                                    _ap_seen_files.add(_ap_fp)
                                    _ap_accepted_files.append(_ap_fp)
                            _p29_autopilot_flushed = _ap_accepted > 0
                            _p29_reason = "handoff_chain_completion" if (_p29_had_handoff and not request.auto_approve) else "auto_pilot"
                            print(f"📋 [Phase 29.1] Auto-accept ({_p29_reason}): {_ap_accepted}/{_p29_ap_pending} files"
                                  f" ({len(_ap_errors)} errors)")
                            yield SSEEvent("staging_flush", {
                                "reason": _p29_reason,
                                "accepted_count": _ap_accepted,
                                "accepted_files": _ap_accepted_files,
                                "accepted_records": _ap_accepted_records,
                                "undo_map": _ap_undo_map,
                                "undo_map_by_call_id": _ap_undo_map_by_call_id,
                                "error_count": len(_ap_errors),
                                "errors": _ap_errors,
                                "from_agent": loop.current_agent_name if loop else "AI",
                            }).to_sse()
                            if _ap_errors:
                                print(f"⚠️ [Phase 29.1] Auto-pilot auto-accept errors: {_ap_errors}")
                    except Exception as _p29_ap_err:
                        print(f"⚠️ [Phase 29.1] Auto-pilot auto-accept failed (non-fatal): {_p29_ap_err}")

            # CRITICAL: Save AI response BEFORE emitting done event
            # The frontend fetches /api/history immediately on done, so the save must complete first
            save_id, save_content = None, None  # Phase 29: Initialize before conditional blocks
            if _relay_guard_saved and full_response:
                save_content = full_response  # Relay guard already persisted; wire content to done event
            print(f"🔍 [Routes DEBUG] full_response length: {len(full_response) if full_response else 0}")
            print(f"🔍 [Routes DEBUG] session.last_response: {session.last_response[:50] if session and session.last_response else 'EMPTY'}")
            if full_response and request.chat_file:
                skip_save = False
                try:
                    # PHASE 39: Re-read session to get latest metadata (handle_stop may have updated)
                    session = self.session_manager.get_session(actual_session_id) or session
                    meta = getattr(session, 'metadata', None) or {}
                    # Skip if stop already persisted OR if stop was requested (let handle_stop persist instead)
                    skip_save = (meta.get('stop_persisted') is True) or (meta.get('stop_requested') is True)
                except Exception:
                    skip_save = False

                if skip_save:
                    print(f"⚠️ [Routes] Skipping normal save (stop_requested/persisted) for chat_file={request.chat_file}")
                    save_id, save_content = None, None
                    full_response = ""

            if full_response and request.chat_file and not _relay_guard_saved:
                # PHASE 9.6: IDENTITY THEFT FIX
                # Use the CURRENT executing agent's identity from the loop, not the stale request
                # This ensures each agent in a relay chain gets proper attribution
                actual_agent_id = loop.current_agent_id if (loop and loop.current_agent_id) else (request.agent_id or 'unknown')
                actual_agent_name = loop.current_agent_name if (loop and loop.current_agent_name) else (request.agent_config.get('name', 'AI') if request.agent_config else 'AI')
                print(f"🔍 [Routes DEBUG] Saving to chat_file={request.chat_file}, agent={actual_agent_name}")
                
                # PHASE 03.01.C: Validate tool events before persistence
                if isinstance(full_response, list):
                    self._validate_tool_events(full_response, str(actual_session_id), request.chat_file)
                
                message_id_override = None
                try:
                    meta = getattr(session, 'metadata', None) or {}
                    message_id_override = meta.get('turn_message_id')
                except Exception:
                    message_id_override = None

                save_id, save_content = self._save_ai_response_to_chat(
                    chat_file=request.chat_file,
                    response=full_response,
                    agent_id=actual_agent_id,
                    agent_name=actual_agent_name,
                    message_id=message_id_override,
                )

                # PROMPT 3: Persist relay-blocked events for UI transparency.
                # If relay is disabled and the model emitted handoff tags, we record them
                # as UI-only system events (do not inject into LLM prompt history).
                try:
                    ignored = getattr(loop, '_ignored_handoff_tags', None) or []
                    if save_id and not request.relay_enabled and ignored:
                        for slug in ignored:
                            if not slug:
                                continue
                            self._append_system_event_to_chat(
                                chat_file=request.chat_file,
                                event_type="relay",
                                payload={
                                    "relay_action": "blocked",
                                    "from_agent": actual_agent_name,
                                    "from_agent_id": actual_agent_id,
                                    "to_slug": slug,
                                    "relay_tag": f"[!{slug}]",
                                    "reason": "relay_disabled",
                                    "trigger_message_id": save_id,
                                }
                            )
                except Exception:
                    pass
                
                # Phase Ghost-2: Log AI Response to Hippocampus
                if save_id and self.memory_store:
                    try:
                        # Extract text content
                        text_content = ""
                        if isinstance(full_response, str):
                            text_content = full_response
                        elif isinstance(full_response, list):
                            text_content = " ".join([p.get('text', '') for p in full_response if p.get('type')=='text'])
                        
                        file_paths = []
                        if loop and hasattr(loop, '_code_tracker') and loop._code_tracker:
                            file_paths = list(loop._code_tracker.edited_files | loop._code_tracker.viewed_files)
                            
                        self.memory_store.log_message(
                            session_id=str(actual_session_id),
                            role="assistant",
                            content=text_content,
                            agent_name=actual_agent_name,
                            file_paths=file_paths
                        )
                    except Exception as e:
                        print(f"⚠️ [Ghost] Failed to log AI response: {e}")
            else:
                print(f"⚠️ [Routes DEBUG] NOT saving: full_response empty={not full_response}, chat_file={request.chat_file}")
                save_id, save_content = None, None
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 9.4.2: VFS CACHE DEHYDRATION
            # Persist VFS Shadow Cache state to session for next request
            # ════════════════════════════════════════════════════════════════
            if loop and hasattr(loop, '_code_tracker'):
                try:
                    session.code_tracker_state = loop._code_tracker.to_dict()
                    session.vfs_cache_state = loop._code_tracker.get_vfs_cache_state()
                    self.session_manager.save_session(session)
                    cache_count = len(session.vfs_cache_state) if session.vfs_cache_state else 0
                    print(f"💾 [VFS] Dehydrated {cache_count} cached files to session state")
                except Exception as e:
                    print(f"⚠️ [VFS] Failed to dehydrate cache state: {e}")
            
            # Emit completion (after save so frontend history fetch gets the AI response)
            
            # STOP PERSISTENCE FIX: Clean up streaming accumulator on normal completion
            # This prevents memory leaks and ensures stale data doesn't persist
            try:
                clear_streaming_accumulator(str(actual_session_id))
            except Exception:
                pass
            
            duration_ms = int((time.time() - start_time) * 1000)
            yield SSEEvent("done", {
                "full_response": full_response,
                "full_content": save_content,
                "duration_ms": duration_ms,
                "ticks": tick_count,
                "final_state": session.current_state.value if session else "UNKNOWN",
                # PHASE 9.6: Include actual agent identity for frontend cross-reference
                "agent_id": actual_agent_id if 'actual_agent_id' in dir() else (request.agent_id or "unknown"),
                "agent_name": actual_agent_name if 'actual_agent_name' in dir() else "AI"
            }).to_sse()
            
            # PHASE 9.5: End debug session
            try:
                debug_logger = get_debug_logger(str(self.relay_dir))
                debug_logger.log_info(f"Session completed in {duration_ms}ms, {tick_count} ticks")
                debug_logger.end_session(result_type="COMPLETE")
            except Exception:
                pass  # Non-fatal
            
            # Phase 9: Emit turn metrics (success path)
            try:
                # Capture token stats from bridge if available
                bridge_ref = getattr(llm_callback, '_bridge', None) if 'llm_callback' in dir() else None
                if bridge_ref and getattr(bridge_ref, '_last_token_stats', None):
                    token_stats = dict(bridge_ref._last_token_stats)
                    token_stats['base_prompt_tokens'] = getattr(bridge_ref, '_last_base_prompt_tokens', 0)
                    metrics_collector.set_token_stats(token_stats)
                
                turn_metrics = metrics_collector.build_turn_metrics(
                    session_id=str(actual_session_id),
                    turn_id=datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
                    agent_id=actual_agent_id if 'actual_agent_id' in dir() else (request.agent_id or "unknown"),
                    agent_name=actual_agent_name if 'actual_agent_name' in dir() else "AI",
                    provider=request.agent_config.get('provider', 'unknown') if request.agent_config else 'unknown',
                    model=request.agent_config.get('model', 'unknown') if request.agent_config else 'unknown',
                    prompt_version=effective_prompt_version if 'effective_prompt_version' in dir() else 'unknown',
                    request_start_ts=start_time,
                    request_end_ts=time.time(),
                    result_type="complete",
                )
                metrics_path = append_turn_metrics(str(self.relay_dir), str(actual_session_id), turn_metrics)
                if metrics_path:
                    print(f"📊 [Phase 9] Metrics emitted: {turn_metrics['tool_calls']} tools, "
                          f"{turn_metrics['total_duration_ms']}ms, TTFT={turn_metrics['time_to_first_token_ms']}ms")
            except Exception as e:
                print(f"⚠️ [Phase 9] Metrics emission failed (non-fatal): {e}")
            
            # Phase 10: Persist prompt report hashes + compute cross-turn diff
            try:
                bridge_ref = getattr(llm_callback, '_bridge', None) if 'llm_callback' in dir() else None
                if bridge_ref and getattr(bridge_ref, '_last_build_report', None):
                    from server.engine.llm_bridge import _prompt_build_report_to_dict
                    report = bridge_ref._last_build_report
                    report_dict = _prompt_build_report_to_dict(report)
                    # Include injection layer data
                    inj = getattr(bridge_ref, '_last_injection_report', None)
                    if inj:
                        report_dict["injection"] = inj
                    
                    # Build compact summary for session metadata (hashes + counts only, no full text)
                    report_summary = {
                        'final_prompt_sha256': report_dict.get('final_prompt_sha256', ''),
                        'final_prompt_tokens_est': report_dict.get('final_prompt_tokens_est', 0),
                        'sections': [
                            {'section_id': s['section_id'], 'sha256': s['sha256'],
                             'semantic_sha256': s.get('semantic_sha256', ''), 'tokens_est': s['tokens_est']}
                            for s in report_dict.get('section_reports', [])
                        ],
                        'injection': report_dict.get('injection', {}),
                    }
                    
                    # Compute diff against previous turn
                    prev_report = session.metadata.get('last_prompt_report') if hasattr(session, 'metadata') and session.metadata else None
                    diff = _diff_reports(prev_report, report_summary)
                    diff_summary = _summarize_diff(diff)
                    print(f"📊 [Phase 10] Prompt diff: {diff_summary}")
                    
                    # Persist current report for next turn's diff
                    if not hasattr(session, 'metadata') or session.metadata is None:
                        session = session.model_copy(update={"metadata": {}})
                    meta = dict(session.metadata)
                    meta['last_prompt_report'] = report_summary
                    session = session.model_copy(update={"metadata": meta, "updated_at": datetime.now()})
                    self.session_manager.save_session(session)
            except Exception as e:
                print(f"⚠️ [Phase 10] Prompt diff failed (non-fatal): {e}")
            
        except asyncio.CancelledError:
            print(f"🛑 [Routes] Client disconnected. Cancelling active LLM task.", flush=True)
            if 'llm_task' in locals() and llm_task and not llm_task.done():
                llm_task.cancel()
            if 'tick_task' in locals() and tick_task and not tick_task.done():
                tick_task.cancel()
            if 'ghost_exec_task' in locals() and ghost_exec_task and not ghost_exec_task.done():
                ghost_exec_task.cancel()
            raise
            
        except Exception as e:
            import traceback
            # PHASE 9.5: Log fatal error to debug file
            try:
                debug_logger = get_debug_logger(str(self.relay_dir))
                debug_logger.log_error("CHAT_HANDLER_ERROR", str(e), fatal=True)
                debug_logger.end_session(result_type="ERROR")
            except:
                pass
            yield SSEEvent("error", {
                "message": str(e),
                "traceback": traceback.format_exc()
            }).to_sse()
            
            yield SSEEvent("done", {
                "full_response": full_response,
                "error": str(e)
            }).to_sse()
            
            # Phase 9: Emit turn metrics (error path)
            try:
                turn_metrics = metrics_collector.build_turn_metrics(
                    session_id=str(actual_session_id) if 'actual_session_id' in dir() else "unknown",
                    turn_id=datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
                    agent_id=request.agent_id or "unknown",
                    agent_name=request.agent_config.get('name', 'AI') if request.agent_config else 'AI',
                    provider=request.agent_config.get('provider', 'unknown') if request.agent_config else 'unknown',
                    model=request.agent_config.get('model', 'unknown') if request.agent_config else 'unknown',
                    prompt_version=effective_prompt_version if 'effective_prompt_version' in dir() else 'unknown',
                    request_start_ts=start_time,
                    request_end_ts=time.time(),
                    result_type="error",
                )
                append_turn_metrics(str(self.relay_dir), str(actual_session_id) if 'actual_session_id' in dir() else "unknown", turn_metrics)
            except Exception:
                pass  # Non-fatal — already in error handler
    
    def _parse_request(self, data: Dict[str, Any]) -> AgentRequest:
        """Parse raw request data into AgentRequest."""
        active_file_input = data.get("activeFile")
        active_file_path = None
        if active_file_input:
            if isinstance(active_file_input, dict):
                active_file_path = active_file_input.get("path")
            else:
                active_file_path = str(active_file_input)

        # Phase 36: Debug logging for attachment flow
        attachments = data.get("attachments") or data.get("image_attachments", [])
        if attachments:
            print(f"🖼️ [Routes._parse_request] Found {len(attachments)} attachment(s)")
            for i, att in enumerate(attachments):
                print(f"  [{i}] type={att.get('type')}, path={att.get('path')}")
        else:
            print(f"🖼️ [Routes._parse_request] No attachments in request (keys: {list(data.keys())})")

        message = data.get("message", "")
        session_id = data.get("session_id")
        if session_id and (not isinstance(message, str) or not message.strip()):
            message = "Continue."

        return AgentRequest(
            message=message,
            session_id=session_id,
            chat_file=data.get("chat", "default.json"),
            agent_id=data.get("agent_id"),
            active_file=active_file_path,
            cursor_line=data.get("cursorLine"),
            include_tree=data.get("includeTree", True),
            attachments=attachments,  # Phase 36: Already extracted above with debug logging
            auto_approve=data.get("auto_approve", False),
            agent_config=data.get("_agent_config"),  # Phase A: Agent config from server.py
            relay_enabled=data.get("relayEnabled", True),  # PHASE 35.6: Relay toggle from frontend
            prompt_version=data.get("prompt_version"),  # Phase 5: Prompt build mode from frontend
            interaction_mode=data.get("interaction_mode", "code")  # Interaction mode from frontend
        )
    
    def handle_approve(self, session_id: str) -> Dict[str, Any]:
        """
        Handle tool approval request.
        
        Args:
            session_id: Session to approve pending tool for
            
        Returns:
            Status dict
        """
        try:
            # Convert string session_id to UUID (API receives strings, SessionManager uses UUIDs)
            from uuid import UUID as UUID_TYPE
            if isinstance(session_id, str):
                session_id = UUID_TYPE(session_id)
            
            session = self.session_manager.get_session(session_id)
            if not session:
                return {"success": False, "error": "Session not found"}
            
            if session.current_state != AgentState.TOOL_APPROVAL:
                return {"success": False, "error": "No tool pending approval"}
            
            # Update pending tool approval status
            if session.pending_tool:
                tool_copy = session.pending_tool.model_copy()
                tool_copy.requires_approval = False
                
                # Update session with approved tool
                updated = session.model_copy(update={
                    "pending_tool": tool_copy,
                    "updated_at": datetime.now()
                })
                self.session_manager.save_session(updated)
                
                # Transition to EXECUTING so loop picks it up immediately
                self.session_manager.transition_to(
                    session_id,
                    AgentState.EXECUTING,
                    "Tool approved by user"
                )
            
            # Return BOTH 'status' (for index.html) and 'success' (for app.js)
            return {"status": "approved", "success": True, "message": "Tool approved"}
            
        except Exception as e:
            return {"status": "error", "success": False, "error": str(e)}
    
    def handle_reject(self, session_id: str, reason: str = "User rejected") -> Dict[str, Any]:
        """
        Handle tool rejection request.
        
        Stores a synthetic ToolResult with the rejection reason, persists it
        to the chat JSON, and transitions to IDLE.  The LLM will see the
        rejection context on the next user-initiated message.
        
        Returns resume=False so the frontend does NOT attempt to re-open
        the SSE stream (which would race with the still-closing original
        stream and clobber shared AgentService state).
        
        Args:
            session_id: Session to reject pending tool for
            reason: Reason for rejection
            
        Returns:
            Status dict with resume=False.
        """
        try:
            # Convert string session_id to UUID
            from uuid import UUID as UUID_TYPE
            if isinstance(session_id, str):
                session_id = UUID_TYPE(session_id)
            
            session = self.session_manager.get_session(session_id)
            if not session:
                return {"success": False, "error": "Session not found"}
            
            if session.current_state != AgentState.TOOL_APPROVAL:
                return {"success": False, "error": "No tool pending approval"}
            
            # Build a synthetic ToolResult so the model sees the rejection
            # in context and can try a different approach.
            from server.core.state_schema import ToolResult
            rejected_tool_name = session.pending_tool.tool if session.pending_tool else "unknown"
            rejection_result = ToolResult(
                tool=rejected_tool_name,
                success=False,
                output="",
                error=f"User rejected this tool call: {reason}. Try a different approach — "
                      f"prefer native tools (read_file, write_file, list_directory) over "
                      f"run_terminal when possible.",
                error_code="USER_REJECTED",
                retryable=True,
            )
            
            # Store the rejection as last_tool_result (clears pending_tool)
            self.session_manager.set_tool_result(session_id, rejection_result)
            
            # Persist rejection to chat JSON so:
            # 1. LLM sees rejection in chat_history when resuming (retry context)
            # 2. Renderer can show "denied" badge instead of "completed"
            # 3. Rejection survives page refreshes
            rejected_tool_id = session.pending_tool.id if session.pending_tool and hasattr(session.pending_tool, 'id') else None
            try:
                chat_file = self.session_manager.get_chat_file_for_session(session_id)
                if chat_file:
                    from pathlib import Path
                    chat_path = Path(chat_file)
                    if not chat_path.exists():
                        chat_path = self.chats_dir / chat_file
                    if chat_path.exists():
                        import json as _json
                        with open(chat_path, 'r', encoding='utf-8') as f:
                            messages = _json.load(f)
                        # Find the last assistant message and attach rejection
                        rejection_appended = False
                        for msg in reversed(messages):
                            if msg.get('role') == 'assistant' and isinstance(msg.get('content'), list):
                                # Try to find matching tool_use part (check both 'tool' and 'name' keys)
                                for part in msg['content']:
                                    if part.get('type') == 'tool_use' and (
                                        part.get('tool') == rejected_tool_name
                                        or part.get('name') == rejected_tool_name
                                    ):
                                        msg['content'].append({
                                            'type': 'tool_result',
                                            'tool_use_id': part.get('id', rejected_tool_id or ''),
                                            'content': f"User rejected this tool call: {reason}",
                                            'is_error': True
                                        })
                                        rejection_appended = True
                                        break
                                # Fallback: no tool_use part found (e.g. content was only
                                # thought text).  Append a denial text part so the rejection
                                # is visible to both the LLM and the user after pollHistory
                                # re-renders from server data.
                                if not rejection_appended:
                                    msg['content'].append({
                                        'type': 'text',
                                        'text': f"[Tool '{rejected_tool_name}' was denied by user: {reason}]"
                                    })
                                    rejection_appended = True
                                break
                        with open(chat_path, 'w', encoding='utf-8') as f:
                            _json.dump(messages, f, indent=2, ensure_ascii=False)
                        if rejection_appended:
                            print(f"💾 [Routes] Persisted rejection for '{rejected_tool_name}' to {chat_path.name}")
                        else:
                            print(f"⚠️ [Routes] No assistant message found to attach rejection for '{rejected_tool_name}'")
            except Exception as persist_err:
                print(f"⚠️ [Routes] Failed to persist rejection to chat (non-fatal): {persist_err}")
            
            # Transition to THINKING so the loop resumes and the LLM can
            # respond to the rejection (e.g. suggest an alternative approach).
            # The frontend ownership-guard in AgentService.sendMessage (myController)
            # prevents the old stream's finally{} from clobbering the new stream,
            # and the _approvalReceived flag prevents the phantom onDone.
            try:
                self.session_manager.transition_to(
                    session_id,
                    AgentState.THINKING,
                    f"Tool rejected by user: {reason}"
                )
            except Exception:
                pass  # Already in a valid terminal state
            print(f"🚫 [Routes] Tool '{rejected_tool_name}' rejected: {reason} → THINKING (resume)")
            return {
                "status": "rejected",
                "success": True,
                "resume": True,
                "message": f"Tool rejected: {reason}.",
            }
            
        except Exception as e:
            return {"status": "error", "success": False, "error": str(e)}
    
    def handle_stop(self, session_id: str) -> Dict[str, Any]:
        """
        Handle stop request.
        
        Args:
            session_id: Session to stop
            
        Returns:
            Status dict
        """
        try:
            if not session_id:
                return {"success": False, "error": "Missing session_id"}
            from uuid import UUID as UUID_TYPE
            if isinstance(session_id, str):
                session_uuid = UUID_TYPE(session_id)
            else:
                session_uuid = session_id

            session = self.session_manager.get_session(session_uuid)
            if not session:
                return {"success": False, "error": "Session not found"}
            try:
                meta = getattr(session, 'metadata', None) or {}
                if meta.get('stop_requested') is not True:
                    meta = dict(meta)
                    meta['stop_requested'] = True
                    session = session.model_copy(update={
                        "metadata": meta,
                        "updated_at": datetime.now(),
                    })
                    self.session_manager.save_session(session)
            except Exception:
                pass
            aborted_provider_stream = False
            try:
                # PHASE 39: Use provider-agnostic abort (covers ALL providers)
                aborted_provider_stream = abort_active_stream(str(session_uuid))
            except Exception:
                aborted_provider_stream = False

            persisted_partial = False
            stop_message_id = None
            try:
                sess_for_save = self.session_manager.get_session(session_uuid)
                meta_for_save = getattr(sess_for_save, 'metadata', None) or {}
                if meta_for_save.get('stop_persisted') is not True:
                    chat_file_key = None
                    try:
                        chat_file_key = self.session_manager.get_chat_file_for_session(session_uuid)
                    except Exception:
                        chat_file_key = None

                    chat_file = None
                    agent_id_hint = None
                    if isinstance(chat_file_key, str) and chat_file_key:
                        if '::' in chat_file_key:
                            chat_file, agent_id_hint = chat_file_key.split('::', 1)
                        else:
                            chat_file = chat_file_key

                    response_to_save = None
                    
                    # ════════════════════════════════════════════════════════════════
                    # STOP PERSISTENCE FIX: Try provider-agnostic accumulator FIRST
                    # This captures streaming content from ALL providers (Gemini,
                    # DeepSeek, OpenAI, Claude, XAI) - not just XAI.
                    # ════════════════════════════════════════════════════════════════
                    snap_parts = None
                    
                    # 1. Try the new provider-agnostic accumulator (works for ALL LLMs)
                    try:
                        snap_parts = get_streaming_accumulator(str(session_uuid))
                        if snap_parts:
                            print(f"🛑 [Stop] Got {len(snap_parts)} content parts from streaming accumulator")
                    except Exception:
                        snap_parts = None
                    
                    # 2. Fallback to XAI-specific snapshot (legacy, for Grok only)
                    if not snap_parts:
                        try:
                            snap = get_xai_partial_snapshot(str(session_uuid))
                            if isinstance(snap, dict):
                                snap_parts = snap.get('content_parts')
                                if snap_parts:
                                    print(f"🛑 [Stop] Got {len(snap_parts)} content parts from XAI snapshot")
                                elif snap.get('text'):
                                    snap_parts = [{'type': 'text', 'text': snap.get('text')}]
                                    print(f"🛑 [Stop] Got text content from XAI snapshot")
                        except Exception:
                            pass
                        
                        # Retry XAI snapshot a few times if needed
                        if not snap_parts:
                            try:
                                for _ in range(6):
                                    time.sleep(0.05)
                                    snap = get_xai_partial_snapshot(str(session_uuid))
                                    if isinstance(snap, dict):
                                        snap_parts = snap.get('content_parts')
                                        if not snap_parts and snap.get('text'):
                                            snap_parts = [{'type': 'text', 'text': snap.get('text')}]
                                        if snap_parts:
                                            break
                            except Exception:
                                pass
                    
                    # 3. Get any existing session.last_response as base
                    last_resp = getattr(sess_for_save, 'last_response', None)
                    base_parts = None
                    if isinstance(last_resp, list) and len(last_resp) > 0:
                        base_parts = list(last_resp)
                    elif isinstance(last_resp, str) and last_resp.strip():
                        base_parts = [{"type": "text", "text": last_resp}]

                    # 4. Prefer snapshot parts (authoritative stream view). Only fallback to session.last_response
                    # if we have no snapshot available.
                    if isinstance(snap_parts, list) and len(snap_parts) > 0:
                        response_to_save = list(snap_parts)
                    elif isinstance(base_parts, list) and len(base_parts) > 0:
                        response_to_save = base_parts

                    # PHASE 39: Clean up _streaming markers from content parts
                    # When stop happens mid-thought or mid-tool, these internal
                    # markers remain and should not be persisted to chat history.
                    if isinstance(response_to_save, list):
                        for part in response_to_save:
                            if isinstance(part, dict):
                                part.pop('_streaming', None)

                    try:
                        pending = getattr(sess_for_save, 'pending_tool', None)
                        if pending and getattr(pending, 'id', None) and getattr(pending, 'tool', None):
                            if not isinstance(response_to_save, list):
                                response_to_save = []
                            has_pending = any(
                                isinstance(p, dict) and p.get('type') == 'tool_use' and p.get('id') == pending.id
                                for p in response_to_save
                            )
                            if not has_pending:
                                response_to_save.append({
                                    "type": "tool_use",
                                    "id": pending.id,
                                    "tool": pending.tool,
                                    "params": getattr(pending, 'params', None) or {},
                                })
                    except Exception:
                        pass

                    try:
                        if isinstance(response_to_save, list):
                            session_state = sess_for_save.current_state.value if sess_for_save else ""
                            pending_tool_id = sess_for_save.pending_tool.id if (sess_for_save and sess_for_save.pending_tool) else None
                            response_to_save = self._canonicalize_tool_events(
                                response_to_save,
                                session_state=session_state,
                                pending_tool_id=pending_tool_id,
                                preserve_orphans=True,
                            )
                    except Exception:
                        pass

                    agent_id = None
                    agent_name = None
                    try:
                        sess_meta = getattr(sess_for_save, 'metadata', None) or {}
                        agent_id = sess_meta.get('agent_id')
                    except Exception:
                        agent_id = None
                    message_id_override = None
                    try:
                        sess_meta = getattr(sess_for_save, 'metadata', None) or {}
                        message_id_override = sess_meta.get('turn_message_id')
                    except Exception:
                        message_id_override = None
                    if not agent_id:
                        agent_id = agent_id_hint or "unknown"

                    agent_name = agent_id
                    try:
                        agent_cfg = self.agent_manager.get_agent(agent_id)
                        if agent_cfg and agent_cfg.get('name'):
                            agent_name = agent_cfg.get('name')
                    except Exception:
                        pass

                    if chat_file and response_to_save:
                        stop_message_id, _ = self._save_ai_response_to_chat(
                            chat_file=chat_file,
                            response=response_to_save,
                            agent_id=agent_id,
                            agent_name=agent_name or agent_id,
                            metadata={
                                "stopped_by_user": True,
                                "stopped_session_id": str(session_uuid),
                            },
                            message_id=message_id_override,
                        )
                        if stop_message_id:
                            persisted_partial = True
                            
                            # STOP PERSISTENCE FIX: Clean up accumulator after successful persist
                            try:
                                clear_streaming_accumulator(str(session_uuid))
                                print(f"🧹 [Stop] Cleared streaming accumulator for session {session_uuid}")
                            except Exception:
                                pass
                            
                            meta_for_save = dict(meta_for_save)
                            meta_for_save['stop_persisted'] = True
                            meta_for_save['stop_message_id'] = stop_message_id
                            sess_for_save = sess_for_save.model_copy(update={
                                "metadata": meta_for_save,
                                "updated_at": datetime.now(),
                            })
                            self.session_manager.save_session(sess_for_save)
            except Exception:
                persisted_partial = False
            try:
                self.session_manager.force_reset(session_uuid, "User requested stop")
            except Exception:
                # Best-effort fallback to validated transition
                try:
                    self.session_manager.transition_to(
                        session_uuid,
                        AgentState.IDLE,
                        "User requested stop"
                    )
                except Exception:
                    pass

            return {
                "success": True,
                "message": "Session stopped",
                "aborted_provider_stream": aborted_provider_stream,
                "persisted_partial": persisted_partial,
                "stop_message_id": stop_message_id,
            }

        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_session_status(self, session_id: str) -> Dict[str, Any]:
        """Get current status of a session."""
        try:
            session = self.session_manager.get_session(session_id)
            if not session:
                return {"exists": False}
            
            return {
                "exists": True,
                "state": session.current_state.value,
                "chain_depth": session.chain_depth,
                "has_pending_tool": session.pending_tool is not None,
                "created_at": session.created_at.isoformat(),
                "updated_at": session.updated_at.isoformat()
            }
            
        except Exception as e:
            return {"exists": False, "error": str(e)}
    
    def _validate_tool_events(self, content_parts: List[Dict], session_id: str, chat_file: str) -> List[str]:
        """
        PHASE 03.01.C: Validate tool_use/tool_result pairing in content parts.
        
        Returns list of warning messages (empty if valid).
        Only active when p3_01_tool_event_validation flag is enabled.
        """
        if not self.feature_flags.get("p3_01_tool_event_validation"):
            return []
        
        warnings = []
        tool_use_ids = set()
        tool_result_refs = set()
        
        for part in content_parts:
            if not isinstance(part, dict):
                continue
            
            part_type = part.get('type', '')
            
            if part_type == 'tool_use':
                tool_id = part.get('id')
                if tool_id:
                    if tool_id in tool_use_ids:
                        warnings.append(f"Duplicate tool_use id: {tool_id}")
                    tool_use_ids.add(tool_id)
                else:
                    warnings.append(f"tool_use missing id: {part.get('tool', 'unknown')}")
            
            elif part_type == 'tool_result':
                ref_id = part.get('tool_use_id')
                if ref_id:
                    tool_result_refs.add(ref_id)
                else:
                    warnings.append(f"tool_result missing tool_use_id")
        
        # Check for orphaned tool_results (reference non-existent tool_use)
        orphaned_refs = tool_result_refs - tool_use_ids
        for ref in orphaned_refs:
            warnings.append(f"tool_result references non-existent tool_use: {ref}")
        
        # Log warnings if any
        if warnings:
            print(f"[Tool Event Validation] Warnings for session {session_id}:")
            for w in warnings:
                print(f"  - {w}")
            # Log to debug file for later analysis
            try:
                from datetime import datetime
                debug_path = self.relay_dir / "debug_logs" / "tool_event_warnings.jsonl"
                debug_path.parent.mkdir(parents=True, exist_ok=True)
                with open(debug_path, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({
                        "timestamp": datetime.now().isoformat(),
                        "session_id": session_id,
                        "chat_file": chat_file,
                        "warnings": warnings
                    }) + "\n")
            except Exception as e:
                print(f"[Tool Event Validation] Failed to log warnings: {e}")
        
        return warnings
    
    def _canonicalize_tool_events(
        self, 
        content_parts: List[Dict], 
        session_state: str = "",
        pending_tool_id: Optional[str] = None,
        preserve_orphans: bool = False
    ) -> List[Dict]:
        """
        PHASE 03.01.D: Canonicalize tool events before persistence.
        
        Drops orphan/duplicate tool_use blocks that have no matching tool_result.
        Preserves tool_use in TOOL_APPROVAL state (Invariant E).
        
        Args:
            content_parts: List of content parts to canonicalize
            session_state: Current session state (e.g., "TOOL_APPROVAL")
            pending_tool_id: ID of pending tool awaiting approval (exempt from pruning)
            
        Returns:
            Canonicalized list of content parts
        """
        if not self.feature_flags.get("p3_01_tool_event_canonicalization"):
            return content_parts
        
        if not content_parts or not isinstance(content_parts, list):
            return content_parts
        
        # PHASE 39 FIX: Preserve original interleaved order.
        # Previous code moved all tool_use to front, destroying temporal order
        # (think→tool→result→text became tool→think→result→text).
        # New approach: single pass, filter out only orphan tool_use blocks.
        
        # First pass: collect tool_result refs to know which tool_use are paired
        tool_result_ids = set()
        for part in content_parts:
            if isinstance(part, dict) and part.get('type') == 'tool_result':
                ref_id = part.get('tool_use_id')
                if ref_id:
                    tool_result_ids.add(ref_id)
        
        # Second pass: iterate in ORIGINAL ORDER, dropping only orphan tool_use
        canonicalized = []
        dropped_ids = []
        seen_tool_ids = set()
        
        for part in content_parts:
            if not isinstance(part, dict):
                canonicalized.append(part)
                continue
            
            part_type = part.get('type', '')
            
            if part_type == 'tool_use':
                tool_id = part.get('id')
                
                # Skip duplicate tool_use with same id
                if tool_id and tool_id in seen_tool_ids:
                    continue
                if tool_id:
                    seen_tool_ids.add(tool_id)
                
                should_keep = False
                
                if preserve_orphans:
                    should_keep = True
                
                # Keep if has matching result
                if tool_id and tool_id in tool_result_ids:
                    should_keep = True
                
                # Keep if pending approval (Invariant E)
                if session_state == "TOOL_APPROVAL" and tool_id == pending_tool_id:
                    should_keep = True
                
                if should_keep:
                    canonicalized.append(part)
                else:
                    dropped_ids.append(tool_id)
            else:
                canonicalized.append(part)
        
        if dropped_ids:
            print(f"🔧 [Canonicalizer] Dropped {len(dropped_ids)} orphan tool_use(s): {dropped_ids}")
        
        return canonicalized

    @staticmethod
    def _normalize_turn_buffer_to_content_parts(items):
        """
        Convert turn context buffer items to content-part format for persistence.
        
        Turn buffer uses: {role: "assistant", content: "...", is_turn_local: True}
        Content-part uses: {type: "text", text: "..."}
        
        The frontend SequentialRenderer only understands the content-part format.
        Passing turn buffer items directly causes blank chat rendering.
        """
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                continue
            # Already in content-part format (has 'type' key)
            if 'type' in item:
                normalized.append(item)
            # Turn buffer format: {role, content, is_turn_local}
            elif 'content' in item and isinstance(item.get('content'), str):
                text = item['content'].strip()
                if text:
                    normalized.append({"type": "text", "text": text})
            # Unknown format — pass through as-is (safety)
            else:
                normalized.append(item)
        return normalized
    
    def _save_ai_response_to_chat(
        self, 
        chat_file: str, 
        response: Union[str, List[Dict[str, Any]]], 
        agent_id: str,
        agent_name: str = "AI",
        metadata: Optional[Dict[str, Any]] = None,
        message_id: Optional[str] = None
    ):
        """
        Save AI response to the chat JSON file.
        
        Args:
            chat_file: Name of the chat file (e.g., "test.json")
            response: The AI response text or structured content blocks
            agent_id: The agent ID that generated the response
            agent_name: Display name for the agent
            metadata: Optional metadata to merge into the message object (e.g. relay_source)
            
        Returns:
            The generated message ID (str) if saved successfully, None otherwise
        """
        try:
            # Try workspace chats first, then fall back to relay chats
            chat_path = None
            
            if self._workspace_dir:
                workspace_chats = Path(self._workspace_dir) / "chats"
                if workspace_chats.exists():
                    workspace_chat_path = workspace_chats / chat_file
                    if workspace_chat_path.exists():
                        chat_path = workspace_chat_path
            
            # Fall back to relay/chats if not found in workspace
            if not chat_path:
                chat_path = self.chats_dir / chat_file
            
            if not chat_path.exists():
                print(f"⚠️ [Routes] Chat file not found: {chat_path}")
                return None
            
            # Lock the chat file for the entire read-modify-write cycle
            with FileLockManager.lock(str(chat_path)):
                # Load existing history
                history = []
                try:
                    with open(chat_path, 'r', encoding='utf-8') as f:
                        history = json.load(f)
                except Exception:
                    history = []
                
                # Format the new message
                existing_idx = None
                if isinstance(message_id, str) and message_id:
                    try:
                        for i, m in enumerate(history):
                            if isinstance(m, dict) and m.get('id') == message_id:
                                existing_idx = i
                                break
                    except Exception:
                        existing_idx = None

                msg_id = message_id if (isinstance(message_id, str) and message_id) else f"msg_{uuid4().hex[:12]}"
                timestamp = datetime.now().isoformat()
                if existing_idx is not None:
                    try:
                        existing_ts = history[existing_idx].get('timestamp')
                        if isinstance(existing_ts, str) and existing_ts:
                            timestamp = existing_ts
                    except Exception:
                        pass
                new_message = {
                    "id": msg_id,
                    "role": "assistant",
                    "author": agent_name,  # Unified author name
                    "agent_id": agent_id,
                    "content": response if isinstance(response, list) else [{"type": "text", "text": str(response)}],   # Phase 8.1: ENFORCE Content-Part Array
                    "timestamp": timestamp,
                    "model": agent_id      # Legacy field compatibility
                }
                
                # Merge metadata if provided (e.g. relay_source)
                if metadata:
                    new_message.update(metadata)
                
                # ═══════════════════════════════════════════════════════════════
                # PHASE 2.7 DIAGNOSTIC - DISABLED FOR CLEAN LOGS
                # ═══════════════════════════════════════════════════════════════
                # content_preview = ""
                # if isinstance(response, list):
                #     for part in response:
                #         if part.get("type") == "text":
                #             content_preview = part.get("text", "")[:100]
                #             break
                # elif isinstance(response, str):
                #     content_preview = response[:100]
                # 
                # print(f"═══════════════════════════════════════════════════════════════")
                # print(f"💾 [DIAGNOSTIC] SAVING MESSAGE")
                # print(f"   Agent: {agent_name} ({agent_id})")
                # print(f"   Message ID: {msg_id}")
                # print(f"   Content Preview: {content_preview}...")
                # print(f"   History Length: {len(history)} messages (before append)")
                # 
                # # Check for duplicate agent in last 2 messages
                # if len(history) >= 2:
                #     last_author = history[-1].get("author", "")
                #     second_last_author = history[-2].get("author", "") if len(history) >= 2 else ""
                #     if last_author == agent_name or second_last_author == agent_name:
                #         print(f"   ⚠️ WARNING: {agent_name} appears in recent history!")
                #         print(f"      Last: {last_author}")
                #         print(f"      2nd Last: {second_last_author}")
                # 
                # # Check for duplicate content
                # for i, prev_msg in enumerate(history[-3:]):
                #     prev_content = ""
                #     if isinstance(prev_msg.get("content"), list):
                #         for part in prev_msg.get("content", []):
                #             if part.get("type") == "text":
                #                 prev_content = part.get("text", "")[:100]
                #                 break
                #     if content_preview and content_preview in prev_content:
                #         print(f"   ⚠️ DUPLICATE CONTENT DETECTED in message {len(history) - 3 + i}!")
                # 
                # print(f"═══════════════════════════════════════════════════════════════")
                # ═══════════════════════════════════════════════════════════════
                
                # Append and save
                if existing_idx is not None:
                    history[existing_idx] = new_message
                else:
                    history.append(new_message)
                
                # Phase 4.8 Atomic Write: Prevent partial reads by frontend
                temp_path = chat_path.with_suffix('.tmp')
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(history, f, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                
                # Atomic rename (replace target)
                if chat_path.exists():
                    try:
                        chat_path.unlink()
                    except PermissionError:
                        time.sleep(0.1)
                        if chat_path.exists():
                             chat_path.unlink()
                temp_path.rename(chat_path)
                    
            print(f"💾 [Routes] Saved AI response to {chat_file} (ID: {msg_id})")
            return msg_id, new_message["content"]

                
        except Exception as e:
            print(f"❌ [Routes] Failed to save AI response: {e}")
            import traceback
            traceback.print_exc()
            return None, None

    def _append_system_event_to_chat(
        self,
        chat_file: str,
        event_type: str,
        payload: Dict[str, Any]
    ) -> Optional[str]:
        """Append a UI-only system event to the chat history.

        This is intended for transparency/debugging chips in the UI (e.g. relay events),
        and should not be injected into LLM prompt history.
        """
        try:
            chat_path = None

            if self._workspace_dir:
                workspace_chats = Path(self._workspace_dir) / "chats"
                if workspace_chats.exists():
                    workspace_chat_path = workspace_chats / chat_file
                    if workspace_chat_path.exists():
                        chat_path = workspace_chat_path

            if not chat_path:
                chat_path = self.chats_dir / chat_file

            if not chat_path.exists():
                print(f"⚠️ [Routes] Chat file not found (system event): {chat_path}")
                return None

            msg_id = f"sys_{uuid4().hex[:12]}"
            system_message = {
                "id": msg_id,
                "role": "system",
                "system_event": event_type,
                "timestamp": datetime.now().isoformat(),
            }
            if isinstance(payload, dict):
                system_message.update(payload)

            with FileLockManager.lock(str(chat_path)):
                try:
                    with open(chat_path, 'r', encoding='utf-8') as f:
                        history = json.load(f)
                except Exception:
                    history = []

                history.append(system_message)

                temp_path = chat_path.with_suffix('.tmp')
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(history, f, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass

                if chat_path.exists():
                    try:
                        chat_path.unlink()
                    except PermissionError:
                        time.sleep(0.1)
                        if chat_path.exists():
                            chat_path.unlink()
                temp_path.rename(chat_path)

            print(f"💾 [Routes] Appended system event '{event_type}' to {chat_file} (ID: {msg_id})")
            return msg_id
        except Exception as e:
            print(f"⚠️ [Routes] Failed to append system event '{event_type}': {e}")
            return None
    
    def set_workspace_dir(self, workspace_dir: str):
        """Set the current workspace directory for chat file resolution."""
        self._workspace_dir = workspace_dir
    
    def _load_chat_history(self, chat_file: str) -> list:
        """
        Load chat history from JSON file and convert to LLM message format.
        
        Args:
            chat_file: Name of the chat file (e.g., "default.json")
            
        Returns:
            List of messages in format [{"role": "user"/"assistant", "content": "..."}]
        """
        try:
            # Try workspace chats first, then fall back to relay chats
            chat_path = None
            
            if self._workspace_dir:
                workspace_chats = Path(self._workspace_dir) / "chats"
                if workspace_chats.exists():
                    workspace_chat_path = workspace_chats / chat_file
                    if workspace_chat_path.exists():
                        chat_path = workspace_chat_path
            
            # Fall back to relay/chats if not found in workspace
            if not chat_path:
                chat_path = self.chats_dir / chat_file
            
            if not chat_path or not chat_path.exists():
                return []
            
            with open(chat_path, 'r', encoding='utf-8') as f:
                raw_history = json.load(f)
            
            # Convert from chat JSON format to LLM message format
            # Chat format: {sender: "User"/"AgentName", message: "..."}
            # AI format: {role: "assistant", content: [...parts...]}
            # LLM format: {role: "user"/"assistant", content: "..."}
            messages = []
            for msg in raw_history:
                # UI-only system events (e.g. relay chips) must NOT enter the LLM prompt history.
                if msg.get('role') == 'system' and msg.get('system_event') == 'relay':
                    continue
                # ================================================================
                # FIX #1: Handle BOTH user messages AND AI responses
                # User messages have: sender="User", message="..."
                # AI responses have: role="assistant", content=[{type, text}...]
                # ================================================================
                sender = msg.get('sender', '').lower()
                
                # Determine role first
                if sender == 'user':
                    role = 'user'
                elif msg.get('role') == 'assistant':
                    role = 'assistant'
                else:
                    role = 'assistant'  # Default to assistant for AI agents
                
                # Extract content from EITHER 'message' OR 'content' field
                content = msg.get('message', '')
                
                if not content:
                    # Try AI response format: 'content' field (may be array or string)
                    raw_content = msg.get('content', '')
                    
                    if isinstance(raw_content, list):
                        # Content-Part array: extract text parts only (skip thoughts)
                        text_parts = []
                        for part in raw_content:
                            if isinstance(part, dict) and part.get('type') == 'text':
                                text_parts.append(part.get('text', ''))
                        content = '\n'.join(text_parts)
                    elif isinstance(raw_content, str):
                        content = raw_content
                
                if not content:
                    continue  # Skip if still no content
                
                # Phase 36 FIX: Preserve attachments for image visibility
                # ALWAYS preserve sender for cross-model identity attribution
                # Routes engine saves AI responses with 'author' field, legacy uses 'sender'
                resolved_sender = msg.get('sender', '') or msg.get('author', '')
                msg_dict = {"role": role, "content": content, "sender": resolved_sender}
                if msg.get('id'):
                    msg_dict['id'] = msg['id']
                if msg.get('timestamp'):
                    msg_dict['timestamp'] = msg['timestamp']
                if msg.get('attachments'):
                    msg_dict['attachments'] = msg.get('attachments')
                messages.append(msg_dict)
            
            print(f"📜 [Routes] Loaded {len(messages)} messages from chat history")
            return messages
            
        except Exception as e:
            print(f"⚠️ [Routes] Failed to load chat history: {e}")
            return []


    def handle_relay_trigger(
        self,
        request_data: Dict[str, Any],
        send_headers_callback: Optional[Callable] = None
    ) -> Generator[str, None, None]:
        """
        Handle a relay trigger request and yield SSE events.
        
        This wraps the async relay handler in a synchronous generator for compatibility
        with the thread-per-request http.server architecture.
        
        Args:
            request_data: Payload containing 'target_query', 'chat', 'context_msg_id'
            send_headers_callback: Optional callback to send HTTP headers
            
        Yields:
            SSE-formatted strings
        """
        # Create a new event loop for this request
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
        if send_headers_callback:
            send_headers_callback()
            
        try:
            # Run the async generator
            async_gen = self._handle_relay_async(request_data)
            it = async_gen.__aiter__()
            
            while True:
                try:
                    event = loop.run_until_complete(it.__anext__())
                    yield event
                except StopAsyncIteration:
                    break
                except Exception as e:
                    print(f"❌ [Routes] Async relay loop error: {e}")
                    # PHASE 9.5: Log to debug file for post-mortem analysis
                    try:
                        debug_logger = get_debug_logger(str(self.relay_dir))
                        debug_logger.log_error("ASYNC_LOOP_ERROR", str(e), fatal=True)
                    except:
                        pass  # Non-fatal, don't crash the error handler
                    yield SSEEvent("error", {"message": str(e)}).to_sse()
                    break
        finally:
            loop.close()

    async def _handle_relay_async(self, request_data: Dict[str, Any]) -> Generator[str, None, None]:
        """
        Async implementation of relay handling.
        """
        target_query = request_data.get('target_query', '')
        chat_file = request_data.get('chat', 'default.json')
        context_msg_id = request_data.get('context_msg_id', '')
        original_context = request_data.get('original_context', '')
        
        print(f"🔄 [Routes] Relay Trigger Async: query='{target_query}' ctx={context_msg_id}")
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 5.18: BATON LOCK
        # Prevent double-firing of the same relay text from history.
        # Once a message passes the baton, it is "dead" for relay purposes.
        # ════════════════════════════════════════════════════════════════
        if context_msg_id and context_msg_id in self._relayed_message_ids:
            print(f"🔒 [Baton Lock] Rejecting duplicate relay trigger for msg {context_msg_id}")
            yield SSEEvent("error", {
                "error": "Duplicate Baton",
                "details": "This handoff has already been processed."
            }).to_sse()
            return
            
        if context_msg_id:
            self._relayed_message_ids.add(context_msg_id)
            
        # 1. Resolve Target Agent
        agent_manager = get_agent_manager(str(self.relay_dir))
        
        # FIX: Robust Extraction via Regex (Clean Slug)
        # FIX: Robust Extraction via Regex (Clean Slug)
        slug = self._scan_for_relay_tag(target_query, agent_manager)
        
        target_agent_dict = None
        target_report_name = target_query # For error reporting
        
        if slug:
             # Extracted clean slug (e.g. 'gem3' from '[!gem3]')
             target_report_name = slug
             target_agent_dict = agent_manager.get_agent_by_slug(slug)
        
        # Fallback: Loose Name Match (if regex failed or slug not found)
        if not target_agent_dict:
            clean_query = re.sub(r'[^a-zA-Z0-9]', '', target_query.lower())
            
            # Use list_agents to find by name
            agents = agent_manager.list_agents(redact_keys=False)
            for agent in agents:
                normalized_name = agent.get('name', '').replace(' ', '').lower()
                if normalized_name == clean_query:
                    target_agent_dict = agent
                    break
                    
        if not target_agent_dict:
             yield SSEEvent("error", {"message": f"Target agent '{target_report_name}' not found"}).to_sse()
             return
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.3: SELF-HANDOFF GUARD (Defense in Depth)
        # Double-check that target agent is not the same as the source agent.
        # The first guard is in loop.py, this is the second layer of protection.
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4: MULTI-HOP CHAIN GUARD
        # Also detect A→B→B consecutive loops where an agent hands to itself
        # repeatedly, even if the CURRENT source is different.
        # ════════════════════════════════════════════════════════════════
        session_manager = get_session_manager()
        
        # Try to get current session to check for self-handoff
        current_session = session_manager.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=str(self.project_root),
            agent_id=None  # Don't require specific agent ID for lookup
        )
        
        if current_session and hasattr(current_session, 'metadata') and current_session.metadata:
            last_handoff_source = current_session.metadata.get('last_handoff_source')
            target_slug = target_agent_dict.get('slug', '')
            
            # PHASE 35.6: Normalize slugs for comparison (strip non-alphanumeric, lowercase)
            def normalize_slug(s):
                if not s:
                    return ""
                return ''.join(c.lower() for c in s if c.isalnum())
            
            source_normalized = normalize_slug(last_handoff_source)
            target_normalized = normalize_slug(target_slug)
            
            print(f"📊 [Self-Handoff Guard] source='{last_handoff_source}'→'{source_normalized}' target='{target_slug}'→'{target_normalized}'")
            
            # Original guard: Direct self-handoff (A → A) with normalized comparison
            if source_normalized and target_normalized and source_normalized == target_normalized:
                print(f"⚠️ [Self-Handoff Guard] Blocked: {target_slug} cannot hand off to itself!")
                yield SSEEvent("warning", {
                    "type": "self_handoff_blocked",
                    "message": f"Agent '{target_slug}' cannot hand off to itself. Ignoring handoff request.",
                    "source_slug": last_handoff_source,
                    "target_slug": target_slug
                }).to_sse()
                return
            
            # PHASE 8.4: Multi-Hop Chain Guard (A → B → B)
            # Check if target would create consecutive duplicates in the chain
            handoff_chain = current_session.metadata.get('handoff_chain', [])
            if handoff_chain and len(handoff_chain) >= 1:
                last_in_chain = handoff_chain[-1]
                last_chain_normalized = normalize_slug(last_in_chain)
                if last_chain_normalized and target_normalized and last_chain_normalized == target_normalized:
                    print(f"⚠️ [Multi-Hop Guard] Blocked: Consecutive loop detected! Chain: {handoff_chain} → {target_slug}")
                    print(f"   This prevents infinite loops like A→B→B→B...")
                    yield SSEEvent("warning", {
                        "type": "self_handoff_blocked",
                        "subtype": "consecutive_loop",
                        "message": f"Consecutive handoff loop detected: '{last_in_chain}' → '{target_slug}'. Breaking loop.",
                        "handoff_chain": handoff_chain,
                        "target_slug": target_slug
                    }).to_sse()
                    return
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 8.4.3: Update Chain AFTER Guard Passes
            # The chain must be updated HERE, not in loop.py, because the guard
            # needs to check the chain BEFORE the new target is added.
            # ════════════════════════════════════════════════════════════════
            if current_session:
                if not hasattr(current_session, 'metadata') or current_session.metadata is None:
                    current_session.metadata = {}
                handoff_chain = current_session.metadata.get('handoff_chain', [])
                handoff_chain.append(target_slug)
                if len(handoff_chain) > 5:
                    handoff_chain = handoff_chain[-5:]
                current_session.metadata['handoff_chain'] = handoff_chain
                print(f"📋 [Chain] Updated after guard: {handoff_chain}")
             
        # Convert to AgentConfig object for create_llm_callback
        target_agent = AgentConfig(**target_agent_dict)

        # 2. Build Relay Prompt (User Message)
        usage_history = self._load_chat_history(chat_file)
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.3: TAGGED RELAY CONTEXT (The Relay Envelope)
        # Build structured context instead of raw history dump.
        # This prevents identity confusion and reduces token usage by 92%.
        # ════════════════════════════════════════════════════════════════
        
        # Get HandoffMetadata from session if available
        handoff_meta = None
        if current_session and hasattr(current_session, 'metadata') and current_session.metadata:
            meta_dict = current_session.metadata.get('handoff_meta')
            if meta_dict:
                handoff_meta = HandoffMetadata.from_dict(meta_dict)
                print(f"📦 [Relay Context] Found handoff metadata: {handoff_meta.source_agent_name} → {target_agent.name}")
        
        # Build TurnSummary list from chat history
        previous_turns = build_turns_from_chat_history(usage_history)
        print(f"📋 [Relay Context] Built {len(previous_turns)} turn summaries from history")
        
        # Find original user request (first user message in history)
        original_user_request = "Continue the collaborative task."
        for msg in usage_history:
            if msg.get('role') == 'user' or msg.get('sender') == 'User':
                content = msg.get('content', msg.get('message', ''))
                if isinstance(content, str) and len(content) > 10:
                    original_user_request = content[:500]
                    break
        
        # Build the Relay Envelope
        relay_envelope = ""
        if handoff_meta:
            builder = RelayContextBuilder(max_turns=5, max_message_chars=500)
            relay_envelope = builder.build_envelope(
                current_agent_id=target_agent.id,
                current_agent_name=target_agent.name,
                handoff_meta=handoff_meta,
                user_request=original_user_request,
                previous_turns=previous_turns[-5:],  # Last 5 turns
            )
            print(f"📨 [Relay Context] Built envelope: {len(relay_envelope)} chars")
        else:
            # Fallback: No metadata available (first agent in chain)
            print(f"⚠️ [Relay Context] No handoff metadata - using fallback context")
            # Create a simple summary for context
            history_summary = "\n".join([
                f"{m.get('role', 'unknown').upper()}: {str(m.get('content', ''))[:200]}..." 
                for m in usage_history[-5:]
            ])
            relay_envelope = f"""═══════════════════════════════════════════════════════════════════
[YOUR IDENTITY]
═══════════════════════════════════════════════════════════════════
YOU ARE: {target_agent.name}
This is YOUR turn in a multi-agent relay.
═══════════════════════════════════════════════════════════════════

[RECENT HISTORY]
{history_summary}

[YOUR TASK]
Continue the collaborative task. Add YOUR contribution.
═══════════════════════════════════════════════════════════════════"""
        
        # Build the relay message with envelope prepended
        relay_message = agent_manager.build_relay_message(
            target_agent_name=target_agent.name,
            history_summary=relay_envelope,  # Use envelope instead of raw history
            original_context=original_context,
            provider=target_agent.provider,
            model_name=target_agent.model,
            target_slug=target_agent.slug
        )

        # 3. Initialize Loop for Target Agent
        session_manager = get_session_manager()
        
        # Create session tied to target agent
        session = session_manager.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=str(self.project_root),
            agent_id=target_agent.id
        )
        
        # Create Event Queue for streaming
        stream_queue = asyncio.Queue()
        
        # PHASE 9.5: CRITICAL FIX - Use sync send_event with call_soon_threadsafe
        # LLMBridge runs HTTP calls in ThreadPoolExecutor. An async def send_event
        # cannot be awaited from a sync thread, causing events to buffer until the
        # task completes (the "one big chunk" streaming bug). This pattern matches
        # the working main chat path (line 372).
        main_loop = asyncio.get_running_loop()
        
        def send_event(event_type: str, data: Dict):
            try:
                main_loop.call_soon_threadsafe(
                    stream_queue.put_nowait,
                    SSEEvent(event=event_type, data=data).to_sse()
                )
            except RuntimeError:
                # Loop closed - request already finishing, swallow silently
                pass

        # Create LLM Callback
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4: ENVELOPE ENFORCEMENT - NO RAW HISTORY LEAKAGE
        # For relay handoffs, we pass EMPTY chat_history to prevent the
        # new agent from receiving the previous agent's raw response.
        # The relay_envelope (passed as user_message) already contains
        # all the context the agent needs in a structured, attributed format.
        # Passing raw history causes identity contamination (Opus thinks
        # it's Sonnet because it sees Sonnet's full response).
        # ════════════════════════════════════════════════════════════════
        # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
        llm_callback = await create_llm_callback(
            agent_config=target_agent,
            relay_dir=str(self.relay_dir),
            project_root=self.project_root,
            send_event=send_event,
            chat_history=[],  # EMPTY! Envelope is the sole source of context
            chat_file=chat_file
        )
        
        # Create Tool Executor
        # CRITICAL FIX (2026-01-07): Must wrap ToolExecutor in async callable!
        # AgentLoop expects a callable function, not a ToolExecutor object.
        # Without this, all tool calls fail: "'ToolExecutor' object is not callable"
        # GHOST-9: Always create per-chat isolated tool executor (don't reuse self._tool_executor)
        # Phase 29: Reuse session's staging area for relay continuations
        _p29_relay_staging = get_staging_area(
            session_id=str(session.session_id),
            project_root=self.project_root,
            checkpoint_manager=_p29_get_ckpt_mgr(str(self.project_root)),
            session_memory=self.session_memory,
        )
        raw_executor = create_tool_executor(str(self.project_root), chat_file=chat_file, staging_area=_p29_relay_staging)
        
        async def bound_tool_executor(tool_call: ToolCall, message_id: Optional[str] = None) -> ToolResult:
            return await raw_executor.execute(
                tool_call=tool_call,
                message_id=message_id,
                session_id=session.session_id
            )

        loop = create_agent_loop(
            session_id=session.session_id,
            llm_callback=llm_callback,
            tool_executor=bound_tool_executor,  # Now a callable!
            send_event=send_event,
            project_root=str(self.project_root),  # PHASE 9.7 FIX: Pass project_root for VFS
            feature_flags=self.feature_flags  # Phase 03.01.A
        )
        
        # PHASE 8.4.7: Reset thought counter for new relay agent
        # Ensures each agent starts fresh (relay uses tick() not start())
        loop._consecutive_thought_count = 0
        print(f"🔄 [Relay] Reset thought counter for new handoff to {target_agent.name}")
        
        # PHASE 9.5 FIX: Start debug session logging for relay path
        # Previously only _handle_chat_async called start_session(), causing
        # relay-triggered agents (e.g. Opus via handoff) to have no debug logs.
        try:
            relay_debug_logger = get_debug_logger(str(self.relay_dir))
            relay_debug_logger.start_session(
                session_id=str(session.session_id),
                agent_name=target_agent.name,
                model=target_agent.model,
                provider=target_agent.provider
            )
            relay_debug_logger.log_info(f"Relay handoff from {request_data.get('original_context', 'unknown')[:80]}")
        except Exception:
            pass  # Non-fatal

        # INJECT User Message (The Relay Prompt)
        loop._current_context["user_message"] = relay_message
        
        # 4. Run Loop (Multi-Tick Until Terminal State)
        # MULTI-TICK FIX (2026-01-06): The relay handler must continue ticking
        # until the agent reaches a terminal state. Otherwise, closing text
        # after tool execution is lost ("Twin Peaks" bug).
        try:
            max_ticks = 50
            tick_count = 0
            
            # Use start() if IDLE, tick() otherwise
            if loop.current_state == AgentState.IDLE:
                tick_task = asyncio.create_task(loop.start(relay_message))
            else:
                tick_task = asyncio.create_task(loop.tick())
            
            while True:
                # Drain queue while tick runs
                while not tick_task.done():
                    try:
                        event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                        yield event
                    except asyncio.TimeoutError:
                        # Keep alive / allow task to progress
                        await asyncio.sleep(0.01)
                        continue
                
                # Drain remaining events after tick completes
                while not stream_queue.empty():
                    try:
                        yield stream_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                
                result = tick_task.result()
                tick_count += 1
                
                # Exit on terminal state (anything but CONTINUE)
                if result != TickResult.CONTINUE:
                    print(f"✅ [Relay] Tick loop complete after {tick_count} ticks (result={result})")
                    break
                
                # Safety valve - prevent infinite loops
                if tick_count >= max_ticks:
                    print(f"❌ [Relay] Max ticks reached ({max_ticks}). Aborting relay run.")
                    yield SSEEvent("error", {"error": f"Relay exceeded max ticks ({max_ticks})"}).to_sse()
                    return
                
                # Continue to next tick
                tick_task = asyncio.create_task(loop.tick())
            
            # 5. Save Response
            updated_session = session_manager.get_session(session.session_id)
            if updated_session:
                full_response = updated_session.last_response
                
                # [DEBUG PHASE 8.4.6] Trace Identity Theft Bug
                print(f"🕵️ [Relay Trace] Target Agent: {target_agent.id}")
                print(f"🕵️ [Relay Trace] Session ID: {updated_session.session_id}")
                print(f"🕵️ [Relay Trace] Response Source: {'Loop Output' if full_response else 'Fallback?'}")
                if full_response:
                    print(f"🕵️ [Relay Trace] Response Start: {str(full_response)[:50]}...")

                # [FIX 8.4.6] DISABLE FALLBACK - NEVER REUSE STALE DATA
                # When an agent fails to respond, we MUST fail cleanly.
                # Reusing last_tool_result causes Identity Theft (Gemini outputs GPT's response).
                if not full_response:
                    print(f"❌ [Relay] AgentLoop returned no response for {target_agent.id}. Aborting save.")
                    yield SSEEvent("error", {"error": f"Agent '{target_agent.name}' failed to generate response"}).to_sse()
                    return
                
                if full_response:
                    # METADATA INJECTION: relay_source
                    save_id, save_content = self._save_ai_response_to_chat(
                        chat_file=chat_file,
                        response=full_response,
                        agent_id=target_agent.id,
                        agent_name=target_agent.name,
                        metadata={"relay_source": context_msg_id}
                    )
                    
                    # Stream DONE event if save success
                    if save_id:
                        yield SSEEvent("done", {
                            "status": "success", 
                            "agent": target_agent.name,
                            "message_id": save_id, # Return actual ID from save_result
                            # PHASE 8.2: Unified Content-Part Array for Virtual DOM Swap
                            "full_content": save_content,
                            # PHASE 5.20: The Turn Sentinel - Strict Sequential Lock
                            # Frontend must wait for this flag before triggering next agent.
                            # This guarantees persistence has finished.
                            "can_relay": True
                        }).to_sse()
            
            # PHASE 9.5 FIX: End debug session for relay path
            try:
                relay_debug_logger = get_debug_logger(str(self.relay_dir))
                relay_debug_logger.end_session(result_type="COMPLETE")
            except Exception:
                pass  # Non-fatal
                          
        except Exception as e:
            print(f"❌ [Routes] Relay execution error: {e}")
            # PHASE 9.5: Log relay execution errors
            try:
                debug_logger = get_debug_logger(str(self.relay_dir))
                debug_logger.log_error("RELAY_EXECUTION_ERROR", str(e), fatal=True)
                debug_logger.end_session(result_type="ERROR")
            except:
                pass
            yield SSEEvent("error", {"message": str(e)}).to_sse()

    def _scan_for_relay_tag(self, text: str, agent_manager) -> Optional[str]:
        """
        Scans text for relay tags [!slug] while IGNORING tags inside <thought> blocks.
        Implements 'Phase 5.19: Bouncer's Blindfold'.
        """
        import re
        
        # 1. Blindfold: Strip content within <thought>...</thought> tags
        # Use simple regex for stripping. Note: Nested tags not supported but unlikely here.
        # Use non-greedy match .*? to handle multiple blocks correctly
        blindfolded_text = re.sub(r'<thought>.*?</thought>', '', text, flags=re.DOTALL | re.IGNORECASE)
        
        # 2. Search for [!slug] in the sanitized text
        pattern = agent_manager.get_relay_regex()
        match = re.search(pattern, blindfolded_text)
        
        if match:
            return match.group(1)
        return None


class FeatureFlags:
    """
    Feature flag management for gradual rollout.
    
    Reads flags from relay/config.json.
    """
    
    DEFAULT_FLAGS = {
        "use_agentic_core": False,  # Main switch for new engine
        "agentic_auto_approve": False,  # Auto-approve low-risk tools
        "agentic_max_ticks": 50,  # Max ticks per request
        "agentic_debug": False,  # Enable debug logging
        # Phase 03.01 flags (all disabled by default)
        "p3_01_completion_accounting_v2": False,  # Artifact-aware completion accounting
        "p3_01_loop_watchdog": False,  # Repetitive pattern detection
        "p3_01_nudge_gating": False,  # Suppress nudge after completion-like events
        "p3_01_tool_event_validation": False,  # Validate tool_use/tool_result pairing
        # Phase 03.01.D flags (all disabled by default)
        "p3_01_tool_event_canonicalization": False,  # Prune orphan/duplicate tool_use before persistence
        "p3_01_ghost_hunter_no_revive_after_idle": False,  # Prevent IDLE revival for orphan tool events
        "p3_01_final_text_part_required": False,  # Guarantee 1-2 line confirmation text in finalization
    }
    
    def __init__(self, relay_dir: str):
        self.relay_dir = Path(relay_dir)
        self.config_path = self.relay_dir / "config.json"
        self._cache: Optional[Dict] = None
        self._cache_time: float = 0
        self._cache_ttl: float = 5.0  # Reload every 5 seconds
    
    def _load_config(self) -> Dict[str, Any]:
        """Load config from disk with caching."""
        now = time.time()
        
        if self._cache and (now - self._cache_time) < self._cache_ttl:
            return self._cache
        
        try:
            if self.config_path.exists():
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    self._cache = json.load(f)
            else:
                self._cache = {}
        except Exception:
            self._cache = {}
        
        self._cache_time = now
        return self._cache
    
    def get(self, flag_name: str, default: Any = None) -> Any:
        """Get a feature flag value."""
        config = self._load_config()
        
        # Check for flag in config root or under "feature_flags" key
        if flag_name in config:
            return config[flag_name]
        
        flags = config.get("feature_flags", {})
        if flag_name in flags:
            return flags[flag_name]
        
        # Return provided default or our defaults
        if default is not None:
            return default
        return self.DEFAULT_FLAGS.get(flag_name)
    
    def is_agentic_enabled(self) -> bool:
        """Check if new agentic core should be used."""
        return bool(self.get("use_agentic_core", False))
    
    def set(self, flag_name: str, value: Any) -> bool:
        """Set a feature flag value."""
        try:
            config = self._load_config()
            
            if "feature_flags" not in config:
                config["feature_flags"] = {}
            
            config["feature_flags"][flag_name] = value
            
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2)
            
            self._cache = config
            self._cache_time = time.time()
            
            return True
        except Exception:
            return False


# Factory function
def create_route_handler(
    project_root: str,
    relay_dir: str,
    llm_caller: Optional[Callable] = None,
    chats_dir: Optional[str] = None
) -> AgentRouteHandler:
    """Create a new AgentRouteHandler instance."""
    return AgentRouteHandler(
        project_root=project_root,
        relay_dir=relay_dir,
        llm_caller=llm_caller,
        chats_dir=chats_dir
    )


def get_feature_flags(relay_dir: str) -> FeatureFlags:
    """Get feature flags instance."""
    return FeatureFlags(relay_dir)
