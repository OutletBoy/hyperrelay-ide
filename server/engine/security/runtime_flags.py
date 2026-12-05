from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict


@dataclass(frozen=True)
class SecurityRuntimeFlags:
    auto_mode_scanner_enabled: bool = False
    prompt_firewall_enabled: bool = False
    remote_profile_packs_enabled: bool = False


def load_security_runtime_flags(relay_dir: str) -> SecurityRuntimeFlags:
    config = _load_relay_config(relay_dir)
    security_cfg = config.get("security") if isinstance(config.get("security"), dict) else {}
    feature_flags = config.get("feature_flags") if isinstance(config.get("feature_flags"), dict) else {}
    return SecurityRuntimeFlags(
        auto_mode_scanner_enabled=_resolve_flag(security_cfg, feature_flags, "auto_mode_scanner_enabled", default=False),
        prompt_firewall_enabled=_resolve_flag(security_cfg, feature_flags, "prompt_firewall_enabled", default=False),
        remote_profile_packs_enabled=_resolve_flag(security_cfg, feature_flags, "remote_profile_packs_enabled", default=False),
    )


def _load_relay_config(relay_dir: str) -> Dict[str, Any]:
    config_path = Path(relay_dir).resolve() / "config.json"
    if not config_path.exists():
        return {}
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _resolve_flag(
    security_cfg: Dict[str, Any],
    feature_flags: Dict[str, Any],
    name: str,
    *,
    default: bool,
) -> bool:
    if name in security_cfg:
        return bool(security_cfg.get(name))
    dotted_name = f"security.{name}"
    if dotted_name in feature_flags:
        return bool(feature_flags.get(dotted_name))
    if name in feature_flags:
        return bool(feature_flags.get(name))
    return bool(default)
