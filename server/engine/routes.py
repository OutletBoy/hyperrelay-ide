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
from server.engine.context_stats import estimate_chat_tokens, get_baseline_overhead  # T1.6: Per-message estimation for trigger/wheel parity
from server.engine.context_engine import (
    build_runtime_history,
    build_tool_recall,
    get_latest_user_turn_id,
    load_raw_chat_history,
)
from server.engine.context_engine.search_runtime import index_saved_assistant_message, index_saved_system_event
from server.engine.relay_state import is_relay_enabled as _live_relay_check, set_relay_enabled as _live_relay_set  # Phase 29 Bug Fix: Live relay state
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr  # Phase 29: For staging checkpoint creation
from server.engine.metrics_logger import TurnMetricsCollector, append_turn_metrics  # Phase 9
from server.engine.prompt_diff import diff_reports as _diff_reports, summarize_diff as _summarize_diff  # Phase 10
from server.engine.prompt_mode_runtime import build_prompt_path_origin, resolve_effective_prompt_version
from server.engine.heartbeat import get_heartbeat_service, mark_chat_active, mark_chat_inactive
from server.engine.heartbeat.runtime_control import resume_after_user_turn
from server.engine.heartbeat.stream_context import extract_stream_context, merge_stream_context
from server.engine.tool_boundary_persistence import get_durable_staging_area, persist_partial_turn_draft
import threading


# ════════════════════════════════════════════════════════════════════════════
# Phase A2 Step 1 extractions — imported back with identical names
# ════════════════════════════════════════════════════════════════════════════
from server.engine.stream_accumulator import (
    update_streaming_accumulator,
    get_streaming_accumulator,
    clear_streaming_accumulator,
)
from server.engine.tool_recall_builder import (
    _tool_recall_fields,
    _attach_recall_to_result,
    _build_tool_recall_fields,
)


# Phase A2 Step 1: AgentRequest, SSEEvent, parse_agent_request extracted to agent_request.py
from server.engine.agent_request import AgentRequest, SSEEvent, parse_agent_request
# Phase A2 Step 1: FeatureFlags extracted to feature_flags.py
from server.engine.feature_flags import FeatureFlags, get_feature_flags
# Phase A2 Step 1: ChatHistoryLoader extracted to chat_history.py
from server.engine.chat_history import ChatHistoryLoader
# Phase A2 Step 2: Handler modules
from server.engine.chat_persister import ChatPersister
from server.engine.approval_handler import (
    handle_approve as _approval_handler_approve,
    handle_reject as _approval_handler_reject,
)
from server.engine.stop_handler import handle_stop as _stop_handler_stop
from server.engine.relay_trigger import RelayTriggerHandler
# Phase A2 Step 3: Tick loop modules
from server.engine.stream_handler_context import StreamHandlerContext, build_sse_sender
from server.engine.tick_loop import run_tick_loop
from server.engine.turn_finalizer import finalize_turn
# Phase A2 Step 4: Full chat handler extracted
from server.engine.chat_handler import handle_chat_async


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

    # ════════════════════════════════════════════════════════════════
    # HEARTBEAT HANDOFF STATE REGISTRY (CLASS-LEVEL)
    # Persists heartbeat owner state across handler boundaries.
    # Must be class-level because execute_handoff_beat creates NEW
    # handler instances via route_handler_factory — instance-level
    # registries would be empty on the new instance.
    # Keyed by chat_file → {saved_state, original_agent_id}.
    # ════════════════════════════════════════════════════════════════
    _heartbeat_handoff_registry: Dict[str, Dict] = {}
    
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
        self._workspace_dir = None  # Will be set dynamically; also synced to _history_loader.workspace_dir

        # Components
        self.session_manager = get_session_manager()
        self.event_bus = get_event_bus()
        self.session_memory = get_session_memory()
        self.agent_manager = get_agent_manager(str(self.relay_dir))
        self.feature_flags = get_feature_flags(str(self.relay_dir))

        # Phase A2 Step 1: chat history delegated to ChatHistoryLoader
        self._history_loader = ChatHistoryLoader(
            relay_dir=str(self.relay_dir),
            chats_dir=str(self.chats_dir),
            project_root=str(self.project_root),
            workspace_dir=self._workspace_dir,
        )

        # Phase A2 Step 2: persistence delegated to ChatPersister
        self._persister = ChatPersister(
            relay_dir=str(self.relay_dir),
            chats_dir=str(self.chats_dir),
            project_root=str(self.project_root),
            feature_flags=self.feature_flags,
            workspace_dir=self._workspace_dir,
        )
        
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
        
        # Phase A2 Step 2: relay trigger delegated to RelayTriggerHandler
        # (Owns _relayed_message_ids baton-lock internally)
        self._relay_trigger = RelayTriggerHandler(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            session_manager=self.session_manager,
            session_memory=self.session_memory,
            agent_manager=self.agent_manager,
            feature_flags=self.feature_flags,
            history_loader=self._history_loader,
            persister=self._persister,
        )
        # Keep _relayed_message_ids as a reference to the handler's set
        # so any legacy code that accessed it directly still works.
        self._relayed_message_ids = self._relay_trigger._relayed_message_ids

    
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
        
        # Signal heartbeat timer: non-heartbeat session is active on this chat
        _hb_chat_marked = False
        if not request.heartbeat_injected_message and request.chat_file:
            mark_chat_active(request.chat_file)
            _hb_chat_marked = True

        # Stream Broker: broadcast events to IDE subscribers (Telegram parity)
        broker = StreamBroker.get_instance()
        broker.set_active_stream(
            session_id=request_key,
            user_message="" if request.heartbeat_injected_message else request.message or "",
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
                        try:
                            from server.chatsync import note_sse_frame
                            note_sse_frame(request.chat_file or "", event)
                        except Exception:
                            pass
                        yield event
                    except StopAsyncIteration:
                        print(f"🔍 [Routes DEBUG] StopAsyncIteration after {event_count} events", flush=True)
                        break
                    except GeneratorExit:
                        # Phase 5 Fix: Client disconnected or Flask closed the
                        # generator. GeneratorExit is a BaseException, NOT an
                        # Exception — without this catch the async generator
                        # receives athrow(GeneratorExit) while mid-await and
                        # raises RuntimeError("generator didn't stop after
                        # athrow()"). Gracefully close the async generator.
                        print(f"🔌 [Routes] GeneratorExit caught after {event_count} events — client disconnected", flush=True)
                        try:
                            loop.run_until_complete(async_gen.aclose())
                        except Exception:
                            pass
                        return  # Cannot yield after GeneratorExit — must return
                    except Exception as inner_e:
                        import traceback
                        print(f"❌ [Routes] Inner error: {inner_e}", flush=True)
                        traceback.print_exc()  # <--- CRITICAL: Print full stack trace
                        err_event = SSEEvent("error", {"message": str(inner_e)}).to_sse()
                        broker.broadcast(err_event)
                        try:
                            from server.chatsync import note_sse_frame, TurnGate
                            note_sse_frame(request.chat_file or "", err_event)
                            TurnGate.get_instance().end(request.chat_file or "")
                        except Exception:
                            pass
                        yield err_event
                        break
            finally:
                # Gracefully close the async generator if still open
                try:
                    loop.run_until_complete(async_gen.aclose())
                except Exception:
                    pass
                print(f"🔍 [Routes DEBUG] Closing event loop", flush=True)
                loop.close()
                
        finally:
            # Safety net: broadcast a synthetic 'done' event to the broker
            # if the generator was closed before the async handler could emit one.
            # Without this, the frontend stays in streaming state indefinitely
            # when the generator is closed early (e.g. heartbeat early break,
            # client disconnect). Frontend onDone() is idempotent — duplicate
            # done events (from normal completion) are safely ignored because
            # extBubbleId is already null after the first done is processed.
            try:
                _cleanup_done = SSEEvent("done", {
                    "session_id": request_key,
                    "reason": "stream_cleanup",
                    "stream_source": "heartbeat" if request.heartbeat_injected_message else "",
                    "chat_file": request.chat_file or "",
                }).to_sse()
                broker.broadcast(_cleanup_done)
                try:
                    from server.chatsync import note_sse_frame
                    note_sse_frame(request.chat_file or "", _cleanup_done)
                except Exception:
                    pass
            except Exception:
                pass

            # Cleanup
            if _hb_chat_marked and request.chat_file:
                mark_chat_inactive(request.chat_file)
            broker.clear_active_stream()
            if request_key in self._active_requests:
                del self._active_requests[request_key]
            # Safety net: if this was a preempted Heartbeat chat, ensure the
            # runtime resumes even if the generator was killed by client
            # disconnect before reaching the in-generator resume_after_user_turn.
            try:
                from server.routes.shared_state import state as _shared_route_state
                _resume_svc = get_heartbeat_service(
                    project_root=str(self.project_root),
                    relay_dir=str(self.relay_dir),
                    chats_dir=str(self.chats_dir),
                    route_handler_factory=_shared_route_state.create_route_handler,
                )
                resume_after_user_turn(_resume_svc, chat_file=request.chat_file or "default.json")
            except Exception:
                pass

    def _resolve_request_agent_config(self, request: AgentRequest) -> Optional[Dict[str, Any]]:
        agent_config = request.agent_config
        if not agent_config and request.agent_id:
            agent = self.agent_manager.get_agent(request.agent_id)
            if agent:
                print(f" [Routes] Resolved agent '{request.agent_id}' from roster")
                agent_config = agent
            else:
                print(f" [Routes] Agent '{request.agent_id}' not found in roster")
        return agent_config

    def get_prompt_preflight(self, request_data: Dict[str, Any]) -> Dict[str, Any]:
        request = self._parse_request(request_data)
        request.agent_config = self._resolve_request_agent_config(request)
        session = self.session_manager.get_or_create_session_for_chat(
            chat_file=request.chat_file,
            project_path=str(self.project_root),
            active_file=request.active_file,
        )
        session_prompt_version = None
        if getattr(session, 'metadata', None):
            session_prompt_version = session.metadata.get('prompt_version')
        is_resumption = session.current_state in [AgentState.EXECUTING, AgentState.TOOL_APPROVAL, AgentState.THINKING]
        decision = resolve_effective_prompt_version(
            requested_prompt_version=request.prompt_version,
            session_prompt_version=session_prompt_version,
            is_resumption=is_resumption,
            feature_flags=self.feature_flags,
        )
        return {
            "request": request,
            "effective_prompt_version": decision.effective_prompt_version,
            "prompt_version_source": decision.source,
            "deprecated": decision.deprecated,
            "origin": build_prompt_path_origin(
                endpoint="/api/agent/v1/chat",
                prompt_version=decision.effective_prompt_version,
                source=decision.source,
            ),
        }

    async def _handle_chat_async(self, request: AgentRequest) -> AsyncGenerator[str, None]:
        """Delegates to chat_handler.handle_chat_async (Phase A2 Step 4)."""
        async for event in handle_chat_async(self, request):
            yield event

    def _parse_request(self, data: Dict[str, Any]) -> AgentRequest:
        """Parse raw request data into AgentRequest. Delegates to parse_agent_request (Phase A2 Step 1)."""
        return parse_agent_request(data)
    
    def handle_approve(self, session_id: str) -> Dict[str, Any]:
        """Delegates to approval_handler.handle_approve (Phase A2 Step 2)."""
        return _approval_handler_approve(self.session_manager, session_id)
    
    def handle_reject(self, session_id: str, reason: str = "User rejected") -> Dict[str, Any]:
        """Delegates to approval_handler.handle_reject (Phase A2 Step 2)."""
        return _approval_handler_reject(
            self.session_manager, str(self.project_root), self.chats_dir,
            session_id, reason,
        )
    
    def handle_stop(self, session_id: str, stop_reason: str = "user_stop", skip_persist: bool = False) -> Dict[str, Any]:
        """Delegates to stop_handler.handle_stop (Phase A2 Step 2)."""
        return _stop_handler_stop(
            self.session_manager, self._persister, self.agent_manager,
            session_id, stop_reason, skip_persist,
        )
    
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
        """Delegates to ChatPersister.validate_tool_events (Phase A2 Step 2)."""
        return self._persister.validate_tool_events(content_parts, session_id, chat_file)
    
    def _canonicalize_tool_events(
        self,
        content_parts: List[Dict],
        session_state: str = "",
        pending_tool_id: Optional[str] = None,
        preserve_orphans: bool = False,
    ) -> List[Dict]:
        """Delegates to ChatPersister.canonicalize_tool_events (Phase A2 Step 2)."""
        return self._persister.canonicalize_tool_events(
            content_parts, session_state, pending_tool_id, preserve_orphans
        )

    @staticmethod
    def _normalize_turn_buffer_to_content_parts(items):
        """Delegates to ChatPersister.normalize_turn_buffer (Phase A2 Step 2)."""
        return ChatPersister.normalize_turn_buffer(items)
    
    def _save_ai_response_to_chat(
        self,
        chat_file: str,
        response: Union[str, List[Dict[str, Any]]],
        agent_id: str,
        agent_name: str = "AI",
        metadata: Optional[Dict[str, Any]] = None,
        message_id: Optional[str] = None,
    ):
        """Delegates to ChatPersister.save_ai_response_to_chat (Phase A2 Step 2)."""
        return self._persister.save_ai_response_to_chat(
            chat_file=chat_file,
            response=response,
            agent_id=agent_id,
            agent_name=agent_name,
            metadata=metadata,
            message_id=message_id,
        )

    def _append_system_event_to_chat(
        self,
        chat_file: str,
        event_type: str,
        payload: Dict[str, Any],
    ) -> Optional[str]:
        """Delegates to ChatPersister.append_system_event_to_chat (Phase A2 Step 2)."""
        return self._persister.append_system_event_to_chat(chat_file, event_type, payload)
    
    def set_workspace_dir(self, workspace_dir: str):
        """Set the current workspace directory for chat file resolution."""
        self._workspace_dir = workspace_dir
        self._history_loader.workspace_dir = workspace_dir  # Phase A2 Step 1: keep loader in sync
        self._persister.workspace_dir = workspace_dir       # Phase A2 Step 2: keep persister in sync
    
    def _resolve_chat_path(self, chat_file: str) -> Path:
        """Delegates to ChatHistoryLoader (Phase A2 Step 1)."""
        return self._history_loader.resolve_chat_path(chat_file)

    def _load_chat_history(self, chat_file: str) -> list:
        """Delegates to ChatHistoryLoader (Phase A2 Step 1)."""
        return self._history_loader.load_chat_history(chat_file)

    def _build_tiered_chat_history(
        self,
        chat_file: str,
        *,
        agent_model: Optional[str] = None,
        active_file: Optional[str] = None,
        session: Optional[SessionSnapshot] = None,
        raw_messages: Optional[List[Dict[str, Any]]] = None,
    ):
        """Delegates to ChatHistoryLoader (Phase A2 Step 1)."""
        return self._history_loader.build_tiered_chat_history(
            chat_file,
            agent_model=agent_model,
            active_file=active_file,
            session=session,
            raw_messages=raw_messages,
        )

    def _load_chat_history_legacy(self, chat_file: str) -> list:
        """Delegates to ChatHistoryLoader (Phase A2 Step 1)."""
        return self._history_loader.load_chat_history_legacy(chat_file)


    def handle_relay_trigger(
        self,
        request_data: Dict[str, Any],
        send_headers_callback: Optional[Callable] = None,
    ) -> Generator[str, None, None]:
        """Delegates to RelayTriggerHandler.handle_relay_trigger (Phase A2 Step 2)."""
        yield from self._relay_trigger.handle_relay_trigger(request_data, send_headers_callback)

    async def _handle_relay_async(self, request_data: Dict[str, Any]):
        """Delegates to RelayTriggerHandler._handle_relay_async (Phase A2 Step 2)."""
        async for event in self._relay_trigger._handle_relay_async(request_data):
            yield event

    def _scan_for_relay_tag(self, text: str, agent_manager) -> Optional[str]:
        """Delegates to RelayTriggerHandler._scan_for_relay_tag (Phase A2 Step 2)."""
        return self._relay_trigger._scan_for_relay_tag(text, agent_manager)


# FeatureFlags class extracted to server.engine.feature_flags (Phase A2 Step 1)
# get_feature_flags() imported at top of file — all call-sites unchanged.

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


# get_feature_flags extracted to server.engine.feature_flags (Phase A2 Step 1)
# Imported at top of file — all call-sites unchanged.
