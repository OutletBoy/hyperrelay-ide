"""vertexroster -- one Gemini model list from both Google key kinds.

A Google key is one of two KINDS, and each kind lists from its OWN catalogue:

    vertex     -> adapters.google.discover_vertex   (aiplatform publisher models)
    ai_studio  -> adapters.google.discover_ai_studio (generativelanguage models)

The kind is DERIVED, never stored: the IDE roster has no ``kind`` field, so a
rostered agent is Vertex-kind when its ``provider`` is ``vertex`` or its model
id has the Vertex routing shape (``publishers/google/models/...`` or
``detect_provider`` says VERTEX), and AI-Studio-kind when its provider is
``google`` / ``google_ai_studio`` or its model is Google-family. That is the
same split ``agent_key_detect._adapter_key_for_record`` routes by; the key
iterators live HERE so vertex_verify's cross-feed reads the same split and it
cannot drift.

``list_for_store`` answers the add-flow's Detect for a Google key: it lists the
pasted key through its own kind, fills the other kind from the roster's keys
(first one that lists wins, as ``vertex_verify._live_candidates`` does), and
``merge_lists`` folds the hits into ONE row per bare model id, each row naming
the keys that serve it in ``served_by: [{kind, fingerprint}]``.

Key hygiene (spec Sec 9.3): a key reaches only an adapter, as its auth header.
It never enters a row, a log line, or an exception message raised here; a row
names its key by ``fingerprint`` only -- byte-identical to
``tools/cc-relay/lib/api_keys.fingerprint`` (a parity test pins it), so the
loop's key store and the IDE agree on which key is which.

TODO(modelcache): the saved model-list store is being built in the modelcache
lane (docs/PLANS/ide-chat-experience/2026-09-26-modelcache-the-model-list-opens-instantly.md,
slice MC-1). When it lands, these merged rows are what it saves under each
serving key's fingerprint. Do NOT add a second saved-list store here.
"""
from __future__ import annotations

import asyncio
import hashlib
from typing import Any, Awaitable, Callable, Iterable

from server.engine_rebuild.model_router import Provider, detect_provider

VERTEX = "vertex"
AI_STUDIO = "ai_studio"

_VERTEX_PREFIX = "publishers/google/models/"
_STUDIO_PREFIX = "models/"

# The detect-key provider string -> this module's kind. Closed set: these are
# the only Google surfaces DETECTION_TABLE (capabilities/detection.py) emits;
# any other provider is not a Gemini roster and gets the safe floor ([]).
_DETECTION_KIND = {
    "vertex": VERTEX,
    "google_ai_studio": AI_STUDIO,
}
_KIND_ADAPTER = {VERTEX: "vertex", AI_STUDIO: "google_ai_studio"}

# How long the OTHER kind's roster keys may take before the pasted key's own
# list is returned without them. Filling the other kind is enrichment; a slow
# or hung sibling key must never hold the Detect button hostage. Sized to the
# Vertex countTokens latency tail (~11s measured, adapters/google.py _TIMEOUT).
_SIBLING_BUDGET_S = 15.0

Adapter = Callable[..., Awaitable[list]]


def fingerprint(key: str) -> str:
    """12-hex sha256 prefix of *key* -- the same algorithm as the relay's
    ``api_keys.fingerprint``. Reveals nothing about the key."""
    return hashlib.sha256((key or "").encode()).hexdigest()[:12]


def bare_id(model_id: Any) -> str:
    """``publishers/google/models/x`` / ``models/x`` / ``x`` -> ``x``."""
    if not isinstance(model_id, str):
        return ""
    mid = model_id.strip()
    if mid.startswith(_VERTEX_PREFIX):
        mid = mid[len(_VERTEX_PREFIX):]
    if mid.startswith(_STUDIO_PREFIX):
        mid = mid[len(_STUDIO_PREFIX):]
    return mid


# --------------------------------------------------------------------------
# kind split over the IDE roster
# --------------------------------------------------------------------------

def is_vertex_record(record: dict) -> bool:
    provider = (record.get("provider") or "").strip().lower()
    model = record.get("model") or ""
    if not isinstance(model, str):
        model = ""
    return (provider == Provider.VERTEX.value
            or model.startswith(_VERTEX_PREFIX)
            or detect_provider(model) is Provider.VERTEX)


def is_ai_studio_record(record: dict) -> bool:
    if is_vertex_record(record):
        return False
    provider = (record.get("provider") or "").strip().lower()
    model = record.get("model") or ""
    if not isinstance(model, str):
        model = ""
    return (provider in ("google", "google_ai_studio")
            or detect_provider(model) is Provider.GOOGLE)


def _iter_keys(agent_manager: Any, keep: Callable[[dict], bool]) -> list[str]:
    """Every DISTINCT raw key on a roster record *keep* accepts, roster order.
    Reads raw keys server-side (redact_keys=False) and includes disabled
    agents; a key never leaves the server. Never raises; [] when none."""
    if agent_manager is None:
        return []
    try:
        agents = agent_manager.list_agents(redact_keys=False, include_disabled=True)
    except Exception:
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for a in agents or []:
        if not isinstance(a, dict):
            continue
        key = a.get("api_key")
        if not isinstance(key, str) or not key or key in seen:
            continue
        if keep(a):
            seen.add(key)
            keys.append(key)
    return keys


def iter_ai_studio_keys(agent_manager: Any) -> list[str]:
    """Every distinct rostered AI-Studio-kind key (R14 cross-feed source).

    Returns ALL candidates, not just the first: a legacy ``provider: "google"``
    record can carry a VERTEX-class key with a bare gemini id (observed on the
    operator roster, 2026-07-12) -- it passes every shape filter but 403s on
    AI Studio. Key class is only provable by the listing call itself, so the
    caller tries each until one lists.
    """
    return _iter_keys(agent_manager, is_ai_studio_record)


def iter_vertex_keys(agent_manager: Any) -> list[str]:
    """Every distinct rostered Vertex-kind key (the inverse filter)."""
    return _iter_keys(agent_manager, is_vertex_record)


# --------------------------------------------------------------------------
# merge
# --------------------------------------------------------------------------

Hits = Iterable[tuple[Iterable[Any], str]]


def merge_lists(*, vertex_hits: Hits, studio_hits: Hits) -> list[dict]:
    """Fold each kind's listings into one row per BARE model id.

    Each hit is ``(models, api_key)``. Order: Vertex rows first, then AI Studio
    rows new to the list, each in its catalogue order. A row keeps the first
    non-empty display name and the first value of each capability axis, and
    ``served_by`` gains one ``{kind, fingerprint}`` per distinct serving key.
    Returns ``[{model_id, display_name, axes, served_by}]``; no secret.
    """
    rows: dict[str, dict] = {}
    for kind, hits in ((VERTEX, vertex_hits), (AI_STUDIO, studio_hits)):
        for models, key in hits or []:
            stamp = {"kind": kind, "fingerprint": fingerprint(key)}
            for m in models or []:
                mid = bare_id(getattr(m, "model_id", None))
                if not mid:
                    continue
                name = getattr(m, "display_name", "") or ""
                axes = getattr(m, "axes", None) or {}
                row = rows.get(mid)
                if row is None:
                    rows[mid] = {"model_id": mid, "display_name": name,
                                 "axes": dict(axes), "served_by": [stamp]}
                    continue
                if not row["display_name"] and name:
                    row["display_name"] = name
                for axis, value in axes.items():
                    row["axes"].setdefault(axis, value)
                if stamp not in row["served_by"]:
                    row["served_by"].append(stamp)
    return list(rows.values())


# --------------------------------------------------------------------------
# list for the add-flow's Detect
# --------------------------------------------------------------------------

async def _try_list(adapter: Adapter | None, key: str) -> list:
    """One listing call; any failure is [] (the caller decides fatality)."""
    if adapter is None:
        return []
    try:
        return list(await adapter(key) or [])
    except Exception:
        return []


async def _first_that_lists(adapter: Adapter | None,
                            keys: list[str]) -> list[tuple[list, str]]:
    for key in keys:
        models = await _try_list(adapter, key)
        if models:
            return [(models, key)]
    return []


async def _bounded(coro: Awaitable[list]) -> list:
    try:
        return await asyncio.wait_for(coro, _SIBLING_BUDGET_S)
    except Exception:  # timeout or anything else: enrichment only, non-fatal
        return []


async def list_for_store(api_key: str, detection_provider: str | None,
                         agent_manager: Any,
                         adapters: dict[str, Adapter], *,
                         vertex_list: Adapter | None = None,
                         ) -> tuple[list[dict], bool]:
    """``(rows, manual_entry)`` for a detected Google key.

    - Vertex key: its own Vertex list, plus the SAME key on AI Studio (a
      dual-valid key keeps its generativelanguage list). Saved AI Studio keys
      fill in ONLY when the Vertex key itself listed and cannot reach AI
      Studio. A Vertex key that lists nothing returns ``([], True)`` even when
      a saved AI Studio key could list: the add-flow then shows the
      countTokens-VERIFIED grid, which proves each model against THIS key
      (and already cross-feeds the AI Studio names) -- an unverified AI Studio
      list must never replace it. Every failure here is non-fatal.
    - AI Studio key: its own list (a failure RAISES at once, the route's
      existing diagnostic, and cancels the saved-Vertex-key walk), plus the
      first saved Vertex key that lists, bounded by the sibling budget. No
      Vertex key in the store -> no Vertex call.
    - Any other provider: the safe floor ``([], True)``.

    ``vertex_list`` is the Vertex LISTING callable (the route passes the
    list-only ``google.list_vertex_catalog``); None falls back to
    ``adapters["vertex"]``. ``manual_entry`` is True only when the merge is
    empty.
    """
    kind = _DETECTION_KIND.get((detection_provider or "").strip().lower())
    if kind is None:
        return [], True
    adapters = adapters or {}
    vertex_adapter = vertex_list or adapters.get(_KIND_ADAPTER[VERTEX])
    studio_adapter = adapters.get(_KIND_ADAPTER[AI_STUDIO])
    vertex_hits: list[tuple[list, str]] = []
    studio_hits: list[tuple[list, str]] = []

    if kind == VERTEX:
        own, same_key_studio = await asyncio.gather(
            _try_list(vertex_adapter, api_key),
            _try_list(studio_adapter, api_key),
        )
        if own:
            vertex_hits.append((own, api_key))
        if same_key_studio:
            studio_hits.append((same_key_studio, api_key))
        elif own:
            siblings = [k for k in iter_ai_studio_keys(agent_manager) if k != api_key]
            if siblings:
                studio_hits += await _bounded(_first_that_lists(studio_adapter, siblings))
    else:
        siblings = [k for k in iter_vertex_keys(agent_manager) if k != api_key]

        async def _own() -> list:
            if studio_adapter is None:
                return []
            return list(await studio_adapter(api_key) or [])

        async def _sibling() -> list:
            if not siblings:
                return []
            return await _bounded(_first_that_lists(vertex_adapter, siblings))

        # Both run at once, but the pasted key's OWN listing decides first: if
        # it fails, the saved Vertex key's walk is cancelled and today's
        # diagnostic reports at once (F3) -- never after the sibling budget.
        sibling_task = asyncio.ensure_future(_sibling())
        try:
            own = await _own()
        except BaseException:
            sibling_task.cancel()
            await asyncio.gather(sibling_task, return_exceptions=True)
            raise  # the pasted key's own listing failed: today's diagnostic
        if own:
            studio_hits.append((own, api_key))
        sibling = (await asyncio.gather(sibling_task, return_exceptions=True))[0]
        if isinstance(sibling, list):
            vertex_hits += sibling

    rows = merge_lists(vertex_hits=vertex_hits, studio_hits=studio_hits)
    return rows, (not rows)
