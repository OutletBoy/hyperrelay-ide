"""
Checkpoint Engine for HyperRelay (Phase 6 - Time Travel UPGRADED)
Implements an efficient undo/redo ledger system using reverse patching.
Uses diff-match-patch for minimal storage and surgical precision rollback.
Allows users to revert files and chat history to any previous checkpoint.
"""

import hashlib
import os
import json
import re
import shutil
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from pathlib import Path
from server.engine_rebuild import ide_write_ledger  # TODO: EXTRACT -- past the hard ceiling; S2 notes restore writes

# Try to import diff_match_patch (Google's library)
try:
    from diff_match_patch import diff_match_patch
    DMP_AVAILABLE = True
except ImportError:
    print("⚠️ [Checkpoint] diff-match-patch not installed. Install: pip install diff-match-patch")
    print("⚠️ [Checkpoint] Falling back to full-file backup mode")
    DMP_AVAILABLE = False


class CheckpointManager:
    """
    Manages file checkpoints and provides rollback capability.
    Works like a database undo log - tracks all file changes and can restore
    the project to any previous state.
    """
    
    # 🛑 CRITICAL: Paths that MUST NEVER be tracked by checkpoint system
    # Tracking these can cause the system to delete its own brain during rollback
    EXCLUDED_PATTERNS = [
        '.hyperrelay',  # Legacy internal metadata (read-only fallback)
        '.pinpals',     # Phase 18 M0: Canonical config directory
        '.git',         # Git repository metadata
        '__pycache__',  # Python cache
        'node_modules', # Node.js dependencies
        '.venv',        # Python virtual environments
        'venv'
    ]
    
    def __init__(self, project_root: str):
        """
        Initialize the checkpoint manager.
        
        Args:
            project_root: Root directory of the project
        """
        self.project_root = Path(project_root)
        # Phase 18 M0: Use centralized storage_paths for .pinpals/ consolidation
        from server.engine.storage_paths import file_checkpoints_dir, file_checkpoints_ledger_path, pinpals_dir
        self.pinpals_root = pinpals_dir(str(self.project_root))
        self.checkpoints_dir = file_checkpoints_dir(str(self.project_root))
        self.ledger_path = file_checkpoints_ledger_path(str(self.project_root))
        
        # Initialize diff-match-patch engine if available
        self.dmp = diff_match_patch() if DMP_AVAILABLE else None
        
        # Ensure directories exist
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        
        # Load or initialize ledger
        self._ledger: List[Dict] = self._load_ledger()
        
        print(f"🚀 [Checkpoint] Initialized with {'PATCH mode' if DMP_AVAILABLE else 'BACKUP mode'}")
    
    def _load_ledger(self) -> List[Dict]:
        """Load the ledger from disk or return empty list."""
        if self.ledger_path.exists():
            try:
                with open(self.ledger_path, 'r', encoding='utf-8-sig') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError) as e:
                print(f"⚠️ [Checkpoint] Failed to load ledger: {e}")
                # Backup corrupt ledger so we don't lose history completely
                try:
                    corrupt_path = self.ledger_path.with_suffix('.json.corrupt')
                    shutil.copy2(self.ledger_path, corrupt_path)
                    print(f"📦 [Checkpoint] Backed up corrupt ledger to {corrupt_path.name}")
                except Exception:
                    pass
                return []
        return []
    
    def _save_ledger(self) -> None:
        """Persist the ledger to disk safely using atomic write."""
        try:
            # Write to temp file first
            temp_path = self.ledger_path.with_suffix('.tmp')
            with open(temp_path, 'w', encoding='utf-8') as f:
                json.dump(self._ledger, f, indent=2)
            
            # Atomic rename (replace)
            if self.ledger_path.exists():
                self.ledger_path.unlink()
            temp_path.rename(self.ledger_path)
            
        except IOError as e:
            print(f"⚠️ [Checkpoint] Failed to save ledger: {e}")
    
    def _generate_backup_ref(self, file_path: str, timestamp: int) -> str:
        """Generate a unique backup reference filename."""
        # Sanitize the file path for use in filename
        safe_name = file_path.replace('/', '_').replace('\\', '_').replace(':', '_')
        return f"{safe_name}.{timestamp}.bak"
    
    def _is_chat_artifact_markdown(self, file_path: Path) -> bool:
        """True when path is a per-chat artifact markdown file in .pinpals/{chat_id}/."""
        try:
            resolved = file_path.resolve()
        except Exception:
            return False

        if resolved.suffix.lower() != '.md':
            return False

        try:
            rel = resolved.relative_to(self.pinpals_root.resolve())
        except Exception:
            return False

        # Artifacts are stored directly under .pinpals/{chat_id}/<artifact>.md
        # Keep all nested/internal metadata paths excluded.
        if len(rel.parts) != 2:
            return False

        chat_id, filename = rel.parts
        if not chat_id or not filename or filename.startswith('.'):
            return False

        # Allow only canonical per-chat IDs: <safe_name>_<8-hex>
        # This prevents accidental inclusion of internal folders such as
        # .pinpals/sre_prompts or .pinpals/file_checkpoints.
        if not re.fullmatch(r'[A-Za-z0-9_-]+_[0-9a-f]{8}', chat_id):
            return False

        return True

    def _is_excluded(self, file_path: Path) -> bool:
        """
        Check if a file path should be excluded from checkpoint tracking.
        
        Args:
            file_path: Path object to check
            
        Returns:
            True if file should be excluded, False otherwise
        """
        try:
            resolved = file_path.resolve()
        except Exception:
            resolved = file_path

        # Exception: chat artifacts must be checkpointed for precise revert of
        # create/update operations (restore content versions, not only existence).
        if self._is_chat_artifact_markdown(resolved):
            return False

        path_str = str(resolved)
        for pattern in self.EXCLUDED_PATTERNS:
            if pattern in path_str:
                return True
        return False
    
    # ════════════════════════════════════════════════════════════════
    # PHASE 2 (T1.5): PRE-FLIGHT STATE HASHING
    # Prevents file corruption from applying reverse patches over
    # manually-edited files. Stores SHA-256 hashes at checkpoint time
    # and verifies before rollback.
    # ════════════════════════════════════════════════════════════════
    
    @staticmethod
    def _compute_hash(content: str) -> str:
        """Compute SHA-256 hash of file content for integrity verification."""
        return hashlib.sha256(content.encode('utf-8')).hexdigest()
    
    def _is_preflight_hash_enabled(self) -> bool:
        """
        Check if pre-flight hash verification is enabled via config.
        
        Reads ``use_preflight_hash`` from relay/config.json (root level
        or under ``feature_flags``).  Defaults to **True** — this is a
        safety feature and should be on unless explicitly disabled.
        """
        try:
            config_path = self.project_root / "relay" / "config.json"
            if config_path.exists():
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                if 'use_preflight_hash' in config:
                    return bool(config['use_preflight_hash'])
                flags = config.get('feature_flags', {})
                if 'use_preflight_hash' in flags:
                    return bool(flags['use_preflight_hash'])
        except Exception:
            pass
        return True  # Default: enabled
    
    def _verify_file_integrity(self, abs_path: Path, file_info: dict) -> Tuple[bool, str]:
        """
        Verify a file has not been manually modified since the checkpoint
        was created.  Called before every patch/backup restore operation.
        
        Args:
            abs_path:  Resolved absolute path to the file on disk.
            file_info: The per-file dict from the checkpoint ledger entry.
        
        Returns:
            (safe_to_proceed, error_message)
            - (True, "")  → proceed with rollback
            - (False, msg) → abort this file, msg explains why
        """
        post_hash = file_info.get('post_hash')
        
        # Legacy checkpoint without hash — graceful degradation
        if not post_hash:
            return True, ""
        
        # Feature flag check
        if not self._is_preflight_hash_enabled():
            return True, ""
        
        # File doesn't exist on disk — caller handles this case separately
        if not abs_path.exists():
            return True, ""
        
        try:
            with open(abs_path, 'r', encoding='utf-8-sig') as f:
                current_content = f.read()
            
            current_hash = self._compute_hash(current_content)
            
            if current_hash != post_hash:
                return False, (
                    f"File has been modified since this checkpoint — "
                    f"revert aborted to prevent corruption: {abs_path.name}"
                )
            
            return True, ""
        except Exception as e:
            # Fail open: don't block rollback on read/hash errors
            print(f"⚠️ [Preflight] Hash check error for {abs_path}: {e}")
            return True, ""
    
    def create_delta_checkpoint(self, file_path: str, new_content: str) -> Optional[Dict]:
        """
        Create a checkpoint using reverse patch (efficient storage).
        This should be called BEFORE writing new_content to disk.
        
        Args:
            file_path: Path to the file being modified
            new_content: The new content about to be written
            
        Returns:
            Dict with checkpoint info or None if error
        """
        timestamp = int(datetime.now().timestamp() * 1000)
        
        # CRITICAL: Resolve to normalized absolute path
        # .resolve() handles symlinks, relative paths, and normalizes the path
        if os.path.isabs(file_path):
            abs_path = Path(file_path).resolve()
        else:
            abs_path = (self.project_root / file_path).resolve()
        
        # 🛑 CRITICAL EXCLUSION: DO NOT TRACK INTERNAL METADATA
        # Tracking .hyperrelay causes the system to delete its own ledger during rollback
        if self._is_excluded(abs_path):
            print(f"🛑 [Checkpoint] Skipped internal file: {abs_path}")
            return None
        
        # PHASE 1: Physical existence check
        physically_exists = abs_path.exists()
        
        # PHASE 2: Diagnostic history scan (WARNING ONLY — does NOT affect file_existed)
        # The ledger is shared across all sessions/chats. Stale entries from reverted
        # or deleted sessions can cause false positives. Physical disk state is the
        # sole source of truth for whether a file "existed before this change".
        for entry in self._ledger:
            ledger_files = entry.get('files', entry.get('backup_files', []))
            for ledger_file in ledger_files:
                ledger_path = ledger_file.get('path')
                if ledger_path == file_path or ledger_path == str(abs_path):
                    if not physically_exists:
                        print(f"⚠️ [HISTORY CHECK] {file_path} found in old checkpoint {entry.get('message_id', 'unknown')[:8]} but NOT on disk — treating as NEW file")
                    break
        
        # PHASE 3: Final determination — PHYSICAL EXISTENCE IS THE SOLE SOURCE OF TRUTH
        # If the file is not on disk, it is a NEW creation regardless of ledger history.
        # Stale ledger entries from previous sessions MUST NOT override this.
        file_existed = physically_exists
        
        print(f"[DEBUG CHECKPOINT] file_path: {file_path} | on_disk: {physically_exists} | existed: {file_existed}")
        
        try:
            if physically_exists:
                # Read current disk content (Text A) - file exists on disk
                with open(abs_path, 'r', encoding='utf-8-sig') as f:
                    disk_content = f.read()
                print(f"[DEBUG CHECKPOINT] Read {len(disk_content)} bytes from existing file")
            else:
                # File not on disk — new file creation, disk content is empty
                disk_content = ""
                print(f"[DEBUG CHECKPOINT] File is NEW - disk_content set to empty")
            
            # Generate checkpoint data - ALWAYS create backup for safety!
            # Then add patch if available for efficiency
            
            # STEP 1: ALWAYS create backup (safety net)
            backup_ref = self._generate_backup_ref(file_path, timestamp)
            backup_path = self.checkpoints_dir / backup_ref
            
            with open(backup_path, 'w', encoding='utf-8') as f:
                f.write(disk_content)
            
            checkpoint_data = {
                "path": file_path,
                "mode": "dual",  # Indicates both patch and backup available
                "backup_ref": backup_ref,
                "existed": file_existed,
                "pre_hash": self._compute_hash(disk_content),
                "post_hash": self._compute_hash(new_content),
            }
            
            print(f"💾 [Checkpoint] Backed up: {file_path} -> {backup_ref}")
            
            # STEP 2: If DMP available, ALSO add reverse patch for efficiency
            if DMP_AVAILABLE and self.dmp:
                patches = self.dmp.patch_make(new_content, disk_content)
                patch_text = self.dmp.patch_toText(patches)
                
                checkpoint_data["reverse_patch"] = patch_text
                checkpoint_data["size_before"] = len(disk_content)
                checkpoint_data["size_after"] = len(new_content)
                
                print(f"📐 [Checkpoint] + Added reverse patch (patch size: {len(patch_text)} bytes, backup: {len(disk_content)} bytes)")
            else:
                checkpoint_data["mode"] = "backup"  # Pure backup mode if no DMP
            
            return checkpoint_data
            
        except Exception as e:
            print(f"⚠️ [Checkpoint] Failed to create checkpoint for {file_path}: {e}")
            return None
    
    def create_checkpoint(self, message_id: str, file_data) -> Dict:
        """
        Create a checkpoint for file changes.
        
        Args:
            message_id: The chat message ID triggering this change
            file_data: EITHER:
                - List of (file_path, new_content) tuples (NEW API)
                - List of file_path strings (OLD API - backwards compat)
            
        Returns:
            Dict with checkpoint info
        """
        timestamp = int(datetime.now().timestamp() * 1000)
        checkpoint_files = []
        
        # Handle both old and new API signatures
        for item in file_data:
            if isinstance(item, tuple) and len(item) == 2:
                # NEW API: (file_path, new_content) tuple
                file_path, new_content = item
                checkpoint_data = self.create_delta_checkpoint(file_path, new_content)
                if checkpoint_data:
                    checkpoint_files.append(checkpoint_data)
            elif isinstance(item, str):
                # OLD API: just file_path string - read content from disk
                file_path = item
                # CRITICAL: Normalize path with .resolve()
                if os.path.isabs(file_path):
                    abs_path = Path(file_path).resolve()
                else:
                    abs_path = (self.project_root / file_path).resolve()
                
                # 🛑 CRITICAL EXCLUSION: DO NOT TRACK INTERNAL METADATA
                if self._is_excluded(abs_path):
                    print(f"🛑 [Checkpoint] Skipped internal file (old API): {abs_path}")
                    continue  # Skip to next item
                
                # Physical existence is the sole source of truth (see create_delta_checkpoint)
                physically_exists = abs_path.exists()
                file_existed = physically_exists
                
                if physically_exists:
                    try:
                        with open(abs_path, 'r', encoding='utf-8-sig') as f:
                            current_content = f.read()
                        
                        # For old API, we don't have "new_content" yet
                        # So we just backup the current state
                        backup_ref = self._generate_backup_ref(file_path, timestamp)
                        backup_path = self.checkpoints_dir / backup_ref
                        with open(backup_path, 'w', encoding='utf-8') as f:
                            f.write(current_content)
                        
                        checkpoint_files.append({
                            "path": file_path,
                            "mode": "backup",
                            "backup_ref": backup_ref,
                            "existed": file_existed
                        })
                        print(f"💾 [Checkpoint] Backed up (old API): {file_path} (existed={file_existed})")
                    except Exception as e:
                        print(f"⚠️ [Checkpoint] Failed to backup {file_path}: {e}")
                else:
                    # File doesn't exist on disk — new file creation
                    backup_ref = self._generate_backup_ref(file_path, timestamp)
                    backup_path = self.checkpoints_dir / backup_ref
                    with open(backup_path, 'w', encoding='utf-8') as f:
                        f.write("")  # Empty backup for missing file
                    checkpoint_files.append({
                        "path": file_path,
                        "mode": "backup",
                        "backup_ref": backup_ref,
                        "existed": file_existed
                    })
                    print(f"📝 [Checkpoint] File missing from disk (old API): {file_path} (existed={file_existed})")
        
        if not checkpoint_files:
            print(f"⚠️ [Checkpoint] No files to checkpoint for message {message_id[:8]}...")
        
        # Create checkpoint entry
        checkpoint = {
            "timestamp": timestamp,
            "message_id": message_id,
            "files": checkpoint_files,
            "created_at": datetime.now().isoformat()
        }
        
        self._ledger.append(checkpoint)
        self._save_ledger()
        
        mode_info = "PATCH" if DMP_AVAILABLE else "BACKUP"
        print(f"✅ [Checkpoint] Created {mode_info} checkpoint for message {message_id[:8]}... ({len(checkpoint_files)} files)")
        return checkpoint
    
    def rollback_to(self, message_id: str) -> Tuple[bool, str, int]:
        """
        Rollback project state to a specific message checkpoint using reverse patches.
        
        Args:
            message_id: The message ID to rollback to
            
        Returns:
            Tuple of (success, message, files_restored)
        """
        print(f"🔍 [Rollback] Starting rollback to message: {message_id}")
        print(f"🔍 [Rollback] Total checkpoints in ledger: {len(self._ledger)}")
        
        # Find the target checkpoint index
        target_idx = None
        for i, entry in enumerate(self._ledger):
            if entry.get('message_id') == message_id:
                target_idx = i
                print(f"🔍 [Rollback] Found target at index {i}")
                break
        
        if target_idx is None:
            # No checkpoint found for this message - might be before any edits
            # In this case, rollback ALL checkpoints
            print(f"⚠️ [Checkpoint] No checkpoint for message {message_id[:8]}..., rolling back all")
            target_idx = -1  # Will restore everything from newest to oldest
        
        # Get all entries AFTER the target (the "future" to undo)
        future_entries = self._ledger[target_idx + 1:] if target_idx >= 0 else self._ledger[:]
        
        print(f"🔍 [Rollback] Need to undo {len(future_entries)} checkpoint(s)")
        
        if not future_entries:
            print(f"✅ [Rollback] No changes to rollback")
            return True, "No changes to rollback", 0
        
        files_restored = 0
        errors = []
        
        # Iterate BACKWARDS (newest -> oldest) to properly undo changes
        # This is CRITICAL: Apply patches in reverse chronological order
        for entry_idx, entry in enumerate(reversed(future_entries)):
            # Handle both old format (backup_files) and new format (files)
            file_list = entry.get('files', entry.get('backup_files', []))
            
            print(f"🔍 [Rollback] Processing checkpoint {entry_idx + 1}/{len(future_entries)}: {len(file_list)} file(s)")
            
            for file_info in file_list:
                file_path = file_info.get('path')
                mode = file_info.get('mode', 'backup')  # Default to backup for old entries
                
                print(f"🔍 [Rollback]   - File: {file_path}, Mode: {mode}")
                
                # Resolve target path - CRITICAL: Use .resolve() for normalization
                if os.path.isabs(file_path):
                    abs_path = Path(file_path).resolve()
                else:
                    abs_path = (self.project_root / file_path).resolve()
                
                # 🛑 CRITICAL EXCLUSION: DO NOT RESTORE/DELETE INTERNAL METADATA
                if self._is_excluded(abs_path):
                    print(f"🛑 [Rollback] Skipped internal file: {abs_path}")
                    continue  # Skip to next file
                
                # Phase 2 (T1.5): Pre-flight hash integrity check
                safe, integrity_msg = self._verify_file_integrity(abs_path, file_info)
                if not safe:
                    print(f"🛑 [Rollback] {integrity_msg}")
                    errors.append(integrity_msg)
                    continue
                
                try:
                    if mode == 'patch' and DMP_AVAILABLE and self.dmp:
                        # PATCH MODE: Apply reverse patch
                        reverse_patch_text = file_info.get('reverse_patch')
                        file_existed = file_info.get('existed', True)
                        
                        if not abs_path.exists():
                            # File doesn't exist - cannot apply patch
                            if file_existed:
                                print(f"⚠️ [Rollback] File missing, cannot apply patch: {file_path}")
                                errors.append(f"File missing: {file_path}")
                            continue
                        
                        # Read current file content
                        with open(abs_path, 'r', encoding='utf-8-sig') as f:
                            current_content = f.read()
                        
                        # Parse and apply the reverse patch
                        patches = self.dmp.patch_fromText(reverse_patch_text)
                        restored_content, results = self.dmp.patch_apply(patches, current_content)
                        
                        # Check if all patches applied successfully
                        if not all(results):
                            print(f"⚠️ [Rollback] Some patches failed for: {file_path}")
                            print(f"   Results: {results}")
                            # Still try to write what we got
                        
                        # Write or delete based on whether file existed before
                        if not file_existed:
                            # File was CREATED — delete it instead of writing empty content
                            if abs_path.exists():
                                ide_write_ledger.remove(abs_path)
                            print(f"🗑️ [Rollback] Deleted created file (patch path): {file_path}")
                        else:
                            abs_path.parent.mkdir(parents=True, exist_ok=True)
                            with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                                f.write(restored_content)
                            print(f"↩️ [Rollback] Applied reverse patch to: {file_path}")
                        files_restored += 1
                        
                    else:
                        # BACKUP MODE: Restore from backup file (legacy/fallback)
                        backup_ref = file_info.get('backup_ref')
                        file_existed = file_info.get('existed', True)
                        
                        if not file_existed:
                            # This is a CREATION checkpoint (file didn't exist before)
                            # The backup is EMPTY (pre-creation state)
                            # DO NOT restore from it - only delete if needed
                            
                            # Check if this file appears in earlier checkpoints
                            # If it does, it means we're NOT rolling back past creation
                            should_delete = True
                            for prev_entry in self._ledger[:target_idx + 1] if target_idx >= 0 else []:
                                prev_files = prev_entry.get('files', prev_entry.get('backup_files', []))
                                for prev_file in prev_files:
                                    if prev_file.get('path') == file_path:
                                        should_delete = False
                                        break
                                if not should_delete:
                                    break
                            
                            if should_delete and abs_path.exists():
                                # Rolling back PAST creation - delete the file
                                ide_write_ledger.remove(abs_path)
                                print(f"🗑️ [Rollback] Deleted new file (rolling back past creation): {file_path}")
                                files_restored += 1
                            else:
                                # Rolling back TO creation or AFTER - keep the file as-is
                                print(f"⏭️ [Rollback] Skipped creation checkpoint for: {file_path} (file preserved)")
                        else:
                            # File existed - restore from backup
                            if backup_ref:
                                backup_path = self.checkpoints_dir / backup_ref
                                if backup_path.exists():
                                    with open(backup_path, 'r', encoding='utf-8-sig') as f:
                                        content = f.read()
                                    # Ensure parent directory exists
                                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                                    with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                                        f.write(content)
                                    print(f"↩️ [Rollback] Restored from backup: {file_path}")
                                    files_restored += 1
                                else:
                                    print(f"⚠️ [Rollback] Backup not found: {backup_ref}")
                                    continue
                            else:
                                print(f"⚠️ [Rollback] No backup_ref for existing file: {file_path}")
                                continue
                    
                except Exception as e:
                    error_msg = f"Failed to restore {file_path}: {e}"
                    print(f"❌ [Rollback] {error_msg}")
                    errors.append(error_msg)
        
        if errors:
            # SAFETY: If errors occurred, DO NOT delete backups or truncate ledger.
            # This allows the user to resolve the issue (e.g. close file locks) and retry.
            return False, f"Partial rollback: {len(errors)} errors. History preserved for retry.", files_restored

        # Only clean up if restoration was successful
        # Clean up: delete the backup files we just used
        # NOTE: Check backup_ref presence, NOT mode == 'backup'.
        # create_delta_checkpoint uses mode='dual', so mode-only check missed cleanup.
        for entry in future_entries:
            file_list = entry.get('files', entry.get('backup_files', []))
            for file_info in file_list:
                backup_ref = file_info.get('backup_ref')
                if backup_ref:
                    backup_path = self.checkpoints_dir / backup_ref
                    try:
                        if backup_path.exists():
                            backup_path.unlink()
                    except Exception:
                        pass
        
        # Remove future entries from ledger
        if target_idx >= 0:
            self._ledger = self._ledger[:target_idx + 1]
        else:
            self._ledger = []
        self._save_ledger()
        
        return True, f"Successfully rolled back {files_restored} file(s)", files_restored
    
    def get_checkpoint_for_message(self, message_id: str) -> Optional[Dict]:
        """Get checkpoint info for a specific message."""
        for entry in self._ledger:
            if entry.get('message_id') == message_id:
                return entry
        return None
    
    def preview_rollback(self, message_id: str) -> List[Dict[str, str]]:
        """
        DEPRECATED: Use preview_rollback_by_ids instead.
        Legacy method kept for compatibility.
        """
        print(f"⚠️ [Preview] Using legacy preview_rollback - consider using preview_rollback_by_ids")
        
        # Find the target checkpoint index
        target_idx = None
        for i, entry in enumerate(self._ledger):
            if entry.get('message_id') == message_id:
                target_idx = i
                break
        
        if target_idx is None:
            target_idx = -1
        
        # Get all entries AFTER the target
        future_entries = self._ledger[target_idx + 1:] if target_idx >= 0 else self._ledger[:]
        
        # Extract message IDs from future entries
        dead_msg_ids = []
        for entry in future_entries:
            msg_id = entry.get('message_id')
            if msg_id and msg_id not in dead_msg_ids:
                dead_msg_ids.append(msg_id)
        
        # Use the new scoped method
        return self.preview_rollback_by_ids(dead_msg_ids)
    
    def preview_rollback_by_ids(self, dead_msg_ids: List[str]) -> List[Dict[str, str]]:
        """
        Phase 32 FIX: Preview what would happen if we reverted SPECIFIC messages.
        Uses PRECISE UNDO logic - only shows files attached to the given message IDs.
        
        Args:
            dead_msg_ids: List of message IDs that will be deleted
            
        Returns:
            List of dicts: [{"file": "path", "action": "DELETE"|"REVERT", "stats": "+2 -1"}, ...]
        """
        print(f"🔍 [Preview] SCOPED analysis for message IDs: {dead_msg_ids}")
        
        if not dead_msg_ids:
            print(f"🔍 [Preview] No message IDs provided - nothing to preview")
            return []
        
        # Phase 1: Identify which checkpoints belong to dead messages
        entries_to_preview = []
        for entry in self._ledger:
            entry_msg_id = entry.get('message_id')
            if entry_msg_id in dead_msg_ids:
                entries_to_preview.append(entry)
                print(f"🎯 [Preview] Including checkpoint: {entry_msg_id}")
        
        if not entries_to_preview:
            print(f"🔍 [Preview] No checkpoints found for those message IDs")
            return []
        
        def _count_patch_stats(reverse_patch_text: str) -> Tuple[int, int]:
            if not reverse_patch_text:
                return 0, 0
            lines = reverse_patch_text.split('\n')
            additions = sum(1 for line in lines if line.startswith('+') and not line.startswith('+++'))
            deletions = sum(1 for line in lines if line.startswith('-') and not line.startswith('---'))
            return additions, deletions

        impact_list = []
        impact_by_file = {}  # abs path key -> {impact, adds, dels}

        # Phase 2: Analyze each checkpoint's impact
        for entry in reversed(entries_to_preview):  # Newest -> oldest
            file_list = entry.get('files', entry.get('backup_files', []))
            
            for file_info in file_list:
                file_path = file_info.get('path')
                mode = file_info.get('mode', 'backup')
                if not file_path:
                    continue
                
                # Skip internal metadata files
                if os.path.isabs(file_path):
                    abs_path = Path(file_path).resolve()
                else:
                    abs_path = (self.project_root / file_path).resolve()
                
                if self._is_excluded(abs_path):
                    continue

                path_key = os.path.normcase(str(abs_path))
                existing_impact = impact_by_file.get(path_key)
                
                # Determine action
                file_existed = file_info.get('existed', True)
                reverse_patch_text = file_info.get('reverse_patch', '') if mode in ('patch', 'dual') else ''
                additions, deletions = _count_patch_stats(reverse_patch_text)

                if existing_impact is None:
                    action = "DELETE" if not file_existed else "REVERT"
                    impact = {
                        "file": file_path,
                        "action": action,
                        "stats": ""
                    }

                    if action == "REVERT" and (additions > 0 or deletions > 0):
                        impact["stats"] = f"+{additions} -{deletions}"

                    impact_list.append(impact)
                    impact_by_file[path_key] = {
                        "impact": impact,
                        "adds": additions if action == "REVERT" else 0,
                        "dels": deletions if action == "REVERT" else 0,
                    }
                    continue

                # Existing impact means this file also had older dead checkpoints.
                # Oldest dead checkpoint decides final net action at target boundary.
                if not file_existed:
                    existing_impact["impact"]["action"] = "DELETE"
                    existing_impact["impact"]["stats"] = ""
                    existing_impact["adds"] = 0
                    existing_impact["dels"] = 0
                    continue

                if existing_impact["impact"].get("action") == "REVERT" and (additions > 0 or deletions > 0):
                    existing_impact["adds"] += additions
                    existing_impact["dels"] += deletions
                    existing_impact["impact"]["stats"] = f"+{existing_impact['adds']} -{existing_impact['dels']}"

        print(f"✅ [Preview] SCOPED result: {len(impact_list)} file impact(s)")
        return impact_list
    
    def revert_and_remove_by_message_ids(self, dead_msg_ids: List[str]) -> Tuple[bool, str, int]:
        """
        Revert specific checkpoints associated with deleted messages, then remove them.
        This is the PRECISE UNDO system that only reverts exact checkpoints.
        
        CRITICAL: This fixes the bug where reverting a User Message (which has no checkpoint)
        would cause rollback_to() to default to index -1 and nuke everything.
        
        Args:
            dead_msg_ids: List of message IDs being deleted (may include non-checkpoint IDs)
            
        Returns:
            Tuple of (success, status_message, files_restored_count)
        """
        if not dead_msg_ids:
            return True, "No messages to revert", 0
        
        # CRITICAL FIX: Reload ledger from disk before searching.
        # Multiple CheckpointManager instances (tool executor vs singleton) write to
        # the same ledger file. The singleton's in-memory _ledger may be stale if
        # checkpoints were created by a different instance (e.g., ToolExecutor).
        self._ledger = self._load_ledger()
        
        print(f"🎯 [Precise Undo] Starting revert for message IDs: {dead_msg_ids}")
        print(f"🎯 [Precise Undo] Ledger has {len(self._ledger)} entries after reload")
        
        # PHASE 1: Identify which message IDs actually have checkpoints
        entries_to_revert = []
        keep_indices = []
        
        dead_msg_set = set(dead_msg_ids)
        
        for i, entry in enumerate(self._ledger):
            msg_id = entry.get('message_id')
            if msg_id in dead_msg_set:
                entries_to_revert.append(entry)
                print(f"✓ [Precise Undo] Found checkpoint for: {msg_id}")
            else:
                keep_indices.append(i)
        
        if not entries_to_revert:
            print(f"ℹ️ [Precise Undo] No checkpoints found for any of the deleted messages")
            return True, "No checkpoints to revert (safe)", 0
        
        # PHASE 2: Sort Newest -> Oldest (CRITICAL for correctness)
        # Must undo most recent changes first, like peeling layers backward
        entries_to_revert.sort(key=lambda x: x.get('timestamp', 0), reverse=True)
        
        print(f"📋 [Precise Undo] Reverting {len(entries_to_revert)} checkpoint(s) in reverse order")
        
        files_restored = 0
        errors = []
        
        # PHASE 3: Undo each checkpoint (newest to oldest)
        for entry in entries_to_revert:
            msg_id = entry.get('message_id')
            file_list = entry.get('files', entry.get('backup_files', []))
            
            print(f"↩️ [Precise Undo] Reverting checkpoint: {msg_id}")
            
            for file_info in file_list:
                file_path = file_info.get('path')
                mode = file_info.get('mode', 'backup')
                
                # Resolve target path
                if os.path.isabs(file_path):
                    abs_path = Path(file_path).resolve()
                else:
                    abs_path = (self.project_root / file_path).resolve()
                
                # Skip internal files
                if self._is_excluded(abs_path):
                    print(f"🛑 [Precise Undo] Skipped internal file: {abs_path}")
                    continue
                
                # Phase 2 (T1.5): Pre-flight hash integrity check
                safe, integrity_msg = self._verify_file_integrity(abs_path, file_info)
                if not safe:
                    print(f"🛑 [Precise Undo] {integrity_msg}")
                    errors.append(integrity_msg)
                    continue
                
                try:
                    # Try patch first (if available), fallback to backup if it fails
                    reverse_patch_text = file_info.get('reverse_patch')
                    backup_ref = file_info.get('backup_ref')
                    file_existed = file_info.get('existed', True)
                    patch_success = False
                    
                    # STRATEGY 1: Try reverse patch (fast, efficient)
                    if reverse_patch_text and DMP_AVAILABLE and self.dmp and abs_path.exists():
                        print(f"🔄 [Precise Undo] Attempting reverse patch: {file_path}")
                        
                        try:
                            # Read current content
                            with open(abs_path, 'r', encoding='utf-8-sig') as f:
                                current_content = f.read()
                            
                            # Apply reverse patch
                            patches = self.dmp.patch_fromText(reverse_patch_text)
                            restored_content, success_flags = self.dmp.patch_apply(patches, current_content)
                            
                            if all(success_flags):
                                if not file_existed:
                                    # File was CREATED by the LLM — delete it entirely
                                    # instead of writing empty content back to disk
                                    if abs_path.exists():
                                        ide_write_ledger.remove(abs_path)
                                    print(f"🗑️ [Precise Undo] Deleted created file (patch path): {file_path}")
                                else:
                                    # File existed before — write restored content
                                    with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                                        f.write(restored_content)
                                    print(f"✅ [Precise Undo] Patch applied successfully: {file_path}")
                                files_restored += 1
                                patch_success = True
                            else:
                                print(f"⚠️ [Precise Undo] Patch failed - trying backup fallback...")
                        except Exception as patch_err:
                            print(f"⚠️ [Precise Undo] Patch error: {patch_err} - trying backup fallback...")
                    
                    # STRATEGY 2: Fallback to backup (guaranteed to work)
                    if not patch_success:
                        if not file_existed:
                            # This was a new file creation - delete it
                            if abs_path.exists():
                                ide_write_ledger.remove(abs_path)
                                print(f"🗑️ [Precise Undo] Deleted new file: {file_path}")
                                files_restored += 1
                        elif backup_ref:
                            # File existed - restore from backup
                            backup_path = self.checkpoints_dir / backup_ref
                            if backup_path.exists():
                                with open(backup_path, 'r', encoding='utf-8-sig') as f:
                                    content = f.read()
                                abs_path.parent.mkdir(parents=True, exist_ok=True)
                                with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                                    f.write(content)
                                print(f"↩️ [Precise Undo] Restored from backup: {file_path}")
                                files_restored += 1
                            else:
                                error_msg = f"Backup file not found: {backup_ref} for {file_path}"
                                print(f"⚠️ [Precise Undo] {error_msg}")
                                errors.append(error_msg)
                        else:
                            error_msg = f"No backup reference for {file_path} - cannot revert"
                            print(f"⚠️ [Precise Undo] {error_msg}")
                            errors.append(error_msg)
                
                except Exception as e:
                    error_msg = f"Failed to revert {file_path}: {e}"
                    print(f"❌ [Precise Undo] {error_msg}")
                    errors.append(error_msg)
        
        # PHASE 4: Clean up ledger (remove reverted checkpoints)
        if errors:
            return False, f"Partial revert: {len(errors)} errors. Ledger preserved.", files_restored
        
        print(f"🧹 [Precise Undo] Cleaning up {len(entries_to_revert)} checkpoint(s) from ledger")
        
        # Remove reverted checkpoints and their backup files
        # NOTE: Check for backup_ref presence, NOT mode == 'backup'.
        # create_delta_checkpoint sets mode='dual' (patch+backup), so the old
        # mode-only check silently skipped cleanup for every dual-mode entry.
        for entry in entries_to_revert:
            file_list = entry.get('files', entry.get('backup_files', []))
            for file_info in file_list:
                backup_ref = file_info.get('backup_ref')
                if backup_ref:
                    backup_path = self.checkpoints_dir / backup_ref
                    try:
                        if backup_path.exists():
                            backup_path.unlink()
                            print(f"🗑️ [Precise Undo] Deleted backup: {backup_ref}")
                    except Exception as e:
                        print(f"⚠️ [Precise Undo] Failed to delete backup: {e}")
        
        # Update ledger
        self._ledger = [self._ledger[i] for i in keep_indices]
        self._save_ledger()
        
        print(f"✅ [Precise Undo] Successfully reverted {files_restored} file(s)")
        return True, f"Reverted {len(entries_to_revert)} checkpoint(s), {files_restored} file(s) restored", files_restored
    
    def revert_specific_file(self, message_id: str, file_path: str) -> Tuple[bool, str]:
        """
        Phase 27: Granular Undo - Revert a SPECIFIC file from a specific message.
        Creates a NEW ledger entry to record this revert (audit trail).
        
        Args:
            message_id: Message ID that created the change
            file_path: Specific file to revert
            
        Returns:
            Tuple of (success, message)
        """
        print(f"🎯 [Granular Undo] Reverting file: {file_path} from message: {message_id[:16]}...")
        
        # CRITICAL: Reload ledger from disk to pick up checkpoints created by
        # staging.accept() or other ToolExecutor instances (same fix as
        # revert_and_remove_by_message_ids).
        self._ledger = self._load_ledger()
        
        # Find the checkpoint entry for this message
        target_checkpoint = None
        for entry in self._ledger:
            if entry.get('message_id') == message_id:
                target_checkpoint = entry
                break
        
        if not target_checkpoint:
            print(f"❌ [Granular Undo] No checkpoint for message {message_id}. Ledger has {len(self._ledger)} entries.")
            print(f"   Ledger message_ids: {[e.get('message_id','?')[:16] for e in self._ledger[-10:]]}")
            return False, f"Checkpoint not found for message {message_id}"
        
        # Phase 29 FIX: Use normalized path comparison for Windows compatibility.
        # Exact string match fails when paths differ in case or slash direction.
        def _norm(p):
            return os.path.normcase(os.path.normpath(p))
        
        requested_norm = _norm(file_path)
        target_file = None
        for file_info in target_checkpoint.get('files', []):
            stored_path = file_info.get('path', '')
            if _norm(stored_path) == requested_norm:
                target_file = file_info
                break
        
        if not target_file:
            stored_paths = [fi.get('path','') for fi in target_checkpoint.get('files', [])]
            print(f"❌ [Granular Undo] Path mismatch. Requested (norm): {requested_norm}")
            print(f"   Stored paths (norm): {[_norm(p) for p in stored_paths]}")
            print(f"   Stored paths (raw):  {stored_paths}")
            return False, f"File {file_path} not found in checkpoint"
        
        # Resolve path
        if os.path.isabs(file_path):
            abs_path = Path(file_path).resolve()
        else:
            abs_path = (self.project_root / file_path).resolve()
        
        # Skip internal files
        if self._is_excluded(abs_path):
            return False, f"Cannot revert internal file: {abs_path}"
        
        # Phase 2 (T1.5): Pre-flight hash integrity check
        safe, integrity_msg = self._verify_file_integrity(abs_path, target_file)
        if not safe:
            print(f"🛑 [Granular Undo] {integrity_msg}")
            return False, integrity_msg
        
        try:
            reverse_patch_text = target_file.get('reverse_patch')
            backup_ref = target_file.get('backup_ref')
            file_existed = target_file.get('existed', True)
            patch_success = False
            
            # STRATEGY 1: Try reverse patch
            if reverse_patch_text and DMP_AVAILABLE and self.dmp and abs_path.exists():
                print(f"🔄 [Granular Undo] Attempting reverse patch")
                
                try:
                    with open(abs_path, 'r', encoding='utf-8-sig') as f:
                        current_content = f.read()
                    
                    patches = self.dmp.patch_fromText(reverse_patch_text)
                    restored_content, success_flags = self.dmp.patch_apply(patches, current_content)
                    
                    if all(success_flags):
                        if not file_existed:
                            # File was CREATED — delete it entirely
                            if abs_path.exists():
                                ide_write_ledger.remove(abs_path)
                            print(f"🗑️ [Granular Undo] Deleted created file (patch path)")
                        else:
                            with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                                f.write(restored_content)
                            print(f"✅ [Granular Undo] Patch applied successfully")
                        patch_success = True
                    else:
                        print(f"⚠️ [Granular Undo] Patch failed - trying backup fallback...")
                except Exception as patch_err:
                    print(f"⚠️ [Granular Undo] Patch error: {patch_err} - trying backup fallback...")
            
            # STRATEGY 2: Fallback to backup
            if not patch_success:
                if not file_existed:
                    # This was a new file creation - delete it
                    if abs_path.exists():
                        ide_write_ledger.remove(abs_path)
                        print(f"🗑️ [Granular Undo] Deleted new file")
                elif backup_ref:
                    backup_path = self.checkpoints_dir / backup_ref
                    if backup_path.exists():
                        with open(backup_path, 'r', encoding='utf-8-sig') as f:
                            content = f.read()
                        abs_path.parent.mkdir(parents=True, exist_ok=True)
                        with ide_write_ledger.writing(abs_path), open(abs_path, 'w', encoding='utf-8') as f:
                            f.write(content)
                        print(f"↩️ [Granular Undo] Restored from backup")
                    else:
                        return False, f"Backup file not found: {backup_ref}"
                else:
                    return False, f"No backup reference for {file_path}"
            
            # Create audit trail entry (NEW checkpoint marking this revert)
            timestamp = int(datetime.now().timestamp() * 1000)
            revert_checkpoint = {
                "timestamp": timestamp,
                "message_id": f"revert_{message_id}_{timestamp}",
                "revert_action": True,
                "original_message_id": message_id,
                "files": [{
                    "path": file_path,
                    "action": "granular_undo"
                }],
                "created_at": datetime.now().isoformat()
            }
            
            self._ledger.append(revert_checkpoint)
            self._save_ledger()
            
            print(f"✅ [Granular Undo] Successfully reverted {file_path}")
            return True, f"Reverted {file_path}"
            
        except Exception as e:
            error_msg = f"Failed to revert {file_path}: {e}"
            print(f"❌ [Granular Undo] {error_msg}")
            return False, error_msg
    
    def remove_checkpoints_by_message_ids(self, message_ids: List[str]) -> int:
        """
        Remove checkpoints associated with specific message IDs.
        Used when deleting a chat to clean up orphaned checkpoints.
        
        Args:
            message_ids: List of message IDs to remove
            
        Returns:
            Number of checkpoints removed
        """
        if not message_ids:
            return 0
        
        message_id_set = set(message_ids)
        
        # Partition into kept vs removed BEFORE mutating the ledger
        kept = []
        removed = []
        for cp in self._ledger:
            if cp.get('message_id') in message_id_set:
                removed.append(cp)
            else:
                kept.append(cp)
        
        removed_count = len(removed)
        
        if removed_count > 0:
            self._ledger = kept
            self._save_ledger()
            
            # Collect all backup_refs still referenced by remaining checkpoints
            surviving_refs = set()
            for cp in self._ledger:
                for f in cp.get('files', cp.get('backup_files', [])):
                    ref = f.get('backup_ref')
                    if ref:
                        surviving_refs.add(ref)
            
            # Delete backup files from REMOVED entries that are no longer referenced
            for cp in removed:
                for file_entry in cp.get('files', cp.get('backup_files', [])):
                    backup_ref = file_entry.get('backup_ref')
                    if backup_ref and backup_ref not in surviving_refs:
                        backup_path = self.checkpoints_dir / backup_ref
                        try:
                            if backup_path.exists():
                                backup_path.unlink()
                                print(f"🗑️ [Checkpoint] Deleted orphaned backup: {backup_ref}")
                        except Exception as e:
                            print(f"⚠️ [Checkpoint] Failed to delete backup {backup_ref}: {e}")
            
            print(f"✅ [Checkpoint] Removed {removed_count} checkpoint(s) for deleted chat")
        
        return removed_count
    
    def get_all_message_ids(self) -> List[str]:
        """
        Get all message IDs tracked in checkpoints.
        
        Returns:
            List of unique message IDs
        """
        return list(set(cp.get('message_id') for cp in self._ledger if cp.get('message_id')))
    
    def get_stats(self) -> Dict:
        """Get statistics about checkpoints and storage efficiency."""
        total_files = 0
        patch_mode_count = 0
        backup_mode_count = 0
        total_patch_size = 0
        
        for entry in self._ledger:
            file_list = entry.get('files', entry.get('backup_files', []))
            total_files += len(file_list)
            
            for file_info in file_list:
                mode = file_info.get('mode', 'backup')
                if mode == 'patch':
                    patch_mode_count += 1
                    # Calculate patch size
                    reverse_patch = file_info.get('reverse_patch', '')
                    total_patch_size += len(reverse_patch)
                else:
                    backup_mode_count += 1
        
        # Calculate physical storage size (backup files)
        storage_size = 0
        if self.checkpoints_dir.exists():
            for f in self.checkpoints_dir.iterdir():
                if f.is_file():
                    storage_size += f.stat().st_size
        
        stats = {
            "total_checkpoints": len(self._ledger),
            "total_files": total_files,
            "patch_mode_files": patch_mode_count,
            "backup_mode_files": backup_mode_count,
            "patch_data_bytes": total_patch_size,
            "patch_data_kb": round(total_patch_size / 1024, 2),
            "backup_storage_bytes": storage_size,
            "backup_storage_mb": round(storage_size / (1024 * 1024), 2),
            "mode": "PATCH" if DMP_AVAILABLE else "BACKUP"
        }
        
        # Calculate efficiency ratio if we have both
        if patch_mode_count > 0 and backup_mode_count > 0:
            avg_patch_size = total_patch_size / patch_mode_count if patch_mode_count > 0 else 0
            avg_backup_size = storage_size / backup_mode_count if backup_mode_count > 0 else 0
            if avg_backup_size > 0:
                stats["efficiency_ratio"] = round(avg_patch_size / avg_backup_size * 100, 2)
        
        return stats
    
    def cleanup_old_checkpoints(self, keep_count: int = 50) -> int:
        """
        Remove old checkpoints to save space.
        
        Args:
            keep_count: Number of recent checkpoints to keep
            
        Returns:
            Number of checkpoints removed
        """
        if len(self._ledger) <= keep_count:
            return 0
        
        # Get entries to remove
        to_remove = self._ledger[:-keep_count]
        removed = 0
        
        for entry in to_remove:
            for backup_info in entry.get('backup_files', []):
                backup_ref = backup_info.get('backup_ref')
                backup_path = self.checkpoints_dir / backup_ref
                try:
                    if backup_path.exists():
                        backup_path.unlink()
                        removed += 1
                except Exception:
                    pass
        
        self._ledger = self._ledger[-keep_count:]
        self._save_ledger()
        
        print(f"🧹 [Checkpoint] Cleaned up {removed} old backups")
        return removed


# Singleton instance
_checkpoint_manager: Optional[CheckpointManager] = None


def get_checkpoint_manager(project_root: str = None) -> CheckpointManager:
    """Get or create the singleton CheckpointManager instance."""
    global _checkpoint_manager
    if _checkpoint_manager is None:
        if project_root is None:
            # Default to parent of server directory
            project_root = str(Path(__file__).parent.parent)
        _checkpoint_manager = CheckpointManager(project_root)
    return _checkpoint_manager


# Quick test
if __name__ == "__main__":
    import sys
    import tempfile
    
    # Force UTF-8 for test suite output (Windows cp1252 can't handle emojis)
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding='utf-8')
    
    # Test with temp directory
    with tempfile.TemporaryDirectory() as tmpdir:
        manager = CheckpointManager(tmpdir)
        
        # Create a test file
        test_file = os.path.join(tmpdir, "test.txt")
        with open(test_file, 'w') as f:
            f.write("Original content")
        
        # Create checkpoint
        cp = manager.create_checkpoint("msg_001", ["test.txt"])
        print(f"Created checkpoint: {cp}")
        
        # Modify the file
        with open(test_file, 'w') as f:
            f.write("Modified content")
        
        # Create another checkpoint
        manager.create_checkpoint("msg_002", ["test.txt"])
        
        # Rollback
        success, msg, count = manager.rollback_to("msg_001")
        print(f"Rollback: {success}, {msg}, {count} files")
        
        # Verify
        with open(test_file, 'r') as f:
            content = f.read()
        print(f"Content after rollback: {content}")
        
        print(f"Stats: {manager.get_stats()}")
