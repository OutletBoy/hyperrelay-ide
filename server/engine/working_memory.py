
import json
import hashlib
import re
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional

class WorkingMemory:
    """
    Ghost Layer 3: Working Memory (The Frontal Cortex).
    Tracks ephemeral session state to maintain context across context window slides.
    
    GHOST-9: Now per-chat isolated via chat_file parameter.
    Persistence: Backed by .pinpals/{chat_id}/working.json for crash recovery.
    Safety: Implements "Neutral Language" protocol to prevent Zombie Lock.
    """
    
    def __init__(self, workspace_path: str, chat_file: str = "default.json"):
        self.workspace_root = Path(workspace_path).resolve()
        self.chat_file = chat_file
        self.chat_id = self._get_chat_id(chat_file)
        
        # GHOST-9: Per-chat isolated directory (unified under .pinpals)
        self.db_dir = self.workspace_root / ".pinpals" / self.chat_id
        self.persistence_path = self.db_dir / "working.json"
        
        self._ensure_directory()
        self._load()

    def _get_chat_id(self, chat_file: str) -> str:
        """
        Generate unique chat ID from filename for per-chat isolation.
        Uses same algorithm as CheckpointManager/ToolExecutor for consistency.
        """
        # Handle None/empty - default to "default.json"
        if not chat_file:
            chat_file = "default.json"
        
        # Extract only the filename (no path traversal attacks)
        base_name = Path(chat_file).stem
        
        # Sanitize: only allow alphanumeric, underscore, hyphen
        safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', base_name)
        if not safe_name:
            safe_name = "default"
        
        # Generate hash for uniqueness (same chat_file always = same hash)
        hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
        return f"{safe_name}_{hash_suffix}"

    def _ensure_directory(self):
        """Ensure per-chat .hyperrelay/{chat_id} directory exists."""
        self.db_dir.mkdir(parents=True, exist_ok=True)

    def _load(self):
        """Load state from disk or initialize default."""
        # GHOST-9: Check per-chat isolated path ONLY
        # DO NOT migrate from legacy shared working.json - that contains
        # mixed data from all chats and would contaminate new chats.
        # New chats should start with empty working memory.
        if self.persistence_path.exists():
            try:
                data = json.loads(self.persistence_path.read_text(encoding='utf-8'))
                self.state = data
                print(f"📂 [WorkingMemory] Loaded per-chat state: {self.persistence_path.name}")
                return
            except Exception as e:
                print(f"⚠️ [WorkingMemory] Failed to load state: {e}")
        
        # No per-chat file exists - start fresh (DO NOT load legacy shared file)
        self._init_default_state()
        print(f"🆕 [WorkingMemory] Initialized empty state for chat: {self.chat_id}")

    def _init_default_state(self):
        """Initialize fresh state."""
        self.state = {
            "current_task": None,
            "task_started_at": None,
            "files_edited": [],      # [{path, lines, summary}]
            "files_viewed": [],      # [{path, lines, hash}]
            "decisions": [],         # Key decisions this session
            "blocked_patterns": [],  # Things that failed
            "handover_count": 0,
            "total_ticks": 0
        }

    def _persist(self):
        """Save state to disk."""
        try:
            self.persistence_path.write_text(
                json.dumps(self.state, indent=2), 
                encoding='utf-8'
            )
        except Exception as e:
            print(f"⚠️ [WorkingMemory] Failed to persist state: {e}")

    def set_current_task(self, task: str):
        """Update current task focus."""
        self.state["current_task"] = task
        self.state["task_started_at"] = datetime.now().isoformat()
        self._persist()

    def track_edit(self, path: str, lines: str, summary: str):
        """Record a file edit."""
        rel_path = path
        # Try to make relative
        try:
            full_path = Path(path)
            if full_path.is_absolute():
                rel_path = str(full_path.relative_to(self.workspace_root))
        except:
            pass
            
        self.state["files_edited"].append({
            "path": rel_path,
            "lines": lines,
            "summary": summary,
            "timestamp": datetime.now().isoformat()
        })
        self._persist()
    
    def add_decision(self, decision: str):
        """Log a key architectural decision."""
        self.state["decisions"].append({
            "decision": decision,
            "timestamp": datetime.now().isoformat()
        })
        self._persist()
    
    def add_blocked_pattern(self, pattern: str):
        """Record something that failed so AI doesn't repeat it."""
        self.state["blocked_patterns"].append(pattern)
        self._persist()
    
    def to_injection_block(self) -> str:
        """
        Generate context block for prompt injection.
        Follows 'Neutral Language' protocol (No 'Status: Complete').
        """
        if not any([
            self.state["current_task"],
            self.state["files_edited"],
            self.state["decisions"],
            self.state["blocked_patterns"]
        ]):
            return ""
        
        block = "<WORKING_MEMORY>\n"
        
        if self.state["current_task"]:
            block += f"Active Context: {self.state['current_task']}\n"
        
        if self.state["files_edited"]:
            block += "\nRecent Actions (Session):\n"
            # Show last 5
            for f in self.state["files_edited"][-5:]:
                block += f"   - {f['path']} ({f['lines']}): {f['summary']}\n"
        
        if self.state["decisions"]:
            block += "\nKey Decisions Made:\n"
            for d in self.state["decisions"][-5:]:
                block += f"   - {d['decision']}\n"
        
        if self.state["blocked_patterns"]:
            block += "\nDo Not Repeat (Failed Patterns):\n"
            for p in self.state["blocked_patterns"]:
                block += f"   - {p}\n"
        
        block += "</WORKING_MEMORY>\n"
        return block
