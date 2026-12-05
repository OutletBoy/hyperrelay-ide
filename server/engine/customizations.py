"""
Phase 16: Customizations Storage Engine
========================================
Per-project, version-controlled JSON store for prompt-affecting configuration
blocks (Rules, Workflows, Memories, SOUL, Continuous Learning, Roles).

Design Principles:
- Workspace isolation: each project gets its own customizations.json
- Atomic writes: tmp + os.replace() — no partial/corrupt files on crash
- Optimistic concurrency: version field incremented on every write;
  expected_version mismatch returns conflict signal
- Section-level patching: only the target section is updated per save
- Non-fatal: all errors are caught and returned as (success, error) tuples

Storage Priority:
1. {project_root}/.pinpals/customizations.json  (preferred)
2. relay/workspaces/{project_id}/customizations.json  (fallback)
"""

import json
import os
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.core.locks import FileLockManager

# ================================================================
# Constants
# ================================================================

CUSTOMIZATIONS_VERSION = 1
CUSTOMIZATIONS_FILENAME = "customizations.json"

VALID_SECTIONS = frozenset({
    "rules",
    "workflows",
    "memories",
    "soul",
    "continuous_learning",
    "roles",
    "skills",
})

# Validation limits
MAX_RULES_TEXT_LENGTH = 20_000
MAX_ITEM_TEXT_LENGTH = 10_000
MAX_ITEMS_PER_SECTION = 200
MAX_SKILL_INSTRUCTIONS_LENGTH = 50_000
VALID_SKILL_SOURCES = frozenset({"user", "ai", "imported", "community"})


# ================================================================
# Default Schema
# ================================================================

def get_default_customizations() -> Dict[str, Any]:
    """
    Return the canonical default customizations schema (v1).
    Every section has an `enabled` toggle for future prompt injection gating.
    """
    return {
        "version": CUSTOMIZATIONS_VERSION,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "rules": {
            "enabled": True,
            "text": "",
        },
        "workflows": {
            "enabled": True,
            "items": [],
        },
        "memories": {
            "enabled": True,
            "items": [],
        },
        "soul": {
            "enabled": True,
            "data": {},
        },
        "continuous_learning": {
            "enabled": True,
            "items": [],
        },
        "roles": {
            "enabled": True,
            "policy": {
                "mode": "static",
                "static_role_id": "default",
            },
        },
        "skills": {
            "enabled": True,
            "items": [],
        },
    }


# ================================================================
# Path Resolution
# ================================================================

def resolve_storage_path(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Determine the storage path for customizations.json.

    Priority:
    1. {project_root}/.pinpals/customizations.json  (preferred)
    2. relay/workspaces/{project_id}/customizations.json  (fallback)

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
        preferred_path = os.path.join(pinpals_dir, CUSTOMIZATIONS_FILENAME)

        # Check if we can write to the project root
        if _is_writable_dir(project_root):
            return (preferred_path, "project")

    # Fallback: relay/workspaces/{project_id}/
    if project_id:
        workspace_path = os.path.join(
            relay_dir, "workspaces", project_id, CUSTOMIZATIONS_FILENAME
        )
        return (workspace_path, "workspace")

    # Last resort: relay directory itself
    fallback_path = os.path.join(relay_dir, CUSTOMIZATIONS_FILENAME)
    return (fallback_path, "relay")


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

def load_or_init_customizations(
    project_root: Optional[str],
    relay_dir: str,
    project_id: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, str]:
    """
    Load existing customizations or create defaults.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory.
        project_id: MD5 hash of the project path.
        config_path: Optional path to relay/config.json for Phase 4 migration.

    Returns:
        (customizations_dict, storage_path, location_type)
    """
    storage_path, location_type = resolve_storage_path(
        project_root, relay_dir, project_id
    )

    if os.path.isfile(storage_path):
        try:
            with open(storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Ensure all sections exist (forward compatibility)
            defaults = get_default_customizations()
            for section in VALID_SECTIONS:
                if section not in data:
                    data[section] = defaults[section]
            if "version" not in data:
                data["version"] = CUSTOMIZATIONS_VERSION

            return (data, storage_path, location_type)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️ [Phase 16] Corrupt customizations at {storage_path}: {e}")
            # Back up corrupt file
            try:
                corrupt_path = storage_path + ".corrupt"
                import shutil
                shutil.copy2(storage_path, corrupt_path)
                print(f"📦 [Phase 16] Backed up corrupt file to {corrupt_path}")
            except Exception:
                pass

    # Create defaults
    data = get_default_customizations()

    # Phase 4 migration: copy user_rules.text if available
    if config_path and data["rules"]["text"] == "":
        migrated_text = _migrate_phase4_rules(config_path)
        if migrated_text:
            data["rules"]["text"] = migrated_text
            print(f"📋 [Phase 16] Migrated Phase 4 user_rules ({len(migrated_text)} chars)")

    # Persist the defaults
    save_customizations(data, storage_path)

    return (data, storage_path, location_type)


def _migrate_phase4_rules(config_path: str) -> Optional[str]:
    """
    One-way migration: read user_rules.text from relay/config.json.
    Returns the text if found, None otherwise.
    Does NOT modify the source config.
    """
    try:
        if not os.path.isfile(config_path):
            return None
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        text = config.get("user_rules", {}).get("text", "")
        if isinstance(text, str) and text.strip():
            return text.strip()
    except (json.JSONDecodeError, OSError, TypeError):
        pass
    return None


# ================================================================
# Load (Simple Path-Based Read)
# ================================================================

def load_customizations(storage_path: str) -> Dict[str, Any]:
    """
    Load customizations from a known file path and return the parsed dict.

    Unlike load_or_init_customizations(), this does NOT create defaults,
    run migrations, or resolve storage paths.  It is a simple read intended
    for call-sites that already know the exact file location (e.g. the
    skill loader and skill registry).

    Raises:
        FileNotFoundError: if *storage_path* does not exist.
        json.JSONDecodeError: if the file contains invalid JSON.
    """
    with open(storage_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


# ================================================================
# Save (Atomic Write)
# ================================================================

def save_customizations(data: Dict[str, Any], storage_path: str) -> None:
    """
    Atomically persist customizations to disk.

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
                        f"⏳ [Phase 16] File locked, retrying in {delay:.2f}s "
                        f"(attempt {attempt + 1}/{max_retries})"
                    )
                    time.sleep(delay)
                    continue
                else:
                    print(f"❌ [Phase 16] Failed to save after {max_retries} attempts")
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
# Validation
# ================================================================

def validate_section(section: str, value: Any) -> Tuple[bool, str]:
    """
    Validate a section name and its value shape.

    Returns:
        (is_valid, error_message) — error_message is "" on success.
    """
    if section not in VALID_SECTIONS:
        return (False, f"Unknown section '{section}'. Valid: {sorted(VALID_SECTIONS)}")

    if not isinstance(value, dict):
        return (False, f"Section value must be a JSON object, got {type(value).__name__}")

    # Section-specific validation
    validator = _SECTION_VALIDATORS.get(section)
    if validator:
        return validator(value)

    return (True, "")


def _validate_rules(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the rules section."""
    if "text" in value:
        text = value["text"]
        if not isinstance(text, str):
            return (False, "rules.text must be a string")
        if len(text) > MAX_RULES_TEXT_LENGTH:
            return (
                False,
                f"rules.text exceeds maximum length ({len(text)}/{MAX_RULES_TEXT_LENGTH})",
            )
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "rules.enabled must be a boolean")
    return (True, "")


def _validate_workflows(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the workflows section."""
    if "items" in value:
        items = value["items"]
        if not isinstance(items, list):
            return (False, "workflows.items must be an array")
        if len(items) > MAX_ITEMS_PER_SECTION:
            return (False, f"workflows.items exceeds maximum ({len(items)}/{MAX_ITEMS_PER_SECTION})")
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return (False, f"workflows.items[{i}] must be an object")
            if "id" not in item or not isinstance(item.get("id"), str) or not item["id"].strip():
                return (False, f"workflows.items[{i}].id must be a non-empty string")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "workflows.enabled must be a boolean")
    return (True, "")


def _validate_memories(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the memories section."""
    if "items" in value:
        items = value["items"]
        if not isinstance(items, list):
            return (False, "memories.items must be an array")
        if len(items) > MAX_ITEMS_PER_SECTION:
            return (False, f"memories.items exceeds maximum ({len(items)}/{MAX_ITEMS_PER_SECTION})")
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return (False, f"memories.items[{i}] must be an object")
            if "id" not in item or not isinstance(item.get("id"), str) or not item["id"].strip():
                return (False, f"memories.items[{i}].id must be a non-empty string")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "memories.enabled must be a boolean")
    return (True, "")


def _validate_soul(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the soul section."""
    if "data" in value:
        if not isinstance(value["data"], dict):
            return (False, "soul.data must be a JSON object")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "soul.enabled must be a boolean")
    return (True, "")


def _validate_continuous_learning(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the continuous_learning section."""
    if "items" in value:
        items = value["items"]
        if not isinstance(items, list):
            return (False, "continuous_learning.items must be an array")
        if len(items) > MAX_ITEMS_PER_SECTION:
            return (
                False,
                f"continuous_learning.items exceeds maximum ({len(items)}/{MAX_ITEMS_PER_SECTION})",
            )
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return (False, f"continuous_learning.items[{i}] must be an object")
            if "id" not in item or not isinstance(item.get("id"), str) or not item["id"].strip():
                return (False, f"continuous_learning.items[{i}].id must be a non-empty string")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "continuous_learning.enabled must be a boolean")
    return (True, "")


def _validate_roles(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the roles section (view-only in Phase 16)."""
    if "mode" in value:
        if value["mode"] not in ("view_only", "editable"):
            return (False, "roles.mode must be 'view_only' or 'editable'")
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "roles.enabled must be a boolean")
    return (True, "")


def _validate_skills(value: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate the skills section (AgentSkills standard)."""
    if "items" in value:
        items = value["items"]
        if not isinstance(items, list):
            return (False, "skills.items must be an array")
        if len(items) > MAX_ITEMS_PER_SECTION:
            return (False, f"skills.items exceeds maximum ({len(items)}/{MAX_ITEMS_PER_SECTION})")
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return (False, f"skills.items[{i}] must be an object")
            if "id" not in item or not isinstance(item.get("id"), str) or not item["id"].strip():
                return (False, f"skills.items[{i}].id must be a non-empty string")
            if "name" not in item or not isinstance(item.get("name"), str) or not item["name"].strip():
                return (False, f"skills.items[{i}].name must be a non-empty string")
            if "instructions" in item:
                instr = item["instructions"]
                if not isinstance(instr, str):
                    return (False, f"skills.items[{i}].instructions must be a string")
                if len(instr) > MAX_SKILL_INSTRUCTIONS_LENGTH:
                    return (
                        False,
                        f"skills.items[{i}].instructions exceeds maximum "
                        f"({len(instr)}/{MAX_SKILL_INSTRUCTIONS_LENGTH})",
                    )
            if "source" in item:
                if item["source"] not in VALID_SKILL_SOURCES:
                    return (
                        False,
                        f"skills.items[{i}].source must be one of {sorted(VALID_SKILL_SOURCES)}",
                    )
    if "enabled" in value and not isinstance(value["enabled"], bool):
        return (False, "skills.enabled must be a boolean")
    return (True, "")


# Registry of section validators
_SECTION_VALIDATORS = {
    "rules": _validate_rules,
    "workflows": _validate_workflows,
    "memories": _validate_memories,
    "soul": _validate_soul,
    "continuous_learning": _validate_continuous_learning,
    "roles": _validate_roles,
    "skills": _validate_skills,
}


# ================================================================
# Patch (Section-Level Update with Optimistic Concurrency)
# ================================================================

def patch_customizations(
    current: Dict[str, Any],
    section: str,
    value: Any,
    expected_version: Optional[int] = None,
) -> Tuple[Dict[str, Any], bool, str]:
    """
    Apply a section-level patch to customizations with optimistic concurrency.

    Args:
        current: The current customizations dict (will NOT be mutated).
        section: Section name to update (must be in VALID_SECTIONS).
        value: New value for the section.
        expected_version: If provided, must match current["version"] or
                          a conflict error is returned.

    Returns:
        (updated_data, success, error_message)
        - On success: (new_dict, True, "")
        - On conflict: (current, False, "version_conflict: ...")
        - On validation error: (current, False, "validation_error: ...")
    """
    # 1. Validate section name and value
    is_valid, error_msg = validate_section(section, value)
    if not is_valid:
        return (current, False, f"validation_error: {error_msg}")

    # 2. Optimistic concurrency check
    current_version = current.get("version", CUSTOMIZATIONS_VERSION)
    if expected_version is not None and expected_version != current_version:
        return (
            current,
            False,
            f"version_conflict: expected {expected_version}, current is {current_version}",
        )

    # 3. Deep-copy to avoid mutation of the input
    updated = deepcopy(current)

    # 4. Merge the section value (shallow merge at section level)
    if section in updated and isinstance(updated[section], dict) and isinstance(value, dict):
        updated[section].update(value)
    else:
        updated[section] = value

    # 5. Increment version and timestamp
    updated["version"] = current_version + 1
    updated["updated_at"] = datetime.now(timezone.utc).isoformat()

    return (updated, True, "")
