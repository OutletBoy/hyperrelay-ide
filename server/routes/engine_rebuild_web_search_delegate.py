"""engine_rebuild_web_search_delegate.py -- Settings endpoints for the
delegated-web-search control.

GET  /api/engine-rebuild/web-search-delegates -> {delegates:[{agent_id,
     display_name}], current: "<agent_id or ''>"}  (web-capable + supported-
     delegate-provider agents only)
POST /api/engine-rebuild/web-search-delegate    -> {agent_id} persisted to
     config.json web_search.delegate_agent_id ('' = off).

The honest-gate (web-capable AND a supported delegate provider) is
enforced SERVER-side (ADR-026): the UI never decides capability.
"""
from __future__ import annotations

import json
import os
from typing import Any

from server.routes.shared_state import state
from server.routes.handler_utils import (
    read_json_body, send_json_error, send_json_response, send_save_error,
)
from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.model_router import detect_provider
from server.engine_rebuild.web_search_delegate import (
    load_delegate_agent_id, delegate_provider_supported,
)


def list_web_capable_delegates(agent_manager: Any) -> list[dict[str, str]]:
    """Return [{agent_id, display_name}] for every web-capable, supported-
    delegate-provider roster agent (Anthropic/Gemini/xAI/OpenAI). Reuses the sealed A2 gates."""
    out: list[dict[str, str]] = []
    for record in agent_manager.list_agents():
        if not isinstance(record, dict):
            continue
        model = (record.get("model") or "").strip()
        if not model or not model_supports_web_search(model, record):
            continue
        # Honest-gate: only offer delegates whose provider is IMPLEMENTED
        # (Anthropic/Gemini/xAI/OpenAI, per _DELEGATE_PROVIDERS). DeepSeek is
        # web-incapable -> already filtered by model_supports_web_search above.
        if not delegate_provider_supported(detect_provider(model)):
            continue
        aid = (record.get("id") or record.get("agent_id") or "").strip()
        if not aid:
            continue
        display = (record.get("name") or record.get("display_name") or aid).strip()
        out.append({"agent_id": aid, "display_name": display})
    return out


def save_delegate_agent_id(relay_dir: str, agent_id: str) -> None:
    """Atomic-merge web_search.delegate_agent_id into config.json (mirrors
    settings._post_config_soft_limit)."""
    cfg_path = os.path.join(relay_dir or "./relay", "config.json")
    cfg: dict[str, Any] = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    cfg.setdefault("web_search", {})
    cfg["web_search"]["delegate_agent_id"] = (agent_id or "").strip()
    from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
    write_json_trusted(cfg_path, cfg, indent=2)  # pathfloors item 13


def handle_get(handler, path, query):
    if path == "/api/engine-rebuild/web-search-delegates":
        try:
            am = state.get_agent_manager(state.relay_dir)
            send_json_response(handler, {
                "delegates": list_web_capable_delegates(am),
                "current": load_delegate_agent_id(state.relay_dir),
            })
        except Exception as exc:
            send_json_error(handler, str(exc))
        return True
    return False


def handle_post(handler, path):
    if path == "/api/engine-rebuild/web-search-delegate":
        try:
            data = read_json_body(handler)
            if data is None:
                return True
            save_delegate_agent_id(state.relay_dir, (data.get("agent_id") or ""))
            send_json_response(handler, {"status": "saved"})
        except Exception as exc:
            send_save_error(handler, exc)
        return True
    return False
