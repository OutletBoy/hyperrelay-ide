"""
Anthropic Provider Adapter — Claude Messages API
=================================================
Extracted from ``LLMBridge._call_claude_sync()`` in T7.1 Phase 3 Step 2.

Entry point: ``call_async(request, ctx)``

Handles:
- Claude Messages API with SSE streaming
- Phase 1.4 Total Immersion: extended thinking, interleaved reasoning,
  budget_tokens (legacy 4.5), adaptive thinking (4.6 GA)
- Continuity Rule: thinking block signature capture + re-injection
- Native ``tool_use`` blocks (tool_start / tool_delta / tool_end)
- T1.4 Anthropic native web search (``server_tool_use``, ``web_search_tool_result``)
- Phase 36 vision / image injection (base64 content blocks)
- Phase 39 stream registry for stop detection
- Phase 40 tool disable

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Union

import httpx

from server.engine.providers.context import ProviderCallContext

# ── Imports from llm_bridge (shared infrastructure) ─────────────────────
from server.engine.providers.streaming import ToolJsonStreamFilter
from server.engine.providers.stream_registry import (
    register_active_stream,
    unregister_active_stream,
    is_stop_requested,
)
from server.engine.prompt_builder import _build_web_search_behavior_prompt
from server.engine.llm_utils import sanitize_message_content
from server.engine.providers.http_utils import (
    get_safe_tool_choice,
    stream_request_with_retry,
)
from server.engine.provider_dialects import format_tools_for_provider
from server.engine.web_search_config import (
    resolve_web_search_capability,
    get_web_search_tool_definition,
)
from server.engine.providers.cost_telemetry import (
    parse_anthropic_usage,
    log_cache_telemetry,
)


async def call_async(
    request: "LLMRequest",
    ctx: ProviderCallContext,
) -> Union[str, Dict[str, Any]]:
    """
    Call Claude API asynchronously via httpx streaming.

    Phase 1.4: Anthropic "Total Immersion" - Native Extended Thinking,
    Beta Effort, and Interleaved Reasoning for Claude 4/4.5 family.

    Migrated from sync urllib to async httpx in T1.6.
    Every ``self.X`` is now ``ctx.X``.
    """
    # PHASE 39: Extract session_id for stop detection
    _session_id = None
    try:
        _session_id = getattr(request, 'session_id', None)
        if _session_id is not None:
            _session_id = str(_session_id)
    except Exception:
        _session_id = None

    # Convert messages for Claude (with SILENT HISTORY sanitization)
    # T1.5: Full message list — context sizing handled upstream by T1.5 pipeline + Phase 13 Output Budget.
    # Legacy Phase 1.2 [-10:] hard slice REMOVED — it was destroying context.
    claude_messages = []
    messages_list = list(request.messages)
    msg_count = len(messages_list)
    
    for i, msg in enumerate(messages_list):
        role = "user" if msg.role in ("user", "system") else "assistant"
        content = msg.content
        # SILENT HISTORY: Strip thought blocks from assistant messages
        if role == "assistant":
            content = sanitize_message_content(content)
        
        # PRO IDE: Last 8 messages fully preserved, only huge old messages trimmed
        # REMOVED: 500 char limit was destroying handoffs and file reads
        is_recent = i >= (msg_count - 8)
        if not is_recent and len(content) > 50000:
            content = content[:50000] + "... [truncated - 50k limit]"
        
        if content:  # Only add if content remains after sanitization
            claude_messages.append({"role": role, "content": content})
    
    # ================================================================
    # PHASE 9.9.4: ROLE ALTERNATION ENFORCEMENT
    # Claude API REQUIRES alternating user/assistant roles. Having two
    # consecutive messages with the same role causes empty responses
    # with finish_reason=None, triggering infinite nudge loops.
    # This commonly happens after handoffs when system messages (converted
    # to user role) follow user messages.
    # ================================================================
    if len(claude_messages) > 1:
        merged_messages = []
        for msg in claude_messages:
            if merged_messages and merged_messages[-1]["role"] == msg["role"]:
                # Merge consecutive same-role messages
                merged_messages[-1]["content"] += "\n\n" + msg["content"]
            else:
                merged_messages.append(msg.copy())
        
        if len(merged_messages) < len(claude_messages):
            print(f"🔗 [Claude] Merged {len(claude_messages)} messages into {len(merged_messages)} (role alternation fix)")
        claude_messages = merged_messages

    # Phase 36: Image Visibility - Inject attachments into LAST user message
    if getattr(request, 'image_attachments', None):
        # Find last user message
        last_user_idx = -1
        for idx in range(len(claude_messages) - 1, -1, -1):
            if claude_messages[idx]['role'] == 'user':
                last_user_idx = idx
                break
        
        if last_user_idx != -1:
            # Convert content to list if string
            current_content = claude_messages[last_user_idx]['content']
            if isinstance(current_content, str):
                new_content = [{"type": "text", "text": current_content}]
            elif isinstance(current_content, list):
                new_content = current_content
            else:
                new_content = []

            # Append images in Claude format
            for img in request.image_attachments:
                new_content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img.get('mime', 'image/png'),
                        "data": img.get('base64', '')  # Use raw base64 data
                    }
                })
            
            claude_messages[last_user_idx]['content'] = new_content
            print(f"🖼️ [LLM Bridge/Claude] Injected {len(request.image_attachments)} images into message {last_user_idx}")
    
    # ================================================================
    # PHASE 1.4: CONTINUITY RULE - Inject thinking blocks WITH SIGNATURE
    # When extended thinking + tools are used, thinking blocks must be
    # included in the last assistant message for subsequent API calls.
    # CRITICAL: The signature field MUST be preserved or API returns 400.
    # ================================================================
    if request.thinking_blocks and claude_messages:
        # PHASE 1 FIX (2026-01-06): Only inject blocks with valid signatures
        # Anthropic API returns 400 "signature: Field required" if we inject
        # thinking blocks without signatures. Skip injection entirely if
        # no valid signatures are present to prevent infinite error loops.
        valid_blocks = [tb for tb in request.thinking_blocks if tb.get("signature")]
        
        if not valid_blocks:
            print(f"⚠️ [Claude Continuity] SKIPPING injection - {len(request.thinking_blocks)} blocks have no signatures")
        else:
            # Find the last assistant message and inject thinking blocks
            for i in range(len(claude_messages) - 1, -1, -1):
                if claude_messages[i].get("role") == "assistant":
                    # Build content array with thinking blocks + original content
                    original_content = claude_messages[i].get("content", "")
                    content_blocks = []
                    
                    # Add thinking blocks first - ONLY those with valid signatures
                    for tb in valid_blocks:
                        thinking_block = {
                            "type": "thinking",
                            "thinking": tb.get("thinking", ""),
                            "signature": tb["signature"]  # Guaranteed to exist
                        }
                        print(f"🔐 [Claude Continuity] Including signature in request")
                        content_blocks.append(thinking_block)
                    
                    # Add original text content
                    if original_content:
                        content_blocks.append({
                            "type": "text",
                            "text": original_content
                        })
                    
                    claude_messages[i]["content"] = content_blocks
                    print(f"🔗 [Claude Continuity] Injected {len(valid_blocks)} thinking blocks (with signatures) into assistant message")
                    break
    
    # NATIVE TOOL CALLING: Add tools to API request
    native_tools = format_tools_for_provider(ctx.provider, ctx.model, mode=ctx.interaction_mode)
    print(f"🔧 [Claude Native Tools] Adding {len(native_tools)} tool definitions (mode={ctx.interaction_mode})")
    
    # ================================================================
    # PHASE 1.4: TOTAL IMMERSION - THINKING/EFFORT MATRIX
    # ================================================================
    agent_params: Dict[str, Any] = ctx.parameters or {}
    
    # ================================================================
    # T1.4: NATIVE WEB SEARCH — Anthropic server tool injection
    # Claude supports web_search_20250305 as a server-side tool.
    # Unlike Gemini's proxy pattern, Claude executes searches natively
    # via Anthropic's servers. No proxy or secondary API call needed.
    #
    # CRITICAL: execute_web_search is a Gemini-only proxy workaround.
    # It must NEVER appear in Claude's tool list. If Claude calls it,
    # loop.py rejects it with "no Gemini API key" since the interceptor
    # only handles Google provider. Strip unconditionally as defense.
    # ================================================================
    native_tools = [t for t in native_tools if t.get("name") != "execute_web_search"]
    
    _ws_capability = resolve_web_search_capability("anthropic", ctx.model, agent_params)
    _claude_has_native_search = False
    _claude_system_supplement = ""
    
    if _ws_capability:
        _ws_tool_def = get_web_search_tool_definition(_ws_capability, agent_params)
        if _ws_tool_def:
            native_tools.append(_ws_tool_def)
            _claude_has_native_search = True
            print(f"\U0001f50d [Web Search] Tier 1: {_ws_capability.tool_type} injected for {ctx.model}")
            _claude_system_supplement = _build_web_search_behavior_prompt(
                has_native_search=True,
                has_proxy_search=False,
                provider="anthropic",
            )
    
    # Phase 14: Prefer request-scoped override, fall back to agent_params
    _claude_ext_thinking = getattr(request, 'extended_thinking_enabled', None)
    if _claude_ext_thinking is None:
        extended_thinking_enabled = agent_params.get('extended_thinking_enabled', False)
    else:
        extended_thinking_enabled = bool(_claude_ext_thinking)
    reasoning_effort = str(agent_params.get('reasoning_effort', 'medium')).lower()
    
    # Detect model generation for thinking/effort branching
    model_lower = ctx.model.lower()
    is_46 = ('4-6' in model_lower or '4.6' in model_lower)
    is_opus = 'opus' in model_lower
    is_opus_45 = (is_opus and not is_46 and ('4.5' in ctx.model or '4-5' in model_lower or '45' in model_lower))
    
    # Use centralized tool_choice helper for future-proof compatibility
    force_tool = getattr(request, 'force_tool_use', False)
    tool_choice_value = get_safe_tool_choice("anthropic", ctx.model, force_tool, extended_thinking_enabled)
    
    # Build final system prompt with web search behavior supplement
    _final_system_prompt = request.system_prompt
    if _claude_system_supplement:
        _final_system_prompt = _final_system_prompt + "\n\n" + _claude_system_supplement
    
    # T0 COST OPTIMIZATION: Convert system prompt to array format with
    # cache_control breakpoint. Anthropic caches the system prompt prefix
    # across turns — cache read = 0.1x base price (90% savings on input).
    # If the prompt is below the model's minimum cacheable token count,
    # the API silently skips caching with no error.
    _system_with_cache = [
        {
            "type": "text",
            "text": _final_system_prompt,
            "cache_control": {"type": "ephemeral"},
        }
    ]

    request_body: Dict[str, Any] = {
        "model": ctx.model,
        "max_tokens": request.max_tokens,
        "system": _system_with_cache,
        "messages": claude_messages,
        "stream": True,
    }
    
    # Only include tools when available (strict_chat → empty list → omit entirely)
    if native_tools:
        request_body["tools"] = native_tools
        # Only add tool_choice if supported by model/mode combination
        if tool_choice_value is not None:
            request_body["tool_choice"] = tool_choice_value
    
    # Build headers with beta features
    headers = {
        'Content-Type': 'application/json',
        'x-api-key': ctx.api_key,
        'anthropic-version': '2023-06-01'
    }
    
    if extended_thinking_enabled:
        # ────────────────────────────────────────────────────────
        # CLAUDE 4.6: Adaptive thinking (GA) — no beta headers
        # Per Anthropic 2026-02 spec:
        #   - thinking: {type: "adaptive"} replaces deprecated budget_tokens
        #   - effort parameter is GA (output_config.effort), no beta header
        #   - Opus 4.6: interleaved thinking automatic, no beta header
        #   - Sonnet 4.6: also supports adaptive (auto-interleaved)
        #   - Effort levels: low, medium, high, max (max = Opus 4.6 only)
        # ────────────────────────────────────────────────────────
        if is_46:
            # No beta headers needed — adaptive thinking and effort are GA
            request_body["thinking"] = {"type": "adaptive"}
            
            effort_map = {"low": "low", "medium": "medium", "high": "high", "max": "max", "none": "low"}
            resolved_effort = effort_map.get(reasoning_effort, "high")
            # Guard: 'max' is Opus 4.6 only; downgrade to 'high' for Sonnet 4.6
            if resolved_effort == "max" and not is_opus:
                resolved_effort = "high"
                print(f"⚠️ [Claude 4.6] Effort 'max' downgraded to 'high' (Sonnet 4.6 does not support 'max')")
            request_body["output_config"] = {"effort": resolved_effort}
            
            print(f"🧠 [Claude 4.6 Adaptive] thinking={{type: adaptive}}, effort={resolved_effort} (model={ctx.model})")
        else:
            # ────────────────────────────────────────────────────
            # LEGACY (4.5 and below): budget_tokens + beta headers
            # ────────────────────────────────────────────────────
            beta_parts = ["interleaved-thinking-2025-05-14"]
            if is_opus_45:
                beta_parts.insert(0, "effort-2025-11-24")
            headers['anthropic-beta'] = ','.join(beta_parts)
            print(f"🧠 [Claude Total Immersion] Extended thinking ENABLED with beta headers: {headers['anthropic-beta']}")
            
            # THINKING CONFIG: budget_tokens at 80% of max_tokens
            # Per Anthropic 2025 spec: budget_tokens should leave room for final answer text
            # Protection: min 1024, must be < max_tokens, handle edge cases
            if request.max_tokens < 2048:
                budget_tokens = max(1024, int(request.max_tokens * 0.5))
                print(f"⚠️ [Claude] Small max_tokens ({request.max_tokens}), using 50% budget")
            else:
                budget_tokens = max(1024, int(request.max_tokens * 0.8))
            
            # CRITICAL: budget_tokens must be strictly less than max_tokens
            budget_tokens = min(budget_tokens, request.max_tokens - 1)
            
            request_body["thinking"] = {
                "type": "enabled",
                "budget_tokens": budget_tokens
            }
            print(f"🧠 [Claude Total Immersion] Thinking budget: {budget_tokens} tokens (max: {request.max_tokens})")
            
            # OUTPUT CONFIG: For Opus 4.5, add effort slider
            if is_opus_45:
                effort_map = {"low": "low", "medium": "medium", "high": "high", "none": "low"}
                request_body["output_config"] = {
                    "effort": effort_map.get(reasoning_effort, "medium")
                }
                print(f"🧠 [Claude Opus 4.5] Output effort: {reasoning_effort}")
        
        # AUTO-CLEANING: Strip temperature, top_k, top_p when thinking enabled
        # These cause API validation errors regardless of model generation
        if request.temperature:
            print(f"🧹 [Claude Auto-Clean] Stripping temperature (thinking enabled)")
    else:
        # Standard config without thinking - include temperature
        # Claude API only accepts temperature 0-1 (unlike Gemini 0-2)
        clamped_temp = min(1.0, max(0.0, request.temperature))
        request_body["temperature"] = clamped_temp
        if clamped_temp != request.temperature:
            print(f"🔧 [Claude] Temperature clamped from {request.temperature} to {clamped_temp} (API max: 1.0)")
    
    # PHASE 9: Debug payload dump for Anthropic
    ctx.dump_debug_payload(request_body, context="anthropic_messages")
    
    full_response: List[str] = []
    # PHASE 06.1-C2: Anthropic uses native tool_use blocks, so don't emit speculative tool events
    stream_filter = ToolJsonStreamFilter(send_event=None)

    # T0 COST OPTIMIZATION: Capture usage from SSE events for cache telemetry
    _msg_start_usage: Optional[Dict[str, Any]] = None
    _msg_delta_usage: Optional[Dict[str, Any]] = None
    
    # ================================================================
    # PHASE 1.4: STATE-AWARE INTERLEAVED THINKING PARSER
    # ================================================================
    # Track content_block index for interleaved transitions
    current_block_index: int = -1
    current_block_type: Optional[str] = None
    in_thinking: bool = False
    thinking_block_count: int = 0
    
    # Tool use tracking
    native_tool_calls: List[Dict[str, Any]] = []
    current_tool_use: Optional[Dict[str, Any]] = None
    tool_input_buffer: str = ""
    last_stop_reason: Optional[str] = None
    
    # Thinking blocks for Continuity Rule (2025 Tool Turn Rule)
    thinking_blocks: List[Dict[str, Any]] = []
    current_thinking_content: str = ""
    current_thinking_signature: str = ""  # PHASE 2: Capture signature at block_start

    # T1.4: Server tool use tracking (Anthropic native web search)
    current_server_tool_use: Optional[Dict[str, Any]] = None
    server_tool_input_buffer: str = ""
    last_server_tool_id: str = ""
    web_search_results_collected: List[Dict[str, Any]] = []

    # PHASE 1.4: Content-Part Accumulator
    content_parts: List[Dict[str, Any]] = []

    try:
        async with stream_request_with_retry(
            provider_key="anthropic",
            method="POST",
            url="https://api.anthropic.com/v1/messages",
            headers=headers,
            json_body=request_body,
            timeout=httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=30.0),
            max_retries=2,
        ) as handle:
            # Raise for non-2xx status codes (429 already retried by wrapper)
            handle.response.raise_for_status()

            # PHASE 39: Register stream so handle_stop() can close it
            if _session_id:
                register_active_stream(_session_id, handle)

            buffer = ""
            async for line in handle.aiter_lines():
                # PHASE 39: Check stop on each chunk to save tokens
                if _session_id and is_stop_requested(_session_id):
                    print(f"🛑 [Claude] Stop requested - breaking stream")
                    break

                buffer += line + "\n"
                
                if '\n' in buffer:
                    lines = buffer.split('\n')
                    buffer = lines[-1]
                    
                    for event_line in lines[:-1]:
                        if event_line.startswith('data: '):
                            json_str = event_line[6:]
                            if json_str.strip() == '[DONE]':
                                continue
                            try:
                                chunk_data = json.loads(json_str)
                                event_type = chunk_data.get('type', '')
                                
                                # T0 COST: Capture usage from message_start
                                if event_type == 'message_start':
                                    _msg_obj = chunk_data.get('message', {})
                                    _msg_start_usage = _msg_obj.get('usage')

                                # Track stop reason + capture usage from message_delta
                                if event_type == 'message_delta':
                                    delta = chunk_data.get('delta', {})
                                    if 'stop_reason' in delta:
                                        last_stop_reason = delta['stop_reason']
                                        # T1.4: Log pause_turn for web search debugging
                                        if delta['stop_reason'] == 'pause_turn':
                                            print(f"\u23f8\ufe0f [Claude Web Search] pause_turn received \u2014 long search in progress")
                                    # T0 COST: Capture output token count
                                    _du = chunk_data.get('usage')
                                    if _du:
                                        _msg_delta_usage = _du
                                
                                # ========================================
                                # CONTENT_BLOCK_START: New block beginning
                                # ========================================
                                if event_type == 'content_block_start':
                                    current_block_index = chunk_data.get('index', 0)
                                    content_block = chunk_data.get('content_block', {})
                                    block_type = content_block.get('type', '')
                                    current_block_type = block_type
                                    
                                    if block_type == 'thinking':
                                        # INTERLEAVED THINKING: New thought block
                                        in_thinking = True
                                        thinking_block_count += 1
                                        current_thinking_content = ""
                                        # PHASE 2: Capture signature at content_block_start
                                        # Anthropic sends the signature HERE, not at content_block_stop
                                        current_thinking_signature = content_block.get('signature', '')
                                        if current_thinking_signature:
                                            print(f"🔐 [Claude Continuity] Captured signature at block_start: {current_thinking_signature[:30]}...")
                                        # PHASE 1.6: Add opening tag at block start for chronological order
                                        full_response.append('<thought>\n')
                                        ctx.send_event("thought_start", {})
                                        print(f"🧠 [Claude Interleaved] thought_start (block {current_block_index}, #{thinking_block_count})")
                                    
                                    elif block_type == 'tool_use':
                                        # Tool use block
                                        current_tool_use = {
                                            "type": "tool_use",
                                            "id": content_block.get('id', ''),
                                            "name": content_block.get('name', ''),
                                            "input": {}
                                        }
                                        tool_input_buffer = ""
                                        ctx.send_event("tool_start", {
                                            "call_id": content_block.get('id', ''),
                                            "name": content_block.get('name', '')
                                        })
                                        print(f"\U0001f527 [Claude Native] tool_start: {content_block.get('name')}")

                                    elif block_type == 'server_tool_use':
                                        # T1.4: Anthropic native web search — server-side tool
                                        current_server_tool_use = {
                                            "type": "server_tool_use",
                                            "id": content_block.get('id', ''),
                                            "name": content_block.get('name', ''),
                                            "input": {}
                                        }
                                        server_tool_input_buffer = ""
                                        last_server_tool_id = content_block.get('id', '')
                                        ctx.send_event("tool_start", {
                                            "call_id": content_block.get('id', ''),
                                            "id": content_block.get('id', ''),
                                            "tool": content_block.get('name', ''),
                                            "name": content_block.get('name', ''),
                                            "ux_verb": "Searching",
                                            "params": {}
                                        })
                                        print(f"\U0001f50d [Claude Web Search] server_tool_use start: {content_block.get('name')}")

                                    elif block_type == 'web_search_tool_result':
                                        # T1.4: Search results from Anthropic's servers
                                        _ws_tool_use_id = content_block.get('tool_use_id', '')
                                        result_content = content_block.get('content', [])
                                        if isinstance(result_content, list):
                                            for _ws_r in result_content:
                                                if isinstance(_ws_r, dict) and _ws_r.get('type') == 'web_search_result':
                                                    web_search_results_collected.append({
                                                        "url": _ws_r.get('url', ''),
                                                        "title": _ws_r.get('title', ''),
                                                        "page_age": _ws_r.get('page_age', ''),
                                                    })
                                        elif isinstance(result_content, dict) and result_content.get('type') == 'web_search_tool_result_error':
                                            _ws_err = result_content.get('error_code', 'unknown')
                                            print(f"\u26a0\ufe0f [Claude Web Search] Server error: {_ws_err}")
                                        _n_ws = len(web_search_results_collected)
                                        # Format sources and emit tool_result for UI accordion
                                        if _n_ws > 0:
                                            _ws_sources = []
                                            for _si, _sr in enumerate(web_search_results_collected, 1):
                                                _s_url = _sr.get('url', '')
                                                _s_title = _sr.get('title') or _s_url
                                                _ws_sources.append(f"({_si}) [{_s_title}]({_s_url})")
                                            _ws_formatted = f"Found {_n_ws} sources.\n\nSources:\n" + "\n".join(_ws_sources)
                                            ctx.send_event("tool_result", {
                                                "tool": "web_search",
                                                "name": "web_search",
                                                "call_id": _ws_tool_use_id or last_server_tool_id,
                                                "id": _ws_tool_use_id or last_server_tool_id,
                                                "output": _ws_formatted,
                                            })
                                        # T1.4 PERSISTENCE: Add tool_result to content_parts
                                        # so search sources survive in chat JSON after reply
                                        if _n_ws > 0:
                                            content_parts.append({
                                                "type": "tool_result",
                                                "tool_use_id": _ws_tool_use_id or last_server_tool_id,
                                                "content": _ws_formatted,
                                                "is_error": False,
                                                "artifacts": [],
                                                "server_executed": True,
                                            })
                                        print(f"\U0001f50d [Claude Web Search] web_search_tool_result: {_n_ws} results")

                                # ========================================
                                # CONTENT_BLOCK_DELTA: Incremental content
                                # ========================================
                                elif event_type == 'content_block_delta':
                                    delta = chunk_data.get('delta', {})
                                    delta_type = delta.get('type', '')
                                    
                                    # THINKING DELTA: Extended thinking content
                                    if delta_type == 'thinking_delta':
                                        thinking_text = delta.get('thinking', '')
                                        if thinking_text:
                                            current_thinking_content += thinking_text
                                            ctx.send_event("thought_delta", {"chunk": thinking_text})
                                            ctx.update_accumulator(content_parts, "thought", thinking_text)
                                            # PHASE 1.6: Just append content - opening tag added at block start
                                            full_response.append(thinking_text)
                                    
                                    # TEXT DELTA: Regular text content
                                    elif delta_type == 'text_delta':
                                        text = delta.get('text', '')
                                        if text:
                                            visible, raw = stream_filter.filter_chunk(text)
                                            full_response.append(raw)
                                            if visible:
                                                ctx.send_event("text_delta", {"chunk": visible})
                                                ctx.update_accumulator(content_parts, "text", visible)
                                    
                                    # INPUT_JSON_DELTA: Tool arguments streaming
                                    elif delta_type == 'input_json_delta' and current_tool_use:
                                        partial_json = delta.get('partial_json', '')
                                        if partial_json:
                                            tool_input_buffer += partial_json
                                            ctx.send_event("tool_delta", {
                                                "call_id": current_tool_use.get('id', ''),
                                                "chunk": partial_json
                                            })
                                    
                                    # T1.4: INPUT_JSON_DELTA for server_tool_use (web search query)
                                    elif delta_type == 'input_json_delta' and current_server_tool_use:
                                        partial_json = delta.get('partial_json', '')
                                        if partial_json:
                                            server_tool_input_buffer += partial_json
                                            ctx.send_event("tool_delta", {
                                                "call_id": current_server_tool_use.get('id', ''),
                                                "id": current_server_tool_use.get('id', ''),
                                                "chunk": partial_json
                                            })

                                # ========================================
                                # CONTENT_BLOCK_STOP: Block finished
                                # ========================================
                                elif event_type == 'content_block_stop':
                                    if current_block_type == 'thinking':
                                        # End thinking block
                                        in_thinking = False
                                        ctx.send_event("thought_end", {})
                                        print(f"🧠 [Claude Interleaved] thought_end (block {current_block_index})")
                                        
                                        # PHASE 2 FIX: Use signature captured at content_block_start
                                        # (The signature is NOT in content_block_stop payload)
                                        
                                        # Store for Continuity Rule WITH SIGNATURE from block_start
                                        if current_thinking_content:
                                            thinking_block = {
                                                "type": "thinking",
                                                "thinking": current_thinking_content
                                            }
                                            if current_thinking_signature:
                                                thinking_block["signature"] = current_thinking_signature
                                                print(f"🔐 [Claude Continuity] Stored block with signature")
                                            else:
                                                print(f"⚠️ [Claude Continuity] Block has no signature (API may have changed)")
                                            thinking_blocks.append(thinking_block)
                                            # Reset for next block
                                            current_thinking_signature = ""
                                            # Close thought tag in response
                                            full_response.append('</thought>\n\n')
                                    
                                    elif current_block_type == 'tool_use' and current_tool_use:
                                        # Parse accumulated JSON input
                                        if tool_input_buffer:
                                            try:
                                                current_tool_use['input'] = json.loads(tool_input_buffer)
                                            except json.JSONDecodeError:
                                                current_tool_use['input'] = {}
                                        
                                        ctx.send_event("tool_end", {
                                            "call_id": current_tool_use.get('id', ''),
                                            "name": current_tool_use.get('name', '')
                                        })
                                        native_tool_calls.append(current_tool_use)
                                        current_tool_use = None
                                        tool_input_buffer = ""
                                        print(f"\U0001f527 [Claude Native] tool_end")

                                    elif current_block_type == 'server_tool_use' and current_server_tool_use:
                                        # T1.4: Parse search query from accumulated JSON
                                        if server_tool_input_buffer:
                                            try:
                                                current_server_tool_use['input'] = json.loads(server_tool_input_buffer)
                                            except json.JSONDecodeError:
                                                current_server_tool_use['input'] = {}
                                        _ws_query = current_server_tool_use.get('input', {}).get('query', '')
                                        # Emit tool_end — query was already streamed via
                                        # tool_delta events, no re-emit of tool_start needed
                                        # (re-emitting would create a duplicate DOM card)
                                        ctx.send_event("tool_end", {
                                            "call_id": current_server_tool_use.get('id', ''),
                                            "id": current_server_tool_use.get('id', ''),
                                            "name": current_server_tool_use.get('name', ''),
                                            "tool": "web_search",
                                        })
                                        # T1.4 PERSISTENCE: Add tool_use to content_parts
                                        # so it flows through session.last_response → chat JSON
                                        # server_executed flag prevents loop from dispatching
                                        content_parts.append({
                                            "type": "tool_use",
                                            "id": current_server_tool_use.get('id', ''),
                                            "tool": "web_search",
                                            "params": current_server_tool_use.get('input', {}),
                                            "server_executed": True,
                                        })
                                        print(f"\U0001f50d [Claude Web Search] server_tool_use end: query='{_ws_query}'")
                                        current_server_tool_use = None
                                        server_tool_input_buffer = ""

                                    elif current_block_type == 'web_search_tool_result':
                                        # T1.4: Results block complete — already processed at content_block_start
                                        pass
                                    
                                    current_block_type = None
                                
                            except json.JSONDecodeError:
                                pass
        
        # Flush any remaining text
        remaining = stream_filter.flush()
        if remaining:
            full_response.append(remaining)
            ctx.send_event("text_delta", {"chunk": remaining})
            ctx.update_accumulator(content_parts, "text", remaining)
        
        # Close any unclosed thinking block
        if in_thinking:
            ctx.send_event("thought_end", {})
            full_response.append('</thought>\n\n')
        
        # Log interleaving stats
        if thinking_block_count > 1:
            print(f"🧠 [Claude Total Immersion] {thinking_block_count} interleaved thinking blocks detected")
        
        # NATIVE TOOL CALLING: Return structured response with thinking blocks
        text_content = "".join(full_response)
        if native_tool_calls:
            print(f"📦 [Claude Native] Returning {len(native_tool_calls)} tool_use blocks, stop_reason={last_stop_reason}")
        # PHASE 39: Unregister stream on normal completion
        if _session_id:
            unregister_active_stream(_session_id)
        
        # T1.4: Emit citations event so frontend renders Sources footer
        # Event name MUST be 'citations' — that's what stream.js/agent_service.js route.
        if web_search_results_collected:
            _ws_indexed_sources = []
            for _ci, _cs in enumerate(web_search_results_collected, 1):
                _ws_indexed_sources.append({
                    "index": _ci,
                    "url": _cs.get("url", ""),
                    "title": _cs.get("title", ""),
                })
            _ws_citation_data = {
                "sources": _ws_indexed_sources,
                "count": len(_ws_indexed_sources),
            }
            ctx.send_event("citations", _ws_citation_data)
            print(f"\U0001f50d [Claude Web Search] Emitted {len(_ws_indexed_sources)} citation sources")
        
        # T0 COST OPTIMIZATION: Log cache telemetry
        _cache_telemetry = parse_anthropic_usage(
            model=ctx.model,
            message_start_usage=_msg_start_usage,
            message_delta_usage=_msg_delta_usage,
        )
        _cost_data_dir = os.path.join(ctx.relay_dir, "cost") if ctx.relay_dir else None
        log_cache_telemetry(_cache_telemetry, data_dir=_cost_data_dir)

        return {
            "text": text_content,
            "content_parts": content_parts,
            "native_tool_calls": native_tool_calls,
            "finish_reason": last_stop_reason,
            "thinking_blocks": thinking_blocks,  # For Continuity Rule
            "web_search_results": web_search_results_collected if web_search_results_collected else None,
        }
        
    except httpx.HTTPStatusError as e:
        if _session_id:
            unregister_active_stream(_session_id)
        error_body = ""
        try:
            error_body = e.response.text[:500]
        except Exception:
            pass
        print(f"❌ [Claude Total Immersion] HTTPError {e.response.status_code}: {error_body}")
        if e.response.status_code == 429:
            raise RuntimeError("Claude rate limit hit (429). Please wait and try again.")
        raise RuntimeError(f"Claude API error: {e.response.status_code} - {error_body[:300]}")
