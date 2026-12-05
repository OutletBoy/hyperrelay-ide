"""
LLM Bridge for HyperRelay Agentic Core
======================================
Connects the AgentLoop to actual LLM APIs (Gemini, Claude, OpenAI).
This is the critical bridge that makes the agentic core functional.

Uses Pydantic for strict type validation.
All IO operations are async to avoid blocking the main thread.

Author: HyperRelay Architect
Phase: Integration A (LLM Callback Bridge)

⚠️ ARCHITECTURE NOTE (System Prompts):
--------------------------------------
This file (llm_bridge.py) DOES construct system prompts via `_build_system_prompt()`.
- Provider-specific instructions (e.g., Gemini rules) are defined HERE, not in provider_dialects.py
- The `provider_dialects.py` file defines tool SCHEMAS and instructions text, but those
  instructions are NOT automatically injected - they must be called explicitly.
- When adding provider-specific behavior, check the provider name carefully:
  - Google/Gemini: provider="google", model contains "gemini"
  - OpenAI: provider="openai"  
  - Anthropic: provider="anthropic"
"""

import asyncio
import base64
import concurrent.futures
import builtins
import json
import sys
import time
import uuid
import ssl
from pathlib import Path
import urllib.request
import threading
from datetime import datetime
from enum import Enum
import platform  # Phase 4.8: OS Awareness
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Awaitable, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator
import re
import os
from server.agent_manager import get_agent_manager
from server.engine.provider_dialects import (
    get_tool_instructions_for_provider,
    format_tools_for_provider,
    HYPERRELAY_TOOLS
)
from server.engine.web_search_config import (
    resolve_web_search_capability,
    get_web_search_tool_definition,
    requires_responses_api_for_search,
    is_openai_reasoning_model,
)
from server.engine.web_search_citations import (
    normalize_gemini_grounding,
    normalize_openai_citations,
    citations_to_dict,
)
from server.engine.debug_logger import get_debug_logger
import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, Literal, Tuple


def _print_safe(*args, **kwargs):
    try:
        builtins.print(*args, **kwargs)
    except UnicodeEncodeError:
        file_obj = kwargs.get("file", sys.stdout)
        encoding = getattr(file_obj, "encoding", None) or "utf-8"
        safe_args = [
            str(a).encode(encoding, errors="backslashreplace").decode(encoding)
            for a in args
        ]
        builtins.print(*safe_args, **kwargs)


print = _print_safe


# T7.1 Phase 4: Web search behavior prompt extracted to prompt_builder.py
from server.engine.prompt_builder import _build_web_search_behavior_prompt  # noqa: F401,E402 — re-export


# T7.1 Phase 4: Stream registry extracted to providers/stream_registry.py
from server.engine.providers.stream_registry import (  # noqa: F401 — re-exports
    _XAI_STREAM_LOCK,
    _XAI_ACTIVE_RESPONSES,
    _XAI_PARTIAL_SNAPSHOTS,
    register_active_stream,
    unregister_active_stream,
    abort_active_stream,
    is_stop_requested,
    abort_xai_stream,
    get_xai_partial_snapshot,
    clear_xai_partial_snapshot,
)


# T7.1 Phase 4: Tool choice + HTTP helpers extracted to providers/http_utils.py
from server.engine.providers.http_utils import (  # noqa: F401 — re-exports
    model_supports_tool_choice,
    get_safe_tool_choice,
    _urlopen_with_retry,
)


# ════════════════════════════════════════════════════════════════════════════
# T7.1 Phase 2: Prompt building infrastructure re-exported from prompt_builder.py
# All types, dataclasses, constants, and pure functions now live in prompt_builder.
# These re-exports ensure backward compatibility for all existing imports.
# ════════════════════════════════════════════════════════════════════════════
from server.engine.prompt_builder import (  # noqa: F401 — re-exports
    PromptVersion,
    PromptBuildSelection,
    choose_prompt_build_mode,
    LEGACY_BLOCK_MARKERS,
    REQUIRED_SAFETY_BLOCKS,
    BASE_PROMPT_TARGET_TOKENS,
    TOTAL_USAGE_WARN_PERCENT,
    PromptSectionReport,
    PromptBuildReport,
    PHASE_45_SELF_IMPROVEMENT_BLOCK,
    PromptCompilerInput,
    SYSTEM_PROMPT_V2_TEMPLATE,
    V2_REQUIRED_TAGS,
    _sha256_text,
    _semantic_sha256,
    compile_system_prompt_v2,
    _prompt_build_report_to_dict,
)


# T7.1 Phase 4: General utilities extracted to llm_utils.py
from server.engine.llm_utils import (  # noqa: F401 — re-exports
    _THOUGHT_BLOCK_PATTERN,
    _THINKING_BLOCK_PATTERN,
    LEAKY_PATTERNS,
    _LEAKY_PATTERN_REGEXES,
    _FILE_CONTENT_BLOCK_PATTERN,
    get_line_diff,
    ActionNarrator,
    sanitize_message_content,
)


class LLMProvider(str, Enum):
    """Supported LLM providers."""
    GOOGLE = "google"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    XAI = "xai"
    DEEPSEEK = "deepseek"  # OpenAI-compatible with reasoning_content support
    CLAUDE_CODE = "claude_code"  # T10: Claude Agent SDK — autonomous agent loop


# ════════════════════════════════════════════════════════════════════════════
# PHASE 36: VISION MODEL SUPPORT DETECTION
# ════════════════════════════════════════════════════════════════════════════
# Not all models support vision/image input. This list helps determine which
# models can process images and which cannot.
#
# IMPORTANT: DeepSeek R1/V3 do NOT support vision - they are text-only models.
# ════════════════════════════════════════════════════════════════════════════

# Models that explicitly DO NOT support vision
NON_VISION_MODELS = {
    'deepseek-r1',
    'deepseek-reasoner', 
    'deepseek-chat',
    'deepseek-v3',
    'gpt-3.5-turbo',
    'gpt-3.5',
}

# Providers where ALL models support vision (modern multimodal providers)
VISION_PROVIDERS = {
    LLMProvider.GOOGLE,      # Gemini 2.0+ all support vision
    LLMProvider.ANTHROPIC,   # Claude 3+ all support vision
    LLMProvider.XAI,         # Grok 2+ supports vision
}

def model_supports_vision(provider: LLMProvider, model_name: str) -> bool:
    """
    Check if a model supports vision/image input.
    
    Args:
        provider: The LLM provider type
        model_name: The model identifier string
        
    Returns:
        True if the model can process images, False otherwise
    """
    model_lower = model_name.lower()
    
    # DeepSeek models do NOT support vision (text-only reasoning models)
    if provider == LLMProvider.DEEPSEEK:
        print(f"⚠️ [Vision] DeepSeek models do not support vision - images will be ignored")
        return False
    
    # Check explicit non-vision models
    for non_vision in NON_VISION_MODELS:
        if non_vision in model_lower:
            print(f"⚠️ [Vision] Model '{model_name}' does not support vision")
            return False
    
    # All Gemini, Claude, and Grok models support vision
    if provider in VISION_PROVIDERS:
        return True
    
    # OpenAI: GPT-4+ supports vision, GPT-3.5 does not
    if provider == LLMProvider.OPENAI:
        if 'gpt-4' in model_lower or 'gpt-5' in model_lower or 'o1' in model_lower:
            return True
        # Default to True for unknown OpenAI models (likely newer)
        return True
    
    # Default: assume vision support for unknown providers
    return True


class LLMMessage(BaseModel):
    """A single message in the conversation."""
    role: str = Field(..., description="Message role: user, assistant, or system")
    content: str = Field(..., description="Message content")
    
    @field_validator('role')
    @classmethod
    def validate_role(cls, v):
        allowed = {'user', 'assistant', 'system', 'model', 'function', 'tool'}
        if v not in allowed:
            raise ValueError(f"Role must be one of {allowed}")
        return v


class LLMRequest(BaseModel):
    """Structured request to the LLM."""
    prompt: str = Field(..., description="The user's message/prompt")
    system_prompt: str = Field(default="", description="System instructions")
    messages: List[LLMMessage] = Field(default_factory=list, description="Conversation history")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=8192, ge=1, le=4000000)  # High limit - providers enforce actual caps
    # Phase 1.4: Anthropic Continuity Rule - thinking blocks for tool turn
    thinking_blocks: List[Dict[str, Any]] = Field(default_factory=list, description="Thinking blocks from previous response")
    force_tool_use: bool = Field(default=False, description="Force the model to use a tool")
    no_fenced_code: bool = Field(default=False, description="Forbid fenced code blocks")
    # Phase 36: Image Visibility Fix - Pass base64 images to provider
    image_attachments: List[Dict[str, Any]] = Field(default_factory=list, description="Base64 encoded image attachments")

    model_config = ConfigDict(extra="allow")  # Allow additional fields for provider-specific options


class LLMResponse(BaseModel):
    """Structured response from the LLM."""
    text: str = Field(default="", description="Response text")
    finish_reason: Optional[str] = Field(default=None, description="Why generation stopped")
    usage: Dict[str, int] = Field(default_factory=dict, description="Token usage stats")
    error: Optional[str] = Field(default=None, description="Error message if failed")
    duration_ms: int = Field(default=0, description="Time taken in milliseconds")
    
    @property
    def success(self) -> bool:
        return self.error is None and len(self.text) > 0


class AgentConfig(BaseModel):
    """Agent configuration from agents.json."""
    id: str = Field(default="unknown")
    name: str = Field(default="AI")
    provider: str = Field(default="google")
    model: str = Field(default="gemini-2.0-flash-exp")
    api_key: str = Field(default="")
    identity_profile_id: str = Field(default="shared-default")

    model_config = ConfigDict(extra="allow")  # Allow additional fields like role_id, color, etc.
    
    @property
    def provider_type(self) -> LLMProvider:
        """Detect provider from config."""
        p = self.provider.lower()
        m = self.model.lower()
        
        if p == 'claude_code':
            return LLMProvider.CLAUDE_CODE  # T10: must precede 'claude' model check
        elif p == 'google' or 'gemini' in m:
            return LLMProvider.GOOGLE
        elif p == 'anthropic' or 'claude' in m:
            return LLMProvider.ANTHROPIC
        elif p == 'openai' or 'gpt' in m or 'o1' in m or 'o3' in m:
            return LLMProvider.OPENAI
        else:
            # Fallback detection
            if any(x in m for x in ['gemini', 'palm']):
                return LLMProvider.GOOGLE
            elif any(x in m for x in ['claude', 'sonnet', 'haiku', 'opus']):
                return LLMProvider.ANTHROPIC
            elif p == 'xai' or 'grok' in m:
                return LLMProvider.XAI
            elif p == 'deepseek' or 'deepseek' in m:
                return LLMProvider.DEEPSEEK
            return LLMProvider.OPENAI


# T7.1 Phase 4: Streaming classes extracted to providers/streaming.py
from server.engine.providers.streaming import (  # noqa: F401 — re-exports
    ToolJsonStreamFilter,
    sanitize_streaming_text,
    ContentStreamParser,
)


class LLMBridge:
    """
    Bridge between AgentLoop and LLM APIs.
    
    Wraps the existing streaming functions to work with the async AgentLoop.
    All IO is performed in a thread pool to avoid blocking.
    
    Integration Points:
    - Does NOT modify checkpoint_engine.py
    - Does NOT modify session_memory.py
    - Uses Pydantic models for all data validation
    """
    
    def __init__(
        self,
        agent_config: Union[AgentConfig, Dict[str, Any]],
        relay_dir: str,
        project_root: str,
        send_event: Optional[Callable[[str, Dict], None]] = None,
        chat_file: str = "default.json"
    ):
        """
        Initialize the LLM Bridge.
        
        Args:
            agent_config: Agent configuration (Pydantic model or dict)
            relay_dir: Path to relay directory
            project_root: Path to project root for context
            send_event: Optional SSE event callback for streaming
            chat_file: Chat file for per-chat memory isolation (GHOST-9)
        """
        # Validate config with Pydantic
        if isinstance(agent_config, dict):
            self.config = AgentConfig(**agent_config)
        else:
            self.config = agent_config
        
        self.relay_dir = Path(relay_dir)
        self.project_root = Path(project_root)
        self.chat_file = chat_file  # GHOST-9: Per-chat isolation
        self._raw_send_event = send_event or (lambda *args: None)
        self._interaction_mode = 'code'  # Set by routes.py: 'strict_chat', 'chat', 'code', 'semiauto', or 'auto'

        # Tool policy: terminal is disabled by default unless explicitly enabled in relay/config.json.
        # This is implemented via an environment variable consumed by provider_dialects.get_hyperrelay_tools().
        try:
            config_path = self.relay_dir / "config.json"
            if config_path.exists():
                with open(config_path, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                terminal_enabled = bool((cfg.get('tools') or {}).get('terminal_enabled', False))
                os.environ['HYPERRELAY_TERMINAL_ENABLED'] = '1' if terminal_enabled else '0'
        except Exception:
            # Fail closed: keep terminal disabled.
            os.environ['HYPERRELAY_TERMINAL_ENABLED'] = os.environ.get('HYPERRELAY_TERMINAL_ENABLED', '0')
        
        # Thread pool for running sync HTTP calls
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        
        # Connection error flag
        self._connection_broken = False
        
        # Phase 7: Token measurement (set by _build_system_prompt, read by _dump_debug_payload)
        self._last_base_prompt_tokens: int = 0
        self._last_final_prompt_tokens: int = 0
        self._last_base_prompt_over_budget: bool = False
        
        # Phase 9: Token stats exposed for metrics collection
        self._last_token_stats: Optional[Dict] = None
        
        # Phase 14: Thinking decision (set by call_llm, read by _dump_debug_payload)
        self._last_thinking_decision: Optional[Any] = None  # ThinkingDecision
        
        # Phase 15: Role selection (set by call_llm, read by _build_system_prompt and _dump_debug_payload)
        self._last_role_decision: Optional[Any] = None  # RoleSelectionDecision
        self._phase15_role_override: Optional[str] = None
        
        # Phase 10: Build report + injection report exposed for debug payload and diff
        self._last_build_report: Optional[Any] = None  # PromptBuildReport
        self._last_injection_report: Optional[Dict] = None
        self._last_retrieval_report: Optional[Dict] = None
        
        print(f"🌉 [LLM Bridge] Initialized for {self.config.name} ({self.config.provider}/{self.config.model})")
    
    def _build_provider_context(self) -> "ProviderCallContext":
        """Build a ProviderCallContext snapshot for provider adapters.
        
        T7.1 Phase 3: Bundles all self.* attributes that provider call_async()
        coroutines need. Callbacks are bound methods (carry self implicitly).
        """
        from server.engine.providers.context import ProviderCallContext
        agent_params = {}
        try:
            agent_params = getattr(self.config, 'parameters', {}) or self.config.__dict__.get('parameters', {}) or {}
        except Exception:
            agent_params = {}
        return ProviderCallContext(
            agent_name=self.config.name,
            agent_id=getattr(self.config, 'id', 'unknown'),
            provider=self.config.provider,
            model=self.config.model,
            api_key=self.config.api_key,
            parameters=agent_params,
            interaction_mode=self._interaction_mode,
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            base_url=getattr(self.config, 'base_url', '') or '',
            provider_type=self.config.provider_type,
            send_event=self.send_event,
            dump_debug_payload=self._dump_debug_payload,
            update_accumulator=self._update_accumulator,
            stamp_thought_duration=self._stamp_thought_duration,
        )

    def send_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """
        Defensive wrapper for SSE event emission.
        
        Handles BrokenPipeError and ConnectionAbortedError gracefully to prevent
        crashes when client disconnects during streaming.
        """
        if self._connection_broken:
            return
        
        try:
            payload = data
            if isinstance(data, dict) and event_type in {
                "text_delta",
                "thought_start",
                "thought_delta",
                "thought_end",
                "tool_start",
                "tool_delta",
                "tool_end",
            }:
                agent_id = getattr(self.config, 'id', None)
                agent_name = getattr(self.config, 'name', None)
                if (agent_id and 'agent_id' not in data) or (agent_name and 'agent_name' not in data):
                    payload = dict(data)
                    if agent_id and 'agent_id' not in payload:
                        payload['agent_id'] = agent_id
                    if agent_name and 'agent_name' not in payload:
                        payload['agent_name'] = agent_name
            self._raw_send_event(event_type, payload)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError) as e:
            if not self._connection_broken:
                print(f"⚠️ [LLM Bridge] Client connection closed during streaming: {type(e).__name__}")
                self._connection_broken = True
        except Exception as e:
            # Log unexpected errors but don't crash the stream
            print(f"⚠️ [LLM Bridge] Unexpected error in send_event: {type(e).__name__}: {e}")
    
    def _dump_debug_payload(self, payload: dict, context: str = "") -> Optional[str]:
        """
        Dump full LLM payload to debug folder for inspection.
        
        PHASE 9: API Full Message Visibility
        SAFETY WRAP: Wrapped in try/except to ensure debugging never crashes production.
        If disk is full/locked, agent continues running without the log.
        
        Args:
            payload: Full request payload to dump
            context: Optional context string for filename (e.g., "tool_continuation")
            
        Returns:
            Path to dumped file, or None if dump failed
        """
        import os
        import copy
        from datetime import datetime
        from server.engine.token_counter import get_token_stats, format_token_summary
        
        try:
            debug_dir = os.path.join(self.relay_dir, "debug_payloads")
            os.makedirs(debug_dir, exist_ok=True)
            
            timestamp = datetime.now().strftime("%H%M%S_%f")
            agent_name = self.config.name.replace(' ', '_').replace('/', '-')
            context_suffix = f"_{context}" if context else ""
            filename = f"{timestamp}_{agent_name}_{self.config.provider}{context_suffix}.json"
            filepath = os.path.join(debug_dir, filename)
            
            # ================================================================
            # PHASE 9: Provider-Specific Field Extraction for Accurate Token Counting
            # ================================================================
            # OpenAI Responses API: instructions, input, tools
            # Anthropic Claude: system, messages, tools
            # Gemini: systemInstruction.parts[0].text, contents, tools
            # ================================================================
            
            # Extract system prompt (varies by provider)
            system_prompt = ""
            if "instructions" in payload:  # OpenAI Responses API
                system_prompt = payload.get("instructions", "")
            elif "system" in payload:  # Anthropic
                system_prompt = payload.get("system", "")
            elif "systemInstruction" in payload:  # Gemini
                sys_inst = payload.get("systemInstruction", {})
                if isinstance(sys_inst, dict) and "parts" in sys_inst:
                    parts = sys_inst.get("parts", [])
                    if parts and isinstance(parts[0], dict):
                        system_prompt = parts[0].get("text", "")
            else:
                system_prompt = payload.get("system_prompt", "")
            
            # Extract messages/contents (varies by provider)
            messages = []
            if "input" in payload:  # OpenAI Responses API
                messages = payload.get("input", [])
            elif "messages" in payload:  # Anthropic / OpenAI Chat
                messages = payload.get("messages", [])
            elif "contents" in payload:  # Gemini
                messages = payload.get("contents", [])
            
            # Extract tools (same key for all providers)
            tools = payload.get("tools", [])
            
            token_stats = get_token_stats(
                system_prompt=system_prompt,
                messages=messages if isinstance(messages, list) else [],
                tools=tools,
                model=self.config.model
            )
            
            # Phase 9: Expose token stats for metrics collection
            self._last_token_stats = token_stats
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 7: Non-fatal usage warnings
            # ════════════════════════════════════════════════════════════════
            if token_stats.get("usage_percent", 0) >= TOTAL_USAGE_WARN_PERCENT * 100:
                print(f"⚠️ [Phase 7] HIGH CONTEXT USAGE: {token_stats['usage_percent']}% "
                      f"({token_stats['total_input_tokens']:,} / {token_stats['model_context_limit']:,} tokens)")
                try:
                    _p7_logger = get_debug_logger(self.relay_dir)
                    _p7_logger.log_warning(
                        f"Phase 7: Context usage at {token_stats['usage_percent']}% "
                        f"(base_prompt: {getattr(self, '_last_base_prompt_tokens', 0)} tokens, "
                        f"over_budget: {getattr(self, '_last_base_prompt_over_budget', False)})"
                    )
                except Exception:
                    pass  # Non-fatal

            if getattr(self, '_last_base_prompt_over_budget', False):
                print(f"⚠️ [Phase 7] BASE PROMPT OVER BUDGET: "
                      f"{getattr(self, '_last_base_prompt_tokens', 0)} tokens "
                      f"(target: {BASE_PROMPT_TARGET_TOKENS})")
            
            # SECURITY: Redact API keys before dumping
            safe_payload = self._redact_sensitive_keys(payload)
            
            # Add metadata (Phase 6: Include prompt_version for A/B testing observability)
            debug_output = {
                "timestamp": datetime.now().isoformat(),
                "agent": self.config.name,
                "provider": self.config.provider,
                "model": self.config.model,
                "prompt_version": getattr(self, '_current_prompt_version', 'v1'),  # Phase 6: A/B test tracking
                "context_note": context,
                "token_stats": token_stats,
                # Phase 7: Base prompt measurement fields
                "base_prompt_tokens": getattr(self, '_last_base_prompt_tokens', 0),
                "base_prompt_over_budget": getattr(self, '_last_base_prompt_over_budget', False),
                "final_prompt_tokens": getattr(self, '_last_final_prompt_tokens', 0),
                # Phase 13: Output budget reservation metrics
                "output_budget": {
                    "max_input_tokens": self._last_budget_result.max_input_tokens,
                    "desired_output_tokens": self._last_budget_result.desired_output_tokens,
                    "safety_buffer_tokens": self._last_budget_result.safety_buffer_tokens,
                    "total_input_tokens": self._last_budget_result.total_input_tokens,
                    "over_budget": self._last_budget_result.over_budget,
                    "headroom": self._last_budget_result.headroom,
                    "overflow_tokens": self._last_budget_result.overflow_tokens,
                    "messages_trimmed": self._last_trim_result.messages_removed if getattr(self, '_last_trim_result', None) else 0,
                    "tokens_saved_by_trim": self._last_trim_result.tokens_saved if getattr(self, '_last_trim_result', None) else 0,
                    "fell_back_to_minimal": self._last_trim_result.fell_back_to_minimal if getattr(self, '_last_trim_result', None) else False,
                } if getattr(self, '_last_budget_result', None) else None,
                # Phase 14: Thinking protocol decision
                "thinking": {
                    "mode": getattr(self, '_last_thinking_mode', None) or "legacy",
                    "enabled": self._last_thinking_decision.enabled,
                    "reason": self._last_thinking_decision.reason,
                } if getattr(self, '_last_thinking_decision', None) else None,
                # Phase 15: Role selection decision
                "role_selection": {
                    "role_id": self._last_role_decision.role_id,
                    "reason": self._last_role_decision.reason,
                } if getattr(self, '_last_role_decision', None) else None,
                # Role injection diagnostic (temporary)
                "role_debug": {
                    "config_role_id": getattr(self.config, "role_id", "__MISSING__"),
                    "model_extra": dict(getattr(self.config, "model_extra", None) or {}),
                    "override": getattr(self, "_phase15_role_override", None),
                    "prompt_version": getattr(self, "_current_prompt_version", None),
                    "last_role_error": getattr(self, "_last_role_error", None),
                },
                "payload": safe_payload
            }
            if getattr(self, '_last_retrieval_report', None) is not None:
                debug_output["retrieval"] = self._last_retrieval_report
            
            # Phase 10: Include prompt build report + injection report
            if getattr(self, '_last_build_report', None):
                report_dict = _prompt_build_report_to_dict(self._last_build_report)
                if getattr(self, '_last_injection_report', None):
                    report_dict["injection"] = self._last_injection_report
                debug_output["prompt_build_report"] = report_dict
            
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(debug_output, f, indent=2, ensure_ascii=False, default=str)
            
            # Log token summary
            token_summary = format_token_summary(token_stats)
            print(f"📦 [DEBUG] Payload dumped: {filename} | 📊 {token_summary}")
            
            # PHASE 9.5: Log to session debug log
            try:
                debug_logger = get_debug_logger(self.relay_dir)
                debug_logger.log_api_call(
                    provider=self.config.provider,
                    total_tokens=token_stats.get("total_input_tokens", 0),
                    context=context,
                    system_tokens=token_stats.get("system_prompt_tokens", 0),
                    message_tokens=token_stats.get("messages_tokens", 0),
                    tool_tokens=token_stats.get("tools_tokens", 0),
                    base_prompt_tokens=getattr(self, '_last_base_prompt_tokens', 0)  # Phase 7
                )
            except Exception:
                pass  # Non-fatal
            
            return filepath
            
        except Exception as e:
            # SAFETY: Never let debugging crash the agent
            print(f"⚠️ [DEBUG] Payload dump failed (non-fatal): {e}")
            return None
    
    def _redact_sensitive_keys(self, payload: dict) -> dict:
        """Remove API keys and sensitive data from debug payloads."""
        import copy
        safe = copy.deepcopy(payload)
        
        # Patterns to redact
        sensitive_keys = ['api_key', 'apikey', 'secret', 'password', 'token', 'authorization', 'bearer']
        
        def redact_recursive(obj):
            if isinstance(obj, dict):
                for key in list(obj.keys()):
                    if any(s in key.lower() for s in sensitive_keys):
                        obj[key] = "[REDACTED]"
                    else:
                        redact_recursive(obj[key])
            elif isinstance(obj, list):
                for item in obj:
                    redact_recursive(item)
        
        redact_recursive(safe)
        return safe
    
    def _prune_stale_file_blocks(self, history: List[Dict]) -> tuple:
        """
        RC-3: Collapse stale file content blocks, keeping only the latest version.
        
        When the same file is read multiple times in history, older versions waste
        tokens and confuse the model. This method identifies duplicate file blocks
        and replaces older ones with a compact summary.
        
        Args:
            history: Message history (may contain string or list content)
            
        Returns:
            (pruned_history: List[Dict], tokens_saved_estimate: int)
        """
        from typing import Dict as TypingDict
        
        # Pass 1: Build index of file_key -> last_index_seen
        file_last_seen: TypingDict[str, int] = {}
        
        for i, msg in enumerate(history):
            content = msg.get('content', '')
            
            # Handle Content-Part Ledger: content may be List[Dict]
            if isinstance(content, list):
                content = ' '.join(
                    p.get('text', '') for p in content if isinstance(p, dict)
                )
            
            # Search for file content block pattern
            match = _FILE_CONTENT_BLOCK_PATTERN.search(str(content))
            if match:
                # Create unique key: filename + range
                file_key = f"{match.group(1)}{match.group(2)}"
                file_last_seen[file_key] = i  # Overwrites, so last occurrence wins
        
        # Pass 2: Prune - any occurrence that's NOT the last one gets collapsed
        tokens_saved = 0
        pruned = []
        
        for i, msg in enumerate(history):
            content = msg.get('content', '')
            original_content = content
            
            # Handle Content-Part Ledger
            if isinstance(content, list):
                content_str = ' '.join(
                    p.get('text', '') for p in content if isinstance(p, dict)
                )
            else:
                content_str = str(content)
            
            match = _FILE_CONTENT_BLOCK_PATTERN.search(content_str)
            if match:
                file_key = f"{match.group(1)}{match.group(2)}"
                
                if file_last_seen.get(file_key) != i:
                    # This is a STALE version - collapse it
                    filepath = match.group(1)
                    range_info = match.group(2) or ""
                    
                    # Estimate tokens saved (rough: 4 chars per token)
                    old_len = len(match.group(0))
                    tokens_saved += old_len // 4
                    
                    # Replace with compact summary
                    summary = f"[Stale: '{filepath}'{range_info} - see latest version below]"
                    
                    if isinstance(original_content, list):
                        # Replace in Content-Part array
                        new_content = [{"type": "text", "text": summary}]
                    else:
                        new_content = _FILE_CONTENT_BLOCK_PATTERN.sub(summary, content_str)
                    
                    pruned.append({**msg, 'content': new_content})
                    print(f"✂️ [Pruner] Collapsed stale: {filepath}{range_info}")
                    continue
            
            pruned.append(msg)
        
        return pruned, tokens_saved
    
    async def call_llm(
        self,
        prompt: str,
        context: Optional[Dict[str, Any]] = None,
        chat_history: Optional[List[Dict]] = None
    ) -> str:
        """
        Call the LLM with the given prompt and context.
        
        This is the main entry point that the AgentLoop calls.
        Runs sync HTTP in thread pool to avoid blocking.
        
        Args:
            prompt: The user's message
            context: Additional context (system_prompt, active_file, etc.)
            chat_history: Previous messages in the conversation
            
        Returns:
            The LLM's response text
            
        Raises:
            RuntimeError: If LLM call fails
        """
        context = dict(context or {})
        chat_history = chat_history or []
        self._last_retrieval_report = None
        
        # Phase 1.2: Cognitive De-Duplication
        # If the loop requested "Committed Turns Only", strip the last message
        # if it is an uncommitted assistant response (i.e. we are mid-loop).
        if context.get("limit_history_to_committed", False) and chat_history:
            last_msg = chat_history[-1]
            role = last_msg.get('role', 'user')
            # Check if last message is from assistant/model
            if role in ('assistant', 'model'):
                print(f"✂️ [LLM Bridge] Stripping uncommitted assistant turn: {str(last_msg.get('content', ''))[:50]}...")
                # Create a copy to avoid mutating the original list
                chat_history = chat_history[:-1]
        
        # Phase 1.2: Ensure clean ledger for every call
        # The ledger is local to the sync call functions, but ensuring no leakage here
        # is good practice. The instance-level tracking (if any) should be reset.
        
        # Remove previous history scrubbing logic if present (Phase 1.2 pivot)
        # (This block replaces the previous "Cognitive De-Duplication" strip logic)

        # Derive generation parameters from agent config (if provided)
        agent_params = {}
        try:
            # AgentConfig allows extra fields like "parameters"
            agent_params = getattr(self.config, 'parameters', {}) or self.config.__dict__.get('parameters', {}) or {}
        except Exception:
            agent_params = {}

        provider = self.config.provider_type
        # Default temperature: higher for Gemini, standard for others
        default_temp = 2.0 if provider == LLMProvider.GOOGLE else 0.7
        try:
            temp_value = float(agent_params.get('temperature', default_temp))
        except (TypeError, ValueError):
            temp_value = default_temp

        # Default max tokens: large but bounded (validated server-side as well)
        try:
            max_tokens_value = int(agent_params.get('max_tokens', 65536))
        except (TypeError, ValueError):
            max_tokens_value = 65536

        # Build structured request
        # Phase 1.4: Pass thinking_blocks for Continuity Rule
        thinking_blocks = context.get('thinking_blocks', []) if context else []
        force_tool_use = bool(context.get('force_tool_use')) if context else False
        no_fenced_code = bool(context.get('no_fenced_code')) if context else False
        # PHASE 40: Disable tools at API level (meta-tool loop, watchdog, safety limit)
        disable_tools = bool(context.get('disable_tools')) if context else False
        # Phase 36: Image Visibility Fix - Extract and Convert Attachments
        image_attachments = []
        vision_warning = None  # Will be added to system prompt if model doesn't support vision
        raw_attachments = context.get('attachments', []) if context else []
        
        if raw_attachments:
            # Check if this model supports vision BEFORE processing images
            provider = self.config.provider_type
            has_vision = model_supports_vision(provider, self.config.model)
            
            if not has_vision:
                # Model doesn't support vision - warn the agent
                vision_warning = (
                    f"\n\n[SYSTEM NOTICE: The user attached {len(raw_attachments)} image(s), but your model "
                    f"({self.config.model}) does not support vision. You CANNOT see the images. "
                    f"Please inform the user they need to use a vision-capable model like GPT-4o, "
                    f"Claude Sonnet, Gemini Flash, or Grok to view images.]\n"
                )
                print(f"⚠️ [LLM Bridge] Model {self.config.model} doesn't support vision - skipping image injection")
            else:
                # Model supports vision - process attachments
                for att in raw_attachments:
                    if att.get('type') == 'image':
                        try:
                            # Path handling (relative to project root)
                            # Attachment paths are stored as "relay/attachments/filename.png"
                            att_path_str = att.get('path', '')
                            if not att_path_str:
                                continue
                                
                            # Resolve path relative to project root
                            full_path = self.project_root / att_path_str
                            if not full_path.exists():
                                try:
                                    att_path_obj = Path(att_path_str)
                                    if att_path_obj.is_absolute():
                                        full_path = att_path_obj
                                except Exception:
                                    pass

                            if not full_path.exists():
                                normalized_path_str = att_path_str.replace('\\', '/')
                                candidate_paths = []

                                if normalized_path_str.startswith('relay/'):
                                    candidate_paths.append(self.relay_dir / normalized_path_str[len('relay/'):])
                                    candidate_paths.append(self.relay_dir.parent / normalized_path_str)
                                else:
                                    candidate_paths.append(self.relay_dir / normalized_path_str)
                                    candidate_paths.append(self.relay_dir.parent / normalized_path_str)

                                candidate_paths.append(self.relay_dir / att_path_str)
                                candidate_paths.append(self.relay_dir.parent / att_path_str)

                                seen_paths = set()
                                for cand in candidate_paths:
                                    cand_key = str(cand)
                                    if cand_key in seen_paths:
                                        continue
                                    seen_paths.add(cand_key)
                                    if cand.exists():
                                        full_path = cand
                                        break
                            
                            if full_path.exists():
                                # Convert to base64
                                with open(full_path, 'rb') as img_f:
                                    b64_data = base64.b64encode(img_f.read()).decode('utf-8')
                                    
                                image_attachments.append({
                                    'url': f"data:{att.get('mime', 'image/png')};base64,{b64_data}",
                                    'detail': 'high',  # Default for OpenAI/compatible
                                    'mime': att.get('mime', 'image/png'),
                                    'base64': b64_data  # Raw base64 for Claude/Gemini
                                })
                                print(f"🖼️ [LLM Bridge] Processed image attachment: {full_path.name}")
                            else:
                                print(f"⚠️ [LLM Bridge] Image attachment not found on disk: {full_path}")
                        except Exception as e:
                            print(f"❌ [LLM Bridge] Failed to process image attachment: {e}")

        # ════════════════════════════════════════════════════════════════
        # PHASE 15: Dynamic Role Selection
        # Computes a deterministic RoleSelectionDecision from the single
        # `role_selection_mode` agent-config knob.  Overrides role_id
        # for _build_system_prompt() without mutating self.config.
        # ════════════════════════════════════════════════════════════════
        _p15_decision = None
        try:
            from server.engine.role_selector import (
                RoleSelectionPolicy, RoleSelectionDecision,
                select_role, resolve_role_selection_mode,
                auto_detect_role_id,
            )
            _p15_mode = resolve_role_selection_mode(agent_params)
            if _p15_mode is not None:
                # Build available roles set
                _p15_available: frozenset = frozenset()
                _p15_roles_list = []
                try:
                    from server.agent_manager import get_agent_manager
                    _p15_am = get_agent_manager(str(self.relay_dir))
                    _p15_roles_list = _p15_am.list_roles()
                    _p15_available = frozenset(
                        r.get('id') for r in _p15_roles_list
                        if isinstance(r, dict) and r.get('id')
                    )
                except Exception:
                    _p15_available = frozenset({"default"})

                # Auto-detect best role IDs from available roles metadata
                # (user can still override via agent params if desired)
                _p15_roles_meta = tuple(_p15_roles_list)
                _p15_edit_id = agent_params.get('role_edit_id') or auto_detect_role_id(
                    intent="edit", roles_metadata=_p15_roles_meta, fallback="architect"
                )
                _p15_verify_id = agent_params.get('role_verify_id') or auto_detect_role_id(
                    intent="verify", roles_metadata=_p15_roles_meta, fallback="qa_engineer"
                )

                _p15_policy = RoleSelectionPolicy(
                    mode=_p15_mode,
                    edit_role_id=_p15_edit_id,
                    verify_role_id=_p15_verify_id,
                    default_role_id=agent_params.get('role_default_id', 'default'),
                )

                _user_msg = context.get("user_message", "") if isinstance(context, dict) else ""

                _p15_decision = select_role(
                    policy=_p15_policy,
                    user_message=_user_msg,
                    force_tool_use=force_tool_use,
                    active_file=context.get("active_file") if isinstance(context, dict) else None,
                    available_role_ids=_p15_available,
                    configured_role_id=getattr(self.config, 'role_id', None),
                )

                # Override role_id for _build_system_prompt() — non-mutating
                self._phase15_role_override = _p15_decision.role_id

                print(
                    f"🎭 [Phase 15] Role: {_p15_decision.role_id} "
                    f"(mode={_p15_mode}, reason={_p15_decision.reason})"
                )
        except Exception as e:
            print(f"⚠️ [Phase 15] Non-fatal error: {e}")
            _p15_decision = None

        # Store for debug payload (M3)
        self._last_role_decision = _p15_decision

        try:
            current_chat_file = str(context.get("chat_file") or self.chat_file or "").strip()
            if current_chat_file:
                from server.engine.context_engine.reporting import build_retrieval_preview_payload
                from server.engine.heartbeat.code_awareness import (
                    resolve_code_awareness_request_mode,
                    should_suppress_ambient_code_health,
                )
                from server.engine.token_counter import estimate_tokens as _estimate_tokens

                chats_dir_path = self.project_root / "chats"
                history_tokens = int(context.get("history_tokens") or 0)
                if history_tokens <= 0 and chat_history:
                    history_tokens = _estimate_tokens(json.dumps(chat_history, ensure_ascii=False, default=str))
                code_awareness_mode = resolve_code_awareness_request_mode(context)

                retrieval_report = build_retrieval_preview_payload(
                    project_root=str(self.project_root),
                    relay_dir=str(self.relay_dir),
                    chat_file=current_chat_file,
                    prompt=prompt,
                    model_name=self.config.model,
                    active_file=str(context.get("active_file") or ""),
                    explicit_file_targets=tuple(str(item) for item in (context.get("explicit_file_targets") or ()) if item),
                    code_interaction_history=str(context.get("code_interaction_history") or ""),
                    last_tool_result=context.get("last_tool_result"),
                    chat_history=chat_history,
                    history_tokens=history_tokens,
                    working_set_paths=tuple(str(item) for item in (context.get("working_set_paths") or ()) if item),
                    chats_dir=str(chats_dir_path) if chats_dir_path.exists() else None,
                    project_id=context.get("project_id"),
                    session_id=str(context.get("session_id") or "") or None,
                    last_system_prompt_tokens=getattr(self, "_last_base_prompt_tokens", 0),
                    include_code_health_sections=not should_suppress_ambient_code_health(code_awareness_mode),
                )
                if retrieval_report.get("retrieved_context_block"):
                    context["retrieved_context_block"] = retrieval_report["retrieved_context_block"]
                self._last_retrieval_report = retrieval_report
                print(
                    f"🔎 [T8.4] Retrieval injected: "
                    f"positive={len(retrieval_report.get('positive_hits') or [])} "
                    f"outcomes={len(retrieval_report.get('outcome_hits') or [])} "
                    f"tokens={int(retrieval_report.get('tokens_used') or 0)}"
                )
        except Exception as retrieval_error:
            self._last_retrieval_report = {"error": f"{type(retrieval_error).__name__}: {retrieval_error}"}
            print(f"⚠️ [T8.4] Retrieval injection skipped: {type(retrieval_error).__name__}: {retrieval_error}")

        # Build system prompt and append vision warning if needed
        system_prompt = self._build_system_prompt(context)
        # Phase 15: Clear request-scoped role override (consumed by _build_system_prompt)
        self._phase15_role_override = None
        if vision_warning:
            system_prompt += vision_warning

        # Interaction Mode hint: tell the LLM what it can/cannot do
        if self._interaction_mode == 'strict_chat':
            system_prompt += (
                "\n\n[MODE: Strictly Chat — PURE CONVERSATION]\n"
                "You are in Strictly Chat mode. You have ZERO tools available.\n"
                "No file reading, no search, no memory tools, no image generation — nothing.\n"
                "You can ONLY converse using your training knowledge and the conversation history.\n"
                "If the user asks you to do anything that requires tools, politely explain that "
                "Strictly Chat mode is active and suggest switching to Chat, Code, or Auto mode."
            )
        elif self._interaction_mode == 'chat':
            system_prompt += (
                "\n\n[MODE: Chat — CONVERSATION ONLY]\n"
                "You are in Chat mode. This is a strict conversation-only session.\n\n"
                "🚫 FORBIDDEN — Do NOT attempt any of the following. You do not have these tools and any attempt will fail:\n"
                "  • Do NOT write, edit, create, patch, or delete any files or code.\n"
                "  • Do NOT run terminal commands or shell scripts.\n"
                "  • Do NOT modify customizations (skills, roles, rules, soul, or agent settings).\n"
                "  • Do NOT stage, accept, or reject file changes.\n"
                "  • Do NOT produce code blocks intended as file edits — the user cannot apply them in this mode.\n"
                "  • Do NOT suggest workarounds to bypass these restrictions.\n\n"
                "✅ ALLOWED — You have access to these tools only:\n"
                "  • Read files and list directories (for reference and context).\n"
                "  • Search the codebase (to answer questions about the project).\n"
                "  • Use memory tools (remember, recall, forget) for conversation context.\n"
                "  • Generate images when requested.\n"
                "  • Track tasks with todo tools.\n\n"
                "Focus on: discussion, explanation, analysis, planning, brainstorming, and answering questions.\n"
                "If the user asks you to edit code or run commands, politely remind them to switch to Code, Semi-Auto, or Auto mode."
            )
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 14: Thinking Protocol Toggle (System 2)
        # Computes a deterministic ThinkingDecision from the single
        # `thinking_mode` agent-config knob.  Result stored on the
        # LLMRequest (Invariant D) and consumed by provider helpers.
        # ════════════════════════════════════════════════════════════════
        _p14_decision = None
        _p14_mode = None
        try:
            from server.engine.thinking_policy import (
                ThinkingPolicy, ThinkingDecision,
                decide_thinking, resolve_thinking_mode,
            )
            _p14_mode = resolve_thinking_mode(agent_params)
            if _p14_mode is not None:
                _p14_policy = ThinkingPolicy(mode=_p14_mode)
                _p14_decision = decide_thinking(
                    policy=_p14_policy,
                    user_message=str(context.get('user_message', '') or ''),
                    active_file=context.get('active_file'),
                    force_tool_use=bool(context.get('force_tool_use')),
                )
                print(
                    f"🧠 [Phase 14] Thinking: "
                    f"{'ENABLED' if _p14_decision.enabled else 'disabled'} "
                    f"(mode={_p14_mode}, reason={_p14_decision.reason})"
                )
        except Exception as e:
            print(f"⚠️ [Phase 14] Non-fatal error: {e}")
            _p14_decision = None
        
        # Store for debug payload (M3)
        self._last_thinking_decision = _p14_decision
        self._last_thinking_mode = _p14_mode
        
        # Phase 13: Extract messages for budget check before LLMRequest construction
        built_messages = self._build_messages(prompt, chat_history, context)
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 13: Output Budget Reservation (Hard Guardrails)
        # Ensures every request leaves enough context window headroom
        # for the model's output.  Trims oldest messages if over budget.
        # ════════════════════════════════════════════════════════════════
        try:
            from server.engine.output_budget import (
                OutputBudgetConfig, compute_input_budget,
                trim_messages_to_budget, get_desired_output_tokens,
                DEFAULT_SAFETY_BUFFER_TOKENS,
            )
            from server.engine.token_counter import estimate_tokens as _p13_estimate
            import json as _p13_json
            
            # Compute token counts for each component
            _p13_sys_tokens = _p13_estimate(system_prompt)
            _p13_msgs_tokens = _p13_estimate(
                _p13_json.dumps(built_messages, ensure_ascii=False, default=str)
            )
            _p13_tools = format_tools_for_provider(self.config.provider, self.config.model, mode=self._interaction_mode)
            _p13_tools_tokens = _p13_estimate(
                _p13_json.dumps(_p13_tools, ensure_ascii=False, default=str)
            )
            
            # Determine output reservation (Phase 14 integration)
            if _p14_decision is not None:
                _p13_thinking = _p14_decision.enabled
            else:
                _p13_thinking = bool(
                    agent_params.get('thinking_enabled')
                    or agent_params.get('extended_thinking_enabled')
                )
            _p13_desired_output = get_desired_output_tokens(
                model=self.config.model,
                thinking_enabled=_p13_thinking,
            )
            
            _p13_config = OutputBudgetConfig(
                desired_output_tokens=_p13_desired_output,
                safety_buffer_tokens=DEFAULT_SAFETY_BUFFER_TOKENS,
            )
            
            _p13_budget = compute_input_budget(
                model=self.config.model,
                system_prompt_tokens=_p13_sys_tokens,
                messages_tokens=_p13_msgs_tokens,
                tools_tokens=_p13_tools_tokens,
                config=_p13_config,
            )
            
            # Store for debug payload (Milestone 3)
            self._last_budget_result = _p13_budget
            
            if _p13_budget.over_budget:
                # Max tokens available specifically for messages
                _p13_max_msg_tokens = max(
                    0,
                    _p13_budget.max_input_tokens - _p13_sys_tokens - _p13_tools_tokens
                )
                
                _p13_trim = trim_messages_to_budget(
                    built_messages,
                    max_messages_tokens=_p13_max_msg_tokens,
                    model=self.config.model,
                )
                
                built_messages = _p13_trim.trimmed_messages
                self._last_trim_result = _p13_trim
                
                print(
                    f"✂️ [Phase 13] BUDGET TRIM: Removed {_p13_trim.messages_removed} messages "
                    f"({_p13_trim.tokens_saved:,} tokens saved). "
                    f"Before: {_p13_trim.tokens_before:,} → After: {_p13_trim.tokens_after:,}"
                )
                
                if _p13_trim.fell_back_to_minimal:
                    print(f"⚠️ [Phase 13] MINIMAL FALLBACK: {_p13_trim.warning}")
            else:
                self._last_trim_result = None
                print(
                    f"📊 [Phase 13] Budget OK: {_p13_budget.total_input_tokens:,} / "
                    f"{_p13_budget.max_input_tokens:,} input tokens "
                    f"(headroom: {_p13_budget.headroom:,}, "
                    f"output reserved: {_p13_desired_output:,})"
                )
                
        except Exception as e:
            print(f"⚠️ [Phase 13] Budget check failed (non-fatal): {e}")
            self._last_budget_result = None
            self._last_trim_result = None
        
        request = LLMRequest(
            prompt=prompt,
            system_prompt=system_prompt,
            messages=[LLMMessage(**m) if isinstance(m, dict) else m for m in built_messages],
            temperature=temp_value,
            max_tokens=max_tokens_value,
            thinking_blocks=thinking_blocks,  # For Claude Continuity Rule
            force_tool_use=force_tool_use,
            disable_tools=disable_tools,
            no_fenced_code=no_fenced_code,
            image_attachments=image_attachments,  # Pass processed images
            session_id=(context.get("session_id") if isinstance(context, dict) else None),
        )
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 14: Attach thinking decision to request (Invariant D)
        # Provider helpers prefer request-level overrides over agent_params.
        # ════════════════════════════════════════════════════════════════
        if _p14_decision is not None:
            request.thinking_decision = _p14_decision
            if _p14_decision.enabled:
                request.thinking_enabled = True
                request.extended_thinking_enabled = True
                if _p14_decision.reasoning_effort:
                    request.reasoning_effort = _p14_decision.reasoning_effort
            else:
                request.thinking_enabled = False
                request.extended_thinking_enabled = False
        
        # Run sync call in executor
        start_time = datetime.now()
        loop = asyncio.get_event_loop()
        
        try:
            provider = self.config.provider_type
            
            if provider == LLMProvider.GOOGLE:
                from server.engine.providers.gemini import call_async as _gemini_call
                _provider_ctx = self._build_provider_context()
                response_text = await _gemini_call(request, _provider_ctx)
            elif provider == LLMProvider.ANTHROPIC:
                from server.engine.providers.anthropic import call_async as _claude_call
                _provider_ctx = self._build_provider_context()
                response_text = await _claude_call(request, _provider_ctx)
            elif provider == LLMProvider.XAI:
                from server.engine.providers.xai import call_async as _xai_call
                _provider_ctx = self._build_provider_context()
                response_text = await _xai_call(request, _provider_ctx)
            elif provider == LLMProvider.DEEPSEEK:
                # DeepSeek uses OpenAI-compatible API with reasoning_content support
                from server.engine.providers.openai_provider import call_async as _openai_call
                _provider_ctx = self._build_provider_context()
                response_text = await _openai_call(request, _provider_ctx)
            elif provider == LLMProvider.CLAUDE_CODE:
                # T10: Claude Agent SDK — autonomous agent loop with native tools
                from server.engine.providers.claude_code import call_async as _cc_call
                _provider_ctx = self._build_provider_context()
                response_text = await _cc_call(request, _provider_ctx)
            else:  # OpenAI
                from server.engine.providers.openai_provider import call_async as _openai_call
                _provider_ctx = self._build_provider_context()
                response_text = await _openai_call(request, _provider_ctx)
            
            duration_ms = int((datetime.now() - start_time).total_seconds() * 1000)
            
            # Handle both dict (GPT-5.1/5.2 native tools) and string returns
            if isinstance(response_text, dict):
                text_len = len(response_text.get("text", ""))
                print(f"✅ [LLM Bridge] Response received: {text_len} chars in {duration_ms}ms")
                print(f"📦 [LLM Response] Structured: {len(response_text.get('native_tool_calls', []))} native tool calls, finish_reason={response_text.get('finish_reason')}")
            else:
                print(f"✅ [LLM Bridge] Response received: {len(response_text)} chars in {duration_ms}ms")
            
            return response_text
            
        except Exception as e:
            print(f"❌ [LLM Bridge] Error calling LLM: {e}")
            raise RuntimeError(f"LLM call failed: {e}") from e
    
    def _get_user_rules(self) -> Optional[str]:
        """T7.1 Phase 2: Thin wrapper → prompt_builder.get_user_rules()."""
        from server.engine.prompt_builder import get_user_rules
        return get_user_rules(
            project_root=str(self.project_root) if self.project_root else None,
            relay_dir=str(self.relay_dir),
        )
    
    def _build_system_prompt(self, context: Dict[str, Any]) -> str:
        """T7.1 Phase 2: Thin wrapper → prompt_builder.build_llm_prompt().
        
        Orchestra supervisor bypass: if _system_prompt_override is set,
        skip V2 prompt compilation entirely and use the override as the
        sole system prompt. This prevents agent persona/roles/skills from
        polluting the supervisor doctrine.
        """
        # Orchestra supervisor: bypass V2 prompt, use doctrine directly
        if hasattr(self, '_system_prompt_override') and self._system_prompt_override:
            print(f"📋 [Phase 6] System prompt OVERRIDE active ({len(self._system_prompt_override)} chars) — V2 prompt bypassed")
            return self._system_prompt_override

        from server.engine.prompt_builder import build_llm_prompt, PromptBuilderConfig
        cfg = PromptBuilderConfig(
            agent_name=self.config.name,
            agent_id=self.config.id,
            agent_slug=getattr(self.config, 'slug', None) or self.config.id.lower().replace('-', '').replace('_', ''),
            provider=self.config.provider,
            model=self.config.model,
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file=self.chat_file,
            role_override=getattr(self, '_phase15_role_override', None),
            config_role_id=getattr(self.config, 'role_id', None),
            config_model_extra=getattr(self.config, 'model_extra', None),
            config_dict=self.config.__dict__,
            last_token_stats=self._last_token_stats,
            skill_watcher_version=getattr(self, '_skill_watcher_version', 0),
        )
        result = build_llm_prompt(cfg, context)
        # Store side-effect data back on bridge for observability
        self._current_prompt_version = result.prompt_version
        self._last_build_report = result.build_report
        self._last_injection_report = result.injection_report
        self._last_identity_report = (result.injection_report or {}).get("identity")
        self._last_base_prompt_tokens = result.base_prompt_tokens
        self._last_final_prompt_tokens = result.final_prompt_tokens
        self._last_base_prompt_over_budget = result.base_prompt_over_budget
        if result.last_role_error:
            self._last_role_error = result.last_role_error
        return result.prompt

    # T7.1 Phase 2 CLEANUP: _REMOVED_build_system_prompt deleted after smoke test.
    # All prompt logic now lives in prompt_builder.build_llm_prompt().

    # ---- dead code body removed (lines formerly here) ----
    def _build_messages(
        self,
        current_prompt: str,
        history: List[Dict],
        context: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, str]]:
        """Build message list from history + current prompt.
        
        ARCHITECTURAL MASKING: All assistant messages are sanitized to remove
        <thought> and <thinking> blocks. The AI sees clean history only.
        
        T1.5: Full history passed through. Context sizing is handled by:
        - T1.5 compaction pipeline (upstream, in routes.py)
        - Phase 13 Output Budget trimmer (downstream, in call_llm)
        Legacy Phase 1.2 [-10:] hard slice REMOVED — it was destroying context.
        """
        messages = []
        context = context or {}
        
        # T1.5: Full history passed through — context sizing handled by
        # T1.5 compaction pipeline (upstream) + Phase 13 Output Budget (downstream).
        # Legacy Phase 1.2 [-10:] hard slice REMOVED — it was destroying context.
        recent_history = list(history)
        
        # RC-3: Prune stale file blocks BEFORE processing
        recent_history, tokens_saved = self._prune_stale_file_blocks(recent_history)
        if tokens_saved > 0:
            print(f"💾 [Pruner] Estimated {tokens_saved:,} tokens saved by collapsing stale files")
        
        history_len = len(recent_history)
        
        # ════════════════════════════════════════════════════════════════
        # RC-1: WARM START - Find the index of the LAST assistant message
        # We preserve its <thought> block so the next agent knows the plan.
        # ════════════════════════════════════════════════════════════════
        last_assistant_idx = -1
        for idx in range(history_len - 1, -1, -1):
            role = recent_history[idx].get('role', 'user')
            if role in ('assistant', 'model'):
                last_assistant_idx = idx
                break
        
        
        # Cross-model identity: Get current LLM's display name for attribution comparison
        _current_agent_name = self.config.name if hasattr(self.config, 'name') else ''
        
        for i, msg in enumerate(recent_history):
            role = msg.get('role', 'user')
            content = msg.get('content', msg.get('text', ''))
            
            # ════════════════════════════════════════════════════════════════
            # HISTORICAL SANITIZER (The Ghost Filter)
            # ════════════════════════════════════════════════════════════════
            if role == 'user':
                ghost_signatures = [
                    "You are a helpful AI coding assistant",
                    "Use the native tool/function calling mechanism",
                    "TEAM RELAY",
                    "AUTHORITATIVE ROSTER"
                ]
                # Cast to string to handle list/dict content types
                content_str = str(content)
                if any(sig in content_str for sig in ghost_signatures):
                    print(f"👻 [LLM Bridge] GHOST EXORCISM: Removed Poisoned User Message")
                    continue

            # Calculate recency - last 8 messages are FULLY PRESERVED (pro IDE standard)
            is_recent = i >= (history_len - 8)

            if content:
                # Normalize role for different providers
                if role == 'model':
                    role = 'assistant'
                
                # Handle 'function'/'tool' roles for simulation compatibility
                if role in ('function', 'tool'):
                    # PHASE 6: SEMANTIC MEMORY - Tool Result Summarization
                    # If this tool result is "old" (not in current turn), replace with summary.
                    if not is_recent:
                        tool_name = "tool"
                        try:
                             # Try to extract tool name, handle string or dict content if needed
                             if isinstance(content, str) and content.strip().startswith('{'):
                                data = json.loads(content)
                                tool_name = data.get('tool', tool_name)
                        except Exception:
                             pass
                        
                        content = f"[System: Successfully executed {tool_name}. Use the current turn's tool results for the latest content.]"
                        # We convert to 'user' role for compatibility (most models handle System-in-User well)
                        role = 'user'
                        
                    # precise logic: only preserve 'function' role for Gemini Native (if recent)
                    elif self.config.provider_type != LLMProvider.GOOGLE:
                        try:
                            data = json.loads(content)
                            content = f"Tool '{data.get('tool')}' Output: {data.get('output')}"
                            role = 'user'
                        except Exception:
                            # Fallback if content isn't valid JSON 
                            role = 'user'
                
                # ═══════════════════════════════════════════════════════════
                # RC-1: WARM START - Last assistant keeps thoughts for relay
                # ═══════════════════════════════════════════════════════════
                if role == 'assistant':
                    if i == last_assistant_idx:
                        # WARM START: Preserve <thought> for immediate predecessor
                        # Only strip handoff tags to prevent re-triggering
                        content = re.sub(r'\[![\w-]+\]', '', content)
                        print(f"🔥 [WARM START] Preserving thoughts for last assistant (idx={i})")
                    else:
                        # SILENT HISTORY: Strip all thought blocks from older messages
                        content = sanitize_message_content(content)
                
                # ═══════════════════════════════════════════════════════════
                # CROSS-MODEL IDENTITY ATTRIBUTION
                # When an assistant message was produced by a DIFFERENT LLM
                # than the current one, prefix with a clear attribution tag
                # so the current LLM doesn't mistake it for its own prior
                # response. This prevents identity confusion when the user
                # switches between models (e.g., Gemini → Claude → GPT).
                # ═══════════════════════════════════════════════════════════
                if role == 'assistant' and _current_agent_name:
                    # BUG-HB-8: Check both 'sender' (legacy/flattened) and 'author'
                    # (saved by _save_ai_response_to_chat). Handoff chat histories
                    # bypass _flatten_chat_history_for_loop and only have 'author'.
                    msg_sender = msg.get('sender', '') or msg.get('author', '')
                    if msg_sender and msg_sender.lower() != 'user' and msg_sender != _current_agent_name:
                        content = f"[Previous response by {msg_sender}]:\n{content}"
                
                # PRO IDE: Token management via checkpoint system, NOT aggressive truncation
                # Last 8 messages are FULLY PRESERVED - only very old/huge messages get trimmed
                # REMOVED: 500 char limit was destroying handoffs and file reads
                if not is_recent and len(content) > 50000:
                    # Only truncate truly massive old messages (50k+ chars)
                    content = content[:50000] + "... [truncated - 50k limit for very old messages]"
                
                # Only add if there's still content after sanitization
                if content:
                    messages.append({"role": role, "content": content})
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.7 STEP 2.8: TURN-LOCAL CONTEXT INJECTION
        # Inject the current turn's accumulated responses so the AI can see
        # what it already thought/said. This fixes "Thought Amnesia" where
        # Gemini forgets "I should handoff" between consecutive LLM calls.
        # NOTE: These are NOT sanitized - we WANT the AI to see its thoughts.
        # ════════════════════════════════════════════════════════════════
        turn_context = context.get("turn_context", []) if context else []
        if turn_context:
            print(f"💉 [LLM Bridge] Injecting {len(turn_context)} turn-local messages (thought continuity)")
            for turn_msg in turn_context:
                # Add as assistant message with full content (including thoughts)
                messages.append({
                    "role": turn_msg.get("role", "assistant"),
                    "content": turn_msg.get("content", "")
                })
        
        # Add current prompt
        messages.append({"role": "user", "content": current_prompt})
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 06.1-B1: DUPLICATE TOOL RECAP REMOVAL
        # The loop prompt (_build_prompt) is now the authoritative recap source.
        # This bridge injection is DISABLED by default to prevent duplicate context.
        # Set feature flag 'p6_01_bridge_tool_recap' to True to re-enable (legacy).
        # ════════════════════════════════════════════════════════════════════════════
        enable_bridge_recap = context.get("feature_flags", {}).get("p6_01_bridge_tool_recap", False)
        
        if context.get("last_tool_result") and enable_bridge_recap:
            res = context["last_tool_result"]
            
            # FIX BUG-001: Ensure res is a dict before using .get()
            if hasattr(res, 'model_dump'):
                res = res.model_dump()
            elif hasattr(res, 'dict'):
                res = res.dict()
            elif not isinstance(res, dict):
                # Fallback purely for safety
                print(f"⚠️ [LLM Bridge] 'last_tool_result' is {type(res)}, converting manually")
                res = {
                    "tool": getattr(res, "tool", "unknown"),
                    "success": getattr(res, "success", False),
                    "output": getattr(res, "output", ""),
                    "error": getattr(res, "error", "")
                }
                
            status = "SUCCESS" if res.get("success") else "FAILURE"
            tool_name = res.get("tool", "unknown")
            output = res.get("output", "")
            error = res.get("error", "")
            
            # Construct a clear, structured note mimicking a tool output
            tool_msg = (
                f"SYSTEM NOTIFICATION: Previous Tool Execution Complete\n"
                f"Tool: {tool_name}\n"
                f"Status: {status}\n"
            )
            if output:
                # Truncate very long outputs to prevent context overflow, 
                # but keep enough for the AI to work with.
                trunc_output = output[:4000] + ("... [truncated]" if len(output) > 4000 else "")
                tool_msg += f"Output:\n{trunc_output}\n"
            if error:
                tool_msg += f"Error / Failure Message:\n{error}\n"
                
            # append as SYSTEM role to be authoritative
            messages.append({"role": "system", "content": tool_msg})
            print(f"💉 [LLM Bridge] Injected last_tool_result for {tool_name} ({len(tool_msg)} chars)")
        elif context.get("last_tool_result"):
            # Phase 06.1-B1: Log that we're skipping duplicate injection
            tool_name = context["last_tool_result"].get("tool", "unknown") if isinstance(context["last_tool_result"], dict) else "unknown"
            print(f"🚫 [Phase 06.1-B1] Skipping bridge tool recap for {tool_name} (loop prompt is authoritative)")
        
        # RC-1: Mid-Turn Nudge moved to _build_system_prompt (Tier 1)
        
        return messages
    
    def _update_accumulator(self, content_parts: List[Dict[str, Any]], delta_type: str, delta_chunk: str) -> None:
        """
        Stateful accumulator for streaming content parts.
        
        Merges partial chunks into a structured List[Dict] preserving temporal order.
        Handles:
        - "thought": Merges adjacent thought text.
        - "text": Merges adjacent message text.
        
        Args:
            content_parts: The list to update in-place.
            delta_type: 'thought' or 'text'.
            delta_chunk: The partial string to append.
        """
        if not delta_chunk:
            return

        # If list is empty, start a new part
        if not content_parts:
            content_parts.append({"type": delta_type, "text": delta_chunk})
            return

        last_part = content_parts[-1]
        
        # If types match, merge
        if last_part["type"] == delta_type:
            last_part["text"] += delta_chunk
        else:
            # Different type (e.g., thought -> text), start new part
            content_parts.append({"type": delta_type, "text": delta_chunk})

    def _stamp_thought_duration(self, content_parts: List[Dict[str, Any]], duration: float) -> None:
        """
        Stamp the last thought part with its duration.
        
        Called when thought_end is emitted to persist duration in content parts.
        
        Args:
            content_parts: The list of content parts to update in-place.
            duration: The thought duration in seconds.
        """
        if not content_parts:
            return
        
        # Find the last thought part and stamp it with duration
        for part in reversed(content_parts):
            if part.get("type") == "thought":
                part["duration"] = duration
                break


    # T7.1 Phase 3: Provider methods extracted to server/engine/providers/
    # _call_gemini_sync  -> providers/gemini.py
    # _call_claude_sync  -> providers/anthropic.py
    # _call_xai_sync     -> providers/xai.py
    # _call_openai_sync  -> providers/openai_provider.py + openai_chat.py + openai_tools.py

    def cleanup(self):
        """Cleanup resources."""
        self._executor.shutdown(wait=False)


# Factory functions for creating bridges and callbacks

def create_llm_bridge(
    agent_config: Union[AgentConfig, Dict[str, Any]],
    relay_dir: str,
    project_root: str,
    send_event: Optional[Callable[[str, Dict], None]] = None,
    chat_file: str = "default.json"
) -> LLMBridge:
    """
    Factory function to create an LLM Bridge.
    
    Args:
        agent_config: Agent configuration (dict or AgentConfig)
        relay_dir: Path to relay directory
        project_root: Path to project root
        send_event: Optional SSE event callback
        chat_file: Chat file for per-chat memory isolation (GHOST-9)
        
    Returns:
        Configured LLMBridge instance
    """
    return LLMBridge(
        agent_config=agent_config,
        relay_dir=relay_dir,
        project_root=project_root,
        send_event=send_event,
        chat_file=chat_file
    )


async def create_llm_callback(
    agent_config: Union[AgentConfig, Dict[str, Any]],
    relay_dir: str,
    project_root: str,
    send_event: Optional[Callable[[str, Dict], None]] = None,
    chat_history: Optional[List[Dict]] = None,
    chat_file: str = "default.json",
    prompt_context_overrides: Optional[Mapping[str, Any]] = None,
) -> Callable[[str, Dict[str, Any]], str]:
    """
    Create an async LLM callback for the AgentLoop.
    
    This is the main integration point with routes.py.
    
    Usage in routes.py:
        llm_callback = await create_llm_callback(agent_config, relay_dir, project_root, send_event, chat_history, chat_file)
        loop = create_agent_loop(session_id, llm_callback=llm_callback, ...)
    
    Args:
        agent_config: Agent configuration
        relay_dir: Path to relay directory
        project_root: Path to project root
        send_event: Optional SSE event callback
        chat_history: Previous messages in the conversation for AI memory
        chat_file: Chat file for per-chat memory isolation (GHOST-9)
        prompt_context_overrides: Request-scoped prompt context flags to merge into each bridge call
        
    Returns:
        Async callback function for AgentLoop
    """
    bridge = create_llm_bridge(agent_config, relay_dir, project_root, send_event, chat_file=chat_file)
    # T1.5 C2-Fix: Use a mutable container so mid-stream compaction can
    # swap the history without rebuilding the entire callback/bridge.
    # The list-in-list pattern ensures the closure always reads the latest ref.
    _history_ref = [chat_history or []]
    _prompt_context_overrides = dict(prompt_context_overrides or {})
    
    async def callback(prompt: str, context: Dict[str, Any]) -> str:
        """The actual callback that AgentLoop will invoke."""
        merged_context = dict(context or {})
        if _prompt_context_overrides:
            merged_context.update(_prompt_context_overrides)
        session_id = merged_context.get("session_id")
        if session_id:
            merged_context["session_id"] = session_id
        return await bridge.call_llm(prompt, merged_context, chat_history=_history_ref[0])
    
    def _update_history(new_history: List[Dict]) -> None:
        """Replace the chat history used by subsequent LLM calls.
        
        Called by routes.py after mid-stream compaction to ensure the
        next model call uses the compacted (not stale) history.
        """
        _history_ref[0] = new_history
    
    # Phase 9: Expose bridge reference for metrics collection
    callback._bridge = bridge
    # T1.5 C2-Fix: Expose history updater for mid-stream compaction
    callback._update_history = _update_history
    callback._prompt_context_overrides = dict(_prompt_context_overrides)
    
    return callback
# Export all public symbols
__all__ = [
    'LLMProvider',
    'LLMMessage',
    'LLMRequest',
    'LLMResponse',
    'AgentConfig',
    'LLMBridge',
    'create_llm_bridge',
    'create_llm_callback',
]
