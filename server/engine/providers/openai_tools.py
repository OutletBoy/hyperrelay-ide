"""
OpenAI Shared Utilities — Common helpers for Responses + Chat Completions
=========================================================================
Extracted from ``LLMBridge._call_openai_sync()`` in T7.1 Phase 3 Step 4.

Shared by:
- ``openai_provider.py`` (Responses API)
- ``openai_chat.py`` (Chat Completions)

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from server.engine.llm_utils import sanitize_message_content


def build_openai_messages(request: "LLMRequest") -> List[Dict[str, Any]]:
    """Build the base OpenAI message list with sanitization.

    Returns a list starting with the system prompt, followed by
    user/assistant messages with history sanitization applied.
    """
    openai_messages = [{"role": "system", "content": request.system_prompt}]
    messages_list = list(request.messages)
    msg_count = len(messages_list)

    for i, msg in enumerate(messages_list):
        content = msg.content
        # SILENT HISTORY: Strip thought blocks from assistant messages
        if msg.role == "assistant":
            content = sanitize_message_content(content)

        # PRO IDE: Last 8 messages fully preserved, only huge old messages trimmed
        # REMOVED: 500 char limit was destroying handoffs and file reads
        is_recent = i >= (msg_count - 8)
        if not is_recent and len(content) > 50000:
            content = content[:50000] + "... [truncated - 50k limit]"

        if content:  # Only add if content remains after sanitization
            openai_messages.append({"role": msg.role, "content": content})

    return openai_messages


def detect_model_variants(model: str) -> Tuple[bool, bool, bool]:
    """Detect GPT-5 model family variants.

    Returns:
        (is_gpt5_family, is_gpt51, is_gpt52)
    """
    model_lower = model.lower()
    is_gpt5_family = 'gpt-5' in model_lower
    is_gpt51 = 'gpt-5.1' in model_lower or 'gpt-5.1-codex-max' in model_lower
    is_gpt52 = 'gpt-5.2' in model_lower or 'gpt-5.2-pro' in model_lower
    return is_gpt5_family, is_gpt51, is_gpt52


def flatten_tools_for_responses(chat_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Transform Chat Completions tool format to Responses API format.

    Chat Completions: ``{type, function: {name, description, parameters}}``
    Responses API:    ``{type, name, description, parameters, strict}``
    """
    responses_tools = []
    for tool in chat_tools:
        if tool.get("type") == "function" and "function" in tool:
            func = tool["function"]
            responses_tools.append({
                "type": "function",
                "name": func.get("name", ""),
                "description": func.get("description", ""),
                "parameters": func.get("parameters", {}),
                "strict": func.get("strict", True)  # 2025 Spec: strict mode for all tools
            })
    return responses_tools


def build_responses_input_items(
    openai_messages: List[Dict[str, Any]],
    image_attachments: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Convert OpenAI message list to Responses API Items format.

    Returns:
        (system_instruction, input_items)
    """
    system_instruction = ""
    input_items: List[Dict[str, Any]] = []

    image_attachments = image_attachments or []

    # Identify last user message index
    last_user_idx = -1
    for idx in range(len(openai_messages) - 1, -1, -1):
        if openai_messages[idx].get('role') == 'user':
            last_user_idx = idx
            break

    for i, msg in enumerate(openai_messages):
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if not content:
            continue

        # PHASE 4: RECURSIVE LOOP PROTECTION
        # Scrub [!slug] tags from HISTORICAL messages so the new agent doesn't copy them.
        # PHASE 8.4.4 FIX: Skip the LAST message (current prompt) which may contain
        # the roster table with valid [!slug] tags that the agent needs to see.

        # [FIX 8.4.5] Robust index-based confirmation
        is_last_message = (i == len(openai_messages) - 1)
        if content and role != "system" and not is_last_message:
            # Regex preserves [!slug], [!agent], [!name] (example patterns) but strips real slugs
            content = re.sub(r'\[!(?!slug\]|agent\]|name\])([a-z0-9]+)\]', '', content)

        if role == "system":
            # System prompt goes to top-level `instructions` field
            # [FIX 7.7] Concatenate instead of overwrite to preserve Directory + Tool Results
            if system_instruction:
                system_instruction += "\n\n" + content
            else:
                system_instruction = content
        elif role == "user":
            # User messages as input_text items
            # PHASE 2.1: If this is the last user message and has image attachments, add them
            if isinstance(content, list):
                # Defensive: Responses API expects strings here; coerce best-effort
                try:
                    content = "\n".join(
                        [p.get('text', '') for p in content if isinstance(p, dict) and p.get('type') == 'text']
                    ).strip() or str(content)
                except Exception:
                    content = str(content)

            content_parts_msg = [{"type": "input_text", "text": content}]

            # Add image attachments to the last user message only
            if image_attachments and i == last_user_idx:
                for img in image_attachments:
                    if isinstance(img, dict) and img.get('url'):
                        content_parts_msg.append({
                            "type": "input_image",
                            "image_url": img.get('url'),
                            "detail": img.get('detail', 'high')
                        })
                        print(f"👁️ [PHASE 2.1] Vision: Added image input (detail={img.get('detail', 'high')})")
                    elif isinstance(img, str):
                        # Base64 encoded image data
                        content_parts_msg.append({
                            "type": "input_image",
                            "image_url": f"data:image/png;base64,{img}",
                            "detail": "high"
                        })
                        print(f"👁️ [PHASE 2.1] Vision: Added base64 image input")

            input_items.append({
                "type": "message",
                "role": "user",
                "content": content_parts_msg
            })
        else:
            # Assistant messages as message items
            # PHASE 2.1: Strip image data from history for token shredding
            if "[Vision data processed]" not in content and len(content) > 1000:
                # Check if content contains base64 image data and replace it
                content = re.sub(r'data:image/[^;]+;base64,[A-Za-z0-9+/=]+', '[Vision data processed]', content)

            input_items.append({
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": content}]
            })

    return system_instruction, input_items
