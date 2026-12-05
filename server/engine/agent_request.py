"""
Agent Request Models
====================
Data models for the agentic chat endpoint.

Extracted from server.engine.routes in Phase A2 Step 1.
routes.py imports these back with identical names so all call sites
are unaffected.

Public API:
    AgentRequest        -- Structured request dataclass
    SSEEvent            -- Server-Sent Event structure
    parse_agent_request -- Parse raw request dict into AgentRequest
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from uuid import uuid4

from server.engine.heartbeat.stream_context import extract_stream_context


@dataclass
class AgentRequest:
    """Structured request for the agentic endpoint."""
    message: str
    session_id: Optional[str] = None
    chat_file: Optional[str] = None
    agent_id: Optional[str] = None
    active_file: Optional[str] = None
    cursor_line: Optional[int] = None
    include_tree: bool = True
    attachments: list = None
    auto_approve: bool = False
    agent_config: Optional[Dict[str, Any]] = None  # Phase A: Agent config for LLM Bridge
    relay_enabled: bool = True  # PHASE 35.6: Control relay instructions in system prompt
    prompt_version: Optional[str] = None  # Phase 5: Prompt build mode (v1, v1_slim)
    interaction_mode: str = 'code'  # Interaction mode: 'strict_chat', 'chat', 'code', 'semiauto', 'auto'
    stream_context: Optional[Dict[str, Any]] = None
    history_override: Optional[list] = None
    prompt_context_overrides: Optional[Dict[str, Any]] = None
    heartbeat_injected_message: bool = False
    heartbeat_agent_id: Optional[str] = None
    system_prompt_override: Optional[str] = None  # Orchestra: bypass V2 prompt, use this as sole system prompt
    overtime_auto_approve: bool = False           # T3.4: Over Time mode side-panel toggle

    def __post_init__(self):
        if self.attachments is None:
            self.attachments = []

        if not self.session_id:
            self.session_id = str(uuid4())


@dataclass
class SSEEvent:
    """Server-Sent Event structure."""
    event: str
    data: Dict[str, Any]
    id: Optional[str] = None

    def to_sse(self) -> str:
        """Format as SSE string."""
        lines = []
        if self.id:
            lines.append(f"id: {self.id}")
        lines.append(f"event: {self.event}")
        lines.append(f"data: {json.dumps(self.data)}")
        lines.append("")
        lines.append("")
        return "\n".join(lines)


def parse_agent_request(data: Dict[str, Any]) -> AgentRequest:
    """Parse raw request data into AgentRequest.

    Promoted from AgentRouteHandler._parse_request in Phase A2 Step 1.
    AgentRouteHandler._parse_request delegates here.
    """
    active_file_input = data.get("activeFile")
    active_file_path = None
    if active_file_input:
        if isinstance(active_file_input, dict):
            active_file_path = active_file_input.get("path")
        else:
            active_file_path = str(active_file_input)

    # Phase 36: Debug logging for attachment flow
    attachments = data.get("attachments") or data.get("image_attachments", [])
    if attachments:
        print(f"🖼️ [Routes._parse_request] Found {len(attachments)} attachment(s)")
        for i, att in enumerate(attachments):
            print(f"  [{i}] type={att.get('type')}, path={att.get('path')}")
    else:
        print(f"🖼️ [Routes._parse_request] No attachments in request (keys: {list(data.keys())})")

    message = data.get("message", "")
    session_id = data.get("session_id")
    if session_id and (not isinstance(message, str) or not message.strip()):
        message = "Continue."

    raw_history_override = data.get("_heartbeat_history_override")
    history_override = None
    if isinstance(raw_history_override, (list, tuple)):
        history_override = [dict(item) for item in raw_history_override if isinstance(item, dict)]
    raw_prompt_context_overrides = data.get("_prompt_context_overrides")
    prompt_context_overrides = dict(raw_prompt_context_overrides) if isinstance(raw_prompt_context_overrides, dict) else None

    # Autonomous mode guarantee: backend enforces auto_approve based on
    # interaction_mode regardless of what the frontend sends.
    _raw_interaction_mode = data.get("interaction_mode", "code")
    _overtime_auto_approve = bool(data.get("overtime_auto_approve", False))
    _auto_approve = data.get("auto_approve", False)
    if _raw_interaction_mode in ("auto", "heartbeat"):
        _auto_approve = True
    if _raw_interaction_mode == "orchestra" and _overtime_auto_approve:
        _auto_approve = True
    if _raw_interaction_mode == "heartbeat":
        _raw_interaction_mode = "auto"

    return AgentRequest(
        message=message,
        session_id=session_id,
        chat_file=data.get("chat", "default.json"),
        agent_id=data.get("agent_id"),
        active_file=active_file_path,
        cursor_line=data.get("cursorLine"),
        include_tree=data.get("includeTree", True),
        attachments=attachments,  # Phase 36: Already extracted above with debug logging
        auto_approve=_auto_approve,
        agent_config=data.get("_agent_config"),  # Phase A: Agent config from server.py
        relay_enabled=data.get("relayEnabled", True),  # PHASE 35.6: Relay toggle from frontend
        prompt_version=data.get("prompt_version"),  # Phase 5: Prompt build mode from frontend
        interaction_mode=_raw_interaction_mode,  # Interaction mode from frontend
        stream_context=extract_stream_context(data),
        history_override=history_override,
        prompt_context_overrides=prompt_context_overrides,
        heartbeat_injected_message=bool(data.get("_heartbeat_injected_message", False)),
        heartbeat_agent_id=data.get("_heartbeat_agent_id"),
        system_prompt_override=data.get("system_prompt_override"),  # Orchestra supervisor prompt bypass
        overtime_auto_approve=_overtime_auto_approve,               # T3.4: Over Time toggle
    )
