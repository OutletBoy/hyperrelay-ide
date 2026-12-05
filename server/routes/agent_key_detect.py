"""agent_key_detect.py -- the add-flow backend routes (Epic B Slice B4-ii).

Two POST handlers, both thin (validate -> call the capability services ->
serialize). Network I/O lives entirely in the detection / adapter layer; the
sync HTTP handler bridges the async services via ``asyncio.run`` exactly as
``agent_probe.handle_probe_key_post`` does.

    POST /api/agents/detect-key            {api_key}
        Detect the provider from the key (prefix + zero-cost endpoint
        validation), list that provider's live models, write the L2 capability
        cache (write-on-success), and return the SANITIZED model list plus a
        manual_entry flag. Google keys (vertexroster): each key KIND lists from
        its own catalogue and the store's other kind fills in
        (capabilities/gemini_roster.py) -- one row per bare model id, each
        naming its serving keys in ``served_by: [{kind, fingerprint}]``. A
        dual-valid key still ROUTES as ``vertex``; manual_entry is True only
        when nothing lists (then the add-flow's countTokens verify takes over).

    POST /api/agents/refresh-capabilities  {agent_id}
        Re-discover a rostered agent's provider models, rewrite the cache, and
        return the Sec-15 absence SIGNAL: rostered model ids on the same
        provider-surface that are missing from the fresh discovery, PLUS the
        freshly discovered ``models: [{model_id, display_name}]`` list (B5-iii-a
        additive -- the in-chat model dropdown's population source; same
        sanitizer + shape as detect-key). SIGNAL ONLY
        -- the cache is NEVER pruned and no agent record is EVER modified
        (Sec-15 rule 1: warn-don't-swap). A Vertex refresh that returns []
        yields no absence signal (an un-enumerable catalog is not death
        evidence -- Sec-15 rule 2).

Key hygiene (spec Sec 9.3): the API key transits ONLY as an auth header inside
the detection/adapter layer, to the provider's own fixed endpoint. It NEVER
appears in any response body, log line, or diagnostic string emitted here.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from server.routes.shared_state import state
from server.routes.handler_utils import (
    send_json_response, send_json_error, read_json_body,
)
from server.engine_rebuild.capabilities.detection import (
    detect_provider_for_key, detector_provider,
)
from server.engine_rebuild.capabilities.adapters import ADAPTERS, DiscoveredModel
from server.engine_rebuild.capabilities.adapters import google as google_adapter
from server.engine_rebuild.capabilities.cache_writer import (
    write_models, sanitize_display_name,
)
from server.engine_rebuild.capabilities.errors import classify_provider_error
from server.engine_rebuild.capabilities import gemini_roster
from server.engine_rebuild.model_router import Provider, detect_provider


# Map a rostered agent's family provider string to an ADAPTERS registry key:
# the one provider normaliser (detection.detector_provider, keypool-a1 fold 9)
# turns the store's "google" into "google_ai_studio"; every other cloud id is
# its own adapter key. B6-a2 local classes: a local agent's refresh resolves to
# its adapter, which RAISES on unreachable -> _refresh_agent's except branch
# yields honest no-absence (no local special-case in the route).
_PROVIDER_TO_ADAPTER = {
    name: name for name in (
        "anthropic", "google_ai_studio", "vertex", "openai", "deepseek", "xai",
        "ollama", "lmstudio", "openai_compat",
    )
}
_VERTEX_MODEL_PREFIX = "publishers/google/models/"


def _adapter_key_for_record(record: dict[str, Any]) -> str:
    """Resolve which ADAPTERS surface a rostered agent refreshes through.

    Vertex is identified by the ROUTING shape (a vertex agent stores provider
    "google" with a ``publishers/google/models/`` model id), not the family
    provider field -- so a vertex agent refreshes through the vertex adapter and
    an AI-Studio google agent through google_ai_studio.
    """
    model = (record.get("model") or "")
    provider = (record.get("provider") or "").strip().lower()
    if (provider == "vertex"
            or model.startswith(_VERTEX_MODEL_PREFIX)
            or detect_provider(model) is Provider.VERTEX):
        return "vertex"
    return _PROVIDER_TO_ADAPTER.get(detector_provider(provider), "")


# --------------------------------------------------------------------------
# detect-key
# --------------------------------------------------------------------------

# The detect-key providers whose listing is the merged Gemini roster. Closed
# set: the two Google surfaces DETECTION_TABLE emits (capabilities/detection.py).
_GEMINI_ROSTER_PROVIDERS = ("vertex", "google_ai_studio")
# Refresh: the ADAPTERS surface -> the served_by kind (same two surfaces).
_SERVED_BY_KIND = {"vertex": gemini_roster.VERTEX,
                   "google_ai_studio": gemini_roster.AI_STUDIO}


def _vertex_detect_lister():
    """Detect's Vertex lister: the LIST-ONLY ``google.list_vertex_catalog``
    while the registry holds the production ``discover_vertex`` (detection has
    just validated the key; the refresh adapter's countTokens re-validation
    would only add a round trip). A replaced registry entry (a test stand-in,
    a future override) is respected: None -> ``ADAPTERS["vertex"]`` is used."""
    if ADAPTERS.get("vertex") is google_adapter.discover_vertex:
        return google_adapter.list_vertex_catalog
    return None


def _roster_manager():
    """The IDE roster for the Gemini sibling-key walk; None when unreadable
    (the pasted key's own list still returns)."""
    try:
        return state.get_agent_manager(state.relay_dir)
    except Exception:
        return None


async def _list_models(provider: str, api_key: str) -> tuple[list, bool]:
    """Return (rows, manual_entry) for a detected provider.

    Google surfaces list through ``gemini_roster.list_for_store`` (each key
    kind from its own catalogue, merged by bare id, rows carry ``served_by``).
    Every other provider lists through its own adapter with manual_entry False.
    Rows are dicts ``{model_id, display_name, axes[, served_by]}``.
    """
    if provider in _GEMINI_ROSTER_PROVIDERS:
        return await gemini_roster.list_for_store(
            api_key, provider, _roster_manager(), ADAPTERS,
            vertex_list=_vertex_detect_lister())
    discover = ADAPTERS.get(provider)
    if discover is None:
        return [], False
    models = await discover(api_key)
    return [{"model_id": m.model_id, "display_name": m.display_name,
             "axes": m.axes} for m in models], False


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    """The response shape of one listed model: sanitized name, served_by when
    the listing named its keys. Never axes, never a key."""
    out = {"model_id": row["model_id"],
           "display_name": sanitize_display_name(row.get("display_name", ""))}
    if row.get("served_by"):
        out["served_by"] = [{"kind": s["kind"], "fingerprint": s["fingerprint"]}
                            for s in row["served_by"]]
    return out


def _mark_plan_rows(rows: list[dict[str, Any]], surface: str,
                    creds: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """modeldefaults-c2 (R3): mark rows not on the key's plan; fail open on read error."""
    if not surface or not creds or not rows:
        return rows
    try:
        from server.engine_rebuild import key_plan_facts
        return key_plan_facts.mark_model_rows(
            rows, surface, creds, relay_dir=state.relay_dir,
        )
    except Exception:  # noqa: BLE001 -- unreadable facts leave list unmarked
        return rows


def _seat_plan_creds(agent_manager, record: dict[str, Any]) -> list[tuple[str, str]]:
    """Credentials checked for a seat's plan marks (pool members if pooled, else key)."""
    pool_id = record.get("api_key_pool")
    if isinstance(pool_id, str) and pool_id.strip():
        try:
            from server import key_pool_store
            resolved = key_pool_store.load_pool(agent_manager, pool_id.strip())
            if isinstance(resolved, key_pool_store.ResolvedPool):
                return [(m.api_key, m.vertex_project) for m in resolved.members if m.api_key]
        except Exception:  # noqa: BLE001
            return []
        return []
    raw = record.get("api_key") or ""
    if isinstance(raw, str) and raw.strip():
        return [(raw.strip(), str(record.get("vertex_project") or "").strip())]
    return []


async def _detect_and_list(api_key: str) -> dict[str, Any]:
    detection = await detect_provider_for_key(api_key)
    if detection.provider is None:
        return {
            "provider": None,
            "statuses": detection.statuses,
            "error": _compose_detect_error(detection.statuses),
        }
    try:
        rows, manual_entry = await _list_models(detection.provider, api_key)
    except Exception as exc:
        # An adapter failure after a successful detection is a diagnostic, not a
        # 500 leak. Report only the exception CLASS -- never its message (which
        # could echo the key or provider internals).
        return {
            "provider": detection.provider,
            "confidence": detection.confidence,
            "statuses": detection.statuses,
            "error": f"Model listing failed for {detection.provider} "
                     f"({type(exc).__name__}). Try again or enter the model id "
                     f"manually.",
        }
    fetched_at = datetime.now(timezone.utc).isoformat()
    # The L2 capability cache gets id + name + axes only -- never served_by.
    write_models([DiscoveredModel(r["model_id"], r.get("display_name", ""),
                                  r.get("axes") or {}) for r in rows],
                 relay_dir=state.relay_dir, fetched_at=fetched_at)
    serialized = [_serialize_row(r) for r in rows]
    if detection.provider in _GEMINI_ROSTER_PROVIDERS:
        surface = "vertex" if detection.provider == "vertex" else "google"
        serialized = _mark_plan_rows(serialized, surface, [(api_key, "")])
    out = {
        "provider": detection.provider,
        "confidence": detection.confidence,
        "statuses": detection.statuses,
        "models": serialized,
        "manual_entry": manual_entry,
    }
    if detection.provider in _GEMINI_ROSTER_PROVIDERS:
        # F2: the pasted key's short id (the same 12-hex fingerprint served_by
        # uses, never the key) so Add Model can tell which merged rows THIS
        # key serves and disable the ones only another saved key can.
        out["key_fingerprint"] = gemini_roster.fingerprint(api_key)
    return out


def _compose_detect_error(statuses: dict[str, int]) -> str:
    """Human diagnostic for a no-provider-detected result, generalizing
    agent_probe's 401/403-vs-404 discipline via the error taxonomy. Detection
    yields only status codes (no bodies), so classification uses list-context."""
    parts, kinds = [], set()
    for provider, status in statuses.items():
        kinds.add(classify_provider_error(status, "", context="list"))
        parts.append(f"{provider}: network error" if status == 0
                     else f"{provider}: HTTP {status}")
    status_line = " | ".join(parts) if parts else "no candidate providers"
    if kinds == {"network"}:
        guidance = ("Every probe hit a network error -- check connectivity and "
                    "retry.")
    elif "wrong_surface" in kinds:
        guidance = ("A 404 on a listing endpoint means the key authenticated but "
                    "that surface does not list models by API key -- verify the "
                    "provider/surface for this key.")
    elif "auth" in kinds:
        guidance = ("The key was rejected (401/403) on every candidate provider "
                    "-- check that it is valid and not restricted.")
    else:
        guidance = ("Could not validate the key on any known provider -- verify "
                    "the key and the provider it belongs to.")
    return ("Could not detect a provider for this key. " + status_line + ". "
            + guidance)


def _handle_detect_key(handler) -> bool:
    body = read_json_body(handler)
    if body is None:
        return True  # read_json_body already sent a 400
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True
    api_key = body.get("api_key")
    if not isinstance(api_key, str) or not api_key:
        send_json_error(handler, "Missing or invalid 'api_key' field", status=400)
        return True
    result = asyncio.run(_detect_and_list(api_key))
    send_json_response(handler, result)
    return True


# --------------------------------------------------------------------------
# refresh-capabilities
# --------------------------------------------------------------------------

def _absent_model_ids(agent_manager, record: dict[str, Any],
                      discovered_ids: set[str]) -> list[str]:
    """Rostered model ids on the SAME provider-surface missing from the fresh
    discovery (Sec-15 SIGNAL ONLY). Grouped by ADAPTER surface so an AI-Studio
    refresh never flags a Vertex-shaped model as absent (its catalog is not
    enumerable via AI-Studio -- Sec-15 rule 2). Reads model/provider fields only
    (redacted keys are fine); includes disabled agents so a selected-but-
    discontinued model on a disabled agent is not missed."""
    target = _adapter_key_for_record(record)
    # Google surfaces compare BARE ids (vertexroster): a Vertex agent stores
    # ``publishers/google/models/x`` while its catalogue lists ``x`` -- without
    # this every listed Vertex model would read as retired.
    google_surface = target in _SERVED_BY_KIND
    if google_surface:
        discovered_ids = {gemini_roster.bare_id(d) for d in discovered_ids}
    absent, seen = [], set()
    for other in agent_manager.list_agents(include_disabled=True):
        if not isinstance(other, dict):
            continue
        if _adapter_key_for_record(other) != target:
            continue
        mid = (other.get("model") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        # F4: a Vertex model the listing's filter could never admit is not
        # evidence of anything by its absence -- only Gemini chat ids are.
        if target == "vertex" and not google_adapter.vertex_could_list(mid):
            continue
        probe = gemini_roster.bare_id(mid) if google_surface else mid
        if probe not in discovered_ids:
            absent.append(mid)
    return absent


async def _refresh_agent(agent_manager, record: dict[str, Any]) -> dict[str, Any]:
    adapter_key = _adapter_key_for_record(record)
    discover = ADAPTERS.get(adapter_key) if adapter_key else None
    if discover is None:
        return {
            "refreshed": 0, "fetched_at": "", "absent_model_ids": [], "models": [],
            "error": f"Provider '{record.get('provider', '')}' is not "
                     f"refreshable via a discovery adapter.",
        }
    try:
        models = await discover(record.get("api_key", ""),
                                record.get("base_url", ""))
    except Exception as exc:
        return {
            "refreshed": 0, "fetched_at": "", "absent_model_ids": [], "models": [],
            "error": f"Discovery failed ({type(exc).__name__}).",
        }
    fetched_at = datetime.now(timezone.utc).isoformat()
    write_models(models, relay_dir=state.relay_dir, fetched_at=fetched_at)
    # B5-iii-a: the freshly discovered list is ADDITIVELY serialized so the
    # in-chat model dropdown can populate on open (display_name -> model_id) from
    # the SAME data the refresh already fetched -- one sanitizer, same shape as
    # detect-key. Existing consumers (refreshed / fetched_at / absent_model_ids)
    # are untouched.
    # vertexroster: a Google surface's rows name the serving key by kind +
    # fingerprint (never the key), the same served_by shape detect-key emits.
    kind = _SERVED_BY_KIND.get(adapter_key)
    stamp = ([{"kind": kind,
               "fingerprint": gemini_roster.fingerprint(record.get("api_key", ""))}]
             if kind else None)
    serialized_models = [
        _serialize_row({"model_id": m.model_id, "display_name": m.display_name,
                        "served_by": stamp})
        for m in models
    ]
    if adapter_key in _SERVED_BY_KIND:
        surface = "vertex" if adapter_key == "vertex" else "google"
        serialized_models = _mark_plan_rows(
            serialized_models, surface, _seat_plan_creds(agent_manager, record),
        )
    # Vertex [] discovery is NOT absence evidence (un-enumerable catalog), nor
    # is a listing cut short by the page cap or a looping token (F4).
    if adapter_key == "vertex" and (
            not models or not google_adapter.listing_complete(models)):
        return {"refreshed": len(models), "fetched_at": fetched_at,
                "absent_model_ids": [], "models": serialized_models}
    discovered_ids = {m.model_id for m in models}
    return {
        "refreshed": len(models),
        "fetched_at": fetched_at,
        "absent_model_ids": _absent_model_ids(agent_manager, record,
                                              discovered_ids),
        "models": serialized_models,
    }


def _handle_refresh(handler) -> bool:
    body = read_json_body(handler)
    if body is None:
        return True
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True
    agent_id = body.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id:
        send_json_error(handler, "Missing or invalid 'agent_id' field", status=400)
        return True
    agent_manager = state.get_agent_manager(state.relay_dir)
    record = agent_manager.get_agent(agent_id)
    if not record:
        send_json_error(handler, f"Agent '{agent_id}' not found", status=404)
        return True
    result = asyncio.run(_refresh_agent(agent_manager, record))
    send_json_response(handler, result)
    return True


# --------------------------------------------------------------------------
# dispatch entry point (registered in server/routes/__init__.py POST table)
# --------------------------------------------------------------------------

def handle_post(handler, path) -> bool:
    if path == "/api/agents/detect-key":
        return _handle_detect_key(handler)
    if path == "/api/agents/refresh-capabilities":
        return _handle_refresh(handler)
    return False
