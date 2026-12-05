"""
Stream Handler Context
======================
Defines StreamHandlerContext — the shared-state dataclass that flows
through every component of the _handle_chat_async tick pipeline.

Also provides build_sse_sender(), which converts the sse_sender closure
from _handle_chat_async into a standalone function that reads/mutates
StreamHandlerContext in place (replacing the nonlocal pattern).

Extracted from server.engine.routes in Phase A2 Step 3.

Public API:
    StreamHandlerContext  — dataclass; all shared locals from _handle_chat_async
    build_sse_sender(ctx, persist_draft_fn) -> Callable
        Returns the sse_sender closure wired to ctx.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from server.engine.agent_request import AgentRequest, SSEEvent
from server.engine.stream_accumulator import update_streaming_accumulator
from server.engine.heartbeat.stream_context import merge_stream_context


@dataclass
class StreamHandlerContext:
    """
    Packages all shared state that flows through the tick loop pipeline.

    Passed by reference — mutations inside tick loop components are
    immediately visible to the caller and all siblings.

    Fields marked # SET LATER are None/default at construction and must
    be populated before the tick loop starts.
    """

    # ── Request + identity ──────────────────────────────────────────────
    request: AgentRequest
    actual_session_id: Any            # UUID
    session_manager: Any              # SessionManager
    agent_manager: Any                # AgentManager
    project_root: Any                 # Path
    relay_dir: Any                    # Path

    # ── Session state ────────────────────────────────────────────────────
    session: Any                      # SessionSnapshot
    is_resumption: bool = False
    effective_prompt_version: str = "v2"

    # ── Loop + infrastructure ────────────────────────────────────────────
    loop: Any = None                  # AgentLoop  — SET LATER
    llm_callback: Any = None          # LLMCallbackWrapper — SET LATER
    stream_queue: Any = None          # asyncio.Queue — SET LATER
    main_loop: Any = None             # asyncio.AbstractEventLoop — SET LATER
    sse_sender: Any = None            # Callable — SET LATER via build_sse_sender

    # ── Content accumulation ─────────────────────────────────────────────
    accumulated_content_parts: List[Dict] = field(default_factory=list)
    full_response: Any = None         # str | list | None

    # ── Tick state ───────────────────────────────────────────────────────
    result: Any = None                # TickResult — SET LATER
    tick_count: int = 0
    last_heartbeat: float = 0.0
    heartbeat_interval: float = 5.0

    # ── Save/guard flags ─────────────────────────────────────────────────
    _mid_turn_saved: bool = False
    _relay_guard_saved: bool = False
    _p29_had_handoff: bool = False

    # ── Heartbeat state ──────────────────────────────────────────────────
    _hb_is_heartbeat: bool = False
    _hb_saved_state: Optional[Dict] = None
    _hb_handoff_count: int = 0
    _HB_MAX_HANDOFFS: int = 10

    # ── Tool tracking ────────────────────────────────────────────────────
    _p29_per_tool_accepted: List[Dict] = field(default_factory=list)

    # ── Persistence refs ─────────────────────────────────────────────────
    persister: Any = None             # ChatPersister
    metrics_collector: Any = None     # TurnMetricsCollector

    # ── Handler-level shared state (passed by reference from AgentRouteHandler) ─
    # heartbeat_handoff_registry is a class-level dict on AgentRouteHandler.
    # Pass the SAME dict object so mutations here are visible across requests.
    heartbeat_handoff_registry: Any = field(default_factory=dict)
    session_memory: Any = None        # SessionMemory instance from self.session_memory
    memory_store: Any = None          # MemoryStore instance from self.memory_store
    feature_flags: Any = None         # FeatureFlags instance from self.feature_flags

    # ── Path refs (needed by turn_finalizer + handoff_executor) ──────────
    chats_dir: Any = None             # Path — self.chats_dir from AgentRouteHandler

    # ── Derived / convenience ────────────────────────────────────────────
    chat_file: str = ""
    auto_approve: bool = False
    approval_policy: Any = None           # ApprovalPolicy — SET in chat_handler setup (T3.4)
    start_time: float = field(default_factory=time.time)
    agent_model: str = "gpt-5.1"


# ════════════════════════════════════════════════════════════════════════════
# SSE Sender
# ════════════════════════════════════════════════════════════════════════════

def build_sse_sender(
    ctx: StreamHandlerContext,
    persist_draft_fn: Callable,
) -> Callable:
    """
    Build the sse_sender closure wired to a StreamHandlerContext.

    persist_draft_fn signature:
        persist_draft_fn(session_id, chat_file, content_parts, agent_id, agent_name)

    The returned callable is thread-safe: it uses
    ctx.main_loop.call_soon_threadsafe to push events onto ctx.stream_queue
    from ThreadPoolExecutor workers (LLM streaming callbacks).

    It also:
    - Accumulates content parts into ctx.accumulated_content_parts
    - Records first-stream-event metrics in ctx.metrics_collector
    - Updates the global streaming accumulator for handle_stop()
    - Persists partial turn drafts on staged tool_result events

    Extracted from _handle_chat_async in Phase A2 Step 3.
    """
    def sse_sender(event_type: str, data: dict) -> None:
        try:
            payload = merge_stream_context(data, ctx.request.stream_context)
            ctx.main_loop.call_soon_threadsafe(
                ctx.stream_queue.put_nowait,
                SSEEvent(event_type, payload).to_sse()
            )
        except RuntimeError as e:
            if "closed" in str(e).lower():
                pass
            else:
                print(f" [Routes] Queue put error: {e}")
        except Exception as e:
            print(f" [Routes] Queue put error: {e}")

        # Phase 9: Capture time-to-first-token on first visible stream event
        try:
            if event_type in ('text_delta', 'delta', 'thought_delta', 'tool_start'):
                ctx.metrics_collector.record_first_stream_event(time.time())
        except Exception:
            pass  # Non-fatal

        # Phase 11: Record circuit breaker events in metrics + debug log
        try:
            if event_type == "warning" and isinstance(data, dict) and data.get("type") == "circuit_breaker":
                cb_reason = data.get("reason", "unknown")
                ctx.metrics_collector.record_circuit_breaker(cb_reason)
                try:
                    from server.engine.debug_logger import get_debug_logger
                    _cb_debug = get_debug_logger(str(ctx.relay_dir))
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
        # ════════════════════════════════════════════════════════════════
        try:
            # TEXT DELTAS
            if event_type in ('text_delta', 'delta'):
                text_chunk = data.get('text', data.get('chunk', ''))
                if text_chunk:
                    if ctx.accumulated_content_parts and ctx.accumulated_content_parts[-1].get('type') == 'text':
                        ctx.accumulated_content_parts[-1]['text'] += text_chunk
                    else:
                        ctx.accumulated_content_parts.append({'type': 'text', 'text': text_chunk})

            # THOUGHT START
            elif event_type == 'thought_start':
                ctx.accumulated_content_parts.append({
                    'type': 'thought',
                    'text': '',
                    'thinking_label': data.get('thinking_label', 'Thinking'),
                    '_streaming': True
                })

            # THOUGHT DELTA
            elif event_type == 'thought_delta':
                chunk = data.get('chunk', data.get('text', ''))
                if ctx.accumulated_content_parts and ctx.accumulated_content_parts[-1].get('type') == 'thought':
                    ctx.accumulated_content_parts[-1]['text'] += chunk
                else:
                    ctx.accumulated_content_parts.append({
                        'type': 'thought',
                        'text': chunk,
                        '_streaming': True
                    })

            # THOUGHT END
            elif event_type == 'thought_end':
                if ctx.accumulated_content_parts and ctx.accumulated_content_parts[-1].get('type') == 'thought':
                    ctx.accumulated_content_parts[-1]['duration_ms'] = data.get('duration_ms')
                    ctx.accumulated_content_parts[-1].pop('_streaming', None)

            # Fallback 'thought'
            elif event_type == 'thought':
                ctx.accumulated_content_parts.append({
                    'type': 'thought',
                    'text': data.get('text', data.get('content', '')),
                    'duration_ms': data.get('duration_ms'),
                    'thinking_label': data.get('thinking_label', 'Thinking')
                })

            # TOOL START
            elif event_type == 'tool_start':
                tool_call_id = data.get('id') or data.get('call_id') or data.get('tool_use_id')
                ctx.accumulated_content_parts.append({
                    'type': 'tool_use',
                    'id': tool_call_id,
                    'tool': data.get('tool') or data.get('name'),
                    'params': data.get('params', {}),
                    '_streaming': True
                })

            # TOOL DELTA
            elif event_type == 'tool_delta':
                if ctx.accumulated_content_parts and ctx.accumulated_content_parts[-1].get('type') == 'tool_use':
                    if data.get('params'):
                        existing_params = ctx.accumulated_content_parts[-1].get('params', {})
                        existing_params.update(data.get('params', {}))
                        ctx.accumulated_content_parts[-1]['params'] = existing_params

            # TOOL END
            elif event_type == 'tool_end':
                if ctx.accumulated_content_parts and ctx.accumulated_content_parts[-1].get('type') == 'tool_use':
                    ctx.accumulated_content_parts[-1].pop('_streaming', None)
                    if data.get('result'):
                        ctx.accumulated_content_parts[-1]['result'] = data.get('result')

            # TOOL USE (Anthropic format)
            elif event_type == 'tool_use':
                ctx.accumulated_content_parts.append({
                    'type': 'tool_use',
                    'id': data.get('id'),
                    'tool': data.get('tool') or data.get('name'),
                    'params': data.get('params', data.get('input', {}))
                })

            # TOOL RESULT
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
                # T8.1: Attach recall fields to tool_result
                if 'summary' in data:
                    _p22_tr_part['summary'] = data.get('summary')
                if 'retrieval_text' in data:
                    _p22_tr_part['retrieval_text'] = data.get('retrieval_text')
                if 'importance' in data:
                    _p22_tr_part['importance'] = data.get('importance')
                if 'summary_struct' in data:
                    _p22_tr_part['summary_struct'] = data.get('summary_struct')
                ctx.accumulated_content_parts.append(_p22_tr_part)

            # FUNCTION CALL (OpenAI format)
            elif event_type == 'function_call':
                ctx.accumulated_content_parts.append({
                    'type': 'tool_use',
                    'id': data.get('id') or data.get('call_id'),
                    'tool': data.get('name') or data.get('function'),
                    'params': data.get('arguments', data.get('params', {}))
                })

            # Update global accumulator for handle_stop()
            if ctx.accumulated_content_parts:
                update_streaming_accumulator(str(ctx.actual_session_id), ctx.accumulated_content_parts)

            if event_type == 'tool_result' and data.get('staged'):
                persist_draft_fn(
                    str(ctx.actual_session_id),
                    ctx.request.chat_file or "default.json",
                    ctx.accumulated_content_parts,
                    ctx.request.agent_id,
                    ctx.request.agent_config.get('name') if ctx.request.agent_config else ctx.request.agent_id,
                )

        except Exception as e:
            print(f" [Routes] Accumulator error (non-fatal): {e}")

    return sse_sender
