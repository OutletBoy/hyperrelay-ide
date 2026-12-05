"""
Overtime V2 — Lead Provisioning
=================================
Checks the agent roster for an agent tagged role=overtime_lead.
Auto-creates one if absent, using the first non-Lead agent's model
or a safe default.

Public API::

    get_or_provision_lead(relay_dir, override_model) -> dict
    LEAD_ROLE_TAG = "overtime_lead"
    LEAD_DEFAULT_SLUG = "overtime-lead"

Created: Phase A — 2026-03-28
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

LEAD_ROLE_TAG     = "overtime_lead"
LEAD_DEFAULT_NAME = "Lead"
LEAD_DEFAULT_SLUG = "overtime-lead"


def get_or_provision_lead(
    relay_dir: str,
    override_model: Optional[str] = None,
) -> dict:
    """Find the Lead agent in the roster, or create it if absent.

    Search order:
        1. Agent with parameters.role == "overtime_lead" in roster.json
        2. Agent with slug == "overtime-lead" (migration fallback)
        3. Auto-create with default model

    Args:
        relay_dir:      Path to relay/ directory (roster.json lives here)
        override_model: If set, overrides the model on the found/created agent
                        and saves it back. Used when user selects a model in Brief.

    Returns:
        Agent config dict with keys: id, name, slug, model, provider, parameters
    """
    roster_path = Path(relay_dir) / "roster.json"

    agents: list = []
    if roster_path.exists():
        try:
            with open(roster_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            agents = data if isinstance(data, list) else data.get("agents", [])
        except Exception as e:
            logger.warning("[Provisioning] Failed to read roster: %s", e)

    # Search for existing Lead by role tag first, then by slug
    lead = None
    for agent in agents:
        if agent.get("parameters", {}).get("role") == LEAD_ROLE_TAG:
            lead = agent
            break
    if not lead:
        for agent in agents:
            if agent.get("slug") == LEAD_DEFAULT_SLUG:
                lead = agent
                break

    if lead:
        if override_model and lead.get("model") != override_model:
            lead["model"] = override_model
            lead["provider"] = _infer_provider(override_model)
            _save_roster(roster_path, agents)
            logger.info("[Provisioning] Updated Lead model -> %s", override_model)
        return lead

    # No Lead found — auto-provision
    default_model = _get_default_model(agents)
    model = override_model or default_model

    new_lead = {
        "id": f"agent_{uuid.uuid4().hex[:10]}",
        "name": LEAD_DEFAULT_NAME,
        "slug": LEAD_DEFAULT_SLUG,
        "model": model,
        "provider": _infer_provider(model),
        "parameters": {
            "role": LEAD_ROLE_TAG,
            "auto_provisioned": True,
        },
    }

    agents.append(new_lead)
    _save_roster(roster_path, agents)
    logger.info(
        "[Provisioning] Auto-provisioned Lead agent: id=%s model=%s",
        new_lead["id"], model,
    )
    return new_lead


# ════════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════════


def _get_default_model(agents: list) -> str:
    """Return the model of the first non-Lead agent, or a safe default."""
    for agent in agents:
        if agent.get("parameters", {}).get("role") != LEAD_ROLE_TAG:
            model = agent.get("model", "")
            if model:
                return model
    return "claude-sonnet-4-6"


def _infer_provider(model: str) -> str:
    """Map a model string to its provider name."""
    m = model.lower()
    if m.startswith("claude") or m in ("opus", "sonnet", "haiku", "default"):
        return "anthropic"
    if m.startswith("gpt") or m.startswith("o1") or m.startswith("o3"):
        return "openai"
    if m.startswith("gemini"):
        return "gemini"
    if m.startswith("grok"):
        return "xai"
    return "anthropic"


def _save_roster(roster_path: Path, agents: list) -> None:
    """Atomically write the roster list back to disk."""
    try:
        tmp = roster_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(agents, f, indent=2, ensure_ascii=False)
        tmp.replace(roster_path)
    except Exception as e:
        logger.error("[Provisioning] Failed to save roster: %s", e)
