"""
Return To Sender
================
Heartbeat return-to-sender: saves guest response, restores owner agent,
resumes heartbeat beat.

Extracted from server.engine.routes _handle_chat_async in Phase A2 Step 3.

Public API:
    execute_return_to_sender(ctx) -> AsyncGenerator[str, None]
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, AsyncGenerator
from uuid import uuid4
from datetime import datetime

if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext

from server.engine.loop import TickResult
from server.engine.agent_request import SSEEvent
from server.engine.llm_bridge import create_llm_callback
from server.engine.stream_accumulator import clear_streaming_accumulator
from server.engine.context_utils import token_budget_slice, model_recent_budget
from server.engine.token_counter import get_token_limit
from server.core import AgentState
from server.core.locks import FileLockManager


async def execute_return_to_sender(ctx: "StreamHandlerContext") -> AsyncGenerator[str, None]:
    """
    Handle heartbeat return-to-sender.
    Entry condition (checked by caller):
        ctx.result == TickResult.COMPLETE
        and ctx._hb_is_heartbeat
        and ctx._hb_saved_state is not None
        and ctx.loop.current_agent_id != ctx._hb_saved_state["agent_id"]
    Mutates ctx.loop, ctx.llm_callback, ctx._hb_* flags, ctx._mid_turn_saved,
    ctx.tick_count, ctx.result. Yields SSE strings.
    """
    _hb_guest_name = ctx.loop.current_agent_name or "handoff target"
    _hb_owner_name = ctx._hb_saved_state["agent_name"]
    print(f"\U0001f504 [Heartbeat Handoff] Return-to-sender: {_hb_guest_name} \u2192 {_hb_owner_name}")

    # 1. Save guest agent's response to chat
    # BUG-HB-4 DIAG: Also try accumulated_content_parts as fallback
    # for the guest response — session.last_response may be empty if
    # the loop buffers weren't finalized yet.
    _hb_guest_session = ctx.session_manager.get_session(ctx.actual_session_id)
    _hb_guest_response = None
    if _hb_guest_session and _hb_guest_session.last_response:
        _hb_guest_response = _hb_guest_session.last_response
    elif ctx.accumulated_content_parts:
        # Fallback: use the live accumulated content parts
        _hb_guest_response = list(ctx.accumulated_content_parts)
        print(f"\u26a0\ufe0f [Heartbeat Handoff] session.last_response empty, "
              f"using accumulated_content_parts ({len(_hb_guest_response)} parts)")
    if _hb_guest_response:
        # BUG-HB-10 Fix #2: Strip guest thought blocks before save.
        # The guest's thoughts contain guest-specific context ("I'm a
        # guest, just say hello") which poisons the owner via warm-start
        # when it resumes — the owner reads those thoughts as its own plan.
        if isinstance(_hb_guest_response, list):
            _hb_guest_response = [
                p for p in _hb_guest_response
                if not (isinstance(p, dict) and p.get('type') == 'thought')
            ]
        _hb_g_aid = ctx.loop.current_agent_id or ctx.request.agent_id or "unknown"
        _hb_g_name = ctx.loop.current_agent_name or "AI"
        _hb_g_mid = None
        try:
            _hb_g_meta = getattr(_hb_guest_session, "metadata", None) or {}
            _hb_g_mid = _hb_g_meta.get("turn_message_id")
        except Exception:
            pass
        _hb_g_save_id, _ = ctx.persister.save_ai_response_to_chat(
            chat_file=ctx.request.chat_file,
            response=_hb_guest_response,
            agent_id=_hb_g_aid,
            agent_name=_hb_g_name,
            message_id=_hb_g_mid,
        )
        ctx._mid_turn_saved = True
        if _hb_g_save_id:
            print(f"\U0001f4be [Heartbeat Handoff] Saved guest response (id={_hb_g_save_id})")
    else:
        print(f"\u26a0\ufe0f [Heartbeat Handoff] No guest response to save \u2014 "
              f"session.last_response={'empty' if _hb_guest_session else 'no session'}, "
              f"accumulated_parts={len(ctx.accumulated_content_parts)}")

    # 2. Emit agent_done for the guest
    yield SSEEvent("agent_done", {
        "status": "success",
        "agent": _hb_guest_name,
        "agent_id": ctx.loop.current_agent_id,
        "return_to": _hb_owner_name,
    }).to_sse()

    # 3. Inject bridging system message into chat
    # BUG-HB-4 FIX: The bridging message MUST include explicit
    # identity context.  Without it, the returning heartbeat agent
    # reads the prior relay context, thinks it IS the guest, and
    # tries to hand off to its OWN slug (self-handoff).  Regular
    # chat modes don't have this problem because there's no
    # return-to-sender — the identity confusion is unique to the
    # heartbeat multi-handoff flow.
    _hb_bridge = {
        "role": "system",
        "content": (
            f"[Handoff complete \u2014 you are {_hb_owner_name}] "
            f"{_hb_guest_name} has finished their delegated task and "
            f"control has returned to you ({_hb_owner_name}). "
            "Review the response above, then continue your "
            "HEARTBEAT.md checklist. If everything is done, reply HEARTBEAT_OK."
        ),
    }
    try:
        _hb_bridge_path = ctx.persister.chats_dir / ctx.request.chat_file
        with FileLockManager.lock(str(_hb_bridge_path)):
            with open(_hb_bridge_path, "r+", encoding="utf-8") as f:
                _hb_hist = json.load(f)
                _hb_hist.append(_hb_bridge)
                f.seek(0)
                json.dump(_hb_hist, f, indent=2)
                f.truncate()
    except Exception as _hb_bridge_err:
        print(f"\u26a0\ufe0f [Heartbeat Handoff] Failed to inject bridge message: {_hb_bridge_err}")

    # 4. Restore heartbeat agent — create fresh LLM callback
    _hb_cfg = ctx._hb_saved_state["agent_config"]
    try:
        with open(ctx.persister.chats_dir / ctx.request.chat_file, 'r', encoding='utf-8-sig') as f:
            _hb_new_history = json.load(f)
    except Exception:
        _hb_new_history = []
    try:
        # BUG-HB-3 FIX: Use module-level imports (already imported at top of file
        # from context_utils). A local 'from context_engine import ...' here was
        # shadowing the module-level binding, causing UnboundLocalError at earlier
        # call sites (lines ~2038, ~2124) within the same function scope.
        # Python treats ALL references to a name as local if ANY assignment/import
        # of that name exists anywhere in the function body.
        _hb_budget = model_recent_budget(get_token_limit(_hb_cfg.get("model", "gpt-5.1")))
        _hb_sliced, _ = token_budget_slice(_hb_new_history, max_tokens=_hb_budget, min_messages=2)
    except Exception:
        _hb_sliced = _hb_new_history[-20:]

    _hb_new_cb = await create_llm_callback(
        agent_config=_hb_cfg,
        relay_dir=str(ctx.relay_dir),
        project_root=str(ctx.project_root),
        send_event=ctx.sse_sender,
        chat_history=_hb_sliced,
        chat_file=ctx.request.chat_file or "default.json",
        prompt_context_overrides=ctx.request.prompt_context_overrides,
    )
    if hasattr(_hb_new_cb, "_bridge"):
        _hb_new_cb._bridge._interaction_mode = ctx.request.interaction_mode

    # 5. Swap loop context back to heartbeat agent
    ctx.loop.llm_callback = _hb_new_cb
    ctx.loop.current_agent_slug = ctx._hb_saved_state["agent_slug"]
    ctx.loop.current_agent_name = ctx._hb_saved_state["agent_name"]
    ctx.loop.current_agent_id = ctx._hb_saved_state["agent_id"]
    if ctx.loop.current_agent_id:
        _session_snap = ctx.session_manager.get_session(ctx.actual_session_id)
        if _session_snap:
            ctx.session_manager.update_session_agent(_session_snap.session_id, ctx.loop.current_agent_id)
    ctx.request.agent_id = _hb_cfg["id"]
    ctx.request.agent_config = _hb_cfg

    # 6. CLEAN ROOM for returning agent
    ctx.accumulated_content_parts.clear()
    clear_streaming_accumulator(str(ctx.actual_session_id))
    ctx.loop._content_part_fragments = []
    ctx.loop._answer_fragments = []
    ctx.loop.deferred_handoff_slug = None
    ctx.loop._handoff_processed = False
    ctx.loop.handoff_slug = None
    ctx.loop._pending_response = None
    ctx.loop._last_thinking_blocks = []
    ctx.loop._completed_operation_hashes = set()
    ctx.loop._completed_operations = {
        "read_file": set(), "write_file": set(),
        "patch_file": set(), "run_terminal": set(),
        "search": set(),
    }
    ctx.loop._tool_call_history = {}
    ctx.loop._global_tool_history = {}
    ctx.loop._workflow_sequence = []
    ctx.loop._last_executed_tool_name = ""
    ctx.loop._last_executed_tool_params = {}
    ctx.loop._turn_context_buffer = []
    ctx.loop._consecutive_thought_count = 0
    ctx.loop._hb_failed_handoff_retries = 0  # Reset failed handoff retry counter
    ctx.full_response = None
    ctx._mid_turn_saved = False   # BUG-HB-7: Guest save set this True; reset so owner's response is persisted
    ctx._relay_guard_saved = False  # BUG-HB-7: Reset relay guard flag for returning owner
    try:
        _hb_owner_session = ctx.session_manager.get_session(ctx.actual_session_id)
        if _hb_owner_session:
            _hb_owner_meta = dict(getattr(_hb_owner_session, "metadata", None) or {})
            _hb_owner_meta["turn_message_id"] = f"msg_{uuid4().hex[:12]}"
            _hb_owner_session = _hb_owner_session.model_copy(update={
                "metadata": _hb_owner_meta,
                "updated_at": datetime.now(),
            })
            ctx.session_manager.save_session(_hb_owner_session)
            print(f"\U0001f504 [Heartbeat Handoff] New owner turn_message_id={_hb_owner_meta['turn_message_id']}")
    except Exception:
        pass
    ctx.tick_count = 0

    # 7. Transition & emit agent_change
    ctx.session_manager.transition_to(
        ctx.actual_session_id,
        AgentState.THINKING,
        f"Heartbeat return-to-sender: {_hb_owner_name} resumed",
    )

    # ── OVERTIME HOOK (Phase B) ──────────────────────────────────────────
    # Wire: await overtime_runtime.on_lead_dispatch(ctx.chat_file, target_slug, task_desc)
    # Condition: only when overtime_runtime is not None and session is v2_enabled
    # ─────────────────────────────────────────────────────────────────────

    yield SSEEvent("agent_change", {
        "agent_id": _hb_cfg["id"],
        "agent_name": _hb_cfg.get("name", "Heartbeat Agent"),
        "agent_slug": ctx._hb_saved_state["agent_slug"],
        "previous_agent": _hb_guest_name,
    }).to_sse()

    # BUG-HB-1 FIX: RE-SAVE state for next potential handoff within
    # this beat instead of clearing to None. This enables unlimited
    # handoff round-trips (capped by _HB_MAX_HANDOFFS safety limit).
    # The old one-shot clear prevented return-to-sender from firing
    # on subsequent handoffs because the check at line ~2567 requires
    # _hb_saved_state is not None.
    ctx._hb_saved_state = {
        "agent_config": _hb_cfg,
        "agent_id": _hb_cfg["id"],
        "agent_name": _hb_cfg.get("name", "Heartbeat Agent"),
        "agent_slug": ctx._hb_saved_state["agent_slug"],
    }
    # Keep registry in sync for cross-boundary resilience
    if ctx.request.chat_file:
        _hb_original_agent_id = getattr(ctx.loop, '_heartbeat_original_agent_id', ctx.request.agent_id)
        # heartbeat_handoff_registry is ctx field (passed by ref from AgentRouteHandler class-level dict)
        ctx.heartbeat_handoff_registry[ctx.request.chat_file] = {
            "saved_state": dict(ctx._hb_saved_state),
            "original_agent_id": _hb_original_agent_id,
        }
    # BUG-HB-10 Fix #1: Inject a user-role continuation message
    # into the loop context so the resumed owner has a real user
    # turn to respond to — mirrors build_relay_message() that
    # regular handoff targets receive. Without this, the owner
    # free-associates from the guest's warm-started context and
    # loses track of its own checklist.
    _hb_resume_msg = (
        f"[HEARTBEAT OWNER RESUME \u2014 you are {_hb_owner_name}]\n"
        f"{_hb_guest_name} completed their delegated task. "
        f"Their response is in the chat history above.\n\n"
        f"YOUR INSTRUCTIONS:\n"
        f"1. Review {_hb_guest_name}'s response\n"
        f"2. Re-read HEARTBEAT.md to see your current progress\n"
        f"3. Continue executing the NEXT unchecked item in the checklist\n"
        f"4. If everything is done, reply HEARTBEAT_OK\n\n"
        f"Do NOT repeat work already completed. "
        f"Do NOT hand off to yourself ({ctx._hb_saved_state['agent_slug']})."
    )
    ctx.loop._current_context["user_message"] = _hb_resume_msg
    print(f"\U0001f489 [Heartbeat Handoff] Injected owner-resume continuation message into loop context")

    ctx.result = TickResult.CONTINUE
    print(f"\u2705 [Heartbeat Handoff] {_hb_owner_name} has control \u2014 continuing beat [handoffs: {ctx._hb_handoff_count}/{ctx._HB_MAX_HANDOFFS}]")
