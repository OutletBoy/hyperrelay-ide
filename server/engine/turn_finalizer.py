"""
Turn Finalizer
==============
Post-loop processing: graceful max-tick handling, ghost hunter, Phase 29.1
auto-accept, turn save, VFS dehydration, completion event, heartbeat resume,
metrics reporting.

Extracted from server.engine.routes _handle_chat_async in Phase A2 Step 3.

Public API:
    finalize_turn(ctx, max_ticks, chat_history_flat, raw_chat_tokens,
                  orchestrator) -> AsyncGenerator[str, None]
        Yields SSE event strings. Mutates ctx.full_response, ctx._mid_turn_saved, etc.
"""
from __future__ import annotations
import asyncio, time, json
from typing import TYPE_CHECKING, AsyncGenerator, Any, Optional, Dict, List
if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext

from server.core import AgentState
from server.engine.loop import TickResult
from server.engine.agent_request import SSEEvent
from server.engine.chat_persister import ChatPersister
from server.engine.stream_accumulator import clear_streaming_accumulator
from server.engine.heartbeat.stream_context import merge_stream_context
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr
from server.engine.tool_boundary_persistence import get_durable_staging_area
from server.engine.debug_logger import get_debug_logger
from server.engine.metrics_logger import append_turn_metrics
from server.engine.prompt_diff import diff_reports as _diff_reports, summarize_diff as _summarize_diff
from server.engine.heartbeat import get_heartbeat_service
from server.engine.heartbeat.runtime_control import resume_after_user_turn
from datetime import datetime


async def finalize_turn(
    ctx: "StreamHandlerContext",
    max_ticks: int,
    chat_history_flat: list,
    raw_chat_tokens: Any,
    orchestrator: Any,
) -> AsyncGenerator[str, None]:
    """
    Post-loop turn finalization.
    Yields SSE strings. Mutates ctx.full_response, ctx._mid_turn_saved, etc.
    """
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.9.3: GRACEFUL MAX-TICK EXIT
    # If we exited the loop due to max_ticks, inject a meaningful
    # error message instead of letting RC-2 SYNTHESIS create a cryptic log.
    # ════════════════════════════════════════════════════════════════
    if ctx.tick_count >= max_ticks:
        print(f"[Routes] Agent exhausted max_ticks ({max_ticks}) - injecting graceful exit message")
        current_agent_name = ctx.loop.current_agent_name or (ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI')

        # FIX: PRESERVE accumulated work, don't discard it!
        # Get any work that was already accumulated in the session
        session_before_limit = ctx.session_manager.get_session(ctx.actual_session_id)
        accumulated_work = []
        if session_before_limit and session_before_limit.last_response:
            if isinstance(session_before_limit.last_response, list):
                accumulated_work = session_before_limit.last_response.copy()
            elif isinstance(session_before_limit.last_response, str) and session_before_limit.last_response.strip():
                accumulated_work = session_before_limit.last_response

        # If session.last_response isn't populated yet (common with very low max_ticks),
        # fall back to the live loop buffers (same strategy used for TOOL_APPROVAL partial saves).
        if not accumulated_work:
            try:
                if ctx.loop and hasattr(ctx.loop, 'content_parts') and ctx.loop.content_parts:
                    accumulated_work.extend(ctx.loop.content_parts)
                    print(f"[Routes] Max-ticks preservation: captured {len(ctx.loop.content_parts)} loop content parts")

                if ctx.loop and hasattr(ctx.loop, '_answer_fragments') and ctx.loop._answer_fragments:
                    combined_text = "".join(ctx.loop._answer_fragments).strip()
                    if combined_text:
                        accumulated_work.append({"type": "text", "text": combined_text})
                        print(f"[Routes] Max-ticks preservation: captured {len(ctx.loop._answer_fragments)} answer fragments")

                if (not accumulated_work) and ctx.loop and hasattr(ctx.loop, '_turn_context_buffer') and ctx.loop._turn_context_buffer:
                    accumulated_work.extend(ChatPersister.normalize_turn_buffer(ctx.loop._turn_context_buffer))
                    print(f"[Routes] Max-ticks preservation: captured {len(ctx.loop._turn_context_buffer)} turn buffer items (normalized to content-parts)")
            except Exception as e:
                print(f"[Routes] Max-ticks preservation failed: {e}")

        # Append the safety limit message to any existing work
        safety_message = {
            "type": "text",
            "text": f"**Safety Limit Reached**\n\nI ({current_agent_name}) used {max_ticks} iterations without completing the task. This usually means:\n- The task is very complex and needs to be broken into smaller steps\n- I may be stuck in a retry loop\n\nPlease review the work done so far and provide guidance on how to proceed."
        }

        if accumulated_work:
            accumulated_work.append(safety_message)
            ctx.full_response = accumulated_work
            print(f"[Routes] Preserved {len(accumulated_work)-1} content items + safety message")
        else:
            ctx.full_response = [safety_message]
            print(f"[Routes] No accumulated work found - only safety message")

        yield SSEEvent("warning", {
            "type": "max_ticks_reached",
            "ticks": ctx.tick_count,
            "agent": current_agent_name,
            "message": f"Agent used all {max_ticks} iterations"
        }).to_sse()

    # Get final session state
    session = ctx.session_manager.get_session(ctx.actual_session_id)

    # Get full response from session (already streamed in real-time above)
    # Prefer last_response when present; otherwise fall back to the
    # last_tool_result output so that pure tool runs (e.g. terminal
    # commands) still produce a canonical chat message.
    if session:
        # PHASE 2.5: Fix - Properly handle structured content (list) vs text (str)
        # IMPORTANT: If ctx.full_response already has content (e.g. max-tick safety append),
        # do not overwrite it from session.last_response.
        if (not ctx.full_response) and session.last_response:
            # Check if it's a non-empty list or a non-empty string
            if isinstance(session.last_response, list):
                if len(session.last_response) > 0:
                    ctx.full_response = session.last_response
            elif isinstance(session.last_response, str):
                if session.last_response.strip():
                    ctx.full_response = session.last_response

        # Fallback: if the session did not populate last_response (common around approvals
        # or tool-only turns), hydrate from the live loop buffers so we don't lose
        # tool_use/tool_result parts (critical for frontend widgets).
        if not ctx.full_response:
            try:
                if ctx.loop and hasattr(ctx.loop, 'content_parts') and ctx.loop.content_parts:
                    ctx.full_response = list(ctx.loop.content_parts)
                    print(f"[Routes] Hydrated full_response from loop.content_parts ({len(ctx.loop.content_parts)} parts)")

                if (not ctx.full_response) and ctx.loop and hasattr(ctx.loop, '_answer_fragments') and ctx.loop._answer_fragments:
                    combined_text = "".join(ctx.loop._answer_fragments).strip()
                    if combined_text:
                        ctx.full_response = [{"type": "text", "text": combined_text}]
                        print(f"[Routes] Hydrated full_response from loop._answer_fragments ({len(ctx.loop._answer_fragments)} fragments)")

                if (not ctx.full_response) and ctx.loop and hasattr(ctx.loop, '_turn_context_buffer') and ctx.loop._turn_context_buffer:
                    ctx.full_response = ChatPersister.normalize_turn_buffer(ctx.loop._turn_context_buffer)
                    print(f"[Routes] Hydrated full_response from loop._turn_context_buffer ({len(ctx.loop._turn_context_buffer)} items, normalized to content-parts)")
            except Exception as e:
                print(f"[Routes] Failed hydrating from loop buffers: {e}")

        # ════════════════════════════════════════════════════════════════
        # PHASE 03.01.D: CANONICALIZE TOOL EVENTS BEFORE GHOST HUNTER
        # ════════════════════════════════════════════════════════════════
        # Prune orphan/duplicate tool_use blocks before Ghost Hunter sees them.
        # This prevents Ghost Hunter from chasing persistence artifacts.
        if isinstance(ctx.full_response, list):
            session_state = session.current_state.value if session else ""
            pending_tool_id = session.pending_tool.id if (session and session.pending_tool) else None
            ctx.full_response = ctx.persister.canonicalize_tool_events(
                ctx.full_response,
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
    if ctx.result == TickResult.HANDOFF:
        print(f"[GHOST HUNTER] Skipping - handoff in progress (state={session.current_state.value if session else 'UNKNOWN'})")
    else:
        # Phase 9.4.8: Ghost Hunter - Check for missed tool calls
        # In streaming mode, sometimes tools are extracted but the tick doesn't fire
        # This loop ensures we don't leave tools in limbo
        ghost_hunt_iterations = 0
        max_ghost_hunts = 3
        handled_ghost_tool_ids = set()

        # NOTE: stream_queue is used by ghost hunter force-ticks; pull from ctx
        stream_queue = ctx.stream_queue

        while ghost_hunt_iterations < max_ghost_hunts:
            ghost_hunt_iterations += 1

            # REFRESH SESSION: Crucial to see state changes from previous ticks
            session = ctx.session_manager.get_session(ctx.actual_session_id)
            if not session:
                break

            ghost_tool_detected = False
            ghost_tools: set = set()

            # Check for orphaned tool_use parts in ctx.full_response
            if isinstance(ctx.full_response, list):
                tool_use_ids = set()
                tool_result_ids = set()

                for part in ctx.full_response:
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
                    print(f"[GHOST HUNTER] Iter {ghost_hunt_iterations}: Detected {len(ghost_tools)} ghost tool(s): {ghost_tools}")

            # PHASE 03.01.D: Restrict Ghost Hunter revival from IDLE (strong form)
            # If we're IDLE and there is no real pending_tool, do NOT hydrate one
            # from orphan tool_use parts. Those are persistence/streaming artifacts.
            if session.current_state == AgentState.IDLE and ctx.feature_flags.get("p3_01_ghost_hunter_no_revive_after_idle"):
                if ghost_tools and not session.pending_tool:
                    print(f"[GHOST HUNTER] Skipping IDLE orphan hydration - no pending_tool (ghost_tools={len(ghost_tools)})")
                    break

            # Also check session.pending_tool - if a tool is pending, it hasn't executed yet
            if session.pending_tool:
                ghost_tool_detected = True
                print(f"[GHOST HUNTER] Iter {ghost_hunt_iterations}: Session has pending tool: {session.pending_tool.tool}")

            # If no ghost tools, we're done hunting
            if not ghost_tool_detected:
                if ghost_hunt_iterations > 1:
                    print(f"[GHOST HUNTER] All ghost tools executed after {ghost_hunt_iterations - 1} hunt(s)")
                break

            print(f"[GHOST HUNTER] Forcing tick to execute ghost tools...")

            # HYDRATION: If we have ghost tools but NO pending_tool, we MUST hydrate it
            if ghost_tools and not session.pending_tool:
                # Find the tool definition
                ghost_tool_def = None
                if isinstance(ctx.full_response, list):
                    for part in ctx.full_response:
                        _part_id = part.get('id')
                        if part.get('type') == 'tool_use' and _part_id and _part_id in ghost_tools:
                            ghost_tool_def = part
                            break

                if ghost_tool_def:
                    from server.core.state_schema import ToolCall
                    tool_call = ToolCall(
                        tool=ghost_tool_def.get('name', ghost_tool_def.get('tool')),
                        params=ghost_tool_def.get('parameters', ghost_tool_def.get('params', {})),
                        id=ghost_tool_def.get('id')
                    )
                    print(f"[GHOST HUNTER] Hydrating pending tool: {tool_call.tool}")
                    ctx.session_manager.set_pending_tool(ctx.actual_session_id, tool_call)
                    # Mark as handled
                    handled_ghost_tool_ids.add(tool_call.id)
                    # Refresh session again to get the pending_tool set
                    session = ctx.session_manager.get_session(ctx.actual_session_id)
                else:
                    print(f"[GHOST HUNTER] Failed to find definition for ghost tool IDs: {ghost_tools} - Aborting hunt")
                    break

            elif session.pending_tool:
                # If tool was already pending, mark it as handled to avoid loops (though pending_tool should clear on success)
                if session.pending_tool.id:
                    handled_ghost_tool_ids.add(session.pending_tool.id)

            # TRANSITION LOGIC
            if session.current_state == AgentState.IDLE:
                # PHASE 03.01.D: Restrict Ghost Hunter revival from IDLE
                # Only revive if there's a REAL pending_tool (server scheduled it)
                # Don't revive just because ctx.full_response has orphan tool_use parts
                if ctx.feature_flags.get("p3_01_ghost_hunter_no_revive_after_idle"):
                    if not session.pending_tool:
                        print(f"[GHOST HUNTER] Skipping IDLE revival - no pending_tool (orphan tool_use in response)")
                        break

                # PHASE 9.9 FIX: GHOST HUNTER REVIVAL
                print(f"[GHOST HUNTER] Reviving session from IDLE to process ghost tools...")
                ctx.session_manager.transition_to(
                    ctx.actual_session_id,
                    AgentState.THINKING,
                    "Ghost Hunter: Reviving for pending tools"
                )
                ctx.session_manager.transition_to(
                    ctx.actual_session_id,
                    AgentState.EXECUTING,
                    "Ghost Hunter: Forcing tool execution"
                )

            elif session.current_state == AgentState.OBSERVING:
                # Valid transition: OBSERVING -> EXECUTING (processing next tool)
                print(f"[GHOST HUNTER] Promoting OBSERVING -> EXECUTING for next tool...")
                ctx.session_manager.transition_to(
                    ctx.actual_session_id,
                    AgentState.EXECUTING,
                    "Ghost Hunter: Forcing next tool execution"
                )

            elif session.can_transition_to(AgentState.EXECUTING):
                # Generic valid transition
                ctx.session_manager.transition_to(
                    ctx.actual_session_id,
                    AgentState.EXECUTING,
                    "Ghost Hunter: Forcing tool execution"
                )
            else:
                # Invalid transition (e.g. ERROR -> EXECUTING)
                print(f"[GHOST HUNTER] Invalid transition from {session.current_state.value} to EXECUTING - skipping")
                break

            # FORCE TICK
            try:
                # FIX: Refresh session to get latest state (EXECUTING)
                session = ctx.session_manager.get_session(ctx.actual_session_id)

                # FIX: Pass the SESSION OBJECT, not the ID
                # PHASE 9.9.3: Ghost Streaming - Run as task to drain events (e.g. tool_start) immediately
                # This prevents "Released in-flight lock" timeouts on frontend
                ghost_exec_task = asyncio.create_task(ctx.loop._tick_executing(session))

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
                print(f"[GHOST HUNTER] Post-execution tick result: {tick_result}")
                if tick_result == list:
                    pass
            except Exception as e:
                print(f"[GHOST HUNTER] Crash during forced tick: {e}")
                import traceback
                traceback.print_exc()
                break
            # Execute tick to process the pending tool
            tick_task = asyncio.create_task(ctx.loop.tick())
            while not tick_task.done():
                try:
                    # Wait for queue event with timeout
                    event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                    yield event
                except asyncio.TimeoutError:
                    await asyncio.sleep(0.01)

            # Drain any remaining events
            while not stream_queue.empty():
                try:
                    yield stream_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

            ghost_result = tick_task.result()
            print(f"[GHOST HUNTER] Post-execution tick result: {ghost_result}")

            # Refresh session and ctx.full_response after ghost tool execution
            session = ctx.session_manager.get_session(ctx.actual_session_id)
            if session and session.last_response:
                if isinstance(session.last_response, list) and len(session.last_response) > 0:
                    ctx.full_response = session.last_response
                elif isinstance(session.last_response, str) and session.last_response.strip():
                    ctx.full_response = session.last_response

            # Loop will continue to check for more ghost tools

    # ════════════════════════════════════════════════════════════════
    # END GHOST HUNTER
    # ════════════════════════════════════════════════════════════════

    # ════════════════════════════════════════════════════════════════
    # PHASE 29.1: AUTO-ACCEPT ON NORMAL TURN COMPLETION
    # Fires when EITHER:
    #   (a) Auto-Pilot is ON (request.auto_approve), OR
    #   (b) This session had at least one handoff (ctx._p29_had_handoff)
    #       — the final agent in a chain must also auto-accept for
    #       consistency; intermediate handoffs already auto-accepted.
    # Invariant C: Never fires on stop/abort — UNLESS auto_approve is
    # active (Heartbeat / Auto mode).  In auto mode, "stop" means
    # "halt further generation", NOT "reject already-staged patches".
    # Skipped if relay guard already saved (that path has its own logic).
    # ════════════════════════════════════════════════════════════════
    _p29_autopilot_flushed = False
    _p29_policy_auto = (ctx.approval_policy.auto_approve_all if ctx.approval_policy else ctx.request.auto_approve)
    if (_p29_policy_auto or ctx._p29_had_handoff) and not ctx._relay_guard_saved:
        _p29_stop_check = False
        try:
            _p29_s = ctx.session_manager.get_session(ctx.actual_session_id)
            _p29_m = getattr(_p29_s, 'metadata', None) or {}
            _p29_stop_check = (_p29_m.get('stop_persisted') is True) or (_p29_m.get('stop_requested') is True)
        except Exception:
            _p29_stop_check = False

        # Heartbeat/auto override: still flush staged files on stop
        if _p29_stop_check and _p29_policy_auto:
            print(f"[Phase 29.1] auto_approve ON -- overriding stop check to flush staged files")
            _p29_stop_check = False

        if not _p29_stop_check:
            try:
                _p29_ap_staging = get_durable_staging_area(
                    relay_dir=str(ctx.relay_dir),
                    session_id=str(ctx.actual_session_id),
                    project_root=ctx.project_root,
                    checkpoint_manager=_p29_get_ckpt_mgr(str(ctx.project_root)),
                    session_memory=ctx.session_memory,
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
                    _p29_reason = "handoff_chain_completion" if (ctx._p29_had_handoff and not _p29_policy_auto) else "auto_pilot"
                    print(f"[Phase 29.1] Auto-accept ({_p29_reason}): {_ap_accepted}/{_p29_ap_pending} files"
                          f" ({len(_ap_errors)} errors)")
                    yield SSEEvent("staging_flush", merge_stream_context({
                        "reason": _p29_reason,
                        "accepted_count": _ap_accepted,
                        "accepted_files": _ap_accepted_files,
                        "accepted_records": _ap_accepted_records,
                        "undo_map": _ap_undo_map,
                        "undo_map_by_call_id": _ap_undo_map_by_call_id,
                        "error_count": len(_ap_errors),
                        "errors": _ap_errors,
                        "from_agent": ctx.loop.current_agent_name if ctx.loop else "AI",
                        "auto_accepted": True,  # Always True — this block only runs in auto/handoff modes
                    }, ctx.request.stream_context)).to_sse()
                    if _ap_errors:
                        print(f"[Phase 29.1] Auto-pilot auto-accept errors: {_ap_errors}")
            except Exception as _p29_ap_err:
                print(f"[Phase 29.1] Auto-pilot auto-accept failed (non-fatal): {_p29_ap_err}")

    # CRITICAL: Save AI response BEFORE emitting done event
    # The frontend fetches /api/history immediately on done, so the save must complete first
    save_id, save_content = None, None  # Phase 29: Initialize before conditional blocks
    pin_extraction_result = None
    planner_was_noop = False
    planner_persistence_plan = None
    planner_decision = None
    planner_done_response = ctx.full_response
    if ctx._relay_guard_saved and ctx.full_response:
        save_content = ctx.full_response  # Relay guard already persisted; wire content to done event
    print(f"[Routes DEBUG] full_response length: {len(ctx.full_response) if ctx.full_response else 0}")
    print(f"[Routes DEBUG] session.last_response: {session.last_response[:50] if session and session.last_response else 'EMPTY'}")
    if ctx.full_response and ctx.request.chat_file:
        skip_save = False
        try:
            # PHASE 39: Re-read session to get latest metadata (handle_stop may have updated)
            session = ctx.session_manager.get_session(ctx.actual_session_id) or session
            meta = getattr(session, 'metadata', None) or {}
            # Skip if stop already persisted OR if stop was requested (let handle_stop persist instead)
            skip_save = (meta.get('stop_persisted') is True) or (meta.get('stop_requested') is True)
        except Exception:
            skip_save = False

        if skip_save:
            print(f"[Routes] Skipping normal save (stop_requested/persisted) for chat_file={ctx.request.chat_file}")
            save_id, save_content = None, None
            ctx.full_response = ""

    if ctx.full_response and ctx.request.chat_file and not ctx._relay_guard_saved and not ctx._mid_turn_saved:
        # PHASE 9.6: IDENTITY THEFT FIX
        # Use the CURRENT executing agent's identity from the loop, not the stale request
        # This ensures each agent in a relay chain gets proper attribution
        actual_agent_id = ctx.loop.current_agent_id if (ctx.loop and ctx.loop.current_agent_id) else (ctx.request.agent_id or 'unknown')
        actual_agent_name = ctx.loop.current_agent_name if (ctx.loop and ctx.loop.current_agent_name) else (ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI')
        print(f"[Routes DEBUG] Saving to chat_file={ctx.request.chat_file}, agent={actual_agent_name}")

        # PHASE 03.01.C: Validate tool events before persistence
        if isinstance(ctx.full_response, list):
            ctx.persister.validate_tool_events(ctx.full_response, str(ctx.actual_session_id), ctx.request.chat_file)

        message_id_override = None
        try:
            meta = getattr(session, 'metadata', None) or {}
            message_id_override = meta.get('turn_message_id')
        except Exception:
            message_id_override = None

        # ── OVERTIME HOOK (Phase B) ──────────────────────────────────────────────────────────
        # Wire: await overtime_runtime.on_agent_complete(ctx.chat_file, agent_slug, artifacts)
        # Condition: only when overtime_runtime is not None and return-to-sender fired
        # ─────────────────────────────────────────────────────────────────────────────────────
        save_id, save_content = ctx.persister.save_ai_response_to_chat(
            chat_file=ctx.request.chat_file,
            response=ctx.full_response,
            agent_id=actual_agent_id,
            agent_name=actual_agent_name,
            message_id=message_id_override,
        )

        # ── BUG-14 FIX: Patch chat JSON staged flags for per-tool auto-accepted records ──
        # Per-tool auto-accept (Phase 29.1) writes files to disk during streaming,
        # but the chat JSON still has staged=true on the tool_result entries because
        # the response is only saved here at end-of-turn. Patch the saved chat JSON
        # to set staged=false so pollHistory/page-refresh renders widgets correctly.
        if save_id and ctx._p29_per_tool_accepted:
            try:
                _pta_call_ids = [r.get('call_id') for r in ctx._p29_per_tool_accepted if r.get('call_id')]
                if _pta_call_ids:
                    _pta_id_set = set(_pta_call_ids)
                    _pta_meta = {r['call_id']: r for r in ctx._p29_per_tool_accepted if r.get('call_id')}
                    chat_path = ctx.persister.chats_dir / ctx.request.chat_file
                    if chat_path.exists():
                        with open(chat_path, 'r', encoding='utf-8-sig') as f:
                            _pta_history = json.load(f)
                        _pta_patched = False
                        for msg in _pta_history:
                            content = msg.get('content')
                            if not isinstance(content, list):
                                continue
                            for part in content:
                                if not isinstance(part, dict) or part.get('type') != 'tool_result':
                                    continue
                                cid = part.get('tool_use_id', '')
                                if cid and cid in _pta_id_set and part.get('staged'):
                                    part['staged'] = False
                                    _pta_rec_meta = _pta_meta.get(cid, {})
                                    if _pta_rec_meta.get('resolved_path'):
                                        part['accepted_resolved_path'] = _pta_rec_meta['resolved_path']
                                    if _pta_rec_meta.get('checkpoint_msg_id'):
                                        part['accepted_checkpoint_msg_id'] = _pta_rec_meta['checkpoint_msg_id']
                                    _pta_patched = True
                        if _pta_patched:
                            with open(chat_path, 'w', encoding='utf-8') as f:
                                json.dump(_pta_history, f, indent=2)
                            print(f"[BUG-14] Patched {len(_pta_id_set)} staged flag(s) -> false in {ctx.request.chat_file}")
            except Exception as _pta_patch_err:
                print(f"[BUG-14] Chat staged flag patch failed (non-fatal): {_pta_patch_err}")

        # PROMPT 3: Persist relay-blocked events for UI transparency.
        # If relay is disabled and the model emitted handoff tags, we record them
        # as UI-only system events (do not inject into LLM prompt history).
        try:
            ignored = getattr(ctx.loop, '_ignored_handoff_tags', None) or []
            if save_id and not ctx.request.relay_enabled and ignored:
                for slug in ignored:
                    if not slug:
                        continue
                    ctx.persister.append_system_event_to_chat(
                        chat_file=ctx.request.chat_file,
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
        if save_id and ctx.memory_store:
            try:
                # Extract text content
                text_content = ""
                response_for_logging = save_content if save_content is not None else planner_done_response
                if isinstance(response_for_logging, str):
                    text_content = response_for_logging
                elif isinstance(response_for_logging, list):
                    text_content = " ".join([p.get('text', '') for p in response_for_logging if p.get('type') == 'text'])

                file_paths = []
                if ctx.loop and hasattr(ctx.loop, '_code_tracker') and ctx.loop._code_tracker:
                    file_paths = list(ctx.loop._code_tracker.edited_files | ctx.loop._code_tracker.viewed_files)

                ctx.memory_store.log_message(
                    session_id=str(ctx.actual_session_id),
                    role="assistant",
                    content=text_content,
                    agent_name=actual_agent_name,
                    file_paths=file_paths
                )
            except Exception as e:
                print(f"[Ghost] Failed to log AI response: {e}")
    else:
        print(f"[Routes DEBUG] NOT saving: full_response empty={not ctx.full_response}, chat_file={ctx.request.chat_file}")
        save_id, save_content = None, None

    # ════════════════════════════════════════════════════════════════
    # PHASE 9.4.2: VFS CACHE DEHYDRATION
    # Persist VFS Shadow Cache state to session for next request
    # ════════════════════════════════════════════════════════════════
    if ctx.loop and hasattr(ctx.loop, '_code_tracker'):
        try:
            session.code_tracker_state = ctx.loop._code_tracker.to_dict()
            session.vfs_cache_state = ctx.loop._code_tracker.get_vfs_cache_state()
            ctx.session_manager.save_session(session)
            cache_count = len(session.vfs_cache_state) if session.vfs_cache_state else 0
            print(f"[VFS] Dehydrated {cache_count} cached files to session state")
        except Exception as e:
            print(f"[VFS] Failed to dehydrate cache state: {e}")

    # Emit completion (after save so frontend history fetch gets the AI response)

    # STOP PERSISTENCE FIX: Clean up streaming accumulator on normal completion
    # This prevents memory leaks and ensures stale data doesn't persist
    try:
        clear_streaming_accumulator(str(ctx.actual_session_id))
    except Exception:
        pass

    duration_ms = int((time.time() - ctx.start_time) * 1000)
    done_metadata = {}
    yield SSEEvent("done", merge_stream_context({
        "full_response": ctx.full_response,
        "full_content": save_content,
        "duration_ms": duration_ms,
        "ticks": ctx.tick_count,
        "final_state": session.current_state.value if session else "UNKNOWN",
        # PHASE 9.6: Include actual agent identity for frontend cross-reference
        "agent_id": actual_agent_id if 'actual_agent_id' in dir() else (ctx.request.agent_id or "unknown"),
        "agent_name": actual_agent_name if 'actual_agent_name' in dir() else "AI",
        **done_metadata,
    }, ctx.request.stream_context)).to_sse()
    try:
        from server.routes.shared_state import state as _shared_route_state
        _resume_service = get_heartbeat_service(
            project_root=str(ctx.project_root),
            relay_dir=str(ctx.relay_dir),
            chats_dir=str(ctx.chats_dir),
            route_handler_factory=_shared_route_state.create_route_handler,
        )
        resume_after_user_turn(_resume_service, chat_file=ctx.request.chat_file or "default.json")
    except Exception:
        pass

    # PHASE 9.5: End debug session
    try:
        debug_logger = get_debug_logger(str(ctx.relay_dir))
        debug_logger.log_info(f"Session completed in {duration_ms}ms, {ctx.tick_count} ticks")
        debug_logger.end_session(result_type="COMPLETE")
    except Exception:
        pass  # Non-fatal

    # Phase 9: Emit turn metrics (success path)
    try:
        # Capture token stats from bridge if available
        bridge_ref = getattr(ctx.llm_callback, '_bridge', None) if ctx.llm_callback else None
        if bridge_ref and getattr(bridge_ref, '_last_token_stats', None):
            token_stats = dict(bridge_ref._last_token_stats)
            token_stats['base_prompt_tokens'] = getattr(bridge_ref, '_last_base_prompt_tokens', 0)
            ctx.metrics_collector.set_token_stats(token_stats)

        turn_metrics = ctx.metrics_collector.build_turn_metrics(
            session_id=str(ctx.actual_session_id),
            turn_id=datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
            agent_id=actual_agent_id if 'actual_agent_id' in dir() else (ctx.request.agent_id or "unknown"),
            agent_name=actual_agent_name if 'actual_agent_name' in dir() else "AI",
            provider=ctx.request.agent_config.get('provider', 'unknown') if ctx.request.agent_config else 'unknown',
            model=ctx.request.agent_config.get('model', 'unknown') if ctx.request.agent_config else 'unknown',
            prompt_version=ctx.effective_prompt_version,
            request_start_ts=ctx.start_time,
            request_end_ts=time.time(),
            result_type="complete",
        )
        metrics_path = append_turn_metrics(str(ctx.relay_dir), str(ctx.actual_session_id), turn_metrics)
        if metrics_path:
            print(f"[Phase 9] Metrics emitted: {turn_metrics['tool_calls']} tools, "
                  f"{turn_metrics['total_duration_ms']}ms, TTFT={turn_metrics['time_to_first_token_ms']}ms")
    except Exception as e:
        print(f"[Phase 9] Metrics emission failed (non-fatal): {e}")

    # Phase 10: Persist prompt report hashes + compute cross-turn diff
    try:
        bridge_ref = getattr(ctx.llm_callback, '_bridge', None) if ctx.llm_callback else None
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
            print(f"[Phase 10] Prompt diff: {diff_summary}")

            # Persist current report for next turn's diff
            if not hasattr(session, 'metadata') or session.metadata is None:
                session = session.model_copy(update={"metadata": {}})
            meta = dict(session.metadata)
            meta['last_prompt_report'] = report_summary
            session = session.model_copy(update={"metadata": meta, "updated_at": datetime.now()})
            ctx.session_manager.save_session(session)
    except Exception as e:
        print(f"[Phase 10] Prompt diff failed (non-fatal): {e}")
