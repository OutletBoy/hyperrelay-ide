from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

VALID_PROMPT_VERSIONS = frozenset({"v1", "v1_slim", "v2"})


@dataclass(frozen=True)
class PromptModeDecision:
    effective_prompt_version: str
    source: str
    deprecated: bool


def normalize_prompt_version(candidate: Optional[str], default: str = "v1") -> str:
    value = str(candidate or "").strip().lower()
    if value in VALID_PROMPT_VERSIONS:
        return value
    return default if default in VALID_PROMPT_VERSIONS else "v1"


def resolve_effective_prompt_version(
    *,
    requested_prompt_version: Optional[str],
    session_prompt_version: Optional[str],
    is_resumption: bool,
    feature_flags: Mapping[str, Any],
) -> PromptModeDecision:
    if is_resumption and session_prompt_version:
        effective = normalize_prompt_version(session_prompt_version)
        return PromptModeDecision(
            effective_prompt_version=effective,
            source="session",
            deprecated=effective != "v2",
        )

    config_default = normalize_prompt_version(feature_flags.get("prompt_version"), default="v1")
    allow_override = bool(feature_flags.get("prompt_version_allow_override", True))
    if requested_prompt_version and allow_override:
        requested = normalize_prompt_version(requested_prompt_version, default=config_default)
        source = "override" if requested == str(requested_prompt_version).strip().lower() else "config"
        return PromptModeDecision(
            effective_prompt_version=requested,
            source=source,
            deprecated=requested != "v2",
        )

    return PromptModeDecision(
        effective_prompt_version=config_default,
        source="config",
        deprecated=config_default != "v2",
    )


def build_prompt_path_origin(*, endpoint: str, prompt_version: str, source: str) -> str:
    return f"{endpoint} | PromptVersion: {prompt_version} | Source: {source}"
