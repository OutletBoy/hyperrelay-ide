from __future__ import annotations

from typing import Any, Dict, Mapping, MutableMapping, Optional, Tuple

from .models import ProfileRegistry, ProfileRegistryEntry
from .registry import load_profile_registry

DEFAULT_IDENTITY_PROFILE_ID = "shared-default"
DEFAULT_IDENTITY_PROFILE_NAME = "Shared Default"
DEFAULT_IDENTITY_PROFILE_DESCRIPTION = "Default profile shared across newly created agents."


def normalize_identity_profile_id(value: Any) -> str:
    profile_id = str(value or "").strip()
    return profile_id or DEFAULT_IDENTITY_PROFILE_ID


def apply_agent_identity_profile_defaults(agent_data: Mapping[str, Any]) -> Dict[str, Any]:
    normalized = dict(agent_data)
    normalized["identity_profile_id"] = normalize_identity_profile_id(
        normalized.get("identity_profile_id")
    )
    return normalized


def normalize_identity_profile_update(updates: Mapping[str, Any]) -> Dict[str, Any]:
    normalized = dict(updates)
    if "identity_profile_id" in normalized:
        normalized["identity_profile_id"] = normalize_identity_profile_id(
            normalized.get("identity_profile_id")
        )
    return normalized


def ensure_roster_identity_profile_ids(roster: MutableMapping[str, Any]) -> bool:
    agents = roster.get("agents")
    if not isinstance(agents, list):
        return False

    changed = False
    for agent in agents:
        if not isinstance(agent, dict):
            continue
        normalized_profile_id = normalize_identity_profile_id(
            agent.get("identity_profile_id")
        )
        if agent.get("identity_profile_id") != normalized_profile_id:
            agent["identity_profile_id"] = normalized_profile_id
            changed = True
    return changed


def _default_profile_entry() -> ProfileRegistryEntry:
    return ProfileRegistryEntry(
        id=DEFAULT_IDENTITY_PROFILE_ID,
        name=DEFAULT_IDENTITY_PROFILE_NAME,
        description=DEFAULT_IDENTITY_PROFILE_DESCRIPTION,
        scope="global",
        source="native",
    )


def ensure_default_profile_registry_entry(
    registry: ProfileRegistry,
) -> ProfileRegistry:
    if registry.get_profile(DEFAULT_IDENTITY_PROFILE_ID) is not None:
        return registry
    return ProfileRegistry(
        version=registry.version,
        profiles=(_default_profile_entry(), *registry.profiles),
    )


def list_identity_profiles(
    user_home: Optional[str] = None,
) -> Tuple[ProfileRegistryEntry, ...]:
    registry = ensure_default_profile_registry_entry(
        load_profile_registry(user_home=user_home)
    )
    return registry.profiles


def resolve_agent_identity_profile_id(agent_config: Mapping[str, Any]) -> str:
    raw_profile_id = None
    try:
        raw_profile_id = agent_config.get("identity_profile_id")
    except AttributeError:
        raw_profile_id = getattr(agent_config, "identity_profile_id", None)
    return normalize_identity_profile_id(raw_profile_id)
