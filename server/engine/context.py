"""
Context Aggregator for HyperRelay Agentic Core
===============================================
The "Eyes" - Gives the agent awareness of IDE state and project context.
Proactively scrapes environment state to infer user intent.

Author: HyperRelay Architect
Phase: 5 (The Eyes - Context Awareness System)
"""

import os
import subprocess
import re
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List, Set
from dataclasses import dataclass, field

from server.session_memory import SessionMemory, get_session_memory


@dataclass
class ContextVector:
    """
    Aggregated context for LLM inference.
    
    Contains all relevant information about the current state:
    - Active file and cursor position
    - Project structure
    - Recent errors from terminal
    - Relevant code snippets from RAG
    - User preferences from project rules
    """
    # IDE State
    active_file: Optional[str] = None
    cursor_line: Optional[int] = None
    cursor_column: Optional[int] = None
    
    # Project Info
    project_root: Optional[str] = None
    project_structure: Optional[str] = None
    
    # Relevant Content
    active_file_content: Optional[str] = None
    active_file_snippet: Optional[str] = None  # Focused around cursor
    relevant_snippets: List[Dict[str, Any]] = field(default_factory=list)  # From RAG
    
    # History
    recent_errors: List[str] = field(default_factory=list)
    recent_edits: List[str] = field(default_factory=list)
    
    # User Preferences
    project_rules: Optional[str] = None
    
    # Metadata
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    token_estimate: int = 0
    
    def to_prompt_section(self) -> str:
        """Format context as a prompt section for LLM."""
        sections = []
        
        # User Preferences (highest priority)
        if self.project_rules:
            sections.append(f"=== USER PREFERENCES ===\n{self.project_rules}")
        
        # Active File Context
        if self.active_file:
            sections.append(f"=== ACTIVE FILE ===\nCurrently open: {self.active_file}")
            if self.cursor_line:
                sections.append(f"Cursor at line: {self.cursor_line}")
            if self.active_file_snippet:
                sections.append(f"Code around cursor:\n```\n{self.active_file_snippet}\n```")
        
        # Recent Errors
        if self.recent_errors:
            errors_text = "\n".join(f"- {err}" for err in self.recent_errors[:3])
            sections.append(f"=== RECENT ERRORS ===\n{errors_text}")
        
        # Relevant Code (from RAG)
        if self.relevant_snippets:
            snippets_text = "\n\n".join(
                f"File: {s.get('file', 'unknown')}\n```\n{s.get('content', '')[:500]}\n```"
                for s in self.relevant_snippets[:3]
            )
            sections.append(f"=== RELEVANT CODE ===\n{snippets_text}")
        
        # Project Structure (if requested)
        if self.project_structure:
            sections.append(f"=== PROJECT STRUCTURE ===\n{self.project_structure}")
        
        return "\n\n".join(sections)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "active_file": self.active_file,
            "cursor_line": self.cursor_line,
            "project_root": self.project_root,
            "has_project_rules": bool(self.project_rules),
            "recent_errors_count": len(self.recent_errors),
            "relevant_snippets_count": len(self.relevant_snippets),
            "token_estimate": self.token_estimate,
            "timestamp": self.timestamp
        }


class ContextAggregator:
    """
    Aggregates context from multiple sources to give the agent "sight".
    
    Features:
    - Active file tracking
    - Project structure caching
    - Error extraction from SessionMemory
    - RAG integration for semantic search
    - Project rules (.antigravity/.cursorrules) injection
    
    Usage:
        aggregator = ContextAggregator(project_root="/path/to/project")
        context = aggregator.build_context(
            prompt="Add a login function",
            active_file="auth.js",
            cursor_line=42
        )
    """
    
    # Project rule files (checked in order)
    RULE_FILES = ['.antigravity', '.cursorrules', '.windsurfrules', 'RULES.md']
    
    # Max tokens for different sections
    MAX_ACTIVE_FILE_TOKENS = 2000
    MAX_SNIPPET_TOKENS = 500
    MAX_STRUCTURE_TOKENS = 500
    MAX_RAG_TOKENS = 1500
    
    def __init__(
        self,
        project_root: str,
        session_memory: Optional[SessionMemory] = None,
        rag_engine: Optional[Any] = None,
        structure_cache_ttl: int = 60
    ):
        """
        Initialize the context aggregator.
        
        Args:
            project_root: Root directory of the project
            session_memory: SessionMemory instance (uses global if None)
            rag_engine: RAGEngine instance (optional, imports dynamically)
            structure_cache_ttl: Seconds to cache project structure
        """
        self.project_root = Path(project_root).resolve()
        self.session_memory = session_memory or get_session_memory()
        self._rag_engine = rag_engine
        self._structure_cache_ttl = structure_cache_ttl
        
        # Cache for project structure
        self._structure_cache: Optional[str] = None
        self._structure_cache_time: float = 0
        
        # Cache for project rules
        self._rules_cache: Optional[str] = None
        self._rules_cache_time: float = 0
    
    def _estimate_tokens(self, text: str) -> int:
        """Rough token estimation (4 chars per token average)."""
        return len(text) // 4 if text else 0
    
    def _truncate_to_tokens(self, text: str, max_tokens: int) -> str:
        """Truncate text to approximately max_tokens."""
        if not text:
            return ""
        max_chars = max_tokens * 4
        if len(text) <= max_chars:
            return text
        # Keep head and tail
        head = text[:max_chars // 3]
        tail = text[-(max_chars * 2 // 3):]
        return f"{head}\n...[truncated]...\n{tail}"
    
    def get_project_rules(self) -> Optional[str]:
        """
        Load project rules from .antigravity, .cursorrules, etc.
        
        Returns:
            Content of rules file, or None if not found
        """
        import time
        
        # Check cache
        if self._rules_cache and (time.time() - self._rules_cache_time) < 300:
            return self._rules_cache
        
        for rule_file in self.RULE_FILES:
            rule_path = self.project_root / rule_file
            if rule_path.exists():
                try:
                    content = rule_path.read_text(encoding='utf-8')
                    self._rules_cache = content.strip()
                    self._rules_cache_time = time.time()
                    return self._rules_cache
                except Exception:
                    continue
        
        return None
    
    def get_project_structure(self, max_depth: int = 2) -> str:
        """
        Get project directory structure (cached).
        
        Args:
            max_depth: Maximum directory depth to show
            
        Returns:
            Tree-like structure string
        """
        import time
        
        # Check cache
        if self._structure_cache and (time.time() - self._structure_cache_time) < self._structure_cache_ttl:
            return self._structure_cache
        
        # Build structure manually (cross-platform)
        lines = []
        ignore_dirs = {'.git', 'node_modules', '__pycache__', '.hyperrelay', '.pinpals',
                       'venv', 'env', '.venv', 'dist', 'build', '.next'}
        
        def walk_dir(path: Path, prefix: str = "", depth: int = 0):
            if depth > max_depth:
                return
            
            try:
                items = sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except PermissionError:
                return
            
            dirs = [i for i in items if i.is_dir() and i.name not in ignore_dirs]
            files = [i for i in items if i.is_file()][:10]  # Limit files per dir
            
            for i, item in enumerate(dirs + files):
                is_last = (i == len(dirs) + len(files) - 1)
                connector = "└── " if is_last else "├── "
                
                if item.is_dir():
                    lines.append(f"{prefix}{connector}📁 {item.name}/")
                    extension = "    " if is_last else "│   "
                    walk_dir(item, prefix + extension, depth + 1)
                else:
                    lines.append(f"{prefix}{connector}📄 {item.name}")
        
        lines.append(f"📁 {self.project_root.name}/")
        walk_dir(self.project_root)
        
        structure = "\n".join(lines[:50])  # Limit total lines
        self._structure_cache = structure
        self._structure_cache_time = time.time()
        
        return structure
    
    def get_active_file_content(self, file_path: str) -> Optional[str]:
        """Read content of the active file."""
        try:
            resolved = self._resolve_path(file_path)
            if resolved.exists() and resolved.is_file():
                return resolved.read_text(encoding='utf-8-sig')
        except Exception:
            pass
        return None
    
    def get_snippet_around_cursor(
        self, 
        content: str, 
        cursor_line: int, 
        context_lines: int = 20
    ) -> str:
        """
        Extract a snippet around the cursor position.
        
        Args:
            content: Full file content
            cursor_line: 1-indexed line number
            context_lines: Lines to include above and below
            
        Returns:
            Code snippet with line numbers
        """
        if not content:
            return ""
        
        lines = content.split('\n')
        total_lines = len(lines)
        
        # Calculate range
        start = max(0, cursor_line - context_lines - 1)
        end = min(total_lines, cursor_line + context_lines)
        
        # Format with line numbers
        snippet_lines = []
        for i in range(start, end):
            line_num = i + 1
            marker = ">>>" if line_num == cursor_line else "   "
            snippet_lines.append(f"{marker} {line_num:4d} | {lines[i]}")
        
        return "\n".join(snippet_lines)
    
    def get_recent_errors(self, max_errors: int = 3) -> List[str]:
        """Extract recent errors from SessionMemory."""
        errors = []
        
        # Get raw buffer from session memory
        if hasattr(self.session_memory, '_buffer'):
            for event in reversed(list(self.session_memory._buffer)):
                if event.get('type') == 'term' and event.get('exit_code', 0) != 0:
                    output = event.get('val', '')
                    cmd = event.get('cmd', '')
                    
                    # Extract error summary
                    error_summary = f"Command `{cmd}` failed"
                    
                    # Try to extract actual error message
                    error_patterns = [
                        r'Error[:\s]+(.+?)(?:\n|$)',
                        r'error[:\s]+(.+?)(?:\n|$)',
                        r'Exception[:\s]+(.+?)(?:\n|$)',
                        r'FAILED[:\s]+(.+?)(?:\n|$)',
                    ]
                    
                    for pattern in error_patterns:
                        match = re.search(pattern, output, re.IGNORECASE)
                        if match:
                            error_summary = match.group(1).strip()[:200]
                            break
                    
                    errors.append(error_summary)
                    
                    if len(errors) >= max_errors:
                        break
        
        return errors
    
    def query_rag(self, query: str) -> List[Dict[str, Any]]:
        """
        Query RAG engine for relevant code snippets.
        
        Args:
            query: Search query
            
        Returns:
            List of relevant snippets with file and content
        """
        # Try to get RAG engine
        if self._rag_engine is None:
            try:
                from rag_engine import get_rag_engine
                self._rag_engine = get_rag_engine(str(self.project_root))
            except Exception:
                return []
        
        try:
            # Query RAG - it returns a formatted string, parse it
            context_str = self._rag_engine.get_context_string(query)
            if not context_str:
                return []
            
            # Parse the context string into snippets
            snippets = []
            current_file = None
            current_content = []
            
            for line in context_str.split('\n'):
                if line.startswith('📄 ') or line.startswith('File: '):
                    if current_file and current_content:
                        snippets.append({
                            'file': current_file,
                            'content': '\n'.join(current_content)
                        })
                    current_file = line.replace('📄 ', '').replace('File: ', '').strip()
                    current_content = []
                else:
                    current_content.append(line)
            
            # Don't forget last snippet
            if current_file and current_content:
                snippets.append({
                    'file': current_file,
                    'content': '\n'.join(current_content)
                })
            
            return snippets[:5]  # Limit to 5 snippets
            
        except Exception:
            return []
    
    def _resolve_path(self, file_path: str) -> Path:
        """Resolve a file path relative to project root."""
        if os.path.isabs(file_path):
            return Path(file_path).resolve()
        return (self.project_root / file_path).resolve()
    
    def build_context(
        self,
        prompt: str,
        active_file: Optional[str] = None,
        cursor_line: Optional[int] = None,
        cursor_column: Optional[int] = None,
        include_structure: bool = False,
        include_rag: bool = True,
        max_tokens: int = 8000
    ) -> ContextVector:
        """
        Build a complete context vector for the current state.
        
        Args:
            prompt: User's prompt/request
            active_file: Currently open file path
            cursor_line: Cursor line number (1-indexed)
            cursor_column: Cursor column number
            include_structure: Include project structure
            include_rag: Query RAG for relevant snippets
            max_tokens: Maximum tokens for context
            
        Returns:
            ContextVector with all aggregated context
        """
        context = ContextVector(
            project_root=str(self.project_root),
            active_file=active_file,
            cursor_line=cursor_line,
            cursor_column=cursor_column
        )
        
        token_budget = max_tokens
        
        # 1. Project Rules (always include if present)
        rules = self.get_project_rules()
        if rules:
            context.project_rules = self._truncate_to_tokens(rules, 500)
            token_budget -= self._estimate_tokens(context.project_rules)
        
        # 2. Active File Content
        if active_file:
            content = self.get_active_file_content(active_file)
            if content:
                context.active_file_content = self._truncate_to_tokens(
                    content, 
                    min(self.MAX_ACTIVE_FILE_TOKENS, token_budget // 3)
                )
                
                # Get focused snippet around cursor
                if cursor_line is not None:
                    try:
                        cursor_line = int(cursor_line)
                        context.active_file_snippet = self.get_snippet_around_cursor(
                            content, cursor_line
                        )
                    except (ValueError, TypeError):
                        pass
                    token_budget -= self._estimate_tokens(context.active_file_snippet)
        
        # 3. Recent Errors
        context.recent_errors = self.get_recent_errors(max_errors=3)
        
        # 4. RAG Query
        if include_rag and token_budget > self.MAX_RAG_TOKENS:
            # Build query from prompt + active file
            rag_query = prompt
            if active_file:
                rag_query = f"{Path(active_file).stem} {prompt}"
            
            context.relevant_snippets = self.query_rag(rag_query)
            
            # Truncate snippets to fit budget
            for snippet in context.relevant_snippets:
                snippet['content'] = self._truncate_to_tokens(
                    snippet.get('content', ''),
                    self.MAX_SNIPPET_TOKENS
                )
        
        # 5. Project Structure (optional)
        if include_structure and token_budget > self.MAX_STRUCTURE_TOKENS:
            context.project_structure = self.get_project_structure()
        
        # Estimate total tokens
        context.token_estimate = self._estimate_tokens(context.to_prompt_section())
        
        return context
    
    def get_implicit_file(self, prompt: str) -> Optional[str]:
        """
        Infer which file the user is referring to from context.
        
        Uses active file if set, otherwise tries to match from prompt.
        
        Args:
            prompt: User's prompt
            
        Returns:
            Inferred file path, or None
        """
        # Common file patterns in prompts
        file_patterns = [
            r'(?:in|to|from|edit|modify|update|fix)\s+[`"\']?(\S+\.\w+)[`"\']?',
            r'[`"\'](\S+\.\w+)[`"\']',
            r'(\w+\.\w+)\s+(?:file|module|component)',
        ]
        
        for pattern in file_patterns:
            match = re.search(pattern, prompt, re.IGNORECASE)
            if match:
                potential_file = match.group(1)
                # Verify file exists
                resolved = self._resolve_path(potential_file)
                if resolved.exists():
                    return str(resolved.relative_to(self.project_root))
        
        return None


# Factory function
def create_context_aggregator(
    project_root: str,
    session_memory: Optional[SessionMemory] = None
) -> ContextAggregator:
    """Create a new ContextAggregator instance."""
    return ContextAggregator(
        project_root=project_root,
        session_memory=session_memory
    )


def build_system_prompt(
    workspace_path: str,
    base_prompt: str,
    chat_file: str = "default.json",
    user_prompt: str = "",
    *,
    exclude_artifact_paths: Optional[List[str]] = None,
    injection_report_out: Optional[dict] = None,
) -> str:
    """
    Inject Project Identity (Soul) into the system prompt.
    Layer 1 of Phase Ghost.
    
    GHOST-9: chat_file param for per-chat WorkingMemory isolation.
    PHASE 35: user_prompt param for smart artifact injection.
    PHASE 3: exclude_artifact_paths param to prevent same-turn artifact re-injection.
    PHASE 10: injection_report_out param populated with hashes + token counts for diff.
    """
    from server.engine.soul import SoulLoader
    
    loader = SoulLoader(workspace_path)
    soul_block = loader.get_prompt_block()
    
    # Layer 3: Working Memory (Frontal Cortex)
    # GHOST-9: Pass chat_file for per-chat isolation
    try:
        from server.engine.working_memory import WorkingMemory
        wm = WorkingMemory(workspace_path, chat_file=chat_file)
        wm_block = wm.to_injection_block()
    except Exception as e:
        print(f"⚠️ [Ghost] Failed to load WorkingMemory: {e}")
        wm_block = ""
    
    # PHASE 35: Smart Artifact Injection
    # PHASE 3: Pass exclude_paths to prevent same-turn re-injection
    artifact_block = ""
    try:
        from server.engine.artifacts import get_artifact_manager
        import hashlib
        from pathlib import Path
        # PHASE 35.7 FIX: Use correct chat_id format with hash suffix
        # Must match tools.py _get_chat_id() algorithm for artifact directory lookup
        base_name = Path(chat_file).stem
        safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', base_name) or "default"
        hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
        chat_id = f"{safe_name}_{hash_suffix}"
        artifact_mgr = get_artifact_manager(workspace_path, chat_id)
        # PHASE 3: Convert list to set for exclusion filtering
        exclude_set = set(exclude_artifact_paths) if exclude_artifact_paths else None
        artifact_block = artifact_mgr.get_injection_context(prompt=user_prompt, exclude_paths=exclude_set)
    except Exception as e:
        print(f"⚠️ [Phase35] Failed to load Artifacts: {e}")
        
    # Observability Log
    soul_status = "Yes" if soul_block else "No"
    wm_items = len(wm.state['files_edited']) + len(wm.state['decisions']) if wm_block else 0
    artifact_status = "Yes" if artifact_block else "No"
    print(f"🧠 [Ghost] Injected: Soul({soul_status}) | Memory({wm_items} items) | Artifacts({artifact_status})")

    # Phase 10: Populate injection report with hashes + token counts (no full text)
    if injection_report_out is not None:
        try:
            import hashlib as _hashlib
            from server.engine.token_counter import estimate_tokens as _est

            def _hash(text: str) -> str:
                return _hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest() if text else ""

            injection_report_out['soul'] = {
                'sha256': _hash(soul_block),
                'tokens_est': _est(soul_block) if soul_block else 0,
            }
            injection_report_out['working_memory'] = {
                'sha256': _hash(wm_block),
                'tokens_est': _est(wm_block) if wm_block else 0,
            }
            injection_report_out['artifacts'] = {
                'sha256': _hash(artifact_block),
                'tokens_est': _est(artifact_block) if artifact_block else 0,
            }
        except Exception as e:
            print(f"⚠️ [Phase 10] Injection report failed (non-fatal): {e}")

    parts = []
    if soul_block: parts.append(soul_block)
    if wm_block: parts.append(wm_block)
    if artifact_block: parts.append(artifact_block)
    parts.append(base_prompt)
    
    return "\n".join(parts)
