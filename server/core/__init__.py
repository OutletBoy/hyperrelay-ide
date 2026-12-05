"""
HyperRelay Core Module - Phase 0 Isolation
==========================================
Pure domain logic. NO IO operations. NO legacy imports from server.py.

This module contains:
- state_schema.py: AgentState enum, SessionSnapshot model
- session_manager.py: Thread-safe state machine with persistence
- utils.py: Shared utilities (extracted from legacy if needed)

Author: HyperRelay Architect
Phase: 0 (Isolation Strategy)
"""

from .state_schema import (
    AgentState, 
    SessionSnapshot, 
    StateTransition,
    ToolCall,
    ToolResult,
    MAX_CHAIN_DEPTH,
    MAX_CONTEXT_TOKENS
)
from .session_manager import (
    SessionManager,
    InvalidTransitionError,
    get_session_manager,
    # Phase 9.1: Directory Structure
    ensure_pinpals_dir,
    is_protected_path,
    PROTECTED_DIRS
)
from .code_tracker import (
    CodeInteractionTracker,
    EditedFileInfo,
    ViewedFileInfo,
    create_code_tracker
)

__all__ = [
    # State Schema
    'AgentState', 
    'SessionSnapshot', 
    'StateTransition',
    'ToolCall',
    'ToolResult',
    'MAX_CHAIN_DEPTH',
    'MAX_CONTEXT_TOKENS',
    # Session Manager
    'SessionManager',
    'InvalidTransitionError',
    'get_session_manager',
    # Phase 9.1: Directory Structure
    'ensure_pinpals_dir',
    'is_protected_path',
    'PROTECTED_DIRS',
    # Phase 9.4: Code Interaction Tracking
    'CodeInteractionTracker',
    'EditedFileInfo',
    'ViewedFileInfo',
    'create_code_tracker',
]
