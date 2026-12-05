"""
OpenAI Provider Adapter — Responses API + Entry Point
======================================================
Extracted from ``LLMBridge._call_openai_sync()`` in T7.1 Phase 3 Step 4.

Entry point: ``call_async(request, ctx)``

Routes to:
- **Responses API** (this file) for GPT-5.1/5.2 and web-search-enabled models
- **Chat Completions** (``openai_chat.py``) for everything else + DeepSeek

Handles (Responses path):
- OpenAI Responses API ``/v1/responses`` with SSE streaming
- Provider-native reasoning summary streams
- Native ``function_call`` tool calling (output_item events)
- OpenAI native web search (``web_search`` tool)
- Phase 36 vision (``input_image`` blocks)
- Phase 39 stream registry for stop detection
- Phase 7.3 duplicate text prevention
- Phase 7.4 aggressive tool-response truncation

// ANTI-MONOLITH: EXEMPT — Responses API streaming parser is inherently
// complex with 10+ event types. Splitting further would fragment the
// state machine across files, making debugging harder.

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

import json
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Union

import httpx

from server.engine.providers.context import ProviderCallContext
from server.engine.providers.openai_tools import (
    build_openai_messages,
    build_responses_input_items,
    detect_model_variants,
    flatten_tools_for_responses,
)
from server.engine.providers.openai_chat import call_chat_completions_async

# ── Imports from llm_bridge (shared infrastructure) ─────────────────────
from server.engine.providers.streaming import ToolJsonStreamFilter
from server.engine.providers.stream_registry import (
    register_active_stream,
    unregister_active_stream,
    is_stop_requested,
)
from server.engine.prompt_builder import _build_web_search_behavior_prompt
from server.engine.providers.http_utils import (
    get_safe_tool_choice,
    stream_request_with_retry,
    request_with_retry,
)
from server.engine.provider_dialects import format_tools_for_provider
from server.engine.web_search_config import (
    resolve_web_search_capability,
    requires_responses_api_for_search,
    get_web_search_tool_definition,
    is_openai_reasoning_model,
)
from server.engine.web_search_citations import (
    normalize_openai_citations,
    citations_to_dict,
)
from server.engine.providers.cost_telemetry import (
    parse_openai_usage,
    log_cache_telemetry,
)


async def call_async(
    request: "LLMRequest",
    ctx: ProviderCallContext,
) -> Union[str, Dict[str, Any]]:
    """
    Call OpenAI API asynchronously. Routes to Responses or Chat Completions.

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

    # Build messages with system prompt (with SILENT HISTORY sanitization)
    openai_messages = build_openai_messages(request)

    # Detect GPT-5 model variants
    is_gpt5_family, is_gpt51, is_gpt52 = detect_model_variants(ctx.model)

    # ================================================================
    # OpenAI Web Search: Resolve capability for Responses API routing
    # ================================================================
    from server.engine.llm_bridge import LLMProvider
    agent_params = ctx.parameters or {}
    _openai_ws_capability = None
    _openai_ws_requires_responses = False
    if ctx.provider_type != LLMProvider.DEEPSEEK:
        _openai_ws_capability = resolve_web_search_capability("openai", ctx.model, agent_params)
        _openai_ws_requires_responses = requires_responses_api_for_search(_openai_ws_capability)

    # For GPT-5.1 / GPT-5.2 we use the Responses API path natively.
    # When web search is enabled, OTHER OpenAI models also route through Responses API.
    enable_responses_streaming = is_gpt51 or is_gpt52 or _openai_ws_requires_responses

    if enable_responses_streaming:
        return await _call_responses_streaming(
            request, ctx, openai_messages, agent_params,
            is_gpt51, is_gpt52, _openai_ws_capability,
            _session_id,
        )
    else:
        return await call_chat_completions_async(
            request, ctx, openai_messages,
            is_gpt5_family, is_gpt51, is_gpt52,
            _session_id,
        )


async def _call_responses_streaming(
    request: "LLMRequest",
    ctx: ProviderCallContext,
    openai_messages: List[Dict[str, Any]],
    agent_params: Dict[str, Any],
    is_gpt51: bool,
    is_gpt52: bool,
    _openai_ws_capability: Any,
    _session_id: Optional[str],
) -> Union[str, Dict[str, Any]]:
    """OpenAI Responses API streaming path (async httpx)."""
    params = agent_params

    # Phase 14: Prefer request-scoped override, fall back to agent params
    # For non-reasoning models routed here for web search, force effort to "none"
    _is_reasoning = is_openai_reasoning_model(ctx.model)
    if _is_reasoning:
        effort = getattr(request, 'reasoning_effort', None) or params.get('reasoning_effort', 'low')
        allowed_efforts = ['none', 'low', 'medium', 'high', 'xhigh']
        if effort not in allowed_efforts:
            effort = 'low'
    else:
        effort = 'none'  # Non-reasoning models don't support reasoning config

    # Build Responses API input items
    image_attachments = getattr(request, 'image_attachments', []) or []
    system_instruction, input_items = build_responses_input_items(openai_messages, image_attachments)

    # Fallback: if no items, use simple string input
    input_payload: Any = input_items if input_items else ""

    # NATIVE TOOL CALLING: Add tools to Responses API
    chat_tools = format_tools_for_provider(ctx.provider, ctx.model, mode=ctx.interaction_mode)
    responses_tools = flatten_tools_for_responses(chat_tools)

    # ================================================================
    # OpenAI Web Search: Inject web_search tool into Responses API
    # ================================================================
    if _openai_ws_capability:
        ws_tool_def = get_web_search_tool_definition(_openai_ws_capability, agent_params)
        if ws_tool_def:
            responses_tools.append(ws_tool_def)
            print(f"🌐 [OpenAI Web Search] Injected web_search tool into Responses API tools")
            _openai_ws_prompt = _build_web_search_behavior_prompt(
                has_native_search=True,
                has_proxy_search=False,
                provider="openai",
            )
            if _openai_ws_prompt:
                system_instruction = system_instruction + "\n\n" + _openai_ws_prompt if system_instruction else _openai_ws_prompt

    print(f"🔧 [OpenAI Responses] Adding {len(responses_tools)} tool definitions (model={ctx.model}, reasoning={_is_reasoning})")

    # Use centralized tool_choice helper
    force_tool = getattr(request, 'force_tool_use', False)
    is_reasoning_mode = effort != "none"
    tool_choice_value = get_safe_tool_choice("openai", ctx.model, force_tool, is_reasoning_mode)

    base_request_body: Dict[str, Any] = {
        "model": ctx.model,
        "instructions": system_instruction,
        "input": input_payload,
        "max_output_tokens": request.max_tokens,
    }

    # Reasoning config: only include for reasoning-capable models.
    if _is_reasoning:
        base_request_body["reasoning"] = {
            "effort": effort,
            "summary": "auto",
        }

    # Only include tools when available
    if responses_tools:
        base_request_body["tools"] = responses_tools
        if tool_choice_value is not None:
            base_request_body["tool_choice"] = tool_choice_value

    # Temperature: only supported when reasoning effort is "none"
    if not _is_reasoning or effort == "none":
        base_request_body["temperature"] = request.temperature

    # PHASE 2.1: MULTIMODAL - Audio Output (TTS) Support
    vocal_enabled = params.get('vocal_enabled', False)
    if vocal_enabled:
        vocal_voice = params.get('vocal_voice', 'alloy')
        base_request_body["modalities"] = ["text", "audio"]
        base_request_body["audio"] = {
            "voice": vocal_voice,
            "format": "wav"
        }
        print(f"🔊 [PHASE 2.1] Audio modality enabled: voice={vocal_voice}")

    # Respect base_url from agent config when available
    base_url = ctx.base_url or 'https://api.openai.com/v1'
    base_url = base_url.rstrip('/')
    endpoint = f"{base_url}/responses"

    # --- Helper: non-streaming fallback if streaming yields no content ---
    async def _responses_fallback() -> str:
        """Fallback non-streaming Responses call (no SSE)."""
        fb_body = dict(base_request_body)
        fb_body.pop("stream", None)

        try:
            fb_response = await request_with_retry(
                provider_key="openai",
                method="POST",
                url=endpoint,
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {ctx.api_key}'
                },
                json_body=fb_body,
                timeout=httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=30.0),
                max_retries=2,
            )
            fb_response.raise_for_status()
            data = fb_response.json()
        except httpx.HTTPStatusError as e:
            error_body = ""
            error_msg = ""
            try:
                error_body = e.response.text[:500]
                if error_body:
                    try:
                        parsed = json.loads(error_body)
                        error_msg = parsed.get('error', {}).get('message', error_body)
                    except json.JSONDecodeError:
                        error_msg = error_body
            except Exception:
                pass
            print(f"❌ [LLM Bridge] OpenAI Responses HTTPError {e.response.status_code}: {error_msg or error_body}")
            if e.response.status_code == 429:
                raise RuntimeError("OpenAI rate limit hit (429). Please wait and try again.")
            raise RuntimeError(f"OpenAI API error: {e.response.status_code} - {error_msg or error_body[:300]}")
        except Exception as e:
            raise RuntimeError(f"OpenAI Responses call failed: {e}") from e

        output_items = data.get("output", []) or []
        answer_parts: List[str] = []
        for item in output_items:
            if item.get("type") == "message":
                for content_part in item.get("content", []) or []:
                    if content_part.get("type") in ("output_text", "input_text", "text"):
                        text = content_part.get("text", "")
                        if text:
                            answer_parts.append(text)
        return "\n".join(answer_parts).strip()

    # --- Primary path: streaming Responses SSE events ---
    ordered_event_ledger: List[Dict[str, Any]] = []
    content_parts: List[Dict[str, Any]] = []
    current_thought_buffer: List[str] = []
    reasoning_open = False
    stream_filter = ToolJsonStreamFilter(send_event=None)
    metadata_tokens = {"detailed", "detaild", "brief", "short", "auto"}
    captured_output_indices: set = set()

    # PHASE 7.3: Duplicate text prevention
    _current_text_output_index = None
    _text_char_count = 0

    # NATIVE TOOL CALLING: Track function calls for Responses API
    native_tool_calls: List[Dict[str, Any]] = []
    current_function_call: Optional[Dict[str, Any]] = None
    last_finish_reason: Optional[str] = None

    # T0 COST OPTIMIZATION: Capture usage from response.completed
    _response_usage: Optional[Dict[str, Any]] = None

    # T1.4-FIX: Synthetic web search content-part tracker
    _synthetic_ws_id: Optional[str] = None
    _synthetic_ws_query: str = ''

    # PROMPT 3: Local streaming parser for <thought> tags
    start_tag = "<thought>"
    end_tag = "</thought>"
    start_len = len(start_tag)
    end_len = len(end_tag)
    in_thought = False
    pending = ""

    def _emit(chunk: str, is_thought: bool) -> None:
        if chunk:
            event_type = "thought_delta" if is_thought else "text_delta"
            if is_thought:
                print(f"[Backend Debug] Emitting thought_delta: {chunk[:20]!r}...")
            ctx.send_event(event_type, {'chunk': chunk})
            ctx.update_accumulator(content_parts, "thought" if is_thought else "text", chunk)

    def _process_visible(visible: str) -> None:
        nonlocal pending, in_thought
        if not visible:
            return
        pending += visible

        while True:
            if in_thought:
                idx = pending.find(end_tag)
                if idx == -1:
                    safe_len = max(0, len(pending) - (end_len - 1))
                    if safe_len > 0:
                        _emit(pending[:safe_len], True)
                        pending = pending[safe_len:]
                    break
                if idx > 0:
                    _emit(pending[:idx], True)
                pending = pending[idx + end_len:]
                ctx.send_event("thought_end", {})
                in_thought = False
            else:
                idx = pending.find(start_tag)
                if idx == -1:
                    safe_len = max(0, len(pending) - (start_len - 1))
                    if safe_len > 0:
                        _emit(pending[:safe_len], False)
                        pending = pending[safe_len:]
                    break
                if idx > 0:
                    _emit(pending[:idx], False)
                pending = pending[idx + start_len:]
                ctx.send_event("thought_start", {})
                in_thought = True

    def _finalize_visible() -> None:
        nonlocal pending, in_thought
        if not pending:
            return
        if in_thought:
            _emit(pending, True)
            ctx.send_event("thought_end", {})
        else:
            _emit(pending, False)
        pending = ""
        in_thought = False

    def _collect_delta_text(delta_obj: Any) -> str:
        """Aggressively collect any text-like fields from a delta subtree."""
        chunks: List[str] = []
        def _walk(node: Any) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    key = str(k).lower()
                    if key in ("text", "content") and isinstance(v, str) and v:
                        chunks.append(v)
                    _walk(v)
            elif isinstance(node, list):
                for v in node:
                    _walk(v)
        _walk(delta_obj)
        return "".join(chunks)

    request_body_stream = dict(base_request_body)
    request_body_stream["stream"] = True

    ctx.dump_debug_payload(request_body_stream, context="openai_responses_stream")

    try:
        async with stream_request_with_retry(
            provider_key="openai",
            method="POST",
            url=endpoint,
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {ctx.api_key}'
            },
            json_body=request_body_stream,
            timeout=httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=30.0),
            max_retries=2,
        ) as handle:
            # Raise for non-2xx status codes (429 already retried by wrapper)
            handle.response.raise_for_status()

            if _session_id:
                register_active_stream(_session_id, handle)

            _synthetic_ws_id = None
            _synthetic_ws_query = None

            async for line in handle.aiter_lines():
                if _session_id and is_stop_requested(_session_id):
                    print(f"🛑 [OpenAI] Stop requested - breaking stream")
                    break

                line = line.strip()

                if not line or not line.startswith('data: '):
                    continue

                json_str = line[6:].strip()
                if not json_str or json_str == '[DONE]':
                    continue

                try:
                    event = json.loads(json_str)
                except json.JSONDecodeError:
                    print(f"⚠️ [LLM Bridge] Failed to parse Responses event JSON: {json_str!r}")
                    continue

                event_type_raw = event.get('type') or event.get('event') or ''
                if not isinstance(event_type_raw, str):
                    event_type_raw = str(event_type_raw)
                event_type = event_type_raw.lower()

                # Provider-native reasoning summary tokens
                if "reasoning" in event_type and ".delta" in event_type:
                    delta_payload = event.get('delta', '')
                    if isinstance(delta_payload, str):
                        text = delta_payload
                    else:
                        text = _collect_delta_text(delta_payload or {}) or event.get('text') or ''

                    if text:
                        if text.strip().lower() in metadata_tokens:
                            continue
                        current_thought_buffer.append(text)
                        if not reasoning_open:
                            print("[Backend Debug] Emitting thought_start")
                            ctx.send_event('thought_start', {})
                            reasoning_open = True
                        print(f"[Backend Debug] Emitting thought_delta: {text!r}")
                        ctx.send_event('thought_delta', {'chunk': text})
                        ctx.update_accumulator(content_parts, "thought", text)
                    continue

                # PHASE 2.1: Audio Delta Detection
                if "audio.delta" in event_type or "audio_delta" in event_type:
                    print("[Audio] Buffer received")
                    ctx.send_event('audio_delta', {'chunk': event.get('delta', '')})
                    continue

                # Assistant answer text tokens
                if "output_text.delta" in event_type:
                    delta_payload = event.get('delta', '')
                    if isinstance(delta_payload, str):
                        text = delta_payload
                    else:
                        text = _collect_delta_text(delta_payload or {}) or event.get('text') or ''

                    if not text:
                        continue

                    output_index = event.get('output_index', 0)

                    # PHASE 7.3: Duplicate text prevention
                    if _current_text_output_index is None:
                        _current_text_output_index = output_index
                        _text_char_count = len(text)
                    elif output_index == _current_text_output_index:
                        _text_char_count += len(text)
                    elif _text_char_count > 300:
                        print(f"🚫 [PHASE 7.3] Blocking duplicate text at output_index={output_index}")
                        continue
                    else:
                        _current_text_output_index = output_index
                        _text_char_count = len(text)

                    captured_output_indices.add(output_index)

                    # PHASE 7.4: Aggressive tool-response truncation
                    if native_tool_calls and _text_char_count > 800:
                        print(f"✂️ [PHASE 7.4] Cutting off run-away text explanation after tool call ({_text_char_count} chars)")
                        last_finish_reason = "length"
                        continue

                    # Close any open thought block BEFORE text arrives
                    if current_thought_buffer and reasoning_open:
                        thought_text = "".join(current_thought_buffer).strip()
                        if thought_text and thought_text.lower() not in metadata_tokens:
                            ordered_event_ledger.append({"type": "thought", "content": thought_text, "output_index": output_index})
                        current_thought_buffer = []
                        print("[Backend Debug] Emitting thought_end (before text)")
                        ctx.send_event('thought_end', {})
                        reasoning_open = False

                    # T1.4: Normalize OpenAI citation markers
                    if _openai_ws_capability:
                        text = re.sub(r'【(\d+)†[^】]*】', r'(\1)', text)

                    visible, raw = stream_filter.filter_chunk(text)
                    ordered_event_ledger.append({"type": "text", "content": raw, "output_index": output_index})
                    _process_visible(visible)

                    if raw:
                        pass
                    continue

                # Tool Start
                if event_type == "response.output_item.added":
                    item = event.get('item', {})
                    item_type = (item.get('type') or '').lower()
                    print(f"📦 [OpenAI output_item.added] type={item_type!r}, keys={list(item.keys())}")
                    if item_type == 'function_call':
                        call_id = item.get('call_id', '')
                        name = item.get('name', '')
                        current_function_call = {
                            "id": call_id,
                            "name": name,
                            "arguments": ""
                        }
                        print(f"🔧 [Windsurf Flow] tool_start: {name} (call_id={call_id})")
                        ctx.send_event('tool_start', {'call_id': call_id, 'name': name})
                    elif 'web_search' in item_type or item_type == 'search':
                        ws_status = item.get('status', 'searching')
                        ws_query = item.get('query', '') or item.get('search_query', '') or item.get('input', '')
                        print(f"🌐 [OpenAI Web Search] {item_type} started (status={ws_status}, query={ws_query!r})")
                        print(f"🔍 [OpenAI Web Search] Item keys: {list(item.keys())}")
                        ctx.send_event('web_search_start', {
                            'status': 'searching',
                            'query': ws_query,
                        })
                        _synthetic_ws_id = f"ws-{uuid.uuid4().hex[:12]}"
                        _synthetic_ws_query = ws_query
                        content_parts.append({
                            "type": "tool_use",
                            "id": _synthetic_ws_id,
                            "tool": "web_search",
                            "name": "web_search",
                            "params": {"query": ws_query},
                            "synthetic": True,
                        })
                        print(f"🔧 [T1.4-FIX] Synthesized tool_use for web search: {_synthetic_ws_id}")
                    continue

                # Tool Argument Streaming
                if "function_call_arguments.delta" in event_type:
                    delta = event.get('delta', '')
                    if current_function_call and delta:
                        current_function_call['arguments'] += delta
                        ctx.send_event('tool_delta', {
                            'call_id': current_function_call['id'],
                            'chunk': delta
                        })
                    continue

                # Tool Completion
                if "output_item.done" in event_type:
                    item = event.get('item', {})
                    item_type = item.get('type', '')
                    output_index = event.get('output_index', 0)

                    # Double echo prevention
                    if item_type == 'message':
                        if output_index in captured_output_indices:
                            print(f"[PHASE 1.1] Skipping message.done for output_index={output_index} (already captured {len(captured_output_indices)} delta chunks)")
                            continue
                        else:
                            print(f"[PHASE 1.1] Using message.done fallback for output_index={output_index} (no deltas captured)")
                            for content_part in item.get("content", []) or []:
                                ctype = content_part.get("type", "")
                                if ctype in ("output_text", "text"):
                                    fallback_text = content_part.get("text", "")
                                    if fallback_text:
                                        ordered_event_ledger.append({"type": "text", "content": fallback_text, "output_index": output_index})
                                        ctx.update_accumulator(content_parts, "text", fallback_text)
                                        captured_output_indices.add(output_index)
                        continue

                    if item_type == 'function_call':
                        call_id = item.get('call_id', '')
                        name = item.get('name', '')
                        arguments = item.get('arguments', '')
                        native_tool_calls.append({
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": arguments
                            }
                        })
                        print(f"🔧 [Windsurf Flow] tool_end: {name} (call_id={call_id})")
                        ctx.send_event('tool_end', {'call_id': call_id, 'name': name})

                        content_parts.append({
                            "type": "function_call",
                            "id": call_id,
                            "name": name,
                            "arguments": arguments,
                            "tool": name
                        })
                        current_function_call = None

                    elif 'web_search' in item_type.lower() or item_type.lower() == 'search':
                        ws_status = item.get('status', 'completed')
                        ws_query = item.get('query', '') or item.get('search_query', '') or item.get('input', '')
                        print(f"🌐 [OpenAI Web Search] {item_type} done (status={ws_status}, query={ws_query!r})")
                        print(f"🔍 [OpenAI Web Search] Done item keys: {list(item.keys())}")
                        ctx.send_event('web_search_end', {
                            'status': ws_status,
                            'query': ws_query,
                        })
                        if _synthetic_ws_id:
                            if ws_query and not _synthetic_ws_query:
                                for cp in content_parts:
                                    if cp.get('id') == _synthetic_ws_id and cp.get('type') == 'tool_use':
                                        cp['params'] = {"query": ws_query}
                                        break
                            content_parts.append({
                                "type": "tool_result",
                                "tool_use_id": _synthetic_ws_id,
                                "name": "web_search",
                                "content": f"Web search completed for: {ws_query or _synthetic_ws_query or 'query'}",
                                "is_error": False,
                                "synthetic": True,
                            })
                            print(f"🔧 [T1.4-FIX] Synthesized tool_result for web search: {_synthetic_ws_id}")
                    continue

                # Track completion status + extract citations
                if event_type == "response.completed":
                    last_finish_reason = "stop"
                    # T0 COST: Capture usage from completed response
                    _completed_resp = event.get('response', {})
                    if _completed_resp:
                        _response_usage = _completed_resp.get('usage')
                    if _openai_ws_capability:
                        completed_response = event.get('response', {})
                        if completed_response:
                            try:
                                all_annotations = []
                                for out_item in completed_response.get('output', []):
                                    if out_item.get('type') != 'message':
                                        continue
                                    for cp in out_item.get('content', []):
                                        if cp.get('type') in ('output_text', 'text'):
                                            for ann in cp.get('annotations', []):
                                                if ann.get('type') == 'url_citation':
                                                    all_annotations.append(ann)
                                if all_annotations:
                                    ws_citations = normalize_openai_citations(all_annotations)
                                    if ws_citations and ws_citations.sources:
                                        print(f"🌐 [OpenAI Web Search] Extracted {len(ws_citations.sources)} citation sources")
                                        citations_payload = citations_to_dict(ws_citations)
                                        ctx.send_event('citations', citations_payload)
                                        content_parts.append({
                                            "type": "citations",
                                            "citations": citations_payload
                                        })
                                        if _synthetic_ws_id and ws_citations.sources:
                                            sources_text = "\nSources:\n" + "\n".join(
                                                f"({i+1}) [{s.get('title', s.get('url', ''))}]({s.get('url', '')})"
                                                for i, s in enumerate(ws_citations.sources)
                                            )
                                            for cp in content_parts:
                                                if cp.get('type') == 'tool_result' and cp.get('tool_use_id') == _synthetic_ws_id:
                                                    cp['content'] = (cp.get('content', '') + sources_text)
                                                    break
                            except Exception as cite_err:
                                print(f"⚠️ [OpenAI Web Search] Citation extraction error: {cite_err}")

            # Flush remaining filtered assistant text
            remaining = stream_filter.flush()
            if remaining:
                _process_visible(remaining)
            _finalize_visible()

            # Retrieve Full Text from Ledger
            full_text_content = ""
            for part in ordered_event_ledger:
                if part.get("type") == "text":
                    full_text_content += part.get("content", "")

            if not full_text_content and not content_parts and stream_filter.potential_start_buffer:
                full_text_content = stream_filter.potential_start_buffer

            if _session_id:
                unregister_active_stream(_session_id)

            # T0 COST OPTIMIZATION: Log cache telemetry
            if _response_usage:
                _ct = parse_openai_usage(model=ctx.model, usage=_response_usage)
                _cost_data_dir = os.path.join(ctx.relay_dir, "cost") if ctx.relay_dir else None
                log_cache_telemetry(_ct, data_dir=_cost_data_dir)

            return {
                "text": full_text_content,
                "content_parts": content_parts,
                "native_tool_calls": native_tool_calls,
                "finish_reason": last_finish_reason or "stop",
                "thinking_blocks": []
            }

    except httpx.HTTPStatusError as e:
        if _session_id:
            unregister_active_stream(_session_id)
        error_body = ""
        error_msg = ""
        try:
            error_body = e.response.text[:500]
            if error_body:
                try:
                    parsed = json.loads(error_body)
                    error_msg = parsed.get('error', {}).get('message', error_body)
                except json.JSONDecodeError:
                    error_msg = error_body
            ctx.update_accumulator(content_parts, "error", error_msg or error_body)
        except Exception:
            pass

        print(f"❌ [LLM Bridge] OpenAI Responses HTTPError {e.response.status_code}: {error_msg or error_body}")
        if e.response.status_code == 429:
            raise RuntimeError("OpenAI rate limit hit (429). Please wait and try again.")
        raise RuntimeError(f"OpenAI API error: {e.response.status_code} - {error_msg or error_body[:300]}")
    except Exception as e:
        if _session_id:
            unregister_active_stream(_session_id)
        print(f"❌ [LLM Bridge] Stream Loop Exception: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()

        if ordered_event_ledger or native_tool_calls:
            full_text_content = ""
            for part in ordered_event_ledger:
                if part.get("type") == "text":
                    full_text_content += part.get("content", "")

            return {
                "text": full_text_content,
                "content_parts": content_parts,
                "native_tool_calls": native_tool_calls,
                "finish_reason": "error",
                "error": str(e)
            }

        print(f"⚠️ [LLM Bridge] OpenAI Responses streaming failed, falling back: {e}")
        fallback_answer = await _responses_fallback()
        ctx.update_accumulator(content_parts, "text", fallback_answer)
        if not fallback_answer:
            raise RuntimeError(f"OpenAI Responses call failed: {e}") from e

        return fallback_answer

    # PHASE 1.6: Close any remaining open thought block
    if current_thought_buffer:
        thought_text = "".join(current_thought_buffer).strip()
        if thought_text and thought_text.lower() not in metadata_tokens:
            ordered_event_ledger.append({"type": "thought", "content": thought_text})
        if reasoning_open:
            print("[Backend Debug] Emitting thought_end (final)")
            ctx.send_event('thought_end', {})
        reasoning_open = False

    # If streaming produced no content AND no tool calls, fall back
    if not ordered_event_ledger and not native_tool_calls:
        fallback_answer = await _responses_fallback()
        ctx.update_accumulator(content_parts, "text", fallback_answer)
        return fallback_answer

    # PHASE 1.6: Chronological Serialization
    full_response_parts: List[str] = []
    for evt in ordered_event_ledger:
        if evt["type"] == "thought":
            full_response_parts.append("<thought>")
            full_response_parts.append(evt["content"])
            full_response_parts.append("</thought>\n\n")
        elif evt["type"] == "text":
            full_response_parts.append(evt["content"])

    text_content = "".join(full_response_parts)

    # GPT-5.1 FIX: When model returns ONLY tool calls with no text
    if native_tool_calls and not text_content.strip():
        tool_names = [tc.get("function", {}).get("name", "unknown") for tc in native_tool_calls]
        synthesized = f"[Executing tools: {', '.join(tool_names)}]"
        text_content = synthesized
        print(f"🔧 [GPT-5.1 Fix] Synthesized text for tool-only response: {synthesized}")
        ctx.send_event('text_delta', {'chunk': synthesized})
        ctx.update_accumulator(content_parts, "text", synthesized)

    if native_tool_calls:
        print(f"\U0001f4e6 [OpenAI Responses] Returning {len(native_tool_calls)} function calls")
        return {
            "text": text_content,
            "content_parts": content_parts,
            "native_tool_calls": native_tool_calls,
            "finish_reason": last_finish_reason
        }

    return {
        "text": text_content,
        "content_parts": content_parts,
        "finish_reason": last_finish_reason
    }
