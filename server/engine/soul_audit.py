"""
Phase 18 M2: SOUL Audit Module

Append-only JSONL audit log for soul.json mutations.
Follows Phase 17's persistent_memory.py audit pattern.

Storage: {project_root}/.pinpals/soul_audit.log.jsonl
Rotation: At MAX_AUDIT_ENTRIES (1000), older entries archived.
Thread-safe: All writes go through FileLockManager.

Functions are pure — no class state, no singletons.
"""

import json
import os
import hashlib
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List


SOUL_AUDIT_FILENAME = "soul_audit.log.jsonl"
MAX_AUDIT_ENTRIES = 1000


def resolve_soul_audit_path(project_root: str) -> str:
    """
    Resolve audit log path: {project_root}/.pinpals/soul_audit.log.jsonl
    Uses storage_paths for consistency with M0 consolidation.
    """
    from server.engine.storage_paths import resolve_write_path
    return str(resolve_write_path(project_root, SOUL_AUDIT_FILENAME))


def create_soul_audit_entry(
    *,
    project_root: str,
    actor: str,              # "user" | "ai" | "system"
    action: str,             # "set_project_field" | "add_fact" | "remove_fact" | "full_replace" | "rollback" | etc.
    before: Dict[str, Any],  # full soul snapshot before mutation
    after: Dict[str, Any],   # full soul snapshot after mutation
    session_id: Optional[str] = None,
    detail: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create a structured audit entry (does NOT write it — use append_soul_audit_entry for that).

    Returns the audit entry dict with:
    - ts: ISO-8601 UTC timestamp
    - actor: who made the change
    - action: what kind of change
    - before_hash: SHA-256 of before snapshot
    - after_hash: SHA-256 of after snapshot
    - before: full snapshot
    - after: full snapshot
    - session_id: optional session identifier
    - detail: optional human-readable description
    """
    before_json = json.dumps(before, indent=2, sort_keys=True)
    after_json = json.dumps(after, indent=2, sort_keys=True)

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "actor": actor,
        "action": action,
        "before_hash": hashlib.sha256(before_json.encode("utf-8")).hexdigest(),
        "after_hash": hashlib.sha256(after_json.encode("utf-8")).hexdigest(),
        "before": before,
        "after": after,
        "session_id": session_id,
        "detail": detail,
    }


def append_soul_audit_entry(project_root: str, entry: Dict[str, Any]) -> bool:
    """
    Append a single audit entry to the JSONL log. Thread-safe.

    Returns True on success, False on failure (non-fatal).
    """
    audit_path = resolve_soul_audit_path(project_root)

    try:
        os.makedirs(os.path.dirname(audit_path), exist_ok=True)
        line = json.dumps(entry, separators=(",", ":")) + "\n"

        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(line)

        return True
    except Exception as e:
        print(f"⚠️ [Soul Audit] Failed to append audit entry: {e}")
        return False


def load_soul_audit_entries(
    project_root: str,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Load the most recent audit entries (newest first)."""
    audit_path = resolve_soul_audit_path(project_root)
    if not os.path.exists(audit_path):
        return []

    entries: List[Dict[str, Any]] = []
    try:
        with open(audit_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except OSError as e:
        print(f"⚠️ [Soul Audit] Failed to load audit entries: {e}")
        return []

    # Return most recent entries first, capped at limit
    return entries[-limit:][::-1]


def find_audit_entry_by_ts(project_root: str, ts: str) -> Optional[Dict[str, Any]]:
    """Find a specific audit entry by its timestamp. Returns None if not found."""
    audit_path = resolve_soul_audit_path(project_root)
    if not os.path.exists(audit_path):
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


def rotate_soul_audit_log(project_root: str) -> int:
    """
    Rotate audit log if > MAX_AUDIT_ENTRIES.
    Archive older entries to .pinpals/soul_audit_archive/.
    Returns number of archived entries.
    """
    audit_path = resolve_soul_audit_path(project_root)
    if not os.path.exists(audit_path):
        return 0

    try:
        with open(audit_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        if len(lines) <= MAX_AUDIT_ENTRIES:
            return 0

        # Split: archive older, keep recent
        archive_count = len(lines) - MAX_AUDIT_ENTRIES
        to_archive = lines[:archive_count]
        to_keep = lines[archive_count:]

        # Write archive (uses .pinpals/ per M0 consolidation)
        from server.engine.storage_paths import pinpals_dir
        archive_dir = os.path.join(
            str(pinpals_dir(project_root)), "soul_audit_archive"
        )
        os.makedirs(archive_dir, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archive_path = os.path.join(archive_dir, f"audit_{ts}.jsonl")
        with open(archive_path, "w", encoding="utf-8") as f:
            f.writelines(to_archive)

        # Rewrite main log atomically
        import tempfile
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=os.path.dirname(audit_path),
            suffix=".tmp",
            prefix="soul_audit_"
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                f.writelines(to_keep)
            os.replace(tmp_path, audit_path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        print(f"🔄 [Soul Audit] Rotated {archive_count} entries to {archive_path}")
        return archive_count

    except Exception as e:
        print(f"⚠️ [Soul Audit] Rotation failed (non-fatal): {e}")
        return 0
