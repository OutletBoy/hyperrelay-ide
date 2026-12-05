from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Tuple

from .models import ProfileRegistry, ProfileRegistryEntry
from .paths import get_profile_registry_path


def _coerce_profiles(raw_profiles: Iterable[Any]) -> Tuple[ProfileRegistryEntry, ...]:
    profiles = []
    for raw_profile in raw_profiles:
        if not isinstance(raw_profile, dict):
            continue
        profile_id = str(raw_profile.get("id", "") or "").strip()
        if not profile_id:
            continue
        paths = raw_profile.get("paths") or {}
        if not isinstance(paths, dict):
            paths = {}
        profiles.append(
            ProfileRegistryEntry(
                id=profile_id,
                name=str(raw_profile.get("name", profile_id) or profile_id),
                description=str(raw_profile.get("description", "") or ""),
                scope=str(raw_profile.get("scope", "global") or "global"),
                source=str(raw_profile.get("source", "native") or "native"),
                paths={str(key): str(value) for key, value in paths.items() if value is not None},
            )
        )
    return tuple(profiles)


def load_profile_registry(user_home: str | None = None) -> ProfileRegistry:
    registry_path = Path(get_profile_registry_path(user_home))
    if not registry_path.exists():
        return ProfileRegistry(version=1, profiles=())

    payload = json.loads(registry_path.read_text(encoding="utf-8") or "{}")
    if not isinstance(payload, dict):
        return ProfileRegistry(version=1, profiles=())

    version = payload.get("version", 1)
    try:
        version = int(version)
    except (TypeError, ValueError):
        version = 1

    profiles = _coerce_profiles(payload.get("profiles") or ())
    return ProfileRegistry(version=version, profiles=profiles)
