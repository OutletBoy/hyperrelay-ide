"""
Cognitive Engine Loop for HyperRelay Agentic Core
==================================================
The "Brain" - An async event loop driven by cognitive pulses.
Replaces the legacy while/sleep autopilot with proper async state machine.

Author: HyperRelay Architect
Phase: 2 (The Brain - Recursive Cognitive Loop)
"""

import asyncio
import json
import re
from datetime import datetime
from typing import Optional, Dict, Any, List, Callable, Awaitable, Union, Set, Literal
from uuid import UUID, uuid4
from enum import Enum

from server.core import (
    AgentState,
    SessionSnapshot,
    ToolCall,
    ToolResult,
    SessionManager,
    get_session_manager,
    MAX_CHAIN_DEPTH,
    CodeInteractionTracker,
    create_code_tracker
)
from server.session_memory import SessionMemory, get_session_memory
from server.engine.relay_context import HandoffMetadata
from server.engine.circuit_breaker import (
    CircuitBreakerConfig, ToolLoopState, evaluate_tool_proposal,
    CircuitBreakerDecision, CircuitBreakerTrigger,
)
import hashlib
from dataclasses import dataclass
from server.engine.token_counter import estimate_tokens as _t15_estimate_tokens  # T1.5: Mid-stream token check
from server.engine.explicit_file_scope import apply_explicit_file_scope, filter_tool_results_history
from server.engine.context_engine import build_tool_recall

# ============================================================================
# PHASE 03.01.C: LOOP WATCHDOG - TOOL SIGNATURE
# ============================================================================
@dataclass(frozen=True)
class ToolSignature:
    """Immutable signature for a tool call (for loop detection)."""
    tool: str
    params_hash: str  # MD5 of normalized params

    @staticmethod
    def from_tool_call(tool_name: str, params: dict) -> 'ToolSignature':
        """Create signature from tool call."""
        # Normalize params for consistent hashing.
        # Must never throw on nested/unorderable types.
        try:
            params_str = json.dumps(params or {}, sort_keys=True, default=str)
        except Exception:
            params_str = str(params)
        params_hash = hashlib.md5(params_str.encode('utf-8')).hexdigest()[:8]
        return ToolSignature(tool=tool_name, params_hash=params_hash)

# ============================================================================
# PHASE 06.1-A1: STRUCTURED CONTEXT SIGNALS
# Replaces overloaded _error_context string with typed signal container.
# Separates errors from notices/warnings to prevent false failure messaging.
# ============================================================================

@dataclass
class ContextSignal:
    """
    Typed context signal for injecting into prompts.
    
    Kinds:
    - error: True failures (tool failed, ghost tool, watchdog stop)
    - warning: Non-fatal issues that may need attention
    - notice: Informational messages (tool already completed, proceed)
    - watchdog: Loop detection triggered
    """
    kind: Literal["error", "warning", "notice", "watchdog"]
    message: str
    code: str = ""  # Optional stable identifier for deduplication/filtering

# Phase 06.1-A1: Maximum signals retained (bounded to prevent prompt bloat)
MAX_CONTEXT_SIGNALS = 20

def _recall_payload_fields(recall_payload: Any) -> Dict[str, Any]:
    return {
        "summary": recall_payload.summary,
        "retrieval_text": recall_payload.retrieval_text,
        "importance": recall_payload.importance,
        "summary_struct": dict(recall_payload.summary_struct or {}),
    }

def _attach_recall_to_result(result: ToolResult, recall_fields: Dict[str, Any]) -> ToolResult:
    if not recall_fields:
        return result
    _metadata = dict(getattr(result, "metadata", None) or {})
    _metadata["recall"] = dict(recall_fields)
    return result.model_copy(update={"metadata": _metadata})

def _build_tool_recall_fields(
    *,
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    project_root: str,
    call_id: str,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        _recall_payload = build_tool_recall(
            tool_name=tool_name,
            params=params,
            result=result,
            project_root=project_root,
            call_id=call_id,
            status=status,
        )
        return _recall_payload_fields(_recall_payload)
    except Exception as _recall_err:
        print(f"⚠️ [T8.1] Failed to build tool recall for {tool_name}: {_recall_err}")
        return {}

# ============================================================================
# T1.4: SERVER-EXECUTED TOOLS (Provider-Side — NOT dispatched by loop)
# These tools are executed by the LLM provider's servers during streaming.
# Their tool_use/tool_result parts appear in content_parts for PERSISTENCE
# only. The loop must NEVER try to dispatch these as client-side tools.
# ============================================================================
_SERVER_EXECUTED_TOOLS = frozenset({
    "web_search",       # Anthropic native web search (server_tool_use)
})

# ============================================================================
# PHASE 8.4.7: THOUGHT LIMITS DISABLED (ANTIGRAVITY PARITY)
# Constraints removed to allow deep reasoning chains (e.g. O1/Claude 3.5)
# ============================================================================
MAX_CONSECUTIVE_THOUGHTS = 500      # Soft limit: effectively disabled
MAX_THOUGHT_HARD_LIMIT = 1000       # Hard limit: safety valve only for infinite loops


# ============================================================================
# PHASE 8.4.7 STEP 2.5: TOOL REPETITION GUARD - DISABLED
# This feature was removed because it caused agents to use write_file
# (full overwrite) when read_file was blocked, leading to data loss.
# Phase 9 will solve this properly with context management.
# ============================================================================


# ============================================================================
# PHASE 9.8.2: CONTENT TYPE SANITIZER
# Guarantees all items in content lists are proper dicts.
# Prevents "'ToolResult' object has no attribute 'get'" errors.
# ============================================================================
def _ensure_content_dict(item: Any) -> Optional[Dict[str, Any]]:
    """
    PHASE 9.8.2: Content Type Sanitizer
    
    Guarantees that any item going into content lists is a proper dict.
    Handles:
    - dict → pass through
    - Pydantic BaseModel (ToolResult, ToolCall, etc.) → .model_dump()
    - str → wrap in {"type": "text", "text": str}
    - None → skip (return None)
    - Other → skip with warning
    
    Returns:
        Dict if convertible, None if should be skipped
    """
    if item is None:
        return None
    
    if isinstance(item, dict):
        return item
    
    # Pydantic V2 models have .model_dump()
    if hasattr(item, 'model_dump'):
        try:
            converted = item.model_dump()
            print(f"🔄 [TypeSanitizer] Converted {type(item).__name__} via model_dump()")
            return converted
        except Exception as e:
            print(f"⚠️ [TypeSanitizer] Failed to convert {type(item).__name__}: {e}")
            return None
    
    # Pydantic V1 models have .dict()
    if hasattr(item, 'dict'):
        try:
            converted = item.dict()
            print(f"🔄 [TypeSanitizer] Converted {type(item).__name__} via dict()")
            return converted
        except Exception as e:
            print(f"⚠️ [TypeSanitizer] Failed to convert {type(item).__name__}: {e}")
            return None
    
    # String → wrap as text part
    if isinstance(item, str):
        return {"type": "text", "text": item}
    
    # Unknown type - log and skip
    print(f"⚠️ [TypeSanitizer] Skipping unknown type: {type(item).__name__}")
    return None


def _deduplicate_intros(fragments: list, agent_name: str = None) -> str:
    """
    PHASE 2.2: Deduplicate AI introductions when joining answer fragments.
    
    Problem: When AI calls tool and continues, each THINKING tick may start
    with "I am [Agent Name]..." leading to double/triple intros in final response.
    
    Solution: Keep only the FIRST intro, strip subsequent ones from other fragments.
    
    Args:
        fragments: List of text fragments to join
        agent_name: Optional agent name for targeted dedup (falls back to pattern matching)
    
    Returns:
        Joined text with only one introduction
    """
    if not fragments:
        return ""
    
    if len(fragments) == 1:
        return fragments[0]
    
    # Intro patterns to detect (case-insensitive)
    intro_patterns = [
        r"^I[''']?m\s+\w+",           # "I'm Agent", "Im Agent"
        r"^I\s+am\s+\w+",              # "I am Agent"
        r"^This\s+is\s+\w+",           # "This is Agent"
        r"^Hello[,!]?\s+I[''']?m",     # "Hello, I'm"
        r"^Hi[,!]?\s+I[''']?m",        # "Hi, I'm"
    ]
    
    # If agent_name provided, add specific patterns
    if agent_name:
        # Escape special regex chars in agent name
        safe_name = re.escape(agent_name)
        intro_patterns.extend([
            rf"^I[''']?m\s+{safe_name}",
            rf"^I\s+am\s+{safe_name}",
        ])
    
    # Compile patterns
    compiled_patterns = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in intro_patterns]
    
    def has_intro(text: str) -> bool:
        """Check if text starts with an intro pattern."""
        text_start = text.strip()[:100]  # Only check first 100 chars
        for pattern in compiled_patterns:
            if pattern.search(text_start):
                return True
        return False
    
    def strip_intro(text: str) -> str:
        """Strip the intro sentence from text, keep the rest."""
        text = text.strip()
        # Find first sentence ending (. ! or ? followed by space/newline)
        # that comes after an intro pattern
        # NOTE: Must check for ". " or ".\n" to avoid matching "GPT-5.2"
        for pattern in compiled_patterns:
            match = pattern.search(text[:150])
            if match:
                # Find the end of the intro sentence (period followed by space or newline)
                intro_end = match.end()
                remaining = text[intro_end:]
                # Look for sentence end: ". " or ".\n" or "! " or "? "
                sentence_end = None
                for i, char in enumerate(remaining):
                    if char in '.!?' and i + 1 < len(remaining):
                        next_char = remaining[i + 1]
                        if next_char in ' \n\t':
                            sentence_end = intro_end + i + 1
                            break
                    elif char == '\n':
                        sentence_end = intro_end + i + 1
                        break
                if sentence_end and sentence_end < len(text):
                    return text[sentence_end:].strip()
        return text
    
    # Process fragments
    result_parts = []
    intro_seen = False
    
    for i, fragment in enumerate(fragments):
        if not fragment or not fragment.strip():
            continue
        
        fragment = fragment.strip()
        
        if has_intro(fragment):
            if intro_seen:
                # Already have an intro - strip this one
                stripped = strip_intro(fragment)
                if stripped:
                    result_parts.append(stripped)
            else:
                # First intro - keep it
                intro_seen = True
                result_parts.append(fragment)
        else:
            # No intro - keep as is
            result_parts.append(fragment)
    
    return "\n\n".join(result_parts)


def _deduplicate_content_parts(parts: List[Dict[str, Any]], agent_name: str = None) -> List[Dict[str, Any]]:
    """
    PHASE 2.5: Deduplicate intros in Content Parts (Structured).
    """
    if not parts:
        return []
    
    # Reuse patterns from _deduplicate_intros logic (duplicated here for scope access)
    import re
    intro_patterns = [
        r"^I[''']?m\s+\w+",           # "I'm Agent", "Im Agent"
        r"^I\s+am\s+\w+",              # "I am Agent"
        r"^This\s+is\s+\w+",           # "This is Agent"
        r"^Hello[,!]?\s+I[''']?m",     # "Hello, I'm"
        r"^Hi[,!]?\s+I[''']?m",        # "Hi, I'm"
    ]
    if agent_name:
        safe_name = re.escape(agent_name)
        intro_patterns.extend([rf"^I[''']?m\s+{safe_name}", rf"^I\s+am\s+{safe_name}"])
    
    compiled_patterns = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in intro_patterns]

    def has_intro(text: str) -> bool:
        text_start = text.strip()[:100]
        for pattern in compiled_patterns:
            if pattern.search(text_start):
                return True
        return False
    
    def strip_intro(text: str) -> str:
        text = text.strip()
        for pattern in compiled_patterns:
            match = pattern.search(text[:150])
            if match:
                intro_end = match.end()
                remaining = text[intro_end:]
                sentence_end = None
                for i, char in enumerate(remaining):
                    if char in '.!?' and i + 1 < len(remaining):
                        next_char = remaining[i + 1]
                        if next_char in ' \n\t':
                            sentence_end = intro_end + i + 1
                            if sentence_end < len(text):
                                return text[sentence_end:].strip()
        return text

    has_seen_intro = False
    cleaned_parts = []
    
    for part in parts:
        # PHASE 9.8.2: Defensive guard - skip non-dict items
        if not isinstance(part, dict):
            print(f"⚠️ [Dedupe] Skipping non-dict in content parts: {type(part).__name__}")
            continue
        if part.get("type") == "text":
            text = part.get("text", "")
            if has_intro(text):
                if has_seen_intro:
                    # Strip
                    new_text = strip_intro(text)
                    # Don't modify original in place if we can avoid it, create copy
                    new_part = part.copy()
                    new_part["text"] = new_text
                    cleaned_parts.append(new_part)
                else:
                    has_seen_intro = True
                    cleaned_parts.append(part)
            else:
                cleaned_parts.append(part)
        else:
            cleaned_parts.append(part)
        
    return cleaned_parts


class TickResult(Enum):
    """Result of a single cognitive tick."""
    CONTINUE = "continue"       # More work to do, tick again
    COMPLETE = "complete"       # Task finished successfully
    AWAITING_USER = "awaiting"  # Needs user input (approval, message)
    ERROR = "error"             # Unrecoverable error
    MAX_DEPTH = "max_depth"     # Hit recursion limit
    HANDOFF = "handoff"         # Relay handoff to another agent
    COMPACT_NEEDED = "compact"  # T1.5: Mid-stream compaction needed (caller handles)


class LLMResponse:
    """Structured response from LLM inference."""
    def __init__(
        self,
        text: str = "",
        tool_calls: Optional[List[ToolCall]] = None,
        thinking: str = "",
        is_complete: bool = False,
        native_tool_calls: Optional[List[Dict[str, Any]]] = None,
        finish_reason: Optional[str] = None,
        thinking_blocks: Optional[List[Dict[str, Any]]] = None,
        content_parts: Optional[List[Dict[str, Any]]] = None
    ):
        self.text = text
        self.tool_calls = tool_calls or []
        self.thinking = thinking
        self.is_complete = is_complete  # True if no more action needed
        self.native_tool_calls = native_tool_calls or []  # Native API tool calls
        self.finish_reason = finish_reason  # API finish reason (for Gemini loop-breaker)
        # Phase 1.4: Anthropic Total Immersion - Thinking blocks for Continuity Rule
        # When Claude uses extended thinking + tools, these blocks must be passed back
        # to the API for the last assistant turn (2025 Tool Turn Rule)
        self.thinking_blocks = thinking_blocks or []
        # Phase 1.7: Content-Part Array (The Structured Ledger)
        self.content_parts = content_parts or []


class AgentLoop:
    """
    The Cognitive Engine - Main loop of the autonomous agent.
    
    Implements a state-driven async loop that:
    1. Receives user messages
    2. Calls LLM for inference (THINKING state)
    3. Executes tools (EXECUTING state)
    4. Observes results and decides next action (OBSERVING state)
    5. Recursively retries on errors (up to MAX_CHAIN_DEPTH)
    
    Usage:
        loop = AgentLoop(session_id)
        result = await loop.tick()
        while result == TickResult.CONTINUE:
            result = await loop.tick()
    """
    
    # Phase 29: File write tools removed — they now auto-execute into staging area
    # (safe, reversible via Confirm/Revert). delete_file stays (destructive).
    HIGH_RISK_TOOLS = {'delete_file', 'run_terminal', 'shell', 'memory_write', 'update_identity', 'learning_write', 'role_write', 'skill_write', 'workflow_write', 'rules_write', 'soul_write'}
    
    # Phase 29: Tools that route through staging (stage instead of writing to disk)
    STAGED_TOOLS = {'write_file', 'patch_file', 'create_file'}
    
    # Phase 17: Tools that ALWAYS require approval, even when auto_approve is enabled
    # Phase 17: memory_write, Phase 18: update_identity, Phase 19: learning_write, Phase 20: role_write
    # Phase 45: skill_write, workflow_write, rules_write, soul_write
    ALWAYS_APPROVAL_TOOLS = {'memory_write', 'update_identity', 'learning_write', 'role_write', 'skill_write', 'workflow_write', 'rules_write', 'soul_write'}
    
    # JSON tool call pattern for parsing LLM output
    TOOL_JSON_PATTERN = re.compile(
        r'\{[\s\n]*"tool"[\s\n]*:[\s\n]*"([^"]+)"[\s\n]*,[\s\n]*"params"[\s\n]*:[\s\n]*(\{[^}]*\})[\s\n]*\}',
        re.DOTALL
    )
    
    # Relay Handoff Pattern (Standardized)
    # re.MULTILINE: $ matches end-of-line, not just end-of-string.
    # This is critical for heartbeat mode where streaming token assembly
    # can displace [!slug] from the absolute end of text.
    RELAY_PATTERN = re.compile(r'\[!([a-zA-Z0-9_-]+)\]\s*$', re.IGNORECASE | re.MULTILINE)
    # Fallback: non-anchored pattern for garbled streaming where [!slug]
    # gets wedged mid-text due to token boundary issues.  Only used when
    # the primary anchored pattern finds nothing.
    RELAY_PATTERN_FALLBACK = re.compile(r'\[!([a-zA-Z0-9_-]+)\]', re.IGNORECASE)
    
    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 5.25: BOUNCER'S BLINDFOLD - Content-Type Isolation for Relay
    # Handoff tags inside <thought>, <thinking>, or code blocks are INVISIBLE.
    # This prevents unintended relays from AI's private reasoning leaking.
    # ════════════════════════════════════════════════════════════════════════════
    _THOUGHT_BLOCK_PATTERN = re.compile(r'<thought>.*?</thought>\s*', re.DOTALL | re.IGNORECASE)
    _THINKING_BLOCK_PATTERN = re.compile(r'<thinking>.*?</thinking>\s*', re.DOTALL | re.IGNORECASE)
    _CODE_BLOCK_PATTERN = re.compile(r'```[\s\S]*?```', re.DOTALL)
    
    @staticmethod
    def _sanitize_for_relay_scan(text: str) -> str:
        """
        Strip thought blocks, thinking blocks, and code blocks before scanning for relay tags.
        This is the Bouncer's Blindfold - handoff tags in private reasoning are invisible.
        """
        if not text:
            return text
        # Strip <thought>...</thought> blocks
        sanitized = AgentLoop._THOUGHT_BLOCK_PATTERN.sub('', text)
        # Strip <thinking>...</thinking> blocks (Anthropic native)
        sanitized = AgentLoop._THINKING_BLOCK_PATTERN.sub('', sanitized)
        # Strip code blocks (prevent matching tags in examples)
        sanitized = AgentLoop._CODE_BLOCK_PATTERN.sub('', sanitized)
        return sanitized.strip()
    
    def __init__(
        self,
        session_id: UUID,
        session_manager: Optional[SessionManager] = None,
        session_memory: Optional[SessionMemory] = None,
        llm_callback: Optional[Callable[[str, Dict], Awaitable[str]]] = None,
        tool_executor: Optional[Callable[[ToolCall], Awaitable[ToolResult]]] = None,
        on_state_change: Optional[Callable[[AgentState, str], None]] = None,
        on_thought: Optional[Callable[[str], None]] = None,
        send_event: Optional[Callable[[str, Dict], None]] = None,
        auto_approve: bool = False,
        project_root: Optional[str] = None,  # Phase 9.4.3: For relative path resolution
        feature_flags: Optional[Any] = None  # Phase 03.01.A: FeatureFlags instance
    ):
        """
        Initialize the cognitive loop.
        
        Args:
            session_id: UUID of the session to operate on
            session_manager: SessionManager instance (uses global if None)
            session_memory: SessionMemory instance (uses global if None)
            llm_callback: Async function to call LLM (prompt, context) -> response
            tool_executor: Async function to execute tools
            on_state_change: Callback when state changes
            on_thought: Callback for streaming thoughts
            send_event: Callback for emitting tool events (Pinpals Protocol)
            auto_approve: If True, skip TOOL_APPROVAL for high-risk tools
            project_root: Root directory for relative path resolution (Phase 9.4.3)
            feature_flags: FeatureFlags instance for Phase 03.01 controls
        """
        self.session_id = session_id
        self.session_manager = session_manager or get_session_manager()
        self.session_memory = session_memory or get_session_memory()
        self.llm_callback = llm_callback
        self.tool_executor = tool_executor
        self.on_state_change = on_state_change
        self.on_thought = on_thought
        self.send_event = send_event
        self.auto_approve = auto_approve
        self.project_root = project_root  # Phase 9.4.3
        self._feature_flags = feature_flags  # Phase 03.01.A
        self._checkpoint_orchestrator = None  # T1.5: Set via set_orchestrator()
        
        # Internal state
        self._current_context: Dict[str, Any] = {}
        self._pending_response: Optional[LLMResponse] = None
        # Phase 06.1-A1: Structured context signals (replaces _error_context)
        self._context_signals: List[ContextSignal] = []
        
        # Phase 9.4: Code Interaction Tracker
        # Tracks files viewed/edited to inject into prompts
        self._code_tracker = create_code_tracker(str(session_id), project_root=project_root)
        self.handoff_slug: Optional[str] = None # Stores target agent slug for handoffs
        self.deferred_handoff_slug: Optional[str] = None # Deferred handoff (Work & Delegate pattern)
        self.current_agent_slug: Optional[str] = None # Current agent slug for self-handoff detection
        self.current_agent_name: Optional[str] = None # Current agent display name
        self.current_agent_id: Optional[str] = None   # Current agent ID
        self.original_user_request: Optional[str] = None # The user's original message that started the chain
        self.relay_enabled: bool = True  # PHASE 35.6: Control relay instructions in system prompt
        self._ignored_handoff_tags: List[str] = []  # Prompt 3: Persistable record when relay is disabled but tags appear
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 06.1-D: SERVER-AUTHORITATIVE RELAY INTRODUCTION LEDGER
        # Tracks which agents have completed their introduction in this session.
        # This prevents identity confusion and duplicate introductions.
        # Key: agent slug, Value: introduction metadata (timestamp, partial flag)
        # ════════════════════════════════════════════════════════════════════════════
        self._introduced_agents: Dict[str, Dict[str, Any]] = {}
        self.prompt_version: Optional[str] = None  # Phase 5: Prompt build mode (v1, v1_slim)
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 11: CIRCUIT BREAKER — Centralized Loop + Stall Detection
        # All thresholds are in CircuitBreakerConfig. All mutable state is in
        # ToolLoopState. Detection logic lives in circuit_breaker.py.
        # BUG-15.4: In auto_approve mode (Heartbeat/Auto), DISABLE L1 and L2
        # count-based limits entirely. Windsurf and Antigravity do NOT have
        # per-tool numeric caps — they rely on behavioral loop detection (exact
        # same tool + exact same args repeated). A model updating its checklist
        # 10 times during a 50-step refactor is normal, not a loop. Only L3
        # (pattern loop) and stall detection remain active in auto mode.
        # ════════════════════════════════════════════════════════════════════════════
        if self.auto_approve:
            self._cb_config = CircuitBreakerConfig(
                disable_count_limits=True,     # No L1/L2 numeric caps
                pattern_cycle_threshold=3,     # L3: require 3 full cycles (default 2)
                stall_threshold=10,            # Stall: more patient (default 6)
                max_workflow_length=20,        # Longer rolling window (default 12)
            )
        else:
            self._cb_config = CircuitBreakerConfig()
        self._cb_state = ToolLoopState()
        
        # Aggregated user-facing text across THINKING ticks (excludes <thought>
        # blocks and raw JSON tool call payloads). This is used to build a
        # clean final last_response for chat history so that the user does not
        # lose the explanation when the run completes or a circuit breaker
        # fires.
        self._answer_fragments: List[str] = []
        
        # Phase 1.4: Anthropic Total Immersion - Continuity Rule
        # When Claude uses extended thinking + tools, thinking blocks must be
        # preserved and passed back to the API for the last assistant turn
        # (2025 Tool Turn Rule). This prevents tool execution failures.
        # Phase 1.4: Anthropic Total Immersion - Continuity Rule
        # When Claude uses extended thinking + tools, thinking blocks must be
        # preserved and passed back to the API for the last assistant turn
        # (2025 Tool Turn Rule). This prevents tool execution failures.
        self._last_thinking_blocks: List[Dict[str, Any]] = []
        self._last_finish_reason: Optional[str] = None  # Orchestra V2: Captured for truncation detection (G11)
        
        # Phase 1.7.1: Content-Part Accumulator
        # Accumulate all content parts across multiple ticks to form the full structured response
        self.content_parts: List[Dict[str, Any]] = []
        self._content_part_fragments: List[Dict[str, Any]] = [] # Fix for missing attr
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 3: ARTIFACT RE-INJECTION EXCLUSION
        # ════════════════════════════════════════════════════════════════════════════
        # Tracks artifact paths created/updated during the current cognitive turn.
        # These are excluded from artifact injection to prevent same-turn echo loops.
        # Reset at the start of each new user run (AgentLoop.start).
        # ════════════════════════════════════════════════════════════════════════════
        self._exclude_artifact_paths: Set[str] = set()
        
        # PHASE 9.4.7: Ghost Tool Loop Prevention
        # Track detected ghost tools to prevent infinite retry loops
        self._detected_ghost_tools: set = set()  # Set of tool_use IDs we've already seen
        self._ghost_tool_retry_count: int = 0    # Counter for ghost tool retry attempts
        
        # PHASE 9.9.4: Empty Response Loop Prevention
        # Track consecutive empty responses to prevent infinite nudge loops
        # (commonly caused by Claude API issues with malformed messages)
        self._empty_response_count: int = 0
        self._max_empty_responses: int = 5  # Max retries before graceful exit

        # Phase 5 Circuit Breaker: Text-as-Tool Detection
        # Counts LLM responses where tool-call JSON is emitted as plain text
        # instead of structured tool_use blocks (Gemini 3 Flash degeneration).
        self._text_as_tool_count: int = 0
        self._max_text_as_tool: int = 3  # Force COMPLETE after this many

        # LOOP FIX: Track completed operations for proactive task completion detection
        # Maps operation type to set of paths/identifiers that have succeeded
        # PHASE 03.01.A: Expanded to include artifact tools
        self._completed_operations: Dict[str, set] = {
            # File operations
            'read_file': set(),
            'write_file': set(),
            'patch_file': set(),
            'create_file': set(),
            # Artifact operations (Phase 03.01.A)
            'read_artifact': set(),
            'list_artifacts': set(),
            'create_artifact': set(),
            'update_artifact': set(),
            'todo_write': set(),
            # Meta operations (never satisfy completion alone)
            'set_task_boundary': set(),
            'remember': set(),
            'recall': set(),
            'forget': set(),
            # Other operations
            'run_terminal': set(),
            'search': set()
        }
        # PHASE 5.14: Semantic duplicate detection - hash of full operation (tool + all params)
        # Only blocks if EXACT same operation was already done (different patches to same file ALLOWED)
        self._completed_operation_hashes: set = set()
        # User's original request - used to detect when task is complete
        # Restore from session if available (for approval flow resumption)
        self._original_request: str = ""
        try:
            session = self.session_manager.get_session(session_id)
            if session and session.last_user_message:
                self._original_request = session.last_user_message
        except Exception:
            pass  # Session might not exist yet
        
        # LOOP FIX: Store last executed tool info (pending_tool is cleared before _tick_observing)
        self._last_executed_tool_name: str = ""
        self._last_executed_tool_params: Dict = {}
        
        # LOOP FIX: Flag to request final response from LLM (no more tools allowed)
        self._awaiting_final_response: bool = False
        
        # PHASE 40: META-TOOL LOOP DETECTION
        # Tracks consecutive completion-check passes where only meta/admin tools
        # were called (set_task_boundary, remember, recall, forget) with no real
        # work (file reads/writes, terminal, search, images).
        # After 2 consecutive meta-only passes, forces final text response.
        self._meta_only_check_count: int = 0
        
        # PHASE 8.4.7: Thought Loop Prevention
        # Tracks consecutive thought-only responses (no text, no tools)
        self._consecutive_thought_count: int = 0

        # BUG-15: AUTONOMOUS CONTINUATION COUNTER
        # In heartbeat/auto mode, tracks how many times we've auto-continued
        # within a single turn when the model stops prematurely.
        # Reset at the start of each turn via start().
        self._auto_continuation_count: int = 0
        self._MAX_AUTO_CONTINUATIONS: int = 5
        
        # PHASE 8.4.7 STEP 2.5: Tool Repetition Guard - DISABLED
        # (Removed - caused agents to overwrite files when blocked)
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.7 STEP 2.8: TURN-LOCAL CONTEXT BUFFER
        # Accumulates AI responses within a single turn so the next LLM call
        # can see what the agent already thought/said. Cleared on handoff/complete.
        # This fixes "Thought Amnesia" where Gemini forgets its own thoughts.
        # ════════════════════════════════════════════════════════════════
        self._turn_context_buffer: List[Dict[str, Any]] = []
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 03.01.C: LOOP WATCHDOG STATE
        # Rolling window of recent tool signatures for pathological loop detection
        # ════════════════════════════════════════════════════════════════
        self._tool_signature_window: List[ToolSignature] = []
        self._watchdog_window_size: int = 10  # Rolling window size
        self._watchdog_repeat_threshold: int = 4  # Same signature N times = trigger
        self._watchdog_oscillation_threshold: int = 3  # A-B-A-B pattern N times = trigger
        self._watchdog_triggered: bool = False

    def set_orchestrator(self, orchestrator) -> None:
        """
        T1.5: Attach a CheckpointOrchestrator for mid-stream compaction.
        
        Called by routes.py after creating the AgentLoop, before starting ticks.
        The orchestrator's token_monitor._baseline_snapshot must be set to the
        chat history token count BEFORE the loop starts, so mid-stream checks
        can compute: total = baseline + fragment_growth.
        
        Args:
            orchestrator: CheckpointOrchestrator instance (or None to disable).
        """
        self._checkpoint_orchestrator = orchestrator

    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 11: Backward-compatibility aliases for circuit breaker state.
    # Existing code references self._tool_call_history, self._global_tool_history,
    # and self._workflow_sequence directly (e.g., .clear(), [] access).
    # These properties delegate to the ToolLoopState owned by the circuit breaker.
    # ════════════════════════════════════════════════════════════════════════════
    @property
    def _tool_call_history(self) -> Dict[str, int]:
        return self._cb_state.per_cycle_counts

    @_tool_call_history.setter
    def _tool_call_history(self, value: Dict[str, int]) -> None:
        self._cb_state.per_cycle_counts = value

    @property
    def _global_tool_history(self) -> Dict[str, int]:
        return self._cb_state.global_counts

    @_global_tool_history.setter
    def _global_tool_history(self, value: Dict[str, int]) -> None:
        self._cb_state.global_counts = value

    @property
    def _workflow_sequence(self) -> list:
        return self._cb_state.workflow_sequence

    @_workflow_sequence.setter
    def _workflow_sequence(self, value: list) -> None:
        self._cb_state.workflow_sequence = value

    @property
    def _max_repeated_tool_calls(self) -> int:
        return self._cb_config.max_repeated_tool_calls

    @property
    def _pattern_cycle_threshold(self) -> int:
        return self._cb_config.pattern_cycle_threshold

    @property
    def _min_pattern_length(self) -> int:
        return self._cb_config.min_pattern_length

    @property
    def _max_workflow_length(self) -> int:
        return self._cb_config.max_workflow_length

    @property
    def current_state(self) -> AgentState:
        """Get current session state safely."""
        try:
             session = self.session_manager.get_session(self.session_id)
             return session.current_state if session else AgentState.IDLE
        except Exception:
             return AgentState.IDLE
    
    def _get_session(self) -> SessionSnapshot:
        """Get current session state."""
        session = self.session_manager.get_session(self.session_id)
        if not session:
            raise ValueError(f"Session {self.session_id} not found")
        return session
    
    def _transition(self, new_state: AgentState, reason: str, metadata: Optional[Dict] = None) -> SessionSnapshot:
        """Transition session to new state."""
        session = self.session_manager.transition_to(
            self.session_id, 
            new_state, 
            reason,
            metadata=metadata
        )
        if self.on_state_change:
            self.on_state_change(new_state, reason)
        return session
    
    def _emit_thought(self, thought: str) -> None:
        """Emit a thought for streaming to UI."""
        if self.on_thought:
            self.on_thought(thought)
    
    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 06.1-A1: STRUCTURED CONTEXT SIGNAL MANAGEMENT
    # ════════════════════════════════════════════════════════════════════════════
    def _add_context_signal(
        self, 
        kind: Literal["error", "warning", "notice", "watchdog"], 
        message: str, 
        code: str = ""
    ) -> None:
        """
        Add a typed context signal with bounded retention.
        
        Args:
            kind: Signal type - 'error', 'warning', 'notice', or 'watchdog'
            message: Human-readable message for the LLM
            code: Optional stable identifier for deduplication
        """
        signal = ContextSignal(kind=kind, message=message, code=code)
        self._context_signals.append(signal)
        
        # Enforce bounded retention (keep most recent N signals)
        if len(self._context_signals) > MAX_CONTEXT_SIGNALS:
            self._context_signals = self._context_signals[-MAX_CONTEXT_SIGNALS:]
        
        print(f"📌 [Signal] Added {kind.upper()}: {message[:80]}{'...' if len(message) > 80 else ''}")
    
    def _clear_context_signals(self, kinds: Optional[List[str]] = None) -> None:
        """
        Clear context signals, optionally filtered by kind.
        
        Args:
            kinds: If provided, only clear signals of these kinds.
                   If None, clear ALL signals.
        """
        if kinds is None:
            cleared_count = len(self._context_signals)
            self._context_signals = []
            if cleared_count > 0:
                print(f"🧹 [Signal] Cleared all {cleared_count} signals")
        else:
            original_count = len(self._context_signals)
            self._context_signals = [s for s in self._context_signals if s.kind not in kinds]
            cleared_count = original_count - len(self._context_signals)
            if cleared_count > 0:
                print(f"🧹 [Signal] Cleared {cleared_count} signals of kinds: {kinds}")
    
    def _has_error_signals(self) -> bool:
        """Check if there are any error-kind signals (semantic gating)."""
        return any(s.kind == "error" for s in self._context_signals)
    
    # ════════════════════════════════════════════════════════════════════════════
    # PHASE 06.1-D: RELAY INTRODUCTION LEDGER MANAGEMENT
    # ════════════════════════════════════════════════════════════════════════════
    def _mark_agent_introduced(self, agent_slug: str, partial: bool = False) -> None:
        """
        Mark an agent as having completed (or started) their introduction.
        
        Args:
            agent_slug: The agent's unique identifier
            partial: True if the introduction was interrupted (user stop, error)
        """
        from datetime import datetime
        self._introduced_agents[agent_slug] = {
            "introduced_at": datetime.now().isoformat(),
            "partial": partial,
            "agent_name": self.current_agent_name
        }
        status = "partial" if partial else "complete"
        print(f"📋 [Phase 06.1-D] Agent '{agent_slug}' marked as introduced ({status})")
    
    def _is_agent_introduced(self, agent_slug: str) -> bool:
        """
        Check if an agent has already been introduced in this session.
        
        Args:
            agent_slug: The agent's unique identifier
            
        Returns:
            True if the agent has completed a full introduction
        """
        entry = self._introduced_agents.get(agent_slug)
        if entry is None:
            return False
        # Only count as introduced if it wasn't a partial/interrupted intro
        return not entry.get("partial", False)
    
    def _get_introduction_status(self) -> Dict[str, Any]:
        """
        Get the current introduction status for context injection.
        
        Returns:
            Dict with introduced agents list and current agent status
        """
        return {
            "introduced_agents": list(self._introduced_agents.keys()),
            "current_agent_introduced": self._is_agent_introduced(self.current_agent_slug or ""),
            "ledger": self._introduced_agents
        }
    
    def _build_signal_context(self) -> Dict[str, str]:
        """
        Build context dict entries from signals (for _build_context).
        
        Returns:
            Dict with 'error_context' and 'notice_context' keys as appropriate.
        """
        result = {}
        
        # Collect error-kind signals
        error_msgs = [s.message for s in self._context_signals if s.kind == "error"]
        if error_msgs:
            result["error_context"] = "\n".join(error_msgs)
        
        # Collect non-error signals (notice, warning, watchdog)
        notice_msgs = [s.message for s in self._context_signals if s.kind in ("notice", "warning", "watchdog")]
        if notice_msgs:
            result["notice_context"] = "\n".join(notice_msgs)
        
        return result
    # ════════════════════════════════════════════════════════════════════════════
    
    def _finalize_response(self, context: str = "") -> None:
        """
        RC-3: Guaranteed Response Capture.
        Ensure accumulated content is saved to session before any terminal return.
        
        This prevents the race condition where streamed content is lost because
        the tick loop exits before set_last_response is called.
        
        Args:
            context: Optional context string for logging
        """
        if self._content_part_fragments:
            cleaned_parts = _deduplicate_content_parts(self._content_part_fragments)
            self.session_manager.set_last_response(self.session_id, cleaned_parts)
            print(f"💾 [RC-3] Finalized {len(cleaned_parts)} content parts ({context})")
        elif self._answer_fragments:
            combined = "\n".join(self._answer_fragments)
            self.session_manager.set_last_response(self.session_id, combined)
            print(f"💾 [RC-3] Finalized {len(combined)} chars from answer fragments ({context})")
        else:
            print(f"⚠️ [RC-3] No content to finalize ({context})")
    
    def _get_tool_signature(self, tool_call: ToolCall) -> str:
        """Generate a signature for tool-loop detection."""
        tool_name = getattr(tool_call, 'tool', None) or ""
        params = getattr(tool_call, 'params', None) or {}

        if tool_name == "set_task_boundary" and isinstance(params, dict):
            boundary = str(
                params.get('task_name')
                or params.get('name')
                or params.get('task')
                or ""
            ).strip()
            return f"set_task_boundary:{boundary}"

        if tool_name in ("create_artifact", "update_artifact", "todo_write") and isinstance(params, dict):
            artifact_type = str(params.get('type') or "").strip()
            title = str(params.get('title') or "").strip()
            return f"{tool_name}:{artifact_type}:{title}"

        # Phase 11: Normalize params for stable signatures
        if isinstance(params, dict):
            normalized = dict(params)
            # Normalize path-like params (backslash → forward slash, strip trailing)
            for path_key in ('path', 'file', 'file_path', 'directory'):
                if path_key in normalized and isinstance(normalized[path_key], str):
                    normalized[path_key] = normalized[path_key].replace('\\', '/').rstrip('/')
            # Truncate long command params (run_terminal stability)
            if tool_name == "run_terminal" and 'command' in normalized:
                cmd = normalized.get('command', '')
                if isinstance(cmd, str) and len(cmd) > 200:
                    normalized['command'] = cmd[:200]
            params_str = json.dumps(normalized, sort_keys=True, default=str)
        else:
            params_str = json.dumps(params, sort_keys=True, default=str)
        return f"{tool_name}:{params_str}"
    
    def _detect_pattern_loop(self, new_signature: str) -> bool:
        """
        Detect if this tool would complete a repeating workflow pattern.
        
        Requires N FULL pattern cycles (default 4) before flagging as a loop.
        This allows verification and iterative workflows while catching true loops.
        
        Example (loop detected after 4 cycles):
        - Sequence: [read:a, write:b] × 4 times
        - New tool: read:a (would start 5th cycle)
        - Result: LOOP detected
        
        Example (NOT a loop):
        - Sequence: [read:a, write:b] × 3 times
        - New tool: read:a (only 3 cycles, could be iterative refinement)
        - Result: OK, allow to proceed
        """
        threshold = self._pattern_cycle_threshold
        
        # Try different pattern lengths (2, 3, 4 tools, etc.)
        for pattern_len in range(self._min_pattern_length, min(4, len(self._workflow_sequence) // threshold + 1)):
            # Need at least N full cycles to confirm it's truly looping
            min_history_needed = pattern_len * threshold
            
            if len(self._workflow_sequence) < min_history_needed:
                continue  # Not enough history for this pattern length
            
            # Extract the last N cycles
            cycles = []
            for i in range(threshold):
                start_idx = -(pattern_len * (i + 1))
                end_idx = -(pattern_len * i) if i > 0 else None
                cycle = self._workflow_sequence[start_idx:end_idx]
                cycles.append(cycle)
            
            # Check if ALL cycles match EXACTLY (same tools, same params)
            if len(set(tuple(c) for c in cycles)) == 1:
                # All cycles identical! Check if new tool would start next cycle
                if new_signature == cycles[0][0]:
                    pattern_tools = [s.split(':')[0] for s in cycles[0]]
                    print(f"⚠️ [Loop Detection] Pattern repeated {threshold}x, stopping: {pattern_tools}")
                    return True
        
        # No loop - safe to add
        self._workflow_sequence.append(new_signature)
        
        # Trim sequence to max length
        if len(self._workflow_sequence) > self._max_workflow_length:
            self._workflow_sequence.pop(0)
        
        return False
    
    def _check_loop_watchdog(self, tool_name: str, params: dict) -> bool:
        """
        PHASE 03.01.C: Check if tool call triggers loop watchdog.
        
        Returns True if watchdog triggers (should stop).
        Only active when p3_01_loop_watchdog flag is enabled.
        """
        if not self._feature_flags or not self._feature_flags.get("p3_01_loop_watchdog"):
            return False
        
        sig = ToolSignature.from_tool_call(tool_name, params)
        self._tool_signature_window.append(sig)
        
        # Trim window
        if len(self._tool_signature_window) > self._watchdog_window_size:
            self._tool_signature_window.pop(0)
        
        window = self._tool_signature_window
        
        # Check 1: Same signature repeated N times consecutively
        if len(window) >= self._watchdog_repeat_threshold:
            last_n = window[-self._watchdog_repeat_threshold:]
            if len(set(last_n)) == 1:
                print(f"[Loop Watchdog] TRIGGERED: Same tool repeated {self._watchdog_repeat_threshold}x: {sig.tool}")
                return True
        
        # Check 2: Oscillation pattern (A-B-A-B)
        if len(window) >= self._watchdog_oscillation_threshold * 2:
            # Check last 2*N for alternating pattern
            last_2n = window[-(self._watchdog_oscillation_threshold * 2):]
            even_sigs = set(last_2n[::2])
            odd_sigs = set(last_2n[1::2])
            
            if len(even_sigs) == 1 and len(odd_sigs) == 1 and even_sigs != odd_sigs:
                print(f"[Loop Watchdog] TRIGGERED: Oscillation detected: {list(even_sigs)[0].tool} <-> {list(odd_sigs)[0].tool}")
                return True
        
        return False

    def _is_explicit_continuation_request(self, request_text: str) -> bool:
        if not request_text:
            return False

        msg = request_text.strip().lower()
        msg = re.sub(r"\s+", " ", msg)
        msg = msg.strip(" \t\r\n.!?")

        if msg in {"continue", "keep going", "go on", "carry on", "proceed", "next", "more"}:
            return True
        if msg in {"dont stop", "don't stop"}:
            return True
        if re.fullmatch(r"(continue|keep going|go on|carry on|proceed)( please)?", msg):
            return True
        if re.fullmatch(r"(dont stop|don't stop)( please)?", msg):
            return True

        return False
    
    def _detect_task_complete(self) -> bool:
        """
        Proactively detect if the user's task appears complete.
        
        This is the ROOT CAUSE FIX for the Gemini loop bug.
        Instead of asking Gemini "is there more work?" (which it ignores),
        we analyze the completed operations against the original request.
        
        Returns True if the task appears complete and we should go to IDLE.
        """
        request_lower = self._original_request.lower()
        
        # ════════════════════════════════════════════════════════════════════
        # PHASE 9.9.1: CONTINUATION INTENT DETECTION
        # If user explicitly says "continue", "keep going", etc., DO NOT
        # force completion. The user is signaling there's MORE work to do.
        # This fixes the "Zombie Lock" bug where patches get blocked mid-task.
        # ════════════════════════════════════════════════════════════════════
        if self._is_explicit_continuation_request(self._original_request):
            print(f"🔄 [Task Continue] User requested continuation - skipping completion detection")
            return False
        
        # Count completed operations (legacy behavior)
        reads = len(self._completed_operations.get('read_file', set()))
        writes = len(self._completed_operations.get('write_file', set())) + len(self._completed_operations.get('create_file', set()))
        patches = len(self._completed_operations.get('patch_file', set()))
        terminals = len(self._completed_operations.get('run_terminal', set()))
        searches = len(self._completed_operations.get('search', set()))
        # PHASE 06.1: Track image generation in completion detection
        images = len(self._completed_operations.get('generate_image', set()))
        
        artifact_reads = 0
        artifact_writes = 0
        v2_enabled = bool(self._feature_flags and self._feature_flags.get("p3_01_completion_accounting_v2"))
        if v2_enabled:
            artifact_reads = len(self._completed_operations.get('read_artifact', set())) + len(self._completed_operations.get('list_artifacts', set()))
            artifact_writes = len(self._completed_operations.get('create_artifact', set())) + len(self._completed_operations.get('update_artifact', set())) + len(self._completed_operations.get('todo_write', set()))
        
        total_ops = reads + writes + patches + terminals + searches + images
        if v2_enabled:
            total_ops += artifact_reads + artifact_writes
        
        # If no operations completed, not done yet
        if total_ops == 0:
            return False
        
        # ════════════════════════════════════════════════════════════════════════
        # PHASE 03.01.B: ARTIFACT-AWARE COMPLETION (FLAGGED)
        # Only include artifact operations in completion logic when enabled.
        # ════════════════════════════════════════════════════════════════════════
        if v2_enabled:
            total_reads = reads + artifact_reads
            total_writes = writes + patches + artifact_writes
            
            artifact_intent_keywords = [
                'create a plan', 'make a plan', 'create plan', 'make plan',
                'create a task', 'make a task', 'create task', 'make task',
                'create a walkthrough', 'make a walkthrough', 'create walkthrough',
                'create an artifact', 'make an artifact', 'create artifact',
                'todo list', 'checklist', 'implementation plan'
            ]
            has_artifact_intent = any(kw in request_lower for kw in artifact_intent_keywords)
            
            if has_artifact_intent and artifact_writes >= 1:
                print(f"[Phase 03.01.B] Artifact intent detected + artifact created -> task complete")
                return True
            
            # Use artifact-aware totals when the flag is enabled
            if total_reads >= 5 or total_writes >= 5:
                print(f"[Task Complete] Many operations detected ({total_reads}r/{total_writes}w) - forcing completion")
                return True
        
        # ════════════════════════════════════════════════════════════════════════
        # PHASE 9.9.2: TRUST THE LLM - DISABLED AGGRESSIVE PATTERNS
        # These patterns were causing the "Zombie Lock" bug by forcing completion
        # after just 1-2 operations. Modern LLMs know when they're done via
        # finish_reason. We should only intervene as a safety net for true loops.
        # ════════════════════════════════════════════════════════════════════════
        
        # PATTERN 4: RELAXED - Only trigger after MANY repeated operations
        # Raised from 2 to 5 to allow verification reads and iterative patches
        if reads >= 5 or writes >= 5 or patches >= 5:
            print(f"✅ [Task Complete] Many repeated operations detected ({reads}r/{writes}w/{patches}p) - forcing completion")
            return True
        
        # PATTERN 5: Terminal command executed - but only if request was ABOUT running commands
        # Discovery commands (dir, find, ls, grep, search) are NOT task completion
        if terminals >= 1:
            # Only consider complete if user asked to run/execute something
            run_keywords = ['run', 'execute', 'start', 'launch', 'script', 'build', 'compile', 'install', 'deploy']
            if any(kw in request_lower for kw in run_keywords):
                print(f"[Task Complete] Terminal command executed (user requested execution)")
                return True
            # Otherwise, terminal was likely just for discovery - don't force completion
            print(f"[Info] Terminal command executed but not treating as task complete (discovery mode)")
        
        # ════════════════════════════════════════════════════════════════════════
        # PHASE 9.9.9: META-TOOL LOOP DETECTION
        # If the agent keeps calling set_task_boundary or update_artifact without
        # doing actual work (reads/writes), it's stuck in a meta-loop.
        # ════════════════════════════════════════════════════════════════════════
        meta_ops = len(self._completed_operations.get('set_task_boundary', set())) + \
                   len(self._completed_operations.get('update_artifact', set()))
        actual_work = reads + writes + patches + images
        
        if meta_ops >= 3 and actual_work == 0:
            print(f"🔄 [Task Complete] Meta-tool loop detected ({meta_ops} meta ops, {actual_work} actual work) - forcing completion")
            return True
        
        if meta_ops >= 5:
            print(f"🔄 [Task Complete] Excessive meta operations ({meta_ops}) - forcing completion")
            return True
        
        # Not complete - let loop continue (but safeguards will catch real loops)
        return False
    
    def _build_completion_summary(self) -> str:
        """Build a summary of what was accomplished."""
        parts = []
        
        reads = self._completed_operations.get('read_file', set())
        writes = self._completed_operations.get('write_file', set())
        creates = self._completed_operations.get('create_file', set())
        patches = self._completed_operations.get('patch_file', set())
        terminals = self._completed_operations.get('run_terminal', set())
        
        if reads:
            parts.append(f"✅ Read: {', '.join(reads)}")
        if writes:
            parts.append(f"✅ Wrote: {', '.join(writes)}")
        if creates:
            parts.append(f"✅ Created: {', '.join(creates)}")
        if patches:
            parts.append(f"✅ Patched: {', '.join(patches)}")
        if terminals:
            parts.append(f"✅ Executed: {len(terminals)} command(s)")
        
        if parts:
            return "Task completed successfully.\n\n" + "\n".join(parts)
        return "Task completed."
    
    def _tool_requires_approval(self, tool_name: str) -> bool:
        """
        Determine if a tool requires user approval before execution.
        
        Phase 17: Tools in ALWAYS_APPROVAL_TOOLS require approval regardless
        of the auto_approve setting. This ensures governed operations like
        memory_write cannot bypass user consent.
        """
        if tool_name in self.ALWAYS_APPROVAL_TOOLS:
            return True
        return tool_name in self.HIGH_RISK_TOOLS and not self.auto_approve
    
    def _parse_native_tool_calls(self, native_calls: List[Dict[str, Any]]) -> List[ToolCall]:
        """
        Parse NATIVE tool calls from API response (priority over text parsing).
        
        Handles:
        - OpenAI: {"id": "...", "type": "function", "function": {"name": "...", "arguments": "..."}}
        - Anthropic: {"type": "tool_use", "id": "...", "name": "...", "input": {...}}
        - Gemini: {"name": "...", "args": {...}}
        """
        tool_calls = []
        
        for call in native_calls:
            try:
                # OpenAI format
                if call.get("type") == "function" and "function" in call:
                    func = call["function"]
                    tool_name = func.get("name", "")
                    tool_id = call.get("id")
                    try:
                        params = json.loads(func.get("arguments", "{}"))
                    except json.JSONDecodeError:
                        params = {}
                    
                    if tool_name:
                        print(f"🔧 [NATIVE] OpenAI tool call: {tool_name} (id={tool_id})")
                        tool_calls.append(ToolCall(
                            tool=tool_name,
                            params=params,
                            requires_approval=self._tool_requires_approval(tool_name),
                            id=tool_id
                        ))
                
                # Anthropic format
                elif call.get("type") == "tool_use":
                    tool_name = call.get("name", "")
                    params = call.get("input", {})
                    tool_id = call.get("id")
                    
                    if tool_name:
                        print(f"🔧 [NATIVE] Anthropic tool_use: {tool_name} (id={tool_id})")
                        tool_calls.append(ToolCall(
                            tool=tool_name,
                            params=params,
                            requires_approval=self._tool_requires_approval(tool_name),
                            id=tool_id
                        ))
                
                # Gemini format (functionCall)
                elif "name" in call and "args" in call:
                    tool_name = call.get("name", "")
                    params = call.get("args", {})
                    tool_id = call.get("id") or call.get("call_id")
                    
                    if tool_name:
                        print(f"🔧 [NATIVE] Gemini functionCall: {tool_name} (id={tool_id})")
                        tool_calls.append(ToolCall(
                            tool=tool_name,
                            params=params,
                            requires_approval=self._tool_requires_approval(tool_name),
                            id=tool_id
                        ))
                        
            except Exception as e:
                print(f"⚠️ [NATIVE] Failed to parse tool call: {e}")
                continue
        
        return tool_calls
    
    def _parse_tool_calls(self, llm_output: str) -> List[ToolCall]:
        """
        FALLBACK: Parse tool calls from LLM text output using JSON format.
        
        This is the legacy text-parsing logic for older models or when
        native tool calling isn't available.
        
        Expected format:
        {"tool": "write_file", "params": {"path": "main.py", "content": "..."}}
        """
        tool_calls = []
        
        # Try to find JSON tool call patterns
        matches = self.TOOL_JSON_PATTERN.findall(llm_output)
        
        for tool_name, params_str in matches:
            try:
                params = json.loads(params_str)
                requires_approval = self._tool_requires_approval(tool_name)
                
                tool_calls.append(ToolCall(
                    tool=tool_name,
                    params=params,
                    requires_approval=requires_approval
                ))
            except json.JSONDecodeError:
                # Try to parse with surrounding braces
                try:
                    params = json.loads('{' + params_str + '}')
                    tool_calls.append(ToolCall(
                        tool=tool_name,
                        params=params,
                        requires_approval=self._tool_requires_approval(tool_name)
                    ))
                except json.JSONDecodeError:
                    continue
        
        # Also try parsing as a single JSON object
        if not tool_calls:
            try:
                # Look for JSON block in code fence
                json_match = re.search(r'```json\s*(\{.*?\})\s*```', llm_output, re.DOTALL)
                if json_match:
                    data = json.loads(json_match.group(1))
                    if 'tool' in data:
                        tool_calls.append(ToolCall(
                            tool=data['tool'],
                            params=data.get('params', {}),
                            requires_approval=self._tool_requires_approval(data['tool'])
                        ))
            except (json.JSONDecodeError, KeyError):
                pass
        
        if tool_calls:
            print(f"📝 [FALLBACK] Parsed {len(tool_calls)} tool calls from text")
        
        return tool_calls
    
    def _parse_args(self, args) -> Dict[str, Any]:
        """
        Parse tool arguments from string or dict.
        
        Handles:
        - OpenAI: JSON string in 'arguments' field
        - Anthropic: Dict in 'input' field
        - Gemini: Dict in 'args' field
        """
        if isinstance(args, dict):
            return args
        if isinstance(args, str):
            try:
                cleaned = args.strip()
                if not cleaned:
                    return {}
                return json.loads(cleaned)
            except Exception:
                return {"raw": args}
        return {"raw": args}

    def _normalize_response_content(self, response: LLMResponse) -> List[Dict[str, Any]]:
        """
        PHASE 9.8: Canonical Content Normalization Layer.
        
        Converts all provider-specific formats into unified ContentPart schema.
        Guarantees:
        - No duplicates (deduped by ID)
        - Thoughts persisted (injected if missing)
        - Order preserved (thought → tool_use → tool_result → text)
        - Handoff tags stripped from text if handoff detected
        
        This is the SINGLE SOURCE OF TRUTH for message content.
        """
        normalized = []
        # FIX B: Dedupe must be type-aware. tool_use.id and tool_result.tool_use_id
        # intentionally share the same call id; deduping by raw id would incorrectly
        # drop one of them.
        seen_keys = getattr(self, '_seen_content_keys', set())
        
        # Step 1: Process existing content_parts from LLM Bridge
        for part in (response.content_parts or []):
            # DEFENSIVE: Skip non-dict items (e.g., ToolResult objects that weren't serialized)
            if not isinstance(part, dict):
                print(f"⚠️ [Normalize] Skipping non-dict item in content_parts: {type(part).__name__}")
                continue
            
            part_id = part.get('id') or part.get('tool_use_id')
            part_type = part.get('type', '')
            
            # Convert function_call -> tool_use (OpenAI legacy format)
            if part_type == 'function_call':
                part = {
                    'type': 'tool_use',
                    'id': part.get('id'),
                    'tool': part.get('name'),
                    'params': self._parse_args(part.get('arguments', '{}'))
                }
                part_id = part['id']
                part_type = part.get('type', '')
                print(f"🔄 [Normalize] Converted function_call -> tool_use: {part.get('tool')}")
            
            # Convert functionCall -> tool_use (Gemini format)
            if 'functionCall' in part:
                fc = part['functionCall']
                part = {
                    'type': 'tool_use',
                    'id': part.get('id', f"call_{id(part) % 100000}"),
                    'tool': fc.get('name'),
                    'params': fc.get('args', {})
                }
                part_id = part['id']
                part_type = part.get('type', '')
                print(f"🔄 [Normalize] Converted Gemini functionCall -> tool_use: {part.get('tool')}")
            
            # Normalize Anthropic tool_use format (name -> tool)
            if part_type == 'tool_use' and 'name' in part and 'tool' not in part:
                part = {
                    'type': 'tool_use',
                    'id': part.get('id'),
                    'tool': part.get('name'),
                    'params': part.get('input', {})
                }
                part_id = part.get('id') or part.get('tool_use_id')
                part_type = part.get('type', '')
            
            # Dedupe by (type,id) instead of raw id
            if part_id:
                dedupe_key = f"{part_type}:{part_id}"
                if dedupe_key in seen_keys:
                    print(f"⚠️ [Normalize] Skipping duplicate part: {dedupe_key}")
                    continue
                seen_keys.add(dedupe_key)
            
            normalized.append(part)
        
        # Step 2: Merge native_tool_calls (if not already in content_parts)
        # If llm_bridge already provided tool_use parts, avoid duplicating tool calls with
        # mismatched IDs (can create orphan tool_use entries that encourage tool loops).
        # T1.4: Exclude server-executed tools (e.g. web_search) from this check —
        # they are persistence-only and must not block real native_tool_calls.
        has_tool_use_parts = any(
            isinstance(p, dict) and p.get('type') == 'tool_use'
            and (p.get('tool') or p.get('name', '')) not in _SERVER_EXECUTED_TOOLS
            for p in normalized
        )
        for tc in (response.native_tool_calls or []):
            if has_tool_use_parts:
                break
            tc_id = tc.get('id')
            
            # Skip if already seen
            if tc_id:
                tc_key = f"tool_use:{tc_id}"
                if tc_key in seen_keys:
                    print(f"⚠️ [Normalize] Skipping duplicate native_tool_call: {tc_key}")
                    continue
                seen_keys.add(tc_key)
            
            # Convert to canonical format
            tool_part = {
                'type': 'tool_use',
                'id': tc_id or f"call_{datetime.now().strftime('%M%S')}_{id(tc) % 1000}",
                'tool': tc.get('function', {}).get('name') or tc.get('name'),
                'params': self._parse_args(
                    tc.get('function', {}).get('arguments') or 
                    tc.get('args') or 
                    tc.get('input') or {}
                )
            }
            normalized.append(tool_part)
            print(f"✅ [Normalize] Added native_tool_call: {tool_part['tool']} (id={tool_part['id'][:16]}...)")
        
        # Step 3: Inject thinking_blocks if missing
        has_thought = any(isinstance(p, dict) and p.get('type') == 'thought' for p in normalized)
        if response.thinking_blocks and not has_thought:
            for i, tb in enumerate(response.thinking_blocks):
                thought_text = tb.get('thinking') or tb.get('text') or str(tb)
                # Insert at beginning to maintain order (thought first)
                normalized.insert(i, {'type': 'thought', 'text': thought_text})
            print(f"🧠 [Normalize] Injected {len(response.thinking_blocks)} thinking blocks")
        
        # Step 4: Strip handoff tag from text parts if handoff detected
        # Uses re.MULTILINE so $ matches end-of-line.  Falls back to a
        # non-anchored strip for garbled streaming where the tag is mid-text.
        if self.deferred_handoff_slug:
            _esc = re.escape(self.deferred_handoff_slug)
            tag_pattern = re.compile(r'\[!' + _esc + r'\]\s*$', re.IGNORECASE | re.MULTILINE)
            tag_fallback = re.compile(r'\[!' + _esc + r'\]', re.IGNORECASE)
            for part in normalized:
                if part.get('type') == 'text' and part.get('text'):
                    original = part['text']
                    stripped = tag_pattern.sub('', original)
                    if stripped == original:
                        stripped = tag_fallback.sub('', original)
                    stripped = stripped.strip()
                    
                    if stripped != original.strip():
                        print(f"🏷️ [Normalize] Stripped handoff tag [!{self.deferred_handoff_slug}] from text")
                        
                        # Fix for RC-2: If stripping leaves it empty, put a placeholder
                        if not stripped:
                            part['text'] = f"Handing off to {self.deferred_handoff_slug}..."
                            print(f"🏷️ [Normalize] Injected handoff placeholder to prevent empty response")
                        else:
                            part['text'] = stripped
                            
        # ════════════════════════════════════════════════════════════════
        # PHASE 9.9: CONTENT RECOVERY (The Watchman Fix)
        # If the streaming parser failed to populate content_parts (e.g. 
        # network fragmentation or native thought streams), but we have
        # raw text, we MUST attempt to recover the structure.
        # ════════════════════════════════════════════════════════════════
        if not normalized and response.text:
            print(f"🕵️ [Normalize] Content Parts empty but Text exists ({len(response.text)} chars). Attempting recovery...")
            
            # Regex to find <thought>...</thought> blocks (dotall to match newlines)
            thought_pattern = re.compile(r'<thought>(.*?)</thought>', re.DOTALL)
            
            # Find all thoughts
            thoughts = thought_pattern.findall(response.text)
            
            # Strip thoughts to get remaining text
            remaining_text = thought_pattern.sub('', response.text).strip()
            
            # Reconstruct parts
            recovered_count = 0
            
            # Add thoughts first
            for t_content in thoughts:
                if t_content.strip():
                    normalized.append({
                        'type': 'thought',
                        'text': t_content.strip()
                    })
                    recovered_count += 1
                    
            # Add remaining text
            if remaining_text:
                normalized.append({
                    'type': 'text',
                    'text': remaining_text
                })
                recovered_count += 1
                
            if recovered_count > 0:
                print(f"✅ [Normalize] RECOVERED {recovered_count} parts from raw text!")
                # If we recovered thoughts but no text, and no tools, subsequent logic
                # will now see a valid "thought-only" turn instead of empty/crash.
        
        # ════════════════════════════════════════════════════════════════
        # Phase 5 Circuit Breaker: TEXT-AS-TOOL DETECTION
        # Gemini 3 Flash can degenerate and emit tool-call JSON as plain
        # text instead of structured tool_use blocks. Detect this pattern
        # in text parts and increment a strike counter.
        # ════════════════════════════════════════════════════════════════
        has_real_tool_use = any(
            isinstance(p, dict) and p.get('type') == 'tool_use'
            for p in normalized
        )
        if not has_real_tool_use:
            _tat_pattern = re.compile(
                r'\{\s*"call"\s*:\s*"[a-z_]+"'       # {"call": "tool_name"
                r'|"tool"\s*:\s*"(?:patch_file|read_file|write_file|create_file|search|list_directory)'
                r'|"arguments"\s*:\s*\{[^}]*"path"\s*:'  # "arguments": {"path":
                r'|<functionCall:[a-z_]+'                    # <functionCall:tool_name (Gemini XML)
                r'|<function_call>'
                r'|<invoke\s+name\s*=',                     # <invoke name="tool" (Anthropic XML)
                re.IGNORECASE
            )
            for part in normalized:
                if part.get('type') == 'text' and part.get('text'):
                    if _tat_pattern.search(part['text']):
                        self._text_as_tool_count += 1
                        print(
                            f"🚨 [Text-as-Tool] Strike {self._text_as_tool_count}/"
                            f"{self._max_text_as_tool}: LLM emitted tool-call JSON "
                            f"as plain text ({len(part['text'])} chars)"
                        )
                        break  # One strike per LLM response, not per text part
        else:
            # Real tool calls present — reset the counter
            self._text_as_tool_count = 0

        # Store seen IDs for idempotency across streaming calls
        self._seen_content_keys = seen_keys
        
        print(f"📦 [Normalize] Final: {len(normalized)} parts ({len(seen_keys)} unique keys tracked)")
        return normalized
    
    def _build_context(self, session: SessionSnapshot, user_message: Optional[str] = None) -> Dict[str, Any]:
        """Build context dict for LLM call."""
        context = {
            "session_id": str(session.session_id),
            "project_id": session.project_id,
            "current_state": session.current_state.value,
            "chain_depth": session.chain_depth,
            "active_file": session.active_file,
            "active_file_content": self._read_active_file_content(session.active_file),
            "relay_enabled": self.relay_enabled,  # PHASE 35.6: Pass to llm_bridge
            "prompt_version": self.prompt_version,  # Phase 5: Pass to llm_bridge for v1/v1_slim
            "feature_flags": self._feature_flags or {},
        }
        
        # Phase 36: Pass image attachments to LLM bridge for vision models
        if hasattr(self, '_current_attachments') and self._current_attachments:
            context["attachments"] = self._current_attachments
            print(f"🖼️ [Context] Including {len(self._current_attachments)} attachment(s) in context")
        
        # Add session memory (recent terminal history)
        memory_history = self.session_memory.get_recent_history(session_id=str(session.session_id))
        if memory_history:
            context["session_history"] = memory_history
        
        # Phase 06.1-A1: Structured context signals (semantic gating, no emoji checks)
        signal_context = self._build_signal_context()
        if signal_context.get("error_context"):
            context["error_context"] = signal_context["error_context"]
        if signal_context.get("notice_context"):
            context["notice_context"] = signal_context["notice_context"]
        
        # Only inject retry_instruction if there are ACTUAL errors (semantic gating)
        # OR if the last tool result was a failure
        has_tool_failure = (
            session.last_tool_result and 
            not getattr(session.last_tool_result, "success", True)
        )
        # Phase 06.1B: Retry Governance - respect retryable=False
        is_retryable = getattr(session.last_tool_result, "retryable", True) if session.last_tool_result else True
        error_code = getattr(session.last_tool_result, "error_code", None) if session.last_tool_result else None
        
        if self._has_error_signals() or has_tool_failure:
            if is_retryable:
                # Standard retry behavior
                context["retry_instruction"] = "You previously failed. Fix the error and try again."
            else:
                # Phase 06.1B: Non-retryable failure - do NOT encourage retry
                context["non_retry_directive"] = (
                    f"The previous tool failed with a non-recoverable error{f' ({error_code})' if error_code else ''}. "
                    f"Do NOT retry this tool call. Instead, communicate the issue to the user, "
                    f"ask for clarification if needed, or proceed with available information."
                )
                print(f"⛔ [06.1B] Non-retryable failure detected (error_code={error_code}) - directing LLM to stop retries")

        if self.relay_enabled and self.current_agent_slug:
            context["introduction_status"] = self._get_introduction_status()
        if session.last_tool_result:
            # PHASE 9.1: Persistent Tool Name (Fixes "Unknown" after handoff/re-loop)
            # Use the persisted tool name if available (Schema Validated)
            tool_name = getattr(session.last_tool_result, "tool", "unknown")
            
            # Legacy Fallback: Try memory or pending tool if persisted name is missing/default
            if tool_name == "unknown":
                tool_name = self._last_executed_tool_name or (session.pending_tool.tool if session.pending_tool else "unknown")
                
            context["last_tool_result"] = {
                "tool": tool_name,
                "success": session.last_tool_result.success,
                "output": session.last_tool_result.output,
                "error": session.last_tool_result.error
            }
        
        # Add user message if provided (or fall back to persisted last_user_message)
        if user_message:
            context["user_message"] = user_message
        elif getattr(session, "last_user_message", None):
            context["user_message"] = session.last_user_message
        
        # Phase 1.4: Anthropic Continuity Rule - Include thinking blocks
        # When Claude uses extended thinking + tools, thinking blocks must be
        # passed back to the API for the last assistant turn
        if self._last_thinking_blocks:
            context["thinking_blocks"] = self._last_thinking_blocks
            
        # Phase 1.7.3: Content Ledger (Pass forward previous parts)
        # Used for reconstructing full context if needed
        # if self.content_parts:
        #    context["content_parts_so_far"] = self.content_parts
            
        # Phase 1.2: State-Aware Context Injection (The "Mid-Turn" Nudge)
        # If we are mid-task (depth > 0 or have a previous tool result),
        # tell the LLM explicitly not to re-introduce itself.
        should_nudge = session.chain_depth > 0 or session.last_tool_result
        
        # PHASE 03.01.B: Nudge gating - suppress nudge after completion-like events
        if should_nudge and self._feature_flags and self._feature_flags.get("p3_01_nudge_gating"):
            # Check if last tool was a completion-like artifact write
            last_tool = self._last_executed_tool_name
            completion_like_tools = ('create_artifact', 'update_artifact', 'todo_write', 'write_file', 'patch_file')
            
            if last_tool in completion_like_tools:
                # Check if this appears to satisfy an artifact-intent request
                artifact_writes = len(self._completed_operations.get('create_artifact', set())) + \
                                  len(self._completed_operations.get('update_artifact', set())) + \
                                  len(self._completed_operations.get('todo_write', set()))
                
                request_lower = self._original_request.lower()
                artifact_intent_keywords = ['create a plan', 'make a plan', 'create plan', 'create a task', 
                                            'create artifact', 'make artifact', 'todo list', 'checklist']
                has_artifact_intent = any(kw in request_lower for kw in artifact_intent_keywords)
                
                if has_artifact_intent and artifact_writes >= 1:
                    should_nudge = False
                    print(f"[Phase 03.01.B] Suppressing mid_turn_nudge - artifact intent satisfied")
        
        if should_nudge:
            context["mid_turn_nudge"] = True
            print("💉 [Loop] Injecting 'mid_turn_nudge' flag for State-Aware Context")
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.7 STEP 2.8: TURN-LOCAL CONTEXT INJECTION
        # Pass the turn buffer to LLM bridge so AI can see its previous thoughts
        # ════════════════════════════════════════════════════════════════
        if self._turn_context_buffer:
            context["turn_context"] = self._turn_context_buffer
            print(f"💉 [Turn Buffer] Injecting {len(self._turn_context_buffer)} turn-local messages into context")
        
        context = apply_explicit_file_scope(
            context,
            session.active_file,
            self._read_active_file_content,
            self._code_tracker,
        )
        if context.get("code_interaction_history"):
            print(f"📝 [Code Tracker] Injecting code interaction history into context")

        msg = str(context.get("user_message", "") or "")
        msg_l = msg.lower()
        edit_intent_keywords = (
            "fix ", "update ", "edit ", "modify ", "change ", "patch ", "rewrite ", "replace ",
            "implement ", "refactor ", "write_file", "patch_file", "update_artifact",
            "create_artifact", "todo_write", "artifact", "checklist",
        )
        has_edit_intent = any(k in msg_l for k in edit_intent_keywords)
        has_active_file = bool(context.get("active_file"))
        # ════════════════════════════════════════════════════════════════
        # PHASE 41: ROOT-CAUSE FIX — Decouple active_file from tool forcing
        # ════════════════════════════════════════════════════════════════
        # force_tool_use sets API-level mode:"ANY" (Gemini) / "required"
        # (OpenAI/Claude), which PREVENTS the model from producing text-
        # only output.  Previously, having ANY file open alone triggered
        # this, which was the root cause of meta-tool looping — the model
        # was FORCED to call a tool even for text-generation tasks like
        # "write 6 paragraphs."
        #
        # Now: force_tool_use requires BOTH an active file AND clear
        # edit-intent keywords.  Text-generation requests get mode:"AUTO"
        # so the model can freely choose text or tools.
        # ════════════════════════════════════════════════════════════════
        force_tool_use = has_active_file and has_edit_intent
        if force_tool_use:
            context["force_tool_use"] = True
        # Prompt-level directive: prefer tools over code-as-text when a
        # file is open.  This is NOT an API constraint — the model CAN
        # still produce text when the task requires it.
        if has_active_file:
            context["no_fenced_code"] = True
        
        # PHASE 40: DISABLE TOOLS AT API LEVEL
        # When _awaiting_final_response is set (by meta-tool loop, watchdog,
        # safety limit, etc.), tell the LLM bridge to disable tools at the
        # API level (e.g., Gemini toolConfig mode="NONE"). This prevents
        # the model from even seeing tools, forcing text-only output.
        if self._awaiting_final_response:
            context["disable_tools"] = True
            # Override force_tool_use if set (they conflict)
            context.pop("force_tool_use", None)
            print("🔒 [Phase 40] disable_tools=True → tools will be disabled at API level")
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 3: ARTIFACT EXCLUSION INJECTION
        # ════════════════════════════════════════════════════════════════════════════
        # Pass artifact exclusions to llm_bridge so artifacts created/updated this
        # turn are not re-injected into the prompt (prevents same-turn echo).
        # ════════════════════════════════════════════════════════════════════════════
        if self._exclude_artifact_paths:
            context["exclude_artifact_paths"] = sorted(list(self._exclude_artifact_paths))
            print(f"[Phase 3] Injecting {len(self._exclude_artifact_paths)} artifact exclusion(s) into context")
        
        return context
    
    def _read_active_file_content(self, active_file: Optional[str]) -> Optional[str]:
        """Read the content of the active file from disk for system prompt injection.
        
        Returns truncated content (max ~8KB) or None if file is unavailable/binary.
        """
        if not active_file:
            print(f"📄 [ActiveFile] Skipped: no active_file provided")
            return None
        if not self.project_root:
            print(f"📄 [ActiveFile] Skipped: no project_root set (active_file={active_file})")
            return None
        try:
            import os
            file_path = active_file
            if not os.path.isabs(file_path):
                file_path = os.path.join(self.project_root, file_path)
            print(f"📄 [ActiveFile] Resolved path: {file_path} (project_root={self.project_root})")
            if not os.path.isfile(file_path):
                print(f"📄 [ActiveFile] Skipped: not a file on disk: {file_path}")
                return None
            # Skip large or binary files
            size = os.path.getsize(file_path)
            if size > 64_000 or size == 0:
                print(f"📄 [ActiveFile] Skipped: size={size} (limit 64KB, min 1B)")
                return None
            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read(32_000)  # Hard cap ~32KB
            if content:
                print(f"📄 [ActiveFile] Read {len(content)} chars from {file_path}")
            return content or None
        except Exception as e:
            print(f"⚠️ [ActiveFile] Could not read {active_file}: {e}")
            return None
    
    async def _call_llm(self, prompt: str, context: Dict[str, Any]) -> LLMResponse:
        """
        Call the LLM for inference.
        
        If no llm_callback is set, returns a mock response for testing.
        
        NATIVE TOOL CALLING: The callback can return either:
        - str: Raw text response (legacy, uses text-parsing fallback)
        - dict: Structured response with 'text', 'native_tool_calls', 'finish_reason'
        """
        if not self.llm_callback:
            # Mock response for testing
            return LLMResponse(
                text="[Mock LLM Response] No LLM callback configured.",
                tool_calls=[],
                is_complete=True
            )
        
        try:
            raw_response = await self.llm_callback(prompt, context)
            
            # Handle structured response (native tool calling)
            native_tool_calls = []
            finish_reason = None
            text_content = ""
            thinking_blocks = []  # Phase 1.4: Anthropic Continuity Rule
            
            if isinstance(raw_response, dict):
                # Structured response from llm_bridge
                text_content = raw_response.get("text", "")
                native_tool_calls = raw_response.get("native_tool_calls", [])
                finish_reason = raw_response.get("finish_reason")
                # Phase 1.4: Extract thinking blocks for Continuity Rule
                thinking_blocks = raw_response.get("thinking_blocks", [])
                # Phase 1.7: Content-Part Array
                content_parts = raw_response.get("content_parts", [])
                
                if thinking_blocks:
                    print(f"🧠 [Continuity Rule] {len(thinking_blocks)} thinking blocks preserved for tool turn")
                print(f"📦 [LLM Response] Structured: {len(native_tool_calls)} native tool calls, {len(content_parts)} content parts, finish_reason={finish_reason}")
            else:
                # Legacy string response
                text_content = raw_response
                content_parts = []
            
            # HYBRID LOGIC: Prioritize native tool calls, fallback to text parsing
            if native_tool_calls:
                tool_calls = self._parse_native_tool_calls(native_tool_calls)
                print(f"✅ [NATIVE] Using {len(tool_calls)} native tool calls")
            else:
                # Fallback to text-based parsing for older models
                tool_calls = self._parse_tool_calls(text_content)
            
            # Completion detection
            is_complete = (len(tool_calls) == 0)
            
            # GEMINI LOOP-BREAKER: Only trigger when there are NO tool calls 
            # AND finish_reason is STOP AND we previously executed a tool.
            # IMPORTANT: Do NOT block when there ARE tool calls to execute!
            if is_complete and finish_reason and finish_reason.upper() in ("STOP", "END_TURN", "COMPLETE"):
                if hasattr(self, '_last_executed_tool_name') and self._last_executed_tool_name:
                    print(f"🛑 [LOOP-BREAKER] finish_reason='{finish_reason}' with no new tools after '{self._last_executed_tool_name}' - forcing completion")
            
            return LLMResponse(
                text=text_content,
                tool_calls=tool_calls,
                is_complete=is_complete,
                native_tool_calls=native_tool_calls,
                finish_reason=finish_reason,
                thinking_blocks=thinking_blocks,  # Phase 1.4: Continuity Rule
                content_parts=content_parts       # Phase 1.7: Content-Part Array
            )
        except Exception as e:
            # CRITICAL FIX: Set is_complete=True on errors to STOP the loop
            # Previously is_complete=False caused infinite retry loops on API errors
            # (e.g., 429 quota exceeded would retry forever)
            error_msg = str(e)
            print(f"❌ [LLM] Error caught in _call_llm: {error_msg}")
            return LLMResponse(
                text=f"[Error] {error_msg}",
                tool_calls=[],
                is_complete=True  # Stop the loop on errors
            )

    def _extract_user_text(self, raw: str) -> str:
        """Extract user-facing text from a raw LLM response.

        IMPORTANT: This method now preserves the FULL raw response including:
        - <thought>...</thought> blocks (for thought accordions)
        - Tool JSON blocks (for tool execution cards)
        - All user-facing text and explanations
        
        The frontend ChatRenderer is responsible for parsing and rendering
        all structured content (thoughts, tools, patches, etc.).
        
        Previously this stripped tool JSON, which caused content to disappear
        after page refresh. Now we preserve everything for complete history.
        """
        if not raw:
            return ""

        # Return the raw response without any filtering
        # The frontend handles parsing <thought> tags and tool JSON
        return raw.strip()
    
    def _normalize_artifact_path(self, path: str) -> Optional[str]:
        """
        PHASE 3: Normalize artifact path to project-root-relative forward-slash format.
        
        Args:
            path: Absolute or relative path to artifact
            
        Returns:
            Normalized relative path with forward slashes, or None if invalid
        """
        if not path:
            return None
        try:
            from pathlib import Path as PathLib
            p = PathLib(path)
            
            # If absolute, make it relative to project_root
            if p.is_absolute() and self.project_root:
                try:
                    rel = p.resolve().relative_to(PathLib(self.project_root).resolve())
                    return str(rel).replace('\\', '/')
                except ValueError:
                    # Path is not under project_root
                    return None
            
            # Already relative - just normalize slashes
            return str(p).replace('\\', '/')
        except Exception:
            return None
    
    def _slice_lines(self, content: str, start: int = 1, end: int = None) -> str:
        """
        Slice content by 1-indexed inclusive line numbers.
        
        Used by VFS cache to return partial file content when start_line/end_line
        are specified in read_file calls.
        
        Args:
            content: Full file content
            start: 1-indexed start line (inclusive)
            end: 1-indexed end line (inclusive), or None for end of file
            
        Returns:
            Sliced content as string
        """
        lines = content.split('\n')
        start_idx = max(0, start - 1)  # Convert 1-indexed to 0-indexed
        end_idx = end if end else len(lines)
        return '\n'.join(lines[start_idx:end_idx])
    
    async def _execute_tool(self, tool_call: ToolCall) -> ToolResult:
        """
        Execute a tool call.
        
        If no tool_executor is set, returns a mock result for testing.
        """
        # PHASE 8.4.7 STEP 2.5: Tool Repetition Guard - DISABLED
        # (Removed - blocking reads caused agents to overwrite files with write_file)
        
        if not self.tool_executor:
            # Mock result for testing
            return ToolResult(
                tool=tool_call.tool,
                success=True,
                output=f"[Mock] Executed {tool_call.tool} with params: {tool_call.params}",
                artifacts=[]
            )
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 9.4.2: VFS SHADOW CACHE - READ INTERCEPTOR
        # Serves cached file content for recently edited/read files
        # Eliminates "Write-Read Loops" where AI writes then immediately reads
        # ════════════════════════════════════════════════════════════════
        if tool_call.tool == "read_file":
            path = tool_call.params.get("path", tool_call.params.get("file", ""))
            cached_content = self._code_tracker.get_valid_content(path)
            
            if cached_content:
                # Apply line slicing if requested
                start_line = tool_call.params.get("start_line", 1)
                end_line = tool_call.params.get("end_line")
                output = self._slice_lines(cached_content, start_line, end_line)
                
                # Still track the view for CODE_INTERACTION_SUMMARY XML
                self._code_tracker.track_view(
                    path=path,
                    content=cached_content,
                    lines_viewed=f"{start_line}-{end_line or 'EOF'}"
                )
                
                print(f"⚡ [VFS] Cache HIT: {path} (served from memory)")
                return ToolResult(
                    tool="read_file",
                    success=True,
                    output=output,
                    error=None,
                    artifacts=[],
                    duration_ms=0
                )
        
        # ════════════════════════════════════════════════════════════════
        # T1.4: WEB SEARCH PROXY INTERCEPTOR
        # Intercepts execute_web_search tool calls and makes a secondary
        # Gemini API call with ONLY google_search grounding (no
        # functionDeclarations, no toolConfig). This bypasses the REST
        # API restriction that prevents combining google_search with
        # function calling in a single request.
        # ════════════════════════════════════════════════════════════════
        if tool_call.tool == "execute_web_search":
            query = (tool_call.params or {}).get("query", "")
            if query:
                try:
                    from server.engine.web_search_proxy import execute_search_proxy, format_search_result
                    # Extract API key and model from the LLM bridge config
                    _bridge = getattr(self.llm_callback, '_bridge', None) if self.llm_callback else None
                    _config = getattr(_bridge, 'config', None) if _bridge else None
                    _api_key = getattr(_config, 'api_key', None) if _config else None
                    _model = getattr(_config, 'model', None) if _config else None

                    _provider = getattr(_config, 'provider', None) if _config else None

                    # T1.4: LAST-RESORT KILL SWITCH — Check agent_params directly.
                    # If execute_web_search somehow slipped past the bridge's tool strip
                    # (e.g., stale config, race condition), refuse execution here.
                    _agent_params = {}
                    try:
                        _agent_params = getattr(_config, 'parameters', {}) or {}
                    except Exception:
                        pass
                    _ws_enabled = _agent_params.get('web_search_enabled')
                    if _ws_enabled is False or _ws_enabled == 0:
                        print(f"🚫 [Web Search Proxy] KILL SWITCH: web_search_enabled={_ws_enabled!r} — refusing to execute")
                        return ToolResult(
                            tool="execute_web_search",
                            success=False,
                            output="",
                            error="Web search is disabled for this agent. Enable it in agent settings to use web search.",
                            artifacts=[]
                        )

                    # execute_web_search is a Gemini-only proxy. Reject non-Google providers
                    # with a clear error instead of the misleading "no Gemini API key" message.
                    if _provider and _provider.lower() != "google":
                        print(f"⚠️ [Web Search Proxy] Rejected: execute_web_search called by {_provider} provider (Gemini-only tool)")
                        return ToolResult(
                            tool="execute_web_search",
                            success=False,
                            output="",
                            error=f"execute_web_search is a Gemini-only proxy tool. Provider '{_provider}' should use its native web search capability instead.",
                            artifacts=[]
                        )

                    if _api_key and _model:
                        print(f"🔍 [Web Search Proxy] Executing search: '{query[:80]}' via {_model}")
                        # Run the blocking HTTP call in a thread to avoid freezing the async loop
                        import asyncio
                        proxy_result = await asyncio.to_thread(
                            execute_search_proxy, _api_key, _model, query
                        )
                        formatted = format_search_result(proxy_result)

                        # Emit SSE citations event so frontend renders Sources footer
                        # Event name MUST be 'citations' — that's what stream.js/agent_service.js route.
                        if proxy_result.get("success") and proxy_result.get("citations") and self.send_event:
                            self.send_event("citations", proxy_result["citations"])

                        print(f"🔍 [Web Search Proxy] Result: success={proxy_result.get('success')}, "
                              f"len={len(formatted)}")
                        return ToolResult(
                            tool="execute_web_search",
                            success=proxy_result.get("success", False),
                            output=formatted,
                            error=proxy_result.get("error"),
                            artifacts=[],
                            duration_ms=0
                        )
                    else:
                        print(f"⚠️ [Web Search Proxy] No Gemini API key/model available")
                        return ToolResult(
                            tool="execute_web_search",
                            success=False,
                            output="",
                            error="Web search unavailable: no Gemini API key or model configured for this agent.",
                            artifacts=[]
                        )
                except Exception as e:
                    print(f"❌ [Web Search Proxy] Error: {e}")
                    return ToolResult(
                        tool="execute_web_search",
                        success=False,
                        output="",
                        error=f"Web search failed: {str(e)}",
                        artifacts=[]
                    )
            else:
                return ToolResult(
                    tool="execute_web_search",
                    success=False,
                    output="",
                    error="Missing 'query' parameter for execute_web_search",
                    artifacts=[]
                )

        try:
            start_time = datetime.now()
            result = await self.tool_executor(tool_call)
            duration = (datetime.now() - start_time).total_seconds() * 1000
            
            # Update duration and tool name
            result = result.model_copy(update={
                "duration_ms": int(duration),
                "tool": tool_call.tool
            })
            
            # PHASE 8.4.7 STEP 2.6: Post-Success Injection for patch_file
            # After successful patch, inject a message to:
            # 1. Confirm success (stop re-read loops)
            # 2. Request summary (keep agent on track)
            if tool_call.tool == "patch_file" and result.success:
                tool_path = tool_call.params.get("path", "file")
                search_text = tool_call.params.get("search", "")[:40]
                replace_text = tool_call.params.get("replace", "")[:40]
                
                # Phase 9.4: Track this edit in CodeInteractionTracker
                self._code_tracker.track_edit(
                    path=tool_path,
                    summary=f"Replaced '{search_text}...' with '{replace_text}...'",
                    tool_call_id=tool_call.id,
                    tool_name="patch_file"
                )
                
                success_message = (
                    f"\n\n✅ PATCH COMPLETE. Your modification to '{tool_path}' was successful. "
                    f"The file content is now updated. "
                    f"DO NOT re-read the file to verify. "
                    f"REPORT SUCCESS to the user immediately and STOP."
                )
                self._add_context_signal("notice", success_message, code="patch_success")
                print(f"✅ [Post-Success] Injected completion message for patch_file({tool_path})")
                
                # Phase 9.4.2: VFS Cache - Read file after patch to cache new state
                try:
                    with open(tool_path, 'r', encoding='utf-8', errors='replace') as f:
                        self._code_tracker.cache_content(tool_path, f.read())
                except Exception:
                    self._code_tracker.invalidate_cache(tool_path)
            
            # Phase 9.4: Track write_file edits
            if tool_call.tool == "write_file" and result.success:
                tool_path = tool_call.params.get("path", "file")
                content = tool_call.params.get("content", "")
                content_preview = content[:60]
                self._code_tracker.track_edit(
                    path=tool_path,
                    summary=f"Created/overwrote file with content starting: '{content_preview}...'",
                    tool_call_id=tool_call.id,
                    tool_name="write_file"
                )
                # Phase 9.4.2: VFS Cache - Cache the written content
                self._code_tracker.cache_content(tool_path, content)
            
            # Phase 9.4: Track read_file views (Read-Through Caching)
            if tool_call.tool == "read_file" and result.success:
                tool_path = tool_call.params.get("path", tool_call.params.get("file", "unknown"))
                start_line = tool_call.params.get("start_line", 1)
                end_line = tool_call.params.get("end_line", "EOF")
                self._code_tracker.track_view(
                    path=tool_path,
                    content=result.output or "",
                    lines_viewed=f"{start_line}-{end_line}"
                )
                # Phase 9.4.2: VFS Cache - Read-through caching
                # Only cache full file reads to avoid partial cache corruption
                if start_line == 1 and end_line in (None, "EOF"):
                    self._code_tracker.cache_content(tool_path, result.output or "")
            
            # Phase 9.4.2: VFS Cache - Invalidate on delete
            if tool_call.tool == "delete_file" and result.success:
                tool_path = tool_call.params.get("path", "")
                self._code_tracker.invalidate_cache(tool_path)

            # PHASE 9.5: Artifact STOP Signal (Inserted for Gemini Loop Fix)
            # Prevent verify loops for create_artifact/update_artifact
            if tool_call.tool in ("create_artifact", "update_artifact") and result.success:
                success_message = (
                    f"\n\n✅ ARTIFACT ACTION COMPLETE. "
                    f"DO NOT re-read the artifact to verify. "
                    f"REPORT SUCCESS to the user immediately and STOP."
                )
                self._add_context_signal("notice", success_message, code="artifact_success")
                print(f"✅ [Post-Success] Injected completion message for artifact tool: {tool_call.tool}")
            
            # ════════════════════════════════════════════════════════════════════════════
            # PHASE 3: REGISTER ARTIFACT PATHS FOR EXCLUSION
            # ════════════════════════════════════════════════════════════════════════════
            # After successful artifact tool execution, register the artifact path
            # so it won't be re-injected into the prompt during this same turn.
            # INVARIANT A: Exclusions apply only within current cognitive run
            # INVARIANT C: Path normalization handles absolute/relative paths
            # ════════════════════════════════════════════════════════════════════════════
            if result.success and result.artifacts:
                for artifact_path in result.artifacts:
                    normalized = self._normalize_artifact_path(artifact_path)
                    if normalized and normalized.startswith(".pinpals/") and normalized.endswith(".md"):
                        self._exclude_artifact_paths.add(normalized)
                        print(f"[Phase 3] Registered artifact for exclusion: {normalized}")
            
            return result
        except Exception as e:
            return ToolResult(
                tool=tool_call.tool,
                success=False,
                output="",
                error=f"Tool execution failed: {str(e)}"
            )
    
    async def start(self, user_message: str, attachments: list = None) -> TickResult:
        """
        Start processing a user message.
        
        Transitions from IDLE -> THINKING and begins the cognitive loop.
        
        Args:
            user_message: The user's input message
            attachments: Optional list of image/file attachments from user message
            
        Returns:
            TickResult indicating next action
        """
        # Phase 36: Store attachments for context building
        self._current_attachments = attachments or []
        if self._current_attachments:
            print(f"🖼️ [Loop] Received {len(self._current_attachments)} attachment(s) for context")
        
        session = self._get_session()
        
        if session.current_state != AgentState.IDLE:
            raise RuntimeError(
                f"Cannot start: session is in {session.current_state.value} state, not IDLE"
            )
        
        # PROMPT 4 FIX: Clear previous last_response at start of new run
        # This prevents stale responses from being shown if current run fails
        self.session_manager.set_last_response(self.session_id, "")
        
        # BUG FIX: Reset per-turn tool counter at start of EACH new agent's turn
        # PHASE 8.4.7 STEP 2.5: Tool Repetition Guard reset - DISABLED
        
        # ════════════════════════════════════════════════════════════════
        # NUCLEAR CACHE LIQUIDATION (Hard Purge)
        # ════════════════════════════════════════════════════════════════
        # Physically reset all memory containers to ensure zero ghost state.
        self._answer_fragments = []
        self._content_part_fragments = []
        self._ignored_handoff_tags = []
        self._completed_operation_hashes = set()
        self._last_thinking_blocks = []
        # PHASE GHOST-9 FIX: Clear turn context buffer to prevent Echo Bug
        # Without this, new agents inherit previous agent's turn context,
        # causing "I already answered that" confusion and identity theft.
        self._turn_context_buffer = []
        # Phase 11: Reset all circuit breaker state (replaces individual clears)
        # This also serves as the user-override mechanism: when the user sends
        # "continue" or "keep going", start() fires and all breaker counters reset,
        # allowing the agent to resume iterative work after a prior breaker trigger.
        self._cb_state.reset_all()
        if self._is_explicit_continuation_request(user_message):
            print(f"🔄 [Phase 11] Circuit breaker reset: user requested continuation")
        # PHASE 9.4.7: Reset ghost tool tracking counters
        self._detected_ghost_tools.clear()
        self._ghost_tool_retry_count = 0
        # Phase 5 Circuit Breaker: Reset text-as-tool strike counter
        self._text_as_tool_count = 0
        # BUG-15: Reset autonomous continuation counter per turn
        self._auto_continuation_count = 0
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 3: Reset artifact exclusion set at start of new user run
        # ════════════════════════════════════════════════════════════════════════════
        self._exclude_artifact_paths.clear()
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 03.01.C: Reset loop watchdog state at start of new user run
        # ════════════════════════════════════════════════════════════════════════════
        self._tool_signature_window.clear()
        self._watchdog_triggered = False
        
        # LOOP FIX: Reset completed operations tracker
        for op_type in self._completed_operations:
            self._completed_operations[op_type].clear()
            
        self._original_request = user_message
        
        # LOOP FIX: Reset loop-breaker state for new request
        # Without this, _last_executed_tool_name from previous request
        # causes immediate loop-breaker trigger on subsequent requests
        self._last_executed_tool_name = ""
        self._last_executed_tool_params = {}
        self._awaiting_final_response = False
        
        # PHASE 2.5: Clear Stale Session State
        # CRITCAL FIX: Prevent "leakage" of previous tool results if current run is empty.
        # We must explicitly clear the session's persisted tool state.
        try:
             self.session_manager.set_pending_tool(self.session_id, None)
             self.session_manager.set_tool_result(self.session_id, None)
        except Exception:
             pass
        
        # Store user message in context
        self._current_context = {"user_message": user_message}
        # Persist last user message for resume (e.g., after tool approval)
        try:
            self.session_manager.set_last_user_message(self.session_id, user_message)
        except Exception:
            # Never crash the run if persistence fails
            pass
        # Phase 06.1-A1: Clear all signals at user turn boundary
        self._clear_context_signals()
        
        # Transition to THINKING
        self._transition(AgentState.THINKING, f"User message received: {user_message[:50]}...")
        
        # Run first tick
        return await self.tick()
    
    async def tick(self) -> TickResult:
        """
        Execute one "cognitive pulse" - the core of the engine.
        
        Based on current state:
        - IDLE: Return AWAITING_USER (nothing to do)
        - THINKING: Call LLM, parse response, decide next state
        - PLANNING: Validate plan, transition to EXECUTING or TOOL_APPROVAL
        - TOOL_APPROVAL: Return AWAITING_USER (need approval)
        - EXECUTING: Run tool, transition to OBSERVING
        - OBSERVING: Analyze result, decide if done or retry
        - ERROR: Return ERROR
        
        Returns:
            TickResult indicating what to do next
        """
        session = self._get_session()
        state = session.current_state
        
        self._emit_thought(f"[Tick] State: {state.value}, Depth: {session.chain_depth}")
        
        # IDLE - nothing to do
        if state == AgentState.IDLE:
            return TickResult.AWAITING_USER
        
        # ERROR - unrecoverable
        if state == AgentState.ERROR:
            return TickResult.ERROR
        
        # TOOL_APPROVAL - waiting for user
        if state == AgentState.TOOL_APPROVAL:
            return TickResult.AWAITING_USER
        
        # THINKING - call LLM
        if state == AgentState.THINKING:
            return await self._tick_thinking(session)
        
        # PLANNING - validate and prepare
        if state == AgentState.PLANNING:
            return await self._tick_planning(session)
        
        # EXECUTING - run tool
        if state == AgentState.EXECUTING:
            return await self._tick_executing(session)
        
        # OBSERVING - analyze result
        if state == AgentState.OBSERVING:
            return await self._tick_observing(session)
        
        # Unknown state
        return TickResult.ERROR
    
    async def _tick_thinking(self, session: SessionSnapshot) -> TickResult:
        """Handle THINKING state - call LLM for inference."""
        self._emit_thought("Thinking... calling LLM")
        
        # Build context
        context = self._build_context(session, self._current_context.get("user_message"))
        
        # PHASE 3.5: Multi-Result Context Injection
        # Extract ALL tool results from the current run (not just the last one)
        # to prevent "Blind Retries" when multiple tools execute in a batch.
        tool_results_history = [
            p for p in self._content_part_fragments 
            if isinstance(p, dict) and p.get("type") == "tool_result"
        ]
        tool_results_history = filter_tool_results_history(
            tool_results_history,
            context.get("explicit_file_targets", []) or [],
        )
        if tool_results_history:
            context["tool_results_history"] = tool_results_history
            print(f"💉 [Loop INJECT] Injecting history of {len(tool_results_history)} tool results into Prompt")
            if len(tool_results_history) > 8:
                print(f"⚠️ [BUG-ORCH-4] High injected tool results count: {len(tool_results_history)} — potential context bloat")
        
        # Build prompt (simplified - in production, use proper prompt engineering)
        prompt = self._build_prompt(context)
        
        # Call LLM
        response = await self._call_llm(prompt, context)
        self._pending_response = response
        
        # Phase 1.4: Store thinking blocks for Continuity Rule
        if response.thinking_blocks:
            self._last_thinking_blocks = response.thinking_blocks
            print(f"🧠 [Continuity Rule] Stored {len(response.thinking_blocks)} thinking blocks for next turn")
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.7 STEP 2.8: TURN-LOCAL CONTEXT ACCUMULATION
        # Add the AI's response to the turn buffer so the next tick can see it.
        # This prevents "Thought Amnesia" where the AI forgets its own thoughts.
        # ════════════════════════════════════════════════════════════════
        if response.text:
            self._turn_context_buffer.append({
                "role": "assistant",
                "content": response.text,
                "is_turn_local": True  # Marker to distinguish from persisted history
            })
            print(f"📝 [Turn Buffer] Added response to turn context ({len(self._turn_context_buffer)} items, {len(response.text)} chars)")
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4.7: SMART THOUGHT LOOP DETECTION (Improved)
        # Prevents Gemini-style thought loops after successful tool execution
        # ════════════════════════════════════════════════════════════════
        
        # 1. Check for TOOL CALLS (definitive action)
        has_tool_calls = bool(response.tool_calls or response.native_tool_calls)
        
        # 2. Check for HANDOFF TAG (definitive turn completion)
        # Uses the class-level RELAY_PATTERN (re.MULTILINE) + fallback.
        # The old inline regex required [!slug] at absolute end-of-string
        # which failed when garbled streaming displaced the tag mid-text.
        raw_text = response.text or ""
        _sanitized_for_handoff = self._sanitize_for_relay_scan(raw_text)
        _handoff_matches = self.RELAY_PATTERN.findall(_sanitized_for_handoff)
        if not _handoff_matches:
            _handoff_matches = self.RELAY_PATTERN_FALLBACK.findall(_sanitized_for_handoff)
        has_handoff = bool(_handoff_matches)
        finish_reason_upper = (response.finish_reason or "").upper()
        self._last_finish_reason = response.finish_reason  # Orchestra V2 (G11): Persist for RTS truncation detection
        
        # 3. Check for user-facing text content parts (not thoughts)
        text_parts = [
            p for p in (response.content_parts or []) 
            if isinstance(p, dict) and p.get("type") == "text" and p.get("text", "").strip()
        ]
        thought_parts = [
            p for p in (response.content_parts or []) 
            if isinstance(p, dict) and p.get("type") == "thought"
        ]
        
        # 4. Determine: Is this response a COMPLETE ACTION?
        # Complete = has tools, OR has handoff, OR has substantial text WITHOUT thoughts
        is_complete = (
            has_tool_calls or 
            has_handoff or 
            (text_parts and ((finish_reason_upper in ("STOP", "END_TURN", "COMPLETE", "STOP_SEQUENCE")) or not thought_parts or len(raw_text) > 100))
        )
        
        # 5. Check if we just had a successful tool (expect quicker completion)
        just_had_successful_tool = bool(
            self._content_part_fragments and 
            any(isinstance(p, dict) and p.get("type") == "tool_result" and "success" in str(p.get("content", "")).lower() 
                for p in self._content_part_fragments[-3:])  # Check last 3 parts
        )
        
        if is_complete:
            if self._consecutive_thought_count > 0:
                print(f"✅ [Thought Loop] Reset counter (was {self._consecutive_thought_count}) - "
                      f"{'tools' if has_tool_calls else 'handoff' if has_handoff else 'text'} detected")
            self._consecutive_thought_count = 0
        else:
            self._consecutive_thought_count += 1
            
            # PHASE 8.4.7 UPDATE: Heuristics Disabled for Antigravity Parity
            # We no longer force prompt or lower limits. Trust the model's reasoning.
            effective_limit = MAX_CONSECUTIVE_THOUGHTS
            
            # Only print heuristic warning, DO NOT inject forcing prompt
            if self._consecutive_thought_count >= effective_limit:
                 print(f"⚠️ [Thought Loop] Threshold reached ({self._consecutive_thought_count}), but ignoring. Trusting model.")
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 2.7: HARD THOUGHT LIMIT - FORCE SAVE & COMPLETE
            # If AI keeps thinking past the hard limit, we MUST save whatever
            # we have and complete. Otherwise the response is lost entirely.
            # ════════════════════════════════════════════════════════════════
            if self._consecutive_thought_count >= MAX_THOUGHT_HARD_LIMIT:
                print(f"🚨🚨🚨 [Thought Loop] HARD LIMIT HIT ({self._consecutive_thought_count}/{MAX_THOUGHT_HARD_LIMIT})")
                print(f"     FORCE-SAVING accumulated content to prevent data loss...")
                
                # Build whatever response we have
                emergency_note = (
                    "\n\n[System] This response was truncated because the AI exceeded the maximum "
                    f"thinking iterations ({MAX_THOUGHT_HARD_LIMIT}). The partial response above "
                    "represents work completed before the loop was terminated."
                )
                
                if self._content_part_fragments:
                    # Add emergency note to fragments
                    self._content_part_fragments.append({"type": "text", "text": emergency_note})
                    cleaned_parts = _deduplicate_content_parts(self._content_part_fragments)
                    print(f"💾 [EMERGENCY SAVE] Saving {len(cleaned_parts)} content parts")
                    self.session_manager.set_last_response(self.session_id, cleaned_parts)
                elif self._answer_fragments:
                    # Fallback to answer fragments
                    combined = "\n".join(self._answer_fragments) + emergency_note
                    print(f"💾 [EMERGENCY SAVE] Saving {len(combined)} chars of answer text")
                    self.session_manager.set_last_response(self.session_id, combined)
                else:
                    # Last resort - save the raw thought
                    fallback = (response.text[:1000] if response.text else "No response generated") + emergency_note
                    print(f"💾 [EMERGENCY SAVE] Saving fallback text: {fallback[:100]}...")
                    self.session_manager.set_last_response(self.session_id, fallback)
                
                # Force completion
                self._transition(AgentState.IDLE, f"HARD LIMIT: Thought loop terminated at {self._consecutive_thought_count}")
                self._clear_context_signals()
                self._consecutive_thought_count = 0
                # PHASE 8.4.7 STEP 2.8: Clear turn buffer on complete
                self._turn_context_buffer = []
                return TickResult.COMPLETE
        
        # DEBUG: Log response text length
        print(f"🔍 [Loop DEBUG] response.text length: {len(response.text) if response.text else 0}")
        
        # Emit the response text as thought (truncated for UI)
        if response.text:
            self._emit_thought(response.text[:500])
            # Also accumulate user-facing text (without thoughts/tool JSON) so
            # we can build a clean final answer for chat history.
            clean_text = response.text
            try:
                clean_text = re.sub(r"<thought>[\s\S]*?</thought>", "", clean_text, flags=re.IGNORECASE)
            except Exception:
                pass
            clean_text = self._extract_user_text(clean_text)
            print(f"🔍 [Loop DEBUG] clean_text length: {len(clean_text) if clean_text else 0}")
            if clean_text:
                self._answer_fragments.append(clean_text)
                print(f"🔍 [Loop DEBUG] _answer_fragments now has {len(self._answer_fragments)} items")
        
        # ════════════════════════════════════════════════════════════════
        # PHASE 9.8: CANONICAL CONTENT NORMALIZATION
        # Replaces Phase 1.7.1, 2.5, 2.6 with unified normalization layer.
        # Guarantees: No duplicates, thoughts persisted, order preserved.
        # ════════════════════════════════════════════════════════════════
        normalized_parts = self._normalize_response_content(response)
        # PHASE 9.8.2: Sanitize entries before extending (defense-in-depth)
        sanitized_parts = [_ensure_content_dict(p) for p in normalized_parts]
        sanitized_parts = [p for p in sanitized_parts if p is not None]
        self._content_part_fragments.extend(sanitized_parts)
        _total_parts = len(self._content_part_fragments)
        print(f"📦 [Phase 9.8] Accumulated {len(sanitized_parts)} normalized parts (total: {_total_parts})")
        if _total_parts > 30:
            print(f"⚠️ [BUG-ORCH-4] High accumulated parts count: {_total_parts} — potential stall risk")

        # ════════════════════════════════════════════════════════════════
        # Phase 5 Circuit Breaker: TEXT-AS-TOOL ENFORCEMENT
        # If the LLM keeps emitting tool-call JSON as text, intervene.
        # Strike 2: inject a SYSTEM warning to correct the model.
        # Strike 3: force-complete the turn — the model is degenerate.
        # ════════════════════════════════════════════════════════════════
        if self._text_as_tool_count > 0 and self.send_event:
            self.send_event("warning", {
                "type": "text_as_tool",
                "strike": self._text_as_tool_count,
                "max_strikes": self._max_text_as_tool,
            })

        if self._text_as_tool_count >= self._max_text_as_tool:
            print(
                f"🚨🚨 [Text-as-Tool] CIRCUIT BREAKER TRIPPED "
                f"({self._text_as_tool_count}/{self._max_text_as_tool}). "
                f"Force-completing turn."
            )
            safety_note = (
                "\n\n[Agentic Safety] The AI attempted to call tools by emitting "
                "JSON as plain text instead of using the structured tool-call API. "
                "After multiple attempts, the turn was terminated to prevent waste. "
                "Please retry — the issue is intermittent."
            )
            if self._content_part_fragments:
                self._content_part_fragments.append({"type": "text", "text": safety_note})
                cleaned = _deduplicate_content_parts(self._content_part_fragments)
                self.session_manager.set_last_response(self.session_id, cleaned)
            elif self._answer_fragments:
                combined = "\n".join(self._answer_fragments) + safety_note
                self.session_manager.set_last_response(self.session_id, combined)
            self._transition(AgentState.IDLE, "Text-as-Tool circuit breaker")
            self._clear_context_signals()
            self._text_as_tool_count = 0
            self._turn_context_buffer = []
            return TickResult.COMPLETE
        elif self._text_as_tool_count == 2:
            self._add_context_signal(
                "error",
                "SYSTEM ERROR: You are emitting tool calls as plain text JSON "
                "instead of using the structured tool_use API. You MUST call "
                "tools through the proper function-calling interface, NOT by "
                "writing JSON in your response text. Either call the tool "
                "correctly or respond with text only.",
                code="text_as_tool"
            )

        # RELAY HANDOFF DETECTION (Work & Delegate Pattern)
        # ALL handoffs are now deferred - they trigger after work completes
        # Skip if we already processed a handoff in this session (prevents re-detection from history)
        # PHASE 35.6: Skip entirely if relay is disabled
        if response.text and not getattr(self, '_handoff_processed', False) and self.relay_enabled:
            # PHASE 5.25: Apply Bouncer's Blindfold - strip thought/thinking/code blocks before scanning
            sanitized_text = self._sanitize_for_relay_scan(response.text)
            
            # ════════════════════════════════════════════════════════════════════
            # PHASE 9.9.3: USE LAST MATCH, NOT FIRST
            # The prompt contains example [!slug] placeholders which regex would
            # match first. The actual handoff tag is at the END of the AI's response.
            # Use findall() and take the LAST match to get the real handoff target.
            # ════════════════════════════════════════════════════════════════════
            all_matches = self.RELAY_PATTERN.findall(sanitized_text)
            # ════════════════════════════════════════════════════════════════
            # FALLBACK: If the anchored pattern found nothing, try the
            # non-anchored fallback.  Garbled heartbeat streaming can wedge
            # [!slug] mid-text (token boundary corruption).  The fallback
            # only fires when the primary scan is empty, so correctly-placed
            # tags still use the stricter anchored match.
            # ════════════════════════════════════════════════════════════════
            if not all_matches:
                all_matches = self.RELAY_PATTERN_FALLBACK.findall(sanitized_text)
                if all_matches:
                    print(f"🔄 [Relay FALLBACK] Anchored pattern missed, fallback found: {all_matches}")
            if all_matches:
                # Take the LAST match - that's the AI's actual handoff, not prompt examples
                slug = all_matches[-1]
                
                # Filter out common placeholder slugs that appear in examples
                placeholder_slugs = {'slug', 'agent', 'target', 'name', 'id'}
                if slug.lower() in placeholder_slugs:
                    # This is likely an example from the prompt - try to find a real slug
                    real_slugs = [s for s in all_matches if s.lower() not in placeholder_slugs]
                    if real_slugs:
                        slug = real_slugs[-1]  # Use the last real slug
                        print(f"🔄 [Relay] Skipped placeholder '{all_matches[-1]}', using actual slug: {slug}")
                    else:
                        # All matches are placeholders - no valid handoff
                        print(f"⚠️ [Relay] Only placeholder slugs found: {all_matches} - ignoring")
                        slug = None
                        
            if all_matches and slug:
                
                # ════════════════════════════════════════════════════════════════
                # HEARTBEAT HANDOFF CONTRACT: CHAIN RESTRICTION
                # In heartbeat mode, only the ORIGINAL heartbeat agent may
                # initiate handoffs.  If the current agent is a handoff guest
                # (not the heartbeat owner), block the chain handoff.
                # This restriction is EXCLUSIVE to heartbeat mode — normal
                # relay/chat chain handoffs are completely unaffected.
                # ════════════════════════════════════════════════════════════════
                _is_hb_mode = getattr(self, '_heartbeat_mode', False)
                _hb_owner_id = getattr(self, '_heartbeat_original_agent_id', None)
                if _is_hb_mode:
                    print(
                        f"🔍 [Heartbeat V2] Chain-block check: "
                        f"hb_mode={_is_hb_mode}, "
                        f"owner_id={_hb_owner_id!r}, "
                        f"current_id={self.current_agent_id!r}, "
                        f"current_name={self.current_agent_name}, "
                        f"slug=[!{slug}], "
                        f"match={self.current_agent_id != _hb_owner_id}"
                    )
                if _is_hb_mode and _hb_owner_id and self.current_agent_id != _hb_owner_id:
                    print(
                        f"⛔ [Heartbeat V2] Blocked chain handoff [!{slug}] from "
                        f"guest agent {self.current_agent_name} — only single-depth "
                        f"handoffs allowed in heartbeat mode"
                    )
                    self._handoff_processed = True
                    _blocked_slug = slug  # Capture before nullifying
                    slug = None  # Nullify so deferred_handoff_slug is never set

                    # ═══════════════ HALLUCINATION SCRUB ═══════════════
                    # The LLM already generated text containing [!slug] and
                    # possibly continuation after it (tool calls, more text).
                    # Scrub the tag and everything that follows from:
                    #   - response.text  (raw response)
                    #   - self._answer_fragments  (clean text accumulator)
                    #   - self._content_part_fragments  (structured parts)
                    # Then clear tool calls to prevent SOVEREIGNTY from
                    # executing hallucinated actions, force completion, and
                    # append a system-visible notice.
                    _blocked_tag = f"[!{_blocked_slug}]"

                    # Scrub response.text
                    if response.text and _blocked_tag in response.text:
                        _cut_idx = response.text.index(_blocked_tag)
                        response.text = response.text[:_cut_idx].rstrip()

                    # Scrub answer_fragments
                    _scrubbed_frags = []
                    for _frag in self._answer_fragments:
                        if _blocked_tag in _frag:
                            _cut = _frag.index(_blocked_tag)
                            _trimmed = _frag[:_cut].rstrip()
                            if _trimmed:
                                _scrubbed_frags.append(_trimmed)
                            break  # Drop all fragments after the tag
                        _scrubbed_frags.append(_frag)
                    self._answer_fragments = _scrubbed_frags

                    # Scrub content_part_fragments
                    _scrubbed_parts = []
                    _found_tag = False
                    for _part in self._content_part_fragments:
                        if _found_tag:
                            break
                        if isinstance(_part, dict) and _part.get("type") == "text":
                            _txt = _part.get("text", "")
                            if _blocked_tag in _txt:
                                _cut = _txt.index(_blocked_tag)
                                _trimmed = _txt[:_cut].rstrip()
                                if _trimmed:
                                    _scrubbed_parts.append({**_part, "text": _trimmed})
                                _found_tag = True
                                continue
                        _scrubbed_parts.append(_part)
                    self._content_part_fragments = _scrubbed_parts

                    # Clear tool calls — any tools in this response are
                    # hallucinated actions generated after the blocked handoff
                    _cleared_tools = 0
                    if response.tool_calls:
                        _cleared_tools += len(response.tool_calls)
                        response.tool_calls = []
                    if response.native_tool_calls:
                        _cleared_tools += len(response.native_tool_calls)
                        response.native_tool_calls = []
                    if response.content_parts:
                        _orig_len = len(response.content_parts)
                        response.content_parts = [
                            p for p in response.content_parts
                            if not (isinstance(p, dict) and p.get("type") in (
                                "tool_use", "function_call", "function"
                            ))
                        ]
                        _cleared_tools += _orig_len - len(response.content_parts)

                    # Force completion so loop stops and return-to-sender fires
                    response.is_complete = True

                    # Append a visible notice
                    _block_notice = (
                        "\n\n---\n*[System] Handoff to "
                        f"{_blocked_tag} was blocked — guest agents "
                        f"cannot chain-handoff during heartbeat mode.*"
                    )
                    self._answer_fragments.append(_block_notice)
                    self._content_part_fragments.append(
                        {"type": "text", "text": _block_notice}
                    )

                    print(
                        f"🧹 [Heartbeat V2] Scrubbed hallucinated content after "
                        f"{_blocked_tag} — {_cleared_tools} tool call(s) cleared, "
                        f"forcing completion for return-to-sender"
                    )

                # ═══════════════════════════════════════════════════════════════
                # PHASE 2.7 DIAGNOSTIC - DISABLED FOR CLEAN LOGS
                # ═══════════════════════════════════════════════════════════════
                # print(f"═══════════════════════════════════════════════════════════════")
                # print(f"🔄 [DIAGNOSTIC] RELAY HANDOFF DETECTED")
                # print(f"   Current Agent: {self.current_agent_name} ({self.current_agent_id})")
                # print(f"   Current Agent Slug: {self.current_agent_slug}")
                # print(f"   Handoff Target: [!{slug}]")
                # print(f"   Response Text (first 200 chars): {response.text[:200] if response.text else 'None'}...")
                # print(f"   Content Fragments Count: {len(self._content_part_fragments)}")
                # print(f"═══════════════════════════════════════════════════════════════")
                # ═══════════════════════════════════════════════════════════════
                
            if all_matches and slug:
                print(f"🔄 [Loop] Relay Handoff Detected: [!{slug}]")
                print(f"   📊 Current Agent Slug: '{self.current_agent_slug}' | Target: '{slug}'")
                
                # PHASE 35.6: SELF-HANDOFF GUARD with normalized comparison
                # Fix for Bug B: Compare alphanumeric-only versions to catch gpt51 vs gpt-5.1
                def normalize_slug(s):
                    """Strip non-alphanumeric chars and lowercase for comparison"""
                    if not s:
                        return ""
                    return ''.join(c.lower() for c in s if c.isalnum())
                
                current_normalized = normalize_slug(self.current_agent_slug)
                target_normalized = normalize_slug(slug)
                
                print(f"   📊 Normalized: current='{current_normalized}' target='{target_normalized}'")
                
                if current_normalized and target_normalized and current_normalized == target_normalized:
                    print(f"⚠️ [Loop] BLOCKING self-handoff to '{slug}' (I AM {self.current_agent_slug})")
                    # Mark handoff as processed so we don't detect it again
                    self._handoff_processed = True
                    # Emit warning so user knows handoff was blocked
                    self._emit_thought(f"⚠️ Cannot hand off to myself ({slug}). Please specify a different agent.")
                else:
                    # ALWAYS DEFER: Store the handoff slug for later
                    # If tools are present, handoff triggers after _tick_observing
                    # If no tools, handoff triggers at end of _tick_thinking before COMPLETE
                    print(f"⏳ [Relay] Deferring handoff to {slug} until after current work completes...")
                    self.deferred_handoff_slug = slug
                    self._emit_thought(f"📋 Will hand off to {slug} after completing current action...")
                    
                    # PHASE 8.3: Create HandoffMetadata for the receiving agent
                    # This tells the next agent WHO handed off to them and WHY
                    handoff_meta = HandoffMetadata(
                        source_agent_id=self.current_agent_id or "unknown",
                        source_agent_name=self.current_agent_name or "Unknown Agent",
                        trigger_message=response.text or "",
                        trigger_message_id=getattr(response, 'message_id', '') or f"msg_{datetime.now().strftime('%H%M%S')}",
                        original_requester=self.original_user_request or "User",
                        handoff_tag=f"[!{slug}]",
                        target_slug=slug,
                    )
                    
                    # Store in session metadata for the relay trigger to access
                    session = self.session_manager.get_session(self.session_id)
                    if session:
                        if not hasattr(session, 'metadata') or session.metadata is None:
                            session.metadata = {}
                        session.metadata['handoff_meta'] = handoff_meta.to_dict()
                        session.metadata['last_handoff_source'] = self.current_agent_slug
                        
                        # ════════════════════════════════════════════════════════════════
                        # PHASE 8.4.3: Chain Update MOVED to routes.py _handle_relay_async()
                        # Previously, we updated the chain HERE when the handoff tag was
                        # detected. But the Multi-Hop Guard runs LATER in routes.py, and
                        # by that time the target was already in the chain, causing valid
                        # handoffs to be blocked as "consecutive loops".
                        # The chain is now updated in routes.py AFTER the guard passes.
                        # ════════════════════════════════════════════════════════════════
                        
                        print(f"📦 [Relay] HandoffMetadata stored: {self.current_agent_name} → {slug}")

            # ════════════════════════════════════════════════════════════════
            # FAILED HANDOFF DETECTION (HEARTBEAT SAFETY NET)
            # If no valid relay tag was found but the text expresses handoff
            # intent, inject a system nudge into the turn context buffer so
            # the LLM retries with a proper [!slug] tag. Limited to 1 retry.
            #
            # BUG-HB-13 FIX: Only fire when the response has NO tool calls.
            # If the LLM is executing tools (patch_file, read_file, etc.),
            # it's actively working — intent phrases like "handoff to" in
            # such responses are descriptive planning text, not actual
            # handoff attempts.  A real failed handoff is a TEXT-ONLY
            # response that mentions handing off but lacks the [!slug] tag.
            # ════════════════════════════════════════════════════════════════
            _has_tool_calls_in_response = bool(
                response.tool_calls or response.native_tool_calls
            )
            if (
                not getattr(self, 'deferred_handoff_slug', None)
                and not getattr(self, '_handoff_processed', False)
                and not _has_tool_calls_in_response  # BUG-HB-13: skip when tools present
            ):
                _handoff_intent_phrases = [
                    "handing off to", "hand off to", "handoff to",
                    "transferring to", "passing to", "delegating to",
                    "handing control to", "passing control to",
                ]
                _lower_text = sanitized_text.lower()
                _has_handoff_intent = any(phrase in _lower_text for phrase in _handoff_intent_phrases)

                if _has_handoff_intent and getattr(self, '_heartbeat_mode', False):
                    _hb_failed_retries = getattr(self, '_hb_failed_handoff_retries', 0)
                    if _hb_failed_retries < 1:
                        self._hb_failed_handoff_retries = _hb_failed_retries + 1
                        self._turn_context_buffer.append({
                            "role": "system",
                            "content": (
                                "⚠️ HANDOFF FAILED: Your response mentioned handing off but did not "
                                "include a valid relay tag. To hand off, you MUST end your response "
                                "with a relay tag in EXACTLY this format: [!slug]\n"
                                "The slug must be the exact slug of an available agent from your "
                                "RELAY_READY catalog in the system prompt. Do NOT use model names "
                                "or display names — use the exact slug value.\n"
                                "Retry now with the correct relay tag, or continue without handing off."
                            ),
                            "is_turn_local": True,
                        })
                        response.is_complete = False
                        print(
                            f"⚠️ [Heartbeat V2] Failed handoff detected — injected nudge into "
                            f"turn buffer (retry {self._hb_failed_handoff_retries}/1)"
                        )
                    else:
                        print(
                            f"⚠️ [Heartbeat V2] Failed handoff detected again — max retries "
                            f"reached, continuing without handoff"
                        )

        elif response.text and not self.relay_enabled:
            # PHASE 35.6: Log when relay tags are ignored due to relay being disabled
            sanitized_text = self._sanitize_for_relay_scan(response.text)
            ignored_matches = self.RELAY_PATTERN.findall(sanitized_text)
            if ignored_matches:
                print(f"🔕 [Loop] Relay DISABLED - ignoring handoff tag(s): {ignored_matches}")
                try:
                    existing = set(self._ignored_handoff_tags or [])
                    for m in ignored_matches:
                        if m not in existing:
                            self._ignored_handoff_tags.append(m)
                            existing.add(m)
                except Exception:
                    self._ignored_handoff_tags = list(ignored_matches)

        # Decide next state based on response
        # ════════════════════════════════════════════════════════════════════
        # PHASE 5.13: ACTION-FIRST SOVEREIGNTY
        # Tool execution ALWAYS takes precedence over is_complete.
        # If tools are present, we MUST execute them before allowing completion.
        # This prevents "ghost tools" when Gemini sends tool+text simultaneously.
        # ════════════════════════════════════════════════════════════════════
        
        # Normalize tool calls - check BOTH parsed (tool_calls) AND native (native_tool_calls)
        effective_tool_calls = response.tool_calls or []
        
        # Convert native_tool_calls to ToolCall objects if present
        if response.native_tool_calls and not effective_tool_calls:
            for ntc in response.native_tool_calls:
                # Extract tool info from native format (OpenAI/Gemini)
                tool_name = ntc.get("function", {}).get("name") or ntc.get("name")
                tool_args = ntc.get("function", {}).get("arguments") or ntc.get("args") or ntc.get("input") or {}
                tool_id = ntc.get("id", f"call_{datetime.now().strftime('%M%S')}_native")
                
                # Parse args if string
                if isinstance(tool_args, str):
                    try:
                        tool_args = json.loads(tool_args)
                    except Exception:
                        tool_args = {"raw": tool_args}
                
                if tool_name:
                    effective_tool_calls.append(ToolCall(
                        id=tool_id,
                        tool=tool_name,
                        params=tool_args,
                        requires_approval=tool_name not in ['read_file', 'list_directory', 'search_files']
                    ))
                    print(f"🔄 [SOVEREIGNTY] Normalized native tool call: {tool_name}")
        
        # PROMPT 7.5: UNIVERSAL SOURCE RULE (Ghost Extraction)
        # If native/parsed failed, scan content_parts for "Tool Ghosting" (Logic/UI Desync fix)
        if not effective_tool_calls and response.content_parts:
             for part in response.content_parts:
                  p_type = part.get('type')
                  # Handle both Claude ('tool_use') and OpenAI ('function_call') styles
                  if p_type in ('tool_use', 'function_call', 'function'):
                       # Extract tool info
                       t_name = part.get('tool') or part.get('name') or part.get('function', {}).get('name') or part.get('name')
                       # Handle OpenAI 'function' nesting or flat 'function_call'
                       t_params = part.get('params') or part.get('arguments') or part.get('function', {}).get('arguments') or {}
                       t_id = part.get('id', part.get('call_id', f"call_{datetime.now().strftime('%M%S')}_ghost"))
                       
                       if t_name:
                            # T1.4: Skip server-executed tools — already completed
                            # by the provider's servers during streaming. Their
                            # content_parts entries are for persistence only.
                            if t_name in _SERVER_EXECUTED_TOOLS or part.get('server_executed'):
                                print(f"⏭️ [Universal Source] Skipping server-executed tool: {t_name}")
                                continue

                            # Parse args if string
                            if isinstance(t_params, str):
                                try:
                                    t_params = json.loads(t_params)
                                except Exception:
                                    t_params = {"raw": t_params}
                            
                            print(f"👻 [Universal Source] Extracted ghost tool from content part: {t_name}")
                            effective_tool_calls.append(ToolCall(
                                id=t_id,
                                tool=t_name,
                                params=t_params,
                                requires_approval=t_name not in ['read_file', 'list_directory', 'search_files']
                            ))
        
        if effective_tool_calls:
            print(f"⚡ [SOVEREIGNTY] Found {len(effective_tool_calls)} tool call(s) - FORCING execution (ignoring is_complete={response.is_complete})")
            
            # ════════════════════════════════════════════════════════════════
            # FINAL RESPONSE MODE: If awaiting final response, block ALL tools
            # and use only text response to give user a proper answer
            # ════════════════════════════════════════════════════════════════
            if self._awaiting_final_response:
                print(f"🎯 [FINAL RESPONSE] Tools blocked - extracting text response only")
                self._awaiting_final_response = False  # Reset flag
                
                # Extract any text the LLM provided alongside tool calls
                final_text = ""
                if self._answer_fragments:
                    # PHASE 2.2: Deduplicate intros from multi-tick responses
                    final_text = _deduplicate_intros(self._answer_fragments)
                elif response.text:
                    final_text = self._extract_user_text(response.text)
                
                if not final_text:
                    # Generate a completion summary if no text was provided
                    final_text = self._build_completion_summary()
                
                if final_text:
                    # Phase 1.7.1: Hybrid Persistence - Use structured parts if available
                    if self._content_part_fragments:
                        # PHASE 2.5: Deduplicate before saving
                        cleaned_parts = _deduplicate_content_parts(self._content_part_fragments)
                        
                        # PHASE 03.01.D: Guarantee final text part exists
                        # If we have tool widgets but no text part, append the confirmation
                        if self._feature_flags and self._feature_flags.get("p3_01_final_text_part_required"):
                            has_text_part = any(
                                isinstance(p, dict) and p.get('type') == 'text' and p.get('text', '').strip()
                                for p in cleaned_parts
                            )
                            if not has_text_part:
                                tool_use_by_id = {}
                                for p in cleaned_parts:
                                    if isinstance(p, dict) and p.get('type') == 'tool_use':
                                        tid = p.get('id')
                                        if tid:
                                            tool_use_by_id[tid] = p

                                confirmation_text = ""
                                # Prefer an artifact-oriented confirmation if present.
                                for tid, tu in reversed(list(tool_use_by_id.items())):
                                    tool_name = tu.get('tool') or tu.get('name')
                                    params = tu.get('params') or tu.get('input') or {}
                                    title = ""
                                    if isinstance(params, dict):
                                        title = str(params.get('title') or "").strip()
                                    if tool_name in ('create_artifact', 'update_artifact', 'todo_write'):
                                        verb = 'Created' if tool_name == 'create_artifact' else 'Updated'
                                        if tool_name == 'todo_write':
                                            verb = 'Updated'
                                        if title:
                                            confirmation_text = f"Done — {verb.lower()} artifact “{title}”."
                                        else:
                                            confirmation_text = f"Done — {verb.lower()} artifact."
                                        break

                                if not confirmation_text:
                                    has_any_tools = any(
                                        isinstance(p, dict) and p.get('type') in ('tool_use', 'tool_result')
                                        for p in cleaned_parts
                                    )
                                    if has_any_tools:
                                        confirmation_text = "Done."

                                if not confirmation_text and final_text:
                                    confirmation_text = final_text
                                if not confirmation_text:
                                    confirmation_text = self._build_completion_summary()

                                cleaned_parts.append({"type": "text", "text": confirmation_text})
                                print(f"📝 [FINAL TEXT] Appended confirmation: {confirmation_text[:60]}...")
                        
                        self.session_manager.set_last_response(self.session_id, cleaned_parts)
                    else:
                        self.session_manager.set_last_response(self.session_id, final_text)
                
                self._emit_thought("✅ Task complete - final response delivered")
                self._transition(AgentState.IDLE, "Final response delivered (tools blocked)")
                self._clear_context_signals()
                # PHASE 8.4.7 STEP 2.8: Clear turn buffer on complete
                self._turn_context_buffer = []
                return TickResult.COMPLETE
            
            # Has tool calls - check if needs approval
            tool_call = effective_tool_calls[0]  # Process one at a time
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 5.14: SEMANTIC DUPLICATE DETECTION (Content-Aware Bouncer)
            # Only block if the EXACT SAME operation (all args) was already done.
            # Different patches to the same file are ALLOWED.
            # ════════════════════════════════════════════════════════════════
            tool_name = tool_call.tool
            tool_params = tool_call.params or {}
            
            # Create a content-aware hash of the FULL operation (not just path)
            import hashlib
            # Include ALL parameters in the hash, sorted for consistency
            # PHASE 37: Normalize meta-tool params for semantic dedup.
            # set_task_boundary changes status/summary text each call but is functionally
            # identical if the task_name is the same.  recall with the same key is idempotent.
            # Without normalization Gemini spams these across turns.
            if tool_name == 'set_task_boundary' and isinstance(tool_params, dict):
                identity = str(
                    tool_params.get('task_name')
                    or tool_params.get('name')
                    or tool_params.get('task')
                    or ""
                ).strip()
                sorted_params_str = json.dumps({'_n': 'set_task_boundary', 'task_name': identity}, sort_keys=True)
            elif tool_name in ('recall', 'remember', 'forget') and isinstance(tool_params, dict):
                identity = str(tool_params.get('key') or '').strip()
                sorted_params_str = json.dumps({'_n': tool_name, 'key': identity}, sort_keys=True)
            else:
                sorted_params_str = json.dumps(tool_params, sort_keys=True, default=str)
            # BUG-HB-17: For file-mutating tools, include file mtime in hash.
            # Same-params patch_file is NOT a duplicate if the file changed since
            # the last execution (e.g. another patch modified the file in between).
            # Without this, heartbeat checklists with repeated identical lines
            # (e.g. "- [] Review the responce" x2) cause the dedup to block the
            # second legitimate patch after the first one succeeds.
            _dedup_file_discriminator = ""
            if tool_name in ('patch_file', 'write_file', 'create_file') and isinstance(tool_params, dict):
                import os
                _dedup_fpath = tool_params.get('path') or tool_params.get('file') or ''
                if _dedup_fpath:
                    try:
                        _dedup_resolved = os.path.join(str(self.project_root), _dedup_fpath) if not os.path.isabs(_dedup_fpath) else _dedup_fpath
                        _dedup_file_discriminator = f":mtime={os.path.getmtime(_dedup_resolved)}"
                    except OSError:
                        pass
            operation_hash = hashlib.md5(f"{tool_name}:{sorted_params_str}{_dedup_file_discriminator}".encode()).hexdigest()[:12]
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 9.4.6: RE-VERIFY KEYWORD BYPASS (User Authority)
            # If user explicitly asks to re-read/verify, skip the semantic block.
            # ════════════════════════════════════════════════════════════════
            RE_VERIFY_KEYWORDS = ["re-read", "again", "updated", "changed", "externally", "refresh", "modified", "verify", "current", "check", "now"]
            should_bypass = False
            if hasattr(self, '_original_request') and self._original_request:
                msg_lower = self._original_request.lower()
                if any(kw in msg_lower for kw in RE_VERIFY_KEYWORDS):
                    should_bypass = True
                    print(f"🔓 [USER AUTHORITY] Re-verify keyword detected - bypassing semantic block for {tool_name}")
            
            # Check if this EXACT operation was already done (unless bypass is active)
            # PHASE 9.4.8: Exempt read_file - reads are idempotent and harmless to repeat
            # This is consistent with line 2017 which also exempts read_file
            # Let VFS cache handle optimization instead of blocking here
            if operation_hash in self._completed_operation_hashes and not should_bypass and tool_name != 'read_file':
                print(f"🛑 [SEMANTIC BLOCK] Operation {tool_name} with hash {operation_hash} already executed")
                self._emit_thought(f"🛑 Skipping duplicate operation: {tool_name}")
                
                # Phase 06.1-A1: Add as notice (not error - this is not a failure)
                self._add_context_signal(
                    "notice",
                    f"[System: The exact {tool_name} operation you requested was already executed "
                    "with identical parameters. Provide your final answer to the user or try a different operation.]",
                    code="duplicate_op"
                )
                
                # ════════════════════════════════════════════════════════════════
                # PHASE 06.1-C1: SYNTHETIC TERMINAL EVENTS FOR BLOCKED TOOLS
                # Emit tool_result with status=skipped so UI doesn't show stuck cards
                # ════════════════════════════════════════════════════════════════
                if self.send_event:
                    call_id = getattr(tool_call, 'id', None) or f"blocked_{tool_name}_{operation_hash[:8]}"
                    _skip_result = ToolResult(
                        tool=tool_name,
                        success=True,
                        output="Skipped: identical operation already executed.",
                        error="",
                        artifacts=[]
                    )
                    _skip_recall_fields = _build_tool_recall_fields(
                        tool_name=tool_name,
                        params={**tool_params, "skip_reason": "duplicate_operation"},
                        result=_skip_result,
                        project_root=str(self.project_root),
                        call_id=call_id,
                        status="skipped",
                    )
                    self.send_event("tool_result", {
                        "tool": tool_name,
                        "name": tool_name,
                        "success": True,
                        "output": "Skipped: identical operation already executed.",
                        "call_id": call_id,
                        "id": call_id,
                        "status": "skipped",
                        "artifacts": [],
                        **_skip_recall_fields
                    })
                    print(f"📤 [Phase 06.1-C1] Emitted synthetic tool_result(skipped) for {tool_name}")
                
                # Transition to THINKING to let AI respond naturally
                self._transition(AgentState.THINKING, f"Duplicate {tool_name} blocked - awaiting AI response")
                return TickResult.CONTINUE
            else:
                tool_path = tool_params.get("path", tool_params.get("file", ""))
                if tool_name == 'read_file' and operation_hash in self._completed_operation_hashes:
                    print(f"📖 [SEMANTIC EXEMPT] read_file is idempotent - allowing repeat (VFS cache will optimize)")
                else:
                    print(f"✅ [SEMANTIC PASS] {tool_name}('{tool_path}') hash={operation_hash} is NEW - allowing execution")
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 11: CENTRALIZED CIRCUIT BREAKER EVALUATION
            # Replaces the previous inline three-level detection with a single
            # call to the circuit_breaker module's evaluate_tool_proposal().
            # ════════════════════════════════════════════════════════════════
            signature = self._get_tool_signature(tool_call)
            is_read_tool = tool_call.tool in self._cb_config.read_tools
            total_ops = sum(len(s) for s in self._completed_operations.values())
            
            cb_decision = evaluate_tool_proposal(
                state=self._cb_state,
                signature=signature,
                tool_name=tool_call.tool,
                is_read_tool=is_read_tool,
                total_completed_ops=total_ops,
                config=self._cb_config,
            )
            
            # Inject warning if approaching threshold (but not yet triggered)
            if cb_decision.inject_warning and cb_decision.warning_message:
                self._add_context_signal("warning", cb_decision.warning_message, code="tool_repeat_warning")
                global_count = self._cb_state.global_counts.get(signature, 0)
                self._emit_thought(f"⚠️ Warning: Tool '{tool_call.tool}' called {global_count} times")
            
            if cb_decision.triggered:
                trigger = cb_decision.trigger
                is_pattern_loop = trigger.reason == "repeating_workflow_pattern"
                
                # Emit diagnostic thought
                if is_pattern_loop:
                    self._emit_thought(
                        f"⚠️ Detected repeating workflow pattern - "
                        f"treating this as a loop and stopping further tool runs."
                    )
                else:
                    self._emit_thought(
                        f"⚠️ {trigger.message}"
                    )
                
                # Phase 11: Emit SSE warning event for real-time UI notification
                if self.send_event:
                    self.send_event("warning", {
                        "type": "circuit_breaker",
                        "reason": trigger.reason,
                        "message": trigger.message,
                        "tool": trigger.tool_name,
                        "repeat_count": trigger.repeat_count,
                        "global_repeat_count": trigger.global_repeat_count,
                    })
                
                # ════════════════════════════════════════════════════════════════
                # PHASE 06.1-C1: SYNTHETIC TERMINAL EVENTS FOR BLOCKED TOOLS
                # Emit tool_result with status=skipped so UI doesn't show stuck cards
                # ════════════════════════════════════════════════════════════════
                if self.send_event:
                    call_id = getattr(tool_call, 'id', None) or f"loop_{tool_call.tool}_{signature[:8]}"
                    _loop_skip_result = ToolResult(
                        tool=tool_call.tool,
                        success=True,
                        output="Skipped: loop detection triggered.",
                        error="",
                        artifacts=[]
                    )
                    _loop_skip_recall_fields = _build_tool_recall_fields(
                        tool_name=tool_call.tool,
                        params={**(tool_call.params or {}), "skip_reason": "loop_detection"},
                        result=_loop_skip_result,
                        project_root=str(self.project_root),
                        call_id=call_id,
                        status="skipped",
                    )
                    self.send_event("tool_result", {
                        "tool": tool_call.tool,
                        "name": tool_call.tool,
                        "success": True,
                        "output": "Skipped: loop detection triggered.",
                        "call_id": call_id,
                        "id": call_id,
                        "status": "skipped",
                        "artifacts": [],
                        **_loop_skip_recall_fields
                    })
                    print(f"📤 [Phase 06.1-C1] Emitted synthetic tool_result(skipped) for loop-blocked {tool_call.tool}")

                # Prefer all previously aggregated user-facing explanation text.
                if self._answer_fragments:
                    # PHASE 2.2: Deduplicate intros from multi-tick responses
                    final_text = _deduplicate_intros(self._answer_fragments)
                else:
                    # Fall back to cleaned version of this response, then to
                    # the last tool result output if nothing remains.
                    final_text = self._extract_user_text(response.text or "")
                    if not final_text:
                        session_after = self._get_session()
                        if session_after.last_tool_result and session_after.last_tool_result.output:
                            final_text = session_after.last_tool_result.output
                        else:
                            final_text = ""

                # Always append a concise safety note so the user knows why we stopped
                if is_pattern_loop:
                    safety_note = (
                        "\n\n[Agentic Safety] I detected that I was repeating the same workflow pattern. "
                        "I've already completed this sequence of actions, so to avoid an infinite loop "
                        "I'm stopping here. The task may be complete, or you may need to provide more "
                        "specific instructions for the next step."
                    )
                elif trigger.reason == "stall_no_progress":
                    safety_note = (
                        "\n\n[Agentic Safety] I detected that I was making tool calls without making "
                        "meaningful progress. To avoid wasting resources, I'm stopping here. "
                        "If you'd like me to continue, please send a new message with 'continue' "
                        "or more specific instructions."
                    )
                else:
                    safety_note = (
                        "\n\n[Agentic Safety] I detected that I was proposing the exact same tool call "
                        "multiple times in a row. I've already executed this tool once, so to avoid an "
                        "infinite loop I am not running it again. If you need another change, please "
                        "send a new message with more specific instructions."
                    )

                combined = (final_text or "") + safety_note
                
                # Phase 1.7.1: Hybrid Persistence
                if self._content_part_fragments:
                    self._content_part_fragments.append({"type": "text", "text": safety_note})
                    # PHASE 2.5: Deduplicate before saving
                    cleaned_parts = _deduplicate_content_parts(self._content_part_fragments)
                    self.session_manager.set_last_response(self.session_id, cleaned_parts)
                else:
                    self.session_manager.set_last_response(self.session_id, combined)
                self._clear_context_signals()
                self._transition(AgentState.IDLE, f"Circuit breaker: {trigger.reason}")
                # PHASE 8.4.7 STEP 2.8: Clear turn buffer on complete
                self._turn_context_buffer = []
                print(f"🛑 [Phase 11] Circuit breaker fired: {trigger.reason} — {trigger.message}")
                return TickResult.COMPLETE
            
            # Store pending tool
            self.session_manager.set_pending_tool(self.session_id, tool_call)
            
            if tool_call.requires_approval:
                # Must route through PLANNING to reach TOOL_APPROVAL (state machine rule)
                self._transition(AgentState.PLANNING, f"Tool {tool_call.tool} requires approval - validating")
                return TickResult.CONTINUE
            else:
                self._transition(AgentState.EXECUTING, f"Executing tool: {tool_call.tool}")
                return TickResult.CONTINUE
        
        elif response.is_complete:
            # ════════════════════════════════════════════════════════════════
            # BUG-HB-16 FIX: Hoist _is_heartbeat_beat detection BEFORE the
            # sovereignty if/else block.  Previously it was defined inside
            # the `else` branch, so when deferred_handoff_slug was set the
            # variable was never created → NameError crashed the generator
            # and the deferred handoff never fired.
            # ════════════════════════════════════════════════════════════════
            _is_heartbeat_beat = False
            try:
                _hb_session = self.session_manager.get_session(self._session_id)
                _hb_meta = getattr(_hb_session, 'metadata', None) or {}
                _is_heartbeat_beat = bool(_hb_meta.get('heartbeat_v2'))
            except Exception:
                pass
            if not _is_heartbeat_beat and self._original_request:
                _req_lower = self._original_request.lower()
                _is_heartbeat_beat = (
                    _req_lower.startswith('read heartbeat.md')
                    or 'heartbeat runtime has just been activated' in _req_lower
                    or 'heartbeat planner beat' in _req_lower
                )

            # ════════════════════════════════════════════════════════════════
            # PHASE 5.17: HANDOFF SOVEREIGNTY
            # A handoff is a valid conclusion - do NOT force continuation if 
            # the agent has already passed the baton to another agent.
            # ════════════════════════════════════════════════════════════════
            if self.deferred_handoff_slug:
                print(f"👑 [HANDOFF SOVEREIGNTY] Valid handoff to '{self.deferred_handoff_slug}' detected - bypassing premature stop check")
            else:
                # PHASE 9.4.7: SMART PREMATURE STOP DETECTION (Respects User Intent)
                # Only force continuation if user explicitly asked for modifications
                last_tool = self._last_executed_tool_name
                reads = len(self._completed_operations.get('read_file', set()))
                writes = len(self._completed_operations.get('write_file', set())) + len(self._completed_operations.get('patch_file', set())) + len(self._completed_operations.get('create_file', set()))
                # Phase 4 fix: Count artifact writes as real work — heartbeat beats
                # use set_task_boundary + todo_write instead of file writes.
                artifact_writes = (
                    len(self._completed_operations.get('create_artifact', set()))
                    + len(self._completed_operations.get('update_artifact', set()))
                    + len(self._completed_operations.get('todo_write', set()))
                    + len(self._completed_operations.get('set_task_boundary', set()))
                )

                # Check if user's request indicates modification intent
                user_wants_modification = False
                user_forbids_modification = False

                if self.original_user_request and not _is_heartbeat_beat:
                    request_lower = self.original_user_request.lower()

                    # Keywords that indicate user wants modifications
                    modification_keywords = ['fix', 'change', 'update', 'modify', 'improve', 'add', 'remove',
                                            'delete', 'refactor', 'edit', 'patch', 'implement', 'create']
                    user_wants_modification = any(keyword in request_lower for keyword in modification_keywords)

                    # Keywords that indicate user does NOT want modifications
                    readonly_keywords = ['don\'t modify', 'don\'t change', 'do not modify', 'do not change',
                                        'just read', 'just show', 'only read', 'without modifying',
                                        'without changing', 'what does', 'how does', 'explain', 'is this fixed', 'is it fixed',
                                        'is this verified', 'is it verified', 'is this done', 'is it done']
                    user_forbids_modification = any(keyword in request_lower for keyword in readonly_keywords)

                # Only force continuation if:
                # 1. User explicitly wants modifications AND
                # 2. User hasn't forbidden modifications AND
                # 3. We've read files but not written anything (including artifact writes)
                # 4. NOT a heartbeat beat (autonomous — no user intent to infer)
                if reads > 0 and writes == 0 and artifact_writes == 0 and user_wants_modification and not user_forbids_modification and not _is_heartbeat_beat:
                    print(f"🛑 [Loop] Premature stop detected (Read={reads}, Write={writes}). User requested modifications. Forcing continuation.")
                    # Phase 06.1-A1: Add as notice (not error - this is guidance)
                    self._add_context_signal(
                        "notice",
                        "SYSTEM NOTICE: You have read the file but haven't applied the changes requested by the user. You must now use 'patch_file', 'write_file', or 'create_file' to complete the task.",
                        code="premature_stop"
                    )

                    # Check for infinite loop (if we already forced this once)
                    if getattr(self, '_forced_continuation_count', 0) > 2:
                        print("⚠️ [Loop] Max forced continuations reached. Letting it stop.")
                    else:
                        self._forced_continuation_count = getattr(self, '_forced_continuation_count', 0) + 1
                        self._transition(AgentState.THINKING, "Forcing continuation after read-only stop")
                        return TickResult.CONTINUE
                elif reads > 0 and writes == 0 and user_forbids_modification:
                    print(f"✅ [Loop] Read-only operation complete. User explicitly requested no modifications.")

            # ════════════════════════════════════════════════════════════════
            # HEARTBEAT COMPLETION GUARD (heartbeat-chat-flow-stabilization)
            # If this is a heartbeat beat and the response already contains a
            # standalone HEARTBEAT_OK, bypass ALL auto-continuation logic.
            # Without this, phrases like "next step" or "I will now" in the
            # completion summary trigger BUG-15 auto-continuation, causing the
            # model to repeat its review 2-3x within the same beat.
            # ════════════════════════════════════════════════════════════════
            _heartbeat_completion_bypass = False
            if _is_heartbeat_beat and response.text and 'HEARTBEAT_OK' in response.text:
                # Verify it's a standalone signal, not embedded in a larger word
                # BUG-HB-15 FIX: Strip markdown formatting before comparison.
                # LLMs naturally bold the signal as **HEARTBEAT_OK** or _HEARTBEAT_OK_
                # which fails exact-match checks.
                # Two-stage clean: strip bullet prefix, then strip markdown markers.
                for _hb_line in response.text.splitlines():
                    _hb_stripped = _hb_line.strip()
                    # Stage 1: Remove leading bullet prefix (- or *)
                    _hb_no_bullet = _hb_stripped
                    if _hb_no_bullet.startswith('- '):
                        _hb_no_bullet = _hb_no_bullet[2:]
                    elif _hb_no_bullet.startswith('* '):
                        _hb_no_bullet = _hb_no_bullet[2:]
                    # Stage 2: Strip markdown bold/italic/heading markers from edges
                    _hb_cleaned = _hb_no_bullet.strip('*_# ')
                    if (
                        _hb_cleaned == 'HEARTBEAT_OK'
                        or _hb_cleaned.endswith(': HEARTBEAT_OK')
                    ):
                        _heartbeat_completion_bypass = True
                        print(f"🏁 [Heartbeat] HEARTBEAT_OK detected in response — bypassing auto-continuation")
                        break

            # ════════════════════════════════════════════════════════════════
            # BUG-15: AUTONOMOUS CONTINUATION (Industry Standard — OpenClaw Parity)
            # In heartbeat/auto mode, the model often stops after a handful of tool
            # calls because it hits output token limits or decides "good enough for
            # now". For interactive chat this is fine — the user sends "continue".
            # But in autonomous mode, the next beat may be HOURS away, so a premature
            # stop wastes the entire interval. Detect continuation signals and
            # re-invoke the model within the same beat.
            # ════════════════════════════════════════════════════════════════
            if self.auto_approve and not self.deferred_handoff_slug and not _heartbeat_completion_bypass:
                if self._auto_continuation_count < self._MAX_AUTO_CONTINUATIONS:
                    _should_continue = False
                    _continue_reason = ""

                    # Signal 1: Model was cut off mid-output (finish_reason=length/max_tokens)
                    if finish_reason_upper in ("LENGTH", "MAX_TOKENS"):
                        _should_continue = True
                        _continue_reason = f"finish_reason={response.finish_reason}"

                    # Signal 2: Model tried to call a tool via text (XML or JSON patterns)
                    elif response.text and (
                        any(
                            tag in response.text.lower() for tag in (
                                '<tool_code>', '<tool_call>', '<functioncall:',
                                '<function_call>', '<invoke name',
                            )
                        ) or
                        # BUG-15.2: JSON-style functionCall (Gemini emits this when
                        # tools are disabled via Phase 40 toolConfig mode=NONE)
                        '"functioncall"' in response.text.lower() or
                        '"function_call"' in response.text.lower()
                    ):
                        _should_continue = True
                        _continue_reason = "text-as-tool tags detected"

                    # Signal 3: Model explicitly describes next steps (strong intent signals)
                    elif response.text:
                        _lower_resp = response.text[-800:].lower()
                        _continuation_signals = [
                            'next step', 'next, i', 'now i\'ll', 'i will now',
                            'moving on to', 'proceeding to', 'let me now',
                            'i\'ll start by', 'i\'m now', 'i am now',
                            'let\'s move on', 'next i\'ll', 'next i will',
                            'i\'ll begin', 'following this', 'then i\'ll',
                            'first, i', 'after that', 'after this',
                            'starting with', 'let me start', 'i\'ll then',
                            'i will then', 'then i will', 'i\'ll now',
                            'i will begin', 'i\'ll continue',
                        ]
                        if any(sig in _lower_resp for sig in _continuation_signals):
                            _should_continue = True
                            _continue_reason = "explicit continuation intent in text"

                    if _should_continue:
                        self._auto_continuation_count += 1
                        # BUG-15.2: If _awaiting_final_response was set (by Phase
                        # 03.01.B or safety limit), clear it so tools get re-enabled
                        # on the next LLM call. Otherwise the model is stuck in a
                        # text-only loop where it keeps emitting tool calls as text.
                        if self._awaiting_final_response:
                            self._awaiting_final_response = False
                            print(
                                f"🔓 [BUG-15.2] Cleared _awaiting_final_response "
                                f"(tools re-enabled for continuation)"
                            )
                        print(
                            f"🔄 [BUG-15] Auto-continuation "
                            f"{self._auto_continuation_count}/{self._MAX_AUTO_CONTINUATIONS}: "
                            f"{_continue_reason}"
                        )
                        self._add_context_signal(
                            "system",
                            "You are in autonomous mode. Continue working on your remaining "
                            "tasks. Do not repeat completed work. If all tasks are truly "
                            "complete, provide a final summary.",
                            code="auto_continue"
                        )
                        self._transition(
                            AgentState.THINKING,
                            f"Auto-continuation ({_continue_reason})"
                        )
                        return TickResult.CONTINUE
                elif self._auto_continuation_count >= self._MAX_AUTO_CONTINUATIONS:
                    print(
                        f"⚠️ [BUG-15] Max auto-continuations reached "
                        f"({self._MAX_AUTO_CONTINUATIONS}). Allowing turn to complete."
                    )

            # PROMPT 4 FIX: Only store last_response when response is truly final.
            # Prefer the aggregated user-facing text across the run, so the
            # final chat message reflects the full explanation, not just the
            # last raw LLM payload (which might contain thoughts/tools).
            print(f"[Loop DEBUG] processing is_complete. text len: {len(response.text) if response.text else 0}")
            final_text = ""
            if self._answer_fragments:
                # PHASE 2.2: Deduplicate intros from multi-tick responses
                final_text = _deduplicate_intros(self._answer_fragments)
            elif response.text:
                final_text = self._extract_user_text(response.text)
            
            # PHASE 3.5: Fail-safe for "Silent Continuation"
            # If the LLM sees the tool result and just says "STOP" (empty text),
            # we MUST provide a user-facing summary or the frontend will hang.
            if not final_text:
                session_chk = self._get_session()
                if session_chk.last_tool_result:
                    ltr = session_chk.last_tool_result
                    status = "success" if ltr.success else "failed"
                    
                    tool_name = getattr(self, "_last_executed_tool_name", "Tool Action")
                    
                    # Create a sensible default message
                    final_text = (
                        f"Executed `{tool_name}` ({status}).\n"
                        f"Output: {str(ltr.output)[:200] + '...' if len(str(ltr.output)) > 200 else str(ltr.output)}"
                    )
                else:
                    final_text = "Task completed."

            if final_text:
                # Phase 1.7.1: Hybrid Persistence
                if self._content_part_fragments:
                    # PHASE 2.5: Deduplicate before saving
                    cleaned_parts = _deduplicate_content_parts(self._content_part_fragments)
                    print(f"💾 [Loop PERSIST] Saving CONTENT PARTS response: {len(cleaned_parts)} parts")
                    self.session_manager.set_last_response(self.session_id, cleaned_parts)
                else:
                    print(f"💾 [Loop PERSIST] Saving FINAL TEXT response: {final_text[:100]}...")
                    self.session_manager.set_last_response(self.session_id, final_text)
            
            # DEFERRED HANDOFF TRIGGER: If a handoff was requested (but no tools), trigger it now
            # DEFERRED HANDOFF TRIGGER: If a handoff was requested (but no tools), trigger it now
            if self.deferred_handoff_slug:
                if session.pending_tool:
                     print(f"🛑 [Relay] BLOCKING deferred handoff to {self.deferred_handoff_slug} due to PENDING TOOL logic.")
                     self.deferred_handoff_slug = None
                else:
                    print(f"🔄 [Relay] Triggering deferred handoff to {self.deferred_handoff_slug} (no tools path)")
                    self.handoff_slug = self.deferred_handoff_slug
                    self.deferred_handoff_slug = None
                    # RC-3: Finalize response before handoff to prevent data loss
                    self._finalize_response("DEFERRED_HANDOFF")
                    self._transition(AgentState.IDLE, f"Handoff to {self.handoff_slug}")
                    # PHASE 8.4.7 STEP 2.8: Clear turn buffer on handoff
                    self._turn_context_buffer = []
                    print(f"🧹 [Turn Buffer] Cleared on HANDOFF")
                    return TickResult.HANDOFF
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 9.4.8: INDUSTRY-STANDARD GHOST TOOL DETECTION
            # Ghost = tool_use block with no matching tool_result in content parts
            # This mirrors the Anthropic content-part model and aligns with routes.py
            # ════════════════════════════════════════════════════════════════
            MAX_GHOST_TOOL_RETRIES = 3

            # Collect all tool_use IDs and tool_result IDs from content fragments
            tool_use_ids = set()
            tool_result_ids = set()

            for part in getattr(self, '_content_part_fragments', []):
                if isinstance(part, dict):
                    if part.get('type') == 'tool_use':
                        tool_use_ids.add(part.get('id'))
                    elif part.get('type') == 'tool_result':
                        tool_result_ids.add(part.get('tool_use_id'))

            # Ghost tools = tool_use without matching tool_result
            ghost_tool_ids = tool_use_ids - tool_result_ids

            if ghost_tool_ids:
                self._ghost_tool_retry_count += 1

                # Safety valve: After MAX retries, give up and clear the ghosts
                if self._ghost_tool_retry_count > MAX_GHOST_TOOL_RETRIES:
                    print(f"⚠️ [Ghost Hunter] Max retries ({MAX_GHOST_TOOL_RETRIES}) reached. Clearing {len(ghost_tool_ids)} ghost tool(s).")
                    # Remove only the orphaned tool_use blocks (not ones with results)
                    self._content_part_fragments = [
                        p for p in self._content_part_fragments 
                        if not (p.get('type') == 'tool_use' and p.get('id') in ghost_tool_ids)
                    ]
                    self._ghost_tool_retry_count = 0
                    # Add warning to response
                    warning = "\n\n⚠️ [System] Detected unexecutable tool calls. Cleared and continuing."
                    self._answer_fragments.append(warning)
                else:
                    print(f"👻 [Ghost Hunter] {len(ghost_tool_ids)} unpaired tool_use(s): {ghost_tool_ids}")
                    print(f"👻 [Ghost Hunter] Retry {self._ghost_tool_retry_count}/{MAX_GHOST_TOOL_RETRIES} - Forcing tool execution.")
                    # Phase 06.1-A1: Ghost tool is a real error
                    self._add_context_signal(
                        "error",
                        "SYSTEM ERROR: You emitted a 'tool_use' block but failed to register the function call. You must STRICTLY call the tool or respond with text only.",
                        code="ghost_tool"
                    )
                    self._transition(AgentState.THINKING, "Ghost Tool Detected - Retrying")
                    return TickResult.CONTINUE

            # ════════════════════════════════════════════════════════════════
            # PHASE 9.9.2: THE WATCHMAN (Empty/Thought-Only Guard)
            # Prevents premature "Task completed" (RC-2) on hidden thoughts.
            # ════════════════════════════════════════════════════════════════
            has_content = len(self._content_part_fragments) > 0
            has_visible_text = any(p.get('type') == 'text' and p.get('text', '').strip() for p in self._content_part_fragments)
            has_thoughts = any(p.get('type') == 'thought' for p in self._content_part_fragments)
            
            # CASE 1: Truly Empty Response (Silence)
            if not has_content:
                self._empty_response_count += 1
                print(f"🛑 [The Watchman] Empty response detected ({self._empty_response_count}/{self._max_empty_responses}). Injecting Nudge.")
                
                # PHASE 9.9.4: Check if we've exceeded max empty response retries
                if self._empty_response_count >= self._max_empty_responses:
                    print(f"⚠️ [The Watchman] Max empty responses reached ({self._max_empty_responses}). Breaking loop with graceful exit.")
                    # Inject a meaningful error message instead of continuing the loop
                    agent_name = self.current_agent_name or "AI"
                    error_msg = f"⚠️ **Communication Issue Detected**\n\nI ({agent_name}) encountered repeated empty responses from the API ({self._empty_response_count} attempts). This usually indicates:\n- A temporary API issue\n- Message format incompatibility\n\nThe previous work was saved. Please try again or select a different agent."
                    self._answer_fragments.append(error_msg)
                    self._transition(AgentState.ERROR, "Max empty responses - graceful exit")
                    self._finalize_response("EMPTY_RESPONSE_LIMIT")
                    return TickResult.COMPLETE
                
                # Phase 06.1-A1: Empty response is an error
                self._add_context_signal(
                    "error",
                    "SYSTEM NOTICE: You returned an empty response. You must output a thought, a tool call, or a text message.",
                    code="empty_response"
                )
                self._transition(AgentState.THINKING, "Empty response - nudging")
                return TickResult.CONTINUE

            # CASE 2: Thought-Only Response (Chain of Thought / Hidden Reasoning)
            if has_thoughts and not has_visible_text:
                # Reset empty response counter on valid thought content
                self._empty_response_count = 0
                print("🧠 [The Watchman] Thought-Only response detected. Continuing chain.")
                self._transition(AgentState.THINKING, "Extended thinking...")
                return TickResult.CONTINUE

            # Valid response with content - reset empty response counter
            self._empty_response_count = 0
            self._transition(AgentState.IDLE, "Task completed - no further action needed")
            self._clear_context_signals()
            
            # Phase 06.1-D: Mark current agent as introduced (completed first response)
            if self.current_agent_slug and not self._is_agent_introduced(self.current_agent_slug):
                self._mark_agent_introduced(self.current_agent_slug, partial=False)
            
            # RC-3: Finalize response before completion to prevent data loss
            self._finalize_response("TASK_COMPLETE")
            # PHASE 8.4.7 STEP 2.8: Clear turn buffer on complete
            self._turn_context_buffer = []
            return TickResult.COMPLETE
        
        else:
            # Response suggests more work but no clear tool call
            # This might be a planning/thinking response
            self._transition(AgentState.PLANNING, "LLM provided reasoning, validating plan")
            return TickResult.CONTINUE
    
    async def _tick_planning(self, session: SessionSnapshot) -> TickResult:
        """Handle PLANNING state - validate plan and prepare execution."""
        self._emit_thought("Planning... validating approach")
        
        # Check if there's a pending tool that requires approval
        if session.pending_tool and session.pending_tool.requires_approval:
            self._transition(AgentState.TOOL_APPROVAL, f"Tool {session.pending_tool.tool} requires user approval")
            return TickResult.AWAITING_USER
        
        # Check if there's a pending tool ready for execution
        if session.pending_tool:
            self._transition(AgentState.EXECUTING, f"Executing planned tool: {session.pending_tool.tool}")
            return TickResult.CONTINUE
        
        # No pending tool - go back to THINKING to get concrete actions
        self._transition(AgentState.THINKING, "Plan validated, getting concrete actions")
        return TickResult.CONTINUE
    
    async def _tick_executing(self, session: SessionSnapshot) -> TickResult:
        """Handle EXECUTING state - run the pending tool."""
        tool_call = session.pending_tool
        
        if not tool_call:
            self._transition(AgentState.ERROR, "No pending tool to execute")
            return TickResult.ERROR
        
        # PHASE 4.2: Pinpals Protocol - Emit tool status with verb
        tool_name = tool_call.tool
        VERB_MAP = {
            'read_file': 'Reading',
            'write_file': 'Writing',
            'patch_file': 'Patching',
            'run_terminal': 'Executing',
            'search': 'Scanning',
            'create_file': 'Creating'
        }
        ux_verb = VERB_MAP.get(tool_name, 'Running')

        # FIX B: Ensure we always have a stable tool call ID so tool_start/tool_result
        # and persisted content parts stay consistent (prevents orphan tool_result).
        if not getattr(tool_call, 'id', None):
            tool_call.id = f"call_{uuid4().hex[:12]}"
        call_id = tool_call.id

        # Persist a matching tool_use part for chat history integrity.
        if not hasattr(self, '_content_part_fragments'):
            self._content_part_fragments = []
        has_tool_use = any(
            isinstance(p, dict) and p.get('type') == 'tool_use' and p.get('id') == call_id
            for p in self._content_part_fragments
        )
        if not has_tool_use:
            self._content_part_fragments.append({
                "type": "tool_use",
                "id": call_id,
                "tool": tool_call.tool,
                "params": tool_call.params or {}
            })
        
        self._emit_thought(f"Executing: {tool_call.tool}")
        if self.send_event:
            self.send_event("tool_start", {
                "tool": tool_name,
                "name": tool_name,
                "ux_verb": ux_verb,
                # Include ID if we have it, for frontend matching
                "call_id": call_id,
                "id": call_id,
                "params": tool_call.params or {}
            })

        
        # ════════════════════════════════════════════════════════════════
        # PHASE 6.2: ACTION BIAS - Loop Decay (Anti-Zombification)
        # DISABLED 2026-01-06: Per user request, reads should be unlimited.
        # "If it re-reads over and over, that means we are doing something wrong"
        # ════════════════════════════════════════════════════════════════
        tool_name = tool_call.tool
        tool_params = tool_call.params or {}

        # DISABLED: Consecutive read_file blocking removed to match Windsurf/Antigravity behavior
        # Reads are now unlimited - if loops occur, it's a context/prompt issue to fix
        # if tool_name == 'read_file' and getattr(self, '_last_executed_tool_name', None) == 'read_file':
        #     ... (Loop Decay logic disabled) ...
        
        # Reset strikes if tool is NOT read_file (Action Bias success)
        if tool_name != 'read_file':
            self._loop_decay_strikes = 0

        # ════════════════════════════════════════════════════════════════
        # PHASE 5.14: SEMANTIC DUPLICATE DETECTION (Content-Aware Bouncer)
        # Only block if the EXACT SAME operation (all args) was already done.
        # Different patches to the same file are ALLOWED.
        # ════════════════════════════════════════════════════════════════
        # tool_name and tool_params already extracted above
        
        import hashlib
        
        # Create a content-aware hash of the FULL operation (not just path)
        sorted_params_str = json.dumps(tool_params, sort_keys=True, default=str)
        operation_hash = hashlib.md5(f"{tool_name}:{sorted_params_str}".encode()).hexdigest()[:12]
        
        # Check if this EXACT operation was already done
        # PHASE 7 UPDATE: Skip Semantic Block for 'read_file' to allow Content-Based check (Phase 7)
        if operation_hash in self._completed_operation_hashes and tool_name != 'read_file':
            tool_path = tool_params.get("path", tool_params.get("file", ""))
            print(f"🛑 [SEMANTIC BLOCK] Blocking duplicate {tool_name}('{tool_path}') hash={operation_hash}")
            self._emit_thought(f"🛑 Skipping duplicate operation: {tool_name}")
            
            # Phase 06.1-C1: Treat duplicates as SKIPPED (not failure) and emit tool_result so UI completes.
            skipped_msg = (
                f"[System: This exact {tool_name} operation was already executed with identical parameters. "
                "Proceed using the existing result, or choose a different operation.]"
            )
            result = ToolResult(
                tool=tool_name,
                success=True,
                output=skipped_msg,
                error=""
            )
            _skipped_recall_fields = _build_tool_recall_fields(
                tool_name=tool_name,
                params={**tool_params, "skip_reason": "duplicate_operation"},
                result=result,
                project_root=str(self.project_root),
                call_id=call_id,
                status="skipped",
            )
            result = _attach_recall_to_result(result, _skipped_recall_fields)
            self.session_manager.set_tool_result(self.session_id, result)

            # Persist a matching tool_result part so ghost pairing and history remain consistent.
            tool_result_part = {
                "type": "tool_result",
                "tool_use_id": call_id,
                "content": skipped_msg,
                "is_error": False,
                "artifacts": []
            }
            tool_result_part.update(_skipped_recall_fields)
            self._content_part_fragments.append(tool_result_part)

            if self.send_event:
                self.send_event("tool_end", {
                    "call_id": call_id,
                    "id": call_id,
                    "tool": tool_name,
                    "name": tool_name
                })
                self.send_event("tool_result", {
                    "tool": tool_name,
                    "name": tool_name,
                    "success": True,
                    "output": skipped_msg,
                    "call_id": call_id,
                    "id": call_id,
                    "status": "skipped",
                    "artifacts": [],
                    **_skipped_recall_fields
                })

            self._transition(AgentState.OBSERVING, f"Semantic Block: Duplicate {tool_name} skipped")
            return TickResult.CONTINUE
        else:
            tool_path = tool_params.get("path", tool_params.get("file", ""))
            print(f"✅ [SEMANTIC PASS] {tool_name}('{tool_path}') hash={operation_hash} - executing...")
        
        # LOOP FIX: Save tool info BEFORE execution (pending_tool is cleared before _tick_observing)
        self._last_executed_tool_name = tool_call.tool
        self._last_executed_tool_params = tool_call.params.copy() if tool_call.params else {}
        
        # Execute the tool
        result = await self._execute_tool(tool_call)
        _recall_fields = _build_tool_recall_fields(
            tool_name=tool_name,
            params=tool_params,
            result=result,
            project_root=str(self.project_root),
            call_id=call_id,
        )
        result = _attach_recall_to_result(result, _recall_fields)
        
        # --------------------------------------------------------------------------------
        # PHASE 5.20: State Machine Sovereignty (Turn Sentinel)
        # Fix invalid transition crashes by ensuring we are in EXECUTING state
        # before the Ghost Hunter logic tries to force a tick.
        # --------------------------------------------------------------------------------
        if self.current_state == AgentState.IDLE:
             print("⚠️ [State Guard] Forcing state IDLE -> EXECUTING to allow tool flow")
             self.current_state = AgentState.EXECUTING

        # --------------------------------------------------------------------------------
        # PHASE 7: LOOP DECAY REINFORCEMENT (Content Hash Check)
        # DISABLED 2026-01-06: Per user request, reads are unlimited to match Windsurf/Antigravity
        # If AI keeps re-reading, it's a context problem that Phase 9 should fix
        # --------------------------------------------------------------------------------
        if tool_name == 'read_file' and result.success:
            content_hash = hashlib.md5(result.output.encode('utf-8')).hexdigest()
            # Initialize storage if needed
            if not hasattr(self, '_file_content_hashes'):
                self._file_content_hashes = {}
            
            # Phase 9.4: Track this view in CodeInteractionTracker
            self._code_tracker.track_view(
                path=tool_path,
                content=result.output,
                lines_viewed="full file"
            )
            
            # DISABLED: Content hash blocking removed - just track the hash for potential future use
            # last_hash = self._file_content_hashes.get(tool_path)
            # if last_hash == content_hash:
            #     ... blocking logic disabled ...
            
            # Still track hashes (useful for debugging/future features)
            self._file_content_hashes[tool_path] = content_hash

        # PHASE 5.14: Track successful operations by hash to allow different patches to same file
        if result.success:
            self._completed_operation_hashes.add(operation_hash)
            print(f"✅ [SEMANTIC TRACK] Added hash {operation_hash} for {tool_name}")
        
        # Store result
        self.session_manager.set_tool_result(self.session_id, result)
        
        # PHASE 2.5: Tool Result Persistence
        # Ensure the tool output is saved to the chat history JSON.
        # Find the tool_use_id from the last tool call in fragments logic if possible, 
        # or generate a compatible one.
        # Note: We don't have the original tool_use ID easily accessible unless it was preserved.
        # But we can try to match or just append.
        
        tool_result_part = {
            "type": "tool_result",
            "tool_use_id": call_id,
            "content": result.output if result.success else f"Error: {result.error}",
            "is_error": (not result.success),
            "artifacts": list(getattr(result, 'artifacts', []) or [])
        }
        tool_result_part.update(_recall_fields)
        # Phase 22: Attach structured diff data for inline diff viewer
        _p22_meta = getattr(result, 'metadata', None)
        _p22_diff = _p22_meta.get('diff') if isinstance(_p22_meta, dict) else None
        if _p22_diff:
            tool_result_part["diff_data"] = _p22_diff
        # Phase 29: Persist staged flag in tool_result_part for history rendering
        if isinstance(_p22_meta, dict) and _p22_meta.get('staged'):
            tool_result_part["staged"] = True
            tool_result_part["staged_filepath"] = _p22_meta.get("filepath", "")
        self._content_part_fragments.append(tool_result_part)
        _p22_sse_payload = {
            "tool": tool_call.tool,
            "name": tool_call.tool,
            "success": result.success,
            "output": result.output if result.success else f"Error: {result.error}",
            "call_id": call_id,
            "id": call_id,
            "artifacts": list(getattr(result, 'artifacts', []) or [])
        }
        _p22_sse_payload.update(_recall_fields)
        if _p22_diff:
            _p22_sse_payload["diff"] = _p22_diff
        # Phase 29: Propagate staging metadata to frontend
        if isinstance(_p22_meta, dict) and _p22_meta.get('staged'):
            _p22_sse_payload["staged"] = True
            _p22_sse_payload["change_type"] = _p22_meta.get("change_type", "modify")
            _p22_sse_payload["staged_filepath"] = _p22_meta.get("filepath", "")
            _p22_sse_payload["pending_count"] = _p22_meta.get("pending_count", 0)
            # Embed session_id so diff widgets don't rely on window.activeAgenticSessionId global
            _p22_sse_payload["session_id"] = str(self.session_id)
        if self.send_event:
            self.send_event("tool_result", _p22_sse_payload)
        
        # ────────────────────────────────────────────────────────────────
        # T1.5: MID-STREAM TOKEN MONITOR CHECK
        # After each tool result, check if context is approaching threshold.
        # If so, signal the caller to run compaction before continuing.
        # Invariant C: Never interrupts a running tool — only checks AFTER.
        # ────────────────────────────────────────────────────────────────
        if self._checkpoint_orchestrator is not None:
            try:
                _orch = self._checkpoint_orchestrator
                # Compute fragment tokens fresh each time (no drift)
                _frag_tokens = sum(
                    _t15_estimate_tokens(json.dumps(p, default=str))
                    if isinstance(p, dict) else 0
                    for p in self._content_part_fragments
                )
                # Total = baseline (set by routes.py pre-loop) + new fragments
                _baseline = getattr(_orch.token_monitor, '_baseline_snapshot', 0)
                _total = _baseline + _frag_tokens
                _limit = _orch.token_monitor.token_limit
                _pct = _total / _limit if _limit > 0 else 1.0
                if _pct >= _orch.token_monitor.force_threshold:
                    # H3 Fix: Emergency truncation path (95%+)
                    _orch.token_monitor._pending_compact = True
                    _orch.token_monitor._force_truncate = True
                    _orch.token_monitor._accumulated_tokens = _total
                    _orch.token_monitor._usage_pct = _pct
                    print(f"🚨 [T1.5 Loop] Mid-stream FORCE TRUNCATION signal: "
                          f"{_pct:.1%} usage ({_total:,} tokens)")
                    return TickResult.COMPACT_NEEDED
                elif _pct >= _orch.token_monitor.compact_threshold:
                    _orch.token_monitor._pending_compact = True
                    _orch.token_monitor._accumulated_tokens = _total
                    _orch.token_monitor._usage_pct = _pct
                    print(f"🔄 [T1.5 Loop] Mid-stream compaction signal: "
                          f"{_pct:.1%} usage ({_total:,} tokens)")
                    return TickResult.COMPACT_NEEDED
            except Exception as _e:
                print(f"⚠️ [T1.5 Loop] Token monitor check failed (non-fatal): {_e}")

        # --------------------------------------------------------------------------------
        # PHASE 7: ATOMIC TURN FINALIZATION (Deterministic Ending)
        # If tool succeeded AND we detected closure in the thought/text, END TURN NOW.
        #
        # PHASE 5.1 FIX: SKIP for autonomous modes (Heartbeat beats + Auto mode).
        # In autonomous mode the agent must be free to continue multi-step plans.
        # "I've updated file A, now let me fix file B" would otherwise trigger on
        # "updated" and kill the turn after 1 patch — a 3-step plan across 3 beats
        # at 24h intervals = 3 days for trivial work. Only apply this heuristic
        # for interactive modes (Code, Semi-Auto) where one-unit-of-work-per-turn
        # is the expected UX.
        # --------------------------------------------------------------------------------
        if result.success and tool_name in ['write_file', 'patch_file', 'create_file'] and not self.auto_approve:
             # Check for closure phrases in the text preceding this tool call
             # We need to access the stored text from the THINKING phase.
             # In _tick_thinking, we likely emitted 'text_delta' but didn't save it to a variable we can easily check here?
             # Actually, session.history contains it if updated? No, session is snapshot.
             # Helper: Check the LAST message text from session history
             try:
                 history = await self.session_manager.get_chat_history(self.session_id)
                 if history:
                     last_msg = history[-1]
                     # Last msg is likely role='assistant' with tool_calls.
                     # We want the text content.
                     text_content = last_msg.get('content', '') or last_msg.get('text', '')
                     if isinstance(text_content, list):
                         # If content parts, find text parts
                         text_content = " ".join([p.get('text', '') for p in text_content if p.get('type') == 'text'])
                     
                     if text_content:
                         closing_phrases = [
                             "done", "completed", "implemented", "fixed", "updated", 
                             "created", "wrote", "checked off", "task complete", "mission complete"
                         ]
                         lower_text = text_content.lower()
                         # Heuristic: If meaningful text exists and contains closure word -> Stop.
                         # But be careful not to trigger on "I will get it done".
                         # "I have updated..." "I'm done."
                         # "Atomic Finalization": If write succeeded, we are usually done with that unit of work.
                         # User said: "AND the AI provided a closing sentence in that same turn".
                         
                         is_closure = any(phrase in lower_text for phrase in closing_phrases)
                         
                         if is_closure:
                             print(f"⚡ [ATOMIC FINALIZATION] Tool {tool_name} success + Closure detected. Ending Turn.")
                             self._emit_thought("⚡ Atomic Finalization: Task completed successfully. Ending turn.")
                             return TickResult.AWAITING_USER
             except Exception as e:
                 print(f"⚠️ Atomic Finalization Check Failed: {e}")

        self._transition(AgentState.OBSERVING, f"Tool {tool_name} finished")
        return TickResult.CONTINUE

        print(f"💾 [Persistence] Added tool_result for {tool_call.tool} (len: {len(tool_result_part['content'])})")

        
        # Log to session memory if it's a terminal command
        if tool_call.tool in ('run_terminal', 'shell', 'exec'):
            self.session_memory.add_terminal_event(
                cmd=str(tool_call.params.get('command', tool_call.params.get('cmd', ''))),
                output=result.output,
                exit_code=0 if result.success else 1,
                cwd=tool_call.params.get('cwd', '.')
            )
        elif tool_call.tool in ('write_file', 'patch_file', 'create_file'):
            self.session_memory.add_edit_event(
                filename=tool_call.params.get('path', tool_call.params.get('file', 'unknown')),
                cwd='.'
            )
        
        # Transition to OBSERVING
        self._transition(
            AgentState.OBSERVING, 
            f"Tool {tool_call.tool} {'succeeded' if result.success else 'failed'}"
        )
        
        return TickResult.CONTINUE
    
    def _attempt_self_healing(self, session: SessionSnapshot, result: ToolResult) -> bool:
        """
        PHASE 4.6: Self-Healing Loop.
        Detects common errors (like FileNotFoundError) and attempts to fix them
        without bothering the LLM or user.
        
        Returns:
            True if healed (pending_tool updated, ready to execute)
            False if cannot heal
        """
        error_msg = result.error or result.output or ""
        
        # Scenario 1: File Not Found
        # Detect key phrases from various OS/Python versions
        if "FileNotFoundError" in error_msg or "No such file" in error_msg:
            # Try to extract the path from the failed tool params
            # We rely on _last_executed_tool_params which persists
            tool_name = self._last_executed_tool_name
            params = self._last_executed_tool_params
            
            # Only heal file operations
            if tool_name not in ("read_file", "patch_file"):
                return False
                
            failed_path = params.get("path", params.get("file"))
            if not failed_path:
                return False
                
            self._emit_thought(f"🧠 Self-Healing: Detected missing file '{failed_path}'. Scanning workspace...")
            print(f"🚑 [Self-Healing] Scanning for missing file: {failed_path}")
            
            # Smart Search:
            # 1. Check if it exists in current dir (if relative path failed)
            # 2. Check if basename exists anywhere in project (recursive search)
            
            import os
            target_name = os.path.basename(failed_path)
            found_path = None
            
            # Walk the project to find the file
            # Limit depth to avoid massive hangs on huge projects
            search_root = "."
            for root, dirs, files in os.walk(search_root):
                if target_name in files:
                    found_path = os.path.join(root, target_name)
                    # Prefer exact match if multiple (heuristic: shortest path?)
                    break
                # Skip .git, node_modules, etc.
                if ".git" in dirs: dirs.remove(".git")
                if "node_modules" in dirs: dirs.remove("node_modules")
                if "venv" in dirs: dirs.remove("venv") 
                if "__pycache__" in dirs: dirs.remove("__pycache__")
            
            if found_path:
                # Normalise path style
                found_path = found_path.replace("\\", "/")
                if found_path.startswith("./"):
                    found_path = found_path[2:]
                    
                print(f"✅ [Self-Healing] Found '{target_name}' at '{found_path}'! Correcting tool call.")
                self._emit_thought(f"✨ Found it! The file is actually at `{found_path}`. Autocorrecting...")
                
                # Construct corrected tool call
                new_params = params.copy()
                new_params["path"] = found_path
                
                new_tool_call = ToolCall(
                    tool=tool_name,
                    params=new_params,
                    requires_approval=False # Auto-fix is safe? Yes, mostly reading/patching existing files.
                )
                
                # Update session
                self.session_manager.set_pending_tool(self.session_id, new_tool_call)
                
                # Transition directly to EXECUTING to retry instantly
                self._transition(
                    AgentState.EXECUTING,
                    f"Self-healed: Corrected path from '{failed_path}' to '{found_path}'"
                )
                return True
            else:
                self._emit_thought(f"❌ Could not locate '{target_name}' anywhere in the workspace.")
                print(f"❌ [Self-Healing] File '{target_name}' not found in project.")
                
        return False

    async def _tick_observing(self, session: SessionSnapshot) -> TickResult:
        """Handle OBSERVING state - analyze tool result and decide next action."""
        result = session.last_tool_result
        
        if not result:
            self._transition(AgentState.ERROR, "No tool result to observe")
            return TickResult.ERROR
        
        self._emit_thought(f"Observing result: {'success' if result.success else 'failure'}")
        
        if result.success:
            # INJECT PERSISTENT STOP MESSAGE for this specific tool+path combination
            # This will appear in EVERY subsequent prompt to prevent repetition
            # LOOP FIX: Use saved tool info (pending_tool is cleared by this point)
            tool_name = self._last_executed_tool_name or "tool"
            tool_params = self._last_executed_tool_params or {}
            
            # ════════════════════════════════════════════════════════════════
            # PHASE 03.01.C: LOOP WATCHDOG CHECK
            # Check for pathological repetitive patterns before continuing
            # ════════════════════════════════════════════════════════════════
            if self._check_loop_watchdog(tool_name, tool_params):
                self._watchdog_triggered = True
                # Phase 06.1-A1: Watchdog is its own signal type
                self._add_context_signal(
                    "watchdog",
                    "[SYSTEM WATCHDOG] Repetitive tool pattern detected. "
                    "Your task appears complete or you are stuck in a loop. "
                    "DO NOT call any more tools. Provide your final response now.",
                    code="loop_watchdog"
                )
                self._awaiting_final_response = True
                print(f"[Loop Watchdog] Injected stop instruction, requesting final response")
                self._transition(AgentState.THINKING, "Watchdog triggered - final response")
                return TickResult.CONTINUE
            
            # Build a human-readable description of what was just done
            if tool_name == "write_file":
                path = tool_params.get("path", "file")
                stop_msg = f"\n\n📌 NOTE: File '{path}' was already written successfully. Content is in context above. Please proceed with your next action."
            elif tool_name == "read_file":
                path = tool_params.get("path", "file")
                stop_msg = f"\n\n📌 NOTE: File '{path}' was already read successfully. Content is in context above. Please proceed with your task."
            elif tool_name == "patch_file":
                path = tool_params.get("path", "file")
                stop_msg = f"\n\n📌 NOTE: File '{path}' was already patched successfully. Please proceed with your next action."
            else:
                stop_msg = f"\n\n📌 NOTE: {tool_name} was already executed successfully. Please proceed with your task."
            
            # Phase 06.1-A1: Tool success is a notice (not error)
            self._add_context_signal("notice", stop_msg, code=f"tool_success_{tool_name}")
            
            # LOOP FIX: Track this operation as completed
            # DEBUG: Log what we're tracking
            print(f"🔍 [DEBUG TRACK] tool_name='{tool_name}', tool_params={tool_params}")
            print(f"🔍 [DEBUG TRACK] Using saved tool info (not session.pending_tool)")
            print(f"🔍 [DEBUG TRACK] _completed_operations keys: {list(self._completed_operations.keys())}")
            
            # Use basename for path normalization (handles absolute vs relative)
            # ALWAYS track regardless of whether tool_name is in dict - just add it
            raw_path = tool_params.get("path", tool_params.get("file", ""))
            print(f"🔍 [DEBUG TRACK] raw_path='{raw_path}'")
            
            if tool_name in ("read_file", "write_file", "patch_file"):
                if raw_path:
                    # Normalize: use just the filename for comparison
                    import os
                    normalized_path = os.path.basename(raw_path) if raw_path else ""
                    # Ensure the key exists
                    if tool_name not in self._completed_operations:
                        self._completed_operations[tool_name] = set()
                    self._completed_operations[tool_name].add(normalized_path)
                    
                    # SMART FIX: If we just WROTE to a file, allow re-reading it for verification
                    # by removing it from the read tracking
                    if tool_name in ("write_file", "patch_file", "create_file"):
                        if normalized_path in self._completed_operations.get('read_file', set()):
                            self._completed_operations['read_file'].discard(normalized_path)
                            print(f"🔄 [VERIFY ALLOWED] Cleared read tracking for '{normalized_path}' - verification read now allowed")
                    
                    total_writes = len(self._completed_operations.get('write_file', set())) + len(self._completed_operations.get('patch_file', set())) + len(self._completed_operations.get('create_file', set()))
                    print(f"✅ [TRACKED] {tool_name}('{normalized_path}') -> reads={len(self._completed_operations.get('read_file', set()))}, writes={total_writes}")
                else:
                    print(f"⚠️ [DEBUG TRACK] raw_path is empty for {tool_name}!")
            elif tool_name == "run_terminal":
                cmd = tool_params.get("command", tool_params.get("cmd", ""))
                if cmd:
                    if tool_name not in self._completed_operations:
                        self._completed_operations[tool_name] = set()
                    self._completed_operations[tool_name].add(cmd[:50])
            elif tool_name == "search":
                query = tool_params.get("query", "")
                if query:
                    if tool_name not in self._completed_operations:
                        self._completed_operations[tool_name] = set()
                    self._completed_operations[tool_name].add(query)
            
            # PHASE 06.1: Track generate_image operations to prevent infinite loops
            elif tool_name == "generate_image":
                prompt = tool_params.get("prompt", "")[:50]  # Truncate for dedup key
                path = tool_params.get("path", "")
                image_id = f"{prompt}:{path}" if path else prompt
                if tool_name not in self._completed_operations:
                    self._completed_operations[tool_name] = set()
                self._completed_operations[tool_name].add(image_id)
                print(f"🖼️ [Phase 06.1] Tracked {tool_name}('{image_id}')")
            
            # PHASE 03.01.A: Track artifact tool operations
            elif tool_name in ("create_artifact", "update_artifact", "read_artifact", "list_artifacts", "todo_write"):
                artifact_type = tool_params.get("type", "unknown")
                artifact_title = tool_params.get("title", "")
                # Use type:title as identifier for deduplication
                artifact_id = f"{artifact_type}:{artifact_title}" if artifact_title else artifact_type
                if tool_name not in self._completed_operations:
                    self._completed_operations[tool_name] = set()
                self._completed_operations[tool_name].add(artifact_id)
                print(f"[Phase 03.01.A] Tracked {tool_name}('{artifact_id}')")
            
            elif tool_name == "set_task_boundary":
                boundary_name = tool_params.get("name", "unnamed")
                if tool_name not in self._completed_operations:
                    self._completed_operations[tool_name] = set()
                self._completed_operations[tool_name].add(boundary_name)
                print(f"[Phase 03.01.A] Tracked {tool_name}('{boundary_name}')")
            
            # PHASE 40: Track memory tools (previously invisible to all checks)
            elif tool_name in ("remember", "recall", "forget"):
                key = tool_params.get("key", tool_params.get("value", "unknown"))
                if tool_name not in self._completed_operations:
                    self._completed_operations[tool_name] = set()
                self._completed_operations[tool_name].add(key)
                print(f"[Phase 40] Tracked {tool_name}('{key}')")
            
            # Check if there are more tool calls pending
            if self._pending_response and len(self._pending_response.tool_calls) > 1:
                # More tools to execute
                remaining = self._pending_response.tool_calls[1:]
                self._pending_response.tool_calls = remaining
                
                next_tool = remaining[0]
                self.session_manager.set_pending_tool(self.session_id, next_tool)
                
                if next_tool.requires_approval:
                    self._transition(AgentState.TOOL_APPROVAL, f"Tool {next_tool.tool} requires approval")
                    return TickResult.AWAITING_USER
                else:
                    self._transition(AgentState.EXECUTING, f"Executing next tool: {next_tool.tool}")
                    return TickResult.CONTINUE
            
            # CRITICAL: Clear immediate repetition tracker when starting a new thinking cycle
            # after successful tool execution. This allows the same tool in different phases.
            # However, we DO NOT clear _workflow_sequence here - it must persist across
            # the entire task to detect sequential patterns like read→write→read→write.
            # Phase 11: Delegate to circuit breaker state (clears per_cycle_counts only)
            self._cb_state.reset_cycle()
            
            # ════════════════════════════════════════════════════════════════════
            # PHASE 8.2 FIX: HANDOFF PRIORITY
            # CHECK FOR DEFERRED HANDOFF **FIRST** (Work & Delegate Pattern)
            # If a handoff was scheduled during _tick_thinking but tools needed to run first,
            # trigger it NOW before any completion checks can short-circuit the flow.
            # ════════════════════════════════════════════════════════════════════
            if self.deferred_handoff_slug:
                print(f"🔄 [Relay] Executing deferred handoff to {self.deferred_handoff_slug}")
                self.handoff_slug = self.deferred_handoff_slug
                self.deferred_handoff_slug = None
                self._emit_thought(f"🔄 Tools complete - initiating handoff...")
                
                # RC-3: Finalize response before handoff to prevent data loss
                self._finalize_response("DEFERRED_HANDOFF_AFTER_TOOLS")
                
                # PHASE 8.4.7 STEP 2.8: Clear turn buffer on handoff
                self._turn_context_buffer = []
                return TickResult.HANDOFF
            
            # LOOP FIX: Count total tool operations for safety limit
            reads_done = len(self._completed_operations.get('read_file', set()))
            writes_done = len(self._completed_operations.get('write_file', set())) + len(self._completed_operations.get('patch_file', set())) + len(self._completed_operations.get('create_file', set()))
            terminals_done = len(self._completed_operations.get('run_terminal', set()))
            searches_done = len(self._completed_operations.get('search', set()))
            # PHASE 06.1: Include image generation in safety limit
            images_done = len(self._completed_operations.get('generate_image', set()))

            # PHASE 03.01: Do not change safety-limit behavior unless completion v2 is enabled
            if self._feature_flags and self._feature_flags.get("p3_01_completion_accounting_v2"):
                artifact_reads = len(self._completed_operations.get('read_artifact', set())) + len(self._completed_operations.get('list_artifacts', set()))
                artifact_writes = len(self._completed_operations.get('create_artifact', set())) + len(self._completed_operations.get('update_artifact', set())) + len(self._completed_operations.get('todo_write', set()))
                # Do not count meta operations (set_task_boundary) toward total_ops
                total_ops = reads_done + writes_done + terminals_done + searches_done + images_done + artifact_reads + artifact_writes
            else:
                total_ops = reads_done + writes_done + terminals_done + searches_done + images_done
            
            print(f"📊 [Completion Check] total_ops={total_ops}, reads={reads_done}, writes={writes_done}")
            
            # PHASE 03.01.A: Enhanced completion check logging with artifact counts
            if self._feature_flags and self._feature_flags.get("p3_01_completion_accounting_v2"):
                artifact_reads = len(self._completed_operations.get('read_artifact', set())) + len(self._completed_operations.get('list_artifacts', set()))
                artifact_writes = len(self._completed_operations.get('create_artifact', set())) + len(self._completed_operations.get('update_artifact', set())) + len(self._completed_operations.get('todo_write', set()))
                metas = len(self._completed_operations.get('set_task_boundary', set()))
                mem_ops = sum(len(self._completed_operations.get(k, set())) for k in ('remember', 'recall', 'forget'))
                print(f"📊 [Completion Check v2] file_reads={reads_done}, file_writes={writes_done}, artifact_reads={artifact_reads}, artifact_writes={artifact_writes}, metas={metas}, mem_ops={mem_ops}")
            
            # ════════════════════════════════════════════════════════════════════
            # PHASE 9.9.1: CONTINUATION INTENT CHECK (Zombie Lock Fix)
            # If user said "continue", "hand off", etc., skip ALL completion checks
            # and let the AI keep working until it naturally stops or hands off.
            # ════════════════════════════════════════════════════════════════════
            user_wants_continuation = self._is_explicit_continuation_request(self._original_request)
            
            if user_wants_continuation:
                print(f"🔄 [Continuation Mode] User requested continuation - bypassing all completion checks")
                self._transition(AgentState.THINKING, "Tool succeeded, continuing as requested")
                return TickResult.CONTINUE
            
            # PHASE 06.1: Specific safety limit for image generation loops
            # Gemini sometimes gets stuck generating images indefinitely
            if images_done >= 5:
                print(f"🛑 [IMAGE SAFETY LIMIT] {images_done} images generated. Requesting final response.")
                self._awaiting_final_response = True
                self._emit_thought("🖼️ Image generation limit reached - wrapping up...")
                self._transition(AgentState.THINKING, f"Image safety limit reached - requesting final response")
                return TickResult.CONTINUE
            
            # SMART RULE: Only force-complete if we have MANY operations (safety net)
            # PHASE 9.9.2: Raised from 5 to 15 to trust LLM finish_reason more
            # BUG-15.2: In auto_approve mode (Heartbeat/Auto), raise to 30 — the model
            # should run until it naturally stops. The BUG-15 autonomous continuation
            # and circuit breaker (max_beat_duration_seconds) provide sufficient guardrails.
            _safety_limit = 30 if self.auto_approve else 15
            if total_ops >= _safety_limit and reads_done >= 1 and writes_done >= 1:
                print(f"✅ [SAFETY LIMIT] {total_ops} operations done (limit={_safety_limit}). Requesting final response.")
                # Set flag to get ONE more LLM call for final response (no tools)
                self._awaiting_final_response = True
                self._emit_thought("📝 Requesting final summary response...")
                self._transition(AgentState.THINKING, f"Safety limit reached - requesting final response")
                return TickResult.CONTINUE
            
            # BUG-15.2: In auto_approve mode (Heartbeat/Auto), skip _detect_task_complete()
            # entirely. These pattern-based heuristics (Phase 03.01.B artifact-intent,
            # reads>=5, writes>=5, etc.) are designed for interactive one-unit-of-work
            # turns. In autonomous mode, the model should keep working until it naturally
            # completes (finish_reason=STOP with no continuation signals). The BUG-15
            # autonomous continuation in _tick_thinking catches premature stops.
            if self.auto_approve:
                print(f"🔓 [BUG-15.2] Skipping _detect_task_complete() in auto_approve mode (ops={total_ops})")
            elif self._detect_task_complete():
                print(f"✅ [TASK COMPLETE] Pattern detected. Requesting final response.")
                # Set flag to get ONE more LLM call for final response (no tools)
                self._awaiting_final_response = True
                self._emit_thought("📝 Task complete - requesting final summary...")
                self._transition(AgentState.THINKING, "Task complete - requesting final response")
                return TickResult.CONTINUE
            
            # ════════════════════════════════════════════════════════════════════
            # PHASE 40: META-TOOL LOOP DETECTION
            # If the model has only been calling administrative/meta tools
            # (set_task_boundary, remember, recall, forget) without doing any
            # real work (file ops, terminal, search, images), it is stuck in
            # an overhead loop. After 2 consecutive completion-check passes
            # with total_ops==0, force a final text response.
            # This catches the exact scenario where Gemini calls set_task_boundary
            # and remember/forget repeatedly instead of generating text content.
            # ════════════════════════════════════════════════════════════════════
            if total_ops == 0:
                self._meta_only_check_count += 1
                meta_total = sum(
                    len(self._completed_operations.get(k, set()))
                    for k in ('set_task_boundary', 'remember', 'recall', 'forget')
                )
                print(f"📊 [Phase 40] Meta-only cycle {self._meta_only_check_count} "
                      f"(meta_tools_used={meta_total}, real_ops={total_ops})")
                
                if self._meta_only_check_count >= 2 and meta_total > 0:
                    print(f"🛑 [META-TOOL LOOP] {self._meta_only_check_count} consecutive cycles "
                          f"with only administrative tools ({meta_total} meta ops, 0 real ops). "
                          f"Forcing text generation.")
                    self._awaiting_final_response = True
                    # Build a strong signal that includes the original request
                    # to prevent the model from just saying "Done." when it sees
                    # its own task boundary at 100%.
                    original_req = self._original_request or ""
                    request_reminder = ""
                    if original_req:
                        # Truncate very long requests to avoid bloating the signal
                        truncated = original_req[:500]
                        request_reminder = (
                            f"\n\nORIGINAL USER REQUEST: \"{truncated}\"\n"
                            "You MUST fulfill this request NOW with actual content."
                        )
                    self._add_context_signal(
                        "warning",
                        "[SYSTEM - CRITICAL] You have called only administrative tools "
                        "(set_task_boundary, remember, etc.) for multiple cycles. "
                        "NO ACTUAL CONTENT WAS PRODUCED. Any task boundary showing "
                        "'100%' or 'completed' is WRONG — you never generated the "
                        "requested output.\n\n"
                        "MANDATORY: DO NOT call any tools. DO NOT say 'Done' or "
                        "'Task completed'. You MUST write the FULL text content "
                        "the user requested directly in your response right now."
                        + request_reminder,
                        code="meta_tool_loop"
                    )
                    self._transition(AgentState.THINKING,
                                     "Meta-tool loop detected - forcing text generation")
                    return TickResult.CONTINUE
            else:
                # Real work was done - reset the meta-only counter
                self._meta_only_check_count = 0
            
            self._transition(AgentState.THINKING, "Tool succeeded, checking if more work needed")
            return TickResult.CONTINUE
        
        else:
            # PHASE 4.6: Self-Healing Loop (Auto-correct FileNotFoundError)
            if self._attempt_self_healing(session, result):
                return TickResult.CONTINUE

            # Tool failed - set up error context for retry with adaptation hints
            error_msg = result.error or result.output
            adaptation_hint = ""
            
            # ERROR-DRIVEN ADAPTATION: Detect common errors and suggest fixes
            if session.pending_tool and session.pending_tool.tool == 'run_terminal':
                cmd = session.pending_tool.params.get('command', '')
                if 'cat' in cmd and ('not recognized' in error_msg or 'not found' in error_msg):
                    adaptation_hint = "\n[SYSTEM HINT] 'cat' is not available on Windows. Use 'type' instead."
                elif 'ls' in cmd and ('not recognized' in error_msg or 'not found' in error_msg):
                    adaptation_hint = "\n[SYSTEM HINT] 'ls' is not available on Windows. Use 'dir' instead."
                elif 'rm' in cmd and ('not recognized' in error_msg or 'not found' in error_msg):
                    adaptation_hint = "\n[SYSTEM HINT] 'rm' is not available on Windows. Use 'del' instead."
            
            # Phase 06.1-A1: Tool failure is a real error
            tool_name = session.pending_tool.tool if session.pending_tool else 'unknown'
            self._add_context_signal(
                "error",
                f"Tool '{tool_name}' failed:\n{error_msg}{adaptation_hint}",
                code="tool_failure"
            )
            
            # Check chain depth before retrying
            if session.chain_depth >= MAX_CHAIN_DEPTH - 1:
                self._transition(AgentState.ERROR, f"Max retry depth ({MAX_CHAIN_DEPTH}) reached")
                return TickResult.MAX_DEPTH
            
            # Transition back to THINKING for retry
            self._emit_thought(f"Tool failed, retrying with different approach... (depth: {session.chain_depth + 1})")
            self._transition(AgentState.THINKING, f"Retrying after error: {result.error or 'Unknown error'}")
            return TickResult.CONTINUE
    
    def _build_prompt(self, context: Dict[str, Any]) -> str:
        """
        Build the prompt for LLM based on context.
        
        This is a simplified version. In production, use proper prompt templates.
        """
        parts = []
        
        # NUCLEAR CACHE LIQUIDATION: Removed Legacy System Prompt Injection
        # We rely on roster.json System Prompts sent via 'instructions' field.
        # This prevents "Ghost Context" and prompt duplication.
        
        # ================================================================
        # RELAY / HANDOFF SYSTEM - Uses centralized AgentManager
        # Provider-aware: OpenAI gets stronger instructions
        # PHASE 35.6: Only inject if relay_enabled is True
        # ================================================================
        if self.relay_enabled:
            try:
                from server.agent_manager import get_agent_manager
                import os
                relay_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'relay')
                agent_manager = get_agent_manager(relay_dir)
                # Get provider from context if available
                provider = context.get('provider', context.get('agent_provider', None))
                relay_instructions = agent_manager.get_relay_instructions(provider=provider)
                parts.append(relay_instructions)
            except Exception as e:
                print(f"⚠️ [Loop] Could not load relay instructions: {e}")
        else:
            print(f"🔕 [Loop] Relay DISABLED - skipping handoff instructions")
            # Multi-Model Awareness: Explain cross-model messages when relay is off
            _loop_agent_name = context.get('agent_name', '') if context else ''
            parts.append(f"""
⚠️ RELAY HANDOFFS ARE DISABLED. Do NOT use [!slug] tags. Complete your response without delegating.

MULTI-MODEL AWARENESS:
The user can switch between different AI models at any time during a conversation.
In the chat history, responses from other models are prefixed with [Previous response by ModelName].
Those are NOT your messages — they were produced by a different AI before you were selected.
{('YOU ARE: ' + _loop_agent_name + '. Only identify as yourself. Do not adopt the identity of previous models.') if _loop_agent_name else 'Only identify as yourself. Do not adopt the identity of previous models.'}
Do not comment on or question previous model switches — this is normal user behavior.
""")
        
        # Error/Warning context (includes stop signals for completed tools)
        if context.get("error_context"):
            parts.append("=" * 70)
            parts.append("⚠️ IMPORTANT WARNINGS / STOP SIGNALS")
            parts.append("=" * 70)
            parts.append(context["error_context"])
            if context.get("retry_instruction"):
                parts.append(context["retry_instruction"])
            parts.append("=" * 70)
            parts.append("")

        if context.get("notice_context"):
            parts.append("=" * 70)
            parts.append("ℹ️ NOTICES / WARNINGS")
            parts.append("=" * 70)
            parts.append(context["notice_context"])
            parts.append("=" * 70)
            parts.append("")

        if context.get("introduction_status") and isinstance(context.get("introduction_status"), dict):
            intro = context["introduction_status"]
            parts.append("=" * 70)
            parts.append("RELAY INTRODUCTION STATUS")
            parts.append("=" * 70)
            parts.append(f"Current agent slug: {self.current_agent_slug or 'unknown'}")
            parts.append(f"Already introduced: {bool(intro.get('current_agent_introduced', False))}")
            parts.append(f"Introduced agents: {', '.join(intro.get('introduced_agents', []) or [])}")
            parts.append("Rule: If already introduced, do NOT re-introduce. Continue task directly.")
            parts.append("=" * 70)
            parts.append("")
        
        # Session history
        if context.get("session_history"):
            parts.append(context["session_history"])
            parts.append("")
        
        # Gemini 3 Pro has 1M token context, Claude has 200K - we can be generous
        # PHASE 3.5: Multi-Result Context Injection
        # Render ALL tool results from the current agentic run, not just the last one.
        # This prevents the AI from "forgetting" earlier successful tool calls.
        if context.get("tool_results_history"):
            parts.append("=" * 70)
            parts.append("TOOL EXECUTION HISTORY (This Turn)")
            parts.append("=" * 70)
            for i, tr in enumerate(context["tool_results_history"], 1):
                tool_id = tr.get("tool_use_id", "unknown")
                content = tr.get("content", "")
                status = "SUCCESS" if not content.startswith("Error:") else "FAILED"
                # No hard truncation — web search results need full Sources footer
                # with citation URLs intact for the LLM to reference correctly.
                # Token budget is managed at the prompt-level, not per-tool-result.
                display_content = content
                parts.append(f"[{i}] Tool ID: {tool_id} | Status: {status}")
                parts.append(f"    Result: {display_content}")
                if status == "SUCCESS":
                    parts.append(f"    --> DO NOT call this tool again with the same parameters.")
            parts.append("=" * 70)
            parts.append("")
        
        if context.get("last_tool_result"):
            result = context["last_tool_result"]
            parts.append("=== LAST TOOL RESULT ===")
            parts.append(f"Tool: {result.get('tool', 'unknown')}")
            parts.append(f"Success: {result.get('success', False)}")
            
            # EXPLICIT STOP SIGNAL if successful
            if result.get('success'):
                parts.append("")
                parts.append("Tool completed. Result is in your context.")
                parts.append("File operations are cached - re-verification has zero I/O cost if user requests.")
                parts.append("Respond with text explaining what you did, or move to next step.")
                parts.append("")
            
            if result.get("output"):
                parts.append(f"Output:\n{result['output']}")
            if result.get("error"):
                parts.append(f"Error: {result['error']}")
            parts.append("")
            parts.append("The above is your tool result. Use this data to answer the user. Re-verify if user asks.")
        
        # User message
        if context.get("user_message"):
            parts.append("=== USER REQUEST ===")
            parts.append(context["user_message"])
        
        return "\n".join(parts)
    
    async def approve_tool(self) -> TickResult:
        """
        Approve the pending tool and continue execution.
        
        Call this after user approves a tool in TOOL_APPROVAL state.
        """
        session = self._get_session()
        
        if session.current_state != AgentState.TOOL_APPROVAL:
            raise RuntimeError(f"Cannot approve: not in TOOL_APPROVAL state")
        
        self._transition(AgentState.EXECUTING, "User approved tool execution")
        return await self.tick()
    
    async def reject_tool(self, reason: str = "User rejected") -> TickResult:
        """
        Reject the pending tool and return to IDLE.
        
        Call this after user rejects a tool in TOOL_APPROVAL state.
        """
        session = self._get_session()
        
        if session.current_state != AgentState.TOOL_APPROVAL:
            raise RuntimeError(f"Cannot reject: not in TOOL_APPROVAL state")
        
        self._transition(AgentState.IDLE, f"Tool rejected: {reason}")
        return TickResult.AWAITING_USER
    
    async def stop(self) -> None:
        """Force-stop the loop and return to IDLE."""
        session = self._get_session()
        
        if session.current_state != AgentState.IDLE:
            self.session_manager.force_reset(self.session_id, "User requested stop")
        
        # Phase 06.1-A1: Clear all signals on stop
        self._clear_context_signals()
        self._pending_response = None
    
    async def run_to_completion(self, user_message: str, max_ticks: int = 50) -> TickResult:
        """
        Convenience method to run the loop until completion.
        
        Args:
            user_message: The user's input
            max_ticks: Maximum number of ticks before giving up
            
        Returns:
            Final TickResult
        """
        result = await self.start(user_message)
        tick_count = 1
        
        while result == TickResult.CONTINUE and tick_count < max_ticks:
            result = await self.tick()
            tick_count += 1
            
            # Small delay to prevent tight loop
            await asyncio.sleep(0.01)
        
        if tick_count >= max_ticks:
            await self.stop()
            return TickResult.MAX_DEPTH
        
        return result


# Factory function for creating loops
def create_agent_loop(
    session_id: UUID,
    session_manager: Optional[SessionManager] = None,
    session_memory: Optional[SessionMemory] = None,
    llm_callback: Optional[Callable] = None,
    tool_executor: Optional[Callable] = None,
    send_event: Optional[Callable] = None,
    auto_approve: bool = False,
    code_tracker_state: Optional[Dict[str, Any]] = None,  # Bug 4 Fix: Persist tracker state
    vfs_cache_state: Optional[Dict[str, Any]] = None,  # Phase 9.4.2: VFS Shadow Cache state
    project_root: Optional[str] = None,  # Phase 9.4.3: For relative path resolution
    feature_flags: Optional[Any] = None  # Phase 03.01.A: FeatureFlags instance
) -> AgentLoop:
    """Create a new AgentLoop instance.
    
    Args:
        session_id: Unique session identifier
        llm_callback: Async function to call LLM
        tool_executor: Async function to execute tools
        send_event: SSE event sender
        auto_approve: Whether to auto-approve tool calls
        code_tracker_state: Optional persisted CodeInteractionTracker state for hydration
        vfs_cache_state: Optional persisted VFS Shadow Cache state for hydration
        project_root: Root directory for relative path resolution (Phase 9.4.3)
        feature_flags: FeatureFlags instance for Phase 03.01 controls
    """
    loop = AgentLoop(
        session_id=session_id,
        session_manager=session_manager,
        session_memory=session_memory,
        llm_callback=llm_callback,
        tool_executor=tool_executor,
        send_event=send_event,
        auto_approve=auto_approve,
        project_root=project_root,  # Phase 9.4.3
        feature_flags=feature_flags  # Phase 03.01.A
    )
    
    # Bug 4 Fix: Hydrate code tracker from persisted state if available
    if code_tracker_state:
        from server.core.code_tracker import CodeInteractionTracker
        loop._code_tracker = CodeInteractionTracker.from_dict(code_tracker_state, project_root=project_root)
        print(f"📦 [Loop] Hydrated CodeInteractionTracker with {len(loop._code_tracker.edited_files)} edits, {len(loop._code_tracker.viewed_files)} views")
    
    # Phase 9.4.2: Hydrate VFS Shadow Cache from persisted state
    if vfs_cache_state:
        loop._code_tracker.restore_vfs_cache_state(vfs_cache_state)
    
    return loop

