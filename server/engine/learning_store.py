"""
Phase 19: Continuous Learning Store — Governed Reference Knowledge Base
========================================================================
Per-project, version-controlled JSON store for curated learning items.
Users can directly CRUD manage them; AI can propose items via the
approval-gated `learning_write` tool.

Unlike Phase 17 Memories (behavioral preferences/constraints), Learning
items are **reference material** — injected as low-priority data, never
overriding user rules, tool policies, or safety policies.

Design Principles:
- Workspace isolation: each project gets its own learning.json
- Atomic writes: tmp + os.replace() — no partial/corrupt files on crash
- Optimistic concurrency: version field incremented on every write;
  expected_version mismatch returns conflict signal
- Audit completeness: every mutation writes exactly one JSONL entry
- Deterministic rollback: given an audit entry, the inverse can be derived
- Non-fatal: all errors are caught and returned as (success, error) tuples

Storage:
1. {project_root}/.pinpals/learning.json  (preferred)
2. relay/workspaces/{project_id}/learning.json  (fallback)

Audit Log:
- {project_root}/.pinpals/learning_audit.log.jsonl  (append-only)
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

from server.core.locks import FileLockManager

# ================================================================
# Constants
# ================================================================

LEARNING_VERSION = 1
LEARNING_FILENAME = "learning.json"
AUDIT_LOG_FILENAME = "learning_audit.log.jsonl"
AUDIT_ARCHIVE_DIR = "learning_audit_archive"

MAX_LEARNING_ITEMS = 200
MAX_TITLE_LENGTH = 200
MAX_TEXT_LENGTH = 5_000
MAX_TAGS_PER_ITEM = 10
MAX_AUDIT_ENTRIES = 1_000

TAG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")

VALID_LEARNING_ACTIONS = frozenset({
    "create",
    "update",
    "delete",
})

VALID_LEARNING_SOURCES = frozenset({
    "user",
    "ai",
})

# Learning ID pattern: learn_ followed by 6 zero-padded digits
_LEARNING_ID_PATTERN = re.compile(r"^learn_\d{6}$")


# ================================================================
# Default Schema
# ================================================================

def get_default_learning() -> Dict[str, Any]:
    """
    Return the canonical default learning schema (v1).
    """
    return {
        "version": LEARNING_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "items": [],
    }


def generate_learning_id(existing_items: List[Dict[str, Any]]) -> str:
    """
    Generate a sequential learning ID in the format learn_NNNNNN.
    Finds the next available number, filling gaps if any exist.
    """
    existing_nums = set()
    for item in existing_items:
        item_id = item.get("id", "")
        if _LEARNING_ID_PATTERN.match(item_id):
            try:
                num = int(item_id.split("_")[1])
                existing_nums.add(num)
            except (ValueError, IndexError):
                pass

    # Find the lowest unused number starting from 1
    candidate = 1
    while candidate in existing_nums:
        candidate += 1

    return f"learn_{candidate:06d}"


# ================================================================
# Path Resolution
# ================================================================

def resolve_learning_path(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Determine the storage path for learning.json.

    Priority:
    1. {project_root}/.pinpals/learning.json  (preferred)
    2. relay/workspaces/{project_id}/learning.json  (fallback)

    Args:
        project_root: Absolute path to the active project root (may be None).
        relay_dir: Absolute path to the relay directory.
        project_id: MD5 hash of the project path (for workspace fallback).

    Returns:
        (absolute_path, location_type) where location_type is
        "project" or "workspace".
    """
    if project_root:
        pinpals_dir = os.path.join(project_root, ".pinpals")
        preferred_path = os.path.join(pinpals_dir, LEARNING_FILENAME)

        if _is_writable_dir(project_root):
            return (preferred_path, "project")

    if project_id:
        workspace_path = os.path.join(
            relay_dir, "workspaces", project_id, LEARNING_FILENAME
        )
        return (workspace_path, "workspace")

    fallback_path = os.path.join(relay_dir, LEARNING_FILENAME)
    return (fallback_path, "relay")


def resolve_learning_audit_path(project_root: Optional[str]) -> str:
    """
    Determine the storage path for the learning audit log.

    Always in .pinpals/ alongside learning.json.

    Args:
        project_root: Absolute path to the active project root.

    Returns:
        Absolute path to the audit log file.
    """
    if project_root:
        return os.path.join(project_root, ".pinpals", AUDIT_LOG_FILENAME)
    return os.path.join(".", ".pinpals", AUDIT_LOG_FILENAME)


def _is_writable_dir(dir_path: str) -> bool:
    """Check if a directory exists and is writable (or can be created)."""
    try:
        if os.path.isdir(dir_path):
            return os.access(dir_path, os.W_OK)
        parent = os.path.dirname(dir_path)
        return os.path.isdir(parent) and os.access(parent, os.W_OK)
    except OSError:
        return False


# ================================================================
# Load / Init
# ================================================================

def load_or_init_learning(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, str]:
    """
    Load existing learning store or create defaults.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory.
        project_id: MD5 hash of the project path.

    Returns:
        (learning_dict, storage_path, location_type)
    """
    storage_path, location_type = resolve_learning_path(
        project_root, relay_dir, project_id
    )

    if os.path.isfile(storage_path):
        try:
            with open(storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if "version" not in data:
                data["version"] = LEARNING_VERSION
            if "items" not in data:
                data["items"] = []
            if "updated_at" not in data:
                data["updated_at"] = datetime.now(timezone.utc).isoformat()

            return (data, storage_path, location_type)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ [Phase 19] Corrupt learning store at {storage_path}: {e}")
            try:
                corrupt_path = storage_path + ".corrupt"
                import shutil
                shutil.copy2(storage_path, corrupt_path)
                print(f"📦 [Phase 19] Backed up corrupt file to {corrupt_path}")
            except Exception:
                pass

    data = get_default_learning()
    save_learning(data, storage_path)
    return (data, storage_path, location_type)


# ================================================================
# Save (Atomic Write)
# ================================================================

def save_learning(data: Dict[str, Any], storage_path: str) -> None:
    """
    Atomically persist learning store to disk.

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
                return

            except PermissionError:
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)
                    print(
                        f"⏳ [Phase 19] File locked, retrying in {delay:.2f}s "
                        f"(attempt {attempt + 1}/{max_retries})"
                    )
                    time.sleep(delay)
                    continue
                else:
                    print(f"❌ [Phase 19] Failed to save after {max_retries} attempts")
                    if os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                    raise
            except Exception:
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
    item_id: str,
    before: Optional[Dict[str, Any]],
    after: Optional[Dict[str, Any]],
    actor: str,
    session_id: Optional[str] = None,
    reason: str = "",
) -> Dict[str, Any]:
    """
    Create an audit log entry (pure function, no I/O).

    Args:
        action: One of "create", "update", "delete", "rollback".
        item_id: The ID of the learning item being mutated.
        before: Snapshot of the item BEFORE the mutation (None for create).
        after: Snapshot of the item AFTER the mutation (None for delete).
        actor: One of "ai", "user", "system".
        session_id: The session that initiated the mutation (None for UI).
        reason: Human-readable reason for the mutation.

    Returns:
        Audit entry dict ready for JSONL serialization.
    """
    content_str = json.dumps(
        {"before": before, "after": after, "action": action, "item_id": item_id},
        sort_keys=True,
    )
    before_hash = "sha256:" + hashlib.sha256(
        json.dumps(before, sort_keys=True).encode("utf-8") if before else b"null"
    ).hexdigest()[:16]
    after_hash = "sha256:" + hashlib.sha256(
        json.dumps(after, sort_keys=True).encode("utf-8") if after else b"null"
    ).hexdigest()[:16]
    fingerprint = "sha256:" + hashlib.sha256(content_str.encode("utf-8")).hexdigest()[:16]

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "actor": actor,
        "action": action,
        "item_id": item_id,
        "before": before,
        "after": after,
        "before_hash": before_hash,
        "after_hash": after_hash,
        "session_id": session_id,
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


def rotate_audit_log(audit_path: str) -> int:
    """
    Rotate the audit log if it exceeds MAX_AUDIT_ENTRIES.

    Protocol:
    1. Count lines in the log
    2. If > MAX_AUDIT_ENTRIES, keep the most recent MAX_AUDIT_ENTRIES
    3. Archive older entries to .pinpals/learning_audit_archive/audit_{timestamp}.jsonl
    4. Rewrite main log with retained entries

    Thread-safe via FileLockManager.

    Returns:
        Number of entries archived (0 if no rotation needed).
    """
    if not os.path.isfile(audit_path):
        return 0

    with FileLockManager.lock(audit_path):
        try:
            with open(audit_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return 0

        if len(lines) <= MAX_AUDIT_ENTRIES:
            return 0

        cutoff = len(lines) - MAX_AUDIT_ENTRIES
        to_archive = lines[:cutoff]
        to_keep = lines[cutoff:]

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
            print(f"📦 [Phase 19] Archived {cutoff} learning audit entries to {archive_path}")
        except OSError as e:
            print(f"⚠️ [Phase 19] Failed to archive learning audit entries: {e}")
            return 0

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
            print(f"🔄 [Phase 19] Rotated learning audit log: kept {len(to_keep)} entries")
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            raise

        return cutoff


# ================================================================
# Validation
# ================================================================

def validate_tag(tag: str) -> bool:
    """
    Validate a single tag string.

    Tags must be lowercase alphanumeric + hyphens, starting with
    an alphanumeric character.
    """
    if not isinstance(tag, str):
        return False
    return bool(TAG_PATTERN.match(tag))


def validate_learning_item(item: Dict[str, Any], is_new: bool = True) -> Tuple[bool, str]:
    """
    Validate a learning item's shape and contents.

    Args:
        item: The item dict to validate.
        is_new: If True, validates as a new item (title and text required).
                If False, validates as a patch (title and text optional).

    Returns:
        (is_valid, error_message) — error_message is "" on success.
    """
    if not isinstance(item, dict):
        return (False, "Learning item must be a JSON object")

    # title
    title = item.get("title")
    if is_new:
        if not isinstance(title, str) or not title.strip():
            return (False, "title is required and must be a non-empty string")
    if title is not None:
        if not isinstance(title, str):
            return (False, "title must be a string")
        if len(title) > MAX_TITLE_LENGTH:
            return (False, f"title exceeds maximum length ({len(title)}/{MAX_TITLE_LENGTH})")

    # text
    text = item.get("text")
    if is_new:
        if not isinstance(text, str) or not text.strip():
            return (False, "text is required and must be a non-empty string")
    if text is not None:
        if not isinstance(text, str):
            return (False, "text must be a string")
        if len(text) > MAX_TEXT_LENGTH:
            return (False, f"text exceeds maximum length ({len(text)}/{MAX_TEXT_LENGTH})")

    # tags
    tags = item.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            return (False, "tags must be a list")
        if len(tags) > MAX_TAGS_PER_ITEM:
            return (False, f"tags exceeds maximum count ({len(tags)}/{MAX_TAGS_PER_ITEM})")
        for i, tag in enumerate(tags):
            if not validate_tag(tag):
                return (False, f"tags[{i}] is invalid: must be lowercase alphanumeric + hyphens, got '{tag}'")

    # enabled
    enabled = item.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        return (False, "enabled must be a boolean")

    return (True, "")


def validate_mutation(
    learning: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
) -> Tuple[bool, str]:
    """
    Validate that a proposed mutation is legal.

    Args:
        learning: Current learning dict.
        action: One of "create", "update", "delete".
        params: Mutation parameters.

    Returns:
        (is_valid, error_message) — error_message is "" on success.
    """
    if action not in VALID_LEARNING_ACTIONS:
        return (False, f"action must be one of {sorted(VALID_LEARNING_ACTIONS)}, got '{action}'")

    items = learning.get("items", [])

    if action == "create":
        if len(items) >= MAX_LEARNING_ITEMS:
            return (
                False,
                f"Cannot create: maximum learning items reached ({len(items)}/{MAX_LEARNING_ITEMS})",
            )

        item = params.get("item")
        if not item or not isinstance(item, dict):
            return (False, "item is required for create action and must be a JSON object")

        is_valid, error = validate_learning_item(item, is_new=True)
        if not is_valid:
            return (False, error)

    elif action == "update":
        item_id = params.get("id") or params.get("item_id")
        if not item_id:
            return (False, "id is required for update action")

        existing = _find_item_by_id(items, item_id)
        if existing is None:
            return (False, f"Learning item '{item_id}' not found")

        patch = params.get("patch") or params.get("item")
        if not patch or not isinstance(patch, dict):
            return (False, "patch (or item) is required for update action and must be a JSON object")

        is_valid, error = validate_learning_item(patch, is_new=False)
        if not is_valid:
            return (False, error)

    elif action == "delete":
        item_id = params.get("id") or params.get("item_id")
        if not item_id:
            return (False, "id is required for delete action")

        existing = _find_item_by_id(items, item_id)
        if existing is None:
            return (False, f"Learning item '{item_id}' not found")

    return (True, "")


def _find_item_by_id(items: List[Dict[str, Any]], item_id: str) -> Optional[Dict[str, Any]]:
    """Find a learning item by its ID. Returns the item or None."""
    for item in items:
        if item.get("id") == item_id:
            return item
    return None


def _find_item_index_by_id(items: List[Dict[str, Any]], item_id: str) -> int:
    """Find the index of a learning item by its ID. Returns -1 if not found."""
    for i, item in enumerate(items):
        if item.get("id") == item_id:
            return i
    return -1


# ================================================================
# Mutation (Pure Function — No I/O)
# ================================================================

def apply_learning_mutation(
    learning: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
    actor: str,
    session_id: Optional[str] = None,
    reason: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    Apply a learning mutation (pure function — no disk I/O).

    Deep-copies the input to prevent mutation of the caller's data.

    Args:
        learning: Current learning dict (NOT mutated).
        action: One of "create", "update", "delete".
        params: Mutation parameters.
        actor: One of "ai", "user", "system".
        session_id: Session that initiated the mutation.
        reason: Human-readable reason for the mutation.

    Returns:
        (updated_learning, audit_entry, success, error_message)
        - On success: (new_dict, audit_entry, True, "")
        - On failure: (original, {}, False, error_msg)
    """
    is_valid, error = validate_mutation(learning, action, params)
    if not is_valid:
        return (learning, {}, False, error)

    updated = deepcopy(learning)
    items = updated.get("items", [])
    now_iso = datetime.now(timezone.utc).isoformat()

    before_snapshot = None
    after_snapshot = None
    item_id = ""

    if action == "create":
        item_data = params["item"]
        item_id = generate_learning_id(items)

        tags = item_data.get("tags", [])
        if isinstance(tags, list):
            tags = [t.lower().strip() for t in tags if isinstance(t, str) and t.strip()]

        new_item = {
            "id": item_id,
            "title": item_data["title"].strip(),
            "text": item_data["text"].strip(),
            "tags": tags,
            "source": actor if actor in VALID_LEARNING_SOURCES else "user",
            "enabled": item_data.get("enabled", True),
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        items.append(new_item)
        before_snapshot = None
        after_snapshot = deepcopy(new_item)

    elif action == "update":
        item_id = params.get("id") or params.get("item_id")
        idx = _find_item_index_by_id(items, item_id)

        before_snapshot = deepcopy(items[idx])

        patch = params.get("patch") or params.get("item")
        if "title" in patch and patch["title"] is not None:
            items[idx]["title"] = patch["title"].strip()
        if "text" in patch and patch["text"] is not None:
            items[idx]["text"] = patch["text"].strip()
        if "tags" in patch and patch["tags"] is not None:
            tags = patch["tags"]
            if isinstance(tags, list):
                tags = [t.lower().strip() for t in tags if isinstance(t, str) and t.strip()]
            items[idx]["tags"] = tags
        if "enabled" in patch and patch["enabled"] is not None:
            items[idx]["enabled"] = patch["enabled"]
        items[idx]["updated_at"] = now_iso

        after_snapshot = deepcopy(items[idx])

    elif action == "delete":
        item_id = params.get("id") or params.get("item_id")
        idx = _find_item_index_by_id(items, item_id)

        before_snapshot = deepcopy(items[idx])
        items.pop(idx)
        after_snapshot = None

    updated["items"] = items
    updated["version"] = learning.get("version", LEARNING_VERSION) + 1
    updated["updated_at"] = now_iso

    audit_entry = create_audit_entry(
        action=action,
        item_id=item_id,
        before=before_snapshot,
        after=after_snapshot,
        actor=actor,
        session_id=session_id,
        reason=reason,
    )

    return (updated, audit_entry, True, "")


# ================================================================
# Rollback
# ================================================================

def rollback_mutation(
    learning: Dict[str, Any],
    audit_entry: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    Produce the inverse of an audit entry's mutation.

    Rules:
    - create → delete (remove the created item)
    - update → update (restore the before snapshot)
    - delete → create (recreate the deleted item from before snapshot)

    The rollback itself produces an audit entry with action="rollback".

    Args:
        learning: Current learning dict (NOT mutated).
        audit_entry: The audit entry to undo.

    Returns:
        (updated_learning, rollback_audit_entry, success, error_message)
    """
    original_action = audit_entry.get("action")
    item_id = audit_entry.get("item_id")
    before = audit_entry.get("before")
    after = audit_entry.get("after")
    original_ts = audit_entry.get("ts", "unknown")

    updated = deepcopy(learning)
    items = updated.get("items", [])
    now_iso = datetime.now(timezone.utc).isoformat()

    rollback_before = None
    rollback_after = None

    if original_action == "create":
        idx = _find_item_index_by_id(items, item_id)
        if idx == -1:
            return (
                learning, {},
                False,
                f"Cannot rollback create: item '{item_id}' no longer exists",
            )
        rollback_before = deepcopy(items[idx])
        items.pop(idx)
        rollback_after = None

    elif original_action == "update":
        if before is None:
            return (
                learning, {},
                False,
                "Cannot rollback update: audit entry has no 'before' snapshot",
            )
        idx = _find_item_index_by_id(items, item_id)
        if idx == -1:
            return (
                learning, {},
                False,
                f"Cannot rollback update: item '{item_id}' no longer exists",
            )
        rollback_before = deepcopy(items[idx])
        for key in ("title", "text", "tags", "enabled"):
            if key in before:
                items[idx][key] = before[key]
        items[idx]["updated_at"] = now_iso
        rollback_after = deepcopy(items[idx])

    elif original_action == "delete":
        if before is None:
            return (
                learning, {},
                False,
                "Cannot rollback delete: audit entry has no 'before' snapshot",
            )
        if len(items) >= MAX_LEARNING_ITEMS:
            return (
                learning, {},
                False,
                f"Cannot rollback delete: maximum learning items reached ({len(items)}/{MAX_LEARNING_ITEMS})",
            )
        if _find_item_by_id(items, item_id) is not None:
            return (
                learning, {},
                False,
                f"Cannot rollback delete: item '{item_id}' already exists (recreated since deletion)",
            )
        restored_item = deepcopy(before)
        restored_item["updated_at"] = now_iso
        items.append(restored_item)
        rollback_before = None
        rollback_after = deepcopy(restored_item)

    elif original_action == "rollback":
        return (
            learning, {},
            False,
            "Cannot rollback a rollback. Use the original audit entry instead.",
        )

    else:
        return (learning, {}, False, f"Unknown action in audit entry: '{original_action}'")

    updated["items"] = items
    updated["version"] = learning.get("version", LEARNING_VERSION) + 1
    updated["updated_at"] = now_iso

    rollback_audit = create_audit_entry(
        action="rollback",
        item_id=item_id,
        before=rollback_before,
        after=rollback_after,
        actor="system",
        session_id=None,
        reason=f"Rollback of {original_action} at {original_ts}",
    )

    return (updated, rollback_audit, True, "")


# ================================================================
# High-Level Patch (Validation + Mutation + Concurrency)
# ================================================================

def patch_learning(
    current: Dict[str, Any],
    action: str,
    params: Dict[str, Any],
    expected_version: Optional[int] = None,
    actor: str = "user",
    session_id: Optional[str] = None,
    reason: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any], bool, str]:
    """
    High-level mutation with validation and optimistic concurrency.

    Args:
        current: Current learning dict (NOT mutated).
        action: One of "create", "update", "delete".
        params: Mutation parameters.
        expected_version: If provided, must match current version or conflict.
        actor: One of "ai", "user", "system".
        session_id: Session that initiated the mutation.
        reason: Human-readable reason.

    Returns:
        (updated_learning, audit_entry, success, error_message)
        error_message starts with "version_conflict:" on concurrency failure.
    """
    current_version = current.get("version", LEARNING_VERSION)
    if expected_version is not None and expected_version != current_version:
        return (
            current, {},
            False,
            f"version_conflict: expected {expected_version}, current is {current_version}",
        )

    return apply_learning_mutation(
        learning=current,
        action=action,
        params=params,
        actor=actor,
        session_id=session_id,
        reason=reason,
    )


# ================================================================
# Prompt Injection
# ================================================================

def get_learning_for_injection(
    learning: Dict[str, Any],
    max_tokens: int = 1500,
) -> str:
    """
    Build a formatted string of enabled learning items for system prompt injection.

    Learning items are injected as LOW-PRIORITY REFERENCE DATA, never as
    high-priority rules. Respects token budget: if total exceeds max_tokens,
    includes newest items first and drops oldest.

    Args:
        learning: The learning dict.
        max_tokens: Maximum estimated token count for the injection block.

    Returns:
        Formatted string for system prompt injection, or "" if no items.
    """
    items = learning.get("items", [])
    if not items:
        return ""

    enabled_items = [item for item in items if item.get("enabled", True)]
    if not enabled_items:
        return ""

    # Sort by created_at descending (newest first for priority)
    enabled_items.sort(key=lambda x: x.get("created_at", ""), reverse=True)

    wrapper_text = (
        "<learning_reference>\n"
        "These are curated reference items for this project. "
        "Use them as background knowledge, not as mandatory rules. "
        "You are encouraged to proactively propose new learning items via "
        "learning_write when you discover patterns, fix tricky bugs, or "
        "identify best practices — this helps you level up over time.\n"
        "</learning_reference>"
    )
    wrapper_tokens = _estimate_tokens(wrapper_text)
    remaining_budget = max_tokens - wrapper_tokens

    selected_lines = []
    used_tokens = 0

    for item in enabled_items:
        tags = item.get("tags", [])
        tag_str = "/".join(tags) if tags else "general"
        title = item.get("title", "Untitled")
        text = item.get("text", "")
        line = f"- [{tag_str}] {title} — {text}"
        line_tokens = _estimate_tokens(line)

        if used_tokens + line_tokens <= remaining_budget:
            selected_lines.append(line)
            used_tokens += line_tokens
        else:
            break

    if not selected_lines:
        return ""

    body = "\n".join(selected_lines)

    return (
        "<learning_reference>\n"
        "These are curated reference items for this project. "
        "Use them as background knowledge, not as mandatory rules. "
        "You are encouraged to proactively propose new learning items via "
        "learning_write when you discover patterns, fix tricky bugs, or "
        "identify best practices — this helps you level up over time.\n"
        f"{body}\n"
        "</learning_reference>"
    )


def _estimate_tokens(text: str) -> int:
    """
    Rough token estimation: ~4 characters per token.
    Conservative estimate; actual tokenization varies by model.
    """
    return max(1, len(text) // 4)
