"""
Phase 17: Persistent Memory — Governed Storage with Approval + Audit + Rollback
================================================================================
Per-project, version-controlled JSON store for AI-proposed and user-created
persistent memories. Every mutation is audited with before/after snapshots and
is fully reversible via deterministic rollback.

Design Principles:
- Workspace isolation: each project gets its own memories.json
- Atomic writes: tmp + os.replace() — no partial/corrupt files on crash
- Optimistic concurrency: version field incremented on every write;
  expected_version mismatch returns conflict signal
- Audit completeness: every mutation writes exactly one JSONL entry
- Deterministic rollback: given an audit entry, the inverse can be derived
- Non-fatal: all errors are caught and returned as (success, error) tuples

Storage Priority:
1. {project_root}/.pinpals/memories.json  (preferred)
2. relay/workspaces/{project_id}/memories.json  (fallback)

Audit Log:
- {project_root}/.pinpals/memory_audit.log.jsonl  (append-only)
- Rotated at MAX_AUDIT_ENTRIES; older entries archived
"""

import hashlib
import json
import os
import re
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from server.core.locks import FileLockManager

# ================================================================
# Constants
# ================================================================

MEMORIES_VERSION = 1
MEMORIES_FILENAME = "memories.json"
AUDIT_LOG_FILENAME = "memory_audit.log.jsonl"
AUDIT_ARCHIVE_DIR = "memory_audit_archive"

MAX_MEMORY_ITEMS = 100
MAX_MEMORY_TEXT_LENGTH = 5_000
MAX_AUDIT_ENTRIES = 1_000

VALID_MEMORY_CATEGORIES = frozenset({
    "user_preference",
    "project_fact",
    "workflow",
    "constraint",
})

VALID_MEMORY_ACTIONS = frozenset({
    "create",
    "update",
    "delete",
})

VALID_MEMORY_SOURCES = frozenset({
    "tool",
    "ui",
    "rollback",
})

# Regex pattern for memory IDs: mem_ followed by 8 hex chars
_MEMORY_ID_PATTERN = re.compile(r"^mem_[a-f0-9]{8}$")


# ================================================================
# Default Schema
# ================================================================

def get_default_memories() -> Dict[str, Any]:
    """
    Return the canonical default memories schema (v1).
    """
    return {
        "version": MEMORIES_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "items": [],
    }


def generate_memory_id() -> str:
    """
    Generate a unique memory ID in the format mem_{8 hex chars}.
    Uses uuid4 for randomness.
    """
    return "mem_" + uuid4().hex[:8]


# ================================================================
# Path Resolution
# ================================================================

def resolve_memories_path(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Determine the storage path for memories.json.

    Priority:
    1. {project_root}/.pinpals/memories.json  (preferred)
    2. relay/workspaces/{project_id}/memories.json  (fallback)

    Args:
        project_root: Absolute path to the active project root (may be None).
        relay_dir: Absolute path to the relay directory.
        project_id: MD5 hash of the project path (for workspace fallback).

    Returns:
        (absolute_path, location_type) where location_type is
        "project" or "workspace".
    """
    # Preferred: project-local .pinpals directory
    if project_root:
        pinpals_dir = os.path.join(project_root, ".pinpals")
        preferred_path = os.path.join(pinpals_dir, MEMORIES_FILENAME)

        # Check if we can write to the project root
        if _is_writable_dir(project_root):
            return (preferred_path, "project")

    # Fallback: relay/workspaces/{project_id}/
    if project_id:
        workspace_path = os.path.join(
            relay_dir, "workspaces", project_id, MEMORIES_FILENAME
        )
        return (workspace_path, "workspace")

    # Last resort: relay directory itself
    fallback_path = os.path.join(relay_dir, MEMORIES_FILENAME)
    return (fallback_path, "relay")


def resolve_audit_path(project_root: Optional[str]) -> str:
    """
    Determine the storage path for the audit log.

    Always in .pinpals/ alongside memories.json.

    Args:
        project_root: Absolute path to the active project root.

    Returns:
        Absolute path to the audit log file.
    """
    if project_root:
        return os.path.join(project_root, ".pinpals", AUDIT_LOG_FILENAME)
    # Fallback: current working directory (should not happen in practice)
    return os.path.join(".", ".pinpals", AUDIT_LOG_FILENAME)


def _is_writable_dir(dir_path: str) -> bool:
    """Check if a directory exists and is writable (or can be created)."""
    try:
        if os.path.isdir(dir_path):
            return os.access(dir_path, os.W_OK)
        # Parent must be writable to create the dir
        parent = os.path.dirname(dir_path)
        return os.path.isdir(parent) and os.access(parent, os.W_OK)
    except OSError:
        return False


# ================================================================
# Load / Init
# ================================================================

def load_or_init_memories(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, str]:
    """
    Load existing memories or create defaults.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory.
        project_id: MD5 hash of the project path.

    Returns:
        (memories_dict, storage_path, location_type)
    """
    storage_path, location_type = resolve_memories_path(
        project_root, relay_dir, project_id
    )

    if os.path.isfile(storage_path):
        try:
            with open(storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Ensure required keys exist (forward compatibility)
            if "version" not in data:
                data["version"] = MEMORIES_VERSION
            if "items" not in data:
                data["items"] = []
            if "updated_at" not in data:
                data["updated_at"] = datetime.now(timezone.utc).isoformat()

            return (data, storage_path, location_type)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ [Phase 17] Corrupt memories at {storage_path}: {e}")
            # Back up corrupt file
            try:
                corrupt_path = storage_path + ".corrupt"
                import shutil
                shutil.copy2(storage_path, corrupt_path)
                print(f"📦 [Phase 17] Backed up corrupt file to {corrupt_path}")
            except Exception:
                pass

    # Create defaults
    data = get_default_memories()

    # Persist the defaults
    save_memories(data, storage_path)

    return (data, storage_path, location_type)


# ================================================================
# Save (Atomic Write)
# ================================================================

def save_memories(data: Dict[str, Any], storage_path: str) -> None:
    """
    Atomically persist memories to disk.

    Protocol:
    1. Ensure parent directory exists
    2. Write to .tmp file with fsync
    3. os.replace() for atomic swap

    Uses FileLockManager for thread-safe concurrent access.
    Includes Windows retry logic for file locking (WinError 32).
    """
    parent_dir = os.path.dirname(storage_path)
    os.makedirs(parent_dir, exist_ok=True)

    tmp_path = storage_path + ".tmp"
    max_retries = 3
    base_delay = 0.05

    with FileLockManager.lock(storage_path):
        for attempt in range(max_retries):
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass

                os.replace(tmp_path, storage_path)
                return  # Success

            except PermissionError:
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    print(
                        f"⏳ [Phase 17] File locked, retrying in {delay:.2f}s "
                        f"(attempt {attempt + 1}/{max_retries})"
                    )
                    time.sleep(delay)
                    continue
                else:
                    print(f"❌ [Phase 17] Failed to save after {max_retries} attempts")
                    # Clean up tmp
                    if os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                    raise
            except Exception:
                # Clean up tmp on any other error
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
                raise


# ================================================================
# Audit Log
# ================================================================

def create_audit_entry(
    action: str,
    memory_id: str,
    before: Optional[Dict[str, Any]],
    after: Optional[Dict[str, Any]],
    actor: str,
    session_id: Optional[str] = None,
    project_id: Optional[str] = None,
    reason: str = "",
) -> Dict[str, Any]:
    """
    Create an audit log entry (pure function, no I/O).

    Args:
        action: One of "create", "update", "delete", "rollback".
        memory_id: The ID of the memory being mutated.
        before: Snapshot of the memory BEFORE the mutation (None for create).
        after: Snapshot of the memory AFTER the mutation (None for delete).
        actor: One of "ai", "user", "system".
        session_id: The session that initiated the mutation (None for UI).
        project_id: Project identifier for multi-project disambiguation.
        reason: Human-readable reason for the mutation.

    Returns:
        Audit entry dict ready for JSONL serialization.
    """
    # Compute a content fingerprint for integrity verification
    content_str = json.dumps(
        {"before": before, "after": after, "action": action, "memory_id": memory_id},
        sort_keys=True,
    )
    fingerprint = "sha256:" + hashlib.sha256(content_str.encode("utf-8")).hexdigest()[:16]

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "project_id": project_id,
        "session_id": session_id,
        "actor": actor,
        "action": action,
        "memory_id": memory_id,
        "before": before,
        "after": after,
        "reason": reason,
        "fingerprint": fingerprint,
    }


def append_audit_entry(entry: Dict[str, Any], audit_path: str) -> None:
    """
    Append a single audit entry to the JSONL audit log.
    Thread-safe via FileLockManager.

    Args:
        entry: Audit entry dict to serialize and append.
        audit_path: Absolute path to the audit log file.
    """
    parent_dir = os.path.dirname(audit_path)
    os.makedirs(parent_dir, exist_ok=True)

    with FileLockManager.lock(audit_path):
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass


def load_audit_entries(audit_path: str, limit: int = 50) -> List[Dict[str, Any]]:
    """
    Load the most recent audit entries from the log.

    Args:
        audit_path: Absolute path to the audit log file.
        limit: Maximum number of entries to return (most recent first).

    Returns:
        List of audit entry dicts, newest first.
    """
    if not os.path.isfile(audit_path):
        return []

    entries = []
    try:
        with open(audit_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        return []

    # Return most recent first, limited
    entries.reverse()
    return entries[:limit]


def find_audit_entry_by_ts(audit_path: str, ts: str) -> Optional[Dict[str, Any]]:
    """
    Find a specific audit entry by its timestamp.

    Args:
        audit_path: Absolute path to the audit log file.
        ts: ISO timestamp to search for.

    Returns:
        The matching audit entry, or None if not found.
    """
    if not os.path.isfile(audit_path):
        return None

    try:
        with open(audit_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    if entry.get("ts") == ts:
                        return entry
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass

    return None


def rotate_audit_log(audit_path: str) -> None:
    """
    Rotate the audit log if it exceeds MAX_AUDIT_ENTRIES.

    Protocol:
    1. Count lines in the log
    2. If > MAX_AUDIT_ENTRIES, keep the most recent MAX_AUDIT_ENTRIES
    3. Archive older entries to .pinpals/memory_audit_archive/audit_{timestamp}.jsonl
    4. Rewrite main log with retained entries

    Thread-safe via FileLockManager.
    """
    if not os.path.isfile(audit_path):
        return

    with FileLockManager.lock(audit_path):
        try:
            with open(audit_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return

        if len(lines) <= MAX_AUDIT_ENTRIES:
            return

        # Split: archive older, keep recent
        cutoff = len(lines) - MAX_AUDIT_ENTRIES
        to_archive = lines[:cutoff]
        to_keep = lines[cutoff:]

        # Archive older entries
        archive_dir = os.path.join(os.path.dirname(audit_path), AUDIT_ARCHIVE_DIR)
        os.makedirs(archive_dir, exist_ok=True)

        archive_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        archive_path = os.path.join(archive_dir, f"audit_{archive_ts}.jsonl")

        try:
            with open(archive_path, "w", encoding="utf-8") as f:
                f.writelines(to_archive)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            print(f"📦 [Phase 17] Archived {cutoff} audit entries to {archive_path}")
        except OSError as e:
            print(f"⚠️ [Phase 17] Failed to archive audit entries: {e}")
            return  # Don't truncate if archive failed

        # Rewrite main log with retained entries (atomic)
        tmp_path = audit_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.writelines(to_keep)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp_path, audit_path)
            print(f"🔄 [Phase 17] Rotated audit log: kept {len(to_keep)} entries")
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            raise


# ================================================================
# Validation
# ================================================================

def validate_memory_item(item: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Validate a single memory item's shape and contents.

    Returns:
        (is_valid, error_message) — error_message is "" on success.
    """
    if not isinstance(item, dict):
        return (False, "Memory item must be a JSON object")

    # id
    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        return (False, "Memory item.id must be a non-empty string")
    if not _MEMORY_ID_PATTERN.match(item_id):
        return (False, f"Memory item.id must match pattern mem_[a-f0-9]{{8}}, got '{item_id}'")

    # category
    category = item.get("category")
    if category not in VALID_MEMORY_CATEGORIES:
        return (
            False,
            f"Memory item.category must be one of {sorted(VALID_MEMORY_CATEGORIES)}, got '{category}'",
        )

    # text
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        return (False, "Memory item.text must be a non-empty string")
    if len(text) > MAX_MEMORY_TEXT_LENGTH:
        return (
            False,
            f"Memory item.text exceeds maximum length ({len(text)}/{MAX_MEMORY_TEXT_LENGTH})",
        )

    # enabled
    enabled = item.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        return (False, "Memory item.enabled must be a boolean")

    # source (optional but if present must be valid)
    source = item.get("source")
    if source is not None:
        if not isinstance(source, dict):
            return (False, "Memory item.source must be a JSON object")
        source_type = source.get("type")
        if source_type not in VALID_MEMORY_SOURCES:
            return (
                False,
                f"Memory item.source.type must be one of {sorted(VALID_MEMORY_SOURCES)}, got '{source_type}'",
            )

    return (True, "")


def validate_mutation(
    memories: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
) -> Tuple[bool, str]:
    """
    Validate that a proposed mutation is legal.

    Args:
        memories: Current memories dict.
        action: One of "create", "update", "delete".
        params: Mutation parameters (category, text, memory_id, etc.).

    Returns:
        (is_valid, error_message) — error_message is "" on success.
    """
    if action not in VALID_MEMORY_ACTIONS:
        return (False, f"action must be one of {sorted(VALID_MEMORY_ACTIONS)}, got '{action}'")

    items = memories.get("items", [])

    if action == "create":
        # Check item limit
        if len(items) >= MAX_MEMORY_ITEMS:
            return (
                False,
                f"Cannot create: maximum memory items reached ({len(items)}/{MAX_MEMORY_ITEMS})",
            )

        # Validate category
        category = params.get("category")
        if category not in VALID_MEMORY_CATEGORIES:
            return (
                False,
                f"category must be one of {sorted(VALID_MEMORY_CATEGORIES)}, got '{category}'",
            )

        # Validate text
        text = params.get("text", "")
        if not isinstance(text, str) or not text.strip():
            return (False, "text must be a non-empty string")
        if len(text) > MAX_MEMORY_TEXT_LENGTH:
            return (
                False,
                f"text exceeds maximum length ({len(text)}/{MAX_MEMORY_TEXT_LENGTH})",
            )

    elif action == "update":
        memory_id = params.get("memory_id")
        if not memory_id:
            return (False, "memory_id is required for update action")

        # Check item exists
        existing = _find_item_by_id(items, memory_id)
        if existing is None:
            return (False, f"Memory '{memory_id}' not found")

        # Validate new text if provided
        text = params.get("text")
        if text is not None:
            if not isinstance(text, str) or not text.strip():
                return (False, "text must be a non-empty string")
            if len(text) > MAX_MEMORY_TEXT_LENGTH:
                return (
                    False,
                    f"text exceeds maximum length ({len(text)}/{MAX_MEMORY_TEXT_LENGTH})",
                )

        # Validate category if provided
        category = params.get("category")
        if category is not None and category not in VALID_MEMORY_CATEGORIES:
            return (
                False,
                f"category must be one of {sorted(VALID_MEMORY_CATEGORIES)}, got '{category}'",
            )

    elif action == "delete":
        memory_id = params.get("memory_id")
        if not memory_id:
            return (False, "memory_id is required for delete action")

        existing = _find_item_by_id(items, memory_id)
        if existing is None:
            return (False, f"Memory '{memory_id}' not found")

    return (True, "")


def _find_item_by_id(items: List[Dict[str, Any]], memory_id: str) -> Optional[Dict[str, Any]]:
    """Find a memory item by its ID. Returns the item or None."""
    for item in items:
        if item.get("id") == memory_id:
            return item
    return None


def _find_item_index_by_id(items: List[Dict[str, Any]], memory_id: str) -> int:
    """Find the index of a memory item by its ID. Returns -1 if not found."""
    for i, item in enumerate(items):
        if item.get("id") == memory_id:
            return i
    return -1


# ================================================================
# Mutation (Pure Function — No I/O)
# ================================================================

def apply_memory_mutation(
    memories: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
    actor: str,
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    project_id: Optional[str] = None,
    reason: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    Apply a memory mutation (pure function — no disk I/O).

    Deep-copies the input to prevent mutation of the caller's data.

    Args:
        memories: Current memories dict (NOT mutated).
        action: One of "create", "update", "delete".
        params: Mutation parameters (category, text, memory_id, etc.).
        actor: One of "ai", "user", "system".
        session_id: Session that initiated the mutation.
        message_id: Message that triggered the mutation.
        project_id: Project identifier.
        reason: Human-readable reason for the mutation.

    Returns:
        (updated_memories, audit_entry, success, error_message)
        - On success: (new_dict, audit_entry, True, "")
        - On failure: (original, {}, False, error_msg)
    """
    # Validate first
    is_valid, error = validate_mutation(memories, action, params)
    if not is_valid:
        return (memories, {}, False, error)

    # Deep-copy to prevent mutation of input
    updated = deepcopy(memories)
    items = updated.get("items", [])
    now_iso = datetime.now(timezone.utc).isoformat()

    before_snapshot = None
    after_snapshot = None
    memory_id = params.get("memory_id", "")

    # Determine source based on actor
    source_type = "tool" if actor == "ai" else ("rollback" if actor == "system" else "ui")

    if action == "create":
        memory_id = generate_memory_id()
        new_item = {
            "id": memory_id,
            "category": params["category"],
            "text": params["text"].strip(),
            "enabled": params.get("enabled", True),
            "created_at": now_iso,
            "updated_at": now_iso,
            "created_by": actor if actor in ("ai", "user") else "system",
            "source": {
                "type": source_type,
                "session_id": session_id,
                "message_id": message_id,
            },
        }
        items.append(new_item)
        before_snapshot = None
        after_snapshot = deepcopy(new_item)

    elif action == "update":
        memory_id = params["memory_id"]
        idx = _find_item_index_by_id(items, memory_id)
        # idx guaranteed >= 0 by validate_mutation

        before_snapshot = deepcopy(items[idx])

        # Apply updates
        if "text" in params and params["text"] is not None:
            items[idx]["text"] = params["text"].strip()
        if "category" in params and params["category"] is not None:
            items[idx]["category"] = params["category"]
        if "enabled" in params and params["enabled"] is not None:
            items[idx]["enabled"] = params["enabled"]
        items[idx]["updated_at"] = now_iso

        after_snapshot = deepcopy(items[idx])

    elif action == "delete":
        memory_id = params["memory_id"]
        idx = _find_item_index_by_id(items, memory_id)
        # idx guaranteed >= 0 by validate_mutation

        before_snapshot = deepcopy(items[idx])
        items.pop(idx)
        after_snapshot = None

    # Update the memories dict
    updated["items"] = items
    updated["version"] = memories.get("version", MEMORIES_VERSION) + 1
    updated["updated_at"] = now_iso

    # Create audit entry
    audit_entry = create_audit_entry(
        action=action,
        memory_id=memory_id,
        before=before_snapshot,
        after=after_snapshot,
        actor=actor,
        session_id=session_id,
        project_id=project_id,
        reason=reason,
    )

    return (updated, audit_entry, True, "")


# ================================================================
# Rollback
# ================================================================

def rollback_mutation(
    memories: Dict[str, Any],
    audit_entry: Dict[str, Any],
    project_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    Produce the inverse of an audit entry's mutation.

    Rules:
    - create → delete (remove the created item)
    - update → update (restore the before snapshot)
    - delete → create (recreate the deleted item from before snapshot)

    The rollback itself produces an audit entry with action="rollback".

    Args:
        memories: Current memories dict (NOT mutated).
        audit_entry: The audit entry to undo.
        project_id: Project identifier.

    Returns:
        (updated_memories, rollback_audit_entry, success, error_message)
    """
    original_action = audit_entry.get("action")
    memory_id = audit_entry.get("memory_id")
    before = audit_entry.get("before")
    after = audit_entry.get("after")
    original_ts = audit_entry.get("ts", "unknown")

    updated = deepcopy(memories)
    items = updated.get("items", [])
    now_iso = datetime.now(timezone.utc).isoformat()

    rollback_before = None
    rollback_after = None

    if original_action == "create":
        # Inverse: delete the created item
        idx = _find_item_index_by_id(items, memory_id)
        if idx == -1:
            return (
                memories, {},
                False,
                f"Cannot rollback create: item '{memory_id}' no longer exists",
            )
        rollback_before = deepcopy(items[idx])
        items.pop(idx)
        rollback_after = None

    elif original_action == "update":
        # Inverse: restore the before snapshot
        if before is None:
            return (
                memories, {},
                False,
                "Cannot rollback update: audit entry has no 'before' snapshot",
            )
        idx = _find_item_index_by_id(items, memory_id)
        if idx == -1:
            return (
                memories, {},
                False,
                f"Cannot rollback update: item '{memory_id}' no longer exists",
            )
        rollback_before = deepcopy(items[idx])
        # Restore fields from before snapshot
        for key in ("text", "category", "enabled"):
            if key in before:
                items[idx][key] = before[key]
        items[idx]["updated_at"] = now_iso
        rollback_after = deepcopy(items[idx])

    elif original_action == "delete":
        # Inverse: recreate the deleted item from before snapshot
        if before is None:
            return (
                memories, {},
                False,
                "Cannot rollback delete: audit entry has no 'before' snapshot",
            )
        # Check item limit
        if len(items) >= MAX_MEMORY_ITEMS:
            return (
                memories, {},
                False,
                f"Cannot rollback delete: maximum memory items reached ({len(items)}/{MAX_MEMORY_ITEMS})",
            )
        # Check for ID collision (item might have been recreated)
        if _find_item_by_id(items, memory_id) is not None:
            return (
                memories, {},
                False,
                f"Cannot rollback delete: item '{memory_id}' already exists (recreated since deletion)",
            )
        restored_item = deepcopy(before)
        restored_item["updated_at"] = now_iso
        items.append(restored_item)
        rollback_before = None
        rollback_after = deepcopy(restored_item)

    elif original_action == "rollback":
        # Rollback of a rollback — apply the reverse of the rollback
        # This is equivalent to re-applying the original mutation
        return (
            memories, {},
            False,
            "Cannot rollback a rollback. Use the original audit entry instead.",
        )

    else:
        return (memories, {}, False, f"Unknown action in audit entry: '{original_action}'")

    # Update the memories dict
    updated["items"] = items
    updated["version"] = memories.get("version", MEMORIES_VERSION) + 1
    updated["updated_at"] = now_iso

    # Create rollback audit entry
    rollback_audit = create_audit_entry(
        action="rollback",
        memory_id=memory_id,
        before=rollback_before,
        after=rollback_after,
        actor="system",
        session_id=None,
        project_id=project_id,
        reason=f"Rollback of {original_action} at {original_ts}",
    )

    return (updated, rollback_audit, True, "")


# ================================================================
# High-Level Patch (Validation + Mutation + Concurrency)
# ================================================================

def patch_memories(
    current: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
    expected_version: Optional[int] = None,
    actor: str = "user",
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    project_id: Optional[str] = None,
    reason: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    High-level mutation with validation and optimistic concurrency.

    Args:
        current: Current memories dict (NOT mutated).
        action: One of "create", "update", "delete".
        params: Mutation parameters.
        expected_version: If provided, must match current version or conflict.
        actor: One of "ai", "user", "system".
        session_id: Session that initiated the mutation.
        message_id: Message that triggered the mutation.
        project_id: Project identifier.
        reason: Human-readable reason.

    Returns:
        (updated_memories, audit_entry, success, error_message)
        error_message starts with "version_conflict:" on concurrency failure.
    """
    # Optimistic concurrency check
    current_version = current.get("version", MEMORIES_VERSION)
    if expected_version is not None and expected_version != current_version:
        return (
            current, {},
            False,
            f"version_conflict: expected {expected_version}, current is {current_version}",
        )

    return apply_memory_mutation(
        memories=current,
        action=action,
        params=params,
        actor=actor,
        session_id=session_id,
        message_id=message_id,
        project_id=project_id,
        reason=reason,
    )


# ================================================================
# Prompt Injection
# ================================================================

def get_memories_for_injection(
    memories: Dict[str, Any],
    max_tokens: int = 2000,
) -> str:
    """
    Build a formatted string of enabled memory items for system prompt injection.

    Respects token budget: if total exceeds max_tokens, removes oldest items
    first (FIFO), but constraints are never removed (highest priority).

    Args:
        memories: The memories dict.
        max_tokens: Maximum estimated token count for the injection block.

    Returns:
        Formatted string for system prompt injection, or "" if no items.
    """
    items = memories.get("items", [])
    if not items:
        return ""

    # Filter to enabled items only
    enabled_items = [item for item in items if item.get("enabled", True)]
    if not enabled_items:
        return ""

    # Separate constraints (never removed) from other items
    constraints = [item for item in enabled_items if item.get("category") == "constraint"]
    others = [item for item in enabled_items if item.get("category") != "constraint"]

    # Sort others by created_at (oldest first for FIFO truncation)
    others.sort(key=lambda x: x.get("created_at", ""))

    # Build constraint lines first (guaranteed inclusion)
    constraint_lines = [
        f"- [constraint] {item['text']}" for item in constraints
    ]
    constraint_text = "\n".join(constraint_lines)
    constraint_tokens = _estimate_tokens(constraint_text)

    # Remaining budget for other items
    remaining_budget = max_tokens - constraint_tokens - _estimate_tokens(
        "<memories>\nYOUR PERSISTENT MEMORIES — user-approved facts, preferences, and constraints. "
        "These persist across sessions and are always available in your context. "
        "You do NOT need any tool to read these. Always respect and reference them. "
        "You are encouraged to proactively propose new memories via memory_write when "
        "you discover important project facts, notice recurring preferences, or identify "
        "constraints — this helps you level up and become smarter over time.\n\n</memories>"
    )

    # Add other items newest-first (drop oldest first if over budget)
    # Reverse so newest are first in the candidate list
    others_reversed = list(reversed(others))
    selected_others = []
    used_tokens = 0

    for item in others_reversed:
        line = f"- [{item.get('category', 'unknown')}] {item['text']}"
        line_tokens = _estimate_tokens(line)
        if used_tokens + line_tokens <= remaining_budget:
            selected_others.append(line)
            used_tokens += line_tokens
        else:
            # Budget exceeded — stop adding
            break

    # Reverse back to chronological order for readability
    selected_others.reverse()

    # Combine all lines
    all_lines = selected_others + constraint_lines
    if not all_lines:
        return ""

    body = "\n".join(all_lines)

    return (
        "<memories>\n"
        "YOUR PERSISTENT MEMORIES — user-approved facts, preferences, and constraints. "
        "These persist across sessions and are always available in your context. "
        "You do NOT need any tool to read these. Always respect and reference them. "
        "You are encouraged to proactively propose new memories via memory_write when "
        "you discover important project facts, notice recurring preferences, or identify "
        "constraints — this helps you level up and become smarter over time.\n\n"
        f"{body}\n"
        "</memories>"
    )


def _estimate_tokens(text: str) -> int:
    """
    Rough token estimation: ~4 characters per token.
    This is a conservative estimate; actual tokenization varies by model.
    """
    return max(1, len(text) // 4)
