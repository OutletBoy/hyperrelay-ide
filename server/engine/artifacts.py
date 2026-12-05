"""
PHASE 35: Artifact Manager
Handles smart artifact injection, naming, and hierarchy.

Antigravity-style artifact system for AI context awareness.
"""

import os
import re
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


@dataclass
class Artifact:
    """Represents a single artifact file."""
    path: str                    # Relative path from project root
    filename: str                # Just the filename
    type: str                    # 'task', 'plan', 'walkthrough', 'document'
    title: str                   # Extracted title from content
    content: str                 # Full file content
    is_primary: bool = False     # Is this the primary artifact of its type?
    parent: Optional[str] = None # Parent artifact path (for nesting)
    modified: Optional[datetime] = None
    token_estimate: int = 0
    
    def to_context_block(self) -> str:
        """Format artifact for AI context injection."""
        header = f"[ARTIFACT:{self.type.upper()}] {self.filename}"
        if self.is_primary:
            header += " (PRIMARY)"
        if self.parent:
            header += f" (child of {self.parent})"
        
        return f"""
<artifact type="{self.type}" path="{self.path}" primary="{self.is_primary}">
{self.content}
</artifact>
""".strip()


class ArtifactManager:
    """
    Manages artifact discovery, injection, and creation.
    
    Smart Features:
    - Auto-discovers artifacts in .pinpals/{chat_id}/
    - Determines which artifacts to inject based on context
    - Handles naming conventions to prevent AI confusion
    - Supports nested artifacts (sub-tasks, sub-plans)
    """
    
    # Artifact type detection patterns
    TYPE_PATTERNS = {
        'task': re.compile(r'^task(-[\w-]+)?\.md$'),
        'plan': re.compile(r'^plan(-[\w-]+)?\.md$'),
        'walkthrough': re.compile(r'^walkthrough(-[\w-]+)?\.md$'),
    }
    
    # Maximum tokens to inject for artifacts (4000 = ~16KB, enough for multi-page plans)
    MAX_ARTIFACT_TOKENS = 4000
    CHARS_PER_TOKEN = 4  # Rough estimate
    
    def __init__(self, project_root: str, chat_id: str):
        self.project_root = Path(project_root)
        self.chat_id = chat_id
        self.artifacts_dir = self.project_root / ".pinpals" / chat_id
        self._cache: Dict[str, Artifact] = {}
        self._last_scan: Optional[datetime] = None
    
    def scan_artifacts(self, force: bool = False) -> List[Artifact]:
        """
        Scan the artifacts directory and return all discovered artifacts.
        
        Args:
            force: Force rescan even if cache is fresh
            
        Returns:
            List of Artifact objects
        """
        # Check cache freshness (rescan every 5 seconds)
        if not force and self._last_scan:
            age = (datetime.now() - self._last_scan).total_seconds()
            if age < 5 and self._cache:
                return list(self._cache.values())
        
        self._cache.clear()
        
        if not self.artifacts_dir.exists():
            return []
        
        for file_path in self.artifacts_dir.glob("*.md"):
            artifact = self._parse_artifact(file_path)
            if artifact:
                self._cache[artifact.path] = artifact
        
        self._last_scan = datetime.now()
        return list(self._cache.values())
    
    def _parse_artifact(self, file_path: Path) -> Optional[Artifact]:
        """Parse a single artifact file."""
        try:
            content = file_path.read_text(encoding='utf-8')
            filename = file_path.name
            relative_path = str(file_path.relative_to(self.project_root))

            # Determine type
            # Prefer YAML frontmatter (artifact: task|plan|walkthrough) when present.
            artifact_type = None
            lines = content.splitlines()
            if lines and lines[0].strip() == '---':
                end_idx = None
                for i in range(1, min(len(lines), 64)):
                    if lines[i].strip() == '---':
                        end_idx = i
                        break
                if end_idx:
                    for j in range(1, end_idx):
                        if ':' not in lines[j]:
                            continue
                        key, val = lines[j].split(':', 1)
                        if key.strip().lower() == 'artifact':
                            candidate = val.strip().lower()
                            if candidate in self.TYPE_PATTERNS:
                                artifact_type = candidate
                            break

            # Fallback to filename patterns
            if not artifact_type:
                artifact_type = 'document'
                for type_name, pattern in self.TYPE_PATTERNS.items():
                    if pattern.match(filename):
                        artifact_type = type_name
                        break
            
            # Extract title (first # heading)
            title_match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
            title = title_match.group(1) if title_match else filename
            
            # Check for PRIMARY marker
            is_primary = '<!-- PRIMARY -->' in content or filename in ('task.md', 'plan.md', 'walkthrough.md')
            
            # Check for PARENT marker
            parent_match = re.search(r'<!--\s*PARENT:\s*(.+?)\s*-->', content)
            parent = parent_match.group(1).strip() if parent_match else None
            
            # Get modification time
            stat = file_path.stat()
            modified = datetime.fromtimestamp(stat.st_mtime)
            
            # Estimate tokens
            token_estimate = len(content) // self.CHARS_PER_TOKEN
            
            return Artifact(
                path=relative_path.replace('\\', '/'),
                filename=filename,
                type=artifact_type,
                title=title,
                content=content,
                is_primary=is_primary,
                parent=parent,
                modified=modified,
                token_estimate=token_estimate
            )
        except Exception as e:
            print(f"[ArtifactManager] Failed to parse {file_path}: {e}")
            return None
    
    def get_injection_context(
        self,
        prompt: str = "",
        max_tokens: int = None,
        *,
        exclude_paths: Optional[set] = None
    ) -> str:
        """
        Get artifact context to inject into AI prompt.
        
        Smart injection logic (Antigravity-style):
        1. ALWAYS inject ALL artifacts up to token budget
        2. Prioritize: PRIMARY > task > plan > walkthrough > document
        3. Within same priority, sort by recency (most recent first)
        4. If over budget, summarize lower-priority artifacts
        5. Prompt mentions can BOOST priority but don't filter
        
        PHASE 3: exclude_paths filters out artifacts created/updated this turn
        to prevent same-turn re-injection (self-echo prevention).
        
        Args:
            prompt: User's prompt (can boost artifact priority)
            max_tokens: Override default token budget
            exclude_paths: Set of paths to exclude (Phase 3 same-turn filter)
            
        Returns:
            Formatted context string for injection
        """
        max_tokens = max_tokens or self.MAX_ARTIFACT_TOKENS
        artifacts = self.scan_artifacts()
        
        if not artifacts:
            return ""
        
        # ════════════════════════════════════════════════════════════════════════════
        # PHASE 3: FILTER OUT EXCLUDED ARTIFACTS (Same-Turn Re-injection Prevention)
        # ════════════════════════════════════════════════════════════════════════════
        # Filter happens BEFORE priority sorting to ensure excluded artifacts don't
        # affect token budget calculations.
        # ════════════════════════════════════════════════════════════════════════════
        if exclude_paths:
            # Normalize exclude_paths to forward-slash format for comparison
            normalized_excludes = {p.replace('\\', '/') for p in exclude_paths}
            original_count = len(artifacts)
            artifacts = [
                a for a in artifacts
                if a.path.replace('\\', '/') not in normalized_excludes
            ]
            excluded_count = original_count - len(artifacts)
            if excluded_count > 0:
                print(f"[Phase 3] Excluded {excluded_count} artifact(s) from injection (same-turn filter)")
        
        if not artifacts:
            return ""
        
        # Priority scoring: lower = more important
        def priority_score(a: Artifact) -> tuple:
            # Primary artifacts always first
            primary_score = 0 if a.is_primary else 1
            
            # Type importance: task > plan > walkthrough > document
            type_score = {'task': 0, 'plan': 1, 'walkthrough': 2, 'document': 3}.get(a.type, 4)
            
            # Boost if mentioned in prompt (move up in priority)
            mention_boost = 0
            if prompt and self._is_mentioned_in_prompt(a, prompt):
                mention_boost = -1  # Negative = higher priority
            
            # Recency: newer = higher priority (negative timestamp)
            recency_score = -a.modified.timestamp() if a.modified else 0
            
            return (primary_score, type_score + mention_boost, recency_score)
        
        sorted_artifacts = sorted(artifacts, key=priority_score)
        
        # Build injection context - include ALL artifacts up to budget
        context_parts = []
        tokens_used = 0
        skipped_artifacts = []
        
        for artifact in sorted_artifacts:
            # Check token budget
            if tokens_used + artifact.token_estimate > max_tokens:
                # Save for potential summarization
                skipped_artifacts.append(artifact)
                continue
            
            context_parts.append(artifact.to_context_block())
            tokens_used += artifact.token_estimate
        
        # Try to summarize skipped artifacts if we have budget left
        for artifact in skipped_artifacts:
            remaining_budget = max_tokens - tokens_used
            if remaining_budget < 100:
                break
            summary = self._summarize_artifact(artifact, remaining_budget)
            if summary:
                context_parts.append(summary)
                tokens_used += len(summary) // self.CHARS_PER_TOKEN
        
        if not context_parts:
            return ""
        
        total_count = len(artifacts)
        loaded_count = len(context_parts)
        header = f"<!-- ARTIFACTS: {loaded_count}/{total_count} loaded ({tokens_used} tokens) -->"
        return f"{header}\n" + "\n\n".join(context_parts)
    
    def _is_mentioned_in_prompt(self, artifact: Artifact, prompt: str) -> bool:
        """Check if artifact is mentioned or relevant to the prompt."""
        prompt_lower = prompt.lower()
        
        # Check filename mention
        if artifact.filename.lower().replace('.md', '') in prompt_lower:
            return True
        
        # Check title mention
        if artifact.title.lower() in prompt_lower:
            return True
        
        # Check type mention
        type_keywords = {
            'task': ['task', 'todo', 'checklist', 'items'],
            'plan': ['plan', 'implementation', 'design'],
            'walkthrough': ['walkthrough', 'guide', 'steps', 'tutorial']
        }
        
        for keyword in type_keywords.get(artifact.type, []):
            if keyword in prompt_lower:
                return True
        
        return False
    
    def _summarize_artifact(self, artifact: Artifact, max_tokens: int) -> Optional[str]:
        """Create a brief summary of an artifact when full content won't fit."""
        if max_tokens < 50:
            return None
        
        max_chars = max_tokens * self.CHARS_PER_TOKEN
        
        # Extract just the title and first few checkboxes/items
        lines = artifact.content.split('\n')
        summary_lines = []
        char_count = 0
        
        for line in lines:
            if char_count + len(line) > max_chars - 50:  # Reserve space for wrapper
                break
            if line.startswith('#') or line.startswith('- ['):
                summary_lines.append(line)
                char_count += len(line) + 1
        
        if not summary_lines:
            return None
        
        return f"""<artifact type="{artifact.type}" path="{artifact.path}" summary="true">
{chr(10).join(summary_lines)}
<!-- ... truncated for token budget -->
</artifact>"""
    
    def suggest_artifact_name(self, artifact_type: str, context: str = "") -> str:
        """
        Suggest a unique, descriptive name for a new artifact.
        
        Args:
            artifact_type: 'task', 'plan', or 'walkthrough'
            context: Description to derive slug from
            
        Returns:
            Suggested filename (e.g., 'task-user-auth.md')
        """
        existing = self.scan_artifacts()
        existing_names = {a.filename for a in existing}

        # Professional naming policy:
        # - Always suggest descriptive, non-generic names (e.g. task-tiktaks-tic-tac-toe.md)
        # - Do NOT auto-suggest task.md/plan.md/walkthrough.md for new artifacts.
        #   (Legacy files may still exist and will be recognized by TYPE_PATTERNS.)

        # Generate slug from context
        if context:
            slug = re.sub(r'[^a-z0-9]+', '-', context.lower())
            slug = slug.strip('-')[:30]  # Max 30 chars
            if slug:
                suggested = f"{artifact_type}-{slug}.md"
                if suggested not in existing_names:
                    return suggested

        # Fallback: numbered suffix (start at 1)
        counter = 1
        while f"{artifact_type}-{counter}.md" in existing_names:
            counter += 1

        return f"{artifact_type}-{counter}.md"
    
    def get_artifact(self, filename: str) -> Optional[Artifact]:
        """Get a specific artifact by filename."""
        self.scan_artifacts()
        for artifact in self._cache.values():
            if artifact.filename == filename:
                return artifact
        return None
    
    def list_artifacts_for_ui(self) -> List[Dict[str, Any]]:
        """
        Get artifact list formatted for UI display.
        
        Returns:
            List of dicts with path, filename, type, title, is_primary
        """
        artifacts = self.scan_artifacts()
        return [
            {
                'path': a.path,
                'filename': a.filename,
                'type': a.type,
                'title': a.title,
                'is_primary': a.is_primary,
                'parent': a.parent,
                'modified': a.modified.isoformat() if a.modified else None
            }
            for a in sorted(artifacts, key=lambda x: (not x.is_primary, x.type, x.filename))
        ]


def get_artifact_manager(project_root: str, chat_id: str) -> ArtifactManager:
    """Factory function to get an ArtifactManager instance."""
    return ArtifactManager(project_root, chat_id)


# ════════════════════════════════════════════════════════════════════════════════
# T1.1: ARTIFACT REGISTRY
# Authoritative artifact index for a single chat. Provides stable UUID-based
# identity so artifacts can be resolved unambiguously by ID, title, or type.
# Eliminates the ARTIFACT_AMBIGUOUS error class entirely.
# ════════════════════════════════════════════════════════════════════════════════

import json
import secrets
import tempfile


# All recognized artifact types (existing + T1.1 new types)
ARTIFACT_TYPES = frozenset({
    'task', 'plan', 'walkthrough',   # Existing
    'code', 'html', 'svg', 'mermaid', # T1.1 new
    'document',                        # Catch-all for unrecognized
})


@dataclass
class ArtifactRegistryEntry:
    """A single entry in the artifact registry."""
    id: str              # 8-char hex (short, LLM-friendly)
    type: str            # task, plan, walkthrough, code, html, svg, mermaid, document
    title: str           # Human-readable title (stored verbatim, no truncation)
    filename: str        # On-disk filename (e.g., task-auth-refactor.md)
    created: str         # ISO 8601 datetime
    modified: str        # ISO 8601 datetime

    def to_dict(self) -> Dict[str, str]:
        return {
            'id': self.id,
            'type': self.type,
            'title': self.title,
            'filename': self.filename,
            'created': self.created,
            'modified': self.modified,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ArtifactRegistryEntry':
        return cls(
            id=str(data.get('id', '')),
            type=str(data.get('type', 'document')),
            title=str(data.get('title', '')),
            filename=str(data.get('filename', '')),
            created=str(data.get('created', '')),
            modified=str(data.get('modified', '')),
        )


class ArtifactRegistry:
    """
    Authoritative artifact index for a single chat.

    Provides O(1) lookup by ID, normalized title matching, and type-based
    most-recent resolution. Falls back gracefully to glob-based discovery
    when the registry file is missing or corrupt.

    File: .pinpals/{chat_id}/.artifact-registry.json

    Thread Safety:
        Atomic writes via temp file + os.replace(). Last writer wins.
        Acceptable because artifact operations are sequential per-chat.
    """

    REGISTRY_FILENAME = '.artifact-registry.json'
    REGISTRY_VERSION = 1

    def __init__(self, chat_dir: Path):
        self.chat_dir = chat_dir
        self.registry_path = chat_dir / self.REGISTRY_FILENAME
        self._entries: Dict[str, ArtifactRegistryEntry] = {}
        self._dirty = False
        self._loaded = False

    # ── Public API ──────────────────────────────────────────────────────

    def register(self, artifact_type: str, title: str, filename: str) -> str:
        """
        Register a new artifact. Returns its unique 8-char hex ID.

        Args:
            artifact_type: One of ARTIFACT_TYPES
            title: Human-readable title (stored verbatim)
            filename: On-disk filename (e.g., task-auth-refactor.md)

        Returns:
            8-character hex ID string
        """
        self._ensure_loaded()

        # Dedup: if an entry for this filename already exists (e.g. from
        # auto-migration), update it in-place instead of creating a duplicate.
        existing = self.find_by_filename(filename)
        if existing:
            existing.type = artifact_type if artifact_type in ARTIFACT_TYPES else 'document'
            existing.title = title
            existing.modified = datetime.now().isoformat()
            self._dirty = True
            self._save()
            return existing.id

        artifact_id = self._generate_id()
        now = datetime.now().isoformat()

        entry = ArtifactRegistryEntry(
            id=artifact_id,
            type=artifact_type if artifact_type in ARTIFACT_TYPES else 'document',
            title=title,
            filename=filename,
            created=now,
            modified=now,
        )
        self._entries[artifact_id] = entry
        self._dirty = True
        self._save()
        return artifact_id

    def resolve(
        self,
        *,
        id: Optional[str] = None,
        title: Optional[str] = None,
        artifact_type: Optional[str] = None,
    ) -> Optional[ArtifactRegistryEntry]:
        """
        Resolve an artifact by ID, title, or type (most-recent).

        Priority:
            1. Exact ID match (O(1))
            2. Normalized title match (optionally scoped by type)
            3. Most-recently-modified entry of the given type

        Returns:
            ArtifactRegistryEntry or None
        """
        self._ensure_loaded()

        # Priority 1: Direct ID lookup
        if id:
            entry = self._entries.get(id)
            if entry:
                # Verify file still exists
                if (self.chat_dir / entry.filename).exists():
                    return entry
                else:
                    # Stale entry — file was deleted outside HyperRelay
                    print(f"[ArtifactRegistry] Pruning stale entry {id}: file {entry.filename} missing")
                    del self._entries[id]
                    self._dirty = True
                    self._save()
                    return None
            return None

        # Priority 2: Title match (normalized)
        if title:
            normalized_want = self._normalize_title(title)
            candidates = []
            for entry in self._entries.values():
                if self._normalize_title(entry.title) == normalized_want:
                    if artifact_type and entry.type != artifact_type:
                        continue
                    # Verify file exists
                    if (self.chat_dir / entry.filename).exists():
                        candidates.append(entry)
            if len(candidates) == 1:
                return candidates[0]
            if len(candidates) > 1:
                # Multiple title matches — pick most recently modified
                return max(candidates, key=lambda e: e.modified)

        # Priority 3: Type-based most-recent
        if artifact_type:
            type_entries = [
                e for e in self._entries.values()
                if e.type == artifact_type and (self.chat_dir / e.filename).exists()
            ]
            if type_entries:
                return max(type_entries, key=lambda e: e.modified)

        return None

    def update_modified(self, artifact_id: str) -> None:
        """Touch the modified timestamp for an artifact."""
        self._ensure_loaded()
        entry = self._entries.get(artifact_id)
        if entry:
            entry.modified = datetime.now().isoformat()
            self._dirty = True
            self._save()

    def get_all(self) -> List[ArtifactRegistryEntry]:
        """Return all registry entries (for list_artifacts)."""
        self._ensure_loaded()
        return list(self._entries.values())

    def find_by_filename(self, filename: str) -> Optional[ArtifactRegistryEntry]:
        """Find a registry entry by its filename."""
        self._ensure_loaded()
        for entry in self._entries.values():
            if entry.filename == filename:
                return entry
        return None

    def remove(self, artifact_id: str) -> None:
        """Remove an entry from the registry."""
        self._ensure_loaded()
        if artifact_id in self._entries:
            del self._entries[artifact_id]
            self._dirty = True
            self._save()

    def migrate_existing(self) -> int:
        """
        One-time migration: scan existing .md files and register any
        that are not already in the registry.

        Returns:
            Number of newly registered artifacts
        """
        self._ensure_loaded()

        if not self.chat_dir.exists():
            return 0

        registered = 0
        existing_filenames = {e.filename for e in self._entries.values()}

        for md_file in self.chat_dir.glob('*.md'):
            if md_file.name in existing_filenames:
                continue

            # Determine type from filename or frontmatter
            artifact_type = self._detect_type_from_file(md_file)
            title = self._extract_title_from_file(md_file)

            now = datetime.now().isoformat()
            try:
                file_mtime = datetime.fromtimestamp(md_file.stat().st_mtime).isoformat()
            except Exception:
                file_mtime = now

            artifact_id = self._generate_id()
            entry = ArtifactRegistryEntry(
                id=artifact_id,
                type=artifact_type,
                title=title,
                filename=md_file.name,
                created=file_mtime,
                modified=file_mtime,
            )
            self._entries[artifact_id] = entry
            registered += 1

        if registered > 0:
            self._dirty = True
            self._save()
            print(f"[ArtifactRegistry] Migrated {registered} existing artifact(s) into registry")

        return registered

    # ── Private helpers ─────────────────────────────────────────────────

    def _ensure_loaded(self) -> None:
        """Load registry from disk on first access."""
        if self._loaded:
            return
        self._load()
        self._loaded = True

    def _load(self) -> None:
        """Load registry from JSON file. Rebuilds from disk on corruption."""
        self._entries.clear()

        if not self.registry_path.exists():
            # First boot or registry was deleted — migrate existing files
            self._loaded = True  # Prevent recursion in migrate_existing
            self.migrate_existing()
            return

        try:
            raw = self.registry_path.read_text(encoding='utf-8')
            data = json.loads(raw)

            if not isinstance(data, dict) or 'artifacts' not in data:
                raise ValueError("Invalid registry structure")

            artifacts_dict = data.get('artifacts', {})
            if not isinstance(artifacts_dict, dict):
                raise ValueError("artifacts is not a dict")

            for art_id, art_data in artifacts_dict.items():
                if not isinstance(art_data, dict):
                    continue
                self._entries[art_id] = ArtifactRegistryEntry.from_dict(art_data)

        except (json.JSONDecodeError, ValueError, KeyError, TypeError) as e:
            print(f"[ArtifactRegistry] Corrupt registry at {self.registry_path}: {e}")
            print(f"[ArtifactRegistry] Deleting corrupt file and rebuilding from disk scan...")
            try:
                self.registry_path.unlink(missing_ok=True)
            except Exception:
                pass
            self._entries.clear()
            self._loaded = True  # Prevent recursion
            self.migrate_existing()

    def _save(self) -> None:
        """Atomically write registry to disk (temp file + rename)."""
        if not self._dirty:
            return

        self.chat_dir.mkdir(parents=True, exist_ok=True)

        data = {
            'version': self.REGISTRY_VERSION,
            'artifacts': {
                art_id: entry.to_dict()
                for art_id, entry in self._entries.items()
            }
        }

        json_str = json.dumps(data, indent=2, ensure_ascii=False)

        # Atomic write: write to temp file in same directory, then rename
        try:
            fd, tmp_path = tempfile.mkstemp(
                dir=str(self.chat_dir),
                prefix='.registry-',
                suffix='.tmp'
            )
            try:
                os.write(fd, json_str.encode('utf-8'))
            finally:
                os.close(fd)

            # os.replace is atomic on all platforms (POSIX rename, Windows MoveFileEx)
            os.replace(tmp_path, str(self.registry_path))
            self._dirty = False
        except Exception as e:
            print(f"[ArtifactRegistry] Failed to save registry: {e}")
            # Clean up temp file if it exists
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except Exception:
                pass

    def _generate_id(self) -> str:
        """Generate a unique 8-character hex ID."""
        for _ in range(100):  # Collision guard (near-impossible with 32-bit space)
            candidate = secrets.token_hex(4)  # 8 hex chars
            if candidate not in self._entries:
                return candidate
        # Fallback: longer ID (astronomically unlikely path)
        return secrets.token_hex(8)

    @staticmethod
    def _normalize_title(title: str) -> str:
        """Normalize title for comparison: lowercase, collapse whitespace/dashes."""
        t = title.strip().lower()
        t = t.replace('\u2013', '-').replace('\u2014', '-').replace('\u2212', '-')
        t = re.sub(r'[\s\-]+', ' ', t).strip()
        return t

    @staticmethod
    def _detect_type_from_file(file_path: Path) -> str:
        """Detect artifact type from frontmatter or filename patterns."""
        try:
            content = file_path.read_text(encoding='utf-8', errors='replace')
            lines = content.splitlines()
            if lines and lines[0].strip() == '---':
                for i in range(1, min(len(lines), 64)):
                    if lines[i].strip() == '---':
                        break
                    if ':' in lines[i]:
                        key, val = lines[i].split(':', 1)
                        if key.strip().lower() == 'artifact':
                            candidate = val.strip().lower()
                            if candidate in ARTIFACT_TYPES:
                                return candidate
        except Exception:
            pass

        # Filename-based detection
        name = file_path.name.lower()
        for type_name in ('task', 'plan', 'walkthrough', 'code', 'html', 'svg', 'mermaid'):
            if name.startswith(f'{type_name}-') or name.startswith(f'{type_name}_') or name == f'{type_name}.md':
                return type_name

        return 'document'

    @staticmethod
    def _extract_title_from_file(file_path: Path) -> str:
        """Extract title from first markdown heading in file."""
        try:
            content = file_path.read_text(encoding='utf-8', errors='replace')
            match = re.search(r'^#\s+(.+)$', content, re.MULTILINE)
            if match:
                heading = match.group(1).strip()
                # Support "# Implementation Plan: <title>" style
                colon_match = re.match(r'^[^:]{2,}:\s*(.+)$', heading)
                if colon_match:
                    return colon_match.group(1).strip()
                return heading
        except Exception:
            pass
        return file_path.stem  # filename without extension as fallback


def get_artifact_registry(chat_dir: Path) -> ArtifactRegistry:
    """Factory function to get an ArtifactRegistry for a chat directory."""
    return ArtifactRegistry(chat_dir)
