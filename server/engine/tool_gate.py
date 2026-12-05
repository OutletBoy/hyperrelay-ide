"""
Tool Gate
=========
Unified approval-wait loop for both the pre-tick and post-tick TOOL_APPROVAL
states in the _handle_chat_async pipeline.

Extracted from server.engine.routes in Phase A2 Step 3.

There are two approval-wait blocks in routes.py (pre-tick and post-tick).
They are structurally identical; this module unifies them into a single
async generator. Both call sites in tick_loop.py pass a different
session_snapshot (pre-fetched before/after the tick respectively).

Public API:
    run_tool_gate(ctx, session_snapshot) -> AsyncGenerator[str, None]
        Emits SSE event strings (approval_required, tool_auto_approved,
        heartbeat, status) and mutates ctx.result on exit.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, AsyncGenerator, Any

from server.core import AgentState
from server.core.state_schema import ToolResult
from server.engine.loop import TickResult
from server.engine.agent_request import SSEEvent
from server.engine.tool_recall_builder import _build_tool_recall_fields
from server.engine.approval_policy import is_terminal_tool

if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext


async def run_tool_gate(
    ctx: "StreamHandlerContext",
    session_snapshot: Any,
) -> AsyncGenerator[str, None]:
    """
    Handle a TOOL_APPROVAL state: emit approval_required (or tool_auto_approved),
    poll for user decision with SSE keepalives, and update ctx.result.

    Args:
        ctx: Shared pipeline context. ctx.result is mutated on exit:
             - TickResult.CONTINUE  — approved or rejected (loop continues)
             - TickResult.COMPLETE  — session went IDLE/ERROR or timed out
        session_snapshot: Pre-fetched SessionSnapshot that is already in
                          TOOL_APPROVAL state. Caller is responsible for
                          checking the entry condition before calling.

    Yields SSE event strings directly (no stream_queue; this runs in the
    main async task, not in a worker thread).
    """
    if not session_snapshot or not session_snapshot.pending_tool:
        return

    # ── T3.4: Policy-aware approval gate ────────────────────────────────
    _aa_tool = session_snapshot.pending_tool.tool
    _policy = ctx.approval_policy
    if _policy is not None:
        # semiauto: terminal tools always fall through to manual approval
        if _policy.terminal_requires_approval and is_terminal_tool(_aa_tool):
            _do_auto_approve = False
        else:
            _do_auto_approve = _policy.auto_approve_all
    else:
        # Backwards compat: legacy/heartbeat requests without ApprovalPolicy
        _do_auto_approve = ctx.auto_approve

    if _do_auto_approve:
        # ── BUG-15.3: In auto_approve mode emit non-interactive event ──
        # Emitting approval_required would render stale Approve/Reject buttons
        # for a tool the backend already approved.
        yield SSEEvent("tool_auto_approved", {
            "tool": _aa_tool,
            "params": session_snapshot.pending_tool.params,
            "message": f"Tool '{_aa_tool}' auto-approved in autonomous mode",
            "session_id": str(ctx.actual_session_id),
            "agent_id": ctx.request.agent_id
        }).to_sse()
        print(f" [BUG-15.3] Auto-approved tool: {_aa_tool} (mode={getattr(_policy, 'mode', 'legacy')})")
        ctx.result = await ctx.loop.approve_tool()
        return

    # ── Manual approval path ────────────────────────────────────────────
    yield SSEEvent("approval_required", {
        "tool": session_snapshot.pending_tool.tool,
        "params": session_snapshot.pending_tool.params,
        "message": f"Tool '{session_snapshot.pending_tool.tool}' requires approval",
        "session_id": str(ctx.actual_session_id),
        "agent_id": ctx.request.agent_id
    }).to_sse()

    # Capture pending tool info BEFORE the wait (handle_reject clears pending_tool)
    _pending_tool_id = getattr(session_snapshot.pending_tool, 'id', None) if session_snapshot.pending_tool else None
    _pending_tool_name = session_snapshot.pending_tool.tool if session_snapshot.pending_tool else "unknown"
    _pending_tool_params = dict(session_snapshot.pending_tool.params or {}) if session_snapshot.pending_tool else {}

    # ── APPROVAL WAIT: Keep SSE alive (Cascade-parity) ──────────────────
    # Poll session state while emitting heartbeats.
    # Frontend approve/reject API calls change session state; we detect
    # the change and continue the loop.
    _atimeout = 300  # 5 minutes max
    _astart = time.time()
    while time.time() - _astart < _atimeout:
        await asyncio.sleep(0.5)
        _now = time.time()
        if _now - ctx.last_heartbeat >= ctx.heartbeat_interval:
            yield SSEEvent("heartbeat", {"status": "awaiting-approval"}).to_sse()
            ctx.last_heartbeat = _now

        _poll = ctx.session_manager.get_session(ctx.actual_session_id)
        if not _poll:
            ctx.result = TickResult.COMPLETE
            return

        _ps = _poll.current_state
        if _ps == AgentState.EXECUTING:
            print(f" [Routes] Tool approved, continuing SSE stream")
            yield SSEEvent("status", {"state": "EXECUTING", "message": "Tool approved, executing..."}).to_sse()
            ctx.result = TickResult.CONTINUE
            return

        elif _ps == AgentState.THINKING:
            print(f" [Routes] Tool rejected, continuing SSE stream")
            # Inject synthetic tool_result for the denied tool_use so Ghost Hunter
            # won't flag it as unpaired (prevents duplicate response text from
            # false-positive retries).
            if _pending_tool_id and hasattr(ctx.loop, '_content_part_fragments'):
                _rejection_result = ToolResult(
                    tool=_pending_tool_name,
                    success=False,
                    output="",
                    error="User rejected this tool call.",
                    artifacts=[]
                )
                _rejection_recall_fields = _build_tool_recall_fields(
                    tool_name=_pending_tool_name,
                    params=_pending_tool_params,
                    result=_rejection_result,
                    project_root=str(ctx.project_root),
                    call_id=_pending_tool_id,
                    status="rejected",
                )
                _rejection_part = {
                    "type": "tool_result",
                    "tool_use_id": _pending_tool_id,
                    "content": "Error: User rejected this tool call.",
                    "is_error": True,
                    "artifacts": []
                }
                _rejection_part.update(_rejection_recall_fields)
                ctx.loop._content_part_fragments.append(_rejection_part)
                print(f" [Routes] Injected rejection tool_result for {_pending_tool_name} (id={_pending_tool_id})")
            yield SSEEvent("status", {"state": "THINKING", "message": "Tool rejected, continuing..."}).to_sse()
            ctx.result = TickResult.CONTINUE
            return

        elif _ps in (AgentState.IDLE, AgentState.ERROR):
            ctx.result = TickResult.COMPLETE
            return

    # Timeout
    print(f" [Routes] Approval timeout after {_atimeout}s")
    ctx.result = TickResult.COMPLETE
