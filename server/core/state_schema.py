"""
State Schema for HyperRelay Agentic Core
=========================================
Defines the strict state machine using Pydantic models and Enums.
NO IO operations. Pure domain logic only.

Author: HyperRelay Architect
Phase: 1 (The Foundation - Strict State Machine)
"""

from enum import Enum
from typing import Optional, List, Dict, Any, Union
from datetime import datetime
from uuid import UUID, uuid4
from pydantic import BaseModel, ConfigDict, Field, field_validator
import hashlib


class AgentState(str, Enum):
    """
    Strict enumeration of all possible agent states.
    The agent can ONLY be in one of these states at any time.
    
    State Transitions:
        IDLE -> THINKING (user sends message)
        THINKING -> PLANNING (complex task detected)
        THINKING -> EXECUTING (simple tool call)
        THINKING -> IDLE (no action needed, response complete)
        PLANNING -> TOOL_APPROVAL (high-risk action)
        PLANNING -> EXECUTING (auto-approved action)
        TOOL_APPROVAL -> EXECUTING (user approves)
        TOOL_APPROVAL -> THINKING (user rejects, model retries with different approach)
        TOOL_APPROVAL -> IDLE (user rejects and session ends)
        EXECUTING -> OBSERVING (tool completes)
        OBSERVING -> EXECUTING (execute next tool from the same LLM plan)
        OBSERVING -> TOOL_APPROVAL (next planned tool requires user approval)
        OBSERVING -> THINKING (loop back for new reasoning / retries)
        OBSERVING -> IDLE (success, task complete)
    """
    IDLE = "IDLE"               # Dormant, waiting for user signal
    THINKING = "THINKING"       # LLM performing inference
    PLANNING = "PLANNING"       # Validating multi-step plan (Chain-of-Thought)
    TOOL_APPROVAL = "TOOL_APPROVAL"  # High-risk action requires user signature
    EXECUTING = "EXECUTING"     # Tool is running (async)
    OBSERVING = "OBSERVING"     # Analyzing tool output (stdout/stderr)
    AWAITING_USER = "AWAITING_USER" # Waiting for user input (e.g. at end of turn)
    HANDOFF = "HANDOFF"         # Relaying to next agent
    ERROR = "ERROR"             # Unrecoverable error state


class ToolCall(BaseModel):
    """Structured tool call from LLM (replaces XML parsing)."""
    tool: str = Field(..., description="Tool name (e.g., 'write_file', 'run_terminal')")
    params: Dict[str, Any] = Field(default_factory=dict, description="Tool parameters")
    requires_approval: bool = Field(default=False, description="If True, enters TOOL_APPROVAL state")
    id: Optional[str] = Field(default=None, description="Native Tool Call ID (e.g. from OpenAI)")


class ToolResult(BaseModel):
    """Result from tool execution."""
    tool: str = Field(default="unknown", description="Name of the tool that executed")
    success: bool = Field(..., description="Whether the tool executed successfully")
    output: str = Field(default="", description="Tool output (stdout/stderr)")
    error: Optional[str] = Field(default=None, description="Error message if failed")
    artifacts: List[str] = Field(default_factory=list, description="Files created/modified")
    duration_ms: int = Field(default=0, description="Execution time in milliseconds")
    # Phase 06.1B: Retry Governance Contract
    error_code: Optional[str] = Field(default=None, description="Structured error code (e.g. ARTIFACT_AMBIGUOUS, PATH_NOT_ALLOWED)")
    retryable: bool = Field(default=True, description="If False, loop must not retry this failure - ask user or proceed")
    # Phase 22: Structured metadata (e.g. diff data for file modifications)
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Structured metadata (e.g. diff_data for inline diff viewer)")


class StateTransition(BaseModel):
    """
    Immutable record of a state transition.
    Used for flight recorder and crash recovery.
    """
    timestamp: datetime = Field(default_factory=datetime.now)
    from_state: AgentState
    to_state: AgentState
    reason: str = Field(..., description="Human-readable reason for transition")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional context")

    model_config = ConfigDict(frozen=True)  # Immutable after creation


class SessionSnapshot(BaseModel):
    """
    Complete snapshot of an agent session.
    Persisted to disk on every state transition for crash recovery.
    """
    session_id: UUID = Field(default_factory=uuid4, description="Unique session identifier")
    project_id: str = Field(..., description="Hash of project root path")
    current_state: AgentState = Field(default=AgentState.IDLE, description="Current agent state")
    chain_depth: int = Field(default=0, ge=0, le=50, description="Recursion depth (safety limit)")
    context_window_usage: int = Field(default=0, ge=0, description="Tokens used in context")
    active_file: Optional[str] = Field(default=None, description="Currently focused file path")
    pending_tool: Optional[ToolCall] = Field(default=None, description="Tool awaiting execution/approval")
    last_tool_result: Optional[ToolResult] = Field(default=None, description="Result of last tool execution")
    last_response: Optional[Union[str, List[Dict[str, Any]]]] = Field(default=None, description="Last LLM response (text or content parts)")
    last_user_message: Optional[str] = Field(default=None, description="Last user request message (for resuming after approvals)")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Session-level metadata (e.g. agent_id)")
    transition_history: List[StateTransition] = Field(default_factory=list, description="Flight recorder")
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    
    # Recovery metadata
    recovery_needed: bool = Field(default=False, description="True if crashed mid-execution")
    last_checkpoint_id: Optional[str] = Field(default=None, description="Last checkpoint for undo")
    
    # Code Interaction Tracker (Phase 9.4 - Bug 4 Fix)
    code_tracker_state: Optional[Dict[str, Any]] = Field(default=None, description="Serialized CodeInteractionTracker state for persistence")
    
    # VFS Shadow Cache (Phase 9.4.2 - Eliminates Write-Read Loops)
    vfs_cache_state: Optional[Dict[str, Any]] = Field(default=None, description="Persisted VFS file content cache for read optimization")

    # Active Constraints (Phase 9.9 / 13.2)
    active_constraints: List[str] = Field(default_factory=list, description="Persistent list of active constraints for this session")

    def get_valid_transitions(self) -> List[AgentState]:
        """Get valid next states based on current state."""
        transitions = {
            AgentState.IDLE: [AgentState.THINKING],
            AgentState.THINKING: [AgentState.PLANNING, AgentState.EXECUTING, AgentState.IDLE, AgentState.ERROR, AgentState.THINKING, AgentState.AWAITING_USER, AgentState.HANDOFF], # Allow self-transition (force loop)
            AgentState.PLANNING: [AgentState.TOOL_APPROVAL, AgentState.EXECUTING, AgentState.ERROR, AgentState.IDLE],
            AgentState.TOOL_APPROVAL: [AgentState.EXECUTING, AgentState.IDLE, AgentState.THINKING, AgentState.ERROR],
            AgentState.EXECUTING: [AgentState.OBSERVING, AgentState.ERROR, AgentState.AWAITING_USER, AgentState.HANDOFF], # Added AWAITING_USER/HANDOFF for Atomic Finalization/Loop Striking
            AgentState.OBSERVING: [AgentState.EXECUTING, AgentState.TOOL_APPROVAL, AgentState.THINKING, AgentState.IDLE, AgentState.ERROR, AgentState.HANDOFF],
            AgentState.ERROR: [AgentState.IDLE],  # Reset after error
            AgentState.AWAITING_USER: [AgentState.IDLE, AgentState.THINKING], # From awaiting to Idle or new Thinking
            AgentState.HANDOFF: [AgentState.IDLE, AgentState.THINKING] # Reset or continue
        }
        return transitions.get(self.current_state, [])

    def can_transition_to(self, new_state: AgentState) -> bool:
        """Check if transition is valid."""
        return new_state in self.get_valid_transitions()

# Constants
MAX_CHAIN_DEPTH = 25  # Hard limit to prevent infinite loops
MAX_CONTEXT_TOKENS = 128000  # Gemini 2.0 context limit
