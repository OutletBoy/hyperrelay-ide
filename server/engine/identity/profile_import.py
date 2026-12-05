from __future__ import annotations

import json
from difflib import unified_diff
from pathlib import Path
from typing import Any, Mapping, Optional

from server.agent_manager import get_agent_manager

from .profile_store import load_profile_detail, upsert_profile_from_documents
from .store_utils import IdentityValidationError, PROFILE_CATEGORIES, coerce_text, ensure_profile_id


VALID_IMPORT_MODES = {"clone_new", "overwrite_existing", "clone_and_bind"}



def pick_source_project(
    *,
    active_project_root: str,
    tkinter_available: bool,
    source_project_path: Optional[str] = None,
) -> dict[str, Any]:
    if source_project_path:
        selected_project_path = _resolve_source_project(source_project_path)
    else:
        if not tkinter_available:
            raise IdentityValidationError(
                "tkinter is not available. Provide source_project_path explicitly for import selection."
            )
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            selected_folder = filedialog.askdirectory(
                title="Select Source Project For Identity Import",
                initialdir=active_project_root,
            )
        finally:
            root.destroy()
        if not selected_folder:
            return {"selected_project_path": "", "status": "cancelled", "available_profiles": []}
        selected_project_path = _resolve_source_project(selected_folder)

    profile_ids = list_source_profiles(selected_project_path)
    return {
        "selected_project_path": str(selected_project_path),
        "status": "selected",
        "available_profiles": profile_ids,
    }



def preview_profile_import(
    *,
    current_project_root: str,
    source_project_path: str,
    source_profile_id: str,
    target_mode: str,
    target_profile_id: Optional[str],
    bind_agent_id: Optional[str],
    relay_dir: str,
    user_home: Optional[str] = None,
) -> dict[str, Any]:
    normalized_mode = _normalize_import_mode(target_mode)
    resolved_source_project = _resolve_source_project(source_project_path)
    source_entry = _load_source_profile_entry(resolved_source_project, source_profile_id)
    resolved_target_profile_id = _resolve_target_profile_id(
        source_profile_id=source_entry["id"],
        target_mode=normalized_mode,
        target_profile_id=target_profile_id,
    )
    source_documents = _load_source_documents(resolved_source_project, source_entry)
    warnings = _build_import_warnings(
        current_project_root=current_project_root,
        source_project_path=str(resolved_source_project),
        bind_agent_id=bind_agent_id,
    )

    existing_profile = None
    try:
        existing_profile = load_profile_detail(resolved_target_profile_id, relay_dir=relay_dir, user_home=user_home)
    except Exception:
        existing_profile = None

    if existing_profile is not None and normalized_mode != "overwrite_existing":
        raise IdentityValidationError(
            f"Target profile '{resolved_target_profile_id}' already exists. Use overwrite_existing or choose a new target_profile_id."
        )
    if existing_profile is None and normalized_mode == "overwrite_existing":
        raise IdentityValidationError(
            f"Target profile '{resolved_target_profile_id}' was not found for overwrite_existing."
        )
    if normalized_mode == "clone_and_bind" and not coerce_text(bind_agent_id):
        raise IdentityValidationError("bind_agent_id is required for clone_and_bind imports.")

    diffs = {
        category: _build_diff(
            before=(existing_profile or {}).get("documents", {}).get(category, {}).get("markdown_text", ""),
            after=source_documents[category]["markdown_text"],
            category=category,
        )
        for category in PROFILE_CATEGORIES
    }

    return {
        "source_project_path": str(resolved_source_project),
        "source_profile_id": source_entry["id"],
        "source_profile_name": source_entry["name"],
        "target_mode": normalized_mode,
        "target_profile_id": resolved_target_profile_id,
        "bind_agent_id": coerce_text(bind_agent_id),
        "warnings": warnings,
        "files": source_documents,
        "diffs": diffs,
    }



def apply_profile_import(
    *,
    current_project_root: str,
    source_project_path: str,
    source_profile_id: str,
    target_mode: str,
    target_profile_id: Optional[str],
    bind_agent_id: Optional[str],
    relay_dir: str,
    user_home: Optional[str] = None,
) -> dict[str, Any]:
    preview = preview_profile_import(
        current_project_root=current_project_root,
        source_project_path=source_project_path,
        source_profile_id=source_profile_id,
        target_mode=target_mode,
        target_profile_id=target_profile_id,
        bind_agent_id=bind_agent_id,
        relay_dir=relay_dir,
        user_home=user_home,
    )
    documents = {
        category: preview["files"][category]["markdown_text"]
        for category in PROFILE_CATEGORIES
    }
    profile = upsert_profile_from_documents(
        profile_id=preview["target_profile_id"],
        name=preview["source_profile_name"],
        description=f"Imported from {preview['source_project_path']}",
        documents=documents,
        relay_dir=relay_dir,
        user_home=user_home,
        source="imported",
        scope="global",
        overwrite=preview["target_mode"] == "overwrite_existing",
    )

    binding = None
    if preview.get("bind_agent_id"):
        binding = _bind_agent_to_profile(
            relay_dir=relay_dir,
            agent_id=preview["bind_agent_id"],
            profile_id=preview["target_profile_id"],
        )
    return {
        "profile": profile,
        "binding": binding,
        "preview": preview,
    }



def list_source_profiles(source_project_path: Path) -> list[str]:
    registry = _load_source_registry(source_project_path)
    profiles = registry.get("profiles") or []
    if not isinstance(profiles, list):
        return []
    profile_ids: list[str] = []
    for profile in profiles:
        if not isinstance(profile, Mapping):
            continue
        profile_id = str(profile.get("id") or "").strip()
        if profile_id:
            profile_ids.append(profile_id)
    return sorted(profile_ids)



def _resolve_source_project(source_project_path: str) -> Path:
    resolved = Path(source_project_path).expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise IdentityValidationError(f"Source project path '{source_project_path}' was not found.")
    return resolved



def _resolve_target_profile_id(*, source_profile_id: str, target_mode: str, target_profile_id: Optional[str]) -> str:
    provided = coerce_text(target_profile_id)
    if provided:
        return ensure_profile_id(provided)
    if target_mode == "overwrite_existing":
        return ensure_profile_id(source_profile_id)
    return ensure_profile_id(f"{source_profile_id}-copy")



def _normalize_import_mode(target_mode: Any) -> str:
    normalized = str(target_mode or "clone_new").strip().lower()
    if normalized not in VALID_IMPORT_MODES:
        raise IdentityValidationError(
            f"Unsupported target_mode '{normalized}'. Expected one of: {sorted(VALID_IMPORT_MODES)}"
        )
    return normalized



def _source_identity_root(source_project_path: Path) -> Path:
    return source_project_path / ".pinpals" / "identity"



def _load_source_registry(source_project_path: Path) -> dict[str, Any]:
    registry_path = _source_identity_root(source_project_path) / "profile_registry.json"
    if not registry_path.exists():
        raise IdentityValidationError(
            f"No importable identity registry was found in '{source_project_path}'."
        )
    try:
        payload = json.loads(registry_path.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError) as exc:
        raise IdentityValidationError(f"Source identity registry is invalid: {exc}") from exc
    if not isinstance(payload, dict):
        raise IdentityValidationError("Source identity registry root must be an object.")
    return payload



def _load_source_profile_entry(source_project_path: Path, source_profile_id: str) -> dict[str, Any]:
    normalized_profile_id = ensure_profile_id(source_profile_id)
    profiles = _load_source_registry(source_project_path).get("profiles") or []
    for profile in profiles:
        if not isinstance(profile, Mapping):
            continue
        if str(profile.get("id") or "").strip() == normalized_profile_id:
            return {
                "id": normalized_profile_id,
                "name": str(profile.get("name") or normalized_profile_id).strip(),
                "description": str(profile.get("description") or "").strip(),
                "paths": dict(profile.get("paths") or {}),
            }
    raise IdentityValidationError(
        f"Source profile '{normalized_profile_id}' was not found in '{source_project_path}'."
    )



def _load_source_documents(source_project_path: Path, source_entry: Mapping[str, Any]) -> dict[str, Any]:
    identity_root = _source_identity_root(source_project_path)
    documents: dict[str, Any] = {}
    for category in PROFILE_CATEGORIES:
        raw_path = str((source_entry.get("paths") or {}).get(category) or "").strip()
        if raw_path:
            candidate = (identity_root / raw_path).resolve()
        else:
            candidate = (identity_root / "profiles" / source_entry["id"] / f"{category.upper()}.md").resolve()
        if not candidate.exists():
            raise IdentityValidationError(
                f"Source profile '{source_entry['id']}' is missing {category.upper()}.md."
            )
        markdown_text = candidate.read_text(encoding="utf-8")
        documents[category] = {
            "storage_path": str(candidate),
            "markdown_text": markdown_text.rstrip() + "\n",
        }
    return documents



def _build_import_warnings(
    *,
    current_project_root: str,
    source_project_path: str,
    bind_agent_id: Optional[str],
) -> list[str]:
    warnings: list[str] = []
    if Path(current_project_root).resolve() == Path(source_project_path).resolve():
        warnings.append("Source project matches the current project; import behaves like a local clone.")
    return warnings



def _build_diff(*, before: str, after: str, category: str) -> str:
    diff_lines = list(
        unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=f"current/{category}.md",
            tofile=f"source/{category}.md",
            lineterm="",
        )
    )
    return "\n".join(diff_lines) if diff_lines else "No changes"



def _bind_agent_to_profile(*, relay_dir: str, agent_id: str, profile_id: str) -> dict[str, str]:
    manager = get_agent_manager(relay_dir)
    manager.reload()
    success, message = manager.update_agent(agent_id, {"identity_profile_id": profile_id})
    if not success:
        raise IdentityValidationError(message)
    return {
        "agent_id": agent_id,
        "identity_profile_id": profile_id,
        "message": message,
    }
