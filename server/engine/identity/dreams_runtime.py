from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Tuple

from .dreams import is_default_dreams_document
from .dreams_store import StoredDreamsDocument, load_dreams_if_present
from .prompt_runtime import IdentityRuntimeSettings, load_identity_runtime_settings

logger = logging.getLogger(__name__)


class SharedDreamsRequestMode(str, Enum):
    IDENTITY_BLOCK = "identity_block"
    PLANNER_BUNDLE = "planner_bundle"
    DISABLED = "disabled"


@dataclass(frozen=True)
class DreamsRuntimeState:
    settings: IdentityRuntimeSettings
    document: Optional[StoredDreamsDocument]

    @property
    def requested(self) -> bool:
        return bool(
            self.settings.dreams_enabled
            and self.document is not None
            and self.document.compiled.rendered_text.strip()
            and not is_default_dreams_document(self.document.compiled.document)
        )


class SharedDreamsRequiresV2Error(NotImplementedError):
    def __init__(
        self,
        *,
        origin: str,
        prompt_version: str,
        model: str,
        reason: str,
    ) -> None:
        super().__init__(
            "Shared Dreams requires the V2 prompt path. "
            "Use /api/agent/v1/chat with prompt_version=v2 and keep identity.enabled=true with use_legacy_identity=false. "
            f"Reason: {reason}"
        )
        self.origin = origin
        self.prompt_version = prompt_version
        self.model = model
        self.reason = reason


def resolve_shared_dreams_request_mode(context: Optional[Mapping[str, Any]]) -> str:
    if not isinstance(context, Mapping):
        return SharedDreamsRequestMode.IDENTITY_BLOCK.value
    raw = str(context.get("shared_dreams_request_mode") or SharedDreamsRequestMode.IDENTITY_BLOCK.value).strip().lower()
    if raw in {
        SharedDreamsRequestMode.IDENTITY_BLOCK.value,
        SharedDreamsRequestMode.PLANNER_BUNDLE.value,
        SharedDreamsRequestMode.DISABLED.value,
    }:
        return raw
    return SharedDreamsRequestMode.IDENTITY_BLOCK.value


def get_dreams_runtime_state(
    *,
    relay_dir: str,
    user_home: Optional[str] = None,
) -> DreamsRuntimeState:
    settings = load_identity_runtime_settings(relay_dir)
    document = load_dreams_if_present(user_home=user_home)
    return DreamsRuntimeState(settings=settings, document=document)


def emit_prompt_path_telemetry(
    *,
    origin: str,
    prompt_version: str,
    agent_config: Mapping[str, Any],
    settings: IdentityRuntimeSettings,
    dreams_requested: bool,
) -> None:
    model = str(agent_config.get("model") or "unknown")
    if prompt_version != "v2":
        logger.warning(
            "[DEPRECATED_V1_PATH_HIT] Caller: %s | Model: %s | PromptVersion: %s | DreamsRequested: %s",
            origin,
            model,
            prompt_version,
            dreams_requested,
        )
    if settings.use_legacy_identity or not settings.enabled:
        identity_source = "use_legacy_identity" if settings.use_legacy_identity else "identity_disabled"
        logger.warning(
            "[DEPRECATED_LEGACY_IDENTITY_PATH_HIT] Caller: %s | Model: %s | IdentitySource: %s | DreamsRequested: %s",
            origin,
            model,
            identity_source,
            dreams_requested,
        )


def ensure_dreams_prompt_path_supported(
    *,
    prompt_version: str,
    relay_dir: str,
    origin: str,
    agent_config: Mapping[str, Any],
    user_home: Optional[str] = None,
    request_mode: str = SharedDreamsRequestMode.IDENTITY_BLOCK.value,
) -> DreamsRuntimeState:
    state = get_dreams_runtime_state(relay_dir=relay_dir, user_home=user_home)
    normalized_request_mode = resolve_shared_dreams_request_mode({"shared_dreams_request_mode": request_mode})
    emit_prompt_path_telemetry(
        origin=origin,
        prompt_version=prompt_version,
        agent_config=agent_config,
        settings=state.settings,
        dreams_requested=state.requested,
    )
    if not state.requested or normalized_request_mode == SharedDreamsRequestMode.DISABLED.value:
        return state
    if prompt_version != "v2":
        raise SharedDreamsRequiresV2Error(
            origin=origin,
            prompt_version=prompt_version,
            model=str(agent_config.get("model") or "unknown"),
            reason="Shared Dreams is only wired into the V2 prompt compiler.",
        )
    if state.settings.use_legacy_identity:
        raise SharedDreamsRequiresV2Error(
            origin=origin,
            prompt_version=prompt_version,
            model=str(agent_config.get("model") or "unknown"),
            reason="use_legacy_identity is enabled, so the request would bypass the compiled V2 identity path.",
        )
    if not state.settings.enabled:
        raise SharedDreamsRequiresV2Error(
            origin=origin,
            prompt_version=prompt_version,
            model=str(agent_config.get("model") or "unknown"),
            reason="identity.enabled is false, so the request would bypass the compiled V2 identity path.",
        )
    return state


def build_v2_dreams_prompt_block(
    state: DreamsRuntimeState,
    *,
    request_mode: str = SharedDreamsRequestMode.IDENTITY_BLOCK.value,
) -> Tuple[str, Dict[str, Any]]:
    normalized_request_mode = resolve_shared_dreams_request_mode({"shared_dreams_request_mode": request_mode})
    if not state.requested or state.document is None:
        return "", {
            "enabled": state.settings.dreams_enabled,
            "requested": False,
            "applied": False,
            "request_mode": normalized_request_mode,
        }
    compiled = state.document.compiled
    report = {
        "enabled": state.settings.dreams_enabled,
        "requested": True,
        "applied": normalized_request_mode == SharedDreamsRequestMode.IDENTITY_BLOCK.value,
        "request_mode": normalized_request_mode,
        "storage_path": state.document.storage_path,
        "source_hash": state.document.content_hash,
        "token_estimate": compiled.token_estimate,
        "signals": [
            {
                "category": signal.category,
                "text": signal.text,
                "weight": signal.weight,
                "tags": list(signal.tags),
            }
            for signal in compiled.signals
        ],
        "mission": compiled.document.mission,
        "technical_north_stars": list(compiled.document.technical_north_stars),
        "quality_standards": list(compiled.document.quality_standards),
        "product_vision": list(compiled.document.product_vision),
        "inspirations": list(compiled.document.inspirations),
    }
    if normalized_request_mode != SharedDreamsRequestMode.IDENTITY_BLOCK.value:
        report["suppressed"] = True
        return "", report
    prompt_block = f"<SHARED_DREAMS>\n{compiled.rendered_text}\n</SHARED_DREAMS>\n"
    return prompt_block, report
