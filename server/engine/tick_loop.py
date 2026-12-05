"""
Tick Loop
=========
The main agentic tick loop. Orchestrates: stop guard, compaction, HANDOFF,
pre-tick tool gate, tick execution, heartbeat chain-block, return-to-sender,
post-tick tool gate, max-ticks exit.

Delegates to:
    handoff_executor.execute_handoff
    return_to_sender.execute_return_to_sender
    tool_gate.run_tool_gate

Extracted from server.engine.routes _handle_chat_async in Phase A2 Step 3.

Public API:
    run_tick_loop(ctx, max_ticks, chat_history_flat, raw_chat_tokens,
                  orchestrator) -> AsyncGenerator[str, None]
        Yields SSE strings. Drives ctx.result through the tick pipeline.
"""
from __future__ import annotations
import asyncio, time
from typing import TYPE_CHECKING, AsyncGenerator, Any
if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext

from server.core import AgentState
from server.engine.loop import TickResult
from server.engine.agent_request import SSEEvent
from server.engine.handoff_executor import execute_handoff
from server.engine.return_to_sender import execute_return_to_sender
from server.engine.tool_gate import run_tool_gate


async def run_tick_loop(
    ctx: "StreamHandlerContext",
    max_ticks: int,
    chat_history_flat: list,
    raw_chat_tokens: Any,
    orchestrator: Any,
) -> AsyncGenerator[str, None]:
    """
    Drive the main while loop. Yields SSE strings.
    ctx.result is set before entry (TickResult.CONTINUE from first tick).
    On exit, ctx.result is the terminal state (COMPLETE, DONE, or HANDOFF
    after max_ticks).
    """
    # ── Tick counter + loop-state init (lines 1342–1365) ──────────────────
    # NOTE: max_ticks is computed by the caller (setup block in _handle_chat_async
    # lines 1342–1359) and passed in as a parameter. The per-agent reset on handoff
    # is handled inside execute_handoff (or remains here via ctx.tick_count = 0).
    ctx.tick_count = 0

    ctx._relay_guard_saved = False  # Phase 29 Bug Fix: prevents double-save when relay guard blocks handoff
    ctx._p29_had_handoff = False    # Phase 29.1: Track if any handoff occurred (for final-agent auto-accept)
    ctx._mid_turn_saved = False     # Phase 4 Fix: Prevents turn-completion save from overwriting mid-turn structured save

    while (
        ctx.result == TickResult.CONTINUE
        or ctx.result == TickResult.HANDOFF
        or ctx.result == TickResult.COMPACT_NEEDED
    ) and ctx.tick_count < max_ticks:
        ctx.tick_count += 1

        # ════════════════════════════════════════════════════════════════
        # STOP GUARD: Check stop_requested at the top of every iteration.
        # Without this, /stop from Telegram or IDE only aborts the current
        # LLM HTTP request (via abort_active_stream) but the tick loop
        # continues to the next handoff agent — making /stop ineffective
        # against multi-agent relay chains.
        # ════════════════════════════════════════════════════════════════
        try:
            _stop_session = ctx.session_manager.get_session(ctx.actual_session_id)
            _stop_meta = getattr(_stop_session, 'metadata', None) or {}
            if _stop_meta.get('stop_requested') is True:
                print(f"[Routes] stop_requested detected at tick {ctx.tick_count} -- aborting loop (including pending handoffs)")
                ctx.result = TickResult.DONE
                break
        except Exception:
            pass

        # ════════════════════════════════════════════════════════════════
        # T1.5: MID-STREAM COMPACTION HANDLER
        # When the agentic loop signals COMPACT_NEEDED, run the full
        # compaction pipeline, then continue the loop.
        # ════════════════════════════════════════════════════════════════
        if ctx.result == TickResult.COMPACT_NEEDED:
            try:
                _orch = getattr(ctx.loop, '_checkpoint_orchestrator', None)
                if _orch:
                    print(f"[T1.5] Mid-stream compaction triggered at tick {ctx.tick_count}")
                    _compact_result = await _orch.check_and_act(
                        messages=chat_history_flat,
                        send_event=ctx.sse_sender,
                        llm_callback=getattr(ctx.loop, 'llm_callback', None),
                        raw_chat_tokens=raw_chat_tokens,
                        target_model=ctx.agent_model,
                    )
                    if _compact_result.compacted:
                        chat_history_flat = _compact_result.messages
                        orchestrator.token_monitor.reset()
                        print(f"[T1.5] Compacted: {_compact_result.tokens_saved:,} tokens saved, "
                              f"stage={_compact_result.stage_reached}, "
                              f"{_compact_result.duration_ms}ms")
            except Exception as _compact_err:
                print(f"[T1.5] Mid-stream compaction failed (continuing): {_compact_err}")
            ctx.result = TickResult.CONTINUE
            continue

        # ── HANDOFF block ─────────────────────────────────────────────────
        if ctx.result == TickResult.HANDOFF:
            async for event in execute_handoff(ctx):
                yield event
            if ctx.result not in (TickResult.CONTINUE, TickResult.HANDOFF, TickResult.COMPACT_NEEDED):
                break
            continue

        # ── Pre-tick tool gate ────────────────────────────────────────────
        session = ctx.session_manager.get_session(ctx.actual_session_id)
        # Emit status update
        yield SSEEvent("status", {
            "state": session.current_state.value if session else "UNKNOWN",
            "tick": ctx.tick_count,
            "chain_depth": session.chain_depth if session else 0
        }).to_sse()
        if session and session.pending_tool and session.current_state == AgentState.TOOL_APPROVAL:
            async for event in run_tool_gate(ctx, session):
                yield event
            if ctx.result != TickResult.CONTINUE:
                break

        # ── Tick execution block ──────────────────────────────────────────
        # Execute next tick (may call LLM again)
        tick_task = asyncio.create_task(ctx.loop.tick())

        # Drain queue while tick runs (for streaming subsequent LLM calls)
        while not tick_task.done():
            try:
                # Wait for queue event with timeout
                event = await asyncio.wait_for(ctx.stream_queue.get(), timeout=0.1)
                yield event
            except asyncio.TimeoutError:
                # No event ready yet; briefly yield control so other tasks
                # (including the LLM thread callbacks) can progress.
                await asyncio.sleep(0.01)

                # PHASE 5.17: Emit heartbeat during tick processing
                current_tick_time = time.time()
                if current_tick_time - ctx.last_heartbeat >= ctx.heartbeat_interval:
                    yield SSEEvent("heartbeat", {"status": "keep-alive"}).to_sse()
                    ctx.last_heartbeat = current_tick_time
                continue

        # Drain remaining events
        while not ctx.stream_queue.empty():
            try:
                yield ctx.stream_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        ctx.result = tick_task.result()

        # ════════════════════════════════════════════════════════════════
        # HEARTBEAT HANDOFF CONTRACT: CHAIN-BLOCK (routes.py layer)
        # Defense-in-depth: if loop.py's chain-block guard failed to
        # nullify the slug, intercept the HANDOFF at the routing layer.
        # Guest agents in heartbeat mode are NOT allowed to chain-handoff.
        # Convert HANDOFF -> COMPLETE so return-to-sender fires below.
        # ════════════════════════════════════════════════════════════════
        if (
            ctx.result == TickResult.HANDOFF
            and ctx._hb_is_heartbeat
            and ctx._hb_saved_state is not None
            and ctx.loop.current_agent_id != ctx._hb_saved_state["agent_id"]
        ):
            _hb_blocked_slug = ctx.loop.handoff_slug or ctx.loop.deferred_handoff_slug or "unknown"
            _hb_blocked_guest = ctx.loop.current_agent_name or "guest"
            print(
                f"[Heartbeat Handoff] CHAIN-BLOCK (routes layer): "
                f"{_hb_blocked_guest} tried to chain-handoff to "
                f"[!{_hb_blocked_slug}] -- converting HANDOFF -> COMPLETE "
                f"for return-to-sender. "
                f"(current_agent_id={ctx.loop.current_agent_id}, "
                f"hb_owner_id={ctx._hb_saved_state['agent_id']})"
            )
            yield SSEEvent("warning", {
                "type": "chain_handoff_blocked",
                "message": (
                    f"Agent '{_hb_blocked_guest}' tried to chain-handoff "
                    f"to [!{_hb_blocked_slug}] during heartbeat mode. "
                    f"Only the heartbeat owner can initiate handoffs."
                ),
                "blocked_slug": _hb_blocked_slug,
                "guest_agent": _hb_blocked_guest,
            }).to_sse()
            # Nullify the handoff state so the HANDOFF handler doesn't fire
            ctx.loop.handoff_slug = None
            ctx.loop.deferred_handoff_slug = None
            ctx.loop._handoff_processed = True
            # Convert to COMPLETE — return-to-sender will catch it below
            ctx.result = TickResult.COMPLETE

        # ── Return-to-sender ──────────────────────────────────────────────
        if (
            ctx.result == TickResult.COMPLETE
            and ctx._hb_is_heartbeat
            and ctx._hb_saved_state is not None
            and ctx.loop.current_agent_id != ctx._hb_saved_state["agent_id"]
        ):
            async for event in execute_return_to_sender(ctx):
                yield event
            continue

        # ── Post-tick tool gate ───────────────────────────────────────────
        # CRITICAL: If this tick transitioned into TOOL_APPROVAL, emit approval_required
        # The check at the top of the loop only sees the *pre-tick* state.
        session_after_tick = ctx.session_manager.get_session(ctx.actual_session_id)
        if session_after_tick and session_after_tick.pending_tool and session_after_tick.current_state == AgentState.TOOL_APPROVAL:
            async for event in run_tool_gate(ctx, session_after_tick):
                yield event
            if ctx.result != TickResult.CONTINUE:
                break
            continue

        # Stream any tool output
        # PHASE 5.0.4 FIX: Removed redundant tool_result emission.
        # AgentLoop now emits this event with proper tool name via send_event.
        # if session and session.last_tool_result: ...

    # ── Max-ticks guard (loop exited because tick_count >= max_ticks) ──────
    # ctx.result is already set; the caller (finalize_turn) reads ctx.tick_count
    # to determine whether max_ticks was hit.
