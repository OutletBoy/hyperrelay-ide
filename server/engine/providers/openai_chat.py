"""
OpenAI Chat Completions Provider — Legacy / DeepSeek path
=========================================================
Extracted from ``LLMBridge._call_openai_sync()`` in T7.1 Phase 3 Step 4.

Entry point: ``call_chat_completions_async(request, ctx, openai_messages,
              is_gpt5_family, is_gpt51, is_gpt52)``

Handles:
- Chat Completions ``/v1/chat/completions`` with SSE streaming
- DeepSeek V3 / R1 (``reasoning_content`` field for thought bubbles)
- Native ``tool_calls`` in delta (streamed argument accumulation)
- GPT-5.1/5.2 post-stream reasoning summary fetch via Responses API
- Phase 36 vision (``image_url`` content blocks)
- Tag-based ``<thought>`` reasoning parser
- Phase 39 stream registry for stop detection

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

import json
import os
import time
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
from server.engine.providers.http_utils import (
    get_safe_tool_choice,
    stream_request_with_retry,
    request_with_retry,
)
from server.engine.llm_bridge import LLMProvider
from server.engine.provider_dialects import format_tools_for_provider
from server.engine.providers.cost_telemetry import (
    parse_openai_usage,
    parse_deepseek_usage,
    log_cache_telemetry,
)


async def call_chat_completions_async(
    request: "LLMRequest",
    ctx: ProviderCallContext,
    openai_messages: List[Dict[str, Any]],
    is_gpt5_family: bool,
    is_gpt51: bool,
    is_gpt52: bool,
    _session_id: Optional[str] = None,
) -> Union[str, Dict[str, Any]]:
    """
    OpenAI Chat Completions async streaming path via httpx.

    Used for non-GPT-5.1/5.2 OpenAI models and DeepSeek.
    Migrated from sync urllib to async httpx in T1.6.
    """
    # Phase 36: Image Visibility (Chat Completions) - Inject attachments into LAST user message
    if getattr(request, 'image_attachments', None):
        last_user_idx = -1
        for idx in range(len(openai_messages) - 1, -1, -1):
            if openai_messages[idx].get('role') == 'user':
                last_user_idx = idx
                break

        if last_user_idx != -1:
            current_content = openai_messages[last_user_idx].get('content', '')
            if isinstance(current_content, list):
                new_content = list(current_content)
            else:
                new_content = [{"type": "text", "text": current_content}]

            for img in request.image_attachments:
                new_content.append({
                    "type": "image_url",
                    "image_url": {
                        "url": img.get('url', ''),
                        "detail": img.get('detail', 'high')
                    }
                })

            openai_messages[last_user_idx]['content'] = new_content
            print(f"🖼️ [LLM Bridge] Injected {len(request.image_attachments)} images into message {last_user_idx}")

    # NATIVE TOOL CALLING: Add tools to Chat Completions
    native_tools = format_tools_for_provider(ctx.provider, ctx.model, mode=ctx.interaction_mode)
    print(f"🔧 [OpenAI Native Tools] Adding {len(native_tools)} function definitions (mode={ctx.interaction_mode})")

    # Use centralized tool_choice helper for future-proof compatibility
    # Covers: DeepSeek Reasoner, OpenAI o-series, and future reasoning models
    force_tool = getattr(request, 'force_tool_use', False)
    provider_name = "deepseek" if ctx.provider_type == LLMProvider.DEEPSEEK else "openai"
    tool_choice_value = get_safe_tool_choice(provider_name, ctx.model, force_tool)

    # Base request body for Chat Completions (non-GPT-5.1/5.2 models)
    request_body = {
        "model": ctx.model,
        "messages": openai_messages,
        "stream": True,
    }

    # Only include tools when available (strict_chat → empty list → omit entirely)
    if native_tools:
        request_body["tools"] = native_tools
        # Only add tool_choice if supported by model
        if tool_choice_value is not None:
            request_body["tool_choice"] = tool_choice_value

    if is_gpt5_family:
        # Other GPT-5 models (e.g., gpt-5, gpt-5-mini, gpt-5-nano) stay on
        # Chat Completions but use max_completion_tokens per OpenAI's
        # guidance.
        request_body["max_completion_tokens"] = request.max_tokens
    else:
        # Non-GPT-5 models (gpt-4o, o3, etc.) use standard Chat
        # Completions fields.
        max_tokens_value = request.max_tokens

        # DeepSeek V3 (deepseek-chat) has a hard cap of 8192 max_tokens
        # DeepSeek R1 (deepseek-reasoner) supports up to 64000
        if ctx.provider_type == LLMProvider.DEEPSEEK:
            model_lower = ctx.model.lower()
            if 'reasoner' in model_lower:
                max_tokens_value = min(max_tokens_value, 64000)
            else:
                # V3 cap at 8192
                if max_tokens_value > 8192:
                    print(f"⚙️ [DeepSeek V3] Capping max_tokens from {max_tokens_value} to 8192 (API hard limit)")
                    max_tokens_value = 8192

        request_body["max_tokens"] = max_tokens_value
        request_body["temperature"] = request.temperature

    # Respect base_url from agent config when available
    base_url = ctx.base_url or 'https://api.openai.com/v1'
    base_url = base_url.rstrip('/')
    endpoint = f"{base_url}/chat/completions"

    # PHASE 9 / PHASE 7: Debug payload dump for Chat Completions path
    # (DeepSeek, older OpenAI models, any OpenAI-compatible provider)
    ctx.dump_debug_payload(request_body, context="openai_chat_completions")

    full_response: List[str] = []
    # PHASE 06.1-C2: DeepSeek uses native tool calling, so don't emit speculative tool events
    stream_filter = ToolJsonStreamFilter(send_event=None)

    # NATIVE TOOL CALLING: Extract native tool calls from OpenAI Chat Completions
    native_tool_calls: List[Dict[str, Any]] = []
    tool_call_args: Dict[int, str] = {}
    last_finish_reason: Optional[str] = None

    # T0 COST OPTIMIZATION: Capture usage from final SSE chunk
    _final_usage: Optional[Dict[str, Any]] = None

    # Local streaming parser to map <thought>...</thought> tags in the
    # visible text stream into SSE thought_* events for all OpenAI models
    # (including GPT-5.1 / 5.2). Does not alter full_response contents.
    start_tag = "<thought>"
    end_tag = "</thought>"
    start_len = len(start_tag)
    end_len = len(end_tag)
    in_thought = False
    thought_start_time = None  # PHASE 06.1C: Track thought duration for tag-based parser
    pending = ""

    # PHASE 1.4: Content-Part Accumulator
    content_parts: List[Dict[str, Any]] = []

    def _emit(chunk: str, is_thought: bool) -> None:
        if chunk:
            event_type = "thought_delta" if is_thought else "text_delta"
            ctx.send_event(event_type, {"chunk": chunk})
            ctx.update_accumulator(content_parts, "thought" if is_thought else "text", chunk)

    def _process_visible(visible: str) -> None:
        nonlocal pending, in_thought, thought_start_time
        if not visible:
            return
        pending += visible

        while True:
            if in_thought:
                # Look for closing </thought>
                idx = pending.find(end_tag)
                if idx == -1:
                    # No closing tag yet: emit all but a small tail to
                    # allow boundary-spanning tags.
                    safe_len = max(0, len(pending) - (end_len - 1))
                    if safe_len > 0:
                        _emit(pending[:safe_len], True)
                        pending = pending[safe_len:]
                    break
                # Emit reasoning text up to the closing tag
                if idx > 0:
                    _emit(pending[:idx], True)
                pending = pending[idx + end_len:]
                # PHASE 06.1C: Calculate and emit duration
                duration = round(time.time() - thought_start_time, 1) if thought_start_time else 0
                ctx.send_event("thought_end", {"duration": duration})
                ctx.stamp_thought_duration(content_parts, duration)
                thought_start_time = None
                in_thought = False
                # Continue loop in case more tags are present
            else:
                # Look for opening <thought>
                idx = pending.find(start_tag)
                if idx == -1:
                    # No opening tag yet: emit all but a small tail
                    safe_len = max(0, len(pending) - (start_len - 1))
                    if safe_len > 0:
                        _emit(pending[:safe_len], False)
                        pending = pending[safe_len:]
                    break
                # Emit any plain text before the tag
                if idx > 0:
                    _emit(pending[:idx], False)
                # Skip the opening tag and enter thought mode
                pending = pending[idx + start_len:]
                thought_start_time = time.time()  # PHASE 06.1C: Track start time
                ctx.send_event("thought_start", {})
                in_thought = True

    def _finalize_visible() -> None:
        nonlocal pending, in_thought, thought_start_time
        if not pending:
            return
        if in_thought:
            # Flush remaining reasoning and close the thought block
            _emit(pending, True)
            # PHASE 06.1C: Calculate and emit duration for final flush
            duration = round(time.time() - thought_start_time, 1) if thought_start_time else 0
            ctx.send_event("thought_end", {"duration": duration})
            ctx.stamp_thought_duration(content_parts, duration)
            thought_start_time = None
        else:
            _emit(pending, False)
        pending = ""
        in_thought = False

    try:
        async with stream_request_with_retry(
            provider_key="openai",
            method="POST",
            url=endpoint,
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {ctx.api_key}'
            },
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
                    print(f"🛑 [OpenAI/ChatCompletions] Stop requested - breaking stream")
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
                                choices = chunk_data.get('choices', [])
                                if choices:
                                    choice = choices[0]

                                    # Track finish reason
                                    if 'finish_reason' in choice and choice['finish_reason']:
                                        last_finish_reason = choice['finish_reason']

                                    delta = choice.get('delta', {})

                                    # NATIVE TOOL CALLING: Extract tool_calls from delta
                                    if 'tool_calls' in delta:
                                        for tc in delta['tool_calls']:
                                            idx = tc.get('index', 0)

                                            # New tool call starting
                                            if 'id' in tc:
                                                tool_call_args[idx] = ''
                                                native_tool_calls.append({
                                                    "id": tc.get('id', ''),
                                                    "type": tc.get('type', 'function'),
                                                    "function": {
                                                        "name": tc.get('function', {}).get('name', ''),
                                                        "arguments": ''
                                                    }
                                                })
                                                print(f"🔧 [OpenAI Native] Found tool_call: {tc.get('function', {}).get('name')}")
                                                ctx.send_event('tool_start', {
                                                    'call_id': tc.get('id', ''),
                                                    'name': tc.get('function', {}).get('name', '')
                                                })

                                            # Accumulate function arguments
                                            if 'function' in tc and 'arguments' in tc['function']:
                                                if idx < len(native_tool_calls):
                                                    native_tool_calls[idx]['function']['arguments'] += tc['function']['arguments']
                                                    ctx.send_event('tool_delta', {
                                                        'call_id': native_tool_calls[idx]['id'],
                                                        'chunk': tc['function']['arguments']
                                                    })

                                    # DEEPSEEK: Handle reasoning_content for thought bubbles
                                    # DeepSeek's reasoner model streams thinking in reasoning_content field
                                    reasoning_content = delta.get('reasoning_content', '')
                                    if reasoning_content:
                                        if not in_thought:
                                            thought_start_time = time.time()  # PHASE 06.1C: Track start
                                            ctx.send_event('thought_start', {})
                                            in_thought = True
                                        ctx.send_event('thought_delta', {'chunk': reasoning_content})
                                        ctx.update_accumulator(content_parts, "thought", reasoning_content)

                                    text = delta.get('content', '')
                                    if text:
                                        # Close thought bubble when content starts (DeepSeek pattern)
                                        if in_thought:
                                            # PHASE 06.1C: Calculate and emit duration
                                            duration = round(time.time() - thought_start_time, 1) if thought_start_time else 0
                                            ctx.send_event('thought_end', {'duration': duration})
                                            ctx.stamp_thought_duration(content_parts, duration)
                                            thought_start_time = None
                                            in_thought = False
                                        # PROMPT 3: Filter tool JSON from visible stream
                                        visible, raw = stream_filter.filter_chunk(text)
                                        full_response.append(raw)  # Keep raw for parsing
                                        # Map <thought> tags in visible text to thought_* events
                                        _process_visible(visible)

                                # T0 COST: Capture usage from final chunk
                                _chunk_usage = chunk_data.get('usage')
                                if _chunk_usage:
                                    _final_usage = _chunk_usage
                            except json.JSONDecodeError:
                                pass

        # Flush any remaining text
        remaining = stream_filter.flush()
        if remaining:
            _process_visible(remaining)
        # Flush any buffered visible text and close open thought blocks
        _finalize_visible()

        # DEEPSEEK: Close any unclosed reasoning_content thought bubble
        if in_thought:
            # PHASE 06.1C: Calculate and emit duration
            duration = round(time.time() - thought_start_time, 1) if thought_start_time else 0
            ctx.send_event('thought_end', {'duration': duration})
            thought_start_time = None
            in_thought = False

        # At this point, Chat Completions streaming has finished and the
        # visible answer has already been streamed. For GPT-5.1/5.2, we
        # now *optionally* fetch a provider-native reasoning summary via
        # a separate non-streaming Responses call and surface it as a
        # thought bubble, without altering the main streaming path.
        response_text = "".join(full_response)

        if is_gpt51 or is_gpt52:
            response_text = await _fetch_reasoning_summary(
                request, ctx, openai_messages, response_text, content_parts
            )

        # PHASE 39: Unregister stream on normal completion
        if _session_id:
            unregister_active_stream(_session_id)

        # T0 COST OPTIMIZATION: Log cache telemetry
        if _final_usage:
            _is_deepseek = (ctx.provider_type == LLMProvider.DEEPSEEK)
            if _is_deepseek:
                _ct = parse_deepseek_usage(model=ctx.model, usage=_final_usage)
            else:
                _ct = parse_openai_usage(model=ctx.model, usage=_final_usage)
            _cost_data_dir = os.path.join(ctx.relay_dir, "cost") if ctx.relay_dir else None
            log_cache_telemetry(_ct, data_dir=_cost_data_dir)

        # NATIVE TOOL CALLING: Return structured response
        if native_tool_calls:
            print(f"📦 [OpenAI Native] Returning {len(native_tool_calls)} tool calls, finish_reason={last_finish_reason}")
            return {
                "text": response_text,
                "content_parts": content_parts,
                "native_tool_calls": native_tool_calls,
                "finish_reason": last_finish_reason
            }

        # If no tools but we have content parts, return structured
        return {
            "text": response_text,
            "content_parts": content_parts,
            "finish_reason": last_finish_reason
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
        except Exception:
            pass

        print(f"❌ [LLM Bridge] OpenAI HTTPError {e.response.status_code}: {error_msg or error_body}")
        if e.response.status_code == 429:
            raise RuntimeError("OpenAI rate limit hit (429). Please wait and try again.")
        raise RuntimeError(f"OpenAI API error: {e.response.status_code} - {error_msg or error_body[:300]}")


async def _fetch_reasoning_summary(
    request: "LLMRequest",
    ctx: ProviderCallContext,
    openai_messages: List[Dict[str, Any]],
    response_text: str,
    content_parts: List[Dict[str, Any]],
) -> str:
    """Fetch GPT-5.1/5.2 reasoning summary via non-streaming Responses call.

    Returns the response_text, potentially prepended with a <thought> block.
    """
    reasoning_text = ""
    try:
        agent_params = ctx.parameters or {}
        # Phase 14: Prefer request-scoped override, fall back to agent params
        effort = getattr(request, 'reasoning_effort', None) or agent_params.get('reasoning_effort', 'low')
        allowed_efforts = ['none', 'low', 'medium', 'high', 'xhigh']
        if effort not in allowed_efforts:
            effort = 'low'

        # Re-flatten conversation into a single text input for
        # the Responses API, mirroring the earlier logic.
        conversation_parts: List[str] = []
        for msg in openai_messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if not content:
                continue
            if role == "system":
                prefix = "SYSTEM"
            elif role == "user":
                prefix = "USER"
            else:
                prefix = "ASSISTANT"
            conversation_parts.append(f"[{prefix}]\n{content}")
        input_text = "\n\n".join(conversation_parts)

        # Build a small, non-streaming Responses request focused
        # on producing a reasoning summary. We ignore the model's
        # answer here and only use the reasoning summary text.
        base_url = ctx.base_url or 'https://api.openai.com/v1'
        base_url = base_url.rstrip('/')
        reasoning_endpoint = f"{base_url}/responses"

        reasoning_body: Dict[str, Any] = {
            "model": ctx.model,
            "input": input_text,
            # Keep this modest; we only need a summary, not a
            # full second answer.
            "max_output_tokens": min(request.max_tokens, 256),
            "reasoning": {
                "effort": effort,
                "summary": "auto",
            },
        }

        reasoning_response = await request_with_retry(
            provider_key="openai",
            method="POST",
            url=reasoning_endpoint,
            headers={
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {ctx.api_key}'
            },
            json_body=reasoning_body,
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=30.0),
            max_retries=1,
        )
        reasoning_response.raise_for_status()
        reasoning_data = reasoning_response.json()

        # Extract reasoning summary text from Responses output.
        reasoning_parts: List[str] = []
        metadata_tokens = {"detailed", "detaild", "brief", "short", "auto"}

        def _collect_summary_text(summary_field: Any) -> List[str]:
            """Collect text from a ``reasoning.summary`` field."""
            collected: List[str] = []
            allowed_types = {
                "reasoning_text",
                "reasoning_summary_text",
                "summary_text",
                "output_text",
                "text",
            }

            def _handle_one(part: Any) -> None:
                # Plain string summary
                if isinstance(part, str):
                    text_val = part.strip()
                    if text_val:
                        collected.append(text_val)
                    return

                # Dict-shaped summary object
                if isinstance(part, dict):
                    part_type = part.get("type")
                    # If type is present but unknown, ignore; if missing, be lenient
                    if part_type is None or part_type in allowed_types:
                        text_val = part.get("text") or part.get("content") or ""
                        if isinstance(text_val, str):
                            text_val = text_val.strip()
                            if text_val:
                                collected.append(text_val)

            if isinstance(summary_field, list):
                for el in summary_field:
                    _handle_one(el)
            else:
                _handle_one(summary_field)

            return collected

        # Primary source: top-level `reasoning.summary` field.
        reasoning_obj = reasoning_data.get("reasoning") or {}
        summary_field: Any = reasoning_obj.get("summary")
        if summary_field is not None:
            reasoning_parts.extend(_collect_summary_text(summary_field))

        # If the only thing we collected looks like a non-textual
        # style/metadata token (e.g., "detailed"), discard it so
        # that we can fall back to richer structures below.
        if reasoning_parts:
            preview = "\n".join(reasoning_parts).strip().lower()
            if preview in metadata_tokens:
                print(f"⚠️ [LLM Bridge] Discarding non-textual reasoning summary token from OpenAI: {preview!r}")
                reasoning_parts = []

        # Additional fallback: walk the `reasoning` object itself
        # for any nested reasoning-like text (e.g., steps) for
        # providers that structure summaries more deeply.
        if not reasoning_parts and reasoning_obj:
            def _walk_reasoning(node: Any) -> None:
                if isinstance(node, dict):
                    node_type = str(node.get("type", "") or "")
                    if any(t in node_type for t in ("reasoning", "step")):
                        for key in ("summary", "text", "content"):
                            if key in node and node[key] is not None:
                                reasoning_parts.extend(
                                    _collect_summary_text(node[key])
                                )
                    for v in node.values():
                        _walk_reasoning(v)
                elif isinstance(node, list):
                    for v in node:
                        _walk_reasoning(v)

            _walk_reasoning(reasoning_obj)

        # Fallback: scan `output` items for any embedded reasoning
        if not reasoning_parts:
            output_items = reasoning_data.get("output") or []
            if isinstance(output_items, dict):
                output_items = [output_items]
            if isinstance(output_items, list):
                for item in output_items:
                    if not isinstance(item, dict):
                        continue
                    item_type = str(item.get("type", "") or "")

                    if "reasoning" in item_type:
                        summary_nested = item.get("summary") or item.get("content")
                        if summary_nested is not None:
                            reasoning_parts.extend(_collect_summary_text(summary_nested))

                    if item.get("type") == "message":
                        for content_part in item.get("content", []) or []:
                            if not isinstance(content_part, dict):
                                continue
                            ctype = str(content_part.get("type", "") or "")
                            if ctype in ("reasoning_text", "reasoning_summary_text"):
                                reasoning_parts.extend(_collect_summary_text(content_part))

        if not reasoning_parts:
            try:
                top_keys = list(reasoning_data.keys())
            except Exception:
                top_keys = []
            print(f"⚠️ [LLM Bridge] OpenAI reasoning summary empty or missing; top-level keys={top_keys}")

        reasoning_text = "\n".join(reasoning_parts).strip()
        # Final guard against obviously non-summary metadata tokens
        if reasoning_text and reasoning_text.strip().lower() in metadata_tokens:
            print(f"⚠️ [LLM Bridge] Ignoring non-textual reasoning summary token from OpenAI: {reasoning_text!r}")
            reasoning_text = ""
    except Exception as e:
        # If reasoning summary fails for any reason, we log and
        # fall back to returning the streamed answer only.
        print(f"⚠️ [LLM Bridge] OpenAI reasoning summary fetch failed: {e}")
        reasoning_text = ""

    if reasoning_text:
        # Emit the reasoning summary as a thought bubble over SSE,
        # after the main answer has already streamed.
        ctx.send_event("thought_start", {})
        ctx.send_event("thought", {"chunk": reasoning_text})
        ctx.send_event("thought_end", {})
        ctx.update_accumulator(content_parts, "thought", reasoning_text)

        # Prepend the reasoning summary as a <thought> block to
        # the stored full response so history can render it.
        response_text = f"<thought>{reasoning_text}</thought>\n\n" + response_text

    return response_text
