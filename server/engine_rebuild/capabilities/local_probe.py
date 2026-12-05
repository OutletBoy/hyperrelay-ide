"""local_probe.py -- local-runtime classification probe SERVICE (Epic B B6-a2).

The network I/O, concurrency, and shape-mapping behind the
local-runtimes detect route (path literal lives ONLY in the route module -- the caller tripwire depends on that). Extracted from the route
module per sec-9 route/service layering (a2 CQ finding: routes validate + shape
output; heavy logic lives here, mirroring detection.py behind agent_key_detect).

THE SAFETY ARGUMENT lives with the ENTRY POINT: see
``server/routes/local_runtime_detect.py``'s module docstring for the BINDING
operator-input invariant + the ADR-049 escalation rule. This service must only
ever be reached with operator-supplied base_urls through that route (or tests);
the source tripwire in test_b6_a2_probe_adapters.py pins the callers.

PROBE GUARDRAILS (all in code + tripwired): GET-only; redirects NOT followed;
short per-request timeouts (fast concurrent default sweep, longer explicit URL);
a fixed two-suffix allowlist. Response bodies are shape-classified and mined for
model-id/display strings only -- never echoed; display names pass through the ONE
sanitizer (cache_writer.sanitize_display_name).
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.cache_writer import sanitize_display_name


# Default runtime ports probed on the zero-typing happy path.
_OLLAMA_DEFAULT_BASE = "http://localhost:11434"
_LMSTUDIO_DEFAULT_BASE = "http://localhost:1234"
_DEFAULT_PROBE_BASES = (_OLLAMA_DEFAULT_BASE, _LMSTUDIO_DEFAULT_BASE)

# Short bounded timeouts: fast for the concurrent default sweep, longer for a
# single explicit operator-supplied URL.
_DEFAULT_PROBE_TIMEOUT = 1.0
_EXPLICIT_PROBE_TIMEOUT = 3.0

# The ONLY two paths this probe ever composes. No other suffix is reachable.
_TAGS_SUFFIX = "/api/tags"
_MODELS_SUFFIX = "/v1/models"
_ALLOWED_SUFFIXES = (_TAGS_SUFFIX, _MODELS_SUFFIX)


def _map_ollama_models(payload: dict) -> list[dict[str, str]]:
    """Ollama /api/tags -> [{model_id, display_name}]. model_id RAW (the colon-
    bearing tag is a routing id); display_name through the ONE sanitizer."""
    out: list[dict[str, str]] = []
    for entry in payload.get("models", []) or []:
        if not isinstance(entry, dict):
            continue
        name = (entry.get("name") or entry.get("model") or "").strip()
        if not name:
            continue
        out.append({"model_id": name, "display_name": sanitize_display_name(name)})
    return out


def _map_v1_models(payload: dict) -> list[dict[str, str]]:
    """OpenAI-compatible /v1/models -> [{model_id, display_name}] from data[].id."""
    out: list[dict[str, str]] = []
    for entry in payload.get("data", []) or []:
        if not isinstance(entry, dict):
            continue
        mid = (entry.get("id") or "").strip()
        if not mid:
            continue
        out.append({"model_id": mid, "display_name": sanitize_display_name(mid)})
    return out


async def _probe_one(base_url: str, timeout: float) -> dict[str, Any] | None:
    """Classify a single base_url by response shape, or None if unreachable/unknown.

    Tries /api/tags first (Ollama also exposes /v1/models, so /api/tags is the
    discriminator), then /v1/models. Any transport error, timeout, non-2xx, or
    unrecognized shape yields None -- the body is never echoed."""
    base = base_url.rstrip("/")
    try:
        async with httpx.AsyncClient(verify=shared_tls(), follow_redirects=False, timeout=timeout) as client:
            # 1) Ollama shape: /api/tags with a "models" list.
            try:
                resp = await client.get(base + _TAGS_SUFFIX)
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, dict) and isinstance(payload.get("models"), list):
                        return {"provider": "ollama", "base_url": base_url,
                                "models": _map_ollama_models(payload)}
            except Exception:
                pass  # fall through to the /v1/models probe; body never echoed
            # 2) OpenAI-compatible shape: /v1/models with a "data" list.
            resp = await client.get(base + _MODELS_SUFFIX)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                    provider = ("lmstudio" if base == _LMSTUDIO_DEFAULT_BASE
                                else "openai_compat")
                    return {"provider": provider, "base_url": base_url,
                            "models": _map_v1_models(payload)}
    except Exception:
        return None  # unreachable / timeout / bad shape -- silently absent
    return None


async def _detect_runtimes(base_url: str | None) -> list[dict[str, Any]]:
    """No base_url -> probe both default ports concurrently (fast timeout). A
    base_url -> probe that single endpoint (longer timeout). Unreachable
    candidates are dropped."""
    if base_url:
        found = [await _probe_one(base_url, _EXPLICIT_PROBE_TIMEOUT)]
    else:
        found = await asyncio.gather(
            *(_probe_one(b, _DEFAULT_PROBE_TIMEOUT) for b in _DEFAULT_PROBE_BASES)
        )
    return [rt for rt in found if rt is not None]


# Public alias -- the route (and any future sanctioned caller) uses this name.
detect_runtimes = _detect_runtimes
