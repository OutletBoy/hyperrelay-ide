from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from server.engine.soul import SoulLoader
from server.engine.token_counter import estimate_tokens

from .cache import IdentityCompilationCache
from .models import CompiledIdentityBlock
from .profile_binding import resolve_agent_identity_profile_id


@dataclass(frozen=True)
class IdentityRuntimeSettings:
    enabled: bool
    use_legacy_identity: bool
    use_legacy_soul_fallback: bool
    dreams_enabled: bool


@dataclass(frozen=True)
class IdentityPromptBlockResult:
    prompt_block: str
    mode: str
    source: str
    profile_id: str
    token_estimate: int
    included_files: Tuple[str, ...] = ()
    source_hashes: Mapping[str, str] = field(default_factory=dict)
    used_legacy_fallback: bool = False
    error: Optional[str] = None

    def to_report(self) -> Dict[str, Any]:
        report: Dict[str, Any] = {
            "mode": self.mode,
            "source": self.source,
            "profile_id": self.profile_id,
            "token_estimate": self.token_estimate,
            "included_files": list(self.included_files),
            "source_hashes": dict(self.source_hashes),
            "used_legacy_fallback": self.used_legacy_fallback,
        }
        if self.error:
            report["error"] = self.error
        return report


_COMPILATION_CACHE = IdentityCompilationCache()


def _load_relay_config(relay_dir: str) -> Dict[str, Any]:
    config_path = Path(relay_dir) / "config.json"
    if not config_path.exists():
        return {}
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_identity_runtime_settings(relay_dir: str) -> IdentityRuntimeSettings:
    config = _load_relay_config(relay_dir)
    feature_flags = config.get("feature_flags")
    if not isinstance(feature_flags, dict):
        feature_flags = {}

    identity_cfg = config.get("identity")
    if not isinstance(identity_cfg, dict):
        identity_cfg = {}

    use_legacy_identity = bool(
        config.get("use_legacy_identity", False)
        or feature_flags.get("use_legacy_identity", False)
    )
    enabled = bool(identity_cfg.get("enabled", False)) and not use_legacy_identity
    use_legacy_soul_fallback = bool(identity_cfg.get("use_legacy_soul_fallback", True))
    dreams_enabled = bool(identity_cfg.get("dreams_enabled", True))

    return IdentityRuntimeSettings(
        enabled=enabled,
        use_legacy_identity=use_legacy_identity,
        use_legacy_soul_fallback=use_legacy_soul_fallback,
        dreams_enabled=dreams_enabled,
    )


def format_compiled_identity_prompt_block(compiled: CompiledIdentityBlock) -> str:
    rendered_text = compiled.rendered_text.strip()
    if not rendered_text:
        return ""
    return f"<PROJECT_IDENTITY>\n{rendered_text}\n</PROJECT_IDENTITY>\n"


def merge_v2_identity_block(base_identity_block: str, identity_prompt_block: str) -> str:
    base_text = (base_identity_block or "").strip()
    compiled_text = (identity_prompt_block or "").strip()
    if base_text and compiled_text:
        return f"{base_text}\n\n{compiled_text}"
    return compiled_text or base_text


def _build_legacy_identity_block(
    project_root: str,
    *,
    profile_id: str,
    source: str,
    used_legacy_fallback: bool = False,
    error: Optional[str] = None,
) -> IdentityPromptBlockResult:
    loader = SoulLoader(project_root)
    prompt_block = loader.get_prompt_block()
    source_hashes = {str(loader.soul_path): loader.compute_hash()} if prompt_block else {}
    included_files = (str(loader.soul_path),) if prompt_block else ()
    return IdentityPromptBlockResult(
        prompt_block=prompt_block,
        mode="legacy",
        source=source,
        profile_id=profile_id,
        token_estimate=estimate_tokens(prompt_block),
        included_files=included_files,
        source_hashes=source_hashes,
        used_legacy_fallback=used_legacy_fallback,
        error=error,
    )


def build_runtime_identity_block(
    project_root: str,
    relay_dir: str,
    agent_config: Mapping[str, Any],
    *,
    user_home: Optional[str] = None,
    excluded_categories: Optional[Iterable[str]] = None,
) -> IdentityPromptBlockResult:
    settings = load_identity_runtime_settings(relay_dir)
    profile_id = resolve_agent_identity_profile_id(agent_config)

    if settings.use_legacy_identity:
        return _build_legacy_identity_block(
            project_root,
            profile_id=profile_id,
            source="use_legacy_identity",
        )

    if not settings.enabled:
        return _build_legacy_identity_block(
            project_root,
            profile_id=profile_id,
            source="identity_disabled",
        )

    try:
        compiled = _COMPILATION_CACHE.get_or_compile(
            project_root=project_root,
            profile_id=profile_id,
            user_home=user_home,
            excluded_categories=excluded_categories,
        )
        return IdentityPromptBlockResult(
            prompt_block=format_compiled_identity_prompt_block(compiled),
            mode="compiled",
            source="identity_enabled",
            profile_id=profile_id,
            token_estimate=compiled.token_estimate,
            included_files=tuple(ref.absolute_path for ref in compiled.included_files),
            source_hashes=dict(compiled.source_hashes),
        )
    except Exception as exc:
        if not settings.use_legacy_soul_fallback:
            raise
        return _build_legacy_identity_block(
            project_root,
            profile_id=profile_id,
            source="compile_error",
            used_legacy_fallback=True,
            error=f"{type(exc).__name__}: {exc}",
        )
