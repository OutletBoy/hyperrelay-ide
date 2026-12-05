"""
Debug Logger - Session-based logging for HyperRelay debugging.

Creates structured log files in relay/debug_logs/ for each session,
capturing API calls, SSE events, tool executions, and handoffs.

Usage:
    from server.engine.debug_logger import DebugLogger
    
    logger = DebugLogger(relay_dir)
    logger.start_session(session_id, agent_name, model)
    logger.log_api_call(provider, tokens, context)
    logger.log_tool_call(tool_name, params)
    logger.log_tool_result(tool_name, success, summary)
    logger.log_handoff(from_agent, to_agent, tag)
    logger.log_sse_event(event_type, data_size)
    logger.end_session(result_type)
"""

import os
import json
from datetime import datetime
from typing import Optional, Dict, Any, List
import threading


class DebugLogger:
    """Session-based debug logger for HyperRelay."""
    
    # Keep only the last N session logs to prevent disk bloat
    MAX_LOG_FILES = 50
    
    def __init__(self, relay_dir: str):
        self.relay_dir = relay_dir
        self.log_dir = os.path.join(relay_dir, "debug_logs")
        os.makedirs(self.log_dir, exist_ok=True)
        
        self._current_session_id: Optional[str] = None
        self._current_log_path: Optional[str] = None
        self._log_file = None
        self._lock = threading.Lock()
        
        # Counters for session summary
        self._api_calls = 0
        self._tool_calls = 0
        self._sse_events = 0
        self._errors = 0
        self._handoffs = 0
        
        # Cleanup old logs on init
        self._cleanup_old_logs()
    
    def _cleanup_old_logs(self):
        """Remove oldest log files if over MAX_LOG_FILES."""
        try:
            log_files = sorted([
                os.path.join(self.log_dir, f)
                for f in os.listdir(self.log_dir)
                if f.endswith('.log')
            ], key=os.path.getmtime)
            
            while len(log_files) > self.MAX_LOG_FILES:
                oldest = log_files.pop(0)
                os.remove(oldest)
        except Exception:
            pass  # Non-fatal
    
    def _timestamp(self) -> str:
        """Get current timestamp in log format."""
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]
    
    def _write(self, message: str):
        """Thread-safe write to current log file."""
        if not self._current_log_path:
            return
        
        with self._lock:
            try:
                with open(self._current_log_path, 'a', encoding='utf-8') as f:
                    f.write(f"[{self._timestamp()}] {message}\n")
            except Exception:
                pass  # Never crash on logging
    
    def start_session(self, session_id: str, agent_name: str, model: str, 
                      provider: str = "unknown"):
        """Start a new debug session log."""
        self._current_session_id = session_id
        
        # Create log file with timestamp and agent name
        timestamp = datetime.now().strftime("%H%M%S")
        safe_agent = agent_name.replace(' ', '_').replace('/', '-')[:20]
        filename = f"session_{timestamp}_{safe_agent}.log"
        self._current_log_path = os.path.join(self.log_dir, filename)
        
        # Reset counters
        self._api_calls = 0
        self._tool_calls = 0
        self._sse_events = 0
        self._errors = 0
        self._handoffs = 0
        
        # Write header
        self._write("=" * 60)
        self._write(f"SESSION START: {session_id}")
        self._write(f"AGENT: {agent_name}")
        self._write(f"MODEL: {model}")
        self._write(f"PROVIDER: {provider}")
        self._write(f"TIME: {datetime.now().isoformat()}")
        self._write("=" * 60)
        
        # Update latest.log symlink (or copy on Windows)
        latest_path = os.path.join(self.log_dir, "latest.log")
        try:
            if os.path.exists(latest_path):
                os.remove(latest_path)
            # Windows doesn't support symlinks well, so we'll just track the filename
            with open(latest_path, 'w') as f:
                f.write(f"Latest session: {filename}\n")
                f.write(f"Full path: {self._current_log_path}\n")
        except Exception:
            pass
    
    def log_tool_execution(self, tool_name: str, params: Dict[str, Any], 
                 result: Optional[Dict[str, Any]] = None,
                 duration_ms: int = 0,
                 error: Optional[str] = None):
        """Unified logging for tool execution (call + result)."""
        self._tool_calls += 1
        
        # Summarize params
        param_summary = {}
        if params:
            for k, v in params.items():
                if isinstance(v, str) and len(v) > 100:
                    param_summary[k] = f"<{len(v)} chars>"
                else:
                    param_summary[k] = v
        
        status = "FAILURE" if error else "SUCCESS"
        result_str = json.dumps(result, default=str) if result else ""
        if len(result_str) > 200:
            result_str = result_str[:200] + "..."
            
        self._write(
            f"TOOL: {tool_name} | {status} | {duration_ms}ms | "
            f"params: {json.dumps(param_summary, default=str)} | "
            f"result: {result_str} | error: {error or ''}"
        )
        if error:
            self._errors += 1

    # Alias for compatibility and to fix 'attribute missing' errors
    log_tool = log_tool_execution

    def log_api_call(self, provider: str, total_tokens: int, 
                     context: Optional[str] = None,
                     system_tokens: int = 0,
                     message_tokens: int = 0,
                     tool_tokens: int = 0,
                     base_prompt_tokens: int = 0):
        """Log an LLM API call with token breakdown."""
        self._api_calls += 1
        
        token_detail = f"sys:{system_tokens} msg:{message_tokens} tools:{tool_tokens}"
        base_detail = f" base_prompt:{base_prompt_tokens}" if base_prompt_tokens else ""
        ctx = f" | context: {context}" if context else ""
        
        self._write(
            f"API_CALL #{self._api_calls}: {provider} | "
            f"tokens: {total_tokens} ({token_detail}{base_detail}){ctx}"
        )
    
    def log_tool_call(self, tool_name: str, params: Dict[str, Any]):
        """Log a tool call being made."""
        self._tool_calls += 1
        
        # Summarize params (don't log full content)
        param_summary = {}
        for k, v in params.items():
            if isinstance(v, str) and len(v) > 100:
                param_summary[k] = f"<{len(v)} chars>"
            else:
                param_summary[k] = v
        
        self._write(
            f"TOOL_CALL #{self._tool_calls}: {tool_name} | "
            f"params: {json.dumps(param_summary, default=str)}"
        )
    
    def log_tool_result(self, tool_name: str, success: bool, 
                        summary: str, tool_id: Optional[str] = None):
        """Log the result of a tool execution."""
        status = "SUCCESS" if success else "FAILURE"
        id_str = f" id:{tool_id}" if tool_id else ""
        
        # Truncate summary if too long
        if len(summary) > 200:
            summary = summary[:200] + "..."
        
        self._write(f"TOOL_RESULT: {tool_name}{id_str} | {status} | {summary}")
        
        if not success:
            self._errors += 1
    
    def log_handoff(self, from_agent: str, to_agent: str, 
                    tag: str, message_id: Optional[str] = None):
        """Log a relay handoff between agents."""
        self._handoffs += 1
        msg_str = f" | msg:{message_id}" if message_id else ""
        
        self._write("─" * 40)
        self._write(
            f"HANDOFF #{self._handoffs}: {from_agent} → {to_agent} | "
            f"tag: {tag}{msg_str}"
        )
        self._write("─" * 40)
    
    def log_sse_event(self, event_type: str, data_size: int = 0):
        """Log an SSE event being sent (batch multiple of same type)."""
        self._sse_events += 1
        
        # Only log significant events, not every text_delta
        significant_events = [
            'start', 'done', 'error', 'handoff', 'tool_start', 
            'tool_complete', 'agent_change', 'hot_swap'
        ]
        
        if event_type in significant_events:
            self._write(f"SSE: {event_type} | size: {data_size} bytes")
    
    def log_stream_summary(self, text_deltas: int, thought_deltas: int,
                           tool_deltas: int, total_chars: int):
        """Log a summary of stream events (call at end of stream)."""
        self._write(
            f"STREAM_SUMMARY: text_deltas:{text_deltas} "
            f"thought_deltas:{thought_deltas} tool_deltas:{tool_deltas} | "
            f"total_chars: {total_chars}"
        )
    
    def log_error(self, error_type: str, message: str, 
                  fatal: bool = False):
        """Log an error."""
        self._errors += 1
        severity = "FATAL" if fatal else "ERROR"
        
        self._write(f"{severity}: [{error_type}] {message}")
    
    def log_warning(self, message: str):
        """Log a warning."""
        self._write(f"WARNING: {message}")
    
    def log_info(self, message: str):
        """Log general info."""
        self._write(f"INFO: {message}")
    
    def log_response_complete(self, char_count: int, 
                              has_handoff: bool = False,
                              handoff_tag: Optional[str] = None):
        """Log completion of an agent response."""
        handoff_str = f" | handoff: {handoff_tag}" if has_handoff else ""
        self._write(f"RESPONSE_COMPLETE: {char_count} chars{handoff_str}")
    
    def end_session(self, result_type: str = "COMPLETE"):
        """End the current debug session with a summary."""
        if not self._current_log_path:
            return
        
        self._write("=" * 60)
        self._write(f"SESSION END: {result_type}")
        self._write(f"SUMMARY:")
        self._write(f"  API Calls: {self._api_calls}")
        self._write(f"  Tool Calls: {self._tool_calls}")
        self._write(f"  SSE Events: {self._sse_events}")
        self._write(f"  Handoffs: {self._handoffs}")
        self._write(f"  Errors: {self._errors}")
        self._write(f"TIME: {datetime.now().isoformat()}")
        self._write("=" * 60)
        
        self._current_session_id = None
        self._current_log_path = None
    
    def get_current_log_path(self) -> Optional[str]:
        """Get the path to the current session log."""
        return self._current_log_path


# Global singleton instance
_logger_instance: Optional[DebugLogger] = None


def get_debug_logger(relay_dir: Optional[str] = None) -> DebugLogger:
    """Get or create the global debug logger instance."""
    global _logger_instance
    
    if _logger_instance is None:
        if relay_dir is None:
            # Try to find relay_dir from common paths
            for path in ['relay', '../relay', 'relay_dir']:
                if os.path.exists(path):
                    relay_dir = path
                    break
            if relay_dir is None:
                relay_dir = 'relay'  # Default
        
        _logger_instance = DebugLogger(relay_dir)
    
    return _logger_instance
