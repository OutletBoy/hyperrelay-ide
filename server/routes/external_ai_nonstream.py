"""
T7.2 Route Handlers — External AI Non-Streaming Endpoint

Handles: /api/external_ai (non-streaming, synchronous AI call with tool interception)

// ANTI-MONOLITH: EXEMPT — Single complex request handler with prompt construction,
// multi-provider API dispatch, tool interception loop, and relay handoff logic.
// Decomposition would scatter a tightly coupled request pipeline across files.
// LA-RATIFIED 2026-06-12 at 1088 lines (CQ M2, S1a.2c review; original annotation
// e4bf783 2026-03-07): exemption holds while the pipeline stays cohesive. If the
// file approaches ~1200 lines, provider-by-provider dispatch is the decomposition axis.
"""

import json
import os
import re
import ssl
import uuid
import hashlib
import asyncio
import base64

from server.engine_rebuild.timeout_config import resolve_timeout
import urllib.request
import urllib.error
from datetime import datetime

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.engine_rebuild import request_shape
from server.routes.shared_state import state
from server.routes.external_ai_helpers import (
    extract_gemini_response,
    apply_gemini_prompt_budget,
    _clamp_text,
    GEMINI_FILE_TREE_MAX_CHARS,
    GEMINI_ACTIVE_FILE_MAX_CHARS,
    GEMINI_FILE_CONTEXT_MAX_CHARS,
)


def handle_external_ai_nonstream(handler):
    """POST /api/external_ai — Non-streaming AI call with tool interception."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)

    try:
        data = json.loads(post_data.decode('utf-8'))

        # Phase 7: Accept agent_id and role_id (optional, falls back to active)
        agent_id = data.get('agent_id')
        role_id = data.get('role_id')
        provider_key = data.get('provider')  # Legacy compatibility
        message = data.get('message')
        chat_file = data.get('chat', 'default.json')
        active_file = data.get('activeFile')
        include_tree = data.get('includeTree', True)
        attachments = data.get('attachments', [])  # Phase 35: Get image attachments

        if not message:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Missing message"}).encode('utf-8'))
            return True

        # Aliases for shared state
        RELAY_DIR = state.relay_dir
        CHATS_DIR = state.chats_dir
        PROJECT_ROOT = state.project_root
        MEMORY_AVAILABLE = state.memory_available
        RAG_AVAILABLE = state.rag_available
        session_memory = state.session_memory

        # Load config for tools and other settings
        config_path = os.path.join(RELAY_DIR, 'config.json')
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            config = json.load(f)

        # Phase 7: Get agent from AgentManager
        agent_manager = state.get_agent_manager(RELAY_DIR)

        # Phase 11.1: Reload FIRST to get fresh role_id from disk
        agent_manager.reload()

        # Determine which agent to use
        if agent_id:
            agent = agent_manager.get_agent(agent_id)
        elif provider_key:
            agent = agent_manager.get_agent(provider_key)
        else:
            agent = agent_manager.get_active_agent()

        if not agent or not agent.get('api_key'):
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "No agent configured or missing API key"}).encode('utf-8'))
            return True

        # Get role instruction (Phase 11: Use file-based prompts)
        effective_role_id = role_id or agent.get('role_id')
        print(f"[DEBUG] role_id from request: {role_id}")
        print(f"[DEBUG] agent.get('role_id'): {agent.get('role_id')}")
        print(f"[DEBUG] effective_role_id: {effective_role_id}")

        if effective_role_id:
            role = agent_manager.get_role(effective_role_id) or {}
            print(f"🎭 [Role] Using agent's configured role: {effective_role_id}")
            print(f"[DEBUG] role dict: {role}")
        else:
            _, role = agent_manager.get_active_role()
            print(f"🎭 [Role] Using global active role (no agent-specific role set)")
        role_instruction = agent_manager._get_role_instruction(role)
        print(f"[DEBUG] role_instruction length: {len(role_instruction)} chars")
        print(f"[DEBUG] role_instruction preview: {role_instruction[:200] if role_instruction else 'EMPTY'}")

        # Get chat history for context
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'): chat_file += '.json'
        chat_path = os.path.join(CHATS_DIR, chat_file)

        chat_uuid, history = load_chat_messages(chat_path)

        # ================================================================
        # SYSTEM PROMPT CONSTRUCTION (Order of Operations) - Phase 7
        # ================================================================
        display_name = agent.get('name', agent.get('id', 'AI'))
        provider_type = agent.get('provider', 'openai')
        model = agent.get('model', '')

        is_gemini_provider = provider_type == 'google' or 'gemini' in model.lower()

        # --- LAYER 1: DYNAMIC SESSION MEMORY ---
        memory_section = ""
        if MEMORY_AVAILABLE and session_memory:
            try:
                memory_context = session_memory.get_recent_history()
                if memory_context:
                    memory_section = memory_context + "\n\n"
                    print(f"📝 [Memory] Layer 1: Session history ({len(session_memory)} events, {len(memory_context)} chars)")
                else:
                    print(f"📝 [Memory] Layer 1: No session history yet (0 events)")
            except Exception as e:
                print(f"⚠️ [Memory] Session history failed: {e}")

        # --- LAYER 2: IDENTITY + ROLE ---
        identity_and_role_section = ""

        core_identity = f"""
==================================================
CORE IDENTITY: {display_name}
==================================================
MODEL BASE: {provider_type} / {model}
AGENT ID: {agent.get('id', 'unknown')}
TEAM STATUS: Active Member
==================================================

CRITICAL IDENTITY RULES:
- You are {display_name}. Always introduce yourself by this name.
- If you see other agent names in chat history or config files, IGNORE them.
- You were explicitly selected by the user. The server routed this request TO YOU.
- Your identity is {display_name}, not just a generic model or API endpoint.
- When introducing yourself, state: "I am {display_name}" followed by your role assignment.

"""

        role_assignment = ""
        if role_instruction:
            role_name = agent_manager.get_role(agent.get('role_id', 'default')).get('name', 'Default')
            role_assignment = f"""
YOUR CURRENT ASSIGNMENT:
You have been assigned the role: '{role_name}'.
Adhere to the following doctrine while retaining your identity as {display_name}:

{role_instruction}

"""
            print(f"🎭 [Identity] Layer 2a: Core identity as '{display_name}'")
            print(f"🎭 [Role] Layer 2b: Role assignment '{role_name}' ({len(role_instruction)} chars)")
        else:
            print(f"🎭 [Identity] Layer 2: Core identity as '{display_name}' (no role assigned)")

        # PART 3: TEAM ROSTER
        roster_section = """
═══════════════════════════════════════════════════════════════
YOUR TEAM - YOU CAN HAND OFF TO THESE AGENTS!
═══════════════════════════════════════════════════════════════

**TO HAND OFF:** Just write `!AgentName` at the END of your response.
This IS the handoff feature - no external tools needed!

**EXAMPLE:** If user says "talk to Gemini", respond with:
"Sure! Let me get Gemini for you.

!Gemini 3 Pro"

**YOUR AVAILABLE TEAMMATES:**
"""
        all_agents = agent_manager.list_agents(redact_keys=True)
        for roster_agent in all_agents:
            roster_agent_name = roster_agent.get('name', 'Unknown')
            roster_agent_role_id = roster_agent.get('role_id', 'default')
            roster_role = agent_manager.get_role(roster_agent_role_id) or {}
            roster_role_name = roster_role.get('name', 'Default')

            if roster_agent.get('id') != agent.get('id'):
                roster_section += f'- !{roster_agent_name} (Role: {roster_role_name})\n'

        roster_section += """
**HANDOFF RULES:**
- Place the !AgentName tag at the VERY END of your response
- Only ONE handoff per message (first one triggers)
- The handoff continues the conversation with that agent

"""
        print(f"👥 [Roster] Layer 2c: Team roster ({len(all_agents)-1} other agents)")

        identity_and_role_section = core_identity + role_assignment + roster_section

        # --- LAYER 3: STATIC SYSTEM PROMPT ---
        system_prompt_file = os.path.join(PROJECT_ROOT, 'USER FILES', 'HYPERRELAY_AI_SYSTEM_PROMPT.txt')
        if not os.path.exists(system_prompt_file):
            system_prompt_file = state.get_asset_path(os.path.join('USER FILES', 'HYPERRELAY_AI_SYSTEM_PROMPT.txt'))
        if os.path.exists(system_prompt_file):
            try:
                with open(system_prompt_file, 'r', encoding='utf-8') as f:
                    system_instructions = f.read()
                print(f"📜 [System] Layer 3: Loaded kernel from .txt file ({len(system_instructions)} chars)")
            except Exception as e:
                print(f"⚠️ [System] Failed to read .txt file: {e}")
                system_instructions = config.get('external_ai', {}).get('system_prompt', 'You are a helpful AI assistant.')
        else:
            system_instructions = config.get('external_ai', {}).get('system_prompt', 'You are a helpful AI assistant.')
            print(f"⚠️ [System] Layer 3: .txt file not found, using config.json fallback")

        # --- LAYER 4: FILE TREE / OPEN FILE CONTEXT ---
        context_section = ""
        if include_tree:
            file_tree = state.get_file_tree(PROJECT_ROOT)
            if is_gemini_provider:
                file_tree = _clamp_text(file_tree, GEMINI_FILE_TREE_MAX_CHARS, "FILE TREE")
            context_section += f"\n\n{file_tree}"
            print(f"🗺️ [Context] Layer 4a: File tree ({len(file_tree)} chars)")

        if active_file and active_file.get('path') and active_file.get('content'):
            active_path = active_file.get('path')
            active_content = active_file.get('content')
            max_active_chars = GEMINI_ACTIVE_FILE_MAX_CHARS if is_gemini_provider else 100000
            if len(active_content) > max_active_chars:
                active_content = active_content[:max_active_chars] + "\n... [TRUNCATED - file too large]"
            context_section += f"\n\n📂 CURRENTLY OPEN FILE ({active_path}):\n```\n{active_content}\n```"
            print(f"📄 [Context] Layer 4b: Active file ({len(active_content)} chars)")

        # @ Reference System
        original_message, file_context = state.build_file_context(message)
        if file_context:
            if is_gemini_provider:
                file_context = _clamp_text(file_context, GEMINI_FILE_CONTEXT_MAX_CHARS, "FILE CONTEXT")
            context_section += f"\n\n--- REFERENCED FILES ---\nThe user has referenced the following files in their message:\n{file_context}"
            print(f"📁 [Context] Layer 4c: @mentions ({len(file_context)} chars)")

        # --- LAYER 5: RAG RESULTS ---
        rag_section = ""
        if RAG_AVAILABLE and len(original_message) > 10:
            try:
                rag = state.get_rag_engine(PROJECT_ROOT)
                rag_context = rag.get_context_string(original_message, max_chars=6000)
                if rag_context:
                    rag_section = f"\n\n{rag_context}"
                    print(f"🧠 [RAG] Layer 5: Deep context ({len(rag_context)} chars)")
            except Exception as e:
                print(f"⚠️ [RAG] Context injection failed: {e}")

        # === FINAL ASSEMBLY ===
        final_system_prompt = memory_section + system_instructions + "\n\n" + identity_and_role_section + context_section + rag_section
        print(f"✅ [Prompt] Final assembly: {len(final_system_prompt)} total chars")
        print(f"📤 [Chat] Sending to {display_name} ({provider_type}/{model})")
        print(f"   Memory: {len(memory_section)}, Kernel: {len(system_instructions)}, Identity+Role: {len(identity_and_role_section)}, Context: {len(context_section)}, RAG: {len(rag_section)}")

        if memory_section:
            print(f"🔍 [Debug] Memory preview: {memory_section[:500]}...")

        messages = [{"role": "system", "content": final_system_prompt}]

        # Duplicate check
        last_user_message_in_history = None
        if history:
            for msg in reversed(history):
                if msg.get('sender') == 'User':
                    last_user_message_in_history = msg.get('message', '')
                    break

        is_duplicate = (last_user_message_in_history and
                       original_message == last_user_message_in_history)

        if is_duplicate:
            print(f"✅ [Duplicate Check] Message already in history, using history only")
        else:
            print(f"📝 [Duplicate Check] New message not in history yet, will append")

        # Build message context from last 10 in history
        for msg in history[-10:]:
            sender = msg.get('sender', '') or msg.get('author', '') or 'Unknown'
            content = msg.get('message', '')
            if not content:
                raw_c = msg.get('content', '')
                if isinstance(raw_c, list):
                    content = '\n'.join(p.get('text', '') for p in raw_c if isinstance(p, dict) and p.get('type') == 'text')
                elif isinstance(raw_c, str):
                    content = raw_c
            msg_role = "user" if sender == 'User' else "assistant"
            if sender != 'User' and sender != display_name:
                messages.append({"role": msg_role, "content": f"[Previous response by {sender}]:\n{content}"})
            else:
                messages.append({"role": msg_role, "content": content})

        if not is_duplicate:
            messages.append({"role": "user", "content": original_message})
            print(f"📝 [Message] Appended new message to context")

        # ── API CALL BASED ON PROVIDER ──
        api_key = agent.get('api_key')
        base_url = agent.get('base_url', 'https://api.openai.com/v1')
        agent_id = agent.get('id', 'unknown')
        wire = None  # the OpenAI-shaped wire, set when that branch builds the body

        if provider_type == 'anthropic' or 'claude' in agent_id.lower():
            api_url = f"{base_url}/messages"
            headers_dict = {
                'Content-Type': 'application/json',
                'x-api-key': api_key,
                'anthropic-version': '2023-06-01'
            }
            request_body = {
                "model": model,
                "max_tokens": 4096,
                "messages": [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
                "system": final_system_prompt
            }
        elif provider_type == 'google' or 'gemini' in model.lower():
            api_url = f"{base_url}/models/{model}:generateContent"
            headers_dict = {
                'Content-Type': 'application/json',
                'x-goog-api-key': api_key
            }
            gemini_contents = []
            for m in messages:
                if m["role"] == "system":
                    continue
                gemini_role = "user" if m["role"] == "user" else "model"
                gemini_contents.append({
                    "role": gemini_role,
                    "parts": [{"text": m["content"]}]
                })

            gemini_system_prompt, gemini_contents = apply_gemini_prompt_budget(final_system_prompt, gemini_contents)

            # Phase 35: Add image attachments
            if attachments and len(gemini_contents) > 0:
                print(f"🖼️ [Phase 35] Processing {len(attachments)} image attachment(s) for Gemini Vision")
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
                                    img_part = {
                                        "inline_data": {
                                            "mime_type": mime_type,
                                            "data": encoded
                                        }
                                    }
                                    gemini_contents[i]["parts"].append(img_part)
                                    print(f"✅ [Phase 35] Added image to Gemini request: {att.get('filename', 'unknown')} ({mime_type}, {len(image_bytes)} bytes)")
                                except Exception as img_err:
                                    print(f"❌ [Phase 35] Failed to process image attachment: {img_err}")
                        break

            # Phase 36: YouTube Vision
            youtube_regex = r'(https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]+))'
            yt_match = re.search(youtube_regex, original_message)

            if yt_match and len(gemini_contents) > 0:
                video_url = yt_match.group(0)
                print(f"🎥 [Phase 36 - Hyper Vision] Detected YouTube Link: {video_url}")
                for i in range(len(gemini_contents) - 1, -1, -1):
                    if gemini_contents[i]["role"] == "user":
                        video_part = {
                            "file_data": {
                                "mime_type": "video/mp4",
                                "file_uri": video_url
                            }
                        }
                        gemini_contents[i]["parts"].insert(0, video_part)
                        print(f"✅ [Phase 36] Added YouTube video to Gemini request: {video_url}")
                        break

            # Phase 32: Generation config
            agent_params = agent.get('parameters', {})
            temp = float(agent_params.get('temperature', 1.0))
            max_tokens = int(agent_params.get('max_tokens', 65536))
            gen_config = {"temperature": temp, "maxOutputTokens": max_tokens}

            # level or budget: the resolved profile's (reasonday-c/d2), shared with the streaming route
            thinking_config = request_shape.gemini_thinking_config(model, agent_params)
            if thinking_config:
                print(f"[Gemini] Thinking enabled: {thinking_config}")
                gen_config['thinking_config'] = thinking_config

            request_body = {
                "contents": gemini_contents,
                "systemInstruction": {
                    "parts": [{"text": gemini_system_prompt}]
                },
                "generationConfig": gen_config
            }
        else:
            # endpoint + token field: the agent's route, never the model's name (reasonday-d2)
            wire = request_shape.openai_wire(provider_type)
            api_url = f"{base_url}{wire.path}"
            headers_dict = {
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {api_key}'
            }
            request_body = request_shape.openai_body(wire, model, final_system_prompt, messages)

        # --- FLIGHT RECORDER ---
        print("\n✈️ [API DISPATCH] Configuration Snapshot:")
        print(f"   ► Provider: {provider_type}")
        print(f"   ► Model:    {model}")

        if provider_type == 'google' or 'gemini' in model.lower():
            if 'agent_params' in locals():
                used_temp = agent_params.get('temperature', 1.0)
                print(f"   ► Temp:     {used_temp}")
                if agent_params.get('thinking_enabled'):
                    print(f"   ► Thinking: ENABLED (include_thoughts=True)")
                    print(f"   Config:   {request_body.get('generationConfig', {}).get('thinking_config')}")
                else:
                    print(f"   ► Thinking: DISABLED")
            else:
                print(f"   ► Temp:     1.0 (default)")
                print(f"   ► Thinking: DISABLED")
        else:
            print(f"   ► Config:   Standard (non-Gemini)")
        print("--------------------------------------------------\n")

        # --- DEEP LOG ---
        if provider_type == 'google' or 'gemini' in model.lower():
            if 'generationConfig' in request_body:
                print("📦 [DEEP LOG] Actual generationConfig in HTTP request:")
                print(json.dumps(request_body['generationConfig'], indent=2))
                print("--------------------------------------------------\n")

        # Make the request
        req_data = json.dumps(request_body).encode('utf-8')
        req = urllib.request.Request(api_url, data=req_data, headers=headers_dict, method='POST')

        ctx = ssl.create_default_context()

        try:
            with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("external_ai_nonstream")) as response:
                try:
                    status_code = getattr(response, 'status', None) or response.getcode()
                except Exception:
                    status_code = None
                result = json.loads(response.read().decode('utf-8'))
                state.record_outbound_request(provider_type, model, '/api/external_ai', chat_file=chat_file, agent_id=agent_id, ok=True, status_code=status_code)
        except urllib.error.HTTPError as e:
            error_body = e.read().decode('utf-8')
            print(f"API Error: {e.code} - {error_body}")
            state.record_outbound_request(provider_type, model, '/api/external_ai', chat_file=chat_file, agent_id=agent_id, ok=False, status_code=e.code)
            handler.send_response(500)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": f"API Error: {error_body}"}).encode('utf-8'))
            return True
        except Exception:
            state.record_outbound_request(provider_type, model, '/api/external_ai', chat_file=chat_file, agent_id=agent_id, ok=False, status_code=None)
            raise

        # Extract response text based on API type
        if provider_type == 'anthropic' or 'claude' in agent_id.lower():
            ai_response = result.get('content', [{}])[0].get('text', 'No response')
        elif provider_type == 'google' or 'gemini' in model.lower():
            candidates = result.get('candidates', [])
            ai_response = extract_gemini_response(candidates)
        else:
            ai_response = request_shape.openai_reply_text(wire, result)

        # ════════════════════════════════════════════════════════
        # TOOL INTERCEPTION (Phase 5 + Phase 8)
        # ════════════════════════════════════════════════════════
        generic_tool_pattern = r'<tool\s+code="(\w+)"([^>]*)>(.*?)</tool>'
        tool_matches = list(re.finditer(generic_tool_pattern, ai_response, re.DOTALL))

        # Phase 42: Fallback for JSON-formatted tool calls
        if not tool_matches:
            try:
                json_starts = [m.start() for m in re.finditer(r'(?:```json\s*)?(\{\s*"tool"\s*:\s*"(\w+)")', ai_response)]
                for start_idx in json_starts:
                    bracket_count = 0
                    in_string = False
                    for i, char in enumerate(ai_response[start_idx:], start=start_idx):
                        if char == '"' and ai_response[i-1] != '\\':
                            in_string = not in_string
                        if not in_string:
                            if char == '{':
                                bracket_count += 1
                            elif char == '}':
                                bracket_count -= 1
                                if bracket_count == 0:
                                    json_str = ai_response[start_idx:i+1]
                                    try:
                                        json_clean = json_str.strip().removeprefix('```json').removeprefix('```').removesuffix('```')
                                        tool_data = json.loads(json_clean)
                                        t_code = tool_data.get('tool')
                                        t_params = tool_data.get('params', {})
                                        pass
                                    except json.JSONDecodeError:
                                        continue
                                    break
            except Exception as e:
                print(f"⚠️ [TOOL] JSON scan error: {e}")

        # Normalize tool_matches
        processed_tools = []

        for m in tool_matches:
            processed_tools.append({
                'code': m.group(1).strip().lower(),
                'attributes': m.group(2).strip(),
                'content': m.group(3).strip(),
                'full_match': m.group(0),
                'is_json': False,
                'params': None
            })

        if not processed_tools:
             json_candidates = re.finditer(r'(?:```json\s*)?(\{\s*"tool"\s*:\s*"(\w+)"[^}]*)', ai_response)
             scanned_indices = set()

             for m_cand in json_candidates:
                start_idx = m_cand.start()
                if start_idx in scanned_indices: continue
                if '```json' in m_cand.group(0): start_idx += m_cand.group(0).find('{')

                bracket_count = 0
                in_string = False
                escape = False

                for i, char in enumerate(ai_response[start_idx:], start=start_idx):
                    if escape:
                        escape = False
                        continue
                    if char == '\\':
                        escape = True
                        continue
                    if char == '"':
                        in_string = not in_string
                    if not in_string:
                        if char == '{':
                            bracket_count += 1
                        elif char == '}':
                            bracket_count -= 1
                            if bracket_count == 0:
                                json_block = ai_response[start_idx:i+1]
                                try:
                                    jdata = json.loads(json_block)
                                    if 'tool' in jdata:
                                        scanned_indices.add(start_idx)
                                        p_code = jdata['tool']
                                        p_params = jdata.get('params', {})
                                        p_content = ""
                                        if 'path' in p_params: p_content = p_params['path']
                                        if 'content' in p_params: p_content = p_params['content']
                                        if 'command' in p_params: p_content = p_params['command']
                                        if 'query' in p_params: p_content = p_params['query']
                                        p_attr = " ".join([f'{k}="{v}"' for k,v in p_params.items() if isinstance(v, (str, int, float))])

                                        processed_tools.append({
                                            'code': p_code,
                                            'attributes': p_attr,
                                            'content': p_content,
                                            'full_match': json_block,
                                            'is_json': True,
                                            'params': p_params
                                        })
                                except:
                                    pass
                                break

        tool_output = None
        clean_response = ai_response

        if processed_tools and not data.get('_tool_executed'):
            tools_config = config.get('tools', {})

            for tool_item in processed_tools:
                tool_code = tool_item['code']
                tool_attributes = tool_item['attributes']
                tool_content = tool_item['content']
                tool_full_match = tool_item['full_match']
                tool_is_json = tool_item['is_json']
                tool_json_params = tool_item['params']

                print(f"🔧 [TOOL] Detected: code='{tool_code}', is_json={tool_is_json}, content_len={len(str(tool_content))}")

                # ---- TOOL: search ----
                if tool_code == 'search':
                    print(f"🔍 [TOOL] AI requested web search: '{tool_content}'")
                    if tools_config.get('web_search_enabled', True):
                        search_engine = state.get_search_engine()
                        search_results = search_engine.perform_search(tool_content)
                        print(f"🌐 [TOOL] Search results ({len(search_results)} chars)")
                        clean_response = clean_response.replace(tool_full_match, '[Searching web...]')
                        tool_output = (tool_output or '') + f"\n\n[Web Search Results for '{tool_content}']:\n{search_results}"
                    else:
                        print(f"⚠️ [TOOL] Web search disabled in settings")
                        clean_response = clean_response.replace(tool_full_match, '[Web search is disabled]')

                # ---- TOOL: music ----
                elif tool_code == 'music':
                    print(f"🎵 [TOOL] AI requested music generation: '{tool_content}'")
                    bpm_match = re.search(r'bpm="(\d+)"', tool_attributes)
                    duration_match = re.search(r'duration="(\d+)"', tool_attributes)
                    bpm = int(bpm_match.group(1)) if bpm_match else 120
                    duration = int(duration_match.group(1)) if duration_match else 10

                    def do_music_generation():
                        from server.music_engine import get_music_engine
                        print(f"  🎼 Parameters: {bpm} BPM, {duration}s")
                        print(f"  📝 Prompt: {tool_content}")
                        hash_input = f"{tool_content}{datetime.now().isoformat()}".encode('utf-8')
                        file_hash = hashlib.md5(hash_input).hexdigest()[:8]
                        filename = f"music_{file_hash}.wav"
                        output_path = os.path.join(state.attachments_dir, filename)
                        music_engine = get_music_engine()
                        music_engine.generate_track(prompt=tool_content, output_path=output_path, bpm=bpm, duration=duration)
                        return filename

                    from server.music_engine import is_music_available, initialize_music_engine
                    if is_music_available():
                        try:
                            filename = do_music_generation()
                            relative_path = f"relay/attachments/{filename}"
                            widget_tag = f'[WIDGET:MUSIC src="{relative_path}" bpm="{bpm}" prompt="{tool_content}"]'
                            print(f"✅ [TOOL] Music generated: {filename}")
                            clean_response = clean_response.replace(tool_full_match, widget_tag)
                        except Exception as music_err:
                            print(f"❌ [TOOL] Music generation failed: {music_err}")
                            import traceback
                            traceback.print_exc()
                            clean_response = clean_response.replace(tool_full_match, f"[Music generation failed: {str(music_err)}]")
                    else:
                        print(f"⚠️ [TOOL] Music engine not available, attempting initialization...")
                        try:
                            google_api_key = None
                            all_roster_agents = agent_manager._roster.get('agents', [])
                            for ra in all_roster_agents:
                                if ra.get('provider') == 'google' and ra.get('api_key'):
                                    google_api_key = ra.get('api_key')
                                    print(f"🔑 [TOOL] Using Google API key from agent: {ra.get('name', ra.get('id'))}")
                                    break
                            if google_api_key and initialize_music_engine(google_api_key):
                                filename = do_music_generation()
                                relative_path = f"relay/attachments/{filename}"
                                widget_tag = f'[WIDGET:MUSIC src="{relative_path}" bpm="{bpm}" prompt="{tool_content}"]'
                                print(f"✅ [TOOL] Music generated (after init): {filename}")
                                clean_response = clean_response.replace(tool_full_match, widget_tag)
                            else:
                                clean_response = clean_response.replace(tool_full_match, '[Music generation unavailable - no Google API key found or initialization failed]')
                        except Exception as init_err:
                            print(f"❌ [TOOL] Failed to initialize music engine: {init_err}")
                            import traceback
                            traceback.print_exc()
                            clean_response = clean_response.replace(tool_full_match, f'[Music generation failed: {str(init_err)}]')

                # ---- TOOL: generate_image ----
                elif tool_code == 'generate_image':
                    print(f"🎨 [TOOL] AI requested image generation")
                    try:
                        from server.engine.tools import ToolExecutor, ToolCall
                        params = {}
                        if tool_is_json and tool_json_params:
                            params = tool_json_params.copy()
                        else:
                            path_match = re.search(r'path="([^"]+)"', tool_attributes)
                            aspect_match = re.search(r'aspect="([^"]+)"', tool_attributes)
                            relative_path = path_match.group(1) if path_match else "generated_image.png"
                            aspect_ratio = aspect_match.group(1) if aspect_match else "1:1"
                            params = {"prompt": tool_content.strip(), "path": relative_path, "aspect_ratio": aspect_ratio}

                        from server.engine.staging import get_staging_area as _p29_get_staging
                        from pathlib import Path as _p29_Path
                        _p29_legacy_sid = f"legacy_{agent_id}_{chat_file or 'default.json'}"
                        _p29_legacy_staging = _p29_get_staging(_p29_legacy_sid, _p29_Path(PROJECT_ROOT), checkpoint_manager=state.get_checkpoint_manager(state.get_active_project_root()))
                        executor = ToolExecutor(
                            project_root=PROJECT_ROOT, chat_file=chat_file or "default.json",
                            checkpoint_manager=state.get_checkpoint_manager(state.get_active_project_root()),
                            session_memory=None, strict_mode=False, staging_area=_p29_legacy_staging,
                        )
                        tool_call_obj = ToolCall(tool='generate_image', params=params)
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        exec_result = loop.run_until_complete(executor.execute(tool_call_obj, message_id=agent_id))
                        loop.close()

                        if exec_result.success:
                            saved_path = None
                            if getattr(exec_result, 'artifacts', None) and len(exec_result.artifacts) > 0:
                                try:
                                    saved_path = os.path.relpath(exec_result.artifacts[0], PROJECT_ROOT)
                                except Exception:
                                    saved_path = params.get('path')
                            else:
                                saved_path = params.get('path')
                            prompt = params.get('prompt', '')
                            widget_tag = f'[WIDGET:IMAGE path="{saved_path}" prompt="{prompt[:100]}"]'
                            print(f"✅ [TOOL] Image generated: {saved_path}")
                            clean_response = clean_response.replace(tool_full_match, widget_tag)
                            tool_output = (tool_output or '') + f"\n\n[System: Image successfully created at '{saved_path}'. You can now use this path in your code.]"
                        else:
                            err = exec_result.error or "Unknown error"
                            print(f"❌ [TOOL] Image generation failed: {err}")
                            clean_response = clean_response.replace(tool_full_match, f'[Image generation failed: {err}]')
                    except Exception as img_err:
                        print(f"❌ [TOOL] Image generation exception: {img_err}")
                        import traceback
                        traceback.print_exc()
                        clean_response = clean_response.replace(tool_full_match, f'[Image generation failed: {str(img_err)}]')

                # ---- TOOL: read_file ----
                elif tool_code == 'read_file':
                    filepath = tool_content.strip()
                    print(f"📖 [TOOL] AI requested file read: '{filepath}'")
                    line_start = None
                    line_end = None
                    if ':' in filepath:
                        parts = filepath.split(':')
                        filepath = parts[0]
                        if len(parts) == 2 and '-' in parts[1]:
                            range_parts = parts[1].split('-')
                            try:
                                line_start = int(range_parts[0])
                                line_end = int(range_parts[1])
                                print(f"📍 [TOOL] Line range requested: {line_start}-{line_end}")
                            except ValueError:
                                print(f"⚠️ [TOOL] Invalid line range format: {parts[1]}")
                    if not os.path.isabs(filepath):
                        full_path = os.path.join(PROJECT_ROOT, filepath)
                    else:
                        full_path = filepath
                    if state.is_safe_path(PROJECT_ROOT, full_path):
                        if os.path.exists(full_path) and os.path.isfile(full_path):
                            try:
                                with open(full_path, 'r', encoding='utf-8-sig', errors='replace') as f:
                                    if line_start is not None and line_end is not None:
                                        all_lines = f.readlines()
                                        start_idx = max(0, line_start - 1)
                                        end_idx = min(len(all_lines), line_end)
                                        selected_lines = all_lines[start_idx:end_idx]
                                        file_content = ''.join(selected_lines)
                                        print(f"✅ [TOOL] Read lines {line_start}-{line_end}: {len(file_content)} chars")
                                    else:
                                        file_content = f.read()
                                MAX_READ_LIMIT = 800000
                                if len(file_content) > MAX_READ_LIMIT:
                                    file_content = file_content[:MAX_READ_LIMIT] + f"\n\n[...truncated at {MAX_READ_LIMIT} chars. Use line ranges like 'file.txt:1-100' to read specific sections...]"
                                    print(f"⚠️ [TOOL] File truncated at {MAX_READ_LIMIT} chars")
                                print(f"✅ [TOOL] Read file: {filepath} ({len(file_content)} chars)")
                                range_info = f" (lines {line_start}-{line_end})" if line_start else ""
                                clean_response = clean_response.replace(tool_full_match, f'[Reading {os.path.basename(filepath)}{range_info}...]')
                                tool_output = (tool_output or '') + f"\n\n[System: Content of '{filepath}'{range_info}]\n```\n{file_content}\n```\n\n[SYSTEM INSTRUCTION: You have read the file. NOW YOU MUST EDIT OR ANALYZE. DO NOT READ AGAIN. PROCEED TO NEXT STEP.]"
                            except Exception as read_err:
                                print(f"❌ [TOOL] Failed to read file: {read_err}")
                                clean_response = clean_response.replace(tool_full_match, f'[Error reading file: {read_err}]')
                        else:
                            print(f"⚠️ [TOOL] File not found: {filepath}")
                            clean_response = clean_response.replace(tool_full_match, f'[Error: File not found: {filepath}]')
                    else:
                        print(f"🚫 [TOOL] Security: Path outside project: {filepath}")

                # ---- TOOL: Delegate to ToolExecutor ----
                elif tool_code in ['patch', 'patch_file', 'write_file', 'create_file', 'append_file', 'run_terminal', 'shell', 'exec', 'delete_file', 'delete', 'read_dir', 'codebase_search']:
                    print(f"🛠️ [TOOL] Delegating '{tool_code}' to ToolExecutor...")
                    params = {}
                    if tool_is_json and tool_json_params:
                        params = tool_json_params.copy()
                        print(f"   🧩 Using JSON params: {list(params.keys())}")
                    else:
                        attr_pattern = r'(\w+)="([^"]*)"'
                        for attr_match in re.finditer(attr_pattern, tool_attributes):
                            params[attr_match.group(1)] = attr_match.group(2)
                        if tool_code in ['patch', 'patch_file']:
                            search_match = re.search(r'<search>(.*?)</search>', tool_content, re.DOTALL)
                            replace_match = re.search(r'<replace>(.*?)</replace>', tool_content, re.DOTALL)
                            if search_match and replace_match:
                                params['search'] = search_match.group(1)
                                params['replace'] = replace_match.group(1)
                            else:
                                print(f"⚠️ [TOOL] Invalid patch format - missing <search>/<replace>")
                                clean_response = clean_response.replace(tool_full_match, f'[Error: Invalid patch format. Use <search> and <replace> tags inside content.]')
                                continue
                            if 'path' not in params and 'file' not in params:
                                pass
                        elif tool_code in ['write_file', 'create_file', 'append_file']:
                            params['content'] = tool_content
                        elif tool_code in ['run_terminal', 'shell', 'exec']:
                            params['command'] = tool_content
                        elif tool_code in ['read_dir']:
                            if not params.get('path'):
                                params['path'] = tool_content.strip()
                        elif tool_code in ['delete_file', 'delete']:
                            if not params.get('path'):
                                params['path'] = tool_content.strip()
                        elif tool_code in ['codebase_search']:
                            params['query'] = tool_content.strip()

                    try:
                        from server.engine.tools import ToolExecutor, ToolCall
                        from server.engine.staging import get_staging_area as _p29_get_staging2
                        from pathlib import Path as _p29_Path2
                        _p29_legacy_sid2 = f"legacy_{agent_id}_{chat_file or 'default.json'}"
                        _p29_legacy_staging2 = _p29_get_staging2(_p29_legacy_sid2, _p29_Path2(PROJECT_ROOT), checkpoint_manager=state.get_checkpoint_manager(state.get_active_project_root()))
                        executor = ToolExecutor(
                            project_root=PROJECT_ROOT, chat_file=chat_file or "default.json",
                            checkpoint_manager=state.get_checkpoint_manager(state.get_active_project_root()),
                            session_memory=None, strict_mode=False, staging_area=_p29_legacy_staging2,
                        )
                        tool_call_obj = ToolCall(tool=tool_code, params=params)
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        exec_result = loop.run_until_complete(executor.execute(tool_call_obj, message_id=agent_id))
                        loop.close()

                        if exec_result.success:
                            print(f"✅ [TOOL] {tool_code} success")
                            clean_response = clean_response.replace(tool_full_match, f'[{tool_code} completed successfully]')
                            if tool_code in ['read_dir', 'read_file', 'read']:
                                nudge_msg = "\n\n[SYSTEM INSTRUCTION: You have read the content. NOW YOU MUST ANALYZE OR EDIT. DO NOT READ AGAIN. PROCEED TO NEXT STEP.]"
                                tool_output = (tool_output or '') + f"\n\n[System: {tool_code} Result]\n{nudge_msg}\n{exec_result.output}{nudge_msg}"
                            else:
                                tool_output = (tool_output or '') + f"\n\n[System: {tool_code} Result]\n{exec_result.output}"
                        else:
                            print(f"❌ [TOOL] {tool_code} failed: {exec_result.error}")
                            clean_response = clean_response.replace(tool_full_match, f'[Error: {exec_result.error}]')
                            tool_output = (tool_output or '') + f"\n\n[System: {tool_code} Failed ({exec_result.error})]"
                            if tool_code in ['patch', 'patch_file']:
                                tool_output += "\n\n[SYSTEM INSTRUCTION: The patch failed. DO NOT APOLOGIZE. RETRY IMMEDIATELY using a larger search block or check for recent file changes. You MUST fix this.]"
                            elif tool_code in ['read_file', 'read']:
                                tool_output += "\n\n[SYSTEM INSTRUCTION: Read failed. Check the file path. Do not blindly retry the same path. List directory if unsure.]"
                    except Exception as exec_err:
                        print(f"❌ [TOOL] Executor crash: {exec_err}")
                        import traceback
                        traceback.print_exc()
                        clean_response = clean_response.replace(tool_full_match, f'[System Error: {exec_err}]')

                    clean_response = clean_response.replace(tool_full_match, f'[Executed {tool_code}]')

            # ── RELAY PROTOCOL ENFORCEMENT ──
            slug_match = re.search(r'\[!([a-z0-9]+)\]', clean_response)
            if slug_match:
                memo_updated = False
                for t_item in processed_tools:
                    t_code = t_item.get('code', '').lower()
                    if t_code in ['write_file', 'create_file', 'patch_file', 'append_file']:
                        t_params = t_item.get('params', {})
                        t_path = t_params.get('path') or t_params.get('file') or ""
                        if 'handoff_memo.md' in t_path.lower() or 'instruction_memo.md' in t_path.lower():
                            memo_updated = True
                            break
                if not memo_updated:
                    print(f"🚫 [RELAY GUARD] Blocked handoff to '[!{slug_match.group(1)}]' (Missing Memo)")
                    masked_slug = f"[! {slug_match.group(1)}]"
                    blocked_msg = f"\n\n[SYSTEM: HANDOFF REJECTED. You must write the 'relay/handoff_memo.md' file with instructions in this same turn before handing off. The {masked_slug} tag has been suppressed.]"
                    clean_response = clean_response.replace(slug_match.group(0), blocked_msg)

            # ── RE-CALL AI WITH TOOL RESULTS ──
            if tool_output:
                messages.append({"role": "assistant", "content": clean_response})
                messages.append({"role": "user", "content": f"SYSTEM_TOOL_OUTPUT:{tool_output}"})

                req_data_inner = json.dumps(request_body if provider_type != 'google' else {
                    **request_body,
                    "contents": request_body.get('contents', []) + [
                        {"role": "model", "parts": [{"text": clean_response}]},
                        {"role": "user", "parts": [{"text": f"SYSTEM_TOOL_OUTPUT:{tool_output}"}]}
                    ]
                }).encode('utf-8')

                if provider_type != 'google' and provider_type != 'anthropic':
                    if wire is not None:  # rebuilt: a Responses body takes the turns in `input`
                        request_body = request_shape.openai_body(wire, model, final_system_prompt, messages)
                    else:
                        request_body['messages'] = messages
                    req_data_inner = json.dumps(request_body).encode('utf-8')
                elif provider_type == 'anthropic':
                    anthropic_messages = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
                    request_body['messages'] = anthropic_messages
                    req_data_inner = json.dumps(request_body).encode('utf-8')

                req_inner = urllib.request.Request(api_url, data=req_data_inner, headers=headers_dict, method='POST')

                try:
                    print(f"🔄 [TOOL] Re-calling AI with tool results...")
                    with urllib.request.urlopen(req_inner, context=ctx, timeout=resolve_timeout("external_ai_nonstream")) as response_inner:
                        result_inner = json.loads(response_inner.read().decode('utf-8'))

                    if provider_type == 'anthropic':
                        ai_response = result_inner.get('content', [{}])[0].get('text', 'No response')
                    elif provider_type == 'google' or 'gemini' in model.lower():
                        candidates = result_inner.get('candidates', [])
                        ai_response = extract_gemini_response(candidates)
                    else:
                        ai_response = request_shape.openai_reply_text(wire or request_shape.openai_wire(None), result_inner)

                    print(f"✅ [TOOL] AI responded with tool-informed answer")
                    print(f"📝 [TOOL] Response preview: {ai_response[:300] if ai_response else 'EMPTY'}")
                    clean_response = ai_response

                    # Process chained read_file in re-call response
                    recall_tool_matches = list(re.finditer(generic_tool_pattern, clean_response, re.DOTALL))
                    for recall_match in recall_tool_matches:
                        recall_tool_code = recall_match.group(1).strip().lower()
                        recall_tool_content = recall_match.group(3).strip()
                        recall_full_match = recall_match.group(0)

                        if recall_tool_code == 'read_file':
                            print(f"📖 [TOOL] Processing chained read_file in re-call response")
                            filepath = recall_tool_content.strip()
                            line_start = None
                            line_end = None
                            if ':' in filepath:
                                parts = filepath.split(':')
                                filepath = parts[0]
                                if len(parts) == 2 and '-' in parts[1]:
                                    range_parts = parts[1].split('-')
                                    try:
                                        line_start = int(range_parts[0])
                                        line_end = int(range_parts[1])
                                    except ValueError:
                                        pass
                            if not os.path.isabs(filepath):
                                full_path = os.path.join(PROJECT_ROOT, filepath)
                            else:
                                full_path = filepath
                            if state.is_safe_path(PROJECT_ROOT, full_path) and os.path.exists(full_path):
                                try:
                                    with open(full_path, 'r', encoding='utf-8-sig', errors='replace') as f:
                                        if line_start and line_end:
                                            all_lines = f.readlines()
                                            selected = all_lines[max(0, line_start-1):min(len(all_lines), line_end)]
                                            file_content = ''.join(selected)
                                        else:
                                            file_content = f.read()
                                    if len(file_content) > 50000:
                                        file_content = file_content[:50000] + "\n...[truncated]"
                                    range_info = f" (lines {line_start}-{line_end})" if line_start else ""
                                    replacement = f"**📄 {os.path.basename(filepath)}{range_info}:**\n```\n{file_content}\n```"
                                    clean_response = clean_response.replace(recall_full_match, replacement)
                                    print(f"✅ [TOOL] Inlined file content for {filepath}")
                                except Exception as read_err:
                                    clean_response = clean_response.replace(recall_full_match, f"[Error reading {filepath}: {read_err}]")
                            else:
                                clean_response = clean_response.replace(recall_full_match, f"[File not found or access denied: {filepath}]")
                        else:
                            print(f"⚠️ [TOOL] Unprocessed tool in re-call: {recall_tool_code}")
                            clean_response = clean_response.replace(recall_full_match, f"[Tool {recall_tool_code} queued - will execute in next message]")

                except Exception as tool_err:
                    print(f"⚠️ [TOOL] Re-call failed: {tool_err}")
                    import traceback
                    traceback.print_exc()
                    ai_response = f"""[Tool Execution]
File was read successfully but AI re-call failed.

Error: {str(tool_err)}

{clean_response}

---
File Content:
{tool_output}"""
                    clean_response = ai_response

        # ── ADD RESPONSE TO HISTORY ──
        timestamp = datetime.now().isoformat()
        ai_message_id = f"msg_{uuid.uuid4().hex[:12]}"
        new_message = {
            "id": ai_message_id,
            "sender": display_name,
            "message": clean_response,
            "timestamp": timestamp,
            "target": agent_id
        }
        # Take the chat lock and RE-READ before appending: the pre-provider read
        # above (which feeds the prompt) is now stale -- a fast-follow turn may have
        # been persisted DURING the multi-second provider call. Re-reading under the
        # lock picks up that concurrent turn so the AI append does not clobber it.
        # The provider call is OUTSIDE this span -- no lock is held across the network.
        with _acquire_chat_lock(chat_path):
            chat_uuid, history = load_chat_messages(chat_path)
            history.append(new_message)
            save_chat_messages(chat_path, chat_uuid, history)

        # ── RELAY TAG DETECTION ──
        from server.agent_utils import extract_relay_tags
        relay_tags = extract_relay_tags(clean_response, roster=agent_manager._roster)
        if relay_tags:
            print(f"🔔 [Relay] Detected tag !{relay_tags[0]} - Frontend will handle trigger after Auto-Pilot")

        # Phase 31: DISABLED - Old automatic relay (now frontend-controlled)
        if False and relay_tags and not data.get('_relay_executed'):
            # This entire block is disabled — frontend controls relay triggering now
            pass

        # Send response
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"status": "success", "response": clean_response}).encode('utf-8'))

    except Exception as e:
        print(f"Error calling external AI: {e}")
        import traceback
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True
