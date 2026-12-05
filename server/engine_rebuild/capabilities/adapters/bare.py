"""OpenAI + DeepSeek adapters -- existence-only. Both endpoints (OpenAI
GET /v1/models, DeepSeek GET /models) return bare ``{data: [{id, owned_by}]}``
with NO capability metadata (spec Sec 3, re-verified 2026-07-11). So ids pass
through verbatim and ``axes`` is EMPTY for every model -- capabilities for
these bare-names providers resolve from the L3 manifest, never guessed from the
id (spec Sec 6/7). Bearer auth; httpx follow_redirects stays at default False.
"""
from __future__ import annotations

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.utils.endpoint_url import join_endpoint

_OPENAI_URL = "https://api.openai.com/v1/models"
_DEEPSEEK_URL = "https://api.deepseek.com/models"
_TIMEOUT = 10.0


def map_models(raw: dict) -> list[DiscoveredModel]:
    out: list[DiscoveredModel] = []
    for entry in raw.get("data", []):
        if not isinstance(entry, dict):
            continue  # CQ B4-i finding-1: reject-per-ENTRY, never crash (spec Sec 10)
        model_id = entry.get("id")
        if not model_id:
            continue
        out.append(DiscoveredModel(model_id=model_id))   # display_name="", axes={}
    return out


async def _discover(url: str, api_key: str, base_url: str,
                    suffix: str) -> list[DiscoveredModel]:
    # join_endpoint keeps a base's query (Azure's ?api-version) after the path.
    target = join_endpoint(base_url.rstrip("/"), suffix) if base_url else url
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        resp = await client.get(target, headers=headers)
        resp.raise_for_status()
        return map_models(resp.json())


async def discover_openai(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    return await _discover(_OPENAI_URL, api_key, base_url, "/models")


async def discover_deepseek(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    return await _discover(_DEEPSEEK_URL, api_key, base_url, "/models")
