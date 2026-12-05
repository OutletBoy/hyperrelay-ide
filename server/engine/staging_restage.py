from typing import Any, Tuple

from server.engine.staging import (
    ChangeStatus,
    MAX_STAGED_CONTENT_BYTES,
    MAX_STAGED_FILES,
    _normalize_filepath,
)


def restage_change(area: Any, filepath_or_key: str, call_id: str = None) -> Tuple[bool, str]:
    with area._lock:
        change = None

        if call_id:
            change = area._changes.get(call_id)

        if not change and filepath_or_key:
            change = area._changes.get(filepath_or_key)

        if (not change or change.status != ChangeStatus.REJECTED) and filepath_or_key:
            normalized = _normalize_filepath(filepath_or_key, area.project_root)
            keys = area._filepath_to_keys.get(normalized, [])
            for key in reversed(keys):
                candidate = area._changes.get(key)
                if candidate and candidate.status == ChangeStatus.REJECTED:
                    change = candidate
                    break

        if not change:
            return (False, f"No rejected change found for {filepath_or_key}")
        if change.status == ChangeStatus.PENDING:
            return (True, f"Change for {change.filepath} is already pending review")
        if change.status != ChangeStatus.REJECTED:
            return (False, f"Change for {change.filepath} is already {change.status.value}")

        pending_count = sum(1 for item in area._changes.values() if item.status == ChangeStatus.PENDING)
        if pending_count >= MAX_STAGED_FILES:
            return (
                False,
                f"Staging area full ({MAX_STAGED_FILES} files). Accept or reject pending changes before re-staging.",
            )

        total_bytes = sum(
            len(item.staged_content.encode("utf-8"))
            for item in area._changes.values()
            if item.status == ChangeStatus.PENDING
        )
        new_bytes = len(change.staged_content.encode("utf-8"))
        if total_bytes + new_bytes > MAX_STAGED_CONTENT_BYTES:
            return (
                False,
                f"Staging area content limit exceeded ({MAX_STAGED_CONTENT_BYTES // (1024 * 1024)}MB). Accept or reject pending changes before re-staging.",
            )

        change.status = ChangeStatus.PENDING
        normalized = _normalize_filepath(change.filepath, area.project_root)
        print(f"↻ [Phase 29] Restaged {normalized} — pending review")
        return (True, f"Restaged {normalized} — pending review")
