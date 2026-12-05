"""
Episodic Memory System ("Short-Term Brain") for PENPALS
=========================================================
Prevents "Context Hallucinations" by recording WHAT happened, 
WHERE (Current Directory) it happened, and filtering out noise.

Author: Windsurf Claude
Phase: 3 - Autonomous Feedback Loops
Phase 7.5: Session-Aware Isolation & Identity Firewall
"""

from collections import deque, OrderedDict
from datetime import datetime
from typing import Optional, Dict, List, Any
import threading

class SessionMemory:
    """
    Rolling buffer of recent terminal commands and file edits.
    Provides context-aware history to prevent AI hallucinations.
    
    PHASE 7.5: Now Session-Aware to prevent "Zombie Memory" leaks.
    """
    
    # Trivial commands that should NOT be recorded if successful
    TRIVIAL_COMMANDS = {
        'cd', 'cls', 'clear', 'pwd', 'echo', 'whoami', 'date', 'time',
        'ls', 'dir', 'tree'  # Only trivial if exit_code == 0
    }
    
    # PHASE 7.5: Volatile State Guard - Max number of active sessions to track
    MAX_SESSIONS = 50
    DEFAULT_BUFFER_SIZE = 15
    
    def __init__(self):
        """Initialize session-aware memory store."""
        # Map session_id -> deque of events
        # We use OrderedDict to implement LRU eviction for Volatile State Guard
        self._sessions: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.RLock()
    
    def __bool__(self) -> bool:
        """Always return True - the memory system exists."""
        return True
    
    def _get_buffer(self, session_id: str) -> deque:
        """
        Get or create buffer for session_id.
        Implements Volatile State Guard (LRU eviction).
        """
        with self._lock:
            # Normalize ID
            sid = str(session_id)
            
            if sid in self._sessions:
                # Move to end (most recently used)
                self._sessions.move_to_end(sid)
                return self._sessions[sid]
            
            # Create new buffer
            # Volatile State Guard: Evict oldest if full
            if len(self._sessions) >= self.MAX_SESSIONS:
                oldest_id, _ = self._sessions.popitem(last=False)
                # print(f"🧹 [SessionMemory] Evicted dormant session: {oldest_id}")
            
            new_buffer = deque(maxlen=self.DEFAULT_BUFFER_SIZE)
            self._sessions[sid] = new_buffer
            return new_buffer

    def _truncate(self, text: str, max_len: int = 1000) -> str:
        """
        Smart truncation: Keep Head (200) + Tail (800).
        Errors usually live in the tail, so we preserve more of it.
        """
        if not text or len(text) <= max_len:
            return text
        
        head_len = 200
        tail_len = 800
        
        # Ensure we don't exceed the text length
        if head_len + tail_len >= len(text):
            return text
        
        head = text[:head_len]
        tail = text[-tail_len:]
        
        return f"{head}\n\n[...truncated {len(text) - head_len - tail_len} chars...]\n\n{tail}"
    
    def _is_trivial_command(self, cmd: str) -> bool:
        """Check if a command is trivial (shouldn't be recorded if successful)."""
        if not cmd:
            return True
        
        base_cmd = cmd.strip().split()[0].lower() if cmd.strip() else ''
        return base_cmd in self.TRIVIAL_COMMANDS
    
    def add_terminal_event(self, cmd: str, output: str, exit_code: int, cwd: str, session_id: str = "global") -> bool:
        """
        Add a terminal event to memory for specific session.
        """
        # Noise Filter: Skip trivial successful commands
        if exit_code == 0 and self._is_trivial_command(cmd):
            return False
        
        # Truncate long output (preserve errors in tail)
        truncated_output = self._truncate(output, max_len=1000)
        
        event = {
            "type": "term",
            "cmd": cmd,
            "val": truncated_output,
            "exit_code": exit_code,
            "cwd": cwd,
            "time": datetime.now().isoformat()
        }
        
        with self._lock:
            buffer = self._get_buffer(session_id)
            buffer.append(event)
            
        return True
    
    def add_edit_event(self, filename: str, cwd: str, session_id: str = "global") -> None:
        """
        Add a file edit event to memory for specific session.
        """
        event = {
            "type": "edit",
            "file": filename,
            "cwd": cwd,
            "time": datetime.now().isoformat()
        }
        
        with self._lock:
            buffer = self._get_buffer(session_id)
            buffer.append(event)
    
    def get_recent_history(self, session_id: str = "global") -> str:
        """
        Returns formatted history string for AI context injection.
        
        PHASE 7.5: Identity Firewall
        Wraps content in SYSTEM ENVIRONMENT LOG header to prevent
        user-attribution hallucinations.
        """
        with self._lock:
            # Don't create buffer if checks, just return empty
            if session_id not in self._sessions:
                return ""
            buffer = self._sessions[session_id]
            if not buffer:
                return ""
                
            # Snapshot content to avoid race conditions during iteration
            events = list(buffer)
        
        lines = []
        
        for i, event in enumerate(events, 1):
            # Format CWD for display (last 2-3 path components)
            cwd = event.get("cwd", "")
            try:
                import os
                # Basic relative path logic if possible, else simplified absolute
                # p = Path(cwd)
                # cwd_display = f".../{p.parent.name}/{p.name}" 
                # Keeping existing string split logic for safety/speed without pathlib
                cwd_parts = os.path.normpath(cwd).split(os.sep)
                if len(cwd_parts) > 3:
                    cwd_display = ".../" + "/".join(cwd_parts[-2:])
                else:
                    cwd_display = cwd
            except:
                cwd_display = cwd
            
            if event["type"] == "term":
                # Terminal event
                exit_code = event.get("exit_code", 0)
                status = "OK" if exit_code == 0 else f"Failed (exit {exit_code})"
                cmd = event.get("cmd", "")
                output = event.get("val", "")
                
                lines.append(f"{i}. [cwd: {cwd_display}] TERMINAL: {cmd} ({status})")
                
                # Include output preview for failures or non-empty output
                if exit_code != 0 and output:
                    # Show first 300 chars of output for errors
                    output_preview = output[:300].replace('\n', '\n   ')
                    if len(output) > 300:
                        output_preview += "..."
                    lines.append(f"   Output: {output_preview}")
            
            elif event["type"] == "edit":
                # File edit event
                filename = event.get("file", "unknown")
                lines.append(f"{i}. [cwd: {cwd_display}] EDIT: saved '{filename}'")
        
        history_content = "\n".join(lines)
        
        # IDENTITY FIREWALL (Phase 7.5)
        # Prevents "I see you ran..." attribution to User.
        wrapper = f"""=== SYSTEM ENVIRONMENT LOG (AUTO-GENERATED) ===
[This data is provided by the IDE kernel, not the User.]
{history_content}
============================================="""
        
        return wrapper
    
    def clear(self, session_id: str = None) -> None:
        """
        Clear memory.
        If session_id provided, clear only that session.
        If None, clear ALL sessions (Hard Reset).
        """
        with self._lock:
            if session_id:
                if session_id in self._sessions:
                    self._sessions[session_id].clear()
            else:
                self._sessions.clear()
    
    def get_stats(self, session_id: str = "global") -> Dict:
        """Get memory statistics for a session."""
        with self._lock:
            if session_id not in self._sessions:
                return {"total_events": 0}
            
            buffer = self._sessions[session_id]
            term_count = sum(1 for e in buffer if e.get("type") == "term")
            edit_count = sum(1 for e in buffer if e.get("type") == "edit")
            error_count = sum(1 for e in buffer if e.get("type") == "term" and e.get("exit_code", 0) != 0)
            
            return {
                "session_id": session_id,
                "total_events": len(buffer),
                "terminal_events": term_count,
                "edit_events": edit_count,
                "error_count": error_count,
                "max_capacity": self.DEFAULT_BUFFER_SIZE
            }
    
    def get_global_stats(self) -> Dict:
        """Get global stats for all sessions."""
        with self._lock:
            return {
                "active_sessions": len(self._sessions),
                "max_sessions": self.MAX_SESSIONS,
                "total_events_stored": sum(len(b) for b in self._sessions.values())
            }


# Module-level singleton for easy import
_session_memory: Optional[SessionMemory] = None


def get_session_memory() -> SessionMemory:
    """Get or create the global session memory instance."""
    global _session_memory
    if _session_memory is None:
        _session_memory = SessionMemory()
    return _session_memory
