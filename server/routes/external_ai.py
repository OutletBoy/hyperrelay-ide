"""
T7.2 Route Handlers — External AI (Legacy Streaming)

Handles: /api/external_ai, /api/external_ai/stream

Non-streaming handler is in external_ai_nonstream.py.
Streaming helper functions are in external_ai_helpers.py.
"""

import json
import os
import re
import ssl
import uuid
import base64
from datetime import datetime

from server.engine_rebuild import request_shape
from server.routes.shared_state import state
from server.routes.one_engine import refuse
from server.core.chat_io import load_chat_messages, save_chat_messages
from server.routes.handler_utils import send_json_response, send_json_error, read_json_body
from server.routes.external_ai_helpers import (
    stream_gemini_response,
    stream_claude_response,
    stream_openai_response,
    convert_history_to_claude_format,
    convert_history_to_openai_format,
    _clamp_text,
    GEMINI_FILE_TREE_MAX_CHARS,
    GEMINI_ACTIVE_FILE_MAX_CHARS,
    GEMINI_FILE_CONTEXT_MAX_CHARS,
)


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for external AI endpoints.
    Returns True if handled, False to fall through."""
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for external AI endpoints.
    Returns True if handled, False to fall through.

    oneengine-a: both legacy V1 sends are removed -- every send runs on the
    new engine (/api/engine-rebuild/chat). Each answers the plain refusal and
    runs nothing. The handlers below are unreachable and leave with the old
    engine (job C, oneengine-remove).
    """
    route = (path or '').split('?', 1)[0]
    if route in ('/api/external_ai', '/api/external_ai/stream'):
        return refuse(handler, route)
    return False


# ═══════════════════════════════════════════════════════════════════
# /api/external_ai/stream — SSE streaming endpoint
# ═══════════════════════════════════════════════════════════════════

def _post_external_ai_stream(handler):
    """POST /api/external_ai/stream — Real-time token-by-token SSE streaming."""
    stream_key = None
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        # Deprecation guard — the legacy V1 streaming path has been unwired
        # from the HyperRelay UI in the Stable/Rebuild alignment checkpoint.
        # The route file stays on disk as reference material, but any
        # request tagged with a current engine_mode ('stable' or 'rebuild')
        # is a routing mistake and must fail loudly rather than silently
        # accept traffic that belongs on another endpoint. Untagged calls
        # (direct curl, archived clients) still fall through for now.
        _mode_tag = data.get('engine_mode')
        if _mode_tag in ('stable', 'rebuild'):
            import logging
            logging.getLogger(__name__).warning(
                "[DEPRECATED_LEGACY_HIT] /api/external_ai/stream received engine_mode=%s "
                "— legacy route is unwired from the UI; caller should use "
                "/api/agent/v1/chat (Stable) or /api/engine-rebuild/chat (Rebuild).",
                _mode_tag,
            )
            handler.send_response(410)  # Gone
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Deprecation', 'true')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "error": "legacy endpoint unwired",
                "got": _mode_tag,
                "hint": (
                    "Use /api/agent/v1/chat for the Stable engine or "
                    "/api/engine-rebuild/chat for the Rebuild engine. "
                    "Reference material for the old V1 path is archived "
                    "under REFRENCE_ARCHIVE/."
                ),
            }).encode('utf-8'))
            return True

        agent_id = data.get('agent_id')
        message = data.get('message')
        chat_file = data.get('chat', 'default.json')
        include_tree = data.get('includeTree', True)
        active_file = data.get('activeFile')
        attachments = data.get('attachments', [])
        is_tool_continuation = bool(data.get('tool_continuation'))

        if not message:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Missing message"}).encode('utf-8'))
            return True

        # Get agent configuration
        agent_manager = state.get_agent_manager(state.relay_dir)
        agent_manager.reload()

        if agent_id:
            agent = agent_manager.get_agent(agent_id)
        else:
            agent = agent_manager.get_active_agent()

        if not agent or not agent.get('api_key'):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "No valid agent/API key"}).encode('utf-8'))
            return True

        provider_type = agent.get('provider', 'google')
        model = agent.get('model', 'gemini-2.0-flash-exp')
        api_key = agent.get('api_key')
        display_name = agent.get('name', 'AI')

        # Determine provider
        is_gemini = provider_type == 'google' or 'gemini' in model.lower()
        is_claude = provider_type == 'anthropic' or 'claude' in model.lower()
        is_openai = provider_type == 'openai' or 'gpt' in model.lower() or 'o1' in model.lower() or 'o3' in model.lower()

        if not (is_gemini or is_claude or is_openai):
            if any(x in model.lower() for x in ['gemini', 'palm']):
                is_gemini = True
            elif any(x in model.lower() for x in ['claude', 'sonnet', 'haiku', 'opus']):
                is_claude = True
            elif any(x in model.lower() for x in ['gpt', 'davinci', 'turbo']):
                is_openai = True
            else:
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": f"Streaming not supported for provider '{provider_type}' / model '{model}'"}).encode('utf-8'))
                return True

        print(f"🌊 [STREAM] Provider detected: {'Gemini' if is_gemini else 'Claude' if is_claude else 'OpenAI'}")

        # Build chat history for context
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'): chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        # Prevent concurrent streams for the same chat+agent
        stream_key = f"{chat_file}:{agent_id or agent.get('id', 'unknown')}"
        with state.active_stream_lock:
            if stream_key in state.active_streams:
                handler.send_response(429)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "error": "A stream is already in progress for this chat/agent. Please wait for it to finish or press Stop before sending again."
                }).encode('utf-8'))
                return True
            state.active_streams[stream_key] = datetime.now().isoformat()

        # PROMPT 8.2: Skip history for tool continuations
        chat_uuid = None
        if is_tool_continuation:
            history = []
            print(f"🔧 [STREAM] TOOL CONTINUATION MODE - skipping chat history")
        elif os.path.exists(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)
        else:
            history = []

        # ── FULL PROMPT BUILDING (Same as /api/external_ai) ──
        effective_role_id = agent.get('role_id')
        if effective_role_id:
            role = agent_manager.get_role(effective_role_id) or {}
        else:
            _, role = agent_manager.get_active_role()
        role_instruction = agent_manager._get_role_instruction(role)
        role_name = role.get('name', 'Default') if role_instruction else None
        is_raw_role = bool(effective_role_id) and effective_role_id in ('raw_mode', 'none')

        # --- LAYER 1: SESSION MEMORY ---
        memory_section = ""
        if state.memory_available and state.session_memory:
            try:
                memory_context = state.session_memory.get_recent_history()
                if memory_context:
                    memory_section = memory_context + "\n\n"
            except:
                pass

        # --- LAYER 2: IDENTITY + ROLE ---
        intro_rules = [
            f"- You are {display_name}. Always introduce yourself by this name.",
            f"- Your identity is {display_name}, not just a generic model."
        ]
        if role_instruction and role_name and not is_raw_role:
            intro_rules.append(
                f"- When you introduce yourself to the user, also explicitly mention your current role, "
                f"e.g.: \"I'm {display_name}, operating in the '{role_name}' role.\""
            )
        intro_block = "\n".join(intro_rules)

        core_identity = f"""
==================================================
CORE IDENTITY: {display_name}
==================================================
MODEL BASE: {provider_type} / {model}
AGENT ID: {agent.get('id', 'unknown')}
==================================================

CRITICAL IDENTITY RULES:
{intro_block}

"""
        role_assignment = ""
        if role_instruction:
            if role_name and not is_raw_role:
                role_assignment = f"""
YOUR CURRENT ASSIGNMENT: '{role_name}'
{role_instruction}

"""
            else:
                role_assignment = f"\n{role_instruction}\n\n"

        # Team roster
        roster_section = "\n**ACTIVE TEAM ROSTER (Summon via !Name):**\n"
        all_agents = agent_manager.list_agents(redact_keys=True)
        for roster_agent in all_agents:
            if roster_agent.get('id') != agent.get('id'):
                roster_section += f'- "{roster_agent.get("name", "Unknown")}"\n'
        roster_section += "\n"

        identity_and_role_section = core_identity + role_assignment + roster_section

        # --- LAYER 3: SYSTEM KERNEL ---
        PROJECT_ROOT = state.project_root
        system_prompt_file = os.path.join(PROJECT_ROOT, 'USER FILES', 'HYPERRELAY_AI_SYSTEM_PROMPT.txt')
        if not os.path.exists(system_prompt_file):
            system_prompt_file = state.get_asset_path(os.path.join('USER FILES', 'HYPERRELAY_AI_SYSTEM_PROMPT.txt'))

        system_instructions = ""
        if os.path.exists(system_prompt_file):
            try:
                with open(system_prompt_file, 'r', encoding='utf-8') as f:
                    system_instructions = f.read()
            except:
                system_instructions = "You are a helpful AI coding assistant."
        else:
            system_instructions = "You are a helpful AI coding assistant."

        # --- LAYER 4: CONTEXT ---
        context_section = ""
        original_message = message
        if is_tool_continuation:
            pass
        else:
            if include_tree:
                file_tree = state.get_file_tree(PROJECT_ROOT)
                if is_gemini:
                    file_tree = _clamp_text(file_tree, GEMINI_FILE_TREE_MAX_CHARS, "FILE TREE")
                context_section += f"\n\n{file_tree}"

            if active_file and active_file.get('path') and active_file.get('content'):
                active_content = active_file.get('content', '')
                max_active_chars = GEMINI_ACTIVE_FILE_MAX_CHARS if is_gemini else 50000
                if len(active_content) > max_active_chars:
                    active_content = active_content[:max_active_chars] + "\n... [TRUNCATED]"
                context_section += f"\n\n📂 CURRENTLY OPEN FILE ({active_file.get('path')}):\n```\n{active_content}\n```"

            # @ Reference System
            original_message, file_context = state.build_file_context(message)
            if file_context:
                if is_gemini:
                    file_context = _clamp_text(file_context, GEMINI_FILE_CONTEXT_MAX_CHARS, "FILE CONTEXT")
                context_section += f"\n\n--- REFERENCED FILES ---\n{file_context}"

        # --- LAYER 5: RAG ---
        rag_section = ""
        if not is_tool_continuation and state.rag_available and len(original_message) > 10:
            try:
                rag = state.get_rag_engine(PROJECT_ROOT)
                rag_context = rag.get_context_string(original_message, max_chars=4000)
                if rag_context:
                    rag_section = f"\n\n{rag_context}"
            except:
                pass

        # === FINAL ASSEMBLY ===
        final_system_prompt = memory_section + system_instructions + "\n\n" + identity_and_role_section + context_section + rag_section

        # PROMPT 8.2: Tool continuation override
        if is_tool_continuation:
            tool_continuation_override = """

=== TOOL CONTINUATION MODE ===
⚠️ CRITICAL: Tools are DISABLED for this response.
- Do NOT emit <tool>, <read_file>, <read_dir>, <search>, or any tool tags.
- Respond ONLY using the TOOL RESULTS provided in the user message.
- If you need more information, ask in plain text (no tools).
- Present the file contents clearly with appropriate formatting.
=== END TOOL CONTINUATION MODE ===
"""
            final_system_prompt = tool_continuation_override + final_system_prompt

        print(f"🌊 [STREAM] Full prompt built: {len(final_system_prompt)} chars")

        # ── BUILD PROVIDER-SPECIFIC MESSAGE FORMAT ──
        user_msg = original_message
        gemini_contents = None
        claude_messages = None
        openai_messages = None

        if is_gemini:
            gemini_contents = []
            for msg in history[-10:]:
                msg_sender = msg.get('sender', '') or msg.get('author', '') or ''
                role = "user" if msg_sender == 'User' else "model"
                content = msg.get('message', '')
                if not content:
                    raw_c = msg.get('content', '')
                    if isinstance(raw_c, list):
                        content = '\n'.join(p.get('text', '') for p in raw_c if isinstance(p, dict) and p.get('type') == 'text')
                    elif isinstance(raw_c, str):
                        content = raw_c
                if msg_sender and msg_sender != 'User' and msg_sender != display_name:
                    content = f"[Previous response by {msg_sender}]:\n{content}"
                gemini_contents.append({"role": role, "parts": [{"text": content}]})
            gemini_contents.append({"role": "user", "parts": [{"text": user_msg}]})

        elif is_claude:
            claude_messages = convert_history_to_claude_format(history, current_agent_name=display_name)
            claude_messages.append({"role": "user", "content": user_msg})

        elif is_openai:
            openai_messages = convert_history_to_openai_format(history, current_agent_name=display_name)
            openai_messages.append({"role": "user", "content": user_msg})

        # ── IMAGE ATTACHMENTS ──
        if attachments and is_gemini and gemini_contents:
            print(f"🖼️ [STREAM] Processing {len(attachments)} image attachment(s) for Gemini Vision")
            for i in range(len(gemini_contents) - 1, -1, -1):
                if gemini_contents[i]["role"] == "user":
                    for att in attachments:
                        if att.get('type') == 'image':
                            try:
                                data_url = att.get('data', '')
                                if ',' in data_url:
                                    header, encoded = data_url.split(',', 1)
                                    mime_type = header.split(':')[1].split(';')[0] if ':' in header else att.get('mime', 'image/png')
                                else:
                                    encoded = data_url
                                    mime_type = att.get('mime', 'image/png')
                                image_bytes = base64.b64decode(encoded)
                                img_part = {"inline_data": {"mime_type": mime_type, "data": encoded}}
                                gemini_contents[i]["parts"].append(img_part)
                                print(f"✅ [STREAM] Added image: {att.get('filename', 'unknown')} ({mime_type}, {len(image_bytes)} bytes)")
                            except Exception as img_err:
                                print(f"❌ [STREAM] Failed to process image: {img_err}")
                    break

        # ── BUILD GENERATION CONFIG ──
        agent_params = agent.get('parameters', {})
        temp = float(agent_params.get('temperature', 1.0))
        max_tokens = int(agent_params.get('max_tokens', 65536))

        gen_config = {"temperature": temp, "maxOutputTokens": max_tokens}

        # level or budget: the resolved profile's, the same function as the non-streaming route (reasonday-d2)
        thinking_config = request_shape.gemini_thinking_config(model, agent_params) if is_gemini else None
        if thinking_config:
            gen_config['thinking_config'] = thinking_config
            print(f"🧠 [STREAM] Thinking mode ENABLED")

        # ── SET SSE HEADERS ──
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream')
        handler.send_header('Cache-Control', 'no-cache')
        handler.send_header('Connection', 'keep-alive')
        handler.send_header('Deprecation', 'true')  # Slice 0: V1 path per CLAUDE.md SS10
        handler.end_headers()

        # Helper to send typed SSE events
        def send_event(event_type, data_dict):
            event_str = f"event: {event_type}\ndata: {json.dumps(data_dict)}\n\n"
            handler.wfile.write(event_str.encode('utf-8'))
            handler.wfile.flush()

        # ── PROVIDER ROUTER ──
        full_response = ""

        try:
            if is_gemini:
                print(f"🌊 [STREAM] Routing to Gemini handler...")
                full_response = stream_gemini_response(
                    api_key=api_key, model=model, gemini_contents=gemini_contents,
                    gen_config=gen_config, system_prompt=final_system_prompt, send_event=send_event
                )
                state.record_outbound_request(provider_type, model, '/api/external_ai/stream', chat_file=chat_file, agent_id=agent_id or agent.get('id', 'unknown'), ok=True, status_code=200)

            elif is_claude:
                print(f"🌊 [STREAM] Routing to Claude handler...")
                full_response = stream_claude_response(
                    api_key=api_key, model=model, messages=claude_messages,
                    system_prompt=final_system_prompt, send_event=send_event
                )
                state.record_outbound_request(provider_type, model, '/api/external_ai/stream', chat_file=chat_file, agent_id=agent_id or agent.get('id', 'unknown'), ok=True, status_code=200)

            elif is_openai:
                print(f"🌊 [STREAM] Routing to OpenAI handler...")
                # the wire and the host: the route's (the non-streaming route's rule), never the name
                wire = request_shape.openai_wire(provider_type)
                full_response = stream_openai_response(
                    api_key=api_key, model=model, messages=openai_messages,
                    system_prompt=final_system_prompt, send_event=send_event, agent_params=agent_params,
                    wire=wire, url=request_shape.openai_url(wire, provider_type, agent.get('base_url')))
                state.record_outbound_request(provider_type, model, '/api/external_ai/stream', chat_file=chat_file, agent_id=agent_id or agent.get('id', 'unknown'), ok=True, status_code=200)

            # Silent continuation fix
            if not full_response.strip() and is_tool_continuation:
                full_response = "Acknowledged. The file content has been processed."
                print(f"[STREAM] Injected fallback for empty tool continuation response")

            # Send completion event
            send_event("done", {"full_response": full_response})

            # Skip saving tool continuation responses
            if is_tool_continuation:
                print(f"🔧 [STREAM] TOOL CONTINUATION - skipping history save")
            else:
                timestamp = datetime.now().isoformat()
                ai_message = {
                    "id": f"msg_{uuid.uuid4().hex[:12]}",
                    "sender": display_name,
                    "message": full_response,
                    "timestamp": timestamp,
                    "target": agent_id or agent.get('id', 'unknown')
                }
                history.append(ai_message)

                save_chat_messages(chat_path, chat_uuid, history)

        except Exception as stream_err:
            print(f"❌ [STREAM] Error: {stream_err}")
            import traceback
            traceback.print_exc()
            state.record_outbound_request(provider_type, model, '/api/external_ai/stream', chat_file=chat_file, agent_id=agent_id or agent.get('id', 'unknown'), ok=False, status_code=500)
            send_event("error", {"message": str(stream_err)})
            send_event("done", {"full_response": full_response})

    except Exception as e:
        print(f"❌ [STREAM] Setup error: {e}")
        import traceback
        traceback.print_exc()
        try:
            handler.send_response(500)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        except:
            pass

    finally:
        if stream_key:
            with state.active_stream_lock:
                state.active_streams.pop(stream_key, None)

    return True
