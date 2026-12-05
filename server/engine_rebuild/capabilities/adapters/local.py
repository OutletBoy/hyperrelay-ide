"""Local-runtime discovery adapters (Epic B B6-a2).

Live enumeration for the three local provider classes against the AGENT'S stored
base_url -- Ollama via ``GET /api/tags``, LM Studio + the generic openai_compat
class via ``GET /v1/models``. Each returns ``list[DiscoveredModel]`` on the shared
adapter contract (``discover(api_key, base_url="")``); the B5 UI (switchers,
provenance groups, Sec-15 badge) inherits these identically to cloud providers.

THE HONEST-ABSENCE CONTRACT (spec Sec 7, load-bearing): these adapters RAISE on an
unreachable runtime (connection refused / timeout) rather than returning ``[]``.
The refresh path (``agent_key_detect._refresh_agent``) catches that raise and
returns ``absent_model_ids == []`` -- the SAME no-absence-claim branch a
Vertex-empty refresh uses. Runtime-off is UNREACHABLE, not retired; a naive
rostered-minus-empty would flag every model the moment the user closes Ollama.

Axes are CONSERVATIVE (spec Sec 7): ``native_search`` is left to the floor
(authoritative False -- a local id matches no manifest entry). B6-b: the OLLAMA
class now populates ``tool_calling`` + ``thinking_supported`` PER MODEL from a
``/api/show`` capabilities read (never fabricated -- a real signal or the floor);
``lmstudio``/``openai_compat`` have no ``/api/show`` and keep the conservative
floor. ``display_name`` is a RAW passthrough (R11-2: the B4-ii cache writer is
the SINGLE sanitization point).
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.adapters import DiscoveredModel

# A bounded timeout: local endpoints answer fast, and a hung runtime must surface
# as unreachable (-> the honest no-absence branch) rather than block the refresh.
_TIMEOUT = 5.0


def map_ollama(raw: dict) -> list[DiscoveredModel]:
    """Ollama /api/tags -> DiscoveredModel list (pure; fixture-testable)."""
    out: list[DiscoveredModel] = []
    for entry in raw.get("models", []) or []:
        if not isinstance(entry, dict):
            continue
        name = (entry.get("name") or entry.get("model") or "").strip()
        if not name:
            continue
        out.append(DiscoveredModel(model_id=name, display_name=name))
    return out


def map_v1_models(raw: dict) -> list[DiscoveredModel]:
    """OpenAI-compatible /v1/models -> DiscoveredModel list from data[].id."""
    out: list[DiscoveredModel] = []
    for entry in raw.get("data", []) or []:
        if not isinstance(entry, dict):
            continue
        mid = (entry.get("id") or "").strip()
        if not mid:
            continue
        out.append(DiscoveredModel(model_id=mid, display_name=mid))
    return out


async def _ollama_show_axes(client: httpx.AsyncClient, root: str, model_id: str) -> dict:
    """Read one model's capabilities via /api/show -> {tool_calling,
    thinking_supported} axes (B6-b; probe 2026-07-14 confirmed the surface).

    NEVER RAISES: an unreachable, non-2xx, or unparseable /api/show yields {} so the
    conservative floor stands -- tool_calling is NEVER a false positive on a model
    whose capabilities could not be read. POST per Ollama's documented /api/show
    contract (the probe's curl `-d` issues a POST)."""
    try:
        resp = await client.post(root + "/api/show", json={"model": model_id})
        resp.raise_for_status()
        payload = resp.json()
    except Exception:
        return {}
    caps = payload.get("capabilities") if isinstance(payload, dict) else None
    if not isinstance(caps, list):
        return {}
    return {
        "tool_calling": "tools" in caps,
        "thinking_supported": "thinking" in caps,
    }


async def discover_ollama(api_key: str = "", base_url: str = "") -> list[DiscoveredModel]:
    """Enumerate an Ollama runtime via /api/tags, then enrich each model with its
    per-model tool/thinking axes from /api/show (B6-b). Keyless (no auth header).

    RAISES on an unreachable runtime AT THE /api/tags enumeration -- the refresh path
    turns that into the honest no-absence result (never rostered-minus-empty). The
    per-model /api/show enrichment is best-effort and NEVER raises (see
    _ollama_show_axes): a downed /api/show floors that model, it does not fail the
    whole enumeration."""
    root = base_url.rstrip("/")
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(root + "/api/tags")
        resp.raise_for_status()
        models = map_ollama(resp.json())
        if not models:
            return models
        # Shared-client per-model fan-out (mirrors local_probe's shared-client,
        # never-raise pattern). Each _ollama_show_axes swallows its own failure.
        # N = the user's own local model roster (typically single digits), hit
        # against the user's own local runtime on an explicit user-initiated
        # refresh -- a trusted-small-N boundary, so the fan-out is intentionally
        # uncapped (a semaphore would add machinery for no real blast radius).
        axes_list = await asyncio.gather(
            *(_ollama_show_axes(client, root, m.model_id) for m in models)
        )
        return [
            replace(m, axes={**m.axes, **axes}) if axes else m
            for m, axes in zip(models, axes_list)
        ]


async def discover_openai_compat(api_key: str = "", base_url: str = "") -> list[DiscoveredModel]:
    """Enumerate an LM Studio / openai_compat runtime via /v1/models. Keyless.
    RAISES on an unreachable runtime (see discover_ollama)."""
    url = base_url.rstrip("/") + "/v1/models"
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return map_v1_models(resp.json())
