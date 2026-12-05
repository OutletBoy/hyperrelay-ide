"""
Artifact revert planning and cleanup helpers.

These helpers keep filesystem artifact state synchronized with chat-history
reverts by identifying artifact files referenced in reverted message windows,
building a safe delete plan, and pruning registry entries.
"""

from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set


ARTIFACT_TOOL_NAMES = {"create_artifact", "update_artifact"}


def _path_is_within(child: Path, parent: Path) -> bool:
    """Return True if `child` is inside `parent` (or equal), safely."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


def _normalize_display_path(path: Path, roots: Sequence[Path]) -> str:
    """Normalize an absolute path for API/UI display."""
    for root in roots:
        try:
            rel = path.relative_to(root)
            return str(rel).replace("\\", "/")
        except Exception:
            continue
    return str(path).replace("\\", "/")


def _candidate_chat_dirs(
    project_root: str,
    workspace_root: Optional[str],
    candidate_chat_ids: Sequence[str],
) -> List[Path]:
    """Build all candidate .pinpals/{chat_id} directories used by this chat."""
    dirs: List[Path] = []
    seen = set()

    roots: List[Path] = []
    if project_root:
        roots.append(Path(project_root).resolve())
    if workspace_root:
        roots.append(Path(workspace_root).resolve())

    for root in roots:
        for chat_id in candidate_chat_ids:
            if not isinstance(chat_id, str) or not chat_id.strip():
                continue
            chat_dir = (root / ".pinpals" / chat_id.strip()).resolve()
            key = str(chat_dir).lower()
            if key in seen:
                continue
            seen.add(key)
            dirs.append(chat_dir)

    return dirs


def extract_artifact_refs_from_messages(messages: Optional[Sequence[Dict]]) -> List[str]:
    """
    Extract artifact path refs from message content.

    Notes:
    - We only trust `tool_result.artifacts` when available.
    - If a matching `tool_use` exists, we filter to artifact tools
      (create_artifact / update_artifact) to avoid deleting normal project files.
    - If tool identity is unavailable, path safety checks in planning still gate
      what can be deleted.
    """
    refs: List[str] = []

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue

        direct_artifacts = msg.get("artifacts")
        if isinstance(direct_artifacts, list):
            for item in direct_artifacts:
                if isinstance(item, str) and item.strip():
                    refs.append(item.strip())

        content = msg.get("content")
        if not isinstance(content, list):
            continue

        tool_name_by_id: Dict[str, str] = {}
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") != "tool_use":
                continue
            call_id = part.get("id")
            tool_name = part.get("name") or part.get("tool")
            if isinstance(call_id, str) and isinstance(tool_name, str):
                tool_name_by_id[call_id] = tool_name.strip()

        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") != "tool_result":
                continue

            artifacts = part.get("artifacts")
            if not isinstance(artifacts, list):
                continue

            tool_use_id = part.get("tool_use_id")
            tool_name = tool_name_by_id.get(tool_use_id) if isinstance(tool_use_id, str) else None
            if tool_name and tool_name not in ARTIFACT_TOOL_NAMES:
                continue

            for item in artifacts:
                if isinstance(item, str) and item.strip():
                    refs.append(item.strip())

    # Stable unique order
    seen = set()
    unique_refs: List[str] = []
    for ref in refs:
        key = ref.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique_refs.append(ref)

    return unique_refs


def _resolve_ref_to_chat_artifact(
    raw_ref: str,
    *,
    chat_dirs: Sequence[Path],
    roots: Sequence[Path],
) -> Optional[Path]:
    """Resolve a raw artifact reference to a safe chat artifact markdown path."""
    if not isinstance(raw_ref, str):
        return None

    raw_ref = raw_ref.strip()
    if not raw_ref:
        return None

    candidates: List[Path] = []
    path_obj = Path(raw_ref)

    if path_obj.is_absolute():
        candidates.append(path_obj)
    else:
        cleaned = raw_ref.replace("\\", "/")
        cleaned = cleaned[2:] if cleaned.startswith("./") else cleaned
        for root in roots:
            candidates.append(root / raw_ref)
            candidates.append(root / cleaned)

    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            continue

        # Only markdown artifacts from per-chat .pinpals stores are eligible
        if resolved.suffix.lower() != ".md":
            continue

        for chat_dir in chat_dirs:
            if _path_is_within(resolved, chat_dir):
                return resolved

    return None


def collect_chat_artifact_files(
    messages: Optional[Sequence[Dict]],
    *,
    project_root: str,
    workspace_root: Optional[str],
    candidate_chat_ids: Sequence[str],
) -> Set[Path]:
    """Collect safe, absolute artifact markdown files referenced by messages."""
    chat_dirs = _candidate_chat_dirs(project_root, workspace_root, candidate_chat_ids)
    if not chat_dirs:
        return set()

    roots: List[Path] = []
    if project_root:
        roots.append(Path(project_root).resolve())
    if workspace_root:
        roots.append(Path(workspace_root).resolve())

    files: Set[Path] = set()
    for raw_ref in extract_artifact_refs_from_messages(messages):
        resolved = _resolve_ref_to_chat_artifact(raw_ref, chat_dirs=chat_dirs, roots=roots)
        if resolved:
            files.add(resolved)

    return files


def build_artifact_revert_plan(
    *,
    dead_messages: Optional[Sequence[Dict]],
    kept_messages: Optional[Sequence[Dict]],
    project_root: str,
    workspace_root: Optional[str],
    candidate_chat_ids: Sequence[str],
) -> Dict:
    """Build a safe artifact-delete plan for a history mutation."""
    dead_files = collect_chat_artifact_files(
        dead_messages,
        project_root=project_root,
        workspace_root=workspace_root,
        candidate_chat_ids=candidate_chat_ids,
    )

    kept_files = collect_chat_artifact_files(
        kept_messages,
        project_root=project_root,
        workspace_root=workspace_root,
        candidate_chat_ids=candidate_chat_ids,
    )

    files_to_delete = sorted(dead_files - kept_files, key=lambda p: str(p).lower())

    display_roots: List[Path] = []
    if project_root:
        display_roots.append(Path(project_root).resolve())
    if workspace_root:
        display_roots.append(Path(workspace_root).resolve())

    return {
        "count": len(files_to_delete),
        "files": files_to_delete,
        "artifacts": [
            {"file": _normalize_display_path(path, display_roots), "action": "DELETE"}
            for path in files_to_delete
        ],
    }


def apply_artifact_revert_plan(plan: Dict) -> Dict:
    """Apply an artifact-delete plan and prune registry entries."""
    from server.engine.artifacts import get_artifact_registry

    result = {
        "deleted_count": 0,
        "deleted_files": [],
        "registry_entries_removed": 0,
        "errors": [],
    }

    for file_path in plan.get("files", []):
        try:
            path = Path(file_path).resolve()
        except Exception:
            continue

        try:
            if path.exists():
                path.unlink()
                result["deleted_count"] += 1
                result["deleted_files"].append(str(path).replace("\\", "/"))
        except Exception as e:
            result["errors"].append(f"delete_failed:{path}:{e}")

        # Registry prune should run even when file is already missing.
        try:
            registry = get_artifact_registry(path.parent)
            entry = registry.find_by_filename(path.name)
            if entry:
                registry.remove(entry.id)
                result["registry_entries_removed"] += 1
        except Exception as e:
            result["errors"].append(f"registry_cleanup_failed:{path}:{e}")

    return result
