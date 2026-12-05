from __future__ import annotations

import os
from pathlib import Path
from typing import FrozenSet, Iterable, Optional, Tuple

from server.engine.storage_paths import legacy_dir, pinpals_dir

from .models import IdentityFileRef, ProfileRegistry

IDENTITY_CATEGORY_ORDER: Tuple[str, ...] = (
    "rules",
    "user",
    "project",
    "soul",
    "identity",
    "memory",
    "dreams",
)

_SHARED_CATEGORY_FILENAMES = {
    "rules": "RULES.md",
    "user": "USER.md",
    "dreams": "DREAMS.md",
}

_PROFILE_CATEGORY_FILENAMES = {
    "soul": "SOUL.md",
    "identity": "IDENTITY.md",
    "memory": "MEMORY.md",
}

_CATEGORY_TIERS = {
    "rules": "shared_global",
    "user": "shared_global",
    "project": "project_local",
    "soul": "profile_global",
    "identity": "profile_global",
    "memory": "profile_global",
    "dreams": "shared_global",
}


def resolve_user_home(user_home: Optional[str] = None) -> Path:
    if user_home:
        return Path(user_home).expanduser().resolve()
    return Path.home().resolve()


def get_global_identity_root(user_home: Optional[str] = None) -> Path:
    home_root = resolve_user_home(user_home)
    preferred = pinpals_dir(str(home_root)) / "identity"
    fallback = legacy_dir(str(home_root)) / "identity"
    if preferred.exists():
        return preferred
    if fallback.exists():
        return fallback
    return preferred


def get_project_identity_root(project_root: str) -> Path:
    resolved_project_root = Path(project_root).resolve()
    preferred = pinpals_dir(str(resolved_project_root)) / "identity"
    fallback = legacy_dir(str(resolved_project_root)) / "identity"
    if preferred.exists():
        return preferred
    if fallback.exists():
        return fallback
    return preferred


def get_shared_identity_dir(user_home: Optional[str] = None) -> Path:
    return get_global_identity_root(user_home) / "shared"


def get_profiles_dir(user_home: Optional[str] = None) -> Path:
    return get_global_identity_root(user_home) / "profiles"


def get_profile_identity_dir(profile_id: str, user_home: Optional[str] = None) -> Path:
    return get_profiles_dir(user_home) / profile_id


def get_profile_registry_path(user_home: Optional[str] = None) -> Path:
    return get_global_identity_root(user_home) / "profile_registry.json"


def get_project_document_path(project_root: str) -> Path:
    return get_project_identity_root(project_root) / "PROJECT.md"


def _normalize_registry_path(raw_path: str, user_home: Optional[str] = None) -> Path:
    expanded = os.path.expandvars(raw_path)
    candidate = Path(expanded).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (get_global_identity_root(user_home) / candidate).resolve()


def resolve_profile_document_path(
    category: str,
    profile_id: str,
    user_home: Optional[str] = None,
    registry: Optional[ProfileRegistry] = None,
) -> Path:
    if category not in _PROFILE_CATEGORY_FILENAMES:
        raise ValueError(f"Unsupported profile category: {category}")
    if registry is not None:
        profile = registry.get_profile(profile_id)
        if profile is not None:
            registry_key = category
            if registry_key in profile.paths and profile.paths[registry_key]:
                return _normalize_registry_path(profile.paths[registry_key], user_home)
    return get_profile_identity_dir(profile_id, user_home) / _PROFILE_CATEGORY_FILENAMES[category]


def build_identity_file_refs(
    project_root: str,
    profile_id: str,
    user_home: Optional[str] = None,
    registry: Optional[ProfileRegistry] = None,
    excluded_categories: Optional[Iterable[str]] = None,
) -> Tuple[IdentityFileRef, ...]:
    if registry is None:
        from .registry import load_profile_registry

        registry = load_profile_registry(user_home=user_home)

    shared_dir = get_shared_identity_dir(user_home)
    excluded: FrozenSet[str] = frozenset(str(category) for category in (excluded_categories or ()))
    refs = []
    for category in IDENTITY_CATEGORY_ORDER:
        if category in excluded:
            continue
        if category in _SHARED_CATEGORY_FILENAMES:
            path = shared_dir / _SHARED_CATEGORY_FILENAMES[category]
        elif category == "project":
            path = get_project_document_path(project_root)
        else:
            path = resolve_profile_document_path(
                category=category,
                profile_id=profile_id,
                user_home=user_home,
                registry=registry,
            )
        resolved_path = path.resolve()
        if not resolved_path.exists():
            continue
        refs.append(
            IdentityFileRef(
                tier=_CATEGORY_TIERS[category],
                category=category,
                profile_id=profile_id if category in _PROFILE_CATEGORY_FILENAMES else None,
                absolute_path=str(resolved_path),
                always_inject=True,
            )
        )
    return tuple(refs)


def iter_identity_file_paths(refs: Iterable[IdentityFileRef]) -> Tuple[Path, ...]:
    return tuple(Path(ref.absolute_path) for ref in refs)
