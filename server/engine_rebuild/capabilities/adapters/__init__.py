"""Adapter registry (spec Sec 7). Each adapter exposes a pure
``map_models(raw) -> list[DiscoveredModel]`` (fixture-testable, no network) and
an ``async discover(api_key, base_url="") -> list[DiscoveredModel]`` that
fetches + maps. Numerics MUST pass ``ingest.validate_numeric`` (reject-per-
field, range-plausibility only -- NEVER family-plausibility caps). Cloud
adapters live here; local (ollama/lmstudio/openai_compat) land in B6 behind
Epic A Slice G on the SAME contract.

R11-2 (binding boundary): ``display_name`` is a RAW passthrough here -- the
B4-ii cache writer is the SINGLE sanitization point. Do NOT sanitize/cap in
these adapters.

``DiscoveredModel`` is defined BEFORE the submodule imports below so the
adapters can ``from ...adapters import DiscoveredModel`` without a circular
import (the class exists on this partially-initialized module by the time each
submodule loads). The plan's ``_types.py`` valve is therefore NOT needed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable


@dataclass(frozen=True)
class DiscoveredModel:
    model_id: str
    display_name: str = ""
    axes: dict[str, Any] = field(default_factory=dict)
    # Other ids the vendor documents for the SAME model (xAI ``aliases``), so a
    # person who picked an alias is never told their model is missing.
    aliases: tuple[str, ...] = ()


# Import order matters: DiscoveredModel above must exist before these load.
from server.engine_rebuild.capabilities.adapters import (  # noqa: E402
    anthropic, bare, google, local, xai,
)

ADAPTERS: dict[str, Callable[..., Awaitable[list]]] = {
    "anthropic": anthropic.discover,
    "google_ai_studio": google.discover_ai_studio,
    "vertex": google.discover_vertex,
    "xai": xai.discover,
    "openai": bare.discover_openai,
    "deepseek": bare.discover_deepseek,
    # B6-a2 local runtimes -- live enumeration against the agent's base_url; the
    # adapters RAISE on unreachable so refresh yields honest no-absence.
    "ollama": local.discover_ollama,
    "lmstudio": local.discover_openai_compat,
    "openai_compat": local.discover_openai_compat,
}
