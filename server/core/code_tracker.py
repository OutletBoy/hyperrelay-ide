"""
Code Interaction Tracker for HyperRelay
========================================
Tracks which files the AI has viewed and edited within a session.
Injects this history into prompts so the AI knows its own actions.

Fixes the "did I patch?" confusion where AI patches a file then 
immediately wonders if it patched it.

Author: HyperRelay Architect
Phase: 9 (Antigravity Parity - Step 9.4)
"""

from typing import Dict, List, Optional, Any
from datetime import datetime
from pydantic import BaseModel, Field
from dataclasses import dataclass
import hashlib
import os


class EditedFileInfo(BaseModel):
    """Record of a file edit operation."""
    path: str = Field(..., description="Relative path to the edited file")
    lines_modified: str = Field(default="", description="Lines that were modified, e.g., '35-40'")
    edit_summary: str = Field(..., description="Human-readable summary of the change")
    timestamp: datetime = Field(default_factory=datetime.now)
    tool_call_id: Optional[str] = Field(default=None, description="ID of the tool call that made this edit")
    tool_name: str = Field(default="patch_file", description="The tool used (patch_file or write_file)")


class ViewedFileInfo(BaseModel):
    """Record of a file view operation with staleness detection."""
    path: str = Field(..., description="Relative path to the viewed file")
    lines_viewed: str = Field(default="full file", description="Lines that were viewed, e.g., '1-100'")
    learnings: str = Field(default="", description="Key learnings from viewing this file")
    content_hash: str = Field(..., description="MD5 hash of file content for staleness detection")
    timestamp: datetime = Field(default_factory=datetime.now)
    char_count: int = Field(default=0, description="Character count of the viewed content")


@dataclass
class VFSCacheEntry:
    """
    Entry in the VFS Shadow Cache.
    Stores file content with metadata for staleness detection.
    
    Phase 9.4.2: Eliminates Write-Read Loops
    """
    content: str
    mtime: float
    size: int


class CodeInteractionTracker:
    """
    Tracks file interactions (edits and views) within an agent session.
    
    Usage:
        tracker = CodeInteractionTracker(session_id="abc123")
        
        # After successful patch_file
        tracker.track_edit(
            path="grid.html",
            summary="Changed Box 2 to include 'Gemini 3 Pro'"
        )
        
        # After successful read_file
        tracker.track_view(
            path="grid.html",
            content="<html>..."
        )
        
        # Inject into prompt
        xml_block = tracker.to_xml()
    """
    
    # Maximum entries to prevent token bloat
    MAX_EDITS = 10
    MAX_VIEWS = 10
    
    # VFS Shadow Cache limits (Phase 9.4.2)
    VFS_MAX_FILE_SIZE = 100 * 1024  # 100KB per file
    VFS_MAX_ENTRIES = 20            # LRU limit
    
    def __init__(self, session_id: str, project_root: Optional[str] = None):
        self.session_id = session_id
        self.project_root = project_root  # Phase 9.4.3: For relative path resolution
        self.edited_files: Dict[str, EditedFileInfo] = {}
        self.viewed_files: Dict[str, ViewedFileInfo] = {}
        self._edit_order: List[str] = []  # Track insertion order for LRU
        self._view_order: List[str] = []
        
        # VFS Shadow Cache (Phase 9.4.2)
        self._vfs_cache: Dict[str, VFSCacheEntry] = {}
        self._vfs_order: List[str] = []  # LRU order tracking

    def _dedupe_order(self, items: List[str]) -> List[str]:
        seen = set()
        out: List[str] = []
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            out.append(item)
        return out
    
    def track_edit(
        self,
        path: str,
        summary: str,
        lines_modified: str = "",
        tool_call_id: Optional[str] = None,
        tool_name: str = "patch_file"
    ) -> None:
        """
        Track a file edit operation.
        
        Called after successful patch_file or write_file executions.
        
        Args:
            path: Relative path to the edited file
            summary: Human-readable description of what was changed
            lines_modified: Optional line range string (e.g., "35-40")
            tool_call_id: Optional ID of the tool call
            tool_name: The tool used (patch_file or write_file)
        """
        # Remove old entry if exists (to update order)
        if path in self.edited_files:
            if path in self._edit_order:
                self._edit_order.remove(path)
        
        # Create new edit record
        self.edited_files[path] = EditedFileInfo(
            path=path,
            lines_modified=lines_modified,
            edit_summary=summary,
            tool_call_id=tool_call_id,
            tool_name=tool_name
        )
        self._edit_order.append(path)
        
        # Enforce LRU limit
        while len(self._edit_order) > self.MAX_EDITS:
            oldest = self._edit_order.pop(0)
            self.edited_files.pop(oldest, None)
        
        print(f"📝 [Tracker] Recorded edit: {path} - {summary[:50]}...")
    
    def track_view(
        self,
        path: str,
        content: str,
        lines_viewed: str = "full file",
        learnings: str = ""
    ) -> bool:
        """
        Track a file view operation.
        
        Returns True if this is a fresh view, False if file was recently viewed
        with identical content (staleness check).
        
        Args:
            path: Relative path to the viewed file
            content: The file content that was read
            lines_viewed: Optional line range string
            learnings: Optional key takeaways from viewing
            
        Returns:
            True if new/changed content, False if stale (same content)
        """
        content_hash = hashlib.md5(content.encode('utf-8')).hexdigest()
        
        # Check for staleness
        if path in self.viewed_files:
            existing = self.viewed_files[path]
            if existing.content_hash == content_hash:
                print(f"👁️ [Tracker] Stale view detected: {path} (unchanged)")
                return False
            # Remove from order for update
            if path in self._view_order:
                self._view_order.remove(path)
        
        # Create new view record
        self.viewed_files[path] = ViewedFileInfo(
            path=path,
            lines_viewed=lines_viewed,
            learnings=learnings,
            content_hash=content_hash,
            char_count=len(content)
        )
        self._view_order.append(path)
        
        # Enforce LRU limit
        while len(self._view_order) > self.MAX_VIEWS:
            oldest = self._view_order.pop(0)
            self.viewed_files.pop(oldest, None)
        
        print(f"👁️ [Tracker] Recorded view: {path} ({len(content)} chars)")
        return True
    
    def is_stale(self, path: str, current_content: str) -> bool:
        """
        Check if a previously viewed file has changed.
        
        Args:
            path: File path to check
            current_content: Current content of the file
            
        Returns:
            True if file has changed since last view, False otherwise
        """
        if path not in self.viewed_files:
            return False  # Never viewed, not stale
        
        current_hash = hashlib.md5(current_content.encode('utf-8')).hexdigest()
        return current_hash != self.viewed_files[path].content_hash
    
    def get_edit_summary(self, path: str) -> Optional[str]:
        """Get the edit summary for a specific file, if it was edited."""
        if path in self.edited_files:
            return self.edited_files[path].edit_summary
        return None
    
    def to_xml(self) -> str:
        """
        Generate XML block for prompt injection.
        
        Returns Antigravity-compatible format:
        <CODE_INTERACTION_SUMMARY>
          <edited_file>...</edited_file>
          <viewed_file>...</viewed_file>
        </CODE_INTERACTION_SUMMARY>
        """
        if not self.edited_files and not self.viewed_files:
            return ""
        
        lines = ["<CODE_INTERACTION_SUMMARY>"]
        
        # Add edited files (most recent first)
        missing_edit_paths: List[str] = []
        for path in reversed(self._edit_order):
            info = self.edited_files.get(path)
            if not info:
                missing_edit_paths.append(path)
                continue
            lines.append(f"<edited_file>")
            lines.append(f"  <target_file>{info.path}</target_file>")
            if info.lines_modified:
                lines.append(f"  <lines_modified>{info.lines_modified}</lines_modified>")
            lines.append(f"  <edit_summary>{info.edit_summary}</edit_summary>")
            lines.append(f"</edited_file>")
        
        # Add viewed files (most recent first)
        missing_view_paths: List[str] = []
        for path in reversed(self._view_order):
            info = self.viewed_files.get(path)
            if not info:
                missing_view_paths.append(path)
                continue
            lines.append(f"<viewed_file>")
            lines.append(f"  <absolute_path>{info.path}</absolute_path>")
            lines.append(f"  <lines_viewed>{info.lines_viewed}</lines_viewed>")
            if info.learnings:
                lines.append(f"  <learnings>{info.learnings}</learnings>")
            lines.append(f"</viewed_file>")

        if missing_edit_paths:
            print(f"⚠️ [Tracker] Dropping {len(missing_edit_paths)} stale edit order entries (missing dict keys)")
            self._edit_order = [p for p in self._edit_order if p not in set(missing_edit_paths)]

        if missing_view_paths:
            print(f"⚠️ [Tracker] Dropping {len(missing_view_paths)} stale view order entries (missing dict keys)")
            self._view_order = [p for p in self._view_order if p not in set(missing_view_paths)]
        
        lines.append("</CODE_INTERACTION_SUMMARY>")
        
        return "\n".join(lines)
    
    # ════════════════════════════════════════════════════════════════
    # VFS SHADOW CACHE (Phase 9.4.2)
    # Eliminates Write-Read Loops by caching file content after edits
    # ════════════════════════════════════════════════════════════════
    
    def _normalize_path(self, path: str) -> str:
        """
        Canonicalize path using project_root for relative paths.
        Uses normcase for Windows case-insensitivity.
        
        Phase 9.4.3: Fixes relative path resolution for VFS cache.
        """
        original = path
        if os.path.isabs(path):
            normalized = os.path.normpath(path)
            print(f"🔍 [VFS] Normalize ABS: {original} -> {normalized}")
        elif self.project_root:
            normalized = os.path.normpath(os.path.join(self.project_root, path))
            print(f"🔍 [VFS] Normalize REL: {original} + root={self.project_root} -> {normalized}")
        else:
            normalized = os.path.normpath(os.path.abspath(path))  # Fallback
            print(f"🔍 [VFS] Normalize FALLBACK (no root): {original} -> {normalized}")
        
        return os.path.normcase(normalized)  # Crucial for Windows cache hits
    
    def cache_content(self, path: str, content: str) -> None:
        """
        Cache file content with mtime for staleness detection.
        
        Called after successful write_file, patch_file, or read_file operations.
        Skips files that are too large or contain binary data.
        
        Note: If path cannot be stat'd (e.g., relative path resolved differently
        by the tool vs os.path.abspath), caching is silently skipped. This is
        expected behavior for tools that resolve paths relative to project root.
        
        Args:
            path: File path (will be normalized)
            content: File content to cache
        """
        path = self._normalize_path(path)
        
        # Skip large files
        if len(content) > self.VFS_MAX_FILE_SIZE:
            print(f"⚠️ [VFS] Skipping cache for {os.path.basename(path)}: exceeds {self.VFS_MAX_FILE_SIZE // 1024}KB limit")
            return
        
        # Binary safety: skip if null bytes detected
        if '\x00' in content:
            print(f"⚠️ [VFS] Skipping cache for {os.path.basename(path)}: binary file detected")
            return
        
        try:
            stat = os.stat(path)
            
            # Update LRU order
            if path in self._vfs_cache:
                self._vfs_order.remove(path)
            
            self._vfs_cache[path] = VFSCacheEntry(
                content=content,
                mtime=stat.st_mtime,
                size=stat.st_size
            )
            self._vfs_order.append(path)
            self._enforce_vfs_lru()
            
            print(f"💾 [VFS] Cached: {os.path.basename(path)} ({len(content)} chars)")
        except FileNotFoundError:
            # Path resolution mismatch - log for debugging
            msg = f"File not found: {path}"
            print(f"❌ [VFS] Cache FAILED - {msg}")
            print(f"   project_root: {self.project_root}")
            try:
                from server.engine.debug_logger import get_debug_logger
                get_debug_logger().log_error("VFS_CACHE_FAILED", f"{msg} (root={self.project_root})")
            except: pass
        except OSError as e:
            # Unexpected OS error - log for debugging
            print(f"⚠️ [VFS] Cache error for {os.path.basename(path)}: {e}")
            try:
                from server.engine.debug_logger import get_debug_logger
                get_debug_logger().log_error("VFS_CACHE_ERROR", str(e))
            except: pass
    
    def get_valid_content(self, path: str) -> Optional[str]:
        """
        Get cached content if still valid (mtime/size verification).
        
        Returns None if:
        - File not in cache
        - File was modified externally (mtime/size mismatch)
        - File was deleted
        
        Args:
            path: File path to check
            
        Returns:
            Cached content if valid, None otherwise
        """
        path = self._normalize_path(path)
        entry = self._vfs_cache.get(path)
        
        if not entry:
            print(f"❌ [VFS] Cache MISS (not cached): {os.path.basename(path)}")
            try:
                from server.engine.debug_logger import get_debug_logger
                get_debug_logger().log_info(f"VFS Cache MISS: {os.path.basename(path)}")
            except: pass
            return None
        
        try:
            stat = os.stat(path)
            
            # Validate staleness
            if stat.st_mtime == entry.mtime and stat.st_size == entry.size:
                # Update LRU order on access
                if path in self._vfs_order:
                    self._vfs_order.remove(path)
                    self._vfs_order.append(path)
                print(f"⚡ [VFS] Cache HIT: {os.path.basename(path)}")
                try:
                    from server.engine.debug_logger import get_debug_logger
                    get_debug_logger().log_info(f"VFS Cache HIT: {os.path.basename(path)}")
                except: pass
                return entry.content
            
            # Stale: remove from cache
            print(f"🔄 [VFS] Cache invalidated (modified): {os.path.basename(path)}")
            del self._vfs_cache[path]
            if path in self._vfs_order:
                self._vfs_order.remove(path)
                
        except FileNotFoundError:
            print(f"🔄 [VFS] Cache invalidated (deleted): {os.path.basename(path)}")
            del self._vfs_cache[path]
            if path in self._vfs_order:
                self._vfs_order.remove(path)
        
        return None
    
    def invalidate_cache(self, path: str) -> None:
        """
        Explicitly invalidate a cache entry.
        
        Called after delete_file operations.
        """
        path = self._normalize_path(path)
        if path in self._vfs_cache:
            del self._vfs_cache[path]
            if path in self._vfs_order:
                self._vfs_order.remove(path)
            print(f"🗑️ [VFS] Cache invalidated: {os.path.basename(path)}")
    
    def _enforce_vfs_lru(self) -> None:
        """Remove oldest entries if cache exceeds limit."""
        while len(self._vfs_order) > self.VFS_MAX_ENTRIES:
            oldest = self._vfs_order.pop(0)
            if oldest in self._vfs_cache:
                del self._vfs_cache[oldest]
                print(f"♻️ [VFS] Evicted: {os.path.basename(oldest)}")
    
    def get_vfs_cache_state(self) -> Dict[str, Any]:
        """Serialize VFS cache for session persistence."""
        return {
            path: {
                "content": entry.content,
                "mtime": entry.mtime,
                "size": entry.size
            }
            for path, entry in self._vfs_cache.items()
        }
    
    def restore_vfs_cache_state(self, state: Dict[str, Any]) -> None:
        """
        Restore VFS cache from persisted session state.
        
        Validates each entry before restoring to prevent stale data.
        """
        if not state:
            return
        
        restored_count = 0
        for path, data in state.items():
            try:
                # Validate the cached data is still fresh
                stat = os.stat(path)
                if stat.st_mtime == data["mtime"] and stat.st_size == data["size"]:
                    self._vfs_cache[path] = VFSCacheEntry(
                        content=data["content"],
                        mtime=float(data["mtime"]),
                        size=int(data["size"])
                    )
                    self._vfs_order.append(path)
                    restored_count += 1
            except (FileNotFoundError, KeyError, OSError):
                continue  # Skip corrupt or deleted entries
        
        if restored_count > 0:
            print(f"💾 [VFS] Restored {restored_count} cached files from session state")
    
    def clear(self) -> None:
        """Clear all tracked interactions (e.g., on handoff)."""
        self.edited_files.clear()
        self.viewed_files.clear()
        self._edit_order.clear()
        self._view_order.clear()
        # Also clear VFS cache
        self._vfs_cache.clear()
        self._vfs_order.clear()
        print(f"🧹 [Tracker] Cleared all interactions for session {self.session_id}")
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize tracker state for persistence."""
        return {
            "session_id": self.session_id,
            "edited_files": {k: v.model_dump() for k, v in self.edited_files.items()},
            "viewed_files": {k: v.model_dump() for k, v in self.viewed_files.items()},
            "edit_order": self._edit_order.copy(),
            "view_order": self._view_order.copy()
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any], project_root: Optional[str] = None) -> "CodeInteractionTracker":
        """
        Deserialize tracker state from persistence.
        
        Args:
            data: Serialized tracker state
            project_root: Runtime project root for path resolution (Phase 9.4.3)
        """
        tracker = cls(session_id=data.get("session_id", ""), project_root=project_root)
        
        for k, v in data.get("edited_files", {}).items():
            tracker.edited_files[k] = EditedFileInfo(**v)
        
        for k, v in data.get("viewed_files", {}).items():
            tracker.viewed_files[k] = ViewedFileInfo(**v)
        
        tracker._edit_order = tracker._dedupe_order(data.get("edit_order", []))
        tracker._view_order = tracker._dedupe_order(data.get("view_order", []))

        # Repair order lists to avoid KeyError if persisted order contains keys
        # that are not present in the corresponding dicts (old/corrupt state).
        if tracker._edit_order:
            tracker._edit_order = [p for p in tracker._edit_order if p in tracker.edited_files]
        if tracker._view_order:
            tracker._view_order = [p for p in tracker._view_order if p in tracker.viewed_files]

        # If order is missing but dicts are populated, fall back to deterministic iteration.
        if not tracker._edit_order and tracker.edited_files:
            tracker._edit_order = list(tracker.edited_files.keys())
        if not tracker._view_order and tracker.viewed_files:
            tracker._view_order = list(tracker.viewed_files.keys())
        
        return tracker


# Factory function for consistency with other modules
def create_code_tracker(session_id: str, project_root: Optional[str] = None) -> CodeInteractionTracker:
    """Create a new CodeInteractionTracker instance.
    
    Args:
        session_id: Unique session identifier
        project_root: Root directory for relative path resolution (Phase 9.4.3)
    """
    return CodeInteractionTracker(session_id=session_id, project_root=project_root)
