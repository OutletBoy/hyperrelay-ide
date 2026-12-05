"""
XAI Provider Adapter — Grok Responses API
==========================================
Extracted from ``LLMBridge._call_xai_sync()`` in T7.1 Phase 3 Step 3.

Entry point: ``call_async(request, ctx)``

Handles:
- XAI 2026 Responses API (``/v1/responses``) with SSE streaming
- Grok 4 native web search (``web_search``, ``x_search`` server-side tools)
- Client-side function tools (flattened OpenAI format)
- Reasoning summary / encrypted reasoning streams
- Phase 39 stream registry + XAI-specific partial snapshots
- Phase 36 vision (``input_image`` blocks)

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Union

import httpx

from server.engine.providers.context import ProviderCallContext

# ── Imports from llm_bridge (shared infrastructure) ─────────────────────
from server.engine.providers.streaming import ToolJsonStreamFilter
from server.engine.providers.stream_registry import (
    register_active_stream,
    unregister_active_stream,
    is_stop_requested,
    _XAI_STREAM_LOCK,
    _XAI_ACTIVE_RESPONSES,
    _XAI_PARTIAL_SNAPSHOTS,
    clear_xai_partial_snapshot,
)
from server.engine.prompt_builder import _build_web_search_behavior_prompt
from server.engine.providers.http_utils import (
    get_safe_tool_choice,
    stream_request_with_retry,
)
from server.engine.provider_dialects import format_tools_for_provider
from server.engine.providers.cost_telemetry import (
    parse_xai_usage,
    log_cache_telemetry,
)


async def call_async(
    request: "LLMRequest",
    ctx: ProviderCallContext,
) -> Union[str, Dict[str, Any]]:
    """
    Call XAI (Grok) API asynchronously via httpx streaming.

    Migrated from sync urllib to async httpx in T1.6.
    Every ``self.X`` is now ``ctx.X``.
    """
    session_id = None
    try:
        session_id = getattr(request, 'session_id', None) or getattr(request, 'sessionId', None)
        if session_id is not None:
            session_id = str(session_id)
    except Exception:
        session_id = None

    # Transform messages to XAi "Item" Schema (Responses API 2026)
    # See Phase 7.7 for identity handling / instructions concatenation
    xai_input_items = []
    # XAI FIX: Instructions must be a STRING, not a list.
    raw_inst = request.system_prompt
    final_instructions = "\n\n".join(raw_inst) if isinstance(raw_inst, list) else str(raw_inst)
    
    # DEBUG: Verify Instructions Type
    print(f"📦 [XAI FINAL CHECK] instructions type: {type(final_instructions)} | Length: {len(final_instructions)}")

    # T1.5: Full message list — context sizing handled upstream by T1.5 pipeline + Phase 13 Output Budget.
    # Legacy Phase 1.2 [-10:] hard slice REMOVED — it was destroying context.
    messages_list = list(request.messages)
    
    for msg in messages_list:
        content = msg.content
        
        # Handle User
        if msg.role == "user":
            item = {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": content}] # PROVEN: input_text is required
            }
            xai_input_items.append(item)
        
        # Handle Assistant (Sanitizer Disabled for Debugging)
        elif msg.role == "assistant":
            # SILENT HISTORY: Strip thought blocks
            # content = sanitize_message_content(content) # DISABLED for Raw Trace
            if content:
                item = {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "input_text", "text": content}] # MATCHING USER SCHEMA
                }
                xai_input_items.append(item)
                
        # Handle Tool Results (tool_output)
        elif msg.role == "tool":
            # User requirement: include id (call_id) and content block formatted as item
            # Attempt to retrieve tool_call_id from message
            call_id = getattr(msg, 'tool_call_id', None) or getattr(msg, 'name', 'unknown_id')
            item = {
                "type": "tool_output",
                "id": call_id,
                "content": [{"type": "text", "text": str(content)}] # Content list wrapper
            }
            xai_input_items.append(item)

    # Phase 36: Image Visibility - Inject attachments into LAST user message
    if getattr(request, 'image_attachments', None):
        # Find last user message in xai_input_items
        last_user_idx = -1
        for idx in range(len(xai_input_items) - 1, -1, -1):
            if xai_input_items[idx].get('role') == 'user':
                last_user_idx = idx
                break
        
        if last_user_idx != -1:
            # XAi structure: item['content'] is a list of blocks
            current_blocks = xai_input_items[last_user_idx].get('content', [])
            
            # Append images (Responses-style multimodal blocks)
            for img in request.image_attachments:
                current_blocks.append({
                    "type": "input_image",
                    "image_url": img.get('url', ''),
                    "detail": img.get('detail', 'high')
                })
            
            # Update in place
            xai_input_items[last_user_idx]['content'] = current_blocks
            print(f"🖼️ [LLM Bridge/XAi] Injected {len(request.image_attachments)} images into message {last_user_idx}")

    # Derive generation parameters
    agent_params: Dict[str, Any] = ctx.parameters or {}

    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 10.2: XAI 2026 Responses API - Corrected Schema Per Official Docs
    # ════════════════════════════════════════════════════════════════════════════
    # Per XAI docs: "Limited sampling params: Only temperature and top_p are respected"
    # max_tokens/max_output_tokens are NOT valid params for Responses API.
    # System prompts use role: "system" in input array (not instructions field).
    # ════════════════════════════════════════════════════════════════════════════

    # INJECT SYSTEM PROMPT AS SYSTEM MESSAGE (instructions field NOT supported)
    # Per xAI Hitchhiker's Guide: Use role: "system" in input array
    if final_instructions and final_instructions.strip():
        system_message = {
            "role": "system",
            "content": final_instructions
        }
        # Prepend system message to input (must be first)
        xai_input_items.insert(0, system_message)
        print(f"📋 [XAI] Injected system message ({len(final_instructions)} chars) into input array")

    # XAi Request Body (2026 Responses API - Per Official Docs)
    # NOTE: max_tokens is NOT a valid param - XAI manages output length internally
    # Per XAI docs: Only temperature and top_p are respected as sampling params
    request_body = {
        "model": ctx.model,
        "input": xai_input_items,        # 'input' key with system message first
        "stream": True,
        "temperature": request.temperature,  # User-configurable via UI
    }
    
    # Add top_p if specified in agent params
    top_p = agent_params.get("top_p")
    if top_p is not None:
        try:
            request_body["top_p"] = float(top_p)
        except (ValueError, TypeError):
            pass
    
    # DEBUG: Content Type Check
    if xai_input_items:
         last_item = xai_input_items[-1]
         # Handle both formats: simple {role, content} and complex {type, role, content: [{type, text}]}
         if isinstance(last_item.get('content'), list):
             content_type = last_item['content'][0].get('type', 'unknown') if last_item['content'] else "empty"
         else:
             content_type = "simple_string"
         print(f"🔥 [XAI CONTENT CHECK] Last Item Type: {content_type}, Role: {last_item.get('role', 'unknown')}")

    # Handle Max Turns (Agentic Depth)
    max_turns = agent_params.get("max_turns")
    if max_turns:
        try:
            request_body["max_turns"] = max(1, min(10, int(max_turns)))
            print(f"🧠 [XAi Native] Agentic Mode Enabled: max_turns={request_body['max_turns']}")
        except (ValueError, TypeError):
            pass
            
    # Handle Reasoning Effort (Grok 3 Only)
    # Phase 14: Prefer request-scoped override, fall back to agent_params
    reasoning_effort = getattr(request, 'reasoning_effort', None) or agent_params.get("reasoning_effort")
    if reasoning_effort and "grok-3" in ctx.model:
        request_body["reasoning_effort"] = reasoning_effort

    # HYBRID TOOLS: Native + Client
    # 1. Start with XAi Native Tools (Server-Side)
    # NOTE: Server-side tools (web_search, x_search) are ONLY
    # supported by Grok 4 family. Grok 3 Mini does NOT support them.
    # REMOVED code_interpreter: It runs on xAI's sandboxed servers, NOT the
    # user's machine. It cannot access project files, bypasses HyperRelay's
    # entire tool pipeline (checkpoints, firewall, VFS cache), and causes
    # hallucinated results when the model uses it for file operations.
    combined_tools = []
    is_grok_4_family = "grok-4" in ctx.model or "grok-code" in ctx.model
    
    if is_grok_4_family:
        combined_tools = [
            {"type": "web_search"},
            {"type": "x_search"},
        ]
        # Inject web search behavior prompt into system instructions
        _xai_ws_prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            has_proxy_search=False,
            provider="xai",
        )
        if _xai_ws_prompt:
            final_instructions = final_instructions + "\n\n" + _xai_ws_prompt if final_instructions else _xai_ws_prompt
            print(f"🌐 [XAI Web Search] Injected web search behavior prompt ({len(_xai_ws_prompt)} chars)")
    
    # 2. Add Client Tools (OpenAI format) -> Flattened for XAi
    # Dedicated formatting logic for XAi "Responses" API
    client_tools = format_tools_for_provider("openai", ctx.model, mode=ctx.interaction_mode)
    if client_tools:
        for tool in client_tools:
            if tool.get('type') == 'function' and 'function' in tool:
                fn = tool['function']
                # STRICT FLATTENING: name, description, parameters at root
                flat_tool = {
                    "type": "function",
                    "name": fn.get('name'),
                    "description": fn.get('description'),
                    "parameters": fn.get('parameters'),
                    "strict": fn.get('strict', True)
                }
                combined_tools.append(flat_tool)
        
    request_body["tools"] = combined_tools
    
    # Use centralized tool_choice helper for future-proof compatibility
    force_tool = getattr(request, 'force_tool_use', False)
    tool_choice_value = get_safe_tool_choice("xai", ctx.model, force_tool)
    if tool_choice_value is not None:
        request_body["tool_choice"] = tool_choice_value
    
    # DEBUG: Dump tool 3 (first client tool) to verify flattening
    if len(combined_tools) > 3:
        print(f"🔥 [XAI PAYLOAD DEBUG] tools[3]: {json.dumps(combined_tools[3], indent=2)}")

    # Headers with x-grok-conv-id for caching
    from pathlib import Path as _Path
    _project_root_path = _Path(ctx.project_root) if ctx.project_root else _Path(".")
    conv_id = f"hyperrelay-{uuid.uuid5(uuid.NAMESPACE_DNS, _project_root_path.name)}"
    
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {ctx.api_key}",
        "x-grok-conv-id": conv_id,
        "User-Agent": "HyperRelay/1.0"
    }

    # PHASE 9: Debug payload
    ctx.dump_debug_payload(request_body, context="xai_responses")
    
    # DEBUG: Final Gateway Check
    print(f"📡 [XAi GATEWAY CHECK] Payload Keys: {list(request_body.keys())}")
    print(f"⚙️ [XAi Params] max_turns={request_body.get('max_turns', 'NOT_SET')}, stream={request_body.get('stream')}")

    full_response: List[str] = []
    # PHASE 06.1-C2: xAI uses native tool calling, so don't emit speculative tool events
    stream_filter = ToolJsonStreamFilter(send_event=None)
    
    # Trackers
    content_parts: List[Dict[str, Any]] = []
    native_tool_calls: List[Dict[str, Any]] = []
    last_finish_reason: Optional[str] = None

    # T0 COST OPTIMIZATION: Capture usage from response.completed
    _response_usage: Optional[Dict[str, Any]] = None
    
    # State for Encrypted Reasoning
    encrypted_reasoning_blob = None
    
    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 10.1: Reasoning Event State Machine
    # ════════════════════════════════════════════════════════════════════════════
    # Track if we're currently in a reasoning block for proper thought_start/end events
    in_reasoning_block = False

    # TIMEOUT FIX: "NUCLEAR OPTION"
    # 15 minutes (900s) to handle extreme reasoning depths without cutoff.
    timeout_val = 900
    
    # PHASE 39: Use module-level is_stop_requested() utility
    def _is_stop_requested() -> bool:
        return is_stop_requested(session_id) if session_id else False

    def _snapshot_partial() -> None:
        if not session_id:
            return
        try:
            text_so_far = "".join(full_response)
            parts = []
            for p in content_parts:
                if isinstance(p, dict):
                    parts.append(dict(p))
            with _XAI_STREAM_LOCK:
                _XAI_PARTIAL_SNAPSHOTS[session_id] = {
                    "text": text_so_far,
                    "content_parts": parts,
                    "updated_at": time.time(),
                }
        except Exception:
            return

    last_snapshot_ts = 0.0

    buffer = ""

    try:
        # Using httpx stream with retry for robust connections
        async with stream_request_with_retry(
            provider_key="xai",
            method="POST",
            url="https://api.x.ai/v1/responses",
            headers=headers,
            json_body=request_body,
            timeout=httpx.Timeout(connect=10.0, read=float(timeout_val), write=30.0, pool=30.0),
            max_retries=2,
        ) as handle:
            # Raise for non-2xx status codes (429 already retried by wrapper)
            handle.response.raise_for_status()

            if session_id:
                with _XAI_STREAM_LOCK:
                    _XAI_ACTIVE_RESPONSES[session_id] = handle
                # PHASE 39: Also register in universal registry
                register_active_stream(session_id, handle)

            try:
                async for line in handle.aiter_lines():
                    if session_id and _is_stop_requested():
                        _snapshot_partial()
                        break

                    # RAW SIGNAL TRACE (ENABLED for debugging 0-chunk issue)
                    if line.strip():
                        print(f"📡 [XAI RAW SIGNAL] {line.strip()[:200]}")
                    buffer += line + "\n"

                    if '\n' in buffer:
                        lines = buffer.split('\n')
                        buffer = lines[-1]

                        for event_line in lines[:-1]:
                            if event_line.startswith('data: '):
                                json_str = event_line[6:]
                                if json_str.strip() == '[DONE]':
                                    continue
                                if json_str.strip() == '[DONE]':
                                    continue
                                try:
                                    chunk_data = json.loads(json_str)

                                    # PARSER UPDATE: Handle Native Responses API Events
                                    event_type = chunk_data.get('type')

                                    # ════════════════════════════════════════════════════════════════
                                    # PHASE 10.1: XAI 2026 SSE Event Handlers (Corrected Labels)
                                    # ════════════════════════════════════════════════════════════════

                                    # Case A: Text Delta (response.output_text.delta)
                                    if event_type == 'response.output_text.delta':
                                        # Close reasoning block if transitioning to text
                                        if in_reasoning_block:
                                            ctx.send_event("thought_end", {})
                                            in_reasoning_block = False
                                        content_text = chunk_data.get('delta')
                                        if content_text:
                                            visible, raw = stream_filter.filter_chunk(content_text)
                                            full_response.append(raw)
                                            if visible:
                                                ctx.send_event("text_delta", {"chunk": visible})
                                                ctx.update_accumulator(content_parts, "text", visible)

                                        if session_id:
                                            now_ts = time.time()
                                            if (now_ts - last_snapshot_ts) >= 0.5:
                                                last_snapshot_ts = now_ts
                                                _snapshot_partial()

                                    # Case B: Reasoning Summary Delta (response.reasoning_summary_text.delta)
                                    # CRITICAL: Grok 4.x uses 'reasoning_summary_text' NOT 'reasoning_text'
                                    # This is the human-readable reasoning summary for thought bubbles
                                    elif event_type == 'response.reasoning_summary_text.delta':
                                        reasoning_text = chunk_data.get('delta')
                                        if reasoning_text:
                                            # Emit thought_start on first reasoning chunk
                                            if not in_reasoning_block:
                                                ctx.send_event("thought_start", {})
                                                in_reasoning_block = True
                                            # Emit as 'thought_delta' for UI bubbles
                                            ctx.send_event("thought_delta", {"chunk": reasoning_text})
                                            ctx.update_accumulator(content_parts, "thought", reasoning_text)

                                        if session_id:
                                            now_ts = time.time()
                                            if (now_ts - last_snapshot_ts) >= 0.5:
                                                last_snapshot_ts = now_ts
                                                _snapshot_partial()

                                    # Case B-ALT: Legacy reasoning_text.delta (fallback for older models)
                                    elif event_type == 'response.reasoning_text.delta':
                                        reasoning_text = chunk_data.get('delta')
                                        if reasoning_text:
                                            if not in_reasoning_block:
                                                ctx.send_event("thought_start", {})
                                                in_reasoning_block = True
                                            ctx.send_event("thought_delta", {"chunk": reasoning_text})
                                            ctx.update_accumulator(content_parts, "thought", reasoning_text)

                                        if session_id:
                                            now_ts = time.time()
                                            if (now_ts - last_snapshot_ts) >= 0.5:
                                                last_snapshot_ts = now_ts
                                                _snapshot_partial()

                                    # Case C: Response completed - close any open reasoning block
                                    elif event_type == 'response.completed' or event_type == 'response.done':
                                        if in_reasoning_block:
                                            ctx.send_event("thought_end", {})
                                            in_reasoning_block = False
                                        # T0 COST: Capture usage from completed response
                                        _completed_resp = chunk_data.get('response', {})
                                        if _completed_resp:
                                            _ru = _completed_resp.get('usage')
                                            if _ru:
                                                _response_usage = _ru

                                    # ════════════════════════════════════════════════════════════════
                                    # Case D: Tool Calls via response.output_item.added/done
                                    # XAI 2026 sends tool calls as output items, not in choices/delta
                                    # Format: {"type":"response.output_item.added","item":{"type":"function_call","name":"...","arguments":"..."}}
                                    # ════════════════════════════════════════════════════════════════
                                    elif event_type in ('response.output_item.added', 'response.output_item.done'):
                                        item = chunk_data.get('item', {})
                                        item_type = item.get('type', '')

                                        # Handle web_search_call items (native web search)
                                        if item_type == 'web_search_call':
                                            ws_status = item.get('status', 'searching')
                                            # Extract query if available (xAI may include it)
                                            ws_query = item.get('query', '') or item.get('search_query', '')
                                            if event_type == 'response.output_item.added':
                                                print(f"🌐 [XAI Web Search] web_search_call started (status={ws_status}, query={ws_query!r})")
                                                print(f"🔍 [XAI Web Search] Full item keys: {list(item.keys())}")
                                                if ctx.send_event:
                                                    ctx.send_event('web_search_start', {
                                                        'status': 'searching',
                                                        'query': ws_query,
                                                    })
                                            elif event_type == 'response.output_item.done':
                                                # On completion, re-check for query in case it wasn't in the added event
                                                ws_query = ws_query or item.get('query', '') or item.get('search_query', '')
                                                print(f"🌐 [XAI Web Search] web_search_call done (status={ws_status}, query={ws_query!r})")
                                                print(f"🔍 [XAI Web Search] Done item keys: {list(item.keys())}")
                                                if ctx.send_event:
                                                    ctx.send_event('web_search_end', {
                                                        'status': ws_status,
                                                        'query': ws_query,
                                                    })
                                            continue

                                        # Handle function_call items (tool calls)
                                        elif item_type == 'function_call' or 'arguments' in item:
                                            func_name = item.get('name', 'unknown_tool')
                                            func_args_str = item.get('arguments', '{}')
                                            call_id = item.get('call_id') or item.get('id') or f"xai_call_{len(native_tool_calls)}"

                                            try:
                                                # Parse the arguments JSON string
                                                func_args = json.loads(func_args_str) if isinstance(func_args_str, str) else func_args_str
                                            except json.JSONDecodeError:
                                                print(f"⚠️ [XAi Tool] Failed to parse arguments: {func_args_str[:100]}...")
                                                func_args = {}

                                            # Only add on 'done' to avoid duplicates, or on 'added' if no 'done' follows
                                            if event_type == 'response.output_item.done':
                                                native_tool_calls.append({
                                                    "name": func_name,
                                                    "args": func_args,
                                                    "id": call_id
                                                })
                                                print(f"🔧 [XAi Tool Call] {func_name}({json.dumps(func_args)[:100]}...)")

                                    # Fallback: OpenAI/Legacy structure
                                    choices = chunk_data.get('choices', [])
                                    if not choices:
                                        continue

                                    choice = choices[0]
                                    delta = choice.get('delta', {})
                                    msg = choice.get('message', {})

                                    # Track finish reason
                                    if 'finish_reason' in choice:
                                        last_finish_reason = choice['finish_reason']

                                    # 1. TEXT DELTA
                                    content_text = delta.get('content') or msg.get('content')
                                    if content_text:
                                        visible, raw = stream_filter.filter_chunk(content_text)
                                        full_response.append(raw)
                                        if visible:
                                            ctx.send_event("text_delta", {"chunk": visible})
                                            ctx.update_accumulator(content_parts, "text", visible)

                                    # 2. TOOL CALLS (Single Chunk)
                                    # XAi agentic tool calls come in one chunk, usually in 'message' or 'delta'
                                    tool_calls = delta.get('tool_calls') or msg.get('tool_calls')
                                    if tool_calls:
                                        for tc in tool_calls:
                                            if tc.get('type') == 'function':
                                                func = tc.get('function', {})
                                                native_tool_calls.append({
                                                    "name": func.get('name'),
                                                    "args": json.loads(func.get('arguments', '{}')),
                                                    "id": tc.get('id')
                                                })
                                                # Airlock Check: Generate Image
                                                if func.get('name') == 'generate_image':
                                                    print(f"🎨 [XAi Creative] Intercepted generate_image call")

                                    # 3. ENCRYPTED REASONING (Final)
                                    # Check for reasoning.encrypted_content in 'include' extras or message
                                    reasoning = chunk_data.get('reasoning', {})
                                    if 'encrypted_content' in reasoning:
                                        encrypted_reasoning_blob = reasoning['encrypted_content']
                                        print(f"🔐 [XAi Native] Captured encrypted reasoning blob ({len(encrypted_reasoning_blob)} chars)")

                                except json.JSONDecodeError:
                                    print(f"❌ [XAi JSON Error] Failed to parse: {json_str[:50]}...")
                                except Exception as e:
                                    # CATCH-ALL: Prevent stream crash on processing errors
                                    print(f"⚠️ [XAi Stream Error] {e} | Payload: {json_str[:50]}...")
                                    import traceback
                                    print(f"DEBUG TRACE: {traceback.format_exc()}")
            except Exception as stream_e:
                if session_id and _is_stop_requested():
                    _snapshot_partial()
                else:
                    raise stream_e

        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 10.2: CRITICAL FIX - Process remaining buffer content after stream ends
        # ════════════════════════════════════════════════════════════════════════════
        # BUG: When stream ends, any remaining content in 'buffer' was being discarded.
        # This caused response truncation mid-word (e.g., "wrap" instead of "wrapped").
        # ════════════════════════════════════════════════════════════════════════════
        if buffer.strip():
            # Process any remaining buffered content
            if buffer.startswith('data: '):
                json_str = buffer[6:]
                if json_str.strip() and json_str.strip() != '[DONE]':
                    try:
                        chunk_data = json.loads(json_str)
                        # Handle text content from final chunk
                        choices = chunk_data.get('choices', [])
                        if choices:
                            choice = choices[0]
                            delta = choice.get('delta', {})
                            msg = choice.get('message', {})
                            content_text = delta.get('content') or msg.get('content')
                            if content_text:
                                visible, raw = stream_filter.filter_chunk(content_text)
                                full_response.append(raw)
                                if visible:
                                    ctx.send_event("text_delta", {"chunk": visible})
                                    ctx.update_accumulator(content_parts, "text", visible)
                            # Track finish reason
                            if 'finish_reason' in choice:
                                last_finish_reason = choice['finish_reason']
                        # Also check for XAI native format
                        event_type = chunk_data.get('type')
                        if event_type == 'response.output_text.delta':
                            content_text = chunk_data.get('delta')
                            if content_text:
                                visible, raw = stream_filter.filter_chunk(content_text)
                                full_response.append(raw)
                                if visible:
                                    ctx.send_event("text_delta", {"chunk": visible})
                    except json.JSONDecodeError:
                        print(f"⚠️ [XAi] Failed to parse final buffer: {buffer[:50]}...")

        # Flush any remaining VISIBLE content from stream filter (for UI display only)
        # NOTE: Do NOT add to full_response - it already has raw content from filter_chunk()
        remaining_visible = stream_filter.flush()
        if remaining_visible:
            # Only emit to UI, don't duplicate in full_response
            ctx.send_event("text_delta", {"chunk": remaining_visible})
            ctx.update_accumulator(content_parts, "text", remaining_visible)

        print(f"🏁 [XAi Stream Exit] Loop finished. Full Response chunks: {len(full_response)}, Tool Calls: {len(native_tool_calls)}")
        if last_finish_reason:
            print(f"🏁 [XAi Finish Reason] {last_finish_reason}")
        if native_tool_calls:
            print(f"🔧 [XAi Tools] Captured {len(native_tool_calls)} tool call(s): {[tc['name'] for tc in native_tool_calls]}")

        # PHASE 10.1: Close any open reasoning block on stream end
        if in_reasoning_block:
            ctx.send_event("thought_end", {})
            in_reasoning_block = False

        # Final Cleanup
        text_content = "".join(full_response)

        # If we captured encrypted reasoning, we probably want to attach it to the response object
        # so the AgentManager can store it for the next turn.
        if encrypted_reasoning_blob:
            # We can inject it into a special field in the returned dict
            pass

        if session_id and _is_stop_requested():
            _snapshot_partial()
            last_finish_reason = last_finish_reason or "STOP"

        # T0 COST OPTIMIZATION: Log cache telemetry
        if _response_usage:
            _ct = parse_xai_usage(model=ctx.model, usage=_response_usage)
            _cost_data_dir = os.path.join(ctx.relay_dir, "cost") if ctx.relay_dir else None
            log_cache_telemetry(_ct, data_dir=_cost_data_dir)

        return {
            "text": text_content,
            "content_parts": content_parts,
            "native_tool_calls": native_tool_calls,
            "finish_reason": last_finish_reason,
            "xai_encrypted_reasoning": encrypted_reasoning_blob
        }

    except httpx.HTTPStatusError as e:
        error_body = ""
        try:
            error_body = e.response.text[:500]
        except Exception:
            pass
        print(f"❌ [XAi Native] HTTPError {e.response.status_code}: {error_body}")
        raise RuntimeError(f"XAi API error: {e.response.status_code} - {error_body[:300]}")
    except Exception as e:
        if session_id and _is_stop_requested():
            _snapshot_partial()
            text_content = "".join(full_response)
            return {
                "text": text_content,
                "content_parts": content_parts,
                "native_tool_calls": native_tool_calls,
                "finish_reason": "STOP",
                "xai_encrypted_reasoning": encrypted_reasoning_blob
            }
        raise
    finally:
        if session_id:
            with _XAI_STREAM_LOCK:
                _XAI_ACTIVE_RESPONSES.pop(session_id, None)
            # PHASE 39: Also unregister from universal registry
            unregister_active_stream(session_id)
            if not _is_stop_requested():
                clear_xai_partial_snapshot(session_id)
