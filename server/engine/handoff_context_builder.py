"""
Handoff Context Builder
========================
Pure helpers for building context passed to a handoff target agent.

Extracted from server.engine.routes _handle_chat_async HANDOFF branch
in Phase A2 Step 3.

Public API:
    _extract_text_from_content(content) -> str
    build_handoff_context(ctx, new_history, target_agent, orchestrator,
                          raw_chat_tokens, chat_history_flat) -> list
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from server.engine.checkpoint_manager import CheckpointManager
from server.engine.checkpoint_orchestrator import CheckpointOrchestrator
from server.engine.context_utils import (
    token_budget_slice,
    model_recent_budget,
    ensure_context_fits_target,
)
from server.engine.token_counter import estimate_tokens, get_token_limit

if TYPE_CHECKING:
    from server.engine.stream_handler_context import StreamHandlerContext


def _extract_text_from_content(content: Any) -> str:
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
                    prefix = '\u274c' if (is_err or 'Error' in result) else '\u2705'
                    tool_summaries.append(f"{prefix} {result[:120]}")
        combined = ' '.join(text_parts)
        if tool_summaries:
            combined += (' | ' if combined else '') + ' | '.join(tool_summaries)
        return combined[:500] if combined else "(tool actions)"
    return str(content)[:300]


async def build_handoff_context(
    ctx: "StreamHandlerContext",
    new_history: list,
    target_agent: dict,
    orchestrator: Any,  # unused placeholder — kept for signature parity
    raw_chat_tokens: int,
    chat_history_flat: list,
) -> list:
    """
    Build the context (handoff_chat_history) to pass to a handoff target agent.

    Implements:
      - P1 FIX: MANIFEST-AWARE HANDOFF (Context Wheel Integration)
      - A5 FIX: ON-DEMAND SRE COMPACTION FOR ASYMMETRICAL HANDOFF
      - T1.5 CDD-4: PRE-HANDOFF CONTEXT GATE (Invariant J)

    Returns handoff_chat_history (list of message dicts).
    """
    # ════════════════════════════════════════════════════════════════
    # P1 FIX: MANIFEST-AWARE HANDOFF (Context Wheel Integration)
    # Instead of empty history, pass condensed context with manifest.
    # This ensures handoff agents have full summarized context knowledge.
    # ════════════════════════════════════════════════════════════════
    handoff_chat_history = []
    handoff_checkpoint_mgr = None  # M2 Fix: Explicit sentinel
    try:
        # Initialize CheckpointManager for this chat
        workspace_path = str(ctx.project_root)
        agent_model = target_agent.get("model", "gpt-5.1")
        handoff_checkpoint_mgr = CheckpointManager(
            workspace_path,
            model=agent_model,
            chat_file=ctx.request.chat_file
        )

        # Check if we have a manifest to inject
        current_manifest = handoff_checkpoint_mgr.state.get("current_manifest")
        # T1.5: Token-based windowing for handoff (replaces [-8:])
        _target_limit = get_token_limit(agent_model)
        _recent_budget = model_recent_budget(_target_limit)
        if current_manifest:
            print(f"\U0001f3db\ufe0f [T1.5] Injecting manifest into handoff context for {target_agent['name']}")
            _manifest_tokens = estimate_tokens(current_manifest)
            _handoff_recent, _handoff_tok = token_budget_slice(
                new_history, max_tokens=max(_recent_budget - _manifest_tokens, 400), min_messages=2
            )
            handoff_chat_history = handoff_checkpoint_mgr.build_condensed_context(
                manifest=current_manifest,
                recent_messages=_handoff_recent,
                breadcrumb=f"Checkpoint #{handoff_checkpoint_mgr.state.get('current_checkpoint', 0)}"
            )
            print(f"\U0001f3db\ufe0f [T1.5] Condensed context: {len(handoff_chat_history)} items (manifest + {len(_handoff_recent)} recent, {_handoff_tok:,} tokens)")
        else:
            # ════════════════════════════════════════════
            # A5 FIX: ON-DEMAND SRE COMPACTION FOR ASYMMETRICAL HANDOFF
            # When no manifest exists and context exceeds the target
            # model's safe threshold, trigger a forced compaction to
            # generate a manifest. Without this, 142K+ tokens would
            # be silently dropped during cross-model handoffs.
            # ════════════════════════════════════════════
            _raw_tokens = sum(
                estimate_tokens(json.dumps(m, default=str))
                for m in new_history
            )
            _a5_threshold = _target_limit * 0.85
            _needs_ondemand = _raw_tokens > _a5_threshold

            if _needs_ondemand:
                print(f"\U0001f6e1\ufe0f [A5] On-demand compaction needed: "
                      f"{_raw_tokens:,} tokens > {int(_a5_threshold):,} "
                      f"(85% of {_target_limit:,}) \u2014 no manifest exists")
                if ctx.sse_sender:
                    try:
                        ctx.sse_sender("progress", {
                            "message": (
                                f"\U0001f6e1\ufe0f Compacting context for handoff to "
                                f"{target_agent.get('name', agent_model)} "
                                f"({_target_limit:,} token limit)..."
                            ),
                            "phase": "handoff_compaction"
                        })
                    except Exception:
                        pass
                try:
                    _a5_orch = CheckpointOrchestrator(
                        project_root=str(ctx.project_root),
                        model=agent_model,
                        chat_file=ctx.request.chat_file or "default.json",
                    )
                    _a5_result = await _a5_orch.check_and_act(
                        messages=new_history,
                        send_event=ctx.sse_sender,
                        llm_callback=None,  # Skip flush (no callback during handoff)
                        force=True,
                        target_model=agent_model,
                    )
                    if _a5_result.compacted and _a5_result.messages:
                        handoff_chat_history = _a5_result.messages
                        print(f"\U0001f6e1\ufe0f [A5] On-demand compaction complete: "
                              f"{len(handoff_chat_history)} messages, "
                              f"saved {_a5_result.tokens_saved:,} tokens")
                        if ctx.sse_sender:
                            ctx.sse_sender("progress", {
                                "message": "\u2705 Context compacted for handoff",
                                "phase": "handoff_compaction_done"
                            })
                    else:
                        # Compaction produced no useful output — recent-only fallback
                        handoff_chat_history, _handoff_tok = token_budget_slice(
                            new_history, max_tokens=_recent_budget, min_messages=2
                        )
                        print(f"\u26a0\ufe0f [A5] Compaction produced no result \u2014 "
                              f"using {len(handoff_chat_history)} recent "
                              f"({_handoff_tok:,} tokens)")
                except Exception as _a5_err:
                    # Graceful fallback: on-demand compaction failed
                    print(f"\u26a0\ufe0f [A5] On-demand compaction failed: {_a5_err}")
                    handoff_chat_history, _handoff_tok = token_budget_slice(
                        new_history, max_tokens=_recent_budget, min_messages=2
                    )
                    print(f"\u26a0\ufe0f [A5] Falling back to {len(handoff_chat_history)} "
                          f"recent messages ({_handoff_tok:,} tokens)")
    except Exception as checkpoint_err:
        # Non-fatal: Fall back to token-based recent if checkpoint fails
        print(f"\u26a0\ufe0f [T1.5] CheckpointManager failed (using recent history): {checkpoint_err}")
        _fallback_budget = model_recent_budget(get_token_limit(target_agent.get("model", "gpt-5.1")))
        handoff_chat_history, _ = token_budget_slice(
            new_history, max_tokens=_fallback_budget, min_messages=2
        )

    # ════════════════════════════════════════════════════════════════
    # T1.5 CDD-4: PRE-HANDOFF CONTEXT GATE (Invariant J)
    # Guarantee handoff_chat_history fits the TARGET model.
    # Catches cross-model overflow (1M Gemini -> 128K GPT-4o).
    # ════════════════════════════════════════════════════════════════
    agent_model = target_agent.get("model", "gpt-5.1")
    try:
        _gate_manifest = handoff_checkpoint_mgr.state.get("current_manifest") if handoff_checkpoint_mgr is not None else None
        _gate_fits, handoff_chat_history, _gate_reason = ensure_context_fits_target(
            messages=handoff_chat_history,
            target_model=agent_model,
            manifest=_gate_manifest,
            project_root=str(ctx.project_root),
        )
        if not _gate_fits:
            print(f"\U0001f6e1\ufe0f [T1.5 Gate] {_gate_reason}")
            if ctx.sse_sender:
                ctx.sse_sender("checkpoint_stage", {
                    "stage": "handoff_gate",
                    "message": f"Context compacted for {target_agent.get('name', agent_model)}",
                })
        else:
            print(f"\u2705 [T1.5 Gate] {_gate_reason}")
    except Exception as _gate_err:
        print(f"\u26a0\ufe0f [T1.5 Gate] Pre-handoff check failed (proceeding): {_gate_err}")

    return handoff_chat_history
