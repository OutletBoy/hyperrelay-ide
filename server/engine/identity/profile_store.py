from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

from .models import ProfileRegistry, ProfileRegistryEntry
from .paths import get_profile_registry_path, resolve_profile_document_path
from .profile_binding import ensure_default_profile_registry_entry
from .registry import load_profile_registry
from .store_utils import (
    PROFILE_CATEGORIES,
    IdentityConflictError,
    IdentityMutationForbiddenError,
    IdentityValidationError,
    build_default_profile_markdown,
    coerce_text,
    ensure_profile_id,
    load_document_payload,
    normalize_profile_document_markdown,
    utc_now_iso,
    write_atomic_json,
    write_atomic_text,
)

PROFILE_FILENAMES = {
    "soul": "SOUL.md",
    "identity": "IDENTITY.md",
    "memory": "MEMORY.md",
}



def list_profile_summaries(*, relay_dir: str, user_home: Optional[str] = None) -> list[dict[str, Any]]:
    registry = _load_registry(user_home=user_home)
    bindings = _load_profile_bindings(relay_dir)
    summaries: list[dict[str, Any]] = []
    for entry in registry.profiles:
        detail = _load_profile_documents(entry, user_home=user_home, create_missing=True)
        bound_agent_ids = bindings.get(entry.id, [])
        summaries.append(
            {
                "id": entry.id,
                "name": entry.name,
                "description": entry.description,
                "scope": entry.scope,
                "source": entry.source,
                "bound_agent_ids": list(bound_agent_ids),
                "bound_agent_count": len(bound_agent_ids),
                "updated_at": _resolve_updated_at(detail),
            }
        )
    return summaries



def load_profile_detail(profile_id: str, *, relay_dir: str, user_home: Optional[str] = None) -> dict[str, Any]:
    normalized_profile_id = ensure_profile_id(profile_id)
    registry = _load_registry(user_home=user_home)
    entry = registry.get_profile(normalized_profile_id)
    if entry is None:
        raise IdentityValidationError(f"Profile '{normalized_profile_id}' was not found.")
    documents = _load_profile_documents(entry, user_home=user_home, create_missing=True)
    bindings = _load_profile_bindings(relay_dir)
    bound_agent_ids = bindings.get(entry.id, [])
    return {
        "id": entry.id,
        "name": entry.name,
        "description": entry.description,
        "scope": entry.scope,
        "source": entry.source,
        "bound_agent_ids": list(bound_agent_ids),
        "bound_agent_count": len(bound_agent_ids),
        "updated_at": _resolve_updated_at(documents),
        "documents": documents,
    }



def create_profile(
    *,
    profile_id: str,
    name: str,
    description: str = "",
    relay_dir: str,
    user_home: Optional[str] = None,
    source: str = "native",
    scope: str = "global",
) -> dict[str, Any]:
    normalized_profile_id = ensure_profile_id(profile_id)
    display_name = coerce_text(name)
    if not display_name:
        raise IdentityValidationError("name is required.")

    registry = _load_registry(user_home=user_home)
    if registry.get_profile(normalized_profile_id) is not None:
        raise IdentityValidationError(f"Profile '{normalized_profile_id}' already exists.")

    documents = {
        category: build_default_profile_markdown(normalized_profile_id, category)
        for category in PROFILE_CATEGORIES
    }
    return upsert_profile_from_documents(
        profile_id=normalized_profile_id,
        name=display_name,
        description=description,
        documents=documents,
        relay_dir=relay_dir,
        user_home=user_home,
        source=source,
        scope=scope,
        overwrite=False,
    )



def clone_profile(
    *,
    source_profile_id: str,
    target_profile_id: str,
    name: str,
    description: str = "",
    relay_dir: str,
    user_home: Optional[str] = None,
) -> dict[str, Any]:
    normalized_source = ensure_profile_id(source_profile_id)
    source_detail = load_profile_detail(normalized_source, relay_dir=relay_dir, user_home=user_home)
    documents = {
        category: source_detail["documents"][category]["markdown_text"]
        for category in PROFILE_CATEGORIES
    }
    return upsert_profile_from_documents(
        profile_id=target_profile_id,
        name=name,
        description=description or f"Cloned from {normalized_source}",
        documents=documents,
        relay_dir=relay_dir,
        user_home=user_home,
        source="cloned",
        scope=source_detail.get("scope") or "global",
        overwrite=False,
    )



def save_profile_document(
    *,
    profile_id: str,
    category: str,
    markdown_text: str,
    expected_hash: Optional[str],
    relay_dir: str,
    user_home: Optional[str] = None,
    actor: str = "user",
) -> dict[str, Any]:
    if actor != "user":
        raise IdentityMutationForbiddenError(
            "AI must use the approval-gated identity mutation path. Direct profile API writes are blocked."
        )
    normalized_profile_id = ensure_profile_id(profile_id)
    normalized_category = str(category or "").strip().lower()
    if normalized_category not in PROFILE_CATEGORIES:
        raise IdentityValidationError(f"Unsupported profile document category: {normalized_category}")

    registry = _load_registry(user_home=user_home)
    entry = registry.get_profile(normalized_profile_id)
    if entry is None:
        raise IdentityValidationError(f"Profile '{normalized_profile_id}' was not found.")

    path = resolve_profile_document_path(
        normalized_category,
        normalized_profile_id,
        user_home=user_home,
        registry=registry,
    )
    current_hash = ""
    if path.exists():
        current_payload = load_document_payload(path, category=normalized_category)
        current_hash = current_payload["hash"]
    if expected_hash is not None and expected_hash != current_hash:
        raise IdentityConflictError(current_hash)

    normalized_markdown = normalize_profile_document_markdown(
        markdown_text,
        profile_id=normalized_profile_id,
        category=normalized_category,
    )
    write_atomic_text(path, normalized_markdown)
    return load_document_payload(path, category=normalized_category)



def upsert_profile_from_documents(
    *,
    profile_id: str,
    name: str,
    description: str,
    documents: Mapping[str, str],
    relay_dir: str,
    user_home: Optional[str] = None,
    source: str,
    scope: str,
    overwrite: bool,
) -> dict[str, Any]:
    normalized_profile_id = ensure_profile_id(profile_id)
    display_name = coerce_text(name)
    if not display_name:
        raise IdentityValidationError("name is required.")

    registry = _load_registry(user_home=user_home)
    existing_entry = registry.get_profile(normalized_profile_id)
    if existing_entry is not None and not overwrite:
        raise IdentityValidationError(f"Profile '{normalized_profile_id}' already exists.")
    if existing_entry is None and overwrite:
        raise IdentityValidationError(f"Profile '{normalized_profile_id}' was not found for overwrite.")

    normalized_documents = {
        category: normalize_profile_document_markdown(
            str(documents.get(category) or ""),
            profile_id=normalized_profile_id,
            category=category,
        )
        for category in PROFILE_CATEGORIES
    }

    entries: list[ProfileRegistryEntry] = [
        entry for entry in registry.profiles if entry.id != normalized_profile_id
    ]
    entries.append(
        ProfileRegistryEntry(
            id=normalized_profile_id,
            name=display_name,
            description=coerce_text(description),
            scope=str(scope or "global"),
            source=str(source or "native"),
            paths={
                category: f"profiles/{normalized_profile_id}/{PROFILE_FILENAMES[category]}"
                for category in PROFILE_CATEGORIES
            },
        )
    )
    updated_registry = ProfileRegistry(version=max(int(registry.version or 1), 1), profiles=tuple(entries))

    for category, markdown_text in normalized_documents.items():
        path = resolve_profile_document_path(
            category,
            normalized_profile_id,
            user_home=user_home,
            registry=updated_registry,
        )
        write_atomic_text(path, markdown_text)

    _save_registry(updated_registry, user_home=user_home)
    return load_profile_detail(normalized_profile_id, relay_dir=relay_dir, user_home=user_home)



def _load_registry(*, user_home: Optional[str]) -> ProfileRegistry:
    return ensure_default_profile_registry_entry(load_profile_registry(user_home=user_home))



def _save_registry(registry: ProfileRegistry, *, user_home: Optional[str]) -> None:
    registry_payload = {
        "version": max(int(registry.version or 1), 1),
        "profiles": [
            {
                "id": entry.id,
                "name": entry.name,
                "description": entry.description,
                "scope": entry.scope,
                "source": entry.source,
                "paths": dict(entry.paths),
            }
            for entry in registry.profiles
        ],
    }
    write_atomic_json(get_profile_registry_path(user_home), registry_payload)



def _load_profile_bindings(relay_dir: str) -> dict[str, list[str]]:
    roster_path = Path(relay_dir).resolve() / "roster.json"
    if not roster_path.exists():
        return {}
    try:
        payload = json.loads(roster_path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        return {}
    agents = payload.get("agents") or []
    bindings: dict[str, list[str]] = {}
    if not isinstance(agents, list):
        return bindings
    for agent in agents:
        if not isinstance(agent, Mapping):
            continue
        profile_id = str(agent.get("identity_profile_id") or "shared-default").strip() or "shared-default"
        agent_id = str(agent.get("id") or "").strip()
        if not agent_id:
            continue
        bindings.setdefault(profile_id, []).append(agent_id)
    return bindings



def _load_profile_documents(
    entry: ProfileRegistryEntry,
    *,
    user_home: Optional[str],
    create_missing: bool,
) -> dict[str, Any]:
    registry = _load_registry(user_home=user_home)
    documents: dict[str, Any] = {}
    for category in PROFILE_CATEGORIES:
        path = resolve_profile_document_path(
            category,
            entry.id,
            user_home=user_home,
            registry=registry,
        )
        if not path.exists() and create_missing:
            write_atomic_text(path, build_default_profile_markdown(entry.id, category))
        documents[category] = load_document_payload(path, category=category)
    return documents



def _resolve_updated_at(documents: Mapping[str, Any]) -> str:
    updated_at = ""
    for category in PROFILE_CATEGORIES:
        document = documents.get(category) or {}
        header = document.get("header") or {}
        candidate = str(header.get("last_updated") or "").strip()
        if candidate and candidate > updated_at:
            updated_at = candidate
    return updated_at or utc_now_iso()
