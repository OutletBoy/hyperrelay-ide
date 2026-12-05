"""Anthropic adapter -- maps the GET /v1/models capability tree to canonical
axes. Endpoint + shape RE-VERIFIED against current official docs 2026-07-11
(plan addendum R8): ``anthropic-version: 2023-06-01`` header CONFIRMED verbatim
in the docs' curl example; ``capabilities`` tree (effort matrix, thinking types
adaptive/enabled, image_input, pdf_input, structured_outputs) + top-level
``max_input_tokens`` / ``max_tokens`` / ``display_name`` / ``type`` +
pagination ``has_more`` / ``last_id`` (query cursor ``after_id``) all CONFIRMED.

R3 (binding): this adapter NEVER emits any search axis -- Anthropic's tree does
not report web search; search rides the L3 family entry (spec Sec 6 honest
degradation). A stray search axis here would pass handler_gate and misroute.
Key hygiene (spec Sec 9.3): the key transits only as the x-api-key header;
never logged/echoed. httpx follow_redirects stays at its default False.
"""
from __future__ import annotations

from typing import Any

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.capabilities.ingest import validate_numeric

_URL = "https://api.anthropic.com/v1/models"
_ANTHROPIC_VERSION = "2023-06-01"
_TIMEOUT = 10.0


def _supported(node: Any) -> bool:
    return bool(isinstance(node, dict) and node.get("supported"))


def _stated(node: Any) -> bool:
    """The answer carries this capability's ``supported`` flag at all."""
    return isinstance(node, dict) and isinstance(node.get("supported"), bool)


def map_models(raw: dict) -> list[DiscoveredModel]:
    out: list[DiscoveredModel] = []
    for entry in raw.get("data", []):
        if not isinstance(entry, dict):
            continue  # CQ B4-i finding-1: reject-per-ENTRY, never crash (spec Sec 10)
        if entry.get("type") != "model" or not entry.get("id"):
            continue
        caps = entry.get("capabilities", {}) or {}
        axes: dict[str, Any] = {}
        cw = validate_numeric("context_window", entry.get("max_input_tokens"))
        if cw:
            axes["context_window"] = cw
        mo = validate_numeric("max_output_tokens", entry.get("max_tokens"))
        if mo:
            axes["max_output_tokens"] = mo
        # modelsense: a DOCUMENTED "supported": false is the vendor saying no,
        # and it is recorded as False so an inherited family "yes" can never
        # outrank it (live merges before the manifest). A node the answer
        # leaves out stays absent -- never a guessed False.
        thinking = caps.get("thinking", {})
        if _stated(thinking):
            axes["thinking_supported"] = _supported(thinking)
            types = thinking.get("types", {}) or {}
            axes["thinking_adaptive"] = (axes["thinking_supported"]
                                         and _supported(types.get("adaptive")))
        effort = caps.get("effort", {}) or {}
        tiers = [t for t in ("low", "medium", "high", "xhigh", "max")
                 if _supported(effort.get(t))]
        if tiers:
            axes["effort_supported"] = True
            axes["effort_tiers"] = tiers
        elif _stated(effort):
            axes["effort_supported"] = False
        for node, axis in (("image_input", "vision"), ("pdf_input", "pdf_input"),
                           ("structured_outputs", "structured_outputs")):
            if _stated(caps.get(node)):
                axes[axis] = _supported(caps.get(node))
        out.append(DiscoveredModel(
            model_id=entry["id"],
            display_name=entry.get("display_name", ""),   # R11-2 raw passthrough
            axes=axes,
        ))
    return out


async def discover(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    url = (base_url.rstrip("/") + "/models") if base_url else _URL
    headers = {"x-api-key": api_key, "anthropic-version": _ANTHROPIC_VERSION}
    models: list[DiscoveredModel] = []
    params: dict[str, str] = {}
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        while True:
            resp = await client.get(url, headers=headers, params=params)
            resp.raise_for_status()
            raw = resp.json()
            models.extend(map_models(raw))
            if not raw.get("has_more"):
                break
            params = {"after_id": raw.get("last_id", "")}
    return models
