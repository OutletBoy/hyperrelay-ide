"""
Centralized path resolution for all .pinpals/ storage.

Every module that reads/writes to .pinpals/ or .hyperrelay/ (legacy)
MUST import paths from this module. This ensures:
- Single source of truth for all storage paths
- Consistent fallback logic for migration from .hyperrelay/
- Easy to audit what stores where

Phase 18 M0: Storage Consolidation
- .pinpals/ is the canonical config directory (like .vscode/, .cursor/)
- .hyperrelay/ is legacy — read-only fallback for migration
- New writes ALWAYS go to .pinpals/
- Reads check .pinpals/ first, then .hyperrelay/
"""
import os
import shutil
from pathlib import Path
from typing import List


# ════════════════════════════════════════════════════════════════
# CANONICAL DIRECTORY NAMES
# ════════════════════════════════════════════════════════════════
PINPALS_DIR_NAME = ".pinpals"
LEGACY_DIR_NAME = ".hyperrelay"  # Read-only fallback for migration


# ════════════════════════════════════════════════════════════════
# CORE PATH RESOLUTION
# ════════════════════════════════════════════════════════════════

def pinpals_dir(root: str) -> Path:
    """Return the canonical .pinpals/ directory for a given root."""
    return Path(root).resolve() / PINPALS_DIR_NAME


def legacy_dir(root: str) -> Path:
    """Return the legacy .hyperrelay/ directory for a given root (read-only fallback)."""
    return Path(root).resolve() / LEGACY_DIR_NAME


def resolve_with_fallback(root: str, filename: str, subdir: str = "") -> Path:
    """
    Resolve a file path with .pinpals/ preferred, .hyperrelay/ as fallback.

    Writes always go to .pinpals/. Reads check .pinpals/ first, then .hyperrelay/.
    This enables zero-downtime migration: files are read from wherever they exist,
    but new writes always go to .pinpals/.

    Args:
        root: Project root or app root.
        filename: The filename to resolve (e.g., "soul.json").
        subdir: Optional subdirectory within .pinpals/ (e.g., "file_checkpoints").

    Returns:
        Resolved Path. If the file exists in .pinpals/, returns that.
        If it exists only in .hyperrelay/ (or legacy subdir), returns the legacy path.
        If it exists in neither, returns the .pinpals/ path (for creation).
    """
    pp = pinpals_dir(root)
    lg = legacy_dir(root)

    if subdir:
        preferred = pp / subdir / filename
        # Map legacy subdirs: file_checkpoints/ was checkpoints/ in .hyperrelay/
        legacy_subdir = "checkpoints" if subdir == "file_checkpoints" else subdir
        fallback = lg / legacy_subdir / filename
    else:
        preferred = pp / filename
        fallback = lg / filename

    if preferred.exists():
        return preferred
    if fallback.exists():
        return fallback
    return preferred  # Default to .pinpals/ for new files


def resolve_write_path(root: str, filename: str, subdir: str = "") -> Path:
    """
    Resolve a file path for writing. Always returns .pinpals/ path.
    Ensures parent directory exists.
    """
    pp = pinpals_dir(root)
    if subdir:
        target = pp / subdir / filename
    else:
        target = pp / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


# ════════════════════════════════════════════════════════════════
# SPECIFIC PATH HELPERS (for clarity and grep-ability)
# ════════════════════════════════════════════════════════════════

def soul_path(root: str) -> Path:
    """Resolve soul.json path: .pinpals/ preferred, .hyperrelay/ fallback."""
    return resolve_with_fallback(root, "soul.json")


def soul_write_path(root: str) -> Path:
    """Resolve soul.json path for writing. Always .pinpals/."""
    return resolve_write_path(root, "soul.json")


def soul_audit_path(root: str) -> Path:
    """Resolve soul_audit.log.jsonl path. Always .pinpals/ (write-only)."""
    return resolve_write_path(root, "soul_audit.log.jsonl")


def memory_db_path(root: str) -> Path:
    """Resolve memory.db path: .pinpals/ preferred, .hyperrelay/ fallback."""
    return resolve_with_fallback(root, "memory.db")


def file_checkpoints_dir(root: str) -> Path:
    """
    Resolve file-level checkpoints directory.
    .pinpals/file_checkpoints/ (was .hyperrelay/checkpoints/).
    Ensures directory exists.
    """
    pp = pinpals_dir(root)
    lg = legacy_dir(root)

    preferred = pp / "file_checkpoints"
    fallback = lg / "checkpoints"

    # If preferred exists, use it
    if preferred.exists():
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred

    # If only legacy exists (pre-migration), use it until migration runs
    if fallback.exists():
        return fallback

    # Neither exists — create preferred
    preferred.mkdir(parents=True, exist_ok=True)
    return preferred


def file_checkpoints_ledger_path(root: str) -> Path:
    """
    Resolve ledger.json for file checkpoints.
    .pinpals/file_checkpoints/ledger.json (was .hyperrelay/ledger.json).
    """
    pp = pinpals_dir(root)
    lg = legacy_dir(root)

    preferred = pp / "file_checkpoints" / "ledger.json"
    fallback = lg / "ledger.json"

    if preferred.exists():
        return preferred
    if fallback.exists():
        return fallback
    return preferred  # Default for creation


# ════════════════════════════════════════════════════════════════
# ONE-TIME AUTO-MIGRATION
# ════════════════════════════════════════════════════════════════

def migrate_legacy_to_pinpals(root: str) -> List[str]:
    """
    One-time migration: copy files from .hyperrelay/ to .pinpals/ if they
    don't already exist in .pinpals/. Non-destructive: never deletes
    .hyperrelay/ files (user can remove manually after confirming).

    Returns list of migrated file descriptions.
    """
    pp = pinpals_dir(root)
    lg = legacy_dir(root)
    migrated: List[str] = []

    if not lg.exists():
        return migrated

    # soul.json
    src = lg / "soul.json"
    dst = pp / "soul.json"
    if src.exists() and not dst.exists():
        pp.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dst))
        migrated.append(f"soul.json: {src} -> {dst}")

    # memory.db
    src = lg / "memory.db"
    dst = pp / "memory.db"
    if src.exists() and not dst.exists():
        pp.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dst))
        migrated.append(f"memory.db: {src} -> {dst}")

    # checkpoints/ -> file_checkpoints/
    src_dir = lg / "checkpoints"
    dst_dir = pp / "file_checkpoints"
    if src_dir.exists() and src_dir.is_dir() and not dst_dir.exists():
        shutil.copytree(str(src_dir), str(dst_dir))
        migrated.append(f"checkpoints/ -> file_checkpoints/: {src_dir} -> {dst_dir}")

    # ledger.json -> file_checkpoints/ledger.json
    src = lg / "ledger.json"
    dst = pp / "file_checkpoints" / "ledger.json"
    if src.exists() and not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dst))
        migrated.append(f"ledger.json -> file_checkpoints/ledger.json")

    if migrated:
        print(f"📦 [Storage Migration] Migrated {len(migrated)} items from .hyperrelay/ to .pinpals/:")
        for m in migrated:
            print(f"   • {m}")
        print(f"   ℹ️  .hyperrelay/ is preserved (read-only fallback). Safe to delete after confirming.")

    return migrated
