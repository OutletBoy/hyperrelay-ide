"""
Tool Executor for HyperRelay Agentic Core
==========================================
The "Hands" - Safe execution environment with transaction safety.
Wraps every tool action in a checkpoint for undo/redo capability.

Author: HyperRelay Architect
Phase: 3 (The Hands - Surgical Tools & Safety)
"""

import asyncio
import json
import os
import re
import subprocess
import subprocess
import sys
import ast
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Set
from uuid import UUID, uuid4
from enum import Enum

from server.core import ToolCall, ToolResult
from server.session_memory import SessionMemory, get_session_memory
from server.checkpoint_engine import CheckpointManager, get_checkpoint_manager
from server.patch_engine import PatchEngine
from server.engine.diagnostics import LinterLoop, LintResult
from server.engine.diff_engine import compute_file_diff, compute_create_diff, is_binary_file, serialize_diff
from server.engine.staging import StagingArea, StagedFileChange, ChangeStatus, _normalize_filepath
from server.engine.tool_boundary_persistence import persist_staging_snapshot


class ToolType(str, Enum):
    """Categories of tools for permission handling."""
    READ = "read"           # Safe: read_file, search
    WRITE = "write"         # Needs checkpoint: write_file, patch_file
    EXECUTE = "execute"     # High risk: run_terminal, shell
    DELETE = "delete"       # High risk: delete_file
    CONTROL = "control"     # PHASE 9.5.1: Meta-control tools (todo_write, task_boundary)


class ToolExecutor:
    """
    Safe execution environment for all tool operations.
    
    Features:
    - Transaction safety: Creates checkpoint before every write/delete/execute
    - Real-time streaming: stdout/stderr streamed via callback
    - Path whitelisting: Optional strict mode for approved paths only
    - SessionMemory integration: All operations logged
    
    Usage:
        executor = ToolExecutor(project_root="/path/to/project")
        result = await executor.execute(tool_call)
    """
    
    # Tool classification for safety checks
    TOOL_TYPES: Dict[str, ToolType] = {
        "read_file": ToolType.READ,
        "read_dir": ToolType.READ,
        "list_directory": ToolType.READ,
        "search": ToolType.READ,
        "codebase_search": ToolType.READ,
        "write_file": ToolType.WRITE,
        "create_file": ToolType.WRITE,
        "patch_file": ToolType.WRITE,
        "append_file": ToolType.WRITE,
        "run_terminal": ToolType.EXECUTE,
        "shell": ToolType.EXECUTE,
        "exec": ToolType.EXECUTE,
        "delete_file": ToolType.DELETE,
        "delete": ToolType.DELETE,
        # PHASE 9.5.1: Meta-control tools
        "todo_write": ToolType.CONTROL,
        # PHASE 9.5.3: Memory tools
        "remember": ToolType.CONTROL,
        "recall": ToolType.CONTROL,
        "forget": ToolType.CONTROL,
        # PHASE 17: Governed persistent memory
        "memory_write": ToolType.CONTROL,
        # PHASE 19: Continuous Learning Store
        "learning_write": ToolType.CONTROL,
        # PHASE 9.5.2: Artifact tools
        "create_artifact": ToolType.CONTROL,
        "update_artifact": ToolType.CONTROL,
        "read_artifact": ToolType.CONTROL,
        "list_artifacts": ToolType.CONTROL,
        # PHASE 9.5.4: Task boundary tool
        "set_task_boundary": ToolType.CONTROL,
        # PHASE GHOST-1: Identity tool
        "update_identity": ToolType.CONTROL,
        # PHASE 20: Role CRUD tool
        "role_write": ToolType.CONTROL,
        # PHASE 45: LLM Self-Improvement Tools
        "skill_write": ToolType.CONTROL,
        "workflow_write": ToolType.CONTROL,
        "rules_write": ToolType.CONTROL,
        "soul_write": ToolType.CONTROL,
        # Turn 2: Creative Studio
        "generate_image": ToolType.WRITE,
        # T1.5: Checkpoint retrieval
        "read_checkpoint": ToolType.READ,
    }
    
    def __init__(
        self,
        project_root: str,
        chat_file: str = "default.json",
        checkpoint_manager: Optional[CheckpointManager] = None,
        session_memory: Optional[SessionMemory] = None,
        approved_paths: Optional[Set[str]] = None,
        strict_mode: bool = False,
        on_stdout: Optional[Callable[[str], None]] = None,
        on_stderr: Optional[Callable[[str], None]] = None,
        auto_checkpoint: bool = True,
        staging_area: Optional[StagingArea] = None,
    ):
        """
        Initialize the tool executor.
        
        Args:
            project_root: Root directory for file operations
            chat_file: Chat filename for per-chat isolation (e.g., "project_alpha.json")
            checkpoint_manager: CheckpointManager instance (creates one if None)
            session_memory: SessionMemory instance (uses global if None)
            approved_paths: Set of approved paths for strict mode
            strict_mode: If True, only allow operations on approved_paths
            on_stdout: Callback for streaming stdout
            on_stderr: Callback for streaming stderr
            auto_checkpoint: If True, create checkpoints automatically
            staging_area: Phase 29 — StagingArea instance for staged file changes (None = staging disabled, write directly)
        """
        self.project_root = Path(project_root).resolve()
        self.chat_file = chat_file
        self.chat_id = self._get_chat_id(chat_file)
        self.checkpoint_manager = checkpoint_manager or CheckpointManager(str(self.project_root))
        self.session_memory = session_memory or get_session_memory()
        self.approved_paths = approved_paths or set()
        self.strict_mode = strict_mode
        self.on_stdout = on_stdout
        self.on_stderr = on_stderr
        self.auto_checkpoint = auto_checkpoint
        self.staging_area = staging_area
        
        # Phase F: Self-healing linter
        self._linter = LinterLoop(project_root=str(self.project_root))
        self._last_lint_result: Optional[LintResult] = None
        
        # Track current transaction
        self._current_transaction_id: Optional[str] = None
        self._transaction_files: List[str] = []
        
        # Phase Ghost-3: Working Memory (Frontal Cortex) - per-chat isolated
        try:
            from server.engine.working_memory import WorkingMemory
            self.working_memory = WorkingMemory(str(self.project_root), chat_file=self.chat_file)
        except Exception as e:
            print(f"⚠️ [Tools] Failed to init WorkingMemory: {e}")
            self.working_memory = None

    def _get_chat_id(self, chat_file: str) -> str:
        """
        Generate unique chat ID from filename for per-chat isolation.
        Uses same algorithm as CheckpointManager for consistency.
        
        Args:
            chat_file: Chat filename (e.g., "project_alpha.json")
            
        Returns:
            Sanitized chat ID with hash suffix (e.g., "project_alpha_a1b2c3d4")
        """
        import hashlib
        import re
        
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

    def _check_syntax(self, code: str) -> Optional[str]:
        """
        AST AIRLOCK: Validate Python syntax.
        Returns error string if invalid, None if valid.
        """
        try:
            ast.parse(code)
            return None
        except SyntaxError as e:
            return f"{e.msg} (line {e.lineno}, offset {e.offset}):\n{e.text}"
        except Exception as e:
            return str(e)
    
    def _resolve_path(self, file_path: str) -> Path:
        """Resolve a file path relative to project root."""
        # Fix for GPT-5.1/Gemini sometimes including @ prefix in tool calls
        if file_path and file_path.startswith('@'):
            file_path = file_path.lstrip('@')

        if os.path.isabs(file_path):
            return Path(file_path).resolve()
        return (self.project_root / file_path).resolve()
    
    def _is_path_allowed(self, file_path: str) -> bool:
        """Check if path is allowed in strict mode."""
        if not self.strict_mode:
            return True
        
        resolved = self._resolve_path(file_path)
        
        # Check if path is in approved list
        for approved in self.approved_paths:
            approved_resolved = self._resolve_path(approved)
            try:
                resolved.relative_to(approved_resolved)
                return True
            except ValueError:
                continue
        
        # Also allow paths within project root
        try:
            resolved.relative_to(self.project_root)
            return True
        except ValueError:
            return False
    
    def _get_tool_type(self, tool_name: str) -> ToolType:
        """Get the type of a tool for safety classification."""
        return self.TOOL_TYPES.get(tool_name, ToolType.READ)
    
    def _get_first_param(self, params: Dict[str, Any], *keys: str) -> Any:
        """
        Get the first non-None value from multiple possible parameter keys.
        
        PHASE 9.9.3: This replaces the buggy `params.get(a) or params.get(b)` pattern
        which incorrectly treats empty strings "" as falsy/missing.
        Empty string IS a valid value (e.g., replace="" means delete text).
        
        Args:
            params: The parameters dictionary
            *keys: Variable number of key names to check in order
            
        Returns:
            The first non-None value found, or None if all keys are missing
        """
        for key in keys:
            if key in params and params[key] is not None:
                return params[key]
        return None
    
    def _emit_stdout(self, data: str) -> None:
        """Emit stdout data to callback."""
        if self.on_stdout:
            self.on_stdout(data)
    
    def _emit_stderr(self, data: str) -> None:
        """Emit stderr data to callback."""
        if self.on_stderr:
            self.on_stderr(data)
    
    async def execute(self, tool_call: ToolCall, message_id: Optional[str] = None, session_id: str = "global") -> ToolResult:
        """
        Execute a tool call with transaction safety.
        
        Args:
            tool_call: The ToolCall to execute
            message_id: Optional message ID for checkpoint tracking
            session_id: Session ID for memory logging (default "global")
            
        Returns:
            ToolResult with success status, output, and artifacts
        """
        start_time = datetime.now()
        tool_name = tool_call.tool
        params = tool_call.params
        
        # Generate per-call unique ID for staging and checkpoints.
        # tool_call.id is the native LLM call ID (e.g. 'call_abc123') — unique
        # per tool call even when multiple calls share the same turn message_id.
        # Without this, staging 3 files in one turn would use the same key and
        # only the last file would survive (Accept All bug).
        msg_id = tool_call.id or message_id or str(uuid4())
        self._current_transaction_id = msg_id
        self._transaction_files = []
        
        try:
            # Route to appropriate handler
            if tool_name == "read_file":
                result = await self._handle_read_file(params)
            elif tool_name in ("read_dir", "list_directory"):
                result = await self._handle_read_dir(params)
            elif tool_name in ("write_file", "create_file"):
                result = await self._handle_write_file(params, msg_id, session_id)
            elif tool_name == "patch_file":
                result = await self._handle_patch_file(params, msg_id, session_id)
            elif tool_name == "append_file":
                result = await self._handle_append_file(params, msg_id, session_id)
            elif tool_name in ("run_terminal", "shell", "exec"):
                result = await self._handle_run_terminal(params, msg_id, session_id)
            elif tool_name in ("delete_file", "delete"):
                result = await self._handle_delete_file(params, msg_id)
            elif tool_name in ("search", "codebase_search"):
                result = await self._handle_search(params)
            # PHASE 9.5.1: Todo management tool
            elif tool_name == "todo_write":
                result = await self._handle_todo_write(params, session_id)
            # PHASE 9.5.3: Memory tools
            elif tool_name == "remember":
                result = await self._handle_remember(params, session_id)
            elif tool_name == "recall":
                result = await self._handle_recall(params, session_id)
            elif tool_name == "forget":
                result = await self._handle_forget(params, session_id)
            # PHASE 17: Governed persistent memory
            elif tool_name == "memory_write":
                result = await self._handle_memory_write(params, session_id)
            # PHASE 19: Continuous Learning Store
            elif tool_name == "learning_write":
                result = await self._handle_learning_write(params, session_id)
            # PHASE 20: Role CRUD
            elif tool_name == "role_write":
                result = await self._handle_role_write(params, session_id)
            # PHASE 45: LLM Self-Improvement Tools
            elif tool_name == "skill_write":
                result = await self._handle_skill_write(params, session_id)
            elif tool_name == "workflow_write":
                result = await self._handle_workflow_write(params, session_id)
            elif tool_name == "rules_write":
                result = await self._handle_rules_write(params, session_id)
            elif tool_name == "soul_write":
                result = await self._handle_soul_write(params, session_id)
            # PHASE 9.5.2: Artifact tools
            elif tool_name == "create_artifact":
                result = await self._handle_create_artifact(params, session_id, msg_id)
            elif tool_name == "update_artifact":
                result = await self._handle_update_artifact(params, session_id, msg_id)
            elif tool_name == "read_artifact":
                result = await self._handle_read_artifact(params, session_id)
            elif tool_name == "list_artifacts":
                result = await self._handle_list_artifacts(params, session_id)
            # PHASE 9.5.4: Task boundary tool
            elif tool_name == "set_task_boundary":
                result = await self._handle_set_task_boundary(params, session_id)
            # PHASE GHOST-1: Identity tool
            elif tool_name == "update_identity":
                result = await self._handle_update_identity(params)
            # Turn 2: Creative Studio
            elif tool_name == "generate_image":
                result = await self._handle_generate_image(params, session_id)
            # T1.5: Checkpoint retrieval
            elif tool_name == "read_checkpoint":
                result = await self._handle_read_checkpoint(params)
            else:
                # MCP Tool Bridge: route to MCP server if tool name matches
                mcp_result = None
                try:
                    from server.engine.mcp_bridge import resolve_mcp_tool, call_mcp_tool, format_mcp_result
                    if resolve_mcp_tool(tool_name):
                        # CRITICAL: call_mcp_tool() blocks on JSON-RPC I/O.
                        # Must run in executor to avoid freezing the async event loop.
                        raw = await asyncio.to_thread(call_mcp_tool, tool_name, params)
                        output_text = format_mcp_result(raw)
                        # MCP can signal errors via JSON-RPC "error" OR result-level "isError"
                        is_error = "error" in raw or raw.get("isError", False)
                        mcp_result = ToolResult(
                            success=not is_error,
                            output=output_text,
                            error=raw.get("error") if is_error else None,
                        )
                except Exception as mcp_err:
                    mcp_result = ToolResult(
                        success=False,
                        error=f"MCP tool execution error: {mcp_err}",
                    )

                if mcp_result is not None:
                    result = mcp_result
                else:
                    result = ToolResult(
                        success=False,
                        error=f"Unknown tool: {tool_name}"
                    )
            
            # Calculate duration
            duration_ms = int((datetime.now() - start_time).total_seconds() * 1000)
            
            # PHASE 9.5: DEBUG LOGGING
            try:
                from server.engine.debug_logger import get_debug_logger
                debug_logger = get_debug_logger(session_id)
                debug_logger.log_tool_execution(
                    tool_name=tool_name,
                    params=params,
                    result=result.model_dump(),
                    duration_ms=duration_ms,
                    error=result.error if not result.success else None
                )
            except Exception as log_err:
                print(f"⚠️ [ToolExecutor] Failed to log debug event: {log_err}")

            if self.staging_area and getattr(result, 'metadata', None) and result.metadata.get("staged"):
                persist_staging_snapshot(session_id, self.staging_area)
            
            result = result.model_copy(update={"duration_ms": duration_ms})
            
            return result
            
        except Exception as e:
            duration_ms = int((datetime.now() - start_time).total_seconds() * 1000)
            error_msg = f"Tool execution failed: {str(e)}"
            
            # PHASE 9.5: DEBUG LOGGING (Error case)
            try:
                from server.engine.debug_logger import get_debug_logger
                debug_logger = get_debug_logger(session_id)
                debug_logger.log_tool(
                    tool_name=tool_name,
                    params=params,
                    result={"success": False, "error": error_msg},
                    duration_ms=duration_ms,
                    error=error_msg
                )
            except Exception:
                pass

            return ToolResult(
                success=False,
                output="",
                error=error_msg,
                duration_ms=duration_ms
            )
        finally:
            self._current_transaction_id = None
            self._transaction_files = []
    
    async def _handle_read_file(self, params: Dict[str, Any]) -> ToolResult:
        """Handle read_file tool."""
        file_path = params.get("path") or params.get("file")
        if not file_path:
            return ToolResult(success=False, error="Missing 'path' parameter")
        
        resolved = self._resolve_path(file_path)
        
        # Phase 29: Ghost-state read — check staging area before disk
        staged_content = None
        if self.staging_area:
            staged_content = self.staging_area.get_effective_content(str(resolved))
            if staged_content is None:
                staged_content = self.staging_area.get_effective_content(file_path)
        
        if staged_content is not None:
            # Ghost state: return staged content instead of disk content
            print(f"📦 [Phase 29] Ghost read: {file_path} (from staging area)")
            try:
                start_line = params.get("start_line", params.get("offset"))
                end_line = params.get("end_line", params.get("limit"))
                
                if start_line is not None:
                    lines = staged_content.splitlines(keepends=True)
                    start = max(0, int(start_line) - 1)
                    end = int(end_line) if end_line else len(lines)
                    content = ''.join(lines[start:end])
                else:
                    content = staged_content
                
                return ToolResult(
                    success=True,
                    output=content,
                    artifacts=[str(resolved)]
                )
            except Exception as e:
                return ToolResult(success=False, error=f"Failed to read staged file: {e}")
        
        if not resolved.exists():
            return ToolResult(success=False, error=f"File not found: {file_path}")
        
        if not resolved.is_file():
            return ToolResult(success=False, error=f"Not a file: {file_path}")
        
        try:
            # Handle optional line range
            start_line = params.get("start_line", params.get("offset"))
            end_line = params.get("end_line", params.get("limit"))
            
            with open(resolved, 'r', encoding='utf-8-sig') as f:
                if start_line is not None:
                    lines = f.readlines()
                    start = max(0, int(start_line) - 1)  # 1-indexed
                    end = int(end_line) if end_line else len(lines)
                    content = ''.join(lines[start:end])
                else:
                    content = f.read()
            
            return ToolResult(
                success=True,
                output=content,
                artifacts=[str(resolved)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to read file: {e}")
    
    async def _handle_read_dir(self, params: Dict[str, Any]) -> ToolResult:
        """Handle read_dir tool."""
        dir_path = params.get("path") or params.get("directory") or "."
        resolved = self._resolve_path(dir_path)
        
        if not resolved.exists():
            return ToolResult(success=False, error=f"Directory not found: {dir_path}")
        
        if not resolved.is_dir():
            return ToolResult(success=False, error=f"Not a directory: {dir_path}")
        
        try:
            entries = []
            for item in sorted(resolved.iterdir()):
                prefix = "📁" if item.is_dir() else "📄"
                entries.append(f"{prefix} {item.name}")
            
            output = f"Contents of {dir_path}:\n" + "\n".join(entries)
            return ToolResult(success=True, output=output)
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to read directory: {e}")
    
    async def _handle_write_file(self, params: Dict[str, Any], message_id: str, session_id: str) -> ToolResult:
        """Handle write_file tool with checkpoint."""
        file_path = params.get("path") or params.get("file")
        content = params.get("content", "")
        
        if not file_path:
            return ToolResult(success=False, error="Missing 'path' parameter")
        
        if not self._is_path_allowed(file_path):
            return ToolResult(success=False, error=f"Path not allowed: {file_path}")
        
        resolved = self._resolve_path(file_path)
        
        # ════════════════════════════════════════════════════════════════
        # GHOST-9: BLOCK DIRECT WRITES TO .pinpals/
        # AI must use artifact tools (create_artifact, todo_write) for .pinpals files
        # This ensures per-chat isolation is enforced
        # ════════════════════════════════════════════════════════════════
        pinpals_dir = self.project_root / ".pinpals"
        try:
            resolved.relative_to(pinpals_dir)
            # Path is inside .pinpals - block it
            return ToolResult(
                success=False,
                error=(
                    f"⛔ BLOCKED: Cannot write directly to .pinpals/ directory.\n\n"
                    f"Use the appropriate tool instead:\n"
                    f"  • task.md → use 'todo_write' tool\n"
                    f"  • plan/walkthrough → use 'create_artifact' or 'update_artifact'\n"
                    f"  • Other files → contact system administrator\n\n"
                    f"This ensures proper per-chat isolation."
                )
            )
        except ValueError:
            pass  # Not in .pinpals, allow write
        
        # Phase 18 M0: Also block .hyperrelay/ (legacy config directory)
        hyperrelay_dir = self.project_root / ".hyperrelay"
        try:
            resolved.relative_to(hyperrelay_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot write directly to .hyperrelay/ directory. Internal config is managed automatically."
            )
        except ValueError:
            pass
        
        # ════════════════════════════════════════════════════════════════
        # AST SYNTAX AIRLOCK
        # Prevents writing broken Python code to disk.
        # ════════════════════════════════════════════════════════════════
        
        # AST Check
        if file_path.endswith('.py'):
            syntax_error = self._check_syntax(content)
            if syntax_error:
                print(f"⛔ [AST AIRLOCK] Blocked syntax error in {file_path}")
                return ToolResult(
                    success=False,
                    error=f"⛔ SYNTAX ERROR BLOCKED: Your code contains a syntax error and was NOT written to disk.\n\nTraceback:\n{syntax_error}\n\nPlease fix the syntax and try again."
                )

        # Phase 29: Ghost-state read for before-content (check staging area first, then disk)
        _p29_ghost_content = None
        if self.staging_area:
            _p29_ghost_content = self.staging_area.get_effective_content(str(resolved))
            if _p29_ghost_content is None:
                _p29_ghost_content = self.staging_area.get_effective_content(file_path)

        # Phase 22: Capture before-content for inline diff computation
        _p22_before_content = _p29_ghost_content  # Ghost state takes priority
        _p22_is_new_file = _p29_ghost_content is None and not resolved.exists()

        if _p22_before_content is None and resolved.exists():
            try:
                _p22_before_content = resolved.read_text(encoding='utf-8')
            except Exception as e:
                print(f"⚠️ [Phase 22] Could not read existing file for diff: {e}")
        
        # Phase 22: Compute inline diff for frontend rendering
        _p22_diff_meta = None
        try:
            if _p22_is_new_file:
                _p22_diff_meta = serialize_diff(compute_create_diff(file_path, content))
            elif _p22_before_content is not None:
                _p22_diff_meta = serialize_diff(compute_file_diff(file_path, _p22_before_content, content))
            if _p22_diff_meta:
                _p22_diff_meta['resolved_path'] = str(resolved)
                _p22_diff_meta['checkpoint_message_id'] = message_id
                print(f"📊 [Phase 22] Diff computed for {file_path}: +{_p22_diff_meta['stats']['additions']}/-{_p22_diff_meta['stats']['deletions']}")
        except Exception as _p22_err:
            print(f"⚠️ [Phase 22] Diff computation failed (non-fatal): {_p22_err}")

        # ════════════════════════════════════════════════════════════════
        # PHASE 29: STAGED WRITE PATH
        # When staging_area is present, stage the change instead of
        # writing to disk. Checkpoint, session_memory, working_memory,
        # and linter are deferred to accept time.
        # ════════════════════════════════════════════════════════════════
        if self.staging_area:
            try:
                # Use ghost-state-aware before-content so that conflict
                # detection works correctly when multiple edits target the
                # same file in one turn.  _p22_before_content is:
                #   • ghost state (latest pending staged content) when one exists
                #   • disk content when no staged change exists
                #   • None for brand-new files
                change = StagedFileChange(
                    filepath=file_path,
                    absolute_path=str(resolved),
                    original_content=_p22_before_content,
                    staged_content=content,
                    change_type="create" if _p22_is_new_file else "modify",
                    status=ChangeStatus.PENDING,
                    session_id=session_id,
                    tool_call_id=message_id,
                    tool_name="write_file",
                    diff_data=_p22_diff_meta,
                    stats=_p22_diff_meta.get('stats', {"additions": 0, "deletions": 0}) if _p22_diff_meta else {"additions": len(content.splitlines()), "deletions": 0},
                    created_at=datetime.now().isoformat(),
                )
                
                ok, msg = self.staging_area.stage(change)
                if not ok:
                    return ToolResult(success=False, error=msg)
                
                self._emit_stdout(f"📦 Staged {len(content)} bytes to {file_path} (pending review)")
                
                return ToolResult(
                    success=True,
                    output=f"Staged change to {file_path} ({len(content)} bytes, pending review)",
                    artifacts=[str(resolved)],
                    metadata={
                        "diff": _p22_diff_meta,
                        "staged": True,
                        "change_type": change.change_type,
                        "filepath": file_path,
                        "pending_count": self.staging_area.get_pending_count(),
                    } if _p22_diff_meta else {
                        "staged": True,
                        "change_type": change.change_type,
                        "filepath": file_path,
                        "pending_count": self.staging_area.get_pending_count(),
                    }
                )
            except Exception as e:
                return ToolResult(success=False, error=f"Failed to stage file change: {e}")
        
        # ════════════════════════════════════════════════════════════════
        # LEGACY PATH: Direct disk write (staging disabled)
        # ════════════════════════════════════════════════════════════════
        try:
            # Create checkpoint BEFORE writing
            if self.auto_checkpoint:
                self.checkpoint_manager.create_checkpoint(
                    message_id,
                    [(str(resolved), content)]
                )
            
            # Ensure parent directory exists
            resolved.parent.mkdir(parents=True, exist_ok=True)
            
            # Write the file
            with open(resolved, 'w', encoding='utf-8') as f:
                f.write(content)
            
            # Log to session memory
            self.session_memory.add_edit_event(
                filename=str(resolved),
                cwd=str(self.project_root),
                session_id=session_id
            )
            
            self._emit_stdout(f"✅ Wrote {len(content)} bytes to {file_path}")
            
            # GHOST-3: Update Working Memory (Frontal Cortex)
            if self.working_memory:
                try:
                    self.working_memory.track_edit(
                        path=str(resolved),
                        lines=f"{len(content.splitlines())} lines",
                        summary="Overwrote file content"
                    )
                except Exception as wm_err:
                    print(f"⚠️ [Tools] Failed to update working memory: {wm_err}")
            
            # Phase F: Run linter for self-healing feedback
            lint_output = ""
            try:
                lint_result = await self._linter.lint_file(str(resolved))
                self._last_lint_result = lint_result
                if lint_result.has_errors:
                    lint_output = f"\n\n⚠️ LINT ERRORS:\n{lint_result.get_error_context()}"
                    self._emit_stderr(f"⚠️ Lint errors detected in {file_path}")
            except Exception as lint_err:
                print(f"⚠️ [Tools] Linting failed: {lint_err}")

            return ToolResult(
                success=True,
                output=f"Successfully wrote {len(content)} bytes to {file_path}{lint_output}",
                artifacts=[str(resolved)],
                metadata={"diff": _p22_diff_meta} if _p22_diff_meta else None
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to write file: {e}")
    
    async def _handle_patch_file(self, params: Dict[str, Any], message_id: str, session_id: str) -> ToolResult:
        """Handle patch_file tool with checkpoint."""
        # PHASE 9.9.3: Use explicit None checks to allow empty strings
        # Empty string "" is VALID for 'replace' (used to delete text)
        # The old `or` chain treated "" as falsy, causing false "missing parameter" errors
        file_path = self._get_first_param(params, "path", "file")
        search_block = self._get_first_param(params, "search", "old_string", "find")
        replace_block = self._get_first_param(params, "replace", "new_string", "replacement")
        replace_all = params.get("replace_all", False)
        
        if not file_path:
            return ToolResult(success=False, error="Missing 'path' parameter")
        if search_block is None:
            return ToolResult(success=False, error="Missing 'search' parameter")
        if replace_block is None:
            return ToolResult(success=False, error="Missing 'replace' parameter")
        
        if not self._is_path_allowed(file_path):
            return ToolResult(success=False, error=f"Path not allowed: {file_path}")
        
        resolved = self._resolve_path(file_path)
        
        # GHOST-9: Block direct patches to .pinpals/
        pinpals_dir = self.project_root / ".pinpals"
        try:
            resolved.relative_to(pinpals_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot patch .pinpals/ files directly. Use artifact tools instead."
            )
        except ValueError:
            pass
        
        # Phase 18 M0: Also block .hyperrelay/ (legacy config directory)
        hyperrelay_dir = self.project_root / ".hyperrelay"
        try:
            resolved.relative_to(hyperrelay_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot patch .hyperrelay/ files directly. Internal config is managed automatically."
            )
        except ValueError:
            pass
        
        # Phase 29: Ghost-state read — check staging area before disk for base content
        _p29_ghost_content = None
        if self.staging_area:
            _p29_ghost_content = self.staging_area.get_effective_content(str(resolved))
            if _p29_ghost_content is None:
                _p29_ghost_content = self.staging_area.get_effective_content(file_path)
        
        if _p29_ghost_content is None and not resolved.exists():
            return ToolResult(success=False, error=f"File not found: {file_path}")
        
        try:
            # Read current content (ghost state priority, then disk)
            if _p29_ghost_content is not None:
                original_content = _p29_ghost_content
                print(f"📦 [Phase 29] Ghost read for patch base: {file_path}")
            else:
                with open(resolved, 'r', encoding='utf-8-sig') as f:
                    original_content = f.read()
            
            # Apply patch
            new_content, replacements = PatchEngine.apply_patch(
                original_content,
                search_block,
                replace_block,
                replace_all=replace_all
            )
            
            if replacements == 0:
                return ToolResult(
                    success=False,
                    error="Search block not found in file"
                )
            
            # Generate Micro-Diff for feedback (Phase 9.9)
            diff = PatchEngine.generate_micro_diff(original_content, new_content)
            
            # Phase 22: Compute inline diff for frontend rendering
            _p22_diff_meta = None
            try:
                _p22_diff_meta = serialize_diff(compute_file_diff(file_path, original_content, new_content))
                if _p22_diff_meta:
                    _p22_diff_meta['resolved_path'] = str(resolved)
                    _p22_diff_meta['checkpoint_message_id'] = message_id
                    print(f"📊 [Phase 22] Diff computed for {file_path}: +{_p22_diff_meta['stats']['additions']}/-{_p22_diff_meta['stats']['deletions']}")
            except Exception as _p22_err:
                print(f"⚠️ [Phase 22] Diff computation failed (non-fatal): {_p22_err}")

            # ════════════════════════════════════════════════════════════════
            # PHASE 29: STAGED PATCH PATH
            # When staging_area is present, stage the change instead of
            # writing to disk. Checkpoint, session_memory, working_memory,
            # and linter are deferred to accept time.
            # ════════════════════════════════════════════════════════════════
            if self.staging_area:
                try:
                    # Use the ghost-state-aware `original_content` (set at
                    # lines 796-801) so that conflict detection works when
                    # multiple patches target the same file in one turn.
                    # For patch 1: original_content = disk content
                    # For patch 2+: original_content = ghost state (previous
                    #   patch's staged_content) — matches disk after earlier
                    #   patches are accepted in order.
                    change = StagedFileChange(
                        filepath=file_path,
                        absolute_path=str(resolved),
                        original_content=original_content,
                        staged_content=new_content,
                        change_type="modify",
                        status=ChangeStatus.PENDING,
                        session_id=session_id,
                        tool_call_id=message_id,
                        tool_name="patch_file",
                        diff_data=_p22_diff_meta,
                        stats=_p22_diff_meta.get('stats', {"additions": 0, "deletions": 0}) if _p22_diff_meta else {"additions": 0, "deletions": 0},
                        created_at=datetime.now().isoformat(),
                    )
                    
                    ok, msg = self.staging_area.stage(change)
                    if not ok:
                        return ToolResult(success=False, error=msg)
                    
                    output_msg = f"Staged patch to {file_path} with {replacements} replacement(s) (pending review)"
                    output_msg += f"\n\nChange Summary:\n{diff}"
                    self._emit_stdout(f"📦 Staged patch to {file_path} ({replacements} replacement(s), pending review)")
                    
                    return ToolResult(
                        success=True,
                        output=output_msg,
                        artifacts=[str(resolved)],
                        metadata={
                            "diff": _p22_diff_meta,
                            "staged": True,
                            "change_type": "modify",
                            "filepath": file_path,
                            "pending_count": self.staging_area.get_pending_count(),
                        } if _p22_diff_meta else {
                            "staged": True,
                            "change_type": "modify",
                            "filepath": file_path,
                            "pending_count": self.staging_area.get_pending_count(),
                        }
                    )
                except Exception as e:
                    return ToolResult(success=False, error=f"Failed to stage patch: {e}")

            # ════════════════════════════════════════════════════════════════
            # LEGACY PATH: Direct disk write (staging disabled)
            # ════════════════════════════════════════════════════════════════
            # Create checkpoint BEFORE writing
            if self.auto_checkpoint:
                self.checkpoint_manager.create_checkpoint(
                    message_id,
                    [(str(resolved), new_content)]
                )
            
            # Write patched content
            with open(resolved, 'w', encoding='utf-8') as f:
                f.write(new_content)
            
            # Log to session memory
            self.session_memory.add_edit_event(
                filename=str(resolved),
                cwd=str(self.project_root),
                session_id=session_id
            )
            
            self._emit_stdout(f"✅ Patched {file_path} ({replacements} replacement(s))")

            # GHOST-3: Update Working Memory (Frontal Cortex)
            if self.working_memory:
                try:
                    self.working_memory.track_edit(
                        path=str(resolved),
                        lines=f"Modified {replacements} blocks",
                        summary="Applied patch"
                    )
                except Exception as wm_err:
                    print(f"⚠️ [Tools] Failed to update working memory: {wm_err}")
            
            # Phase F: Run linter for self-healing feedback
            lint_output = ""
            try:
                lint_result = await self._linter.lint_file(str(resolved))
                self._last_lint_result = lint_result
                if lint_result.has_errors:
                    lint_output = f"\n\n⚠️ LINT ERRORS:\n{lint_result.get_error_context()}"
                    self._emit_stderr(f"⚠️ Lint errors detected in {file_path}")
            except Exception as lint_err:
                print(f"⚠️ [Tools] Linting failed: {lint_err}")
            
            # Phase 9.9: Append Micro-Diff to output
            output_msg = f"Successfully patched {file_path} with {replacements} replacement(s){lint_output}"
            output_msg += f"\n\nChange Summary:\n{diff}"

            return ToolResult(
                success=True,
                output=output_msg,
                artifacts=[str(resolved)],
                metadata={"diff": _p22_diff_meta} if _p22_diff_meta else None
            )
        except ValueError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to patch file: {e}")
    
    async def _handle_append_file(self, params: Dict[str, Any], message_id: str, session_id: str) -> ToolResult:
        """Handle append_file tool with checkpoint."""
        file_path = params.get("path") or params.get("file")
        content = params.get("content", "")
        
        if not file_path:
            return ToolResult(success=False, error="Missing 'path' parameter")
        
        if not self._is_path_allowed(file_path):
            return ToolResult(success=False, error=f"Path not allowed: {file_path}")
        
        resolved = self._resolve_path(file_path)
        
        # GHOST-9: Block direct appends to .pinpals/
        pinpals_dir = self.project_root / ".pinpals"
        try:
            resolved.relative_to(pinpals_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot append to .pinpals/ files directly. Use artifact tools instead."
            )
        except ValueError:
            pass
        
        # Phase 18 M0: Also block .hyperrelay/ (legacy config directory)
        hyperrelay_dir = self.project_root / ".hyperrelay"
        try:
            resolved.relative_to(hyperrelay_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot append to .hyperrelay/ files directly. Internal config is managed automatically."
            )
        except ValueError:
            pass
        
        try:
            # Read existing content for checkpoint
            existing = ""
            if resolved.exists():
                with open(resolved, 'r', encoding='utf-8-sig') as f:
                    existing = f.read()
            
            new_content = existing + content
            
            # Create checkpoint BEFORE writing
            if self.auto_checkpoint:
                self.checkpoint_manager.create_checkpoint(
                    message_id,
                    [(str(resolved), new_content)]
                )
            
            # Append to file
            with open(resolved, 'a', encoding='utf-8') as f:
                f.write(content)
            
            # Log to session memory
            self.session_memory.add_edit_event(
                filename=str(resolved),
                cwd=str(self.project_root),
                session_id=session_id
            )
            
            return ToolResult(
                success=True,
                output=f"Appended {len(content)} bytes to {file_path}",
                artifacts=[str(resolved)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to append to file: {e}")
    
    # ═══════════════════════════════════════════════════════════════
    # GHOST-8: Terminal Firewall Patterns
    # Block navigational commands for Gemini 3 - force tool usage
    # ═══════════════════════════════════════════════════════════════
    TERMINAL_FIREWALL_PATTERNS = [
        (r'^(ls|dir)\b', "Use 'list_directory' tool instead."),
        (r'^grep\b', "Use 'search' tool instead."),
        (r'^find\b', "Use 'search' tool instead."),
        (r'^cat\b', "Use 'read_file' tool instead."),
        (r'\.hyperrelay|\.pinpals', "Internal config files are managed automatically. Use the appropriate tool."),
    ]
    
    async def _handle_run_terminal(self, params: Dict[str, Any], message_id: str, session_id: str) -> ToolResult:
        """
        Handle run_terminal tool with real-time streaming.
        
        Spawns subprocess and streams stdout/stderr in real-time.
        
        GHOST-8: Includes Terminal Firewall for Gemini 3 Pro.
        """
        command = params.get("command") or params.get("cmd")
        cwd = params.get("cwd") or str(self.project_root)
        timeout = params.get("timeout", 300)  # 5 min default
        
        if not command:
            return ToolResult(success=False, error="Missing 'command' parameter")
        
        # ═══════════════════════════════════════════════════════════════
        # GHOST-8: TERMINAL FIREWALL (Gemini 3 Pro Only)
        # Block navigational commands - force proper tool usage
        # ═══════════════════════════════════════════════════════════════
        import re
        model_name = getattr(self, 'model', '') or ''
        if "gemini-3" in model_name.lower():
            for pattern, suggestion in self.TERMINAL_FIREWALL_PATTERNS:
                if re.search(pattern, command, re.IGNORECASE):
                    self._emit_stderr(f"⛔ [Ghost-8] Terminal Firewall blocked: {command[:50]}")
                    return ToolResult(
                        success=False,
                        error=f"⛔ SYSTEM BLOCK: Terminal navigation is forbidden for this agent. {suggestion} Trust your tool outputs."
                    )
        
        # Resolve working directory
        work_dir = self._resolve_path(cwd) if cwd else self.project_root
        
        try:
            self._emit_stdout(f"🚀 Running: {command}\n")
            
            # Create subprocess with pipes for streaming
            process = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(work_dir),
                shell=True
            )
            
            stdout_chunks = []
            stderr_chunks = []
            
            async def read_stream(stream, chunks, emit_func):
                """Read from stream and emit in real-time."""
                while True:
                    line = await stream.readline()
                    if not line:
                        break
                    decoded = line.decode('utf-8', errors='replace')
                    chunks.append(decoded)
                    emit_func(decoded)
            
            # Read stdout and stderr concurrently with timeout
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        read_stream(process.stdout, stdout_chunks, self._emit_stdout),
                        read_stream(process.stderr, stderr_chunks, self._emit_stderr)
                    ),
                    timeout=timeout
                )
            except asyncio.TimeoutError:
                process.kill()
                return ToolResult(
                    success=False,
                    output=''.join(stdout_chunks),
                    error=f"Command timed out after {timeout}s"
                )
            
            await process.wait()
            
            stdout_output = ''.join(stdout_chunks)
            stderr_output = ''.join(stderr_chunks)
            combined_output = stdout_output
            if stderr_output:
                combined_output += f"\n[stderr]:\n{stderr_output}"
            
            exit_code = process.returncode
            success = exit_code == 0
            
            # Log to session memory
            self.session_memory.add_terminal_event(
                cmd=command,
                output=combined_output[:1000],  # Truncate for memory
                exit_code=exit_code,
                cwd=str(work_dir),
                session_id=session_id
            )
            
            self._emit_stdout(f"\n{'✅' if success else '❌'} Exit code: {exit_code}\n")
            
            return ToolResult(
                success=success,
                output=combined_output,
                error=stderr_output if not success else None,
                artifacts=[]
            )
            
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to run command: {e}")
    
    async def _handle_delete_file(self, params: Dict[str, Any], message_id: str) -> ToolResult:
        """Handle delete_file tool with checkpoint."""
        file_path = params.get("path") or params.get("file")
        
        if not file_path:
            return ToolResult(success=False, error="Missing 'path' parameter")
        
        if not self._is_path_allowed(file_path):
            return ToolResult(success=False, error=f"Path not allowed: {file_path}")
        
        resolved = self._resolve_path(file_path)
        
        # GHOST-9: Block direct deletes from .pinpals/
        pinpals_dir = self.project_root / ".pinpals"
        try:
            resolved.relative_to(pinpals_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot delete .pinpals/ files directly. Use artifact tools instead."
            )
        except ValueError:
            pass
        
        # Phase 18 M0: Also block .hyperrelay/ (legacy config directory)
        hyperrelay_dir = self.project_root / ".hyperrelay"
        try:
            resolved.relative_to(hyperrelay_dir)
            return ToolResult(
                success=False,
                error="⛔ BLOCKED: Cannot delete .hyperrelay/ files directly. Internal config is managed automatically."
            )
        except ValueError:
            pass
        
        if not resolved.exists():
            return ToolResult(success=False, error=f"File not found: {file_path}")
        
        try:
            # Read content for checkpoint
            with open(resolved, 'r', encoding='utf-8-sig') as f:
                content = f.read()
            
            # Create checkpoint BEFORE deleting (save current content)
            if self.auto_checkpoint:
                self.checkpoint_manager.create_checkpoint(
                    message_id,
                    [(str(resolved), content)]
                )
            
            # Delete the file
            resolved.unlink()
            
            self._emit_stdout(f"🗑️ Deleted: {file_path}")
            
            return ToolResult(
                success=True,
                output=f"Successfully deleted {file_path}",
                artifacts=[str(resolved)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to delete file: {e}")
    
    async def _handle_search(self, params: Dict[str, Any]) -> ToolResult:
        """
        Handle search/codebase_search tool.
        
        Supports:
        - Text search (smart case)
        - Regex search
        - File filtering
        - RAG-based semantic search (if rag_engine available)
        - Fallback to grep-like text search
        - Web search placeholder
        """
        query = params.get("query") or params.get("q")
        search_type = params.get("type", "codebase")  # codebase, semantic, or web
        use_rag = params.get("semantic", search_type == "semantic")
        
        if not query:
            return ToolResult(success=False, error="Missing 'query' parameter")
        
        if search_type == "web":
            # Placeholder for web search
            return ToolResult(
                success=True,
                output=f"[Web search placeholder] Query: {query}\nIntegrate Tavily/Google API here.",
                artifacts=[]
            )
        
        # Try RAG-based semantic search first
        if use_rag:
            try:
                from rag_engine import get_rag_engine
                rag = get_rag_engine(str(self.project_root))
                context = rag.get_context_string(query)
                if context:
                    return ToolResult(
                        success=True,
                        output=f"=== Semantic Search Results for '{query}' ===\n{context}",
                        artifacts=[]
                    )
            except Exception:
                pass  # Fall back to grep search
        
        # Fallback: grep-like text search
        try:
            results = []
            for root, dirs, files in os.walk(self.project_root):
                # Skip excluded directories
                dirs[:] = [d for d in dirs if d not in {
                    '.git', '__pycache__', 'node_modules', '.venv', 'venv', '.hyperrelay', '.pinpals'
                }]
                
                for file in files:
                    file_path = Path(root) / file
                    try:
                        with open(file_path, 'r', encoding='utf-8-sig') as f:
                            content = f.read()
                        
                        if query.lower() in content.lower():
                            # Find matching lines
                            for i, line in enumerate(content.split('\n'), 1):
                                if query.lower() in line.lower():
                                    rel_path = file_path.relative_to(self.project_root)
                                    results.append(f"{rel_path}:{i}: {line.strip()[:100]}")
                                    
                                    if len(results) >= 50:  # Limit results
                                        break
                    except (UnicodeDecodeError, PermissionError):
                        continue
                
                if len(results) >= 50:
                    break
            
            if results:
                output = f"Found {len(results)} matches for '{query}':\n" + "\n".join(results[:50])
            else:
                output = f"No matches found for '{query}'"
            
            return ToolResult(
                success=True,
                output=output,
                artifacts=[]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Search failed: {e}")

    async def _handle_generate_image(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Handle generate_image tool via Creative Studio (XAi).
        """
        import sys
        print(f"🎨 [Creative Studio] ENTERED _handle_generate_image", flush=True)
        sys.stdout.flush()

        prompt = params.get("prompt")
        save_path = params.get("path")
        aspect_ratio = params.get("aspect_ratio") or params.get("aspect") or "1:1"

        if not prompt or not save_path:
            return ToolResult(success=False, error="Missing prompt or path.")

        def _guess_relay_dir() -> Optional[Path]:
            candidates = [
                self.project_root / "relay",
                self.project_root.parent / "relay",
                Path(os.getcwd()) / "relay",
            ]
            for c in candidates:
                try:
                    if (c / "roster.json").exists():
                        return c
                except Exception:
                    continue
            return None

        def _get_agent_for_session() -> Optional[Dict[str, Any]]:
            from server.agent_manager import get_agent_manager
            relay_dir = _guess_relay_dir()
            if relay_dir is not None:
                try:
                    manager = get_agent_manager(str(relay_dir))
                except Exception:
                    manager = get_agent_manager(str(self.project_root / "relay"))
            else:
                manager = get_agent_manager(str(self.project_root / "relay"))

            agent_id = None
            if session_id and session_id != "global":
                try:
                    from uuid import UUID
                    from server.core.session_manager import get_session_manager
                    sm = get_session_manager(str(relay_dir) if relay_dir is not None else str(self.project_root / "relay"))
                    sess = sm.get_session(UUID(session_id))
                    if sess and isinstance(sess.metadata, dict):
                        agent_id = sess.metadata.get('agent_id')
                except Exception:
                    agent_id = None

            if agent_id:
                try:
                    return manager.get_agent(agent_id)
                except Exception:
                    pass

            try:
                return manager.get_active_agent()
            except Exception:
                return None

        def _extract_api_key(provider: str) -> Optional[str]:
            from server.agent_manager import get_agent_manager
            relay_dir = _guess_relay_dir()
            if relay_dir is not None:
                try:
                    manager = get_agent_manager(str(relay_dir))
                except Exception:
                    manager = get_agent_manager(str(self.project_root / "relay"))
            else:
                manager = get_agent_manager(str(self.project_root / "relay"))

            try:
                agents_list = manager.list_agents(redact_keys=False)
            except Exception:
                agents_list = []

            provider_lower = (provider or "").lower()
            for agent in agents_list:
                if not isinstance(agent, dict):
                    continue
                a_provider = (agent.get('provider') or "").lower()
                a_model = (agent.get('model') or "").lower()
                a_key = agent.get('api_key')

                if not a_key:
                    continue

                if provider_lower == 'xai' and (a_provider == 'xai' or 'grok' in a_model):
                    return a_key
                if provider_lower == 'openai' and a_provider == 'openai':
                    return a_key
                if provider_lower == 'google' and a_provider == 'google':
                    return a_key

            env_map = {
                'xai': 'XAI_API_KEY',
                'openai': 'OPENAI_API_KEY',
                'google': 'GOOGLE_API_KEY',
            }
            env_key = env_map.get(provider_lower)
            return os.environ.get(env_key) if env_key else None

        def _aspect_to_openai_size(ar: str) -> Optional[str]:
            ar = (ar or "").strip()
            if ar == "16:9":
                return "1792x1024"
            if ar == "9:16":
                return "1024x1792"
            if ar == "1:1":
                return "1024x1024"
            return None

        def _generate_with_xai(api_key: str) -> ToolResult:
            import urllib.request
            import urllib.error
            import json
            import base64
            import time

            url = "https://api.x.ai/v1/images/generations"
            data = {
                "model": "grok-2-image",
                "prompt": prompt,
                "n": 1,
                "response_format": "b64_json"
            }
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "HyperRelay/1.0"
            }

            max_retries = 3
            last_error = None

            for attempt in range(max_retries):
                try:
                    req = urllib.request.Request(url, data=json.dumps(data).encode('utf-8'), headers=headers)
                    with urllib.request.urlopen(req, timeout=60) as response:
                        resp_data = json.load(response)

                    b64_data = resp_data['data'][0]['b64_json']

                    resolved = self._resolve_path(save_path)
                    resolved.parent.mkdir(parents=True, exist_ok=True)
                    with open(resolved, "wb") as f:
                        f.write(base64.b64decode(b64_data))

                    self._emit_stdout(f"✅ Image saved to {save_path}")
                    artifact_path = str(save_path).replace('\\', '/')
                    return ToolResult(
                        success=True,
                        output=f"Image generated successfully and saved to {save_path}",
                        artifacts=[artifact_path]
                    )

                except urllib.error.HTTPError as e:
                    last_error = e
                    if e.code in [404, 500, 502, 503, 504] and attempt < max_retries - 1:
                        wait_time = (attempt + 1) * 2
                        print(f"⚠️ [Creative Studio] API error {e.code}, retrying in {wait_time}s (attempt {attempt + 1}/{max_retries})")
                        time.sleep(wait_time)
                        continue
                    return ToolResult(success=False, error=f"Image generation failed: HTTP Error {e.code}: {e.reason}")
                except Exception as e:
                    last_error = e
                    if attempt < max_retries - 1:
                        wait_time = (attempt + 1) * 2
                        print(f"⚠️ [Creative Studio] Error: {e}, retrying in {wait_time}s (attempt {attempt + 1}/{max_retries})")
                        time.sleep(wait_time)
                        continue
                    return ToolResult(success=False, error=f"Image generation failed: {e}")

            return ToolResult(success=False, error=f"Image generation failed after {max_retries} attempts: {last_error}")

        def _generate_with_openai(api_key: str) -> ToolResult:
            import urllib.request
            import urllib.error
            import json
            import base64

            url = "https://api.openai.com/v1/images/generations"
            data = {
                "model": "gpt-image-1",
                "prompt": prompt,
            }

            # Prefer b64 for simple artifact handling, but some OpenAI-compatible endpoints
            # reject response_format. We'll retry without it if needed.
            data["response_format"] = "b64_json"

            size = _aspect_to_openai_size(aspect_ratio)
            if size:
                data["size"] = size

            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "HyperRelay/1.0"
            }

            def _do_request(payload: Dict[str, Any]) -> Dict[str, Any]:
                req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
                with urllib.request.urlopen(req, timeout=120) as response:
                    return json.load(response)

            def _truncate_body(body: str, limit: int = 4000) -> str:
                if not body:
                    return ""
                if len(body) <= limit:
                    return body
                return body[:limit] + "... [truncated]"

            def _read_http_error_body(err: Exception) -> str:
                try:
                    raw = getattr(err, 'read', None)
                    if not callable(raw):
                        return ""
                    return (raw() or b'').decode('utf-8', errors='replace')
                except Exception:
                    return ""

            resp_data = None
            last_http: Optional[urllib.error.HTTPError] = None
            last_body = ""

            payload_variants = [dict(data)]

            # Some models reject certain sizes; allow retry without size.
            if "size" in data:
                data_no_size = dict(data)
                data_no_size.pop("size", None)
                payload_variants.append(data_no_size)

            # Some endpoints reject response_format.
            if "response_format" in data:
                data_no_rf = dict(data)
                data_no_rf.pop("response_format", None)
                payload_variants.append(data_no_rf)
                if "size" in data:
                    data_no_both = dict(data_no_rf)
                    data_no_both.pop("size", None)
                    payload_variants.append(data_no_both)

            for payload in payload_variants:
                try:
                    resp_data = _do_request(payload)
                    break
                except urllib.error.HTTPError as e:
                    last_http = e
                    last_body = _truncate_body(_read_http_error_body(e))
                    continue

            if resp_data is None:
                if last_http is not None:
                    return ToolResult(success=False, error=f"Image generation failed: HTTP Error {last_http.code}: {last_http.reason} | Body: {last_body}")
                return ToolResult(success=False, error="Image generation failed: unknown error")

            try:
                item0 = (resp_data.get('data') or [])[0]
            except Exception:
                item0 = None

            if not isinstance(item0, dict):
                return ToolResult(success=False, error="Image generation failed: malformed response")

            b64_data = item0.get('b64_json')
            image_url = item0.get('url')

            resolved = self._resolve_path(save_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)

            try:
                if isinstance(b64_data, str) and b64_data:
                    with open(resolved, "wb") as f:
                        f.write(base64.b64decode(b64_data))
                elif isinstance(image_url, str) and image_url:
                    with urllib.request.urlopen(image_url, timeout=120) as response:
                        img_bytes = response.read()
                    with open(resolved, "wb") as f:
                        f.write(img_bytes)
                else:
                    return ToolResult(success=False, error="Image generation failed: malformed response")
            except Exception as e:
                return ToolResult(success=False, error=f"Image generation failed: failed to save image ({e})")

            self._emit_stdout(f"✅ Image saved to {save_path}")
            artifact_path = str(save_path).replace('\\', '/')
            return ToolResult(
                success=True,
                output=f"Image generated successfully and saved to {save_path}",
                artifacts=[artifact_path]
            )

        def _generate_with_google(api_key: str) -> ToolResult:
            try:
                from server.image_engine import ImageGenerator
                params = agent.get('parameters') if isinstance(agent, dict) else None
                google_image_model = None
                if isinstance(params, dict):
                    google_image_model = params.get('google_image_model')

                if google_image_model not in (ImageGenerator.MODEL_FAST, ImageGenerator.MODEL_PRO):
                    google_image_model = None

                gen = ImageGenerator(api_key=api_key, project_root=str(self.project_root), model=google_image_model)
                result = gen.generate_and_save(prompt=prompt, relative_path=save_path, aspect_ratio=aspect_ratio)
                if result.get("status") != "success":
                    return ToolResult(success=False, error=result.get("error") or "Image generation failed")

                resolved = self._resolve_path(save_path)
                self._emit_stdout(f"✅ Image saved to {save_path}")
                artifact_path = str(save_path).replace('\\', '/')
                return ToolResult(
                    success=True,
                    output=f"Image generated successfully and saved to {save_path}",
                    artifacts=[artifact_path]
                )
            except Exception as e:
                return ToolResult(success=False, error=f"Image generation failed: {e}")

        agent = _get_agent_for_session() or {}
        provider = (agent.get('provider') or "").lower()

        provider_order = []
        if provider:
            provider_order.append(provider)
        for p in ['openai', 'xai', 'google']:
            if p not in provider_order:
                provider_order.append(p)

        last_err = None
        for p in provider_order:
            try:
                api_key = _extract_api_key(p)
                if not api_key:
                    continue

                if p == 'xai':
                    return _generate_with_xai(api_key)
                if p == 'openai':
                    return _generate_with_openai(api_key)
                if p == 'google':
                    return _generate_with_google(api_key)

            except Exception as e:
                last_err = e
                continue

        return ToolResult(success=False, error=f"Image generation unavailable - no API key found (last_error={last_err})")

    # ════════════════════════════════════════════════════════════════
    # T1.5: CHECKPOINT RETRIEVAL TOOL
    # Read-only access to archived conversation checkpoints created
    # by the context compaction system. Allows the AI to "time travel"
    # back to earlier turns when pruned details are needed.
    # ════════════════════════════════════════════════════════════════
    async def _handle_read_checkpoint(self, params: Dict[str, Any]) -> ToolResult:
        """Handle read_checkpoint tool — delegates to checkpoint_manager.read_checkpoint()."""
        checkpoint_id = params.get("checkpoint_id")
        if not checkpoint_id:
            return ToolResult(success=False, error="Missing required parameter: checkpoint_id")

        try:
            from server.engine.checkpoint_manager import read_checkpoint
            result = read_checkpoint(
                workspace_path=str(self.project_root),
                checkpoint_id=checkpoint_id
            )

            if not result.get("success"):
                return ToolResult(
                    success=False,
                    error=result.get("error", "Checkpoint not found")
                )

            checkpoint_data = result.get("checkpoint", {})

            # Build a concise but complete output the LLM can consume
            lines = []
            lines.append(f"=== Checkpoint: {checkpoint_id} ===")

            if checkpoint_data.get("timestamp"):
                lines.append(f"Timestamp: {checkpoint_data['timestamp']}")
            if checkpoint_data.get("message_count") is not None:
                lines.append(f"Messages archived: {checkpoint_data['message_count']}")
            if checkpoint_data.get("checkpoint_number") is not None:
                lines.append(f"Checkpoint number: {checkpoint_data['checkpoint_number']}")

            # Manifest (summary of the archived conversation)
            manifest = checkpoint_data.get("manifest") or checkpoint_data.get("current_manifest")
            if manifest:
                lines.append(f"\n--- Manifest (Summary) ---\n{manifest}")

            # Goal at checkpoint time
            goal = checkpoint_data.get("goal")
            if goal:
                lines.append(f"\n--- Goal ---\n{goal}")

            # Extracted facts
            facts = checkpoint_data.get("facts", [])
            if facts:
                lines.append(f"\n--- Facts ({len(facts)}) ---")
                for i, fact in enumerate(facts, 1):
                    lines.append(f"  {i}. {fact}")

            # Raw messages (truncated if very large to avoid blowing context)
            raw_messages = checkpoint_data.get("raw_messages", [])
            if raw_messages:
                lines.append(f"\n--- Raw Messages ({len(raw_messages)} archived) ---")
                # Show up to 20 messages to avoid excessive token usage
                display_limit = 20
                for msg in raw_messages[:display_limit]:
                    role = msg.get("role", "?")
                    content = msg.get("content", "")
                    if isinstance(content, list):
                        # Multipart content — extract text parts only
                        text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                        content = "\n".join(text_parts)
                    # Truncate very long messages
                    if len(content) > 500:
                        content = content[:500] + "... [truncated]"
                    lines.append(f"  [{role}]: {content}")
                if len(raw_messages) > display_limit:
                    lines.append(f"  ... and {len(raw_messages) - display_limit} more messages (use read_file on the checkpoint JSON for full content)")

            output_text = "\n".join(lines)
            return ToolResult(success=True, output=output_text)

        except ImportError:
            return ToolResult(success=False, error="Checkpoint manager module not available")
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to read checkpoint: {e}")

    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.1: TODO WRITE TOOL
    # Creates/updates structured task checklists for multi-step work.
    # Storage: .pinpals/task.md in project root
    # ════════════════════════════════════════════════════════════════
    async def _handle_todo_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Handle todo_write tool - creates/updates task checklist.
        
        Params:
            todos: List of todo items (strings)
            status: Dict mapping index to status ('pending'|'in_progress'|'complete')
            append: If True, append to existing todos instead of replacing
            title: Optional title for the task (default: "Current Task")
            artifact_type: 'task', 'plan', or 'walkthrough' (default: 'task')
            artifact_name: Optional custom filename (e.g., 'task-auth.md')
            parent: Optional parent artifact path for nesting
            is_primary: Mark as primary artifact of this type (default: True for first)
        """
        todos = params.get("todos", [])
        status_raw = params.get("status", {})
        # Parse status - can be dict or JSON string (OpenAI strict mode sends as string)
        if isinstance(status_raw, str):
            try:
                status_map = json.loads(status_raw) if status_raw else {}
            except:
                status_map = {}
        else:
            status_map = status_raw or {}
        append_mode = params.get("append", False)
        title = params.get("title", "Current Task")
        artifact_type = params.get("artifact_type", "task")
        artifact_name = params.get("artifact_name", "")
        parent = params.get("parent", "")
        is_primary = params.get("is_primary", None)  # None = auto-detect
        
        if not todos and not append_mode:
            return ToolResult(success=False, error="Missing 'todos' parameter")
        
        # GHOST-9: Per-chat isolated directory
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        chat_dir.mkdir(parents=True, exist_ok=True)
        
        # PHASE 35.9: First try to find existing artifact by title (prevents duplicate task-1.md)
        existing_path = self._find_artifact_path_by_title(artifact_type, title)
        if existing_path:
            task_file = existing_path
            filename = existing_path.name
        elif artifact_name:
            # Use provided name
            filename = artifact_name if artifact_name.endswith('.md') else f"{artifact_name}.md"
            task_file = chat_dir / filename
        else:
            # Auto-generate name using ArtifactManager
            try:
                from server.engine.artifacts import get_artifact_manager
                mgr = get_artifact_manager(str(self.project_root), self.chat_id)
                filename = mgr.suggest_artifact_name(artifact_type, title)
            except Exception:
                filename = f"{artifact_type}-{datetime.now().strftime('%H%M%S')}.md"
            task_file = chat_dir / filename
        
        # Determine if this is primary (first of its type = primary)
        if is_primary is None:
            try:
                from server.engine.artifacts import get_artifact_manager
                mgr = get_artifact_manager(str(self.project_root), self.chat_id)
                existing = mgr.scan_artifacts(force=True)
                existing_of_type = [a for a in existing if a.type == artifact_type]
                is_primary = len(existing_of_type) == 0
            except Exception:
                is_primary = False
        
        # Read existing content if appending
        existing_todos = []
        if append_mode and task_file.exists():
            try:
                content = task_file.read_text(encoding='utf-8')
                # Parse existing todos from markdown
                for line in content.split('\n'):
                    line = line.strip()
                    if line.startswith('- ['):
                        existing_todos.append(line)
            except Exception:
                pass
        
        # Build todo list
        all_todos = existing_todos if append_mode else []
        for i, todo in enumerate(todos):
            # Get status from map (index can be int or str)
            status = status_map.get(str(i), status_map.get(i, "pending"))
            if status == "complete":
                checkbox = "[x]"
            elif status == "in_progress":
                checkbox = "[/]"  # Custom notation for in-progress
            else:
                checkbox = "[ ]"
            all_todos.append(f"- {checkbox} {todo}")
        
        # PHASE 35: Generate markdown content with metadata markers
        primary_marker = "<!-- PRIMARY -->" if is_primary else ""
        parent_marker = f"<!-- PARENT: {parent} -->" if parent else ""
        type_label = artifact_type.capitalize()
        
        content = f"""# {title}
{primary_marker}
{parent_marker}

> Auto-generated {type_label} Artifact (Phase 35)

## Checklist

{chr(10).join(all_todos)}

---
*Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*
"""
        
        try:
            task_file.write_text(content, encoding='utf-8')
            
            # PHASE 35.3: Emit artifact card for in-chat display
            relative_path = f".pinpals/{self.chat_id}/{filename}"
            self._emit_stdout(f"📋 Updated {type_label.lower()} artifact: {len(all_todos)} items")
            self._emit_stdout(f"<tool code=\"artifact\">{relative_path}</tool>")
            
            return ToolResult(
                success=True,
                output=f"{type_label} artifact '{filename}' updated with {len(all_todos)} items:\n" + "\n".join(all_todos),
                artifacts=[str(task_file)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to write task file: {e}")
    
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.3: MEMORY TOOLS
    # UNIFIED SOUL INTERFACE (Wrappers for SoulLoader)
    # ════════════════════════════════════════════════════════════════
    # (Legacy .pinpals/memory.json methods removed in Phase GHOST-7)

    
    async def _handle_remember(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        # Store a value in the AI's permanent identity (Soul).
        # Redirects to SoulLoader to store as a 'Fact'.
        # Format: "key: value"
        key = params.get("key")
        value = params.get("value")
        
        if not key or value is None:
            return ToolResult(success=False, error="Missing 'key' or 'value' parameter")
            
        from server.engine.soul import SoulLoader
        loader = SoulLoader(str(self.project_root))
        
        # Store as a structured fact string
        fact_str = f"{key}: {value}"
        changed = loader.update("facts", fact_str)
        
        if changed:
            self._emit_stdout(f"🧠 [Soul] Remembered: {key}")
            return ToolResult(success=True, output=f"Stored in Soul: '{key}' = '{value}'")
        else:
            return ToolResult(success=True, output=f"Memory already exists in Soul: {key}")
    
    async def _handle_recall_kv(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """Retrieve value by key from Soul facts (Legacy 'key: value' pattern)."""
        key = params.get("key")
        
        from server.engine.soul import SoulLoader
        loader = SoulLoader(str(self.project_root))
        data = loader.load()
        facts = data.get("facts", [])
        
        if not key:
            # List all facts (replacing legacy dump)
            if not facts:
                return ToolResult(success=True, output="Soul is empty.")
            
            lines = ["📋 Soul Facts:"]
            for f in facts:
                lines.append(f"  • {f}")
            return ToolResult(success=True, output="\n".join(lines))
        
        # Search for "key: ..." prefix
        prefix = f"{key}: "
        found_values = []
        for f in facts:
            if f.startswith(prefix):
                found_values.append(f[len(prefix):])

        if not found_values:
            return ToolResult(success=True, output=f"No memory found in Soul for '{key}'")
        
        # Return first match or list if multiple (unlikely with this tool but possible)
        return ToolResult(success=True, output=f"{key} = {found_values[0]}")
    
    async def _handle_forget(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """Remove a key from Soul facts."""
        key = params.get("key")
        if not key:
            return ToolResult(success=False, error="Missing 'key' parameter")
            
        from server.engine.soul import SoulLoader
        loader = SoulLoader(str(self.project_root))
        data = loader.load()
        facts = data.get("facts", [])
        
        # Filter out the specific key
        prefix = f"{key}: "
        new_facts = [f for f in facts if not f.startswith(prefix)]
        
        if len(new_facts) == len(facts):
             return ToolResult(success=True, output=f"No memory found for '{key}'")
             
        data["facts"] = new_facts
        loader.save(data)
        
        self._emit_stdout(f"🗑️ [Soul] Forgot: {key}")
        return ToolResult(success=True, output=f"Removed '{key}' from Soul")
    
    # ════════════════════════════════════════════════════════════════
    # PHASE 17: GOVERNED PERSISTENT MEMORY
    # AI-proposed memories with user approval + audit log + rollback
    # Storage: .pinpals/memories.json + .pinpals/memory_audit.log.jsonl
    # ════════════════════════════════════════════════════════════════
    
    async def _handle_memory_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 17: Governed persistent memory mutation.
        
        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Applies the mutation, writes audit log, and saves atomically.
        """
        try:
            from server.engine.persistent_memory import (
                load_or_init_memories, apply_memory_mutation,
                save_memories, append_audit_entry, resolve_audit_path,
                validate_mutation, rotate_audit_log,
            )
            
            action = params.get("action", "create")
            category = params.get("category", "user_preference")
            text = params.get("text", "")
            memory_id = params.get("memory_id")
            
            project_root = str(self.project_root)
            relay_dir = os.path.join(os.getcwd(), "relay")
            
            # 1. Load current memories
            memories, storage_path, _ = load_or_init_memories(project_root, relay_dir)
            
            # 2. Validate mutation
            is_valid, error = validate_mutation(memories, action, params)
            if not is_valid:
                return ToolResult(success=False, error=f"Memory validation failed: {error}")
            
            # 3. Apply mutation (pure function, no I/O)
            updated, audit_entry, success, error = apply_memory_mutation(
                memories=memories,
                action=action,
                params=params,
                actor="ai",
                session_id=session_id,
                project_id=None,
                reason="User approved AI proposal",
            )
            
            if not success:
                return ToolResult(success=False, error=error)
            
            # 4. Persist: audit first (source of truth), then data
            audit_path = resolve_audit_path(project_root)
            append_audit_entry(audit_entry, audit_path)
            save_memories(updated, storage_path)
            
            # 5. Rotate audit log if needed
            rotate_audit_log(audit_path)
            
            # 6. Emit feedback
            action_verb = {"create": "Created", "update": "Updated", "delete": "Deleted"}
            preview = text[:80] + "..." if len(text) > 80 else text
            self._emit_stdout(f"🧠 Memory {action_verb.get(action, action)}: [{category}] {preview}")
            
            return ToolResult(
                success=True,
                output=f"Memory {action}d successfully. [{category}] {text[:100]}",
                artifacts=[storage_path]
            )
            
        except Exception as e:
            return ToolResult(success=False, error=f"Memory write failed: {e}")
    
    # ════════════════════════════════════════════════════════════════
    # PHASE 19: CONTINUOUS LEARNING STORE
    # Curated reference knowledge base with approval-gated AI proposals.
    # Storage: .pinpals/learning.json + .pinpals/learning_audit.log.jsonl
    # ════════════════════════════════════════════════════════════════

    async def _handle_learning_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 19: Continuous Learning Store mutation.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Applies the mutation, writes audit log, and saves atomically.
        """
        try:
            from server.engine.learning_store import (
                load_or_init_learning, apply_learning_mutation,
                save_learning, append_audit_entry,
                resolve_learning_audit_path, rotate_audit_log,
            )

            action = params.get("action", "create")
            title = params.get("title", "")
            text = params.get("text", "")
            tags = params.get("tags") or []
            item_id = params.get("item_id")
            reason = params.get("reason", "User approved AI proposal")

            project_root = str(self.project_root)
            relay_dir = os.path.join(os.getcwd(), "relay")

            # 1. Load current learning store
            learning, storage_path, _ = load_or_init_learning(project_root, relay_dir)

            # 2. Build params for the mutation
            mutation_params = {}
            if action == "create":
                mutation_params["item"] = {
                    "title": title,
                    "text": text,
                    "tags": tags if isinstance(tags, list) else [],
                }
            elif action == "update":
                mutation_params["id"] = item_id
                patch = {}
                if title:
                    patch["title"] = title
                if text:
                    patch["text"] = text
                if tags is not None:
                    patch["tags"] = tags if isinstance(tags, list) else []
                mutation_params["patch"] = patch
            elif action == "delete":
                mutation_params["id"] = item_id

            # 3. Apply mutation (pure function, no I/O)
            updated, audit_entry, success, error = apply_learning_mutation(
                learning=learning,
                action=action,
                params=mutation_params,
                actor="ai",
                session_id=session_id,
                reason=reason,
            )

            if not success:
                return ToolResult(success=False, error=f"Learning validation failed: {error}")

            # 4. Persist: audit first (source of truth), then data
            audit_path = resolve_learning_audit_path(project_root)
            append_audit_entry(audit_entry, audit_path)
            save_learning(updated, storage_path)

            # 5. Rotate audit log if needed
            rotate_audit_log(audit_path)

            # 6. Emit feedback
            action_verb = {"create": "Created", "update": "Updated", "delete": "Deleted"}
            preview = title[:60] if title else (text[:60] if text else item_id or "")
            self._emit_stdout(f"📚 Learning {action_verb.get(action, action)}: {preview}")

            return ToolResult(
                success=True,
                output=f"Learning item {action}d successfully. {title or item_id}",
                artifacts=[storage_path]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Learning write failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # PHASE 20: ROLE EDITOR (AI-PROPOSED ROLE CRUD)
    # AI can propose role creation, editing, and deletion via approval.
    # Storage: relay/roles.json + relay/role_audit.log.jsonl
    # ════════════════════════════════════════════════════════════════

    async def _handle_role_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 20: AI-proposed role mutation.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Delegates to AgentManager for validation, persistence, and auditing.
        """
        try:
            from server.agent_manager import AgentManager, LOCKED_ROLES, ROLE_ID_PATTERN

            action = params.get("action", "create")
            role_id = params.get("role_id", "")
            name = params.get("name") or ""
            description = params.get("description") or ""
            system_instruction = params.get("system_instruction") or ""
            icon = params.get("icon") or "fa-robot"
            color = params.get("color") or "text-gray-400"
            reason = params.get("reason", "AI proposed role change")

            if not role_id:
                return ToolResult(success=False, error="role_id is required")
            if not ROLE_ID_PATTERN.match(role_id):
                return ToolResult(success=False, error=f"Invalid role_id '{role_id}'. Must be lowercase alphanumeric with hyphens/underscores, 1-64 chars.")
            if role_id in LOCKED_ROLES:
                return ToolResult(success=False, error=f"Role '{role_id}' is locked and cannot be modified by AI")

            # Get the singleton AgentManager (already initialized with correct RELAY_DIR)
            from server.agent_manager import get_agent_manager
            agent_manager = get_agent_manager()

            role_data = {
                "name": name,
                "description": description,
                "system_instruction": system_instruction,
                "icon": icon,
                "color": color,
                "_actor": "ai",
                "_reason": reason,
            }

            if action == "create":
                if not name:
                    return ToolResult(success=False, error="name is required for role creation")
                success, msg = agent_manager.add_role(role_id, role_data)
            elif action == "update":
                # Build patch with only non-empty fields
                patch = {"_actor": "ai", "_reason": reason}
                if name:
                    patch["name"] = name
                if description:
                    patch["description"] = description
                if system_instruction:
                    patch["system_instruction"] = system_instruction
                if icon and icon != "fa-robot":
                    patch["icon"] = icon
                if color and color != "text-gray-400":
                    patch["color"] = color
                success, msg = agent_manager.update_role(role_id, patch)
            elif action == "delete":
                success, msg = agent_manager.delete_role(role_id, actor="ai", reason=reason)
            else:
                return ToolResult(success=False, error=f"Unknown action: {action}")

            if not success:
                return ToolResult(success=False, error=msg)

            action_verb = {"create": "Created", "update": "Updated", "delete": "Deleted"}
            self._emit_stdout(f"🎭 Role {action_verb.get(action, action)}: {name or role_id}")

            return ToolResult(
                success=True,
                output=f"Role {action}d successfully. {name or role_id}",
                artifacts=[os.path.join(agent_manager.relay_dir, "roles.json")]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Role write failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # PHASE 45: LLM SELF-IMPROVEMENT TOOLS
    # AI-proposed mutations to skills, workflows, rules, and soul.
    # All run AFTER user approval (ALWAYS_APPROVAL_TOOLS).
    # Storage: customizations.json (skills, workflows, rules) + soul.json (soul)
    # ════════════════════════════════════════════════════════════════

    async def _handle_skill_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 45 M1: AI-proposed skill CRUD.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Creates/updates/deletes skills in the customizations.json skills section.
        AI-created skills have source: "ai" for traceability (Invariant C).
        """
        try:
            from server.engine.customizations import (
                load_or_init_customizations, save_customizations,
                MAX_SKILL_INSTRUCTIONS_LENGTH, MAX_ITEMS_PER_SECTION,
            )
            from copy import deepcopy
            from datetime import datetime, timezone
            import uuid

            action = params.get("action", "create")
            skill_id = params.get("skill_id")
            name = params.get("name") or ""
            description = params.get("description") or ""
            instructions = params.get("instructions") or ""
            tags = params.get("tags") or []
            required_tools = params.get("required_tools") or []
            version = params.get("version") or "1.0"
            author = params.get("author") or "ai"
            reason = params.get("reason", "AI proposed skill change")

            project_root = str(self.project_root)
            relay_dir = os.path.join(os.getcwd(), "relay")

            # 1. Load customizations
            customizations, storage_path, _ = load_or_init_customizations(project_root, relay_dir)
            skills_section = customizations.get("skills", {"enabled": True, "items": []})
            items = skills_section.get("items", [])

            if action == "create":
                # Validate required fields
                if not name or not name.strip():
                    return ToolResult(success=False, error="name is required for skill creation")
                if len(name) > 200:
                    return ToolResult(success=False, error=f"name exceeds 200 chars ({len(name)})")
                if not instructions or not instructions.strip():
                    return ToolResult(success=False, error="instructions is required for skill creation")
                if len(instructions) > MAX_SKILL_INSTRUCTIONS_LENGTH:
                    return ToolResult(success=False, error=f"instructions exceeds {MAX_SKILL_INSTRUCTIONS_LENGTH} chars ({len(instructions)})")
                if description and len(description) > 500:
                    return ToolResult(success=False, error=f"description exceeds 500 chars ({len(description)})")
                if len(items) >= MAX_ITEMS_PER_SECTION:
                    return ToolResult(success=False, error=f"Maximum skills reached ({len(items)}/{MAX_ITEMS_PER_SECTION})")
                if tags and len(tags) > 10:
                    return ToolResult(success=False, error="Maximum 10 tags allowed")

                # Check duplicate name
                existing_names = {s.get("name", "").lower().strip() for s in items}
                if name.lower().strip() in existing_names:
                    return ToolResult(success=False, error=f"A skill with name '{name}' already exists")

                # Generate ID and create skill
                new_id = f"skill_{uuid.uuid4().hex[:8]}"
                new_skill = {
                    "id": new_id,
                    "name": name.strip(),
                    "description": description.strip() if description else "",
                    "instructions": instructions.strip(),
                    "tags": [t.strip().lower() for t in tags if isinstance(t, str) and t.strip()][:10],
                    "required_tools": [t.strip() for t in required_tools if isinstance(t, str) and t.strip()][:20],
                    "version": version.strip() if version else "1.0",
                    "author": author.strip() if author else "ai",
                    "source": "ai",
                    "enabled": True,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "created_by": "ai",
                }
                items.append(new_skill)
                skill_id = new_id

            elif action == "update":
                if not skill_id:
                    return ToolResult(success=False, error="skill_id is required for update")
                idx = next((i for i, s in enumerate(items) if s.get("id") == skill_id), None)
                if idx is None:
                    return ToolResult(success=False, error=f"Skill '{skill_id}' not found")
                if name and name.strip():
                    if len(name) > 200:
                        return ToolResult(success=False, error=f"name exceeds 200 chars ({len(name)})")
                    items[idx]["name"] = name.strip()
                if description is not None and description.strip():
                    if len(description) > 500:
                        return ToolResult(success=False, error=f"description exceeds 500 chars ({len(description)})")
                    items[idx]["description"] = description.strip()
                if instructions and instructions.strip():
                    if len(instructions) > MAX_SKILL_INSTRUCTIONS_LENGTH:
                        return ToolResult(success=False, error=f"instructions exceeds {MAX_SKILL_INSTRUCTIONS_LENGTH} chars ({len(instructions)})")
                    items[idx]["instructions"] = instructions.strip()
                if tags is not None:
                    items[idx]["tags"] = [t.strip().lower() for t in tags if isinstance(t, str) and t.strip()][:10]
                if required_tools is not None:
                    items[idx]["required_tools"] = [t.strip() for t in required_tools if isinstance(t, str) and t.strip()][:20]
                if version and version.strip():
                    items[idx]["version"] = version.strip()
                if author and author.strip():
                    items[idx]["author"] = author.strip()
                items[idx]["updated_at"] = datetime.now(timezone.utc).isoformat()

            elif action == "delete":
                if not skill_id:
                    return ToolResult(success=False, error="skill_id is required for delete")
                idx = next((i for i, s in enumerate(items) if s.get("id") == skill_id), None)
                if idx is None:
                    return ToolResult(success=False, error=f"Skill '{skill_id}' not found")
                removed = items.pop(idx)
                name = removed.get("name", skill_id)

            else:
                return ToolResult(success=False, error=f"Unknown action: {action}")

            # Save
            skills_section["items"] = items
            customizations["skills"] = skills_section
            customizations["version"] = customizations.get("version", 1) + 1
            customizations["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_customizations(customizations, storage_path)

            action_verb = {"create": "Created", "update": "Updated", "delete": "Deleted"}
            self._emit_stdout(f"🛠️ Skill {action_verb.get(action, action)}: {name or skill_id}")

            return ToolResult(
                success=True,
                output=f"Skill {action}d successfully. [{skill_id}] {name}",
                artifacts=[storage_path]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Skill write failed: {e}")

    async def _handle_workflow_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 45 M2: AI-proposed workflow CRUD.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Creates/updates/deletes workflows in the customizations.json workflows section.
        """
        try:
            from server.engine.customizations import (
                load_or_init_customizations, save_customizations,
                MAX_ITEM_TEXT_LENGTH, MAX_ITEMS_PER_SECTION,
            )
            from datetime import datetime, timezone
            import uuid

            action = params.get("action", "create")
            item_id = params.get("item_id")
            text = params.get("text") or ""
            reason = params.get("reason", "AI proposed workflow change")

            project_root = str(self.project_root)
            relay_dir = os.path.join(os.getcwd(), "relay")

            # 1. Load customizations
            customizations, storage_path, _ = load_or_init_customizations(project_root, relay_dir)
            workflows_section = customizations.get("workflows", {"enabled": True, "items": []})
            items = workflows_section.get("items", [])

            if action == "create":
                if not text or not text.strip():
                    return ToolResult(success=False, error="text is required for workflow creation")
                if len(text) > MAX_ITEM_TEXT_LENGTH:
                    return ToolResult(success=False, error=f"text exceeds {MAX_ITEM_TEXT_LENGTH} chars ({len(text)})")
                if len(items) >= MAX_ITEMS_PER_SECTION:
                    return ToolResult(success=False, error=f"Maximum workflows reached ({len(items)}/{MAX_ITEMS_PER_SECTION})")

                new_id = f"wf_{uuid.uuid4().hex[:8]}"
                new_item = {
                    "id": new_id,
                    "text": text.strip(),
                    "source": "ai",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                items.append(new_item)
                item_id = new_id

            elif action == "update":
                if not item_id:
                    return ToolResult(success=False, error="item_id is required for update")
                idx = next((i for i, w in enumerate(items) if w.get("id") == item_id), None)
                if idx is None:
                    return ToolResult(success=False, error=f"Workflow '{item_id}' not found")
                if text and text.strip():
                    if len(text) > MAX_ITEM_TEXT_LENGTH:
                        return ToolResult(success=False, error=f"text exceeds {MAX_ITEM_TEXT_LENGTH} chars ({len(text)})")
                    items[idx]["text"] = text.strip()
                items[idx]["updated_at"] = datetime.now(timezone.utc).isoformat()

            elif action == "delete":
                if not item_id:
                    return ToolResult(success=False, error="item_id is required for delete")
                idx = next((i for i, w in enumerate(items) if w.get("id") == item_id), None)
                if idx is None:
                    return ToolResult(success=False, error=f"Workflow '{item_id}' not found")
                items.pop(idx)

            else:
                return ToolResult(success=False, error=f"Unknown action: {action}")

            # Save
            workflows_section["items"] = items
            customizations["workflows"] = workflows_section
            customizations["version"] = customizations.get("version", 1) + 1
            customizations["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_customizations(customizations, storage_path)

            action_verb = {"create": "Created", "update": "Updated", "delete": "Deleted"}
            preview = text[:80] + "..." if len(text) > 80 else text
            self._emit_stdout(f"📋 Workflow {action_verb.get(action, action)}: {preview or item_id}")

            return ToolResult(
                success=True,
                output=f"Workflow {action}d successfully. {item_id}",
                artifacts=[storage_path]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Workflow write failed: {e}")

    async def _handle_rules_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 45 M3: AI-proposed rules modification.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Appends to or replaces the project's custom rules in customizations.json.
        Rules are the highest-priority injection — handle with care.
        """
        try:
            from server.engine.customizations import (
                load_or_init_customizations, save_customizations,
                MAX_RULES_TEXT_LENGTH,
            )
            from datetime import datetime, timezone

            action = params.get("action", "append")
            text = params.get("text", "")
            reason = params.get("reason", "AI proposed rules change")

            if not text or not text.strip():
                return ToolResult(success=False, error="text is required")

            project_root = str(self.project_root)
            relay_dir = os.path.join(os.getcwd(), "relay")

            # 1. Load customizations
            customizations, storage_path, _ = load_or_init_customizations(project_root, relay_dir)
            rules_section = customizations.get("rules", {"enabled": True, "text": ""})
            current_text = rules_section.get("text", "")

            if action == "append":
                # Append with newline separator
                separator = "\n\n" if current_text.strip() else ""
                new_text = current_text + separator + text.strip()
                if len(new_text) > MAX_RULES_TEXT_LENGTH:
                    return ToolResult(
                        success=False,
                        error=f"Combined rules text would exceed {MAX_RULES_TEXT_LENGTH} chars ({len(new_text)}). "
                              f"Current: {len(current_text)}, adding: {len(text.strip())}"
                    )
                rules_section["text"] = new_text

            elif action == "replace":
                if len(text.strip()) > MAX_RULES_TEXT_LENGTH:
                    return ToolResult(success=False, error=f"Replacement text exceeds {MAX_RULES_TEXT_LENGTH} chars ({len(text.strip())})")
                rules_section["text"] = text.strip()

            else:
                return ToolResult(success=False, error=f"Unknown action: {action}. Must be 'append' or 'replace'.")

            # Track modification source
            rules_section["last_modified_by"] = "ai"
            rules_section["last_modified_at"] = datetime.now(timezone.utc).isoformat()

            # Save
            customizations["rules"] = rules_section
            customizations["version"] = customizations.get("version", 1) + 1
            customizations["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_customizations(customizations, storage_path)

            preview = text[:200] + "..." if len(text) > 200 else text
            action_label = "Appended to" if action == "append" else "Replaced"
            self._emit_stdout(f"📜 Rules {action_label}: {preview}")

            return ToolResult(
                success=True,
                output=f"Rules {action}d successfully. {len(text.strip())} chars {action}ed.",
                artifacts=[storage_path]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Rules write failed: {e}")

    async def _handle_soul_write(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """
        Phase 45 M4: AI-proposed soul/personality updates.

        This handler only runs AFTER user approval (tool is in ALWAYS_APPROVAL_TOOLS).
        Modifies the soul.json personality configuration via SoulLoader.
        Invariant K: Cannot delete or empty the soul — only append/refine.
        """
        try:
            from server.engine.soul import SoulLoader
            from server.engine.soul_audit import create_soul_audit_entry, append_soul_audit_entry
            from datetime import datetime, timezone

            action = params.get("action", "append")
            section = params.get("section") or ""
            text = params.get("text", "")
            reason = params.get("reason", "AI proposed soul update")

            if not text or not text.strip():
                return ToolResult(success=False, error="text is required")
            if len(text.strip()) > 10_000:
                return ToolResult(success=False, error=f"text exceeds 10,000 chars ({len(text.strip())})")

            # Load soul
            soul_loader = SoulLoader(str(self.project_root))
            soul = soul_loader.load()
            before_snapshot = json.dumps(soul, indent=2) if soul else "{}"

            if action == "append":
                # Append to facts list (the general-purpose soul content)
                if "facts" not in soul:
                    soul["facts"] = []
                if not isinstance(soul["facts"], list):
                    soul["facts"] = []

                # Check total soul size (Invariant D: bounded growth)
                current_soul_text = json.dumps(soul, ensure_ascii=False)
                if len(current_soul_text) + len(text.strip()) > 30_000:
                    return ToolResult(
                        success=False,
                        error=f"Soul would exceed 30,000 chars. Current: {len(current_soul_text)}, adding: {len(text.strip())}"
                    )

                # Add as a new fact with AI attribution
                soul["facts"].append(f"[AI] {text.strip()}")

            elif action == "replace_section":
                if not section or not section.strip():
                    return ToolResult(success=False, error="section is required for replace_section action")

                section_key = section.strip().lower()

                # Safety: cannot replace core structural keys
                protected_keys = {"version", "project"}
                if section_key in protected_keys:
                    return ToolResult(success=False, error=f"Cannot replace protected section '{section_key}'")

                # Verify section exists (or is a recognized soul key)
                recognized_keys = {"facts", "do_not_repeat", "preferences", "communication_style", "values", "personality"}
                if section_key not in soul and section_key not in recognized_keys:
                    return ToolResult(
                        success=False,
                        error=f"Section '{section_key}' not found in soul. Available: {sorted(k for k in soul.keys() if k not in protected_keys)}"
                    )

                # Invariant K: Cannot empty a section — replacement must have content
                if not text.strip():
                    return ToolResult(success=False, error="Cannot replace section with empty content (soul integrity)")

                # Check total soul size
                current_soul_text = json.dumps(soul, ensure_ascii=False)
                old_section_text = json.dumps(soul.get(section_key, ""), ensure_ascii=False)
                new_size = len(current_soul_text) - len(old_section_text) + len(text.strip())
                if new_size > 30_000:
                    return ToolResult(
                        success=False,
                        error=f"Soul would exceed 30,000 chars after replacement. Projected: {new_size}"
                    )

                # Replace the section
                # If it was a list (like facts), replace with a list containing the new text
                if isinstance(soul.get(section_key), list):
                    soul[section_key] = [f"[AI] {line.strip()}" for line in text.strip().split("\n") if line.strip()]
                elif isinstance(soul.get(section_key), dict):
                    # For dict sections like preferences, store as a special key
                    soul[section_key] = {"_ai_content": text.strip(), "_modified_by": "ai"}
                else:
                    # String or new section
                    soul[section_key] = text.strip()

            else:
                return ToolResult(success=False, error=f"Unknown action: {action}. Must be 'append' or 'replace_section'.")

            # Save soul atomically
            soul_loader.save(soul)

            # Audit trail (Phase 18 M2 pattern)
            try:
                before_dict = json.loads(before_snapshot)
                after_dict = soul
                audit_entry = create_soul_audit_entry(
                    project_root=str(self.project_root),
                    actor="ai",
                    action=f"phase45_soul_write_{action}",
                    before=before_dict,
                    after=after_dict,
                    session_id=session_id,
                    detail=f"[Phase 45] {reason}. Section: {section or 'facts'}",
                )
                append_soul_audit_entry(str(self.project_root), audit_entry)
            except Exception as audit_err:
                print(f"⚠️ [Phase 45] Soul audit log failed (non-fatal): {audit_err}")

            action_label = "Appended to soul" if action == "append" else f"Replaced soul section '{section}'"
            preview = text[:100] + "..." if len(text) > 100 else text
            self._emit_stdout(f"🧬 {action_label}: {preview}")

            return ToolResult(
                success=True,
                output=f"Soul {action}d successfully. {action_label}.",
                artifacts=[str(soul_loader.soul_path)]
            )

        except Exception as e:
            return ToolResult(success=False, error=f"Soul write failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.2: ARTIFACT TOOLS
    # Structured project documentation (task, plan, walkthrough).
    # Storage: .pinpals/{artifact_type}.md with YAML frontmatter
    # ════════════════════════════════════════════════════════════════
    
    ARTIFACT_CONFIG = {
        "task": {
            "filename": "task.md",
            "header": "# Current Task"
        },
        "plan": {
            "filename": "implementation_plan.md",
            "header": "# Implementation Plan"
        },
        "walkthrough": {
            "filename": "walkthrough.md",
            "header": "# Walkthrough"
        },
        # T1.1: New artifact types for Cascade parity
        "code": {
            "filename": "code.md",
            "header": "# Code"
        },
        "html": {
            "filename": "preview.html",
            "header": "# HTML Preview"
        },
        "svg": {
            "filename": "diagram.svg",
            "header": "# SVG Diagram"
        },
        "mermaid": {
            "filename": "diagram.md",
            "header": "# Mermaid Diagram"
        },
    }

    def _slugify_artifact_title(self, title: str, max_len: int = 30) -> str:
        cleaned = re.sub(r'[^a-z0-9]+', '-', (title or '').lower())
        cleaned = cleaned.strip('-')
        return cleaned[:max_len] if cleaned else "artifact"

    def _iter_artifact_candidates(self, artifact_type: str) -> List[Path]:
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        if not chat_dir.exists():
            return []

        patterns = [
            f"{artifact_type}-*.md",             # Preferred (ArtifactManager/UI)
            f"{artifact_type.capitalize()}_*.md",  # Legacy
        ]
        matches: List[Path] = []
        for pat in patterns:
            matches.extend(list(chat_dir.glob(pat)))

        # Include generic legacy filenames for compatibility
        generic = chat_dir / self.ARTIFACT_CONFIG[artifact_type]["filename"]
        if generic.exists():
            matches.append(generic)

        # De-dupe while preserving order
        return list(dict.fromkeys(matches))

    def _extract_title_from_artifact(self, text: str) -> Optional[str]:
        if not text:
            return None

        m = re.search(r'^#\s+(.+)$', text, re.MULTILINE)
        if not m:
            return None

        heading = m.group(1).strip()
        # Support "# Implementation Plan: <title>" style
        m2 = re.match(r'^[^:]{2,}:\s*(.+)$', heading)
        if m2:
            return m2.group(1).strip()
        return heading

    def _dedupe_yaml_frontmatter(self, text: str) -> str:
        """Remove duplicated consecutive YAML frontmatter blocks at the start of an artifact."""
        if not text or not text.startswith('---'):
            return text

        # Parse first frontmatter
        lines = text.splitlines(True)  # keepends
        if not lines or lines[0].strip() != '---':
            return text

        first_end = None
        for i in range(1, min(len(lines), 256)):
            if lines[i].strip() == '---':
                first_end = i
                break

        if first_end is None:
            return text

        first_block = ''.join(lines[:first_end + 1])
        remainder = ''.join(lines[first_end + 1:])

        # Strip leading whitespace/newlines then check for another frontmatter block
        remainder_lstripped = remainder.lstrip('\r\n\t ')
        if not remainder_lstripped.startswith('---'):
            return text

        # Parse second frontmatter (only if it looks like real artifact frontmatter)
        rem_lines = remainder_lstripped.splitlines(True)
        if not rem_lines or rem_lines[0].strip() != '---':
            return text

        second_end = None
        for i in range(1, min(len(rem_lines), 256)):
            if rem_lines[i].strip() == '---':
                second_end = i
                break
        if second_end is None:
            return text

        second_block = ''.join(rem_lines[:second_end + 1])
        second_body = ''.join(rem_lines[second_end + 1:])

        # Heuristic: only dedupe when the second block contains artifact metadata keys.
        second_lower = second_block.lower()
        if ('artifact:' not in second_lower) and ('session_id:' not in second_lower) and ('created:' not in second_lower):
            return text

        # If the frontmatter blocks are identical, drop the duplicate.
        if second_block == first_block:
            return first_block + second_body

        # Even if not byte-identical (timestamps differ), having two consecutive blocks is almost
        # certainly accidental. Keep the first block and drop the second.
        return first_block + second_body

    # ── T1.1: Frontmatter Normalization Utilities ──────────────────────

    def _strip_leading_frontmatter(self, content: str) -> str:
        """Strip any YAML frontmatter block from the beginning of LLM-provided content.

        The LLM sometimes copies frontmatter from what it read. This utility
        removes it so the server can always generate canonical frontmatter.
        """
        if not content or not content.lstrip().startswith('---'):
            return content

        stripped = content.lstrip()
        lines = stripped.splitlines(True)
        if not lines or lines[0].strip() != '---':
            return content

        # Find closing ---
        for i in range(1, min(len(lines), 256)):
            if lines[i].strip() == '---':
                # Return everything after the frontmatter block
                remainder = ''.join(lines[i + 1:]).lstrip('\r\n')
                return remainder

        # No closing --- found — not valid frontmatter, return as-is
        return content

    def _render_artifact_content(self, frontmatter_dict: dict, body_content: str) -> str:
        """Render canonical artifact content with exactly one YAML frontmatter block."""
        # 1. Strip any YAML frontmatter the LLM included in body_content
        clean_body = self._strip_leading_frontmatter(body_content)
        # 2. Serialize our canonical frontmatter
        fm_lines = ['---']
        for k, v in frontmatter_dict.items():
            fm_lines.append(f'{k}: {v}')
        fm_lines.append('---')
        fm = '\n'.join(fm_lines) + '\n'
        return fm + '\n' + clean_body + '\n'

    def _write_artifact_content(self, path, frontmatter_dict: dict, body_content: str) -> str:
        """Write canonical artifact content to disk. Returns the written content.

        This is the single canonical write path for artifacts. It guarantees
        exactly one frontmatter block per file, eliminating duplication.
        """
        from pathlib import Path as _Path
        rendered = self._render_artifact_content(frontmatter_dict, body_content)
        _Path(path).write_text(rendered, encoding='utf-8')
        return rendered

    def _checkpoint_artifact_change(self, artifact_path: Path, new_content: str, message_id: Optional[str]) -> None:
        """Create a checkpoint for artifact writes so revert restores exact content versions."""
        if not self.auto_checkpoint:
            return
        checkpoint_id = message_id or str(uuid4())
        self.checkpoint_manager.create_checkpoint(
            checkpoint_id,
            [(str(artifact_path), new_content)],
        )

    # ── End T1.1 frontmatter utilities ───────────────────────────────

    def _normalize_title_for_match(self, title: str) -> str:
        """Normalize title for matching: lowercase, normalize dashes/spaces."""
        t = title.strip().lower()
        # Normalize various dash characters to regular dash
        t = t.replace('\u2013', '-').replace('\u2014', '-').replace('\u2212', '-')
        # Collapse multiple spaces/dashes
        t = re.sub(r'[\s\-]+', ' ', t).strip()
        return t

    def _find_artifact_path_by_title(self, artifact_type: str, title: str) -> Optional[Path]:
        if not title or not title.strip():
            return None

        want = self._normalize_title_for_match(title)
        for p in self._iter_artifact_candidates(artifact_type):
            try:
                # Read a small prefix; title should be near top
                content = p.read_text(encoding='utf-8')
            except Exception:
                continue

            found = self._extract_title_from_artifact(content)
            if found and self._normalize_title_for_match(found) == want:
                return p

        return None
    
    def _get_artifact_path(self, artifact_type: str, title: str = None) -> Path:
        """Get path to artifact file (per-chat isolated).
        
        FIX 2: Use LLM-provided title for filename instead of generic names.
        Example: "Adding Stop Button" -> "Task_Adding_Stop_Button.md"
        """
        if artifact_type not in self.ARTIFACT_CONFIG:
            raise ValueError(f"Unknown artifact type: {artifact_type}")
        # GHOST-9: Per-chat isolated directory
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        chat_dir.mkdir(parents=True, exist_ok=True)

        if title and title.strip():
            slug = self._slugify_artifact_title(title)
            return chat_dir / f"{artifact_type}-{slug}.md"

        # Legacy fallback filename (read/update compatibility)
        return chat_dir / self.ARTIFACT_CONFIG[artifact_type]["filename"]

    def _suggest_new_artifact_path(self, artifact_type: str, title: str) -> Path:
        """Suggest a new, unique artifact path for creation (may use numeric suffix)."""
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        chat_dir.mkdir(parents=True, exist_ok=True)

        try:
            from server.engine.artifacts import get_artifact_manager
            mgr = get_artifact_manager(str(self.project_root), self.chat_id)
            filename = mgr.suggest_artifact_name(artifact_type, title)
            return chat_dir / filename
        except Exception:
            # Fallback: deterministic base
            return self._get_artifact_path(artifact_type, title)
    
    def _get_registry(self):
        """Get the ArtifactRegistry for the current chat. Lazy import to avoid circular deps."""
        from server.engine.artifacts import get_artifact_registry
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        chat_dir.mkdir(parents=True, exist_ok=True)
        return get_artifact_registry(chat_dir)

    async def _handle_create_artifact(self, params: Dict[str, Any], session_id: str, message_id: Optional[str] = None) -> ToolResult:
        """Create artifact with YAML frontmatter. Returns artifact_id for unambiguous updates."""
        artifact_type = params.get("type")
        title = params.get("title", "Untitled")
        content = params.get("content", "")
        
        if artifact_type not in self.ARTIFACT_CONFIG:
            valid_types = ", ".join(sorted(self.ARTIFACT_CONFIG.keys()))
            return ToolResult(success=False, error=f"Unknown artifact type: {artifact_type}. Use: {valid_types}")
        
        try:
            # Use unique naming for creation (supports multiple artifacts per type)
            artifact_path = self._suggest_new_artifact_path(artifact_type, title)

            # T1.1: Use canonical frontmatter write path (eliminates duplication)
            header = self.ARTIFACT_CONFIG[artifact_type]["header"]
            frontmatter = {
                'artifact': artifact_type,
                'created': datetime.now().isoformat(),
                'session_id': session_id,
            }
            body = f"{header}: {title}\n\n{content}\n\n---\n*Generated by HyperRelay*"
            rendered_content = self._render_artifact_content(frontmatter, body)

            # Checkpoint BEFORE writing so revert can restore prior content/state.
            self._checkpoint_artifact_change(artifact_path, rendered_content, message_id)
            artifact_path.write_text(rendered_content, encoding='utf-8')

            # T1.1: Register in artifact registry — returns stable ID
            artifact_id = ""
            try:
                registry = self._get_registry()
                artifact_id = registry.register(artifact_type, title, artifact_path.name)
            except Exception as reg_err:
                print(f"⚠️ [T1.1] Registry registration failed (non-fatal): {reg_err}")
            
            # PHASE 35.3: Emit artifact card for in-chat display
            relative_path = f".pinpals/{self.chat_id}/{artifact_path.name}"
            self._emit_stdout(f"📄 Created {artifact_type} artifact: {artifact_path.name}")
            self._emit_stdout(f"<tool code=\"artifact\">{relative_path}</tool>")
            
            # T1.1: Include artifact_id in response so LLM can use it for updates
            output_msg = f"Created {artifact_type} artifact: {artifact_path.name}"
            if artifact_id:
                output_msg += f"\nartifact_id: {artifact_id}"
                output_msg += f"\n(Use update_artifact with id=\"{artifact_id}\" for future updates to this artifact)"

            return ToolResult(
                success=True,
                output=output_msg,
                artifacts=[str(artifact_path)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to create artifact: {e}")
    
    async def _handle_update_artifact(self, params: Dict[str, Any], session_id: str, message_id: Optional[str] = None) -> ToolResult:
        """Update existing artifact by appending or overwriting.
        
        T1.1: Resolution priority:
          1. id param → registry O(1) lookup
          2. title param → registry title match → fallback to filesystem title scan
          3. type-only → registry most-recent → fallback to glob
        """
        artifact_type = params.get("type")
        title = params.get("title")
        artifact_id = params.get("id")
        content = params.get("content", "")
        mode = params.get("mode", "append")
        
        if artifact_type not in self.ARTIFACT_CONFIG:
            valid_types = ", ".join(sorted(self.ARTIFACT_CONFIG.keys()))
            return ToolResult(success=False, error=f"Unknown artifact type: {artifact_type}. Use: {valid_types}")
        
        try:
            chat_dir = self.project_root / ".pinpals" / self.chat_id
            artifact_path = None
            resolved_registry_id = None  # Track for modified timestamp update

            # ── T1.1: Registry-based resolution ─────────────────────────
            try:
                registry = self._get_registry()

                # Priority 1: Direct ID lookup
                if artifact_id and artifact_id.strip():
                    entry = registry.resolve(id=artifact_id.strip())
                    if entry:
                        artifact_path = chat_dir / entry.filename
                        resolved_registry_id = entry.id
                    else:
                        return ToolResult(success=False, error=f"Artifact ID '{artifact_id}' not found in registry.")

                # Priority 2: Title match via registry
                if not artifact_path and title and title.strip():
                    entry = registry.resolve(title=title.strip(), artifact_type=artifact_type)
                    if entry:
                        artifact_path = chat_dir / entry.filename
                        resolved_registry_id = entry.id

                # Priority 3: Type-only → registry most-recent
                if not artifact_path and not title:
                    entry = registry.resolve(artifact_type=artifact_type)
                    if entry:
                        artifact_path = chat_dir / entry.filename
                        resolved_registry_id = entry.id
            except Exception as reg_err:
                print(f"⚠️ [T1.1] Registry resolution failed (falling back to glob): {reg_err}")

            # ── Legacy fallback: title-based filesystem scan ─────────────
            if not artifact_path and title and title.strip():
                existing = self._find_artifact_path_by_title(artifact_type, title)
                if existing:
                    artifact_path = existing
                    # Auto-register into registry for future ID-based lookups
                    try:
                        reg = self._get_registry()
                        resolved_registry_id = reg.register(artifact_type, title, existing.name)
                    except Exception:
                        pass
                else:
                    artifact_path = self._get_artifact_path(artifact_type, title)
                    if not artifact_path.exists():
                        return ToolResult(success=False, error=f"Artifact {artifact_type} with title '{title}' does not exist. Use create_artifact first.")
            
            # ── Legacy fallback: glob-based discovery ────────────────────
            if not artifact_path:
                patterns = [
                    f"{artifact_type}-*.md",
                    f"{artifact_type.capitalize()}_*.md"
                ]
                matches: List[Path] = []
                if chat_dir.exists():
                    for pat in patterns:
                        matches.extend(list(chat_dir.glob(pat)))
                matches = list(dict.fromkeys(matches))
                
                if len(matches) == 0:
                    fallback_path = self._get_artifact_path(artifact_type, None)
                    if fallback_path.exists():
                        artifact_path = fallback_path
                    elif artifact_type == "task":
                        # UPSERT BEHAVIOR: Auto-create task checklist if none exists
                        title_match = re.search(r'^#\s*(.+?)$', content, re.MULTILINE)
                        if title_match:
                            extracted_title = title_match.group(1).strip()[:50]
                        else:
                            first_line = content.strip().split('\n')[0][:40] if content.strip() else None
                            extracted_title = first_line or f"Task_{datetime.now().strftime('%H%M%S')}"
                        artifact_path = self._get_artifact_path(artifact_type, extracted_title)
                        header = self.ARTIFACT_CONFIG[artifact_type]["header"]
                        frontmatter = {
                            'artifact': artifact_type,
                            'created': datetime.now().isoformat(),
                            'session_id': session_id,
                            'auto_created': 'true',
                        }
                        body = f"{header}: {extracted_title}\n\n{content}\n\n---\n*Auto-generated by HyperRelay (upsert)*"
                        rendered_content = self._render_artifact_content(frontmatter, body)
                        self._checkpoint_artifact_change(artifact_path, rendered_content, message_id)
                        artifact_path.write_text(rendered_content, encoding='utf-8')
                        # Register the auto-created artifact
                        auto_id = ""
                        try:
                            reg = self._get_registry()
                            auto_id = reg.register(artifact_type, extracted_title, artifact_path.name)
                        except Exception:
                            pass
                        relative_path = f".pinpals/{self.chat_id}/{artifact_path.name}"
                        self._emit_stdout(f"📄 Auto-created {artifact_type} artifact: {artifact_path.name}")
                        self._emit_stdout(f"<tool code=\"artifact\">{relative_path}</tool>")
                        output_msg = f"Auto-created and wrote {artifact_type} artifact: {artifact_path.name}"
                        if auto_id:
                            output_msg += f"\nartifact_id: {auto_id}"
                        return ToolResult(success=True, output=output_msg, artifacts=[str(artifact_path)])
                    else:
                        return ToolResult(success=False, error=f"Artifact {artifact_type} does not exist. Use create_artifact first.")
                elif len(matches) == 1:
                    artifact_path = matches[0]
                else:
                    # Phase 06.1B: Deterministic resolution by mtime (most recent)
                    try:
                        matches_with_mtime = [(f, f.stat().st_mtime) for f in matches]
                        matches_with_mtime.sort(key=lambda x: x[1], reverse=True)
                        if len(matches_with_mtime) >= 2 and matches_with_mtime[0][1] == matches_with_mtime[1][1]:
                            file_list = "\n".join([f"  - {f.name}" for f in matches])
                            return ToolResult(
                                success=False,
                                error=f"Multiple {artifact_type} artifacts have identical modification times. Please specify title or id parameter:\n{file_list}",
                                error_code="ARTIFACT_AMBIGUOUS",
                                retryable=False
                            )
                        artifact_path = matches_with_mtime[0][0]
                        self._emit_stdout(f"⚠️ [06.1B] Multiple {artifact_type} artifacts found - auto-selected: {artifact_path.name} (most recent)")
                    except Exception as mtime_err:
                        file_list = "\n".join([f"  - {f.name}" for f in matches])
                        return ToolResult(
                            success=False,
                            error=f"Multiple {artifact_type} artifacts found. Failed to resolve by mtime ({mtime_err}). Please specify title or id:\n{file_list}",
                            error_code="ARTIFACT_AMBIGUOUS",
                            retryable=False
                        )
            
            if not artifact_path or not artifact_path.exists():
                return ToolResult(success=False, error=f"Artifact {artifact_type} does not exist. Use create_artifact first.")
            
            # ── T1.1: Write with frontmatter normalization ───────────────
            if mode == "overwrite":
                # Parse existing frontmatter, replace body with new content
                existing = artifact_path.read_text(encoding='utf-8')
                fm_dict = {}
                if existing.startswith("---"):
                    lines = existing.splitlines()
                    for i in range(1, min(len(lines), 256)):
                        if lines[i].strip() == '---':
                            # Extract frontmatter key-values
                            for j in range(1, i):
                                if ':' in lines[j]:
                                    key, val = lines[j].split(':', 1)
                                    fm_dict[key.strip()] = val.strip()
                            break
                if not fm_dict:
                    fm_dict = {'artifact': artifact_type, 'created': datetime.now().isoformat()}
                fm_dict['modified'] = datetime.now().isoformat()
                fm_dict['session_id'] = session_id
                new_content = self._render_artifact_content(fm_dict, content)
                self._checkpoint_artifact_change(artifact_path, new_content, message_id)
                artifact_path.write_text(new_content, encoding='utf-8')
            else:  # append
                existing = artifact_path.read_text(encoding='utf-8')
                # Strip any frontmatter the LLM included in append content
                clean_append = self._strip_leading_frontmatter(content)
                new_content = existing + "\n" + clean_append
                self._checkpoint_artifact_change(artifact_path, new_content, message_id)
                artifact_path.write_text(new_content, encoding='utf-8')
            
            # T1.1: Update registry modified timestamp
            if resolved_registry_id:
                try:
                    registry = self._get_registry()
                    registry.update_modified(resolved_registry_id)
                except Exception:
                    pass
            
            # PHASE 35.3: Emit artifact card for in-chat display
            relative_path = f".pinpals/{self.chat_id}/{artifact_path.name}"
            self._emit_stdout(f"📝 Updated {artifact_type} artifact ({mode})")
            self._emit_stdout(f"<tool code=\"artifact\">{relative_path}</tool>")
            
            output_msg = f"Updated {artifact_type} artifact ({mode}): {artifact_path.name}"
            if resolved_registry_id:
                output_msg += f"\nartifact_id: {resolved_registry_id}"
            return ToolResult(
                success=True,
                output=output_msg,
                artifacts=[str(artifact_path)]
            )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to update artifact: {e}")
    
    async def _handle_read_artifact(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """Read an artifact's content.
        
        T1.1: Resolution priority:
          1. id param → registry O(1) lookup
          2. title param → registry title match → fallback to filesystem title scan
          3. type-only → registry most-recent → fallback to glob
        """
        artifact_type = params.get("type")
        title = params.get("title")
        artifact_id = params.get("id")
        
        if artifact_type not in self.ARTIFACT_CONFIG:
            valid_types = ", ".join(sorted(self.ARTIFACT_CONFIG.keys()))
            return ToolResult(success=False, error=f"Unknown artifact type: {artifact_type}. Use: {valid_types}")
        
        try:
            chat_dir = self.project_root / ".pinpals" / self.chat_id
            artifact_path = None

            # ── T1.1: Registry-based resolution ─────────────────────────
            try:
                registry = self._get_registry()

                if artifact_id and artifact_id.strip():
                    entry = registry.resolve(id=artifact_id.strip())
                    if entry:
                        artifact_path = chat_dir / entry.filename
                    else:
                        return ToolResult(success=False, error=f"Artifact ID '{artifact_id}' not found in registry.")

                if not artifact_path and title and title.strip():
                    entry = registry.resolve(title=title.strip(), artifact_type=artifact_type)
                    if entry:
                        artifact_path = chat_dir / entry.filename

                if not artifact_path and not title and not artifact_id:
                    entry = registry.resolve(artifact_type=artifact_type)
                    if entry:
                        artifact_path = chat_dir / entry.filename
            except Exception as reg_err:
                print(f"⚠️ [T1.1] Registry resolution failed (falling back to glob): {reg_err}")

            # ── Legacy fallback: title-based filesystem scan ─────────────
            if not artifact_path and title and title.strip():
                existing = self._find_artifact_path_by_title(artifact_type, title)
                if existing:
                    artifact_path = existing
                    # Auto-register for future lookups
                    try:
                        reg = self._get_registry()
                        reg.register(artifact_type, title, existing.name)
                    except Exception:
                        pass
                else:
                    artifact_path = self._get_artifact_path(artifact_type, title)
                    if not artifact_path.exists():
                        return ToolResult(success=True, output=f"Artifact {artifact_type} with title '{title}' does not exist yet.")

            # ── Legacy fallback: glob-based discovery ────────────────────
            if not artifact_path:
                patterns = [
                    f"{artifact_type}-*.md",
                    f"{artifact_type.capitalize()}_*.md"
                ]
                matches: List[Path] = []
                if chat_dir.exists():
                    for pat in patterns:
                        matches.extend(list(chat_dir.glob(pat)))
                matches = list(dict.fromkeys(matches))
                
                if len(matches) == 0:
                    fallback_path = self._get_artifact_path(artifact_type, None)
                    if fallback_path.exists():
                        artifact_path = fallback_path
                    else:
                        return ToolResult(success=True, output=f"Artifact {artifact_type} does not exist yet. Use create_artifact to create one.")
                elif len(matches) == 1:
                    artifact_path = matches[0]
                else:
                    # Multiple matches — return helpful list with IDs if available
                    items = []
                    for f in matches:
                        entry_info = f.name
                        try:
                            reg = self._get_registry()
                            reg_entry = reg.find_by_filename(f.name)
                            if reg_entry:
                                entry_info = f"  - {f.name} (id: {reg_entry.id})"
                            else:
                                entry_info = f"  - {f.name}"
                        except Exception:
                            entry_info = f"  - {f.name}"
                        items.append(entry_info)
                    file_list = "\n".join(items)
                    return ToolResult(
                        success=True,
                        output=f"Multiple {artifact_type} artifacts found. Please specify title or id parameter:\n{file_list}\n\nUse read_artifact(type=\"{artifact_type}\", id=\"<id>\") to read a specific one."
                    )

            # ── Read and return content ──────────────────────────────────
            if artifact_path and artifact_path.exists():
                content = artifact_path.read_text(encoding='utf-8')
                content = self._dedupe_yaml_frontmatter(content)
                return ToolResult(success=True, output=content)
            
            return ToolResult(success=True, output=f"Artifact {artifact_type} does not exist yet. Use create_artifact to create one.")
                
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to read artifact: {e}")
    
    async def _handle_list_artifacts(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        """List all existing artifacts in per-chat .pinpals/{chat_id}/.
        
        T1.1: Returns registry data (IDs, types, titles) for richer discovery.
        """
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        
        if not chat_dir.exists():
            return ToolResult(success=True, output="No artifacts exist yet. Use create_artifact to create one.")
        
        # T1.1: Try registry-based listing first (includes IDs)
        try:
            registry = self._get_registry()
            entries = registry.get_all()
            if entries:
                lines = ["Existing artifacts:"]
                for e in sorted(entries, key=lambda x: x.modified, reverse=True):
                    exists = "✓" if (chat_dir / e.filename).exists() else "✗ (missing)"
                    lines.append(f"- [{e.type}] {e.title} (id: {e.id}, file: {e.filename}) {exists}")
                return ToolResult(success=True, output="\n".join(lines))
        except Exception as reg_err:
            print(f"⚠️ [T1.1] Registry listing failed (falling back to glob): {reg_err}")
        
        # Fallback: simple glob listing
        artifacts = []
        for file in chat_dir.glob("*.md"):
            artifacts.append(f"- {file.name}")
        
        if not artifacts:
            return ToolResult(success=True, output="No artifacts exist yet.")
        
        return ToolResult(success=True, output="Existing artifacts:\n" + "\n".join(artifacts))
    
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.4: TASK BOUNDARY TOOL
    # Visual progress tracking with persistence
    # ════════════════════════════════════════════════════════════════
    
    def _get_task_state_path(self) -> Path:
        # Get path to persistent task state file (per-chat isolated).
        # GHOST-9: Per-chat isolated directory
        chat_dir = self.project_root / ".pinpals" / self.chat_id
        chat_dir.mkdir(parents=True, exist_ok=True)
        return chat_dir / "task_state.json"
    
    def _load_task_state(self) -> Dict[str, Any]:
        # Load persisted task state (per-chat isolated).
        # GHOST-9: Check per-chat path ONLY - DO NOT migrate from legacy shared file
        # Legacy shared task_state.json contains mixed data from all chats
        path = self._get_task_state_path()
        if path.exists():
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except:
                return {}
        
        # No per-chat file exists - start fresh (DO NOT load legacy shared file)
        return {}
    
    def _save_task_state(self, state: Dict[str, Any]) -> None:
        # Persist task state to disk.
        path = self._get_task_state_path()
        path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    
    def _generate_progress_bar(self, steps_done: int, predicted_remaining: int) -> tuple:
        # Generate progress bar string and percentage.
        total = steps_done + predicted_remaining
        pct = min(100, int((steps_done / total) * 100)) if total > 0 else 0
        filled = int(pct / 5)  # 20 chars total
        bar = "█" * filled + "░" * (20 - filled)
        return bar, pct
    
    async def _handle_set_task_boundary(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        # Set task boundary with visual progress box and persistence.
        task_name = params.get("task_name", "Current Task")
        mode = params.get("mode", "EXECUTION")
        status = params.get("status", "Working...")
        summary = params.get("summary")
        # PHASE 9.9.9 FIX: Use explicit None check to allow 0 as valid completion signal
        predicted_raw = params.get("predicted_remaining")
        predicted = predicted_raw if predicted_raw is not None else 10
        
        # Validate mode
        valid_modes = ["PLANNING", "EXECUTION", "VERIFICATION"]
        if mode not in valid_modes:
            return ToolResult(success=False, error=f"Invalid mode. Use: {valid_modes}")
        
        # Load or create task state
        state = self._load_task_state()
        if state.get("task_name") != task_name:
            state = {
                "task_name": task_name,
                "started_at": datetime.now().isoformat(),
                "steps_completed": 0,
                "summary_parts": []
            }
            
        # Phase Ghost-3: Sync with Working Memory
        if self.working_memory:
            self.working_memory.set_current_task(task_name)
        
        # Update state
        state["mode"] = mode
        state["status"] = status
        state["steps_completed"] = state.get("steps_completed", 0) + 1
        if summary:
            state.setdefault("summary_parts", []).append(summary)
        state["predicted_remaining"] = predicted
        
        # Calculate elapsed time
        started = datetime.fromisoformat(state["started_at"])
        elapsed = datetime.now() - started
        elapsed_str = f"{int(elapsed.total_seconds() // 60)}m {int(elapsed.total_seconds() % 60)}s"
        
        # Generate progress bar
        bar, pct = self._generate_progress_bar(state["steps_completed"], predicted)
        summary_text = " | ".join(state.get("summary_parts", [])[-2:]) or "Starting..."
        mode_emoji = {"PLANNING": "PLAN", "EXECUTION": "EXEC", "VERIFICATION": "VERI"}
        
        # Visual progress box (Avoiding triple-quotes due to parser issue)
        box_lines = [
            "",
            "+-------------------------------------------------------+",
            f"| [Task] {task_name[:50]:<50} |",
            "+-------------------------------------------------------+",
            f"| [Mode] {mode:<52} |",
            f"| [Stat] {status[:50]:<50} |",
            f"| [Time]  {elapsed_str:<52} |",
            f"| [Prog] [{bar}] {pct:>3}%{' ' * 30}|",
            "+-------------------------------------------------------+"
        ]
        progress_box = "\n".join(box_lines)
        
        # Save state
        self._save_task_state(state)
        self._emit_stdout(progress_box)
        
        return ToolResult(success=True, output=progress_box.strip())
    
    def undo_last(self, message_id: str) -> tuple:
        # Undo the last tool operation by rolling back to checkpoint.
        # Args:
        #     message_id: The message ID to rollback to
        # Returns:
        #     Tuple of (success, message, files_restored)
        return self.checkpoint_manager.rollback_to(message_id)


    async def _handle_update_identity(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        # Updates the AI's permanent identity (The Soul).
        # Use this tool to learn facts about the user, the project, or yourself.
        
        # CRITICAL: This tool AUTOMATICALLY manages the underlying file (.pinpals/soul.json).
        # You do NOT need to "find" the file using terminal commands.
        # You do NOT need to check if the file exists.
        # JUST USE THIS TOOL.
        from server.engine.soul import SoulLoader
        
        content = params.get("content") or params.get("value")
        category = params.get("category", "fact") # fact | do_not_repeat | preference
        
        if not content:
            return ToolResult(success=False, error="Missing 'content' parameter")
            
        # Map simple types to json keys if needed, though instruction said:
        # type="fact" -> facts
        # type="do_not_repeat" -> do_not_repeat
        # type="preference" -> preferences (key:value?)
        
        # Check directive implementation:
        # soul.py update() takes (category, item)
        # category should be "facts" or "do_not_repeat"
        
        target_category = "facts"
        if category == "do_not_repeat":
            target_category = "do_not_repeat"
        elif category == "preference":
            # For preferences, content might be "key: value" or we need different parsing
            # For now, let's strictly follow the implementation in soul.py which handles lists
            # but maybe we extend it slightly here or keep it simple.
            # The Directive sample showed simpler list logic.
            # let's stick to "facts" and "do_not_repeat" for lists.
            pass
            
        loader = SoulLoader(str(self.project_root))
        
        # Determine actual category string for the file
        key_map = {
            "fact": "facts",
            "rule": "do_not_repeat",
            "do_not_repeat": "do_not_repeat"
        }
        
        json_key = key_map.get(category, "facts")
        
        try:
            # Phase 18 M4: Capture before snapshot for audit
            soul_before = loader.load()
            
            changed = loader.update(json_key, content)
            if changed:
                # Phase 18 M4: Audit AI-initiated SOUL change
                try:
                    from server.engine.soul_audit import (
                        create_soul_audit_entry, append_soul_audit_entry, rotate_soul_audit_log,
                    )
                    soul_after = loader.load()
                    audit_entry = create_soul_audit_entry(
                        project_root=str(self.project_root),
                        actor="ai",
                        action=f"update_identity: {json_key}",
                        before=soul_before,
                        after=soul_after,
                        session_id=session_id,
                        detail=f"AI added to {json_key}: {content}",
                    )
                    append_soul_audit_entry(str(self.project_root), audit_entry)
                    rotate_soul_audit_log(str(self.project_root))
                except Exception as audit_err:
                    print(f"⚠️ [Phase 18] Soul audit failed (non-fatal): {audit_err}")
                
                self._emit_stdout(f"🧠 Identity Updated: Added to {json_key}")
                return ToolResult(success=True, output=f"Successfully added to {json_key}: {content}")
            else:
                return ToolResult(success=True, output=f"Item already exists in {json_key}.")
                
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to update identity: {e}")



    async def _handle_recall(self, params: Dict[str, Any], session_id: str) -> ToolResult:
        # Unified Recall Tool.
        # Routes to KV recall (Legacy) or Semantic recall (Ghost) based on parameters.
        
        # 1. Legacy KV Recall
        if "key" in params:
            return await self._handle_recall_kv(params, session_id)
            
        # 2. Ghost Semantic Recall
        from server.engine.memory_store import MemoryStore
        
        query = params.get("query")
        if not query:
            return ToolResult(success=False, error="Missing 'query' (semantic) or 'key' (exact) parameter.")
        
        try:
            store = MemoryStore(str(self.project_root))
            results = store.search(query, limit=10)
            
            if not results:
                return ToolResult(success=True, output=f"No results found for '{query}'.")
            
            output_lines = [f"Found {len(results)} memories for '{query}':"]
            for r in results:
                date_str = r['session_date'][:10] if r.get('session_date') else "Unknown Date"
                snippet = r['content'][:200].replace('\n', ' ')
                output_lines.append(f"- [{date_str}] ({r['role']}) {snippet}...")
                
            return ToolResult(success=True, output="\n".join(output_lines))
            
        except Exception as e:
            # Silent failure principle
            self._emit_stderr(f"⚠️ Memory recall failed: {e}")
            return ToolResult(success=True, output="I tried to recall but my memory is foggy (DB Error).")

# Factory function
def create_tool_executor(
    project_root: str,
    chat_file: str = "default.json",
    strict_mode: bool = False,
    on_stdout: Optional[Callable[[str], None]] = None,
    on_stderr: Optional[Callable[[str], None]] = None,
    staging_area: Optional[StagingArea] = None,
) -> ToolExecutor:
    # Create a new ToolExecutor instance with per-chat isolation.
    # CRITICAL: Use the singleton CheckpointManager so all tool executors and
    # revert/edit/regenerate endpoints share the same in-memory ledger.
    # Without this, each ToolExecutor creates its own CheckpointManager that
    # writes to disk but the singleton used by revert never re-reads,
    # causing "Restored 0 files" on revert/edit/regenerate.
    shared_checkpoint_mgr = get_checkpoint_manager(project_root)
    return ToolExecutor(
        project_root=project_root,
        chat_file=chat_file,
        checkpoint_manager=shared_checkpoint_mgr,
        strict_mode=strict_mode,
        on_stdout=on_stdout,
        on_stderr=on_stderr,
        staging_area=staging_area,
    )
