"""
T7.2 Phase 7 — External AI Helper Functions (Legacy Streaming)

Verbatim extraction from server.py. These are pure functions with no `self`
reference — they handle provider-specific SSE streaming, response extraction,
and history format conversion.

// ANTI-MONOLITH: EXEMPT — tightly coupled provider streaming functions;
// decomposition would scatter related logic across files and reduce quality.
"""

import json
import re
import urllib.request
import urllib.error

from server.engine_rebuild import request_shape
from server.engine_rebuild.timeout_config import resolve_timeout

# ================================================================
# Gemini Prompt Budget Constants
# Phase 34: Massive limits for modern large-context models
# ================================================================
GEMINI_SYSTEM_PROMPT_MAX_CHARS = 500000
GEMINI_MESSAGE_PART_MAX_CHARS = 500000
GEMINI_TOTAL_TEXT_MAX_CHARS = 2000000
GEMINI_FILE_TREE_MAX_CHARS = 200000
GEMINI_ACTIVE_FILE_MAX_CHARS = 500000
GEMINI_FILE_CONTEXT_MAX_CHARS = 500000


def _clamp_text(text, max_chars, label):
    if not text:
        return text
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n... [{label} TRUNCATED to {max_chars} chars]"


def extract_gemini_response(candidates):
    """
    Extract response from Gemini API candidates, handling thinking mode properly.
    
    Returns: Full response text with thoughts wrapped in <thought> tags
    """
    if not candidates:
        return 'No response from agent'
    
    content = candidates[0].get('content', {})
    parts = content.get('parts', [])
    
    if not parts:
        return 'No response from agent'
    
    thought_texts = []
    response_texts = []
    
    for part in parts:
        text = part.get('text', '')
        if not text:
            continue
            
        # Check if this is a thought part (has thought: true flag)
        if part.get('thought', False):
            thought_texts.append(text)
        else:
            response_texts.append(text)
    
    # Build final response
    final_response = ''
    
    # Wrap thoughts in <thought> tags for frontend rendering
    if thought_texts:
        final_response += '<thought>\n' + '\n'.join(thought_texts) + '\n</thought>\n\n'
    
    # Append actual response (with the <patch>, <file>, <shell> tags!)
    if response_texts:
        final_response += '\n'.join(response_texts)
    elif not thought_texts:
        final_response = 'No response from agent'
    
    return final_response


def apply_gemini_prompt_budget(system_prompt, gemini_contents):
    system_prompt = system_prompt or ""
    gemini_contents = gemini_contents or []

    original_system_len = len(system_prompt)
    original_count = len(gemini_contents)

    system_prompt = _clamp_text(system_prompt, GEMINI_SYSTEM_PROMPT_MAX_CHARS, "SYSTEM PROMPT")

    selected_rev = []
    total_text_chars = 0

    for msg in reversed(gemini_contents):
        if not isinstance(msg, dict):
            continue

        msg_parts = msg.get('parts', [])
        new_parts = []
        msg_text_chars = 0
        for part in msg_parts:
            if isinstance(part, dict) and isinstance(part.get('text'), str):
                new_text = _clamp_text(part['text'], GEMINI_MESSAGE_PART_MAX_CHARS, "MESSAGE")
                msg_text_chars += len(new_text)
                new_part = dict(part)
                new_part['text'] = new_text
                new_parts.append(new_part)
            else:
                new_parts.append(part)

        if selected_rev and (total_text_chars + msg_text_chars) > GEMINI_TOTAL_TEXT_MAX_CHARS:
            break

        new_msg = dict(msg)
        new_msg['parts'] = new_parts
        selected_rev.append(new_msg)
        total_text_chars += msg_text_chars

    selected = list(reversed(selected_rev))

    if (original_system_len != len(system_prompt)) or (original_count != len(selected)):
        print(
            f"📉 [GEMINI BUDGET] system_chars {original_system_len}->{len(system_prompt)}, "
            f"contents {original_count}->{len(selected)}, contents_text_chars={total_text_chars}"
        )
    else:
        print(f"📦 [GEMINI BUDGET] system_chars={len(system_prompt)}, contents={len(selected)}, contents_text_chars={total_text_chars}")

    return system_prompt, selected


# ================================================================
# PHASE 33.5: MULTI-PROVIDER STREAMING HELPERS
# Extracted streaming logic for Gemini, Claude, and OpenAI
# Each provider has different SSE formats - these helpers normalize them
# ================================================================

def stream_gemini_response(api_key, model, gemini_contents, gen_config, system_prompt, send_event):
    """
    Streams response from Gemini API and sends events via callback.
    
    Args:
        api_key: Gemini API key
        model: Model name (e.g., 'gemini-2.0-flash-exp')
        gemini_contents: List of content dicts in Gemini format
        gen_config: Generation config dict (temperature, maxOutputTokens, thinking_config)
        system_prompt: Full system prompt string
        send_event: Callback function(event_type, data_dict) to emit SSE events
        
    Returns:
        full_response: The complete response text
    """
    import ssl
    
    system_prompt, gemini_contents = apply_gemini_prompt_budget(system_prompt, gemini_contents)

    # Build request body
    request_body = {
        "contents": gemini_contents,
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "generationConfig": gen_config
    }
    
    # Gemini streaming endpoint
    api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
    
    print(f"🌊 [STREAM-GEMINI] Starting SSE stream to {model}...")
    
    # Make streaming request
    req_data = json.dumps(request_body).encode('utf-8')
    req = urllib.request.Request(
        api_url,
        data=req_data,
        headers={'Content-Type': 'application/json'},
        method='POST'
    )
    
    ctx = ssl.create_default_context()
    full_response = ""
    
    # State machine for thought parsing
    parser_state = "text"  # text | in_thought
    in_native_thought = False  # Gemini provider-native thinking stream
    native_thought_warned = False  # Log non-text payloads once
    
    try:
        # Increased timeout to 300s (5 min) for long responses with thinking mode
        with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("external_ai_stream")) as response:
            # Read SSE stream from Gemini
            buffer = ""
            finish_reason = None
            usage_metadata = None
            
            for line in response:
                line = line.decode('utf-8')
                buffer += line
                
                # SSE format: "data: {...}\n\n"
                if buffer.endswith('\n\n') or buffer.endswith('\r\n\r\n'):
                    for event_line in buffer.strip().split('\n'):
                        if event_line.startswith('data: '):
                            json_str = event_line[6:]
                            try:
                                chunk_data = json.loads(json_str)
                                
                                # Check for usage metadata (token counts)
                                if 'usageMetadata' in chunk_data:
                                    usage_metadata = chunk_data['usageMetadata']
                                    print(f"📊 [STREAM-GEMINI] Usage: {usage_metadata}")
                                
                                candidates = chunk_data.get('candidates', [])
                                if candidates:
                                    # Check finish reason
                                    candidate_finish = candidates[0].get('finishReason')
                                    if candidate_finish:
                                        finish_reason = candidate_finish
                                        print(f"🏁 [STREAM-GEMINI] Finish reason: {finish_reason}")
                                    
                                    parts = candidates[0].get('content', {}).get('parts', [])
                                    for part in parts:
                                        # Provider-native Gemini thinking stream
                                        thought_flag = part.get('thought')
                                        text = part.get('text', '') or ''
                                        
                                        # DEBUG: Log every part for relay chain debugging
                                        if text:
                                            print(f"📝 [STREAM-GEMINI] Part: thought_flag={thought_flag}, text_len={len(text)}, preview='{text[:50]}...'")

                                        # If Gemini marks this part as a "thought" (boolean flag),
                                        # stream its text as thought_* events instead of normal text.
                                        if isinstance(thought_flag, bool):
                                            if thought_flag and text:
                                                # Start a native thought segment if not already in one
                                                if not in_native_thought:
                                                    send_event("thought_start", {})
                                                    in_native_thought = True
                                                    full_response += "<thought>"
                                                # Stream the provider's actual thinking tokens
                                                send_event("thought", {"chunk": text})
                                                full_response += text
                                                # Do NOT treat this chunk as visible answer text
                                                continue
                                            # If thought_flag is False, fall through to normal text handling below
                                        elif thought_flag is not None and not native_thought_warned:
                                            # Unexpected non-bool payload in `thought` field; log once and
                                            # treat associated text as normal answer content.
                                            try:
                                                tname = type(thought_flag).__name__
                                            except Exception:
                                                tname = "unknown"
                                            print(f"🧠 [STREAM-GEMINI] Unexpected native thought flag type={tname}")
                                            native_thought_warned = True

                                        # Normal text handling (no or false thought flag)
                                        if text and (not isinstance(thought_flag, bool) or thought_flag is False):
                                            # If we were in a native thought segment and now see normal text,
                                            # close the native thought block.
                                            if in_native_thought:
                                                send_event("thought_end", {})
                                                in_native_thought = False
                                                full_response += "</thought>"

                                            full_response += text
                                            
                                            # Parse for <thought> tags in the text stream (fallback / non-native)
                                            remaining = text
                                            while remaining:
                                                if parser_state == "text":
                                                    # Look for <thought> opening
                                                    thought_start = remaining.find('<thought>')
                                                    if thought_start != -1:
                                                        # Send text before thought
                                                        if thought_start > 0:
                                                            pre_text = remaining[:thought_start]
                                                            send_event("text", {"chunk": pre_text})
                                                        # Start thought
                                                        send_event("thought_start", {})
                                                        parser_state = "in_thought"
                                                        remaining = remaining[thought_start + 9:]  # Skip <thought>
                                                    else:
                                                        # No thought tag, send as text
                                                        send_event("text", {"chunk": remaining})
                                                        remaining = ""
                                                
                                                elif parser_state == "in_thought":
                                                    # Look for </thought> closing
                                                    thought_end = remaining.find('</thought>')
                                                    if thought_end != -1:
                                                        # Send thought content
                                                        if thought_end > 0:
                                                            thought_text = remaining[:thought_end]
                                                            send_event("thought", {"chunk": thought_text})
                                                        # End thought
                                                        send_event("thought_end", {})
                                                        parser_state = "text"
                                                        remaining = remaining[thought_end + 10:]  # Skip </thought>
                                                    else:
                                                        # Still in thought, send as thought chunk
                                                        send_event("thought", {"chunk": remaining})
                                                        remaining = ""
                                                
                            except json.JSONDecodeError:
                                pass
                    buffer = ""
        
        # Close any unclosed thought
        if parser_state == "in_thought":
            send_event("thought_end", {})

        # Close any unclosed native Gemini thought block
        if in_native_thought:
            send_event("thought_end", {})
            full_response += "</thought>"
        
        # Report if stream was truncated
        if finish_reason and finish_reason != 'STOP':
            truncation_msg = f"\n\n[⚠️ Response truncated: {finish_reason}]"
            full_response += truncation_msg
            send_event("text", {"chunk": truncation_msg})
            print(f"⚠️ [STREAM-GEMINI] Response truncated due to: {finish_reason}")
        
        print(f"✅ [STREAM-GEMINI] Complete: {len(full_response)} chars streamed (finish: {finish_reason})")
        return full_response
        
    except urllib.error.HTTPError as http_err:
        # Friendly rate limit handling (avoids noisy tracebacks for 429)
        if getattr(http_err, 'code', None) == 429:
            retry_after = None
            try:
                retry_after = http_err.headers.get('Retry-After')
            except Exception:
                retry_after = None

            details = ''
            try:
                details = http_err.read().decode('utf-8', errors='replace')
            except Exception:
                details = ''

            msg = 'Gemini rate limit hit (HTTP 429).'
            if retry_after:
                msg += f' Retry after {retry_after}s.'
            if details:
                msg += f' Details: {details[:400]}'

            print(f"⚠️ [STREAM-GEMINI] {msg}")
            send_event("error", {"message": msg})
            return full_response

        print(f"❌ [STREAM-GEMINI] HTTP Error {getattr(http_err, 'code', 'unknown')}: {http_err}")
        send_event("error", {"message": str(http_err)})
        return full_response

    except Exception as stream_err:
        print(f"❌ [STREAM-GEMINI] Error: {stream_err}")
        import traceback
        traceback.print_exc()
        send_event("error", {"message": str(stream_err)})
        return full_response


def stream_claude_response(api_key, model, messages, system_prompt, send_event, agent_params=None):
    """
    Streams response from Claude/Anthropic API and sends events via callback.
    
    Args:
        api_key: Anthropic API key
        model: Model name (e.g., 'claude-3-5-sonnet-20241022')
        messages: List of message dicts in Claude format [{"role": "user", "content": "..."}]
        system_prompt: Full system prompt string
        send_event: Callback function(event_type, data_dict) to emit SSE events
        agent_params: Optional agent parameters dict with extended_thinking_enabled, reasoning_effort, max_tokens
        
    Returns:
        full_response: The complete response text
    """
    import ssl
    
    agent_params = agent_params or {}
    
    # DEBUG: Log agent params for relay troubleshooting
    print(f"🔍 [STREAM-CLAUDE DEBUG] agent_params received: {agent_params}")
    
    # SAFETY: Check for recursion guard in agent_params context
    is_safe_retry = agent_params.pop('_is_safe_retry', False)

    try:
        return _stream_claude_internal(api_key, model, messages, system_prompt, send_event, agent_params)
    except urllib.error.HTTPError as e:
        if e.code == 400 and not is_safe_retry:
            print(f"⚠️ [STREAM-CLAUDE] 400 Bad Request encountered. Attempting SELF-HEALING with Safe Mode...")
            # Create SAFE params (standard limits, no beta thinking)
            safe_params = agent_params.copy()
            safe_params['max_tokens'] = 8192
            safe_params['extended_thinking_enabled'] = False
            safe_params['_is_safe_retry'] = True
            
            print(f"🚑 [STREAM-CLAUDE] Retrying with Safe Params: max_tokens=8192, thinking=False")
            return stream_claude_response(api_key, model, messages, system_prompt, send_event, safe_params)
        else:
            # Re-raise if not 400 or already retried
            raise e

def _claude_takes_effort(model):  # TODO: EXTRACT -- the resolved profile decides, never the name
    try:
        from server.engine_rebuild.capabilities import resolver
        return bool(resolver.resolve(model or "", {"provider": "anthropic"}).effort_supported)
    except Exception:
        return False  # the safe floor: no effort field, no effort beta

def _stream_claude_internal(api_key, model, messages, system_prompt, send_event, agent_params):
    """Internal implementation of Claude streaming"""
    import ssl
    
    # Claude API endpoint
    url = "https://api.anthropic.com/v1/messages"
    
    # Check for extended thinking config
    extended_thinking_enabled = agent_params.get('extended_thinking_enabled', False)
    reasoning_effort = agent_params.get('reasoning_effort', 'high')
    max_tokens = agent_params.get('max_tokens', 64000)
    
    print(f"🔍 [STREAM-CLAUDE DEBUG] extended_thinking_enabled={extended_thinking_enabled}, reasoning_effort={reasoning_effort}, max_tokens={max_tokens}")
    
    takes_effort = _claude_takes_effort(model)
    
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json"
    }
    
    # Add beta headers for extended thinking
    if extended_thinking_enabled:
        beta_parts = ["interleaved-thinking-2025-05-14"]
        if takes_effort:
            beta_parts.insert(0, "effort-2025-11-24")
        headers["anthropic-beta"] = ",".join(beta_parts)
        print(f"🧠 [STREAM-CLAUDE] Extended thinking ENABLED with beta: {headers['anthropic-beta']}")
    
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "stream": True,
        "system": system_prompt,
        "messages": messages
    }
    
    # Add thinking config if enabled
    if extended_thinking_enabled:
        # Budget at 80% of max_tokens (min 1024, must be < max_tokens)
        if max_tokens < 2048:
            budget_tokens = max(1024, int(max_tokens * 0.5))
        else:
            budget_tokens = max(1024, int(max_tokens * 0.8))
        budget_tokens = min(budget_tokens, max_tokens - 1)
        
        body["thinking"] = {
            "type": "enabled",
            "budget_tokens": budget_tokens
        }
        print(f"🧠 [STREAM-CLAUDE] Thinking budget: {budget_tokens} tokens")
        
        if takes_effort:
            effort_map = {"low": "low", "medium": "medium", "high": "high"}
            body["output_config"] = {"effort": effort_map.get(reasoning_effort, "high")}
            print(f"🧠 [STREAM-CLAUDE] Opus 4.5 effort: {reasoning_effort}")
    
    print(f"🌊 [STREAM-CLAUDE] Starting SSE stream to {model}...")
    
    req_data = json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=req_data, method='POST')
    for key, value in headers.items():
        req.add_header(key, value)
    
    ctx = ssl.create_default_context()
    full_response = ""
    
    # State for NATIVE thinking_delta tracking only
    # We do NOT parse <thought> tags from text - that would be hallucinated thinking
    in_native_thinking = False
    
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("external_ai_stream")) as response:
            buffer = ""
            for line in response:
                line = line.decode('utf-8')
                buffer += line
                
                # Process complete SSE events
                if buffer.endswith('\n\n') or buffer.endswith('\r\n\r\n'):
                    for event_line in buffer.strip().split('\n'):
                        if event_line.startswith('data: '):
                            json_str = event_line[6:]
                            try:
                                data = json.loads(json_str)
                                event_type = data.get('type', '')
                                
                                if event_type == 'content_block_start':
                                    # Check if this is a thinking block (native API)
                                    content_block = data.get('content_block', {})
                                    if content_block.get('type') == 'thinking':
                                        in_native_thinking = True
                                        full_response += '<thought>\n'  # Wrap for storage/refresh rendering
                                        send_event("thought_start", {})
                                        print(f"🧠 [STREAM-CLAUDE] Native thinking block started")
                                
                                elif event_type == 'content_block_delta':
                                    delta = data.get('delta', {})
                                    delta_type = delta.get('type', '')
                                    
                                    if delta_type == 'text_delta':
                                        # IMPORTANT: Just send text as-is, do NOT parse for <thought> tags
                                        # If the AI generates <thought> tags in text, that's hallucinated thinking
                                        # Real thoughts only come from native thinking_delta events
                                        text = delta.get('text', '')
                                        if text:
                                            full_response += text
                                            send_event("text", {"chunk": text})
                                                        
                                    elif delta_type == 'thinking_delta':
                                        # Claude's NATIVE extended thinking mode - this is real reasoning
                                        thinking = delta.get('thinking', '')
                                        if thinking:
                                            full_response += thinking  # Include in stored response (inside <thought> tags)
                                            send_event("thought", {"chunk": thinking})
                                
                                elif event_type == 'content_block_stop':
                                    # Close native thinking block if we were in one
                                    if in_native_thinking:
                                        full_response += '\n</thought>\n\n'  # Close tag for storage
                                        send_event("thought_end", {})
                                        in_native_thinking = False
                                        print(f"🧠 [STREAM-CLAUDE] Native thinking block ended")
                                
                                elif event_type == 'message_stop':
                                    pass  # Handled after loop
                                    
                            except json.JSONDecodeError:
                                pass
                    buffer = ""
        
        # Close any unclosed native thinking block
        if in_native_thinking:
            send_event("thought_end", {})
        
        print(f"✅ [STREAM-CLAUDE] Complete: {len(full_response)} chars streamed")
        return full_response
        
    except Exception as stream_err:
        print(f"❌ [STREAM-CLAUDE] Error: {stream_err}")
        import traceback
        traceback.print_exc()
        send_event("error", {"message": str(stream_err)})
        return full_response


def _stream_openai_responses_api(api_key, url, wire, model, messages, system_prompt, send_event, agent_params):
    """
    Stream on the OpenAI Responses API with native reasoning_summary_text.delta.
    The input is the non-streaming route's (request_shape.openai_body); the
    reasoning object is the model's profile's (request_shape.openai_reasoning).
    """
    import ssl

    headers = request_shape.openai_headers(api_key)
    body = {**request_shape.openai_body(wire, model, system_prompt, messages),
            "stream": True, "max_output_tokens": 8192}
    reasoning = request_shape.openai_reasoning(model, agent_params)
    if reasoning:
        body["reasoning"] = reasoning

    print(f"🧠 [STREAM-RESPONSES] Starting Responses API stream to {model} (reasoning={reasoning})...")
    
    req_data = json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=req_data, method='POST')
    for key, value in headers.items():
        req.add_header(key, value)
    
    ctx = ssl.create_default_context()
    full_response = ""
    reasoning_chunks = []
    reasoning_open = False
    
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("external_ai_stream")) as response:
            for line in response:
                line = line.decode('utf-8').strip()
                
                if not line or not line.startswith('data: '):
                    continue
                
                json_str = line[6:].strip()
                if not json_str or json_str == '[DONE]':
                    continue
                
                try:
                    event = json.loads(json_str)
                    event_type = (event.get('type') or event.get('event') or '').lower()
                    
                    # Provider-native reasoning summary tokens (reasoning_summary_text.delta)
                    if "reasoning" in event_type and ".delta" in event_type:
                        delta = event.get('delta', '')
                        if isinstance(delta, str) and delta:
                            # Skip metadata tokens
                            if delta.strip().lower() in {'detailed', 'brief', 'short', 'auto'}:
                                continue
                            reasoning_chunks.append(delta)
                            if not reasoning_open:
                                print(f"🧠 [STREAM-GPT5] thought_start")
                                send_event("thought_start", {})
                                reasoning_open = True
                            send_event("thought_delta", {"chunk": delta})
                        continue
                    
                    # Output text tokens (response.output_text.delta)
                    if "output_text.delta" in event_type:
                        delta = event.get('delta', '')
                        if isinstance(delta, str) and delta:
                            # Filter out <thought> tags from visible stream (GPT sometimes emits both)

                            clean_delta = re.sub(r'<thought>.*?</thought>', '', delta, flags=re.DOTALL)
                            clean_delta = re.sub(r'</?thought>', '', clean_delta)
                            if clean_delta:
                                full_response += clean_delta
                                send_event("text_delta", {"chunk": clean_delta})
                        continue
                    
                except json.JSONDecodeError:
                    pass
        
        # Close any open reasoning block
        if reasoning_open:
            print(f"🧠 [STREAM-GPT5] thought_end")
            send_event("thought_end", {})
        
        # Wrap reasoning in <thought> tags for stored response
        if reasoning_chunks:
            reasoning_text = "".join(reasoning_chunks).strip()
            if reasoning_text:
                full_response = f"<thought>{reasoning_text}</thought>\n\n{full_response}"
        
        print(f"✅ [STREAM-GPT5] Complete: {len(full_response)} chars streamed")
        return full_response
        
    except Exception as stream_err:
        print(f"❌ [STREAM-GPT5] Error: {stream_err}")
        import traceback
        traceback.print_exc()
        send_event("error", {"message": str(stream_err)})
        return full_response


def stream_openai_response(api_key, model, messages, system_prompt, send_event,
                           agent_params=None, wire=None, url=None):
    """
    Streams an OpenAI-shaped response and sends events via callback.

    Args:
        api_key: the agent's key ('' / None for a keyless local server: no auth header)
        model: Model name
        messages: List of message dicts in OpenAI format [{"role": "user", "content": "..."}]
        system_prompt: Full system prompt string
        send_event: Callback function(event_type, data_dict) to emit SSE events
        agent_params: the agent's parameters (its reasoning_effort)
        wire: request_shape.openai_wire(provider) -- Responses on the openai
            route, chat completions elsewhere (the non-streaming route's wire)
        url: request_shape.openai_url(wire, provider, base_url); None (a
            non-openai agent with no base_url) is an error event, no request

    Returns:
        full_response: The complete response text
    """
    import ssl

    if not url:
        send_event("error", {"message": f"No endpoint for model '{model}': set the agent's base_url "
                                        "(only the openai provider has a default host)."})
        return ""
    wire = wire or request_shape.openai_wire(None)
    if wire.is_responses:
        return _stream_openai_responses_api(api_key, url, wire, model, messages, system_prompt, send_event, agent_params)

    headers = request_shape.openai_headers(api_key)

    # Prepend system message
    full_messages = [{"role": "system", "content": system_prompt}] + messages
    
    body = {
        "model": model,
        "stream": True,
        "messages": full_messages
    }
    
    print(f"🌊 [STREAM-OPENAI] Starting SSE stream to {model}...")
    
    req_data = json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=req_data, method='POST')
    for key, value in headers.items():
        req.add_header(key, value)
    
    ctx = ssl.create_default_context()
    full_response = ""
    
    # State machine for thought parsing
    parser_state = "text"
    
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("external_ai_stream")) as response:
            for line in response:
                line = line.decode('utf-8').strip()
                
                if not line:
                    continue
                    
                if line == 'data: [DONE]':
                    break
                    
                if line.startswith('data: '):
                    json_str = line[6:]
                    try:
                        data = json.loads(json_str)
                        choices = data.get('choices', [])
                        if choices:
                            delta = choices[0].get('delta', {})
                            content = delta.get('content', '')
                            if content:
                                full_response += content
                                
                                # Parse for <thought> tags
                                remaining = content
                                while remaining:
                                    if parser_state == "text":
                                        thought_start = remaining.find('<thought>')
                                        if thought_start != -1:
                                            if thought_start > 0:
                                                send_event("text", {"chunk": remaining[:thought_start]})
                                            send_event("thought_start", {})
                                            parser_state = "in_thought"
                                            remaining = remaining[thought_start + 9:]
                                        else:
                                            send_event("text", {"chunk": remaining})
                                            remaining = ""
                                    
                                    elif parser_state == "in_thought":
                                        thought_end = remaining.find('</thought>')
                                        if thought_end != -1:
                                            if thought_end > 0:
                                                send_event("thought", {"chunk": remaining[:thought_end]})
                                            send_event("thought_end", {})
                                            parser_state = "text"
                                            remaining = remaining[thought_end + 10:]
                                        else:
                                            send_event("thought", {"chunk": remaining})
                                            remaining = ""
                                            
                    except json.JSONDecodeError:
                        pass
        
        # Close any unclosed thought
        if parser_state == "in_thought":
            send_event("thought_end", {})
        
        print(f"✅ [STREAM-OPENAI] Complete: {len(full_response)} chars streamed")
        return full_response
        
    except Exception as stream_err:
        print(f"❌ [STREAM-OPENAI] Error: {stream_err}")
        import traceback
        traceback.print_exc()
        send_event("error", {"message": str(stream_err)})
        return full_response


def convert_history_to_claude_format(history, current_agent_name=''):
    """
    Convert HyperRelay chat history to Claude message format.
    
    Args:
        history: List of HyperRelay message dicts
        current_agent_name: Display name of the current LLM for cross-model attribution
        
    Returns:
        List of Claude format messages [{"role": "user"|"assistant", "content": "..."}]
    """
    messages = []
    for msg in history[-10:]:  # Last 10 messages for context
        # Resolve sender from both 'sender' (legacy) and 'author' (routes engine) fields
        sender = msg.get('sender', '') or msg.get('author', '') or ''
        content = msg.get('message', '')
        if not content:
            raw_c = msg.get('content', '')
            if isinstance(raw_c, list):
                content = '\n'.join(p.get('text', '') for p in raw_c if isinstance(p, dict) and p.get('type') == 'text')
            elif isinstance(raw_c, str):
                content = raw_c
        role = "user" if sender == 'User' else "assistant"
        # Cross-model identity attribution
        if current_agent_name and sender and sender != 'User' and sender != current_agent_name:
            content = f"[Previous response by {sender}]:\n{content}"
        messages.append({"role": role, "content": content})
    return messages


def convert_history_to_openai_format(history, current_agent_name=''):
    """
    Convert HyperRelay chat history to OpenAI message format.
    
    Args:
        history: List of HyperRelay message dicts
        current_agent_name: Display name of the current LLM for cross-model attribution
        
    Returns:
        List of OpenAI format messages [{"role": "user"|"assistant", "content": "..."}]
    """
    messages = []
    for msg in history[-10:]:  # Last 10 messages for context
        # Resolve sender from both 'sender' (legacy) and 'author' (routes engine) fields
        sender = msg.get('sender', '') or msg.get('author', '') or ''
        content = msg.get('message', '')
        if not content:
            raw_c = msg.get('content', '')
            if isinstance(raw_c, list):
                content = '\n'.join(p.get('text', '') for p in raw_c if isinstance(p, dict) and p.get('type') == 'text')
            elif isinstance(raw_c, str):
                content = raw_c
        role = "user" if sender == 'User' else "assistant"
        # Cross-model identity attribution
        if current_agent_name and sender and sender != 'User' and sender != current_agent_name:
            content = f"[Previous response by {sender}]:\n{content}"
        messages.append({"role": role, "content": content})
    return messages
