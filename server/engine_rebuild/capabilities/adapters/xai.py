"""xAI adapter -- maps GET /v1/language-models (+ GET /v1/models) to canonical
axes. Fields RE-VERIFIED against docs.x.ai 2026-09-26 (opus55bridge D7,
modelsense), page https://docs.x.ai/developers/rest-api-reference/inference/models.md.
Only what that page documents is mapped; the documented lines are quoted:

- ``context_length`` -> ``context_window``. /v1/models documents
  "`context_length` (integer | null) -- The maximum context length supported
  by the model, in tokens." /v1/language-models does NOT carry it, so the two
  lists are joined by id. /v1/models is best-effort: if it fails, the
  language list still stands and the window comes from the manifest.
- ``capabilities.reasoning_effort`` -> ``effort_tiers``. Both endpoints
  document "`reasoning_effort` (array<string>, required) -- The values the
  model accepts for `reasoning_effort` or `reasoning.effort`."
  ``effort_supported`` is deliberately NOT set: the xAI request path picks the
  effort by model id today, so offering a control from this list would
  promise something the wire ignores (next size up: drive the xAI wire from
  ``effort_tiers``). ``default_reasoning_effort`` has no axis and is omitted.
- ``input_modalities`` containing ``image`` -> ``vision``.
- ``aliases`` -> ``DiscoveredModel.aliases`` ("Alias ID(s) of the model that
  user can use in a request's model field"), so a person who picked an alias
  is not told their model is missing.

NOT mapped: ``search_price`` is documented as "Price of the search in USD
cents per 100 million searches" -- a price present on every language model,
not a statement that the model searches, so search axes come from the
manifest. No output-token limit, tool-calling or thinking field is
documented, so those axes are omitted, never guessed. Models found only in
/v1/models (image generation) are not chat models and are left out.
Bearer auth; httpx follow_redirects stays False.
"""
from __future__ import annotations

from typing import Any

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.capabilities.ingest import validate_numeric

_URL = "https://api.x.ai/v1/language-models"
_MODELS_URL = "https://api.x.ai/v1/models"
_TIMEOUT = 10.0


def _context_lengths(models_raw: dict | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for entry in (models_raw or {}).get("data", []) or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        cw = validate_numeric("context_window", entry.get("context_length"))
        if cw:
            out[entry["id"]] = cw
    return out


def _effort_tiers(entry: dict) -> list[str]:
    caps = entry.get("capabilities")
    tiers = caps.get("reasoning_effort") if isinstance(caps, dict) else None
    if not isinstance(tiers, list):
        return []
    return [t for t in tiers if isinstance(t, str) and t]


def map_models(raw: dict, models_raw: dict | None = None) -> list[DiscoveredModel]:
    windows = _context_lengths(models_raw)
    out: list[DiscoveredModel] = []
    for entry in raw.get("models", []):
        if not isinstance(entry, dict):
            continue  # CQ B4-i finding-1: reject-per-ENTRY, never crash (spec Sec 10)
        model_id = entry.get("id")
        if not model_id:
            continue
        axes: dict[str, Any] = {}
        if "image" in (entry.get("input_modalities", []) or []):
            axes["vision"] = True
        if model_id in windows:
            axes["context_window"] = windows[model_id]
        tiers = _effort_tiers(entry)
        if tiers:
            axes["effort_tiers"] = tiers
        aliases = entry.get("aliases") or []
        out.append(DiscoveredModel(
            model_id=model_id,
            # R11-2 raw passthrough. The page documents no display-name field;
            # "" -> the id echoes.
            display_name=entry.get("display_name", ""),
            axes=axes,
            aliases=tuple(a for a in aliases if isinstance(a, str) and a),
        ))
    return out


def _sibling_url(base_url: str, path: str, default: str) -> str:
    return (base_url.rstrip("/") + path) if base_url else default


async def discover(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        resp = await client.get(_sibling_url(base_url, "/language-models", _URL),
                                headers=headers)
        resp.raise_for_status()
        language = resp.json()
        models_raw = None
        try:
            extra = await client.get(_sibling_url(base_url, "/models", _MODELS_URL),
                                     headers=headers)
            if extra.status_code == 200:
                models_raw = extra.json()
        except (httpx.HTTPError, ValueError):
            models_raw = None   # best-effort: the language list still stands
        return map_models(language, models_raw)
