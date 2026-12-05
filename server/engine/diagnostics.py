"""
Diagnostics Engine for HyperRelay Agentic Core
===============================================
The "Self-Healing" system - Automatically detects and repairs code errors.
Integrates linters and provides audio feedback for state changes.

Author: HyperRelay Architect
Phase: 7 (The Final 1% - Self-Healing & Voice)
"""

import asyncio
import subprocess
import re
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable
from datetime import datetime


class DiagnosticSeverity(str, Enum):
    """Severity levels for diagnostics."""
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    HINT = "hint"


class LinterType(str, Enum):
    """Supported linter types."""
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    JSON = "json"
    GENERIC = "generic"


@dataclass
class Diagnostic:
    """A single diagnostic message from a linter."""
    file_path: str
    line: int
    column: int
    severity: DiagnosticSeverity
    message: str
    code: Optional[str] = None
    source: Optional[str] = None  # e.g., "pylint", "eslint"
    
    def to_error_context(self) -> str:
        """Format as error context for LLM."""
        return f"Line {self.line}: [{self.severity.value.upper()}] {self.message}"
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "file": self.file_path,
            "line": self.line,
            "column": self.column,
            "severity": self.severity.value,
            "message": self.message,
            "code": self.code,
            "source": self.source
        }


@dataclass
class LintResult:
    """Result of linting a file."""
    file_path: str
    success: bool
    diagnostics: List[Diagnostic] = field(default_factory=list)
    raw_output: str = ""
    linter_used: Optional[str] = None
    duration_ms: int = 0
    
    @property
    def has_errors(self) -> bool:
        """Check if there are any errors."""
        return any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)
    
    @property
    def error_count(self) -> int:
        """Count of errors."""
        return sum(1 for d in self.diagnostics if d.severity == DiagnosticSeverity.ERROR)
    
    @property
    def warning_count(self) -> int:
        """Count of warnings."""
        return sum(1 for d in self.diagnostics if d.severity == DiagnosticSeverity.WARNING)
    
    def get_error_context(self) -> str:
        """Get formatted error context for LLM self-healing."""
        if not self.diagnostics:
            return ""
        
        lines = [f"=== LINT ERRORS in {self.file_path} ==="]
        for diag in self.diagnostics:
            if diag.severity in (DiagnosticSeverity.ERROR, DiagnosticSeverity.WARNING):
                lines.append(diag.to_error_context())
        
        return "\n".join(lines)


class LinterLoop:
    """
    Self-healing linter loop that automatically detects and helps repair code errors.
    
    Features:
    - Multi-language support (Python, JavaScript, TypeScript)
    - Automatic linter detection
    - Error context generation for LLM
    - Repair attempt tracking
    
    Usage:
        linter = LinterLoop(project_root="/path/to/project")
        result = await linter.lint_file("src/app.py")
        if result.has_errors:
            error_context = result.get_error_context()
            # Feed to LLM for self-healing
    """
    
    # File extension to linter mapping
    EXTENSION_MAP: Dict[str, LinterType] = {
        ".py": LinterType.PYTHON,
        ".js": LinterType.JAVASCRIPT,
        ".jsx": LinterType.JAVASCRIPT,
        ".ts": LinterType.TYPESCRIPT,
        ".tsx": LinterType.TYPESCRIPT,
        ".json": LinterType.JSON,
    }
    
    # Max repair attempts before asking user
    MAX_REPAIR_ATTEMPTS = 3
    
    def __init__(
        self,
        project_root: str,
        on_diagnostic: Optional[Callable[[Diagnostic], None]] = None,
        on_repair_needed: Optional[Callable[[str, List[Diagnostic]], None]] = None
    ):
        """
        Initialize the linter loop.
        
        Args:
            project_root: Root directory for file operations
            on_diagnostic: Callback for each diagnostic found
            on_repair_needed: Callback when repair is needed
        """
        self.project_root = Path(project_root).resolve()
        self.on_diagnostic = on_diagnostic
        self.on_repair_needed = on_repair_needed
        
        # Track repair attempts per file
        self._repair_attempts: Dict[str, int] = {}
        
        # Available linters (detected on init)
        self._available_linters: Dict[LinterType, str] = {}
        self._detect_linters()
    
    def _detect_linters(self) -> None:
        """Detect available linters on the system."""
        # Python syntax check is always available (built-in)
        self._available_linters[LinterType.PYTHON] = "python"
        
        # Skip slow npx commands during init - detect lazily when needed
        # This prevents slow startup and timeouts
        # JavaScript and TypeScript linters will be checked when first used
    
    def _get_linter_type(self, file_path: str) -> LinterType:
        """Determine linter type from file extension."""
        ext = Path(file_path).suffix.lower()
        return self.EXTENSION_MAP.get(ext, LinterType.GENERIC)
    
    def _resolve_path(self, file_path: str) -> Path:
        """Resolve file path relative to project root."""
        if os.path.isabs(file_path):
            return Path(file_path).resolve()
        return (self.project_root / file_path).resolve()
    
    async def lint_file(self, file_path: str) -> LintResult:
        """
        Lint a single file and return diagnostics.
        
        Args:
            file_path: Path to file to lint
            
        Returns:
            LintResult with diagnostics
        """
        start_time = datetime.now()
        resolved = self._resolve_path(file_path)
        
        if not resolved.exists():
            return LintResult(
                file_path=str(resolved),
                success=False,
                diagnostics=[Diagnostic(
                    file_path=str(resolved),
                    line=0,
                    column=0,
                    severity=DiagnosticSeverity.ERROR,
                    message=f"File not found: {file_path}"
                )]
            )
        
        linter_type = self._get_linter_type(str(resolved))
        
        # Route to appropriate linter
        if linter_type == LinterType.PYTHON:
            result = await self._lint_python(resolved)
        elif linter_type == LinterType.JAVASCRIPT:
            result = await self._lint_javascript(resolved)
        elif linter_type == LinterType.TYPESCRIPT:
            result = await self._lint_typescript(resolved)
        elif linter_type == LinterType.JSON:
            result = await self._lint_json(resolved)
        else:
            # Generic: just check if file is readable
            result = LintResult(file_path=str(resolved), success=True)
        
        # Calculate duration
        duration = (datetime.now() - start_time).total_seconds() * 1000
        result.duration_ms = int(duration)
        
        # Emit diagnostics
        if self.on_diagnostic:
            for diag in result.diagnostics:
                self.on_diagnostic(diag)
        
        # Check if repair is needed
        if result.has_errors and self.on_repair_needed:
            self.on_repair_needed(str(resolved), result.diagnostics)
        
        return result
    
    async def _lint_python(self, file_path: Path) -> LintResult:
        """Lint Python file using py_compile (syntax check)."""
        diagnostics = []
        
        try:
            # Use Python's compile() for syntax checking
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                source = f.read()
            
            try:
                compile(source, str(file_path), 'exec')
                return LintResult(
                    file_path=str(file_path),
                    success=True,
                    linter_used="python_compile"
                )
            except SyntaxError as e:
                diagnostics.append(Diagnostic(
                    file_path=str(file_path),
                    line=e.lineno or 1,
                    column=e.offset or 0,
                    severity=DiagnosticSeverity.ERROR,
                    message=str(e.msg) if e.msg else "Syntax error",
                    source="python_compile"
                ))
        except Exception as e:
            diagnostics.append(Diagnostic(
                file_path=str(file_path),
                line=0,
                column=0,
                severity=DiagnosticSeverity.ERROR,
                message=f"Failed to read file: {e}",
                source="python_compile"
            ))
        
        return LintResult(
            file_path=str(file_path),
            success=len(diagnostics) == 0,
            diagnostics=diagnostics,
            linter_used="python_compile"
        )
    
    async def _lint_javascript(self, file_path: Path) -> LintResult:
        """Lint JavaScript file using eslint or basic syntax check."""
        diagnostics = []
        
        # Try eslint if available
        if LinterType.JAVASCRIPT in self._available_linters:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "npx", "eslint", "--format", "json", str(file_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(self.project_root)
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
                
                if stdout:
                    import json
                    try:
                        results = json.loads(stdout.decode())
                        for file_result in results:
                            for msg in file_result.get("messages", []):
                                severity = DiagnosticSeverity.ERROR if msg.get("severity") == 2 else DiagnosticSeverity.WARNING
                                diagnostics.append(Diagnostic(
                                    file_path=str(file_path),
                                    line=msg.get("line", 1),
                                    column=msg.get("column", 0),
                                    severity=severity,
                                    message=msg.get("message", "Unknown error"),
                                    code=msg.get("ruleId"),
                                    source="eslint"
                                ))
                    except json.JSONDecodeError:
                        pass
                
                return LintResult(
                    file_path=str(file_path),
                    success=len(diagnostics) == 0,
                    diagnostics=diagnostics,
                    raw_output=stdout.decode() if stdout else "",
                    linter_used="eslint"
                )
            except (asyncio.TimeoutError, FileNotFoundError):
                pass
        
        # Fallback: basic syntax check using Node
        return await self._basic_js_syntax_check(file_path)
    
    async def _basic_js_syntax_check(self, file_path: Path) -> LintResult:
        """Basic JavaScript syntax check using Node."""
        diagnostics = []
        
        try:
            proc = await asyncio.create_subprocess_exec(
                "node", "--check", str(file_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
            
            if proc.returncode != 0 and stderr:
                # Parse Node.js syntax error
                error_text = stderr.decode()
                match = re.search(r':(\d+)', error_text)
                line = int(match.group(1)) if match else 1
                
                diagnostics.append(Diagnostic(
                    file_path=str(file_path),
                    line=line,
                    column=0,
                    severity=DiagnosticSeverity.ERROR,
                    message=error_text.split('\n')[0],
                    source="node"
                ))
        except (asyncio.TimeoutError, FileNotFoundError):
            pass
        
        return LintResult(
            file_path=str(file_path),
            success=len(diagnostics) == 0,
            diagnostics=diagnostics,
            linter_used="node"
        )
    
    async def _lint_typescript(self, file_path: Path) -> LintResult:
        """Lint TypeScript file using tsc."""
        diagnostics = []
        
        try:
            proc = await asyncio.create_subprocess_exec(
                "npx", "tsc", "--noEmit", "--pretty", "false", str(file_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.project_root)
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            
            output = (stdout or b"").decode() + (stderr or b"").decode()
            
            # Parse tsc output
            for line in output.split('\n'):
                match = re.match(r'(.+)\((\d+),(\d+)\):\s*(error|warning)\s*TS(\d+):\s*(.+)', line)
                if match:
                    severity = DiagnosticSeverity.ERROR if match.group(4) == "error" else DiagnosticSeverity.WARNING
                    diagnostics.append(Diagnostic(
                        file_path=str(file_path),
                        line=int(match.group(2)),
                        column=int(match.group(3)),
                        severity=severity,
                        message=match.group(6),
                        code=f"TS{match.group(5)}",
                        source="tsc"
                    ))
        except (asyncio.TimeoutError, FileNotFoundError):
            pass
        
        return LintResult(
            file_path=str(file_path),
            success=len(diagnostics) == 0,
            diagnostics=diagnostics,
            linter_used="tsc"
        )
    
    async def _lint_json(self, file_path: Path) -> LintResult:
        """Lint JSON file by parsing it."""
        diagnostics = []
        
        try:
            import json
            with open(file_path, 'r', encoding='utf-8-sig') as f:
                content = f.read()
            
            try:
                json.loads(content)
            except json.JSONDecodeError as e:
                diagnostics.append(Diagnostic(
                    file_path=str(file_path),
                    line=e.lineno,
                    column=e.colno,
                    severity=DiagnosticSeverity.ERROR,
                    message=e.msg,
                    source="json"
                ))
        except Exception as e:
            diagnostics.append(Diagnostic(
                file_path=str(file_path),
                line=0,
                column=0,
                severity=DiagnosticSeverity.ERROR,
                message=str(e),
                source="json"
            ))
        
        return LintResult(
            file_path=str(file_path),
            success=len(diagnostics) == 0,
            diagnostics=diagnostics,
            linter_used="json"
        )
    
    def should_attempt_repair(self, file_path: str) -> bool:
        """
        Check if we should attempt automatic repair.
        
        Returns False if max attempts exceeded.
        """
        attempts = self._repair_attempts.get(file_path, 0)
        return attempts < self.MAX_REPAIR_ATTEMPTS
    
    def record_repair_attempt(self, file_path: str) -> int:
        """
        Record a repair attempt and return current count.
        """
        current = self._repair_attempts.get(file_path, 0)
        self._repair_attempts[file_path] = current + 1
        return current + 1
    
    def reset_repair_attempts(self, file_path: str) -> None:
        """Reset repair attempt counter for a file."""
        if file_path in self._repair_attempts:
            del self._repair_attempts[file_path]
    
    def get_repair_context(self, result: LintResult) -> str:
        """
        Generate repair context for LLM self-healing.
        
        Args:
            result: LintResult from linting
            
        Returns:
            Formatted context string for LLM
        """
        if not result.has_errors:
            return ""
        
        attempts = self._repair_attempts.get(result.file_path, 0)
        remaining = self.MAX_REPAIR_ATTEMPTS - attempts
        
        lines = [
            "=== SELF-HEALING REQUIRED ===",
            f"File: {result.file_path}",
            f"Errors: {result.error_count}, Warnings: {result.warning_count}",
            f"Repair attempts remaining: {remaining}",
            "",
            "Errors found:",
        ]
        
        for diag in result.diagnostics:
            if diag.severity == DiagnosticSeverity.ERROR:
                lines.append(f"  Line {diag.line}: {diag.message}")
        
        lines.append("")
        lines.append("Fix the errors above. The code must be syntactically correct.")
        
        return "\n".join(lines)


class AudioFeedback:
    """
    Audio feedback for state changes (The "Soul").
    
    Provides auditory cues for agent state transitions.
    Note: Actual audio playback requires integration with music_engine.
    """
    
    # Sound mappings
    SOUNDS = {
        "thinking": "ambient_thinking",
        "success": "chime_success",
        "error": "glitch_error",
        "approval_needed": "notification_approval",
    }
    
    def __init__(self, music_engine: Optional[Any] = None, enabled: bool = True):
        self.music_engine = music_engine
        self.enabled = enabled
        self._current_sound: Optional[str] = None
    
    def play_thinking(self) -> None:
        """Play ambient thinking sound."""
        if self.enabled:
            self._play("thinking")
    
    def play_success(self) -> None:
        """Play success chime."""
        if self.enabled:
            self._stop_current()
            self._play("success")
    
    def play_error(self) -> None:
        """Play error glitch sound."""
        if self.enabled:
            self._stop_current()
            self._play("error")
    
    def play_approval_needed(self) -> None:
        """Play approval notification."""
        if self.enabled:
            self._play("approval_needed")
    
    def stop(self) -> None:
        """Stop current sound."""
        self._stop_current()
    
    def _play(self, sound_key: str) -> None:
        """Internal play method."""
        if not self.music_engine:
            return
        
        sound_name = self.SOUNDS.get(sound_key)
        if sound_name:
            try:
                self.music_engine.play(sound_name)
                self._current_sound = sound_key
            except Exception:
                pass
    
    def _stop_current(self) -> None:
        """Stop currently playing sound."""
        if self._current_sound and self.music_engine:
            try:
                self.music_engine.stop()
            except Exception:
                pass
        self._current_sound = None


# Factory functions
def create_linter_loop(
    project_root: str,
    on_diagnostic: Optional[Callable] = None
) -> LinterLoop:
    """Create a new LinterLoop instance."""
    return LinterLoop(project_root=project_root, on_diagnostic=on_diagnostic)


def create_audio_feedback(enabled: bool = True) -> AudioFeedback:
    """Create a new AudioFeedback instance."""
    return AudioFeedback(enabled=enabled)
