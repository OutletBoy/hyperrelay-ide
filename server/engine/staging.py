"""
Staging Area for HyperRelay Agentic Core
=========================================
Phase 29: Staged File Changes — Accept/Reject Workflow

Implements a Windsurf Cascade-parity staging layer where AI file modifications
are written to an in-memory staging area (NOT to disk) until the user explicitly
accepts or rejects them. The AI continues working on unaccepted changes via
ghost-state reads.

Architecture:
- StagingArea is session-scoped (each chat session has its own staging area)
- StagedFileChange is a frozen dataclass representing one file's staged change
- Ghost state: get_effective_content() returns staged content for file reads
- Persistence: to_dict() / from_dict() for session metadata serialization
- Thread-safe: threading.Lock around all mutations

Author: HyperRelay Architect
Phase: 29 (Staged File Changes)
"""

import hashlib
import json
import os
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ═══════════════════════════════════════════════════════════════════════════
# CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════

MAX_STAGED_FILES = 50
MAX_STAGED_CONTENT_BYTES = 50 * 1024 * 1024  # 50 MB total


# ═══════════════════════════════════════════════════════════════════════════
# ENUMS & DATA CLASSES
# ═══════════════════════════════════════════════════════════════════════════

class ChangeStatus(str, Enum):
    """Status of a staged file change."""
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass
class StagedFileChange:
    """
    Represents a single file's staged change.

    Attributes:
        filepath: Relative path from project root (normalized, forward slashes)
        absolute_path: Fully resolved absolute path on disk
        original_content: Content before the change (None for new files)
        staged_content: The proposed new content
        change_type: "create" for new files, "modify" for existing
        status: Current review status
        session_id: Owning session
        tool_call_id: The tool call that produced this change
        tool_name: Name of the tool (write_file, patch_file, create_file)
        diff_data: Pre-computed Phase 22 diff dict (for frontend rendering)
        stats: {additions: int, deletions: int}
        created_at: ISO timestamp of when the change was staged
        original_hash: SHA-256 of original disk content (for conflict detection)
    """
    filepath: str
    absolute_path: str
    original_content: Optional[str]
    staged_content: str
    change_type: str  # "create" | "modify"
    status: ChangeStatus
    session_id: str
    tool_call_id: str
    tool_name: str
    diff_data: Optional[Dict[str, Any]]
    stats: Dict[str, int]
    created_at: str
    original_hash: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize for persistence in session metadata."""
        return {
            "filepath": self.filepath,
            "absolute_path": self.absolute_path,
            "original_content": self.original_content,
            "staged_content": self.staged_content,
            "change_type": self.change_type,
            "status": self.status.value if isinstance(self.status, ChangeStatus) else self.status,
            "session_id": self.session_id,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "diff_data": self.diff_data,
            "stats": self.stats,
            "created_at": self.created_at,
            "original_hash": self.original_hash,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StagedFileChange":
        """Restore from persisted dict."""
        status_val = data.get("status", "pending")
        if isinstance(status_val, str):
            try:
                status_val = ChangeStatus(status_val)
            except ValueError:
                status_val = ChangeStatus.PENDING
        return cls(
            filepath=data["filepath"],
            absolute_path=data["absolute_path"],
            original_content=data.get("original_content"),
            staged_content=data["staged_content"],
            change_type=data.get("change_type", "modify"),
            status=status_val,
            session_id=data.get("session_id", ""),
            tool_call_id=data.get("tool_call_id", ""),
            tool_name=data.get("tool_name", ""),
            diff_data=data.get("diff_data"),
            stats=data.get("stats", {"additions": 0, "deletions": 0}),
            created_at=data.get("created_at", datetime.now().isoformat()),
            original_hash=data.get("original_hash"),
        )


# ═══════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════

def _compute_hash(content: Optional[str]) -> Optional[str]:
    """Compute SHA-256 hash of content for conflict detection."""
    if content is None:
        return None
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _normalize_filepath(filepath: str, project_root: Path) -> str:
    """
    Normalize a filepath to a consistent relative path with forward slashes.

    This ensures that the same file always maps to the same staging key,
    regardless of whether the path was provided as absolute or relative,
    with backslashes or forward slashes.
    """
    try:
        p = Path(filepath)
        if p.is_absolute():
            rel = p.resolve().relative_to(project_root.resolve())
        else:
            rel = p
        return str(rel).replace("\\", "/")
    except (ValueError, OSError):
        # If we can't make it relative, normalize separators at least
        return filepath.replace("\\", "/")


# ═══════════════════════════════════════════════════════════════════════════
# STAGING AREA
# ═══════════════════════════════════════════════════════════════════════════

class StagingArea:
    """
    Per-session staging area for file changes.

    All file modifications proposed by the AI are held here until the user
    explicitly accepts (writes to disk + checkpoint) or rejects (discards).

    Thread-safe: all mutations protected by a threading.Lock.

    Usage:
        staging = StagingArea(session_id="abc", project_root=Path("/project"))
        staging.stage(StagedFileChange(...))
        content = staging.get_effective_content("src/app.py")  # ghost state
        staging.accept("src/app.py")  # writes to disk + checkpoint
        staging.reject("src/app.py")  # discards
    """

    def __init__(
        self,
        session_id: str,
        project_root: Path,
        checkpoint_manager=None,
        session_memory=None,
        working_memory=None,
    ):
        self.session_id = str(session_id)
        self.project_root = Path(project_root).resolve()
        self.checkpoint_manager = checkpoint_manager
        self.session_memory = session_memory
        self.working_memory = working_memory
        self._changes: Dict[str, StagedFileChange] = {}  # key = tool_call_id (or filepath fallback)
        self._filepath_to_keys: Dict[str, List[str]] = {}  # normalized_filepath → [key1, key2, ...] in order
        self._lock = threading.Lock()

    # ─── Core Operations ─────────────────────────────────────────────

    def stage(self, change: StagedFileChange) -> Tuple[bool, str]:
        """
        Stage a file change. Each tool call gets its own entry (keyed by
        tool_call_id) so multiple edits to the same file coexist.

        Returns:
            (success, message) tuple
        """
        with self._lock:
            normalized = _normalize_filepath(change.filepath, self.project_root)
            key = change.tool_call_id if change.tool_call_id else normalized

            # Check limits (only for genuinely new entries, not re-stages)
            if key not in self._changes:
                pending_count = sum(
                    1 for c in self._changes.values()
                    if c.status == ChangeStatus.PENDING
                )
                if pending_count >= MAX_STAGED_FILES:
                    return (
                        False,
                        f"Staging area full ({MAX_STAGED_FILES} files). "
                        "Accept or reject pending changes before staging more.",
                    )

                total_bytes = sum(
                    len(c.staged_content.encode("utf-8"))
                    for c in self._changes.values()
                    if c.status == ChangeStatus.PENDING
                )
                new_bytes = len(change.staged_content.encode("utf-8"))
                if total_bytes + new_bytes > MAX_STAGED_CONTENT_BYTES:
                    return (
                        False,
                        f"Staging area content limit exceeded ({MAX_STAGED_CONTENT_BYTES // (1024*1024)}MB). "
                        "Accept or reject pending changes before staging more.",
                    )

            # Compute original hash for conflict detection on accept
            if change.original_hash is None and change.original_content is not None:
                change = StagedFileChange(
                    filepath=change.filepath,
                    absolute_path=change.absolute_path,
                    original_content=change.original_content,
                    staged_content=change.staged_content,
                    change_type=change.change_type,
                    status=change.status,
                    session_id=change.session_id,
                    tool_call_id=change.tool_call_id,
                    tool_name=change.tool_name,
                    diff_data=change.diff_data,
                    stats=change.stats,
                    created_at=change.created_at,
                    original_hash=_compute_hash(change.original_content),
                )

            # NOTE: Multi-patch accumulation was intentionally removed.
            # Each patch_file call keeps its own staging entry so the user can
            # independently accept or reject each patch. The frontend renderer
            # shows only the LAST pending entry as a diff widget; earlier ones
            # appear as plain tool-result cards. On accept of the last widget,
            # earlier sibling entries are silently absorbed (see accept()).

            # If re-staging same key, remove old filepath index entry
            if key in self._changes:
                old_change = self._changes[key]
                old_norm = _normalize_filepath(old_change.filepath, self.project_root)
                if old_norm in self._filepath_to_keys:
                    try:
                        self._filepath_to_keys[old_norm].remove(key)
                        if not self._filepath_to_keys[old_norm]:
                            del self._filepath_to_keys[old_norm]
                    except ValueError:
                        pass

            # Store under tool_call_id key (each tool call independent)
            self._changes[key] = change

            # Update filepath → keys index
            if normalized not in self._filepath_to_keys:
                self._filepath_to_keys[normalized] = []
            if key not in self._filepath_to_keys[normalized]:
                self._filepath_to_keys[normalized].append(key)

            print(
                f"📦 [Phase 29] Staged {change.change_type} for "
                f"{normalized} [key={key[:12]}...] (+{change.stats.get('additions', 0)}/-{change.stats.get('deletions', 0)})"
            )
            return (True, f"Staged change to {normalized} (pending review)")

    def accept(self, filepath_or_key: str, call_id: str = None) -> Tuple[bool, str, List[str]]:
        """
        Accept a staged change: write to disk + create checkpoint.

        Lookup priority:
            1. Explicit call_id (from frontend widget)
            2. Direct key lookup (from accept_all iterating _get_pending_keys)
            3. Filepath scan — oldest PENDING entry for that filepath (FIFO)

        Returns:
            (success, message, absorbed_call_ids) tuple
            absorbed_call_ids: call_ids of earlier sibling entries that were
            silently accepted because their changes are subsumed by this accept.
        """
        with self._lock:
            change = None
            resolved_key = None

            # Priority 1: Explicit call_id
            if call_id:
                change = self._changes.get(call_id)
                resolved_key = call_id

            # Priority 2: Direct key lookup (tool_call_id from _get_pending_keys)
            if not change and filepath_or_key:
                change = self._changes.get(filepath_or_key)
                resolved_key = filepath_or_key

            # Priority 3: Filepath scan — find oldest PENDING for this filepath
            if (not change or change.status != ChangeStatus.PENDING) and filepath_or_key:
                normalized = _normalize_filepath(filepath_or_key, self.project_root)
                keys = self._filepath_to_keys.get(normalized, [])
                for k in keys:
                    c = self._changes.get(k)
                    if c and c.status == ChangeStatus.PENDING:
                        change = c
                        resolved_key = k
                        break  # FIFO: oldest pending first

            if not change:
                return (False, f"No staged change found for {filepath_or_key}", [])
            if change.status != ChangeStatus.PENDING:
                return (False, f"Change for {change.filepath} is already {change.status.value}", [])

            normalized = _normalize_filepath(change.filepath, self.project_root)

            resolved = Path(change.absolute_path)

            # ── Conflict detection ──
            # If the file existed when staged, verify disk hasn't changed since
            if change.original_content is not None and change.original_hash:
                try:
                    if resolved.exists():
                        current_disk = resolved.read_text(encoding="utf-8")
                        current_hash = _compute_hash(current_disk)
                        if current_hash != change.original_hash:
                            # BUG-ORCH-3b: Check if disk already has the staged content
                            # (auto-accepted by per-tool auto-accept during orchestra/heartbeat).
                            staged_hash = _compute_hash(change.staged_content) if change.staged_content else None
                            if staged_hash and current_hash == staged_hash:
                                # File was already written — mark accepted and return success
                                change.status = ChangeStatus.ACCEPTED
                                print(f"✅ [Phase 29] Already accepted (disk matches staged): {normalized}")
                                return (True, "", [])
                            return (
                                False,
                                f"Conflict detected: {normalized} was modified on disk since staging. "
                                "The file has been changed externally. Please reject this change "
                                "and have the AI re-read the file before making new changes.",
                                [],
                            )
                except Exception as conflict_err:
                    print(f"⚠️ [Phase 29] Conflict check failed (non-fatal): {conflict_err}")

            try:
                # Create checkpoint BEFORE writing (stores pre-accept disk state)
                if self.checkpoint_manager:
                    try:
                        self.checkpoint_manager.create_checkpoint(
                            change.tool_call_id,
                            [(str(resolved), change.staged_content)],
                        )
                    except Exception as cp_err:
                        print(f"⚠️ [Phase 29] Checkpoint creation failed (non-fatal): {cp_err}")

                # Write staged content to disk
                resolved.parent.mkdir(parents=True, exist_ok=True)
                with open(resolved, "w", encoding="utf-8") as f:
                    f.write(change.staged_content)

                # Update status
                change.status = ChangeStatus.ACCEPTED

                # Log to session memory
                if self.session_memory:
                    try:
                        self.session_memory.add_edit_event(
                            filename=str(resolved),
                            cwd=str(self.project_root),
                            session_id=change.session_id,
                        )
                    except Exception as mem_err:
                        print(f"⚠️ [Phase 29] Session memory update failed: {mem_err}")

                # Update working memory
                if self.working_memory:
                    try:
                        line_count = len(change.staged_content.splitlines())
                        self.working_memory.track_edit(
                            path=str(resolved),
                            lines=f"{line_count} lines",
                            summary=f"Accepted staged {change.change_type}",
                        )
                    except Exception as wm_err:
                        print(f"⚠️ [Phase 29] Working memory update failed: {wm_err}")

                # Absorb earlier sibling PENDING entries for the same filepath.
                # When the user accepts the last staged widget for a file, all
                # earlier pending patches (computed via get_effective_content()
                # chaining) are subsumed by this accept's staged_content.
                # Marking them ACCEPTED prevents stale pending widgets from
                # re-appearing on next pollHistory. Only entries BEFORE the
                # current key in insertion order are absorbed (later entries,
                # e.g. during accept_all FIFO, are left untouched).
                _all_fp_keys = self._filepath_to_keys.get(normalized, [])
                try:
                    _cur_idx = _all_fp_keys.index(resolved_key) if resolved_key else len(_all_fp_keys)
                except ValueError:
                    _cur_idx = len(_all_fp_keys)
                _absorbed_keys: List[str] = []
                for _abs_i, _abs_k in enumerate(_all_fp_keys):
                    if _abs_i < _cur_idx:
                        _abs_ch = self._changes.get(_abs_k)
                        if _abs_ch and _abs_ch.status == ChangeStatus.PENDING:
                            _abs_ch.status = ChangeStatus.ACCEPTED
                            _absorbed_keys.append(_abs_k)
                            print(f"📦 [Staging] Absorbed earlier patch {_abs_k} into {resolved_key}")

                print(
                    f"✅ [Phase 29] Accepted {normalized}: "
                    f"wrote {len(change.staged_content)} bytes to disk"
                )
                return (True, f"Accepted {normalized} — written to disk", _absorbed_keys)

            except Exception as e:
                return (False, f"Failed to accept {normalized}: {e}", [])

    def accept_all(self) -> Tuple[int, List[str], List[str]]:
        """
        Accept all pending changes.

        Returns:
            (accepted_count, accepted_files, error_files) tuple
        """
        pending = self._get_pending_keys()
        accepted = []
        errors = []
        for key in pending:
            ok, msg, _ = self.accept(key)
            if ok:
                accepted.append(key)
            else:
                errors.append(f"{key}: {msg}")
        return (len(accepted), accepted, errors)

    def accept_all_with_metadata(self) -> Tuple[int, Dict[str, Dict[str, str]], Dict[str, Dict[str, str]], List[Dict[str, str]], List[str]]:
        """
        Phase 29.1: Accept all pending changes and return per-file undo metadata.

        Used by auto-accept on handoff and auto-pilot turn completion. Returns
        enough information for the frontend to wire per-file "Undo" buttons.

        Returns:
            (accepted_count, undo_map, undo_map_by_call_id, accepted_records, error_files)
            undo_map: {filepath: {"resolved_path": str, "checkpoint_msg_id": str}}
                - Backward-compatible view (filepath keyed; last-write-wins for duplicates)
            undo_map_by_call_id: {call_id: {"filepath": str, "resolved_path": str, "checkpoint_msg_id": str, "call_id": str}}
                - Canonical view for same-file multi-edit batches
            accepted_records: [
                {"filepath": str, "resolved_path": str, "checkpoint_msg_id": str, "call_id": str},
                ...
            ]
            error_files: list of "key: error_message" strings
        """
        pending = self._get_pending_keys()
        undo_map: Dict[str, Dict[str, str]] = {}
        undo_map_by_call_id: Dict[str, Dict[str, str]] = {}
        accepted_records: List[Dict[str, str]] = []
        errors: List[str] = []

        for key in pending:
            # Capture metadata BEFORE accept (defensive: accept only changes
            # status, but we read first to avoid any ordering dependency)
            with self._lock:
                change = self._changes.get(key)
            if not change:
                continue

            abs_path = change.absolute_path
            tool_call_id = change.tool_call_id
            filepath_key = _normalize_filepath(change.filepath, self.project_root)

            ok, msg, _ = self.accept(key)
            if ok:
                record = {
                    "filepath": filepath_key,
                    "resolved_path": abs_path,
                    "checkpoint_msg_id": tool_call_id,
                    "call_id": tool_call_id,
                }

                # Compatibility map consumed by legacy UI flows.
                # NOTE: same-file multi-edit batches collapse here by design.
                undo_map[filepath_key] = {
                    "resolved_path": abs_path,
                    "checkpoint_msg_id": tool_call_id,
                }

                # Canonical per-change metadata (no collisions).
                if tool_call_id:
                    undo_map_by_call_id[tool_call_id] = dict(record)

                accepted_records.append(record)
            else:
                errors.append(f"{filepath_key}: {msg}")

        return (len(accepted_records), undo_map, undo_map_by_call_id, accepted_records, errors)

    def reject(self, filepath_or_key: str, call_id: str = None) -> Tuple[bool, str]:
        """
        Reject a staged change: discard staged content, file unchanged on disk.

        Lookup priority mirrors accept(): call_id → direct key → filepath scan.

        Returns:
            (success, message) tuple
        """
        with self._lock:
            change = None

            # Priority 1: Explicit call_id
            if call_id:
                change = self._changes.get(call_id)

            # Priority 2: Direct key lookup
            if not change and filepath_or_key:
                change = self._changes.get(filepath_or_key)

            # Priority 3: Filepath scan — oldest PENDING
            if (not change or change.status != ChangeStatus.PENDING) and filepath_or_key:
                normalized = _normalize_filepath(filepath_or_key, self.project_root)
                keys = self._filepath_to_keys.get(normalized, [])
                for k in keys:
                    c = self._changes.get(k)
                    if c and c.status == ChangeStatus.PENDING:
                        change = c
                        break

            if not change:
                return (False, f"No staged change found for {filepath_or_key}")
            if change.status != ChangeStatus.PENDING:
                return (False, f"Change for {change.filepath} is already {change.status.value}")

            normalized = _normalize_filepath(change.filepath, self.project_root)
            change.status = ChangeStatus.REJECTED
            print(f"✗ [Phase 29] Rejected {normalized} — file unchanged on disk")
            return (True, f"Rejected {normalized} — file unchanged on disk")

    def restage(self, filepath_or_key: str, call_id: str = None) -> Tuple[bool, str]:
        """Restore a previously rejected change to pending review state."""
        from server.engine.staging_restage import restage_change

        return restage_change(self, filepath_or_key, call_id=call_id)

    def reject_all(self) -> Tuple[int, List[str], List[str]]:
        """
        Reject all pending changes.

        Returns:
            (rejected_count, rejected_files, error_files) tuple
        """
        pending = self._get_pending_keys()
        rejected = []
        errors = []
        for key in pending:
            ok, msg = self.reject(key)
            if ok:
                rejected.append(key)
            else:
                errors.append(f"{key}: {msg}")
        return (len(rejected), rejected, errors)

    # ─── Ghost State ─────────────────────────────────────────────────

    def get_effective_content(self, filepath: str) -> Optional[str]:
        """
        Return staged content if a pending change exists for this file.

        This is the ghost-state mechanism: the AI sees staged content as if
        it were already written to disk, enabling it to build on unaccepted
        changes.

        When multiple edits exist for the same file, returns the LATEST
        pending entry's content (so the AI always sees the most recent version).

        Returns:
            Staged content string if pending change exists, else None
        """
        with self._lock:
            normalized = _normalize_filepath(filepath, self.project_root)

            # Use filepath index to find latest pending for this file
            keys = self._filepath_to_keys.get(normalized, [])
            # Walk in reverse (latest first) to find newest pending
            for key in reversed(keys):
                change = self._changes.get(key)
                if change and change.status == ChangeStatus.PENDING:
                    return change.staged_content

            # Fallback: absolute path normalization scan
            try:
                p = Path(filepath)
                if not p.is_absolute():
                    p = (self.project_root / filepath).resolve()
                else:
                    p = p.resolve()
                abs_str = str(p).replace("\\", "/")
                for key, c in self._changes.items():
                    if c.status == ChangeStatus.PENDING:
                        c_abs = c.absolute_path.replace("\\", "/")
                        if c_abs == abs_str:
                            return c.staged_content
            except Exception:
                pass

            return None

    # ─── Query Methods ───────────────────────────────────────────────

    def get_pending_changes(self) -> List[StagedFileChange]:
        """Return all pending (unreviewed) changes."""
        with self._lock:
            return [
                c for c in self._changes.values()
                if c.status == ChangeStatus.PENDING
            ]

    def get_all_changes(self) -> List[StagedFileChange]:
        """Return all changes (pending + accepted + rejected)."""
        with self._lock:
            return list(self._changes.values())

    def get_pending_count(self) -> int:
        """Return count of pending changes."""
        with self._lock:
            return sum(
                1 for c in self._changes.values()
                if c.status == ChangeStatus.PENDING
            )

    def has_pending(self, filepath: str) -> bool:
        """Check if a specific file has a pending staged change."""
        with self._lock:
            normalized = _normalize_filepath(filepath, self.project_root)
            keys = self._filepath_to_keys.get(normalized, [])
            for key in keys:
                c = self._changes.get(key)
                if c and c.status == ChangeStatus.PENDING:
                    return True
            return False

    def get_change(self, filepath: str) -> Optional[StagedFileChange]:
        """Get a specific file's latest staged change (any status)."""
        with self._lock:
            normalized = _normalize_filepath(filepath, self.project_root)
            keys = self._filepath_to_keys.get(normalized, [])
            # Return latest entry for this filepath
            for key in reversed(keys):
                c = self._changes.get(key)
                if c:
                    return c
            # Fallback: direct key lookup (for call_id-based lookups)
            return self._changes.get(filepath)

    # ─── Persistence ─────────────────────────────────────────────────

    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize staging area state for persistence in session metadata.

        Only persists PENDING changes (accepted/rejected are historical).
        """
        with self._lock:
            return {
                "session_id": self.session_id,
                "version": 1,
                "changes": {
                    key: change.to_dict()
                    for key, change in self._changes.items()
                    if change.status == ChangeStatus.PENDING
                },
            }

    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        project_root: Path,
        checkpoint_manager=None,
        session_memory=None,
        working_memory=None,
    ) -> "StagingArea":
        """
        Restore staging area from persisted dict (session metadata).
        """
        session_id = data.get("session_id", "")
        area = cls(
            session_id=session_id,
            project_root=project_root,
            checkpoint_manager=checkpoint_manager,
            session_memory=session_memory,
            working_memory=working_memory,
        )
        changes_data = data.get("changes", {})
        for key, change_dict in changes_data.items():
            try:
                change = StagedFileChange.from_dict(change_dict)
                # Determine proper key: use tool_call_id if available, else original key
                proper_key = change.tool_call_id if change.tool_call_id else key
                area._changes[proper_key] = change
                # Rebuild filepath index
                norm_fp = _normalize_filepath(change.filepath, project_root)
                if norm_fp not in area._filepath_to_keys:
                    area._filepath_to_keys[norm_fp] = []
                if proper_key not in area._filepath_to_keys[norm_fp]:
                    area._filepath_to_keys[norm_fp].append(proper_key)
            except Exception as e:
                print(f"⚠️ [Phase 29] Failed to restore staged change '{key}': {e}")
        if area._changes:
            print(
                f"📦 [Phase 29] Restored {len(area._changes)} staged change(s) "
                f"for session {session_id}"
            )
        return area

    # ─── Internal Helpers ────────────────────────────────────────────

    def _get_pending_keys(self) -> List[str]:
        """Get list of normalized keys for pending changes (no lock — caller must handle)."""
        with self._lock:
            return [
                key for key, c in self._changes.items()
                if c.status == ChangeStatus.PENDING
            ]

    def clear_resolved(self) -> int:
        """
        Remove accepted and rejected entries from the staging area.
        Keeps only PENDING changes.

        Returns:
            Number of entries removed
        """
        with self._lock:
            before = len(self._changes)
            removed_keys = {
                k for k, v in self._changes.items()
                if v.status != ChangeStatus.PENDING
            }
            self._changes = {
                k: v for k, v in self._changes.items()
                if v.status == ChangeStatus.PENDING
            }
            # Clean up filepath index
            for fp, keys in list(self._filepath_to_keys.items()):
                self._filepath_to_keys[fp] = [
                    k for k in keys if k not in removed_keys
                ]
                if not self._filepath_to_keys[fp]:
                    del self._filepath_to_keys[fp]
            removed = before - len(self._changes)
            if removed > 0:
                print(f"🧹 [Phase 29] Cleared {removed} resolved staging entries")
            return removed


# ═══════════════════════════════════════════════════════════════════════════
# MODULE-LEVEL HELPERS
# ═══════════════════════════════════════════════════════════════════════════

# Per-session staging areas (keyed by session_id string)
_staging_areas: Dict[str, StagingArea] = {}
_staging_areas_lock = threading.Lock()


def get_staging_area(
    session_id: str,
    project_root: Path,
    checkpoint_manager=None,
    session_memory=None,
    working_memory=None,
    session_metadata: Optional[Dict] = None,
) -> StagingArea:
    """
    Get or create a StagingArea for the given session.

    If session_metadata contains a 'staging' key, restores from it.
    Thread-safe singleton per session_id.
    """
    sid = str(session_id)
    with _staging_areas_lock:
        if sid in _staging_areas:
            existing = _staging_areas[sid]
            # Phase 29 FIX: Patch checkpoint_manager if it was None at creation
            # time but a valid one is now available (singleton defense).
            if checkpoint_manager is not None and existing.checkpoint_manager is None:
                existing.checkpoint_manager = checkpoint_manager
            return existing

        # Try to restore from session metadata
        if session_metadata and "staging" in session_metadata:
            area = StagingArea.from_dict(
                session_metadata["staging"],
                project_root=project_root,
                checkpoint_manager=checkpoint_manager,
                session_memory=session_memory,
                working_memory=working_memory,
            )
        else:
            area = StagingArea(
                session_id=sid,
                project_root=project_root,
                checkpoint_manager=checkpoint_manager,
                session_memory=session_memory,
                working_memory=working_memory,
            )

        _staging_areas[sid] = area
        return area


def remove_staging_area(session_id: str) -> None:
    """Remove a staging area when the session ends."""
    sid = str(session_id)
    with _staging_areas_lock:
        _staging_areas.pop(sid, None)


def get_all_staging_areas() -> Dict[str, StagingArea]:
    """Get all active staging areas (for debugging/admin)."""
    with _staging_areas_lock:
        return dict(_staging_areas)
