"""
Gemini Provider Adapter — Google Generative AI REST API
=======================================================
Extracted from ``LLMBridge._call_gemini_sync()`` in T7.1 Phase 3 Step 1.

Entry point: ``call_async(request, ctx)``

Handles:
- Gemini REST ``streamGenerateContent`` with SSE
- Native ``functionCall`` tool calling
- Provider-native thinking streams (``thought`` flag)
- Tag-based ``<thought>`` reasoning (``ContentStreamParser``)
- Vision / image injection (``inlineData``)
- Web search grounding (``google_search`` when no functionDeclarations)
- Phase 39 stream registry for stop detection
- Phase 40 tool disable (``NONE`` mode)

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
# These stay in llm_bridge.py for Phase 3 — no circular import risk
# because providers import FROM llm_bridge, not the other way around.
from server.engine.providers.streaming import (
    ContentStreamParser,
    ToolJsonStreamFilter,
)
from server.engine.providers.stream_registry import (
    register_active_stream,
    unregister_active_stream,
    is_stop_requested,
)
from server.engine.prompt_builder import _build_web_search_behavior_prompt
from server.engine.llm_utils import sanitize_message_content
from server.engine.providers.http_utils import (
    model_supports_tool_choice as supports_tool_choice,
    stream_request_with_retry,
)
from server.engine.provider_dialects import format_tools_for_provider
from server.engine.web_search_config import (
    resolve_web_search_capability,
    get_web_search_tool_definition,
)
from server.engine.web_search_citations import (
    normalize_gemini_grounding,
    citations_to_dict,
)
from server.engine.providers.cost_telemetry import (
    parse_gemini_usage,
    log_cache_telemetry,
)


async def call_async(
    request: "LLMRequest",
    ctx: ProviderCallContext,
) -> Union[str, Dict[str, Any]]:
    """
    Call Gemini API asynchronously via httpx streaming.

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

    # Convert messages to Gemini format (with SILENT HISTORY sanitization)
    # T1.5: Full message list — context sizing handled upstream by T1.5 pipeline + Phase 13 Output Budget.
    # Legacy Phase 1.2 [-10:] hard slice REMOVED — it was destroying context.
    gemini_contents = []
    gemini_system_supplements = []
    messages_list = list(request.messages)
    msg_count = len(messages_list)
    
    for i, msg in enumerate(messages_list):
        if msg.role in ("function", "tool"):
            # Handle function/tool responses for Gemini Native
            try:
                # Attempt to parse struct from content
                # Expecting: {"tool": "name", "args": {}, "output": "value"}
                data = json.loads(msg.content)
                tool_name = data.get("tool")
                tool_output = data.get("output")
                tool_args = data.get("args") or {}
                
                if tool_name:
                    # [Gemini Fix] Strict Turn-Taking: If we emit a functionResponse, 
                    # the PREVIOUS model message MUST have the corresponding functionCall.
                    # Since LLMMessage history is text-only, we reconstruct the call part here.
                    if gemini_contents and gemini_contents[-1]["role"] == "model":
                        last_msg_parts = gemini_contents[-1]["parts"]
                        has_call = any("functionCall" in p for p in last_msg_parts)
                        if not has_call:
                            last_msg_parts.append({
                                "functionCall": {
                                    "name": tool_name,
                                    "args": tool_args
                                }
                            })

                    gemini_contents.append({
                        "role": "function",
                        "parts": [{
                            "functionResponse": {
                                "name": tool_name,
                                "response": {"result": tool_output}  # Gemini expects simple result object
                            }
                        }]
                    })
                    continue
            except Exception:
                # If not valid JSON, treat as regular text (fallback)
                pass

        # T1.6 FIX: System-role messages (checkpoint manifests, breadcrumbs from
        # build_condensed_context) must go into systemInstruction, NOT contents.
        # Gemini only supports user/model in contents. Without this fix, system
        # messages become "model" turns and the LLM sees the checkpoint manifest
        # as its own previous output instead of authoritative system context.
        if msg.role == "system":
            if msg.content:
                gemini_system_supplements.append(msg.content)
            continue

        role = "user" if msg.role == "user" else "model"
        content = msg.content
        # SILENT HISTORY: Strip thought blocks from assistant/model messages
        if role == "model":
            content = sanitize_message_content(content)
        
        # PRO IDE: Last 8 messages fully preserved, only huge old messages trimmed
        # REMOVED: 500 char limit was destroying handoffs and file reads
        is_recent = i >= (msg_count - 8)
        if not is_recent and len(content) > 50000:
            content = content[:50000] + "... [truncated - 50k limit]"
        
        if content:  # Only add if content remains after sanitization
            gemini_contents.append({
                "role": role,
                "parts": [{"text": content}]
            })

    # Phase 36: Image Visibility - Inject attachments into LAST user message
    if getattr(request, 'image_attachments', None):
        # Find last user message
        last_user_idx = -1
        for idx in range(len(gemini_contents) - 1, -1, -1):
            if gemini_contents[idx]['role'] == 'user':
                last_user_idx = idx
                break
        
        if last_user_idx != -1:
            # Append images in Gemini format
            # Expecting parts list at ['parts']
            current_parts = gemini_contents[last_user_idx]['parts']
            
            for img in request.image_attachments:
                current_parts.append({
                    "inlineData": {
                        "mimeType": img.get('mime', 'image/png'),
                        "data": img.get('base64', '')  # Use raw base64 data
                    }
                })
            
            print(f"🖼️ [LLM Bridge/Gemini] Injected {len(request.image_attachments)} images into message {last_user_idx}")

    # Base generation config
    # [PHASE 4.8 FIX] Enforce high token limit to prevents truncation during thoughts
    max_tokens = request.max_tokens
    if not max_tokens or max_tokens < 8192:
        max_tokens = 8192
        
    print(f"🔧 [Gemini Config] Enforcing maxOutputTokens={max_tokens} (requested={request.max_tokens})")

    gen_config: Dict[str, Any] = {
        "temperature": request.temperature,
        "maxOutputTokens": max_tokens,
    }

    # OPTIONAL: Enable Gemini native thinking streams when configured on the agent
    agent_params: Dict[str, Any] = ctx.parameters or {}

    # Phase 14: Prefer request-scoped thinking override, fall back to agent_params
    _gem_thinking_flag = getattr(request, 'thinking_enabled', None)
    if _gem_thinking_flag is None:
        _gem_thinking_flag = agent_params.get('thinking_enabled', False)
    
    thinking_config = None  # Initialize before conditional to avoid UnboundLocalError
    if _gem_thinking_flag:
        thinking_config: Dict[str, Any] = {"includeThoughts": True}
        lower_model = ctx.model.lower()

        # Gemini 3 docs: thinkingLevel replaces deprecated thinkingBudget
        # Valid: "minimal" (3 Flash only), "low", "medium" (3.1/Flash), "high" (default)
        if 'gemini-3' in lower_model:
            thinking_level = agent_params.get('thinking_level', 'high')
            thinking_config['thinkingLevel'] = thinking_level
            print(f"🧠 [Gemini Agentic] Thinking enabled (level={thinking_level})")
        elif 'gemini-2' in lower_model:
            # Legacy Gemini 2.x: keep thinkingBudget for backward compat
            thinking_config['thinkingBudget'] = 24576
            print(f"🧠 [Gemini Agentic] Thinking enabled (budget=24576)")

        if thinking_config:
            gen_config['thinkingConfig'] = thinking_config

    # NATIVE TOOL CALLING: Add function declarations to API request
    native_tools = format_tools_for_provider(ctx.provider, ctx.model, mode=ctx.interaction_mode)
    print(f"🔧 [Gemini Native Tools] Adding {len(native_tools)} function declarations (mode={ctx.interaction_mode})")

    # T1.4: google_search grounding — DISABLED on REST streamGenerateContent.
    # Gemini API restriction: google_search CANNOT be combined with functionDeclarations
    # on the standard REST endpoint. The combination is ONLY supported on the Live API
    # (WebSocket). Injecting both causes API 400:
    #   "Tool use with function calling is unsupported by the model."
    # Ref: https://ai.google.dev/gemini-api/docs/function-calling#multi-tool-use
    # The capability resolver + grounding metadata parser remain for future Live API
    # migration or strict_chat-only usage where no functionDeclarations are present.
    _ws_capability = resolve_web_search_capability("google", ctx.model, agent_params)
    _has_native_search = False  # Track for system prompt injection
    
    # T1.4 DIAGNOSTIC: Log the exact web search state for debugging
    _ws_enabled_val = agent_params.get('web_search_enabled')
    print(f"🔍 [Web Search Debug] Gemini path: web_search_enabled={_ws_enabled_val!r} (type={type(_ws_enabled_val).__name__}), "
          f"capability={_ws_capability is not None}, model={ctx.model}")
    
    # T1.4: Strip execute_web_search from Gemini's tool list when web search is disabled.
    # Two independent checks for bulletproof kill switch:
    #   1. _ws_capability is None (resolver returned None — disabled or unsupported model)
    #   2. Direct agent_params check (defense-in-depth if resolver has a bug)
    _should_strip_proxy = (
        not _ws_capability
        or _ws_enabled_val is False
        or _ws_enabled_val == 0
    )
    if _should_strip_proxy:
        _strip_reason = "capability=None" if not _ws_capability else f"web_search_enabled={_ws_enabled_val!r}"
        _stripped_count = 0
        for tool_group in native_tools:
            if isinstance(tool_group, dict) and "functionDeclarations" in tool_group:
                before_len = len(tool_group["functionDeclarations"])
                tool_group["functionDeclarations"] = [
                    fd for fd in tool_group["functionDeclarations"]
                    if fd.get("name") != "execute_web_search"
                ]
                _stripped_count += before_len - len(tool_group["functionDeclarations"])
        if _stripped_count > 0:
            print(f"🚫 [Web Search] Stripped execute_web_search from Gemini tools ({_strip_reason})")
        else:
            print(f"⚠️ [Web Search] Strip requested ({_strip_reason}) but execute_web_search not found in tools")
    
    _has_proxy_search = any(
        fd.get("name") == "execute_web_search"
        for tg in native_tools if isinstance(tg, dict) and "functionDeclarations" in tg
        for fd in tg.get("functionDeclarations", [])
    )
    if _ws_capability and not native_tools:
        # Only inject google_search when NO function declarations exist (e.g. strict_chat)
        _ws_tool_def = get_web_search_tool_definition(_ws_capability, agent_params)
        if _ws_tool_def:
            native_tools.append(_ws_tool_def)
            _has_native_search = True
            print(f"🔍 [Web Search] Tier 1: google_search injected (no functionDeclarations) for {ctx.model}")
    elif _ws_capability:
        print(f"⚠️ [Web Search] Skipped google_search — cannot combine with functionDeclarations on REST API ({ctx.model})")
    
    # T1.4: Conditional <web_search_behavior> system prompt injection
    # Zero-cost for non-search models — only injected when capability exists.
    if _ws_capability and (_has_native_search or _has_proxy_search):
        _search_prompt = _build_web_search_behavior_prompt(
            has_native_search=_has_native_search,
            has_proxy_search=_has_proxy_search,
        )
        gemini_system_supplements.append(_search_prompt)
    
    # Use centralized tool_choice helper for future-proof compatibility
    # Gemini thinking models may have restrictions on forced tool use
    force_tool = getattr(request, 'force_tool_use', False)
    thinking_enabled = bool(thinking_config)  # Check if thinking mode is active
    supports_forced = supports_tool_choice("google", ctx.model, thinking_enabled)
    
    # Gemini uses different format: functionCallingConfig with mode
    # PHASE 40: disable_tools forces mode="NONE" — model CANNOT call functions
    disable_tools = getattr(request, 'disable_tools', False)
    if disable_tools:
        tool_config_mode = "NONE"
        print(f"🔒 [Phase 40] Gemini toolConfig mode=NONE — tools disabled at API level")
    elif supports_forced and force_tool:
        tool_config_mode = "ANY"
    else:
        tool_config_mode = "AUTO"
        if force_tool and not supports_forced:
            print(f"⚠️ [Gemini] force_tool_use ignored - incompatible with thinking mode")
    
    # T1.6: Append system-role messages (manifests/breadcrumbs) to system instruction
    gemini_system_text = request.system_prompt
    
    # T1.4: Strip execute_web_search from system prompt AVAILABLE FUNCTIONS list
    # when web search is disabled. The tool instructions hardcode this tool name;
    # leaving it in the prompt causes Gemini to attempt calling it via text-based
    # function patterns even when it's removed from functionDeclarations.
    if _should_strip_proxy:
        gemini_system_text = gemini_system_text.replace(
            "read_file, write_file, patch_file, list_directory, run_terminal, search, execute_web_search",
            "read_file, write_file, patch_file, list_directory, run_terminal, search"
        )
    
    if gemini_system_supplements:
        gemini_system_text += "\n\n" + "\n\n".join(gemini_system_supplements)

    request_body = {
        "contents": gemini_contents,
        "systemInstruction": {"parts": [{"text": gemini_system_text}]},
        "generationConfig": gen_config,
    }
    # PHASE 40 + strict_chat: When tools are disabled OR empty (strict_chat),
    # omit both 'tools' and 'toolConfig' entirely — model MUST produce text only.
    # T1.4: toolConfig with functionCallingConfig ONLY applies when functionDeclarations
    # are present. Sending it alongside google_search alone causes API errors.
    if not disable_tools and native_tools:
        request_body["tools"] = native_tools
        _has_func_decls = any("functionDeclarations" in t for t in native_tools if isinstance(t, dict))
        if _has_func_decls:
            request_body["toolConfig"] = {"functionCallingConfig": {"mode": tool_config_mode}}
    
    api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{ctx.model}:streamGenerateContent?alt=sse&key={ctx.api_key}"
    
    # PHASE 9: Debug payload dump for Gemini
    ctx.dump_debug_payload(request_body, context="gemini_generate")
    
    full_response: List[str] = []
    # PHASE 06.1-C2: Do NOT pass send_event to ToolJsonStreamFilter for Gemini.
    # Gemini uses native functionCall tool calling, so tool lifecycle events should
    # ONLY come from loop.py (which uses the native call_id). If we emit tool_start
    # here with a speculative call_id, it won't match loop.py's tool_result → stuck cards.
    stream_filter = ToolJsonStreamFilter(send_event=None)
    in_native_thought = False  # Gemini provider-native thinking stream
    native_thought_start_time = None  # PHASE 06.1C: Track thought duration
    native_thought_warned = False  # Log unexpected non-bool payloads once
    
    # NATIVE TOOL CALLING: Track function calls and finish reason
    native_function_calls: List[Dict[str, Any]] = []
    last_finish_reason: Optional[str] = None
    
    # Initialize content parts for accumulator
    content_parts: List[Dict[str, Any]] = []

    # T1.4: Accumulate groundingMetadata across streaming chunks
    _grounding_metadata: Optional[Dict[str, Any]] = None

    # T0 COST OPTIMIZATION: Capture usageMetadata from response
    _usage_metadata: Optional[Dict[str, Any]] = None

    # Tag-based reasoning parser using unified ContentStreamParser
    stream_parser = ContentStreamParser(
        send_event=ctx.send_event,
        accumulator_fn=ctx.update_accumulator,
        content_parts=content_parts
    )
    def _finalize_visible_tag() -> None:
        # Use stream_parser to flush remaining text
        stream_parser.flush()

    try:
        # 60s connect + 300s read timeout: Gemini normally starts streaming within 1-5s.
        # During Google outages, stalled connections blocked for 180s with zero
        # feedback — causing "stuck on thinking" UX.
        async with stream_request_with_retry(
            provider_key="google",
            method="POST",
            url=api_url,
            headers={"Content-Type": "application/json"},
            json_body=request_body,
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=30.0),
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
                    print(f"\U0001f6d1 [Gemini] Stop requested - breaking stream")
                    break

                buffer += line + "\n"
                
                # Process complete lines as SSE events (data: ...),
                # mirroring the pattern used for other streaming
                # providers so thoughts and normal text can stream
                # incrementally.
                if '\n' in buffer:
                    lines = buffer.split('\n')
                    buffer = lines[-1]

                    for event_line in lines[:-1]:
                        if event_line.startswith('data: '):
                            json_str = event_line[6:]
                            try:
                                chunk_data = json.loads(json_str)
                                candidates = chunk_data.get('candidates', [])
                                if candidates:
                                    candidate = candidates[0]
                                    # Track finish reason for loop-breaker
                                    if 'finishReason' in candidate:
                                        last_finish_reason = candidate['finishReason']

                                    # T1.4: Capture groundingMetadata (arrives on final chunk)
                                    if 'groundingMetadata' in candidate:
                                        _grounding_metadata = candidate['groundingMetadata']
                                    
                                    parts = candidate.get('content', {}).get('parts', [])
                                    for part in parts:
                                        # NATIVE TOOL CALLING: Extract functionCall from parts
                                        if 'functionCall' in part:
                                            func_call = part['functionCall']
                                            
                                            # Phase 1: Generate ID for liveness (ephemeral for now, strictly for UI)
                                            # In a full streaming scenario, we'd cache this ID if chunks were split.
                                            # Gemini often sends the full object in one go for simple tools.
                                            current_call_id = f"call_{uuid.uuid4().hex[:12]}"
                                            tool_name = func_call.get("name", "")
                                            tool_args = func_call.get("args", {})

                                            native_function_calls.append({
                                                "name": tool_name,
                                                "args": tool_args,
                                                "id": current_call_id,
                                                "call_id": current_call_id  # Track ID for params matching
                                            })
                                            print(f"🔧 [Gemini Native] Found functionCall: {tool_name}")
                                            continue
                                        
                                        # Provider-native Gemini thinking stream
                                        thought_flag = part.get('thought')
                                        text = part.get('text', '') or ''

                                        # If Gemini marks this part as a "thought" (boolean flag),
                                        # stream its text as thought_* events instead of normal text.
                                        thought_content = None
                                        
                                        if isinstance(thought_flag, bool) and thought_flag:
                                            thought_content = text
                                        elif isinstance(thought_flag, str) and thought_flag:
                                            thought_content = thought_flag
                                            
                                        if thought_content:
                                            # Start a native thought segment if not already in one
                                            if not in_native_thought:
                                                print("[Gemini Debug] Emitting thought_start (native)")
                                                native_thought_start_time = time.time()  # PHASE 06.1C: Track start
                                                ctx.send_event("thought_start", {})
                                                in_native_thought = True
                                                full_response.append("<thought>")
                                            
                                            # Stream provider's actual thinking tokens (no tool filtering)
                                            ctx.send_event("thought_delta", {"chunk": thought_content})
                                            ctx.update_accumulator(content_parts, "thought", thought_content)
                                            full_response.append(thought_content)
                                            # Do NOT treat this chunk as visible answer text
                                            continue
                                            
                                        # If thought_flag is False/None, fall through to normal text handling below
                                        elif thought_flag is not None and not isinstance(thought_flag, bool) and not native_thought_warned:
                                            # Unexpected non-string/non-bool payload
                                            try:
                                                tname = type(thought_flag).__name__
                                            except Exception:
                                                tname = "unknown"
                                            print(f" [Gemini Agentic] Unexpected native thought flag type={tname}")
                                            native_thought_warned = True

                                        # Normal text handling (no or false thought flag)
                                        if text and (not isinstance(thought_flag, bool) or thought_flag is False):
                                            # If we were in a native thought segment and now see normal text,
                                            # close the native thought block.
                                            if in_native_thought:
                                                print("[Gemini Debug] Emitting thought_end (native)")
                                                # PHASE 06.1C: Calculate and emit duration
                                                duration = round(time.time() - native_thought_start_time, 1) if native_thought_start_time else 0
                                                ctx.send_event("thought_end", {"duration": duration})
                                                ctx.stamp_thought_duration(content_parts, duration)
                                                native_thought_start_time = None
                                                in_native_thought = False
                                                full_response.append("</thought>")

                                            # PROMPT 3: Filter tool JSON from visible stream
                                            visible, raw = stream_filter.filter_chunk(text)
                                            full_response.append(raw)  # Keep raw for parsing
                                            if visible:
                                                # Real-time tag-based reasoning splitter: map <thought> tags
                                                # in the visible text stream into thought_* vs text_delta
                                                # events so Gemini matches the GPT-5.1/5.2 UI pipeline.
                                                stream_parser.process(visible)
                                # T0 COST: Capture usageMetadata from chunk
                                _um = chunk_data.get('usageMetadata')
                                if _um:
                                    _usage_metadata = _um
                            except json.JSONDecodeError:
                                pass
        
        # Flush any remaining text
        remaining = stream_filter.flush()
        if remaining:
            full_response.append(remaining)
            ctx.send_event("text_delta", {"chunk": remaining})
            # [PHASE 4.8 FIX] Feed flushed text to parser so content_parts gets it
            stream_parser.process(remaining)

        # Flush any buffered tag-based reasoning/text segments
        stream_parser.flush()

        # Close any unclosed native Gemini thought block
        if in_native_thought:
            print("[Gemini Debug] Emitting thought_end (native-final)")
            ctx.send_event("thought_end", {})
            full_response.append("</thought>")
        
        # NATIVE TOOL CALLING: Return structured response
        text_content = "".join(full_response)
        if native_function_calls:
            print(f"📦 [Gemini Native] Returning {len(native_function_calls)} function calls, finish_reason={last_finish_reason}")

        # T1.4: Normalize and emit web search citations
        _normalized_citations = None
        if _grounding_metadata:
            _normalized_citations = normalize_gemini_grounding(_grounding_metadata)
            _citations_payload = citations_to_dict(_normalized_citations)
            if _citations_payload:
                ctx.send_event("citations", _citations_payload)
                print(f"🔍 [Web Search] Emitted {len(_normalized_citations.sources)} sources, "
                      f"{len(_normalized_citations.segments)} segments")

        # T0 COST OPTIMIZATION: Log cache telemetry
        if _usage_metadata:
            _ct = parse_gemini_usage(model=ctx.model, usage_metadata=_usage_metadata)
            _cost_data_dir = os.path.join(ctx.relay_dir, "cost") if ctx.relay_dir else None
            log_cache_telemetry(_ct, data_dir=_cost_data_dir)

        # PHASE 39: Unregister stream on normal completion
        if _session_id:
            unregister_active_stream(_session_id)
        # Return Hybrid Dictionary
        return {
            "text": text_content,
            "content_parts": content_parts,
            "native_tool_calls": native_function_calls,
            "finish_reason": last_finish_reason,
            "web_search_citations": citations_to_dict(_normalized_citations),
        }
        
    except httpx.HTTPStatusError as e:
        if _session_id:
            unregister_active_stream(_session_id)
        error_body = ""
        try:
            error_body = e.response.text[:500]
            print(f"\u274c [Gemini] Error response body: {error_body}")
        except Exception:
            pass
        if e.response.status_code == 429:
            raise RuntimeError(f"Gemini 429: {error_body[:300] if error_body else 'No response body'}")
        raise RuntimeError(f"Gemini API error: {e.response.status_code}. Details: {error_body[:200]}")
