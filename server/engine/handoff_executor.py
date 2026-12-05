"""
Handoff Executor
================
Handles the HANDOFF tick result: resolves target agent, builds context,
swaps LLM callback, launches next tick.

Extracted from server.engine.routes _handle_chat_async in Phase A2 Step 3.

Public API:
    execute_handoff(ctx) -> AsyncGenerator[str, None]
"""
from __future__ import annotations

import asyncio
import difflib
import json
import time
from typing import TYPE_CHECKING, AsyncGenerator, Any, Optional, Dict, List
from uuid import uuid4
from datetime import datetime

if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext

from server.engine.loop import TickResult
from server.engine.agent_request import SSEEvent
from server.engine.llm_bridge import create_llm_callback
from server.engine.relay_state import is_relay_enabled as _live_relay_check
from server.engine.debug_logger import get_debug_logger
from server.engine.stream_accumulator import clear_streaming_accumulator
from server.core import AgentState
from server.core.locks import FileLockManager
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr
from server.engine.tool_boundary_persistence import get_durable_staging_area
from server.engine.handoff_context_builder import (
    _extract_text_from_content,
    build_handoff_context,
)


async def execute_handoff(ctx: "StreamHandlerContext") -> AsyncGenerator[str, None]:
    """
    Execute a HANDOFF. Mutates ctx.result and ctx.* flags. Yields SSE strings.
    Entry condition (checked by caller): ctx.result == TickResult.HANDOFF
    """
    # ════════════════════════════════════════════════════════════════
    # PHASE 29 BUG FIX: LIVE relay guard (replaces stale snapshot)
    # Previously checked request.relay_enabled — a snapshot from the
    # initial HTTP request. During multi-hop chains (A→B→C), toggling
    # relay OFF in the UI had no effect because the snapshot never
    # updated. Now checks the live relay state store, which the
    # frontend updates via POST /api/relay/state on every toggle.
    # ════════════════════════════════════════════════════════════════
    _relay_live = _live_relay_check(str(ctx.project_root))
    # Heartbeat bypass: heartbeat requests hardcode relayEnabled=True
    # (handoffs are a core heartbeat feature). The frontend's relay
    # toggle should NOT block heartbeat handoffs — it only controls
    # interactive chat relay. Without this, a race condition exists:
    # frontend POST /api/relay/state (enabled=false) can overwrite
    # the heartbeat's seed at line ~1200 and silently kill handoffs.
    if ctx._hb_is_heartbeat and not _relay_live:
        _relay_live = True
        print(f"\U0001fac0 [RELAY GUARD] Heartbeat bypass \u2014 relay forced ON for heartbeat handoff")
    if not _relay_live:
        print(f"\u26d4 [RELAY GUARD] Handoff to '{ctx.loop.handoff_slug}' blocked \u2014 relay disabled (live check)")
        # Also update loop's detection flag so future ticks don't detect new handoffs
        ctx.loop.relay_enabled = False

        # ════════════════════════════════════════════════════════════════
        # CRITICAL: Save the current agent's response BEFORE exiting.
        # Without this, the streamed text vanishes on pollHistory
        # because nothing was persisted to the chat file.
        # ════════════════════════════════════════════════════════════════
        _guard_session = ctx.session_manager.get_session(ctx.actual_session_id)
        if _guard_session and _guard_session.last_response:
            _guard_agent_id = ctx.loop.current_agent_id or ctx.request.agent_id or 'unknown'
            _guard_agent_name = ctx.loop.current_agent_name or (ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI')

            _guard_mid = None
            try:
                _guard_meta = getattr(_guard_session, 'metadata', None) or {}
                _guard_mid = _guard_meta.get('turn_message_id')
            except Exception:
                _guard_mid = None

            _guard_save_id, _guard_save_content = ctx.persister.save_ai_response_to_chat(
                chat_file=ctx.request.chat_file,
                response=_guard_session.last_response,
                agent_id=_guard_agent_id,
                agent_name=_guard_agent_name,
                message_id=_guard_mid
            )
            if _guard_save_id:
                ctx.full_response = _guard_save_content or _guard_session.last_response
                ctx._relay_guard_saved = True  # Prevent post-loop double-save
                ctx._mid_turn_saved = True
                print(f"\U0001f4be [RELAY GUARD] Saved blocked agent's response (id={_guard_save_id})")

                # Record the blocked handoff as a system event for UI transparency
                try:
                    ctx.persister.append_system_event_to_chat(
                        chat_file=ctx.request.chat_file,
                        event_type="relay",
                        payload={
                            "relay_action": "blocked",
                            "from_agent": _guard_agent_name,
                            "from_agent_id": _guard_agent_id,
                            "to_slug": ctx.loop.handoff_slug,
                            "relay_tag": f"[!{ctx.loop.handoff_slug}]",
                            "reason": "relay_disabled_live",
                            "trigger_message_id": _guard_save_id,
                        }
                    )
                except Exception:
                    pass
            else:
                print(f"\u26a0\ufe0f [RELAY GUARD] Failed to save blocked agent's response")
        else:
            print(f"\u26a0\ufe0f [RELAY GUARD] No response to save (session empty)")

        ctx.result = TickResult.DONE
        return

    # ════════════════════════════════════════════════════════════════
    # T6.8c FIX 1: SELF-HANDOFF GUARD (IDE Agentic Path)
    # Prevents A→A loops. The Telegram relay path (line ~4056) has
    # this guard, but it was missing from the agentic loop HANDOFF
    # handler — causing infinite self-summon loops in Semi-Auto/Auto.
    # ════════════════════════════════════════════════════════════════
    _current_slug = (ctx.loop.current_agent_slug or '').lower().strip()
    _target_slug = (ctx.loop.handoff_slug or '').lower().strip()
    if _current_slug and _target_slug and _current_slug == _target_slug:
        print(f"\u26d4 [SELF-HANDOFF GUARD] {_current_slug} tried to summon itself \u2014 blocking")
        yield SSEEvent("warning", {
            "type": "self_handoff_blocked",
            "message": f"Agent '{ctx.loop.handoff_slug}' cannot hand off to itself. Ignoring handoff request.",
            "source_slug": ctx.loop.current_agent_slug,
            "target_slug": ctx.loop.handoff_slug
        }).to_sse()

        _sh_session = ctx.session_manager.get_session(ctx.actual_session_id)
        if _sh_session and _sh_session.last_response:
            _sh_agent_id = ctx.loop.current_agent_id or ctx.request.agent_id or 'unknown'
            _sh_agent_name = ctx.loop.current_agent_name or (ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI')
            _sh_mid = None
            try:
                _sh_meta = getattr(_sh_session, 'metadata', None) or {}
                _sh_mid = _sh_meta.get('turn_message_id')
            except Exception:
                _sh_mid = None

            _sh_save_id, _sh_save_content = ctx.persister.save_ai_response_to_chat(
                chat_file=ctx.request.chat_file,
                response=_sh_session.last_response,
                agent_id=_sh_agent_id,
                agent_name=_sh_agent_name,
                message_id=_sh_mid
            )
            if _sh_save_id:
                ctx.full_response = _sh_save_content or _sh_session.last_response
                ctx._relay_guard_saved = True
                print(f"\U0001f4be [SELF-HANDOFF GUARD] Saved blocked agent's response (id={_sh_save_id})")

        ctx.result = TickResult.DONE
        return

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
        for _part in getattr(ctx.loop, '_content_part_fragments', []):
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
        print(f"\u26a0\ufe0f [TOOL STATUS] {_fail_count}/{_total_count} tool(s) failed \u2014 error context injected into handoff to '{ctx.loop.handoff_slug}'")
        yield SSEEvent("warning", {
            "type": "tool_error_handoff_warning",
            "message": f"{_fail_count} tool(s) failed \u2014 error context injected into handoff to '{ctx.loop.handoff_slug}'.",
            "target_slug": ctx.loop.handoff_slug,
            "tool_status_report": _server_tool_status_report
        }).to_sse()

    print(f"\U0001f504 [Routes] Processing HANDOFF to slug: {ctx.loop.handoff_slug}")

    # 1. Force save of the "I'm handing off" message to disk
    # This ensures the chat history is up-to-date for the NEXT agent to read
    session = ctx.session_manager.get_session(ctx.actual_session_id)
    save_success = False
    response_message_id = None
    if session and session.last_response:
        # ════════════════════════════════════════════════════════════════
        # BUG 1a FIX: Use CURRENT agent (loop.current_agent_*) not request agent
        # request.agent_id is the ORIGINAL sender; loop.current_agent_id
        # is updated after each handoff to reflect the CURRENT speaker.
        # ════════════════════════════════════════════════════════════════
        current_agent_id = ctx.loop.current_agent_id or ctx.request.agent_id or 'unknown'
        current_agent_name = ctx.loop.current_agent_name or (ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI')

        message_id_override = None
        try:
            meta = getattr(session, 'metadata', None) or {}
            message_id_override = meta.get('turn_message_id')
        except Exception:
            message_id_override = None

        response_message_id, _ = ctx.persister.save_ai_response_to_chat(
            chat_file=ctx.request.chat_file,
            response=session.last_response,
            agent_id=current_agent_id,
            agent_name=current_agent_name,
            message_id=message_id_override
        )
        save_success = bool(response_message_id)
        ctx._mid_turn_saved = True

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
                "handoff_to": ctx.loop.handoff_slug,
                "full_content": session.last_response
            }).to_sse()
            print(f"\U0001f514 [Routes] Emitted agent_done for {current_agent_name} (handoff to {ctx.loop.handoff_slug})")

            # ════════════════════════════════════════════════════════════════
            # BUG 1b FIX: RESET response buffers for the NEXT agent
            # This prevents the new agent from inheriting the old agent's text
            # which caused "identity theft" / content duplication bugs.
            # ════════════════════════════════════════════════════════════════
            ctx.full_response = ""  # Reset local accumulator
            session.last_response = ""  # Reset session buffer
            ctx._mid_turn_saved = False  # BUG-RELAY-1: Reset so the NEXT agent's final response can be persisted
            print(f"\U0001f9f9 [Routes] Reset response buffers after handoff")

            # ════════════════════════════════════════════════════════════════
            # BUG 4 FIX: SYNC CODE TRACKER to session before handoff
            # Ensures each agent's file interaction history is persisted
            # before the chime plays (data safety if browser closes)
            # ════════════════════════════════════════════════════════════════
            if hasattr(ctx.loop, '_code_tracker') and ctx.loop._code_tracker:
                session.code_tracker_state = ctx.loop._code_tracker.to_dict()
                ctx.session_manager.update_session(session.session_id)
                print(f"\U0001f4be [Routes] Synced code tracker ({len(ctx.loop._code_tracker.edited_files)} edits, {len(ctx.loop._code_tracker.viewed_files)} views)")

            try:
                refreshed = ctx.session_manager.get_session(ctx.actual_session_id)
                meta = getattr(refreshed, 'metadata', None) or {}
                meta = dict(meta)
                meta['turn_message_id'] = f"msg_{uuid4().hex[:12]}"
                refreshed = refreshed.model_copy(update={
                    "metadata": meta,
                    "updated_at": datetime.now(),
                })
                ctx.session_manager.save_session(refreshed)
            except Exception:
                pass

    ctx._p29_had_handoff = True  # Phase 29.1: At least one handoff in this chain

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
        _p29_handoff_staging = get_durable_staging_area(
            relay_dir=str(ctx.relay_dir),
            session_id=str(ctx.actual_session_id),
            project_root=ctx.project_root,
            checkpoint_manager=_p29_get_ckpt_mgr(str(ctx.project_root)),
            session_memory=ctx.session_memory,
        )
        # BUG 27 FIX: Check stop_requested before handoff auto-accept.
        # Without this guard, files could be written to disk even after
        # the user clicked Stop/Reject All (race condition).
        _p29_handoff_stop = False
        try:
            _p29_hs = ctx.session_manager.get_session(ctx.actual_session_id)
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
            print(f"\U0001f4cb [Phase 29.1] Handoff auto-accept: {_accepted}/{_p29_pending} files"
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
                "from_agent": ctx.loop.current_agent_name or "Unknown",
                "to_slug": ctx.loop.handoff_slug,
            }).to_sse()
            if _errors:
                print(f"\u26a0\ufe0f [Phase 29.1] Auto-accept errors: {_errors}")
    except Exception as _p29_err:
        print(f"\u26a0\ufe0f [Phase 29.1] Handoff auto-accept failed (non-fatal): {_p29_err}")

    # 2. Resolve Target Agent (CASE-AGNOSTIC)
    # Normalize to lowercase immediately - bulletproof parser
    target_slug = ctx.loop.handoff_slug.lower().strip()

    try:
        from_agent_name = ctx.loop.current_agent_name or "Unknown"
        from_agent_id = ctx.loop.current_agent_id or "unknown"
        ctx.persister.append_system_event_to_chat(
            chat_file=ctx.request.chat_file,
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
    agents = ctx.agent_manager.list_agents(redact_keys=False)  # Get full config
    target_agent = next((a for a in agents if a.get('slug', '').lower() == target_slug), None)

    if not target_agent:
        print(f"\u274c [Routes] Invalid handoff slug: {target_slug}")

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
            print(f"\u2705 [Routes] The Bouncer Auto-Corrected '{target_slug}' -> '{best_agent['slug']}'")
            target_slug = best_agent['slug']
            target_agent = best_agent

            # Inject Hidden Nudge
            nudge_msg = f"SYSTEM: You used an invalid tag format '[!{ctx.loop.handoff_slug}]'. I have corrected it to [!{target_slug}], but please use the exact SUMMON TAG next time."

            system_nudge = {
                "role": "system",
                "content": nudge_msg
            }

            _nudge_path = ctx.persister.chats_dir / ctx.request.chat_file
            with FileLockManager.lock(str(_nudge_path)):
                with open(_nudge_path, 'r+', encoding='utf-8') as f:
                    hist = json.load(f)
                    hist.append(system_nudge)
                    f.seek(0)
                    json.dump(hist, f, indent=2)
                    f.truncate()
        else:
            # Genuine failure - Stop
            print("\u26d4 [Routes] The Bouncer found NO match. Aborting.")
            yield SSEEvent("error", {
                "error": "Invalid Summon Tag",
                "details": f"Slug '{target_slug}' not found and no close match."
            }).to_sse()
            ctx.result = TickResult.COMPLETE
            return

    # PROCEED with (possibly corrected) target_agent
    if target_agent:
        print(f"\u2705 [Routes] Handoff Target: {target_agent['name']} ({target_agent['model']})")

        # 3. SEMANTIC DEDUPLICATION (LOOP PROTECTION)
        # Check if this agent just repeated what the previous agent said.
        _chat_path = ctx.persister.chats_dir / ctx.request.chat_file
        try:
            with open(_chat_path, 'r', encoding='utf-8-sig') as f:
                new_history = json.load(f)
        except Exception:
            new_history = []
        if len(new_history) >= 2:
            current_content = new_history[-1].get('content', '')
            # Find last assistant message that is NOT the current one
            previous_content = ""
            for text_msg in reversed(new_history[:-1]):
                if text_msg.get('role') == 'assistant':
                    previous_content = text_msg.get('content', '')
                    break

            if previous_content:
                current_text = _extract_text_from_content(current_content)
                previous_text = _extract_text_from_content(previous_content)
                similarity = difflib.SequenceMatcher(None, current_text, previous_text).ratio()
                print(f"\U0001f50d [Routes] Loop Check: Similarity = {similarity:.2f}")

                if similarity > 0.8:
                    print(f"\u26d4 [Routes] INFINITE LOOP DETECTED. Similarity {similarity:.2f} > 0.8. Aborting Relay.")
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
                    _loop_msg_path = ctx.persister.chats_dir / ctx.request.chat_file
                    with FileLockManager.lock(str(_loop_msg_path)):
                        with open(_loop_msg_path, 'r+', encoding='utf-8') as f:
                            hist = json.load(f)
                            hist.append(loop_msg)
                            f.seek(0)
                            json.dump(hist, f, indent=2)
                            f.truncate()

                    ctx.result = TickResult.COMPLETE
                    return

        # 4. Emit Handoff Event (Frontend UI Update)
        try:
            from_agent_name = ctx.loop.current_agent_name or "Unknown"
            from_agent_id = ctx.loop.current_agent_id or "unknown"
            ctx.persister.append_system_event_to_chat(
                chat_file=ctx.request.chat_file,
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
            debug_logger = get_debug_logger(str(ctx.relay_dir))
            from_agent = ctx.loop.current_agent_name or "Unknown"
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
        try:
            with open(_chat_path, 'r', encoding='utf-8-sig') as f:
                new_history = json.load(f)
        except Exception:
            new_history = []

        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.2: Content-Part Text Extraction (Turn 8 Fix)
        # When content is a Content-Part array (list), we MUST extract
        # only text parts. Using content[:100] on an array serializes
        # tool IDs and thoughts, causing identity contamination.
        # ════════════════════════════════════════════════════════════════
        # Build summary using text extraction (not raw content slicing)
        history_summary = "\\n".join([
            f"{msg.get('author', msg.get('role', 'unknown'))}: {_extract_text_from_content(msg.get('content', ''))}"
            for msg in new_history[-5:]
        ])
        original_context = f"Original Request: {ctx.request.message}"
        if _server_tool_status_report:
            original_context += f"\n\n{_server_tool_status_report}"

        relay_message = ctx.agent_manager.build_relay_message(
            target_agent_name=target_agent['name'],
            history_summary=history_summary,
            original_context=original_context,
            provider=target_agent['provider'],
            model_name=target_agent['model'],
            target_slug=target_slug
        )

        # Update Loop Context with this new "User Message"
        ctx.loop._current_context["user_message"] = relay_message

        # ════════════════════════════════════════════════════════════════
        # P1 FIX: MANIFEST-AWARE HANDOFF (Context Wheel Integration)
        # Instead of empty history, pass condensed context with manifest.
        # This ensures handoff agents have full summarized context knowledge.
        # ════════════════════════════════════════════════════════════════
        handoff_chat_history = await build_handoff_context(
            ctx=ctx,
            new_history=new_history,
            target_agent=target_agent,
            orchestrator=None,
            raw_chat_tokens=0,
            chat_history_flat=[],
        )

        # ════════════════════════════════════════════════════════════════
        # HEARTBEAT HANDOFF CONTRACT: Save heartbeat agent state
        # before the forward swap so we can restore it after the
        # handoff target finishes (return-to-sender).
        # ════════════════════════════════════════════════════════════════
        if ctx._hb_is_heartbeat:
            # BUG-HB-1: Check handoff cap before allowing
            if ctx._hb_handoff_count >= ctx._HB_MAX_HANDOFFS:
                print(
                    f"\u26d4 [Heartbeat Handoff] HANDOFF CAP REACHED "
                    f"({ctx._hb_handoff_count}/{ctx._HB_MAX_HANDOFFS}) \u2014 "
                    f"converting HANDOFF \u2192 COMPLETE: agent={ctx.loop.current_agent_id}"
                )
                ctx.loop.handoff_slug = None
                ctx.loop.deferred_handoff_slug = None
                ctx.loop._handoff_processed = True
                ctx.result = TickResult.COMPLETE
                return
            # Save state on first handoff; subsequent handoffs reuse
            # the state re-saved by return-to-sender (BUG-HB-1 fix)
            if ctx._hb_saved_state is None:
                ctx._hb_saved_state = {
                    "agent_config": dict(ctx.request.agent_config) if ctx.request.agent_config else None,
                    "agent_id": ctx.loop.current_agent_id,
                    "agent_name": ctx.loop.current_agent_name,
                    "agent_slug": ctx.loop.current_agent_slug,
                }
            ctx._hb_handoff_count += 1
            print(f"\U0001f4be [Heartbeat Handoff] Saved heartbeat agent state: {ctx._hb_saved_state['agent_name']} ({ctx._hb_saved_state['agent_id']}) [handoff #{ctx._hb_handoff_count}/{ctx._HB_MAX_HANDOFFS}]")

            # ── Persist to class-level registry (survives handler boundary) ──
            if ctx.request.chat_file:
                _hb_original_agent_id = getattr(ctx.loop, '_heartbeat_original_agent_id', ctx.request.agent_id)
                # heartbeat_handoff_registry is ctx field (passed by ref from AgentRouteHandler class-level dict)
                ctx.heartbeat_handoff_registry[ctx.request.chat_file] = {
                    "saved_state": dict(ctx._hb_saved_state),
                    "original_agent_id": _hb_original_agent_id,
                }
                print(f"\U0001f4cb [Heartbeat Registry] Wrote owner state for {ctx.request.chat_file}")

        # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
        # ════════════════════════════════════════════════════════════════
        # HEARTBEAT GUEST BOUNDARY: Inject role constraints for guests.
        # Only fires in heartbeat mode for non-owner agents.
        # Regular relay handoffs are unaffected.
        # ════════════════════════════════════════════════════════════════
        if ctx._hb_is_heartbeat and ctx._hb_saved_state is not None:
            _hb_owner_name_boundary = ctx._hb_saved_state.get("agent_name", "the primary agent")
            _hb_guest_name_boundary = target_agent.get("name", "Guest Agent")
            _hb_guest_boundary = {
                "role": "system",
                "content": (
                    f"[SYSTEM DIRECTIVE \u2014 Guest Agent Protocol]\n"
                    f"YOU ARE: {_hb_guest_name_boundary}. You are operating "
                    f"as a TEMPORARY guest agent. The primary agent "
                    f"({_hb_owner_name_boundary}) has delegated exactly ONE "
                    f"task to you.\n\n"
                    f"IMPORTANT: All previous assistant messages in the chat "
                    f"history were produced by {_hb_owner_name_boundary}, "
                    f"NOT by you. Do not continue their work or adopt their "
                    f"identity.\n\n"
                    "RULES (non-negotiable):\n"
                    "1. Complete ONLY the specific task described in the "
                    "message above \u2014 nothing else.\n"
                    "2. When you finish your response, control AUTOMATICALLY "
                    "returns to the primary agent. Simply end your reply. "
                    "You do not need to transfer, hand off, or signal "
                    "completion in any special way.\n"
                    "3. You have NO ability to delegate or transfer control "
                    "to any other agent. Do not attempt to do so.\n"
                    "4. Do NOT read, modify, or reference HEARTBEAT.md \u2014 "
                    "it belongs exclusively to the primary agent.\n"
                    "5. Do NOT perform follow-up work, manage checklists, "
                    "or take on tasks beyond your single assignment.\n"
                    "6. Keep your response focused and concise."
                ),
            }
            handoff_chat_history.append(_hb_guest_boundary)
            print(f"\U0001f6e1\ufe0f [Heartbeat Guest] Injected guest boundary message for {target_agent['name']}")

        new_llm_callback = await create_llm_callback(
            agent_config=target_agent,
            relay_dir=str(ctx.relay_dir),
            project_root=str(ctx.project_root),
            send_event=ctx.sse_sender,
            chat_history=handoff_chat_history,  # T1.5: Gate-verified context
            chat_file=ctx.request.chat_file or "default.json",
            prompt_context_overrides=ctx.request.prompt_context_overrides,
        )
        print(f"\U0001f50d [HANDOFF DIAG] create_llm_callback returned for {target_agent['name']}", flush=True)

        # Propagate interaction_mode to handoff agent's bridge
        # Without this, handoff agents default to 'code' and ignore chat mode restrictions
        if hasattr(new_llm_callback, '_bridge'):
            new_llm_callback._bridge._interaction_mode = ctx.request.interaction_mode
            print(f"\u2699\ufe0f [Routes] Handoff: interaction_mode='{ctx.request.interaction_mode}' propagated to {target_agent['name']}")

        # Apply Swap
        ctx.loop.llm_callback = new_llm_callback
        ctx.loop.current_agent_slug = target_slug  # Enable self-handoff detection
        ctx.loop.current_agent_name = target_agent.get('name')  # PHASE 8.3: Track for handoff metadata
        ctx.loop.current_agent_id = target_agent.get('id')      # PHASE 8.3: Track for handoff metadata

        # BUG 2 FIX: Persist new agent identity to session metadata IMMEDIATELY
        if ctx.loop.current_agent_id:
            ctx.session_manager.update_session_agent(session.session_id, ctx.loop.current_agent_id)
            print(f"\U0001f4be [Routes] Persisted handoff agent '{ctx.loop.current_agent_id}' to session")

        # Note: original_user_request persists from initial loop creation

        # ════════════════════════════════════════════════════════════════
        # PHASE 5.16: CLEAN ROOM PROTOCOL
        # Complete buffer wipe before new agent starts
        # Prevents ghost fragments from previous agent causing loops
        # ════════════════════════════════════════════════════════════════
        print(f"\U0001f9f9 [CLEAN ROOM] Wiping all buffers before handoff to {target_agent['name']}")

        # ════════════════════════════════════════════════════════════════
        # STOP PERSISTENCE FIX: Clear streaming accumulator for handoffs
        # Prevents previous agent's content from polluting new agent's
        # stopped response (e.g., Grok text appearing in Gemini's message)
        # ════════════════════════════════════════════════════════════════
        ctx.accumulated_content_parts.clear()  # Clear local accumulator
        clear_streaming_accumulator(str(ctx.actual_session_id))  # Clear global snapshot
        print(f"\U0001f9f9 [CLEAN ROOM] Cleared streaming accumulator for handoff")

        # Core content buffers
        ctx.loop._content_part_fragments = []
        ctx.loop._answer_fragments = []

        # Handoff state
        ctx.loop.deferred_handoff_slug = None
        ctx.loop._handoff_processed = False
        ctx.loop.handoff_slug = None  # Clear the completed handoff

        # LLM response state
        ctx.loop._pending_response = None
        if hasattr(ctx.loop, "_clear_context_signals"):
            ctx.loop._clear_context_signals()
        ctx.loop._last_thinking_blocks = []

        # Tool tracking (Phase 5.14 semantic hashing)
        ctx.loop._completed_operation_hashes = set()  # Allow new agent to do "same" operations
        ctx.loop._completed_operations = {
            'read_file': set(),
            'write_file': set(),
            'patch_file': set(),
            'run_terminal': set(),
            'search': set()
        }

        # Loop detection (prevent false positives from previous agent)
        ctx.loop._tool_call_history = {}
        ctx.loop._global_tool_history = {}
        ctx.loop._workflow_sequence = []

        # Tool execution tracking
        ctx.loop._last_executed_tool_name = ""
        ctx.loop._last_executed_tool_params = {}

        # PHASE 8.4.7 STEP 2.8: Clear turn context buffer for new agent
        ctx.loop._turn_context_buffer = []

        # CRITICAL FIX: Reset thought counter to prevent inheritance
        # BUG: Gemini's 13+ thoughts were counting against Claude!
        ctx.loop._consecutive_thought_count = 0
        ctx.loop._hb_failed_handoff_retries = 0  # Reset failed handoff retry counter

        print(f"\u2705 [CLEAN ROOM] All buffers wiped. Agent '{target_agent['name']}' has clean slate.")

        # ════════════════════════════════════════════════════════════════
        # PHASE 2.7: RESET FULL_RESPONSE TO PREVENT IDENTITY THEFT
        # The local `full_response` variable may still hold the PREVIOUS
        # agent's content. If the NEW agent crashes or never reaches COMPLETE,
        # this stale data would be saved under the new agent's name.
        # ════════════════════════════════════════════════════════════════
        ctx.full_response = None
        print(f"\U0001f504 [CLEAN ROOM] Reset full_response to prevent identity contamination")

        # Update Agent ID in request for subsequent logging
        ctx.request.agent_id = target_agent['id']
        ctx.request.agent_config = target_agent

        # Reset Result to CONTINUE to trigger next tick with new agent
        ctx.result = TickResult.CONTINUE

        # ════════════════════════════════════════════════════════════════
        # PHASE 9.9.3: RESET TICK COUNTER ON HANDOFF
        # Ticks should count PER AGENT, not across the entire relay chain.
        # Without this, a 5-agent chain would exhaust the 50-tick limit
        # even if each agent only used 10 ticks (reasonable).
        # ════════════════════════════════════════════════════════════════
        ctx.tick_count = 0
        print(f"\U0001f504 [Routes] Reset tick_count for new agent '{target_agent['name']}'")

        # Transition to THINKING for new agent
        ctx.session_manager.transition_to(
            ctx.actual_session_id,
            AgentState.THINKING,
            f"Relay Handoff: {target_agent['name']} summoned"
        )

        # Define source agent name for previous_agent field
        source_agent_name = ctx.request.agent_config.get('name', 'AI') if ctx.request.agent_config else 'AI'

        # ── OVERTIME HOOK (Phase B) ──────────────────────────────────────────
        # Wire: await overtime_runtime.on_lead_dispatch(ctx.chat_file, target_slug, task_desc)
        # Condition: only when overtime_runtime is not None and session is v2_enabled
        # ─────────────────────────────────────────────────────────────────────

        # EMIT AGENT CHANGE EVENT: Tell frontend the agent has changed
        yield SSEEvent("agent_change", {
            "agent_id": target_agent['id'],
            "agent_name": target_agent['name'],
            "agent_slug": target_slug,
            "previous_agent": source_agent_name if source_agent_name else "Unknown"
        }).to_sse()
