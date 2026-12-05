"""
Chat Handler
============
Full request-handling pipeline for a single agentic chat turn.

# ANTI-MONOLITH: EXEMPT — handle_chat_async is a sequential setup pipeline;
# each initialization step feeds the next (session -> history -> loop -> tick).
# Artificial module splits would scatter tightly-coupled locals across files
# and obscure the request lifecycle. Extraction stops at this level.

Extracted from server.engine.routes._handle_chat_async in Phase A2 Step 4.

Public API:
    handle_chat_async(handler, request) -> AsyncGenerator[str, None]
        Full async generator that sets up session, chat history, AgentLoop,
        fires the first tick, drains the queue, and delegates to
        run_tick_loop() + finalize_turn().
"""

from __future__ import annotations

import asyncio
import mimetypes
import re
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncGenerator, Dict, List, Optional
from uuid import uuid4

from server.core import AgentState
from server.core.state_schema import ToolCall, ToolResult
from server.engine.agent_request import AgentRequest, SSEEvent
from server.engine.context import create_context_aggregator
from server.engine.llm_bridge import create_llm_callback
from server.engine.loop import create_agent_loop
from server.engine.tools import create_tool_executor
from server.engine.debug_logger import get_debug_logger
from server.engine.checkpoint_orchestrator import CheckpointOrchestrator
from server.engine.context_engine import load_raw_chat_history
from server.engine.context_stats import estimate_chat_tokens
from server.engine.relay_state import set_relay_enabled as _live_relay_set
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr
from server.engine.metrics_logger import TurnMetricsCollector, append_turn_metrics
from server.engine.prompt_mode_runtime import resolve_effective_prompt_version
from server.engine.heartbeat.stream_context import merge_stream_context
from server.engine.tool_boundary_persistence import get_durable_staging_area, persist_partial_turn_draft
from server.engine.stream_accumulator import clear_streaming_accumulator
from server.engine.stream_handler_context import StreamHandlerContext, build_sse_sender
from server.engine.tick_loop import run_tick_loop
from server.engine.turn_finalizer import finalize_turn

if TYPE_CHECKING:
    from server.engine.routes import AgentRouteHandler


async def handle_chat_async(
    handler: "AgentRouteHandler",
    request: AgentRequest,
) -> AsyncGenerator[str, None]:
    """
    Async implementation of chat handling.

    Yields SSE events as the AgentLoop processes the request.

    Phase A2 Step 3: Setup block is preserved verbatim. After the first tick
    the body delegates to run_tick_loop() and finalize_turn() via ctx.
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
            aggregator = create_context_aggregator(str(handler.project_root))
            context = aggregator.build_context(
                prompt=request.message,
                active_file=request.active_file,
                cursor_line=request.cursor_line,
                include_structure=request.include_tree
            )

        # Phase D: Get or create session for this chat (enables persistence)
        session = handler.session_manager.get_or_create_session_for_chat(
            chat_file=request.chat_file,
            project_path=str(handler.project_root),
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
                    handler.session_manager.save_session(session)
        except Exception:
            pass

        # Phase Ghost-2: Start session tracking & Log User Message
        if handler.memory_store:
            try:
                handler.memory_store.start_session(str(actual_session_id))
                handler.memory_store.log_message(
                    session_id=str(actual_session_id),
                    role="system" if request.heartbeat_injected_message else "user",
                    content=request.message,
                    agent_name="Heartbeat" if request.heartbeat_injected_message else "User"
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
                    full_path = (handler.project_root / rel).resolve()
                    # Security: must be within project root
                    if not str(full_path).startswith(str(handler.project_root)):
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
            handler.session_manager.update_session(actual_session_id)
        elif session.current_state == AgentState.IDLE:
            # Session is already IDLE - leave it IDLE for AgentLoop.start() to transition
            print(f" [Routes] Session {actual_session_id} is IDLE - ready for start()")
        else:
            # Other states (PLANNING, OBSERVING, ERROR) - reset to IDLE for a clean start()
            print(f" [SessionManager] Resetting session {actual_session_id} from {session.current_state.value} to IDLE")
            heartbeat_metadata = dict(getattr(session, 'metadata', None) or {})
            heartbeat_runtime_session_id = str(heartbeat_metadata.get("heartbeat_runtime_session_id") or "").strip()
            heartbeat_resume_after_user_turn = heartbeat_metadata.get("heartbeat_resume_after_user_turn") is True
            heartbeat_preempt_requested = heartbeat_metadata.get("heartbeat_preempt_requested") is True
            if heartbeat_runtime_session_id and not (heartbeat_resume_after_user_turn or heartbeat_preempt_requested):
                heartbeat_error = "Heartbeat runtime is active on this chat. Please wait for the current operation to complete or stop Heartbeat mode first."
                yield SSEEvent("error", {
                    "error": heartbeat_error,
                    "message": heartbeat_error,
                    "heartbeat_active": True,
                    "heartbeat_runtime_session_id": heartbeat_runtime_session_id,
                }).to_sse()
                return
            try:
                handler.session_manager.transition_to(
                    actual_session_id,
                    AgentState.IDLE,
                    "[FORCE RESET] New request in same chat"
                )
            except Exception as reset_err:
                # Defense-in-depth: if direct→IDLE fails, route through ERROR→IDLE
                print(f"[SessionManager] Direct IDLE reset failed ({reset_err}), routing through ERROR")
                try:
                    handler.session_manager.transition_to(
                        actual_session_id, AgentState.ERROR,
                        f"[FORCE RESET] Intermediate error state: {reset_err}"
                    )
                    handler.session_manager.transition_to(
                        actual_session_id, AgentState.IDLE,
                        "[FORCE RESET] Recovery from error state"
                    )
                except Exception:
                    pass  # Session will be force-reset again at line 968
            # Re-fetch session after reset
            session = handler.session_manager.get_session(actual_session_id)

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
            session = handler.session_manager.update_session_agent(actual_session_id, request.agent_id)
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
                enforced_agent_config = handler.agent_manager.get_agent(session_agent_id)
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
            session = handler.session_manager.update_session_agent(actual_session_id, request.agent_id)
            # Emit meta-event for frontend
            yield SSEEvent("hot_swap", {
                "previous_agent": session_agent_id,
                "new_agent": request.agent_id,
                "message": f"Hot-swapping execution to {request.agent_id}..."
            }).to_sse()

        # Emit start event with actual session ID and CORRECT agent info
        # BUG 2 UI FIX: Frontend uses this to update the bubble label immediately
        # Name override for orchestra supervisor is applied later at the confirmed-session
        # path (loop.current_agent_name = supervisor name) — do NOT override here
        # unconditionally, as it causes SUPERVISOR label bleed in regular handoffs.
        _start_agent_name = request.agent_config.get('name') if request.agent_config else request.agent_id
        yield SSEEvent("start", merge_stream_context({
            "session_id": str(actual_session_id),
            "agent_id": request.agent_id,
            "agent_name": _start_agent_name,
            "timestamp": datetime.now().isoformat(),
            "user_message": "" if request.heartbeat_injected_message else request.message or "",
            "chat_file": request.chat_file or "",
        }, request.stream_context)).to_sse()

        # Phase A: Create LLM callback from agent config
        # PHASE 4 FIX: Resolve agent_id to config if not provided
        agent_config = handler._resolve_request_agent_config(request)
        request.agent_config = agent_config

        # T1.4 DIAGNOSTIC: Log web_search_enabled state at route level
        if agent_config:
            _params = agent_config.get('parameters', {}) if isinstance(agent_config, dict) else getattr(agent_config, 'parameters', {})
            _ws = _params.get('web_search_enabled') if _params else 'NO_PARAMS'
            print(f" [Routes T1.4] agent_id={request.agent_id}, web_search_enabled={_ws!r}, provider={agent_config.get('provider') if isinstance(agent_config, dict) else getattr(agent_config, 'provider', '?')}")

        llm_callback = handler._llm_caller  # Default to legacy caller

        # Create async queue for real-time streaming
        stream_queue = asyncio.Queue()

        # FIX Issue A: Capture the running event loop ONCE here (main thread)
        # so sse_sender can use it safely from ThreadPoolExecutor workers
        main_loop = asyncio.get_running_loop()

        if request.agent_config:
            # ════════════════════════════════════════════════════════════════
            # Phase A2 Step 3: Build StreamHandlerContext early so that
            # build_sse_sender() can wire ctx.accumulated_content_parts.
            # Fields not yet computed (loop, llm_callback, etc.) are filled in
            # below as they become available — ctx is mutable by reference.
            # T3.4: ApprovalPolicy derived from interaction_mode (authoritative).
            # ════════════════════════════════════════════════════════════════
            from server.engine.approval_policy import build_approval_policy
            _approval_policy = build_approval_policy(
                interaction_mode=request.interaction_mode or "code",
                overtime_auto_approve=getattr(request, "overtime_auto_approve", False),
            )
            ctx = StreamHandlerContext(
                request=request,
                actual_session_id=actual_session_id,
                session_manager=handler.session_manager,
                agent_manager=handler.agent_manager,
                project_root=handler.project_root,
                relay_dir=handler.relay_dir,
                chats_dir=handler.chats_dir,
                session=session,
                is_resumption=is_resumption,
                stream_queue=stream_queue,
                main_loop=main_loop,
                persister=handler._persister,
                metrics_collector=metrics_collector,
                heartbeat_handoff_registry=handler._heartbeat_handoff_registry,
                session_memory=handler.session_memory,
                memory_store=handler.memory_store,
                feature_flags=handler.feature_flags,
                chat_file=request.chat_file or "",
                auto_approve=_approval_policy.auto_approve_all,  # T3.4: derived from policy
                approval_policy=_approval_policy,
                start_time=start_time,
            )
            ctx.sse_sender = build_sse_sender(
                ctx,
                persist_draft_fn=lambda sid, cf, parts, aid, aname:
                    persist_partial_turn_draft(handler, sid, cf, parts, agent_id=aid, agent_name=aname)
            )
            # Convenience alias used throughout legacy setup code below
            sse_sender = ctx.sse_sender
            
            agent_model = request.agent_config.get("model", "gpt-5.1") if request.agent_config else "gpt-5.1"
            chat_file = request.chat_file or "default.json"
            chat_history_flat = handler._load_chat_history_legacy(request.chat_file) if request.chat_file else []
            chat_history = chat_history_flat
            # P0: TOKEN SHREDDING (History Truncation)
            # ════════════════════════════════════════════════════════════════
            # T1.5: COMPACTION PIPELINE (replaces inline checkpoint logic)
            # Orchestrator handles: threshold check, memory flush, SRE manifest,
            # adaptive token-based windowing, emergency truncation at 95%.
            # ════════════════════════════════════════════════════════════════
            orchestrator = None      # M2 Fix: Explicit sentinel (replaces 'in dir()' check)
            raw_chat_tokens = None   # Default for chats with <=2 messages (compaction skipped)
            if chat_history_flat and len(chat_history_flat) > 2:
                try:
                    workspace_path = str(handler.project_root)
                    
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
                        _raw_msgs = load_raw_chat_history(
                            chat_file,
                            workspace_dir=handler._workspace_dir,
                            chats_dir=str(handler.chats_dir),
                            relay_dir=str(handler.relay_dir),
                        )
                        if _raw_msgs:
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
                        orchestrator.token_monitor.update(chat_history_flat)
                    
                    # T1.5 C1-Fix: Create a temporary flush callback for
                    # memory flush before the main LLM callback is created.
                    # This uses the same agent config to invoke the active model.
                    _flush_callback = None
                    try:
                        _flush_callback = await create_llm_callback(
                            agent_config=request.agent_config,
                            relay_dir=str(handler.relay_dir),
                            project_root=str(handler.project_root),
                            send_event=None,  # Silent — no SSE during flush
                            chat_history=[],   # Flush doesn't need chat history
                            chat_file=request.chat_file or "default.json",
                            prompt_context_overrides=request.prompt_context_overrides,
                        )
                    except Exception as _flush_err:
                        print(f"⚠️ [T1.5] Flush callback creation failed (flush will be skipped): {_flush_err}")

                    # Run compaction pipeline (check + flush + SRE + rebuild)
                    compaction_result = await orchestrator.check_and_act(
                        messages=chat_history_flat,
                        send_event=sse_sender,
                        llm_callback=_flush_callback,
                        raw_chat_tokens=raw_chat_tokens,
                        target_model=agent_model,
                    )
                    
                    if compaction_result.compacted:
                        chat_history_flat = compaction_result.messages
                        orchestrator.token_monitor.reset()
                        print(f" [T1.5] Compacted: {compaction_result.tokens_saved:,} tokens saved, "
                              f"stage={compaction_result.stage_reached}, "
                              f"{compaction_result.duration_ms}ms")
                except Exception as e:
                    # Non-fatal: Fall back to full history if orchestrator fails
                    print(f" [T1.5] Orchestrator failed (using full history): {e}")

            if request.chat_file:
                if request.history_override is not None:
                    chat_history = request.history_override
                else:
                    tiered_history_result = handler._build_tiered_chat_history(
                        chat_file=chat_file,
                        agent_model=agent_model,
                        active_file=request.active_file,
                        session=session,
                    )
                    chat_history = tiered_history_result.messages
                    if orchestrator:
                        orchestrator.token_monitor.reset()
                        orchestrator.token_monitor.update(chat_history)
                        orchestrator.token_monitor.reset()  # Clear any signals from recompute
                        orchestrator.token_monitor._baseline_snapshot = orchestrator.token_monitor._accumulated_tokens
                        print(
                            f"🧠 [T8.2] Tiered history built: msgs={len(chat_history)} "
                            f"turns={tiered_history_result.report.get('visible_turn_count', 0)} "
                            f"tier1={len(tiered_history_result.tier1_turn_ids)} "
                            f"tier2={len(tiered_history_result.tier2_turn_ids)} "
                            f"tier3={len(tiered_history_result.tier3_turn_ids)} "
                            f"tokens={tiered_history_result.history_tokens}"
                        )
            else:
                chat_history = []
            
            # Create LLM callback using the bridge, passing chat history
            # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
            llm_callback = await create_llm_callback(
                agent_config=request.agent_config,
                relay_dir=str(handler.relay_dir),
                project_root=str(handler.project_root),
                send_event=sse_sender,
                chat_history=chat_history,
                chat_file=request.chat_file or "default.json",
                prompt_context_overrides=request.prompt_context_overrides,
            )
            print(f" [Routes] LLM Bridge callback created for {request.agent_config.get('name', 'AI')} with {len(chat_history)} history messages")
            # Interaction Mode: propagate frontend mode to bridge for tool filtering + system prompt hint
            if hasattr(llm_callback, '_bridge'):
                llm_callback._bridge._interaction_mode = request.interaction_mode
                print(f"⚙️ [Routes] Interaction mode set on bridge: {request.interaction_mode}")
                # Orchestra supervisor: bypass V2 prompt, use doctrine as sole system prompt
                if request.system_prompt_override:
                    llm_callback._bridge._system_prompt_override = request.system_prompt_override
                    print(f"📋 [Routes] System prompt override set ({len(request.system_prompt_override)} chars) — V2 prompt bypassed")

        # Create AgentLoop with the LLM callback
        
        # PHASE 7.5 FIX: Session-Aware Tool Execution
        # Create a bound wrapper that injects the current session_id into every tool call.
        # This ensures SessionMemory logs events to the correct session buffer.
        # GHOST-9: Create per-chat isolated tool executor
        # Phase 29: Create per-session staging area for staged file changes
        _p29_staging = get_durable_staging_area(
            relay_dir=str(handler.relay_dir),
            session_id=str(actual_session_id),
            project_root=handler.project_root,
            checkpoint_manager=_p29_get_ckpt_mgr(str(handler.project_root)),
            session_memory=handler.session_memory,
        )
        _p29_per_tool_accepted = []  # BUG-14: Track per-tool auto-accepted records for chat JSON patching
        chat_tool_executor = create_tool_executor(
            project_root=str(handler.project_root),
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
                s = handler.session_manager.get_session(actual_session_id)
                meta = getattr(s, 'metadata', None) or {}
                mid = mid or meta.get('turn_message_id')
                if not mid:
                    mid = f"msg_{uuid4().hex[:12]}"
                    meta = dict(meta)
                    meta['turn_message_id'] = mid
                    s = s.model_copy(update={"metadata": meta, "updated_at": datetime.now()})
                    handler.session_manager.save_session(s)
            except Exception:
                pass

            result = await chat_tool_executor.execute(
                tool_call=tool_call,
                message_id=mid,
                session_id=str(actual_session_id)
            )
            # Per-tool auto-accept: when auto_approve is active, accept each
            # staged change immediately after tool execution so the file is
            # written to disk before the next tick. This prevents the frontend
            # from showing Confirm/Reject buttons for autonomous modes and
            # keeps all tool calls within a single unbroken response segment.
            if _approval_policy.auto_approve_all and _p29_staging.get_pending_count() > 0:
                try:
                    _pta_accepted, _pta_undo, _pta_undo_cid, _pta_records, _pta_errors = _p29_staging.accept_all_with_metadata()
                    if _pta_accepted > 0:
                        _pta_files = [r.get("filepath", "") for r in _pta_records if r.get("filepath")]
                        print(f"⚡ [Phase 29.1] Per-tool auto-accept: {_pta_accepted} file(s) — {', '.join(_pta_files)}")
                        _p29_per_tool_accepted.extend(_pta_records)  # BUG-14: Track for chat JSON patching
                        sse_sender("staging_flush", {
                            "reason": "auto_pilot_per_tool",
                            "accepted_count": _pta_accepted,
                            "accepted_files": _pta_files,
                            "accepted_records": _pta_records,
                            "undo_map": _pta_undo,
                            "undo_map_by_call_id": _pta_undo_cid,
                            "error_count": len(_pta_errors),
                            "errors": _pta_errors,
                            "auto_accepted": True,
                        })
                except Exception as _pta_err:
                    print(f"⚠️ [Phase 29.1] Per-tool auto-accept failed (non-fatal): {_pta_err}")
            return result

        agent_loop = create_agent_loop(
            session_id=actual_session_id,
            session_manager=handler.session_manager,
            session_memory=handler.session_memory,
            llm_callback=llm_callback,
            tool_executor=bound_tool_executor,
            send_event=sse_sender,
            auto_approve=_approval_policy.auto_approve_all,  # T3.4: policy-authoritative, not raw request flag
            code_tracker_state=getattr(session, 'code_tracker_state', None),  # Bug 4 Fix: Hydrate tracker
            vfs_cache_state=getattr(session, 'vfs_cache_state', None),  # Phase 9.4.2: Hydrate VFS cache
            project_root=handler.project_root,  # Phase 9.4.3: For relative path resolution
            feature_flags=handler.feature_flags  # Phase 03.01.A
        )
        loop = agent_loop  # Alias: all downstream code uses 'loop'

        # ── Phase A2 Step 3: Fill remaining ctx fields now that loop exists ──
        ctx.loop = loop
        ctx.llm_callback = llm_callback
        ctx.agent_model = agent_model if 'agent_model' in dir() else "gpt-5.1"
        # _p29_per_tool_accepted already shared by reference via ctx field
        # Update loop.send_event to the ctx-wired sse_sender
        loop.send_event = ctx.sse_sender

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
        _live_relay_set(str(handler.project_root), request.relay_enabled)  # Phase 29 Bug Fix: Seed live relay state

        # ════════════════════════════════════════════════════════════════
        # HEARTBEAT HANDOFF CONTRACT: Return-to-Sender + Chain Restriction
        # In heartbeat mode, after a handoff target finishes, control
        # returns to the heartbeat agent.  Chain handoffs from the target
        # are blocked (single-depth only).
        # ════════════════════════════════════════════════════════════════
        _hb_is_heartbeat = request.heartbeat_injected_message
        _hb_original_agent_id = request.heartbeat_agent_id or request.agent_id
        _hb_saved_state = None  # Populated on first forward handoff
        _hb_handoff_count = 0   # BUG-HB-1: Safety counter for multi-handoff
        _HB_MAX_HANDOFFS = 10   # BUG-HB-1: Cap to prevent infinite handoff loops

        # ── Registry restore: recover heartbeat context from a prior handler ──
        # If a previous handler died mid-handoff and wrote the owner's state
        # to the registry, restore it here so chain-block / return-to-sender
        # fire correctly even across handler boundaries.
        # Consume the registry entry atomically: pop it immediately so that
        # once the owner's return turn completes normally, the entry is gone.
        # If this tick needs to re-enter heartbeat (next handoff / return-to-sender),
        # handoff_executor.py or return_to_sender.py will write it back.
        # Leaving a stale entry causes every subsequent foreground request on this
        # chat_file to incorrectly inherit heartbeat mode (BUG: auto-accept leak).
        _hb_registry_entry = handler._heartbeat_handoff_registry.pop(request.chat_file, None)
        if _hb_registry_entry:
            _hb_is_heartbeat = True
            _hb_saved_state = _hb_registry_entry["saved_state"]
            _hb_original_agent_id = _hb_registry_entry["original_agent_id"]
            print(
                f" [Heartbeat Registry] Consumed owner state for {request.chat_file}: "
                f"owner={_hb_saved_state.get('agent_name')} ({_hb_original_agent_id}), "
                f"current_request_agent={request.agent_id}"
            )

        if _hb_is_heartbeat:
            loop._heartbeat_mode = True
            loop._heartbeat_original_agent_id = _hb_original_agent_id

        # ── Phase A2 Step 3: Populate heartbeat fields into ctx ───────────
        ctx._hb_is_heartbeat = bool(_hb_is_heartbeat)
        ctx._hb_saved_state = _hb_saved_state
        ctx._hb_handoff_count = _hb_handoff_count
        ctx._HB_MAX_HANDOFFS = _HB_MAX_HANDOFFS
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 6: PROMPT VERSION SESSION PERSISTENCE (A/B Testing)
        # - Resumption: reuse session's stored prompt_version (sticky)
        # - Override: use request.prompt_version if allowed by config
        # - Default: use config default, fallback to 'v1'
        # ════════════════════════════════════════════════════════════════
        # Ensure session has metadata dict
        if not hasattr(session, 'metadata') or session.metadata is None:
            session.metadata = {}
        decision = resolve_effective_prompt_version(
            requested_prompt_version=request.prompt_version,
            session_prompt_version=session.metadata.get('prompt_version'),
            is_resumption=is_resumption,
            feature_flags=handler.feature_flags,
        )
        effective_prompt_version = decision.effective_prompt_version
        prompt_version_source = decision.source
        if prompt_version_source == 'session':
            print(f"📋 [Phase 6] Resumption - using session prompt_version: {effective_prompt_version}")
        else:
            print(f"📋 [Phase 6] Fresh request - prompt_version: {effective_prompt_version} (source: {prompt_version_source})")
        
        # Persist to session metadata (invariant B: stickiness across ticks)
        session.metadata['prompt_version'] = effective_prompt_version
        session.metadata['prompt_version_source'] = prompt_version_source
        
        # Pass effective version to loop
        loop.prompt_version = effective_prompt_version
        ctx.effective_prompt_version = effective_prompt_version  # Phase A2 Step 3: wire into ctx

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
            debug_logger = get_debug_logger(str(handler.relay_dir))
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
                current_session = handler.session_manager.get_session(actual_session_id)
                if current_session and current_session.current_state != AgentState.IDLE:
                    handler.session_manager.transition_to(
                        actual_session_id,
                        AgentState.IDLE,
                        "[FORCE RESET] Preparing for AgentLoop.start()"
                    )
            except Exception:
                pass

            try:
                current_session = handler.session_manager.get_session(actual_session_id)
                meta = getattr(current_session, 'metadata', None) or {}
                meta = dict(meta)
                meta['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                current_session = current_session.model_copy(update={
                    "metadata": meta,
                    "updated_at": datetime.now(),
                })
                handler.session_manager.save_session(current_session)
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
                 _rs = handler.session_manager.get_session(actual_session_id)
                 _ltr = getattr(_rs, 'last_tool_result', None)
                 if _ltr and not getattr(_ltr, 'success', True):
                     # Rejection detected — new message needed
                     _rm = dict(getattr(_rs, 'metadata', None) or {})
                     _rm['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                     _rs = _rs.model_copy(update={"metadata": _rm, "updated_at": datetime.now()})
                     handler.session_manager.save_session(_rs)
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
        
        ctx.result = llm_task.result()

        # ── Phase A2 Step 3: Max-ticks computation ────────────────────────
        # PHASE 9.9.4: MAX TICKS IS USER-CONFIGURABLE
        # Default behavior is effectively unlimited (10000) unless the user
        # explicitly enables an override in relay/config.json.
        try:
            user_override = bool(handler.feature_flags.get("agentic_max_ticks_user_override", False))
            enabled = bool(handler.feature_flags.get("agentic_max_ticks_enabled", True))
            configured = handler.feature_flags.get("agentic_max_ticks", 10000)
            configured_int = int(configured) if configured is not None else 10000
        except Exception:
            user_override = False
            enabled = True
            configured_int = 10000

        base_limit = configured_int if user_override else 10000

        # If disabled, use a very large number instead of infinity to keep comparisons simple.
        max_ticks = 1000000 if not enabled else max(1, min(base_limit, 1000000))

        # ── Main tick loop ────────────────────────────────────────────────
        async for event in run_tick_loop(ctx, max_ticks, chat_history_flat, raw_chat_tokens, orchestrator):
            yield event

        # ── Turn finalization ─────────────────────────────────────────────
        async for event in finalize_turn(ctx, max_ticks, chat_history_flat, raw_chat_tokens, orchestrator):
            yield event

        # Expose ctx.full_response for the except handler locals check
        full_response = ctx.full_response

    except asyncio.CancelledError:
        print(f"🛑 [Routes] Client disconnected. Cancelling active LLM task. (asyncio.CancelledError)", flush=True)
        if 'llm_task' in locals() and llm_task and not llm_task.done():
            llm_task.cancel()
        if 'tick_task' in locals() and tick_task and not tick_task.done():
            tick_task.cancel()
        if 'ghost_exec_task' in locals() and ghost_exec_task and not ghost_exec_task.done():
            ghost_exec_task.cancel()
        raise
        
    except Exception as e:
        import traceback
        print(f"❌ [Routes OUTER EXCEPT] _handle_chat_async FATAL: {type(e).__name__}: {e}", flush=True)
        traceback.print_exc()
        # PHASE 9.5: Log fatal error to debug file
        try:
            debug_logger = get_debug_logger(str(handler.relay_dir))
            debug_logger.log_error("CHAT_HANDLER_ERROR", str(e), fatal=True)
            debug_logger.end_session(result_type="ERROR")
        except:
            pass
        yield SSEEvent("error", {
            "message": str(e),
            "traceback": traceback.format_exc()
        }).to_sse()
        yield SSEEvent("done", merge_stream_context({
            "full_response": full_response,
            "error": str(e)
        }, request.stream_context)).to_sse()
        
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
            append_turn_metrics(str(handler.relay_dir), str(actual_session_id) if 'actual_session_id' in dir() else "unknown", turn_metrics)
        except Exception:
            pass  # Non-fatal — already in error handler

