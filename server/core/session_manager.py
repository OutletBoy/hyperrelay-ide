"""
Session Manager for HyperRelay Agentic Core
============================================
Thread-safe state machine with persistence for crash recovery.
Implements the "Store" pattern with flight recorder logging.

Author: HyperRelay Architect
Phase: 1 (The Foundation - Strict State Machine)
"""

import os
import json
import threading
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, List, Callable
from uuid import UUID, uuid4

from .state_schema import (
    AgentState, 
    SessionSnapshot, 
    StateTransition, 
    ToolCall, 
    ToolResult,
    MAX_CHAIN_DEPTH
)


# ════════════════════════════════════════════════════════════════
# PHASE 9.1: .pinpals Directory Structure
# Creates persistent memory storage for workspace artifacts
# ════════════════════════════════════════════════════════════════

def ensure_pinpals_dir(workspace_path: str) -> Path:
    """
    Ensure the .pinpals directory structure exists for a workspace.
    Creates all required subdirectories if they don't exist.
    
    This is the foundation of Phase 9's persistent memory system.
    
    Directory Structure:
        .pinpals/
        ├── artifacts/     # task.md, implementation_plan.md, walkthrough.md
        ├── logs/          # Per-task log files
        ├── checkpoints/   # Saved summaries + state snapshots
        └── metadata.json  # Workspace state
    
    Args:
        workspace_path: Path to the workspace directory
        
    Returns:
        Path to the .pinpals directory
    """
    base_path = Path(workspace_path) / ".pinpals"
    
    # Create subdirectories
    subdirs = ["artifacts", "logs", "checkpoints"]
    for subdir in subdirs:
        (base_path / subdir).mkdir(parents=True, exist_ok=True)
    
    # Create metadata.json if it doesn't exist
    metadata_path = base_path / "metadata.json"
    if not metadata_path.exists():
        metadata = {
            "version": "1.0",
            "created": datetime.now().isoformat(),
            "phase": "9.1",
            "manifest_version": 0
        }
        metadata_path.write_text(json.dumps(metadata, indent=2))
        print(f"🏛️ [Phase 9.1] Created .pinpals directory at {base_path}")
    
    # Phase 18 M0: Migrate legacy .hyperrelay/ files to .pinpals/
    try:
        from server.engine.storage_paths import migrate_legacy_to_pinpals
        migrate_legacy_to_pinpals(workspace_path)
    except Exception as e:
        print(f"⚠️ [Storage Migration] Non-fatal migration error: {e}")
    
    return base_path


# Protected directories that AI should not modify/delete
PROTECTED_DIRS = [
    ".pinpals",
    ".hyperrelay",  # Phase 18 M0: Legacy, still protected
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
]


def is_protected_path(path: str) -> bool:
    """
    Check if a path is in a protected directory.
    Used to prevent AI from accidentally deleting its own memory.
    
    Args:
        path: File or directory path to check
        
    Returns:
        True if path contains a protected directory
    """
    path_parts = Path(path).parts
    return any(protected in path_parts for protected in PROTECTED_DIRS)


class InvalidTransitionError(Exception):
    """Raised when an invalid state transition is attempted."""
    def __init__(self, from_state: AgentState, to_state: AgentState, reason: str = ""):
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(f"Invalid transition: {from_state.value} -> {to_state.value}. {reason}")


class SessionManager:
    """
    Thread-safe session state manager with persistence.
    
    Features:
    - Atomic state transitions with validation
    - Automatic persistence to disk on every transition
    - Flight recorder for debugging and crash recovery
    - Thread-safe via threading.Lock
    
    Usage:
        manager = SessionManager(relay_dir="./relay")
        session = manager.create_session(project_path="/path/to/project")
        manager.transition_to(session.session_id, AgentState.THINKING, "User sent message")
    """
    
    def __init__(self, relay_dir: str = "./relay"):
        """
        Initialize the session manager.
        
        Args:
            relay_dir: Base directory for relay data (default: ./relay)
        """
        self.relay_dir = Path(relay_dir)
        self.sessions_dir = self.relay_dir / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        
        # Thread safety (RLock allows reentrant locking for nested calls)
        self._lock = threading.RLock()
        
        # In-memory cache of active sessions
        self._sessions: Dict[UUID, SessionSnapshot] = {}
        
        # Phase D: Chat file to session ID mapping for persistence
        self._chat_sessions: Dict[str, UUID] = {}
        self._chat_sessions_path = self.relay_dir / "chat_sessions.json"
        self._load_chat_sessions_mapping()
        
        # Event listeners for state changes
        self._listeners: List[Callable[[SessionSnapshot, StateTransition], None]] = []
        
        # Flight recorder (last N transitions across all sessions)
        self._flight_recorder: List[Dict] = []
        self._max_flight_records = 100
        
        print(f"🚀 [SessionManager] Initialized. Sessions dir: {self.sessions_dir}")
    
    def _get_session_path(self, session_id: UUID) -> Path:
        """Get the file path for a session's persisted state."""
        return self.sessions_dir / f"{session_id}.json"
    
    def _load_chat_sessions_mapping(self) -> None:
        """Load chat file to session ID mapping from disk."""
        if self._chat_sessions_path.exists():
            try:
                with open(self._chat_sessions_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self._chat_sessions = {k: UUID(v) for k, v in data.items()}
                print(f"📂 [SessionManager] Loaded {len(self._chat_sessions)} chat-session mappings")
            except Exception as e:
                print(f"⚠️ [SessionManager] Failed to load chat sessions mapping: {e}")
                self._chat_sessions = {}
    
    def _save_chat_sessions_mapping(self) -> None:
        """Save chat file to session ID mapping to disk."""
        try:
            data = {k: str(v) for k, v in self._chat_sessions.items()}
            with open(self._chat_sessions_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"⚠️ [SessionManager] Failed to save chat sessions mapping: {e}")

    @staticmethod
    def _extract_chat_name_from_key(mapping_key: str) -> str:
        """Normalize mapping key variants (legacy chat::agent -> chat)."""
        if not isinstance(mapping_key, str):
            return ""
        return mapping_key.split("::", 1)[0]

    @staticmethod
    def _normalize_chat_file(chat_file: str) -> str:
        """Normalize chat-file inputs to the persisted filename key."""
        if not isinstance(chat_file, str):
            return ""
        return Path(chat_file).name.strip()

    @staticmethod
    def _normalize_project_path(project_path: Optional[str]) -> str:
        """Normalize project paths so session comparisons are stable."""
        value = str(project_path or "").strip()
        return os.path.abspath(value) if value else ""

    @classmethod
    def _build_project_scoped_chat_key(cls, chat_file: str, project_path: Optional[str]) -> str:
        """Build the canonical project-scoped chat-session mapping key."""
        chat_name = cls._normalize_chat_file(chat_file)
        normalized_project = cls._normalize_project_path(project_path)
        if not chat_name or not normalized_project:
            return chat_name
        project_hash = hashlib.md5(normalized_project.encode('utf-8')).hexdigest()
        return f"{chat_name}::project::{project_hash}"

    @classmethod
    def _session_matches_project(cls, session: Optional[SessionSnapshot], project_path: Optional[str]) -> bool:
        """Return True when a persisted session belongs to the requested project."""
        if session is None:
            return False
        normalized_project = cls._normalize_project_path(project_path)
        if not normalized_project:
            return True
        return cls._normalize_project_path(session.project_id) == normalized_project

    def _find_mapping_keys_for_chat_unlocked(self, chat_file: str) -> List[str]:
        """Find all mapping keys (legacy + canonical) for a chat file."""
        normalized_chat = self._normalize_chat_file(chat_file)
        if not normalized_chat:
            return []
        return [
            key for key in self._chat_sessions.keys()
            if self._extract_chat_name_from_key(key) == normalized_chat
        ]

    def _resolve_chat_history_path(self, chat_file: str, project_path: str) -> Path:
        """
        Resolve chat history path robustly for workspace-isolated chat files.

        Order:
          1) absolute/relative path as-provided
          2) relay/workspaces/{project_hash}/chats/{chat_file}
          3) relay/chats/{chat_file} (legacy fallback)
        """
        direct_candidate = Path(chat_file)
        if direct_candidate.exists() or direct_candidate.is_absolute():
            return direct_candidate

        project_hash = ""
        if project_path:
            abs_project = os.path.abspath(project_path)
            project_hash = hashlib.md5(abs_project.encode('utf-8')).hexdigest()

        workspace_candidate = None
        if project_hash:
            workspace_candidate = self.relay_dir / "workspaces" / project_hash / "chats" / chat_file
            if workspace_candidate.exists():
                return workspace_candidate

        relay_candidate = self.relay_dir / "chats" / chat_file
        if relay_candidate.exists():
            return relay_candidate

        return workspace_candidate if workspace_candidate else relay_candidate

    def get_session_id_for_chat(self, chat_file: str, project_path: Optional[str] = None) -> Optional[UUID]:
        """Get session ID for a chat file without creating a new session."""
        with self._lock:
            normalized_chat = self._normalize_chat_file(chat_file)
            if not normalized_chat:
                return None

            normalized_project = self._normalize_project_path(project_path)
            scoped_key = self._build_project_scoped_chat_key(normalized_chat, normalized_project)
            if normalized_project:
                scoped = self._chat_sessions.get(scoped_key)
                if scoped:
                    return scoped

            direct = self._chat_sessions.get(normalized_chat)
            if direct:
                if not normalized_project:
                    return direct
                direct_session = self.get_session(direct)
                if self._session_matches_project(direct_session, normalized_project):
                    self._chat_sessions[scoped_key] = direct
                    self._chat_sessions.pop(normalized_chat, None)
                    self._save_chat_sessions_mapping()
                    return direct

            matched_sid = None
            matched_key = None
            for key in self._find_mapping_keys_for_chat_unlocked(normalized_chat):
                sid = self._chat_sessions.get(key)
                if not sid:
                    continue
                if not normalized_project:
                    return sid

                session = self.get_session(sid)
                if self._session_matches_project(session, normalized_project):
                    matched_sid = sid
                    matched_key = key
                    break

            if matched_sid and normalized_project:
                self._chat_sessions[scoped_key] = matched_sid
                if matched_key and matched_key != scoped_key and "::project::" not in matched_key:
                    self._chat_sessions.pop(matched_key, None)
                self._save_chat_sessions_mapping()
                return matched_sid

            return None

    def rename_chat_file(self, old_chat_file: str, new_chat_file: str, project_path: Optional[str] = None) -> bool:
        """
        Move chat->session mapping after chat rename.

        Returns True when an existing mapping was migrated.
        """
        with self._lock:
            old_name = self._normalize_chat_file(old_chat_file)
            new_name = self._normalize_chat_file(new_chat_file)
            if not old_name or not new_name:
                return False
            if old_name == new_name:
                return True

            candidate_keys = self._find_mapping_keys_for_chat_unlocked(old_name)
            if project_path:
                candidate_keys = [
                    key for key in candidate_keys
                    if self._session_matches_project(
                        self.get_session(self._chat_sessions.get(key)) if self._chat_sessions.get(key) else None,
                        project_path,
                    )
                ]
            if not candidate_keys:
                return False

            selected_sid = None
            selected_ts = datetime.min

            for key in candidate_keys:
                sid = self._chat_sessions.get(key)
                if not sid:
                    continue
                sess = self.get_session(sid)
                sess_ts = sess.updated_at if sess else datetime.min
                if selected_sid is None or sess_ts >= selected_ts:
                    selected_sid = sid
                    selected_ts = sess_ts

            if selected_sid is None:
                return False

            for key in candidate_keys:
                self._chat_sessions.pop(key, None)

            target_key = self._build_project_scoped_chat_key(new_name, project_path)
            for key in list(self._chat_sessions.keys()):
                if key == target_key or self._extract_chat_name_from_key(key) != new_name:
                    continue
                if not project_path:
                    self._chat_sessions.pop(key, None)
                    continue
                sid = self._chat_sessions.get(key)
                session = self.get_session(sid) if sid else None
                if self._session_matches_project(session, project_path):
                    self._chat_sessions.pop(key, None)

            self._chat_sessions[target_key] = selected_sid
            self._save_chat_sessions_mapping()
            print(f"🔁 [SessionManager] Renamed chat mapping: {old_name} -> {new_name} ({selected_sid})", flush=True)
            return True

    def reset_session_for_chat(
        self,
        chat_file: str,
        reason: str,
        message_count: Optional[int] = None,
        project_path: Optional[str] = None,
    ) -> bool:
        """
        Hard-reset transient runtime state for a chat after history truncation.

        This prevents post-revert context leakage from stale pending tool/result,
        last_response, and persisted code/VFS session caches.
        """
        with self._lock:
            session_id = self.get_session_id_for_chat(chat_file, project_path)
            if not session_id:
                return False

            session = self.get_session(session_id)
            if not session:
                return False

            meta = dict(session.metadata or {})
            if message_count is not None:
                try:
                    meta['message_count'] = max(int(message_count), 0)
                except Exception:
                    meta['message_count'] = 0

            # Remove stale turn-specific flags that should never survive a revert.
            for stale_key in (
                'turn_message_id',
                'stop_requested',
                'stop_persisted',
                'stop_message_id',
            ):
                meta.pop(stale_key, None)

            transition = StateTransition(
                from_state=session.current_state,
                to_state=AgentState.IDLE,
                reason=f"[CHAT RESET] {reason}",
                metadata={"chat_file": chat_file}
            )

            updated = session.model_copy(update={
                "current_state": AgentState.IDLE,
                "chain_depth": 0,
                "recovery_needed": False,
                "pending_tool": None,
                "last_tool_result": None,
                "last_response": "",
                "last_user_message": None,
                "code_tracker_state": None,
                "vfs_cache_state": None,
                "metadata": meta,
                "updated_at": datetime.now(),
                "transition_history": session.transition_history + [transition],
            })

            self._sessions[session_id] = updated
            self._persist_session(updated)
            self._log_to_flight_recorder(updated, transition)
            print(f"🧹 [SessionManager] Reset runtime state for chat {chat_file} ({session_id})", flush=True)
            return True
    
    def get_or_create_session_for_chat(
        self, 
        chat_file: Optional[str], 
        project_path: str,
        active_file: Optional[str] = None,
        agent_id: Optional[str] = None  # PHASE 2.2: Agent Awareness
    ) -> SessionSnapshot:
        """
        Phase D: Get existing session for a chat file, or create a new one.
        
        This enables session persistence across multiple requests in the same chat.
        
        Args:
            chat_file: Name of the chat file (e.g., "default.json"), or None for new session
            project_path: Absolute path to project root
            active_file: Currently open file (optional)
            agent_id: ID of the agent owning this session (optional)
            
        Returns:
            SessionSnapshot (existing or newly created)
        """
        with self._lock:
            # If no chat_file provided, just create a new session
            if not chat_file:
                session = self.create_session(project_path, active_file)
                if agent_id:
                    meta = session.metadata or {}
                    meta['agent_id'] = agent_id
                    session = session.model_copy(update={"metadata": meta})
                    self._persist_session(session)
                return session

            normalized_chat = self._normalize_chat_file(chat_file) or chat_file

            # Check if we have an existing session for this chat in the current project.
            # Canonical keys are project-scoped to prevent filename collisions across workspaces.
            session_id = self.get_session_id_for_chat(normalized_chat, project_path)

            if session_id is not None:
                session = self.get_session(session_id)
                
                if session:
                    # ════════════════════════════════════════════════════════════════
                    # THE 'FRESH BRAIN' MANDATE (Context Leak Prevention)
                    # ════════════════════════════════════════════════════════════════
                    # Validate that the on-disk file matches the session's memory.
                    # If file is shorter (e.g. user deleted history), we MUST wipe memory.
                    
                    current_msg_count = 0
                    try:
                        chat_path = self._resolve_chat_history_path(normalized_chat, project_path)
                        if chat_path.exists():
                            with open(chat_path, 'r', encoding='utf-8') as f:
                                hist = json.load(f)
                                if isinstance(hist, list):
                                    current_msg_count = len(hist)
                        
                        cached_count = session.metadata.get('message_count', 0)
                        
                        if current_msg_count < cached_count:
                            print(f"🧠 [Fresh Brain] Context Leak Detected! File ({current_msg_count}) < Session ({cached_count}). Forcing Amnesia.", flush=True)
                            session = self.force_reset(session_id, "Context Leak Detected (File Truncated / New Chat)")
                    except Exception as e:
                        print(f"⚠️ [SessionManager] Fresh Brain check failed: {e}", flush=True)

                    # PHASE 4.7 FIX: Do NOT reset if session is in an ACTIVE state (unless we just forced reset above)
                    resumable_states = [AgentState.EXECUTING, AgentState.TOOL_APPROVAL]
                    
                    # PHASE 20 FIX: Also consider THINKING resumable when it was reached
                    # via tool rejection. handle_reject transitions TOOL_APPROVAL → THINKING
                    # and returns resume=True. The frontend's sendMessageStreaming triggers
                    # a new /api/agent/v1/chat request. Without this check, THINKING gets
                    # force-reset to IDLE, killing the retry flow and losing rejection context.
                    is_thinking_after_rejection = (
                        session.current_state == AgentState.THINKING
                        and session.last_tool_result is not None
                        and not session.last_tool_result.success
                        and (datetime.now() - session.updated_at).total_seconds() < 30
                    )
                    
                    updates = {}
                    meta_updates = dict(session.metadata or {})

                    # Always sync baseline to disk truth, including 0 after truncation.
                    meta_updates['message_count'] = max(current_msg_count, 0)
                    updates['metadata'] = meta_updates
                    
                    if session.current_state in resumable_states or is_thinking_after_rejection:
                        # Safety net: detect stale TOOL_APPROVAL sessions
                        # If pending_tool is None (cleared by failed reject) or session is older than 2 min, force reset
                        is_stale_approval = (
                            session.current_state == AgentState.TOOL_APPROVAL
                            and (
                                session.pending_tool is None
                                or (datetime.now() - session.updated_at).total_seconds() > 120
                            )
                        )
                        if is_stale_approval:
                            print(f"♻️ [SessionManager] Stale TOOL_APPROVAL detected (pending_tool={session.pending_tool is not None}, age={int((datetime.now() - session.updated_at).total_seconds())}s) - force resetting", flush=True)
                            session = self.force_reset(session_id, "Stale TOOL_APPROVAL session recovered")
                        else:
                            if is_thinking_after_rejection:
                                print(f"🔄 [SessionManager] Session {session_id} is THINKING after rejection — preserving for retry (age={int((datetime.now() - session.updated_at).total_seconds())}s)", flush=True)
                            else:
                                print(f"🔄 [SessionManager] Session {session_id} is ACTIVE ({session.current_state.value}) - NOT resetting", flush=True)
                            updates["updated_at"] = datetime.now()
                    elif session.current_state != AgentState.IDLE:
                        print(f"♻️ [SessionManager] Resetting session {session_id} to IDLE for new request", flush=True)
                        session = self.force_reset(session_id, "New request in same chat")
                    
                    # Update active file if changed (clear when toggle is OFF)
                    if active_file != session.active_file:
                        updates["active_file"] = active_file
                        updates["updated_at"] = datetime.now()
                        
                    # Update Agent ID if provided (Phase 2.2)
                    if agent_id and meta_updates.get('agent_id') != agent_id:
                        meta_updates['agent_id'] = agent_id
                        updates["metadata"] = meta_updates
                        updates["updated_at"] = datetime.now()
                        
                    if updates:
                        session = session.model_copy(update=updates)
                        self._sessions[session_id] = session
                        self._persist_session(session)
                    
                    print(f"🔄 [SessionManager] Reusing session {session_id} for chat {normalized_chat}", flush=True)
                    return session
            
            # Create new session
            session = self.create_session(project_path, active_file)
            
            # Apply agent_id if provided
            meta = session.metadata or {}
            if agent_id:
                meta['agent_id'] = agent_id
            
            # THE FRESH BRAIN MANDATE (Base Line)
            # Record initial length to establish baseline for future leak checks
            try:
                msg_count = 0
                c_path = self._resolve_chat_history_path(normalized_chat, project_path)
                if c_path.exists():
                    with open(c_path, 'r', encoding='utf-8') as f:
                        h = json.load(f)
                        msg_count = len(h) if isinstance(h, list) else 0

                meta['message_count'] = max(msg_count, 0)
            except Exception as e:
                print(f"⚠️ [SessionManager] Failed to set baseline count: {e}", flush=True)
                
            # Update and persist
            session = session.model_copy(update={"metadata": meta})
            self._persist_session(session)
            
            # Map chat file to session using a project-scoped canonical key.
            scoped_key = self._build_project_scoped_chat_key(normalized_chat, project_path)
            self._chat_sessions[scoped_key] = session.session_id
            for legacy_key in list(self._chat_sessions.keys()):
                if legacy_key != scoped_key and self._extract_chat_name_from_key(legacy_key) == normalized_chat and self._chat_sessions.get(legacy_key) == session.session_id:
                    self._chat_sessions.pop(legacy_key, None)
            self._save_chat_sessions_mapping()
            
            print(f"🆕 [SessionManager] Created new session {session.session_id} for chat {normalized_chat} (agent={agent_id}) | Baseline: {meta.get('message_count', 0)}", flush=True)
            return session

    def get_chat_file_for_session(self, session_id: UUID) -> Optional[str]:
        with self._lock:
            for mapping_key, sid in self._chat_sessions.items():
                if sid == session_id:
                    return self._extract_chat_name_from_key(mapping_key)
            return None

    async def get_chat_history(self, session_id: UUID) -> Optional[List[Dict]]:
        """
        PHASE 9.4.7: Get chat history for a session.

        Retrieves the chat history from the associated chat file on disk.

        Args:
            session_id: UUID of the session

        Returns:
            List of message dictionaries, or None if no history found
        """
        # Get the chat file path for this session
        chat_file = self.get_chat_file_for_session(session_id)
        if not chat_file:
            return None

        # Read the chat history from disk
        try:
            session = self.get_session(session_id)
            project_path = session.project_id if session else ""
            chat_path = self._resolve_chat_history_path(chat_file, project_path)
            if not chat_path.exists():
                return None

            with open(chat_path, 'r', encoding='utf-8') as f:
                history = json.load(f)

            if isinstance(history, list):
                return history
            else:
                print(f"⚠️ [SessionManager] Chat history is not a list: {chat_file}")
                return None

        except json.JSONDecodeError as e:
            print(f"⚠️ [SessionManager] Failed to parse chat history {chat_file}: {e}")
            return None
        except Exception as e:
            print(f"⚠️ [SessionManager] Error reading chat history {chat_file}: {e}")
            return None
    
    def update_session(self, session_id: UUID) -> Optional[SessionSnapshot]:
        """
        Update session timestamp without changing state.
        Used for keeping sessions alive during resumption.
        
        Args:
            session_id: UUID of the session to update
            
        Returns:
            Updated SessionSnapshot or None if not found
        """
        with self._lock:
            session = self.get_session(session_id)
            if not session:
                return None
            
            # Update timestamp
            updated_session = session.model_copy(update={
                "updated_at": datetime.now()
            })
            self._sessions[session_id] = updated_session
            self._persist_session(updated_session)
            
            return updated_session
    
    def _persist_session(self, session: SessionSnapshot) -> None:
        """
        Persist session state to disk atomically.
        Uses temp file + rename for crash safety.
        Includes retry logic for Windows file locking (WinError 32).
        """
        import time
        
        session_path = self._get_session_path(session.session_id)
        temp_path = session_path.with_suffix('.tmp')
        
        max_retries = 5
        base_delay = 0.1  # 100ms initial delay
        
        for attempt in range(max_retries):
            try:
                # Serialize to JSON (Pydantic handles datetime/UUID)
                data = session.model_dump(mode='json')
                
                # Write to temp file first
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2, default=str)
                
                # Atomic rename - handle Windows file locking
                if session_path.exists():
                    try:
                        session_path.unlink()
                    except PermissionError as pe:
                        # WinError 32: File is being used by another process
                        if attempt < max_retries - 1:
                            delay = base_delay * (2 ** attempt)  # Exponential backoff
                            print(f"⏳ [SessionManager] File locked, retrying in {delay:.2f}s (attempt {attempt + 1}/{max_retries})")
                            time.sleep(delay)
                            continue
                        else:
                            raise
                
                temp_path.rename(session_path)
                return  # Success!
                
            except PermissionError as e:
                # Retry on Windows file locking
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    print(f"⏳ [SessionManager] File permission error, retrying in {delay:.2f}s (attempt {attempt + 1}/{max_retries})")
                    time.sleep(delay)
                    continue
                else:
                    print(f"⚠️ [SessionManager] Failed to persist session {session.session_id} after {max_retries} attempts: {e}")
                    # Clean up temp file if it exists
                    if temp_path.exists():
                        try:
                            temp_path.unlink()
                        except Exception:
                            pass
                    raise
            except Exception as e:
                print(f"⚠️ [SessionManager] Failed to persist session {session.session_id}: {e}")
                # Clean up temp file if it exists
                if temp_path.exists():
                    try:
                        temp_path.unlink()
                    except Exception:
                        pass
                raise

    
    def _load_session(self, session_id: UUID) -> Optional[SessionSnapshot]:
        """Load a session from disk."""
        session_path = self._get_session_path(session_id)
        
        if not session_path.exists():
            return None
        
        try:
            with open(session_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return SessionSnapshot.model_validate(data)
        except Exception as e:
            print(f"⚠️ [SessionManager] Failed to load session {session_id}: {e}")
            return None
    
    def _log_to_flight_recorder(self, session: SessionSnapshot, transition: StateTransition) -> None:
        """Add entry to flight recorder for debugging."""
        record = {
            "timestamp": transition.timestamp.isoformat(),
            "session_id": str(session.session_id),
            "from_state": transition.from_state.value,
            "to_state": transition.to_state.value,
            "reason": transition.reason,
            "chain_depth": session.chain_depth,
            "active_file": session.active_file
        }
        
        self._flight_recorder.append(record)
        
        # Trim if too long
        if len(self._flight_recorder) > self._max_flight_records:
            self._flight_recorder = self._flight_recorder[-self._max_flight_records:]
        
        # Log to console
        print(f"📊 [State] {transition.from_state.value} -> {transition.to_state.value} | {transition.reason}")
    
    def create_session(self, project_path: str, active_file: Optional[str] = None) -> SessionSnapshot:
        """
        Create a new session for a project.
        
        Args:
            project_path: Absolute path to project root
            active_file: Currently open file (optional)
            
        Returns:
            New SessionSnapshot in IDLE state
        """
        with self._lock:
            session = SessionSnapshot(
                session_id=uuid4(),
                project_id=project_path,  # Will be hashed by validator
                current_state=AgentState.IDLE,
                active_file=active_file
            )
            
            # Cache in memory
            self._sessions[session.session_id] = session
            
            # Persist to disk
            self._persist_session(session)
            
            print(f"✨ [SessionManager] Created session {session.session_id} for project {session.project_id}", flush=True)
            
            return session
    
    def get_session(self, session_id: UUID) -> Optional[SessionSnapshot]:
        """
        Get a session by ID (from cache or disk).
        
        Args:
            session_id: UUID of the session
            
        Returns:
            SessionSnapshot or None if not found
        """
        with self._lock:
            # Check memory cache first
            if session_id in self._sessions:
                return self._sessions[session_id]
            
            # Try loading from disk
            session = self._load_session(session_id)
            if session:
                self._sessions[session_id] = session
            
            return session
    
    def transition_to(
        self, 
        session_id: UUID, 
        new_state: AgentState, 
        reason: str,
        metadata: Optional[Dict] = None
    ) -> SessionSnapshot:
        """
        Transition a session to a new state.
        
        This is the CORE method. It:
        1. Validates the transition is allowed
        2. Creates immutable transition record
        3. Updates session state
        4. Persists to disk (crash recovery)
        5. Notifies listeners
        6. Logs to flight recorder
        
        Args:
            session_id: UUID of the session
            new_state: Target AgentState
            reason: Human-readable reason for transition
            metadata: Optional additional context
            
        Returns:
            Updated SessionSnapshot
            
        Raises:
            InvalidTransitionError: If transition is not allowed
            ValueError: If session not found
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                session = self._load_session(session_id)
                if not session:
                    raise ValueError(f"Session {session_id} not found")

            if session.current_state == AgentState.IDLE and new_state == AgentState.IDLE:
                return session

            if not session.can_transition_to(new_state):
                valid = session.get_valid_transitions()
                raise InvalidTransitionError(
                    session.current_state,
                    new_state,
                    f"Valid transitions: {[s.value for s in valid]}"
                )

            transition = StateTransition(
                from_state=session.current_state,
                to_state=new_state,
                reason=reason,
                metadata=metadata or {}
            )

            updated_session = session.model_copy(update={
                "current_state": new_state,
                "updated_at": datetime.now(),
                "transition_history": session.transition_history + [transition],
                "recovery_needed": new_state == AgentState.EXECUTING
            })

            if new_state == AgentState.THINKING and session.current_state == AgentState.OBSERVING:
                new_depth = session.chain_depth + 1
                if new_depth >= MAX_CHAIN_DEPTH:
                    raise InvalidTransitionError(
                        session.current_state,
                        new_state,
                        f"Max chain depth ({MAX_CHAIN_DEPTH}) exceeded. Stopping to prevent infinite loop."
                    )
                updated_session = updated_session.model_copy(update={
                    "chain_depth": new_depth
                })
            elif new_state == AgentState.IDLE:
                updated_session = updated_session.model_copy(update={
                    "chain_depth": 0,
                    "recovery_needed": False
                })

            self._sessions[session_id] = updated_session
            self._persist_session(updated_session)
            self._log_to_flight_recorder(updated_session, transition)

            for listener in self._listeners:
                try:
                    listener(updated_session, transition)
                except Exception as e:
                    print(f"⚠️ [SessionManager] Listener error: {e}")

            return updated_session

    def set_pending_tool(self, session_id: UUID, tool_call: ToolCall) -> SessionSnapshot:
        """Set the pending tool for a session."""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            updated = session.model_copy(update={
                "pending_tool": tool_call,
                "updated_at": datetime.now()
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            
            return updated

    def set_last_user_message(self, session_id: UUID, user_message: str) -> SessionSnapshot:
        """Set the last user request message for a session."""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")

            updated = session.model_copy(update={
                "last_user_message": user_message,
                "updated_at": datetime.now()
            })

            self._sessions[session_id] = updated
            self._persist_session(updated)

            return updated
    
    def set_tool_result(self, session_id: UUID, result: ToolResult) -> SessionSnapshot:
        """Set the last tool result for a session."""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            updated = session.model_copy(update={
                "last_tool_result": result,
                "pending_tool": None,  # Clear pending tool
                "updated_at": datetime.now()
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            
            return updated
    
    def set_last_response(self, session_id: UUID, response: str) -> SessionSnapshot:
        """Set the last LLM response for a session."""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            updated = session.model_copy(update={
                "last_response": response,
                "updated_at": datetime.now()
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            
            return updated
    
    def set_active_file(self, session_id: UUID, file_path: Optional[str]) -> SessionSnapshot:
        """Update the active file for a session."""
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            updated = session.model_copy(update={
                "active_file": file_path,
                "updated_at": datetime.now()
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            
            return updated
            
    def update_session_agent(self, session_id: UUID, new_agent_id: str) -> SessionSnapshot:
        """
        Hot-Swap: Update the agent ID for an active session without resetting state.
        Used when the user switches agents mid-conversation (e.g., GPT -> Gemini).
        
        Args:
            session_id: The session UUID
            new_agent_id: The new agent ID string
            
        Returns:
            Updated SessionSnapshot
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            # Update metadata
            meta = session.metadata or {}
            old_agent_id = meta.get('agent_id', 'unknown')
            meta['agent_id'] = new_agent_id
            
            # Create transition record for audit trail
            transition = StateTransition(
                from_state=session.current_state,
                to_state=session.current_state, # State preserved
                reason=f"Hot-Swap: {old_agent_id} -> {new_agent_id}",
                metadata={"hot_swap": True, "old_agent": old_agent_id, "new_agent": new_agent_id}
            )
            
            updated = session.model_copy(update={
                "metadata": meta,
                "updated_at": datetime.now(),
                "transition_history": session.transition_history + [transition]
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            self._log_to_flight_recorder(updated, transition)
            
            print(f"🔀 [SessionManager] Hot-Swapped session {session_id}: {old_agent_id} -> {new_agent_id}")
            return updated
            
    def save_session(self, session: SessionSnapshot) -> None:
        """
        Manually save a modified session object.
        Used by routes/logic that need to tweak fields not covered by specific setters.
        """
        with self._lock:
            # Update generic cache
            self._sessions[session.session_id] = session
            # Persist
            self._persist_session(session)
    
    def add_listener(self, callback: Callable[[SessionSnapshot, StateTransition], None]) -> None:
        """Add a listener for state transitions."""
        self._listeners.append(callback)
    
    def remove_listener(self, callback: Callable) -> None:
        """Remove a state transition listener."""
        if callback in self._listeners:
            self._listeners.remove(callback)
    
    def get_flight_recorder(self) -> List[Dict]:
        """Get the flight recorder log."""
        return self._flight_recorder.copy()
    
    def recover_crashed_sessions(self) -> List[SessionSnapshot]:
        """
        Find and return sessions that were in EXECUTING state when server crashed.
        Called on server startup for crash recovery.
        
        Returns:
            List of sessions needing recovery
        """
        crashed = []
        
        for session_file in self.sessions_dir.glob("*.json"):
            try:
                with open(session_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                
                session = SessionSnapshot.model_validate(data)
                
                if session.recovery_needed or session.current_state == AgentState.EXECUTING:
                    print(f"⚠️ [Recovery] Found crashed session: {session.session_id} in state {session.current_state.value}")
                    crashed.append(session)
                    self._sessions[session.session_id] = session
                    
            except Exception as e:
                print(f"⚠️ [Recovery] Failed to check {session_file}: {e}")
        
        return crashed
    
    def force_reset(self, session_id: UUID, reason: str = "Manual reset") -> SessionSnapshot:
        """
        Force-reset a session to IDLE state (bypasses validation).
        Use for crash recovery or manual intervention.
        """
        with self._lock:
            session = self._sessions.get(session_id) or self._load_session(session_id)
            if not session:
                raise ValueError(f"Session {session_id} not found")
            
            transition = StateTransition(
                from_state=session.current_state,
                to_state=AgentState.IDLE,
                reason=f"[FORCE RESET] {reason}"
            )
            
            updated = session.model_copy(update={
                "current_state": AgentState.IDLE,
                "chain_depth": 0,
                "recovery_needed": False,
                "pending_tool": None,
                "updated_at": datetime.now(),
                "transition_history": session.transition_history + [transition]
            })
            
            self._sessions[session_id] = updated
            self._persist_session(updated)
            self._log_to_flight_recorder(updated, transition)
            
            return updated


# Module-level singleton
_session_manager: Optional[SessionManager] = None


def get_session_manager(relay_dir: str = "./relay") -> SessionManager:
    """Get or create the global session manager instance."""
    global _session_manager
    if _session_manager is None:
        _session_manager = SessionManager(relay_dir=relay_dir)
    return _session_manager
