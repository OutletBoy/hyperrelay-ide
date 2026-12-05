"""
Rebuild Engine Route -- per-agent cognitive capability lookup.

Handles: GET  /api/engine-rebuild/agent-capabilities/{agent_id}
         GET  /api/engine-rebuild/agent-capabilities/roster-defaults?provider=&model=   (settingslift S5)
         POST /api/engine-rebuild/agent-capabilities/live-models   (body: {"provider": <p>[, "api_key_id", "vertex_project"]})
         POST /api/engine-rebuild/agent-capabilities/verify-models
         POST /api/engine-rebuild/agent-capabilities/azure-deployments

``live-models`` moved from GET to POST 2026-09-23 (livemodelsget slice, fire
47): the handler calls the provider with the roster's saved keys and upserts
the L2 capability cache, so it is not a safe read -- ``GET .../live-models``
now answers 405 and calls nothing (test_originblind_cors.py::
test_every_write_a_GET_can_reach_is_known_and_named stays at its known three).

The GET surface is a read-only computation: the frontend calls it while
rendering the per-agent settings UI to gate which cognitive controls (effort
dropdown, MAX tier, thinking-budget slider, Gemini thinking_config) should be
exposed for the agent's underlying model.

The serialized GET payload is ``get_agent_capabilities``'s dict VERBATIM (this
handler adds no keys of its own). As of Epic B Slice B3b that dict carries an
additive per-axis ``provenance`` map (the deciding capability layer per axis)
alongside the pre-existing frozen key set; every pre-B3b key is unchanged.

The POST surface (Epic B B5-ii-d) is ``verify-models``: for a Vertex key
(whose publisher catalog is not key-enumerable) it assembles a candidate model
set and countTokens-verifies each against the key, so the add-flow can show a
LIVE-VERIFIED pick list instead of asking the user to type ids. ``live-models``
(sf-1b) is the enumerable-provider counterpart: it lists the provider's live
models from the roster's own saved key. Any OTHER tail on this prefix falls
through (returns False) so unrelated POSTs still route.

DELETE on this prefix falls through.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from server.engine_rebuild.agent_capabilities import (
    AgentLookupError,
    AgentMissingModelError,
    get_agent_capabilities,
    known_models,
    preview_capabilities,
)
from server.engine_rebuild.capabilities import learned, roster_listing, vertex_verify
from server.engine_rebuild.capabilities.adapters import azure_openai
from server.engine_rebuild.capabilities.cache_writer import write_models
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.roster_defaults import roster_defaults_for
from server.routes.handler_utils import (
    read_json_body,
    send_json_error,
    send_json_response,
)
from server.routes.shared_state import state


_log = logging.getLogger(__name__)

_PREFIX = "/api/engine-rebuild/agent-capabilities/"
# Reserved tail segment for the record-less add-view preview (Epic B B5-i).
# The dispatcher already routes this via the _PREFIX startswith row in
# server/routes/__init__.py -- no new dispatch entry is needed (prefix-covered).
_PREVIEW_TAIL = "preview"
# Reserved tail for the manifest-derived known-models catalog (Epic B B5-ii-c) --
# the visible pick lists' fallback source. Same prefix row covers it (no new
# dispatch entry needed; verified against server/routes/__init__.py:93).
_KNOWN_MODELS_TAIL = "known-models"
# POST tail (Epic B B5-ii-d): countTokens-verify a Vertex key's candidate models.
_VERIFY_MODELS_TAIL = "verify-models"
# sf-1b: the roster's LIVE list from saved credentials (POST, provider in the
# body -- moved off GET 2026-09-23, it calls providers with saved keys and
# writes the L2 cache), and the Azure OpenAI deployments listing for the Add
# model form (POST, key in the body).
_LIVE_MODELS_TAIL = "live-models"
_AZURE_DEPLOYMENTS_TAIL = "azure-deployments"
# settingslift S5: the roster's "Defaults for <model>" panel -- the Effort
# levels and default, and the model's own reply limit, for one (provider,
# model) pair. A read; writes nothing.
_ROSTER_DEFAULTS_TAIL = "roster-defaults"


# ===================================================================
# GET handlers
# ===================================================================

def handle_get(handler, path, query):
    """Dispatch GET requests for the capability prefix.

    Returns True if the request was handled (response written), False to
    let the dispatcher try the next prefix.
    """
    if not path.startswith(_PREFIX):
        return False
    tail = path[len(_PREFIX):]
    if tail == _PREVIEW_TAIL:
        return _get_preview(handler, query)
    if tail == _KNOWN_MODELS_TAIL:
        return _get_known_models(handler, query)
    if tail == _ROSTER_DEFAULTS_TAIL:
        return _get_roster_defaults(handler, query)
    if tail == _LIVE_MODELS_TAIL:
        # Moved to POST 2026-09-23 -- this call reaches provider keys and
        # writes the L2 cache, so it is not a safe read. 405, calls nothing.
        send_json_error(
            handler,
            "live-models is POST-only now (provider in the body)",
            status=405,
        )
        return True
    if not tail:
        send_json_response(
            handler,
            {"error": "missing agent_id in path"},
            status=400,
        )
        return True
    return _get_capabilities(handler, tail)


# ===================================================================
# POST handlers
# ===================================================================

def handle_post(handler, path):
    """Dispatch POST requests for the capability prefix.

    Handles ``verify-models``, ``live-models``, and ``azure-deployments``; any
    other tail returns False so the dispatcher's downstream
    ``/api/engine-rebuild/`` catch-all still sees it (this module joins the
    POST table ABOVE that catch-all).
    """
    if not path.startswith(_PREFIX):
        return False
    tail = path[len(_PREFIX):]
    if tail == _VERIFY_MODELS_TAIL:
        return _post_verify_models(handler)
    if tail == _LIVE_MODELS_TAIL:
        return _post_live_models(handler)
    if tail == _AZURE_DEPLOYMENTS_TAIL:
        return _post_azure_deployments(handler)
    return False


def handle_delete(handler, path):  # pragma: no cover - dispatcher contract
    return False


def _post_verify_models(handler) -> bool:
    """Assemble + countTokens-verify a Vertex key's candidate models (B5-ii-d).

    ``POST /api/engine-rebuild/agent-capabilities/verify-models``
    body ``{"api_key": "<vertex key>", "provider": "vertex"}`` (key in the BODY
    only -- never a query param; the detect-key precedent). Returns
    ``{provider, models:[{model_id, display_name, verified}], candidate_sources,
    truncated}``. 400 on a missing/invalid api_key or provider, or a non-vertex
    provider (R13 scope: vertex-class only -- enumerable providers keep the live
    list; live wins). The key transits only inside the verify layer's pinned
    header probe; it is never logged or echoed here. Each VERIFIED model also
    forgets what a provider's refusal taught HyperRelay for it (newmodels N3).
    """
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
    provider = body.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        send_json_error(handler, "Missing or invalid 'provider' field", status=400)
        return True
    if provider.strip().lower() != Provider.VERTEX.value:
        send_json_error(
            handler,
            "verify-models is vertex-only; enumerable providers list live models",
            status=400,
        )
        return True
    # argonglobal: the request's own project rides with the request's key.
    from server.engine_rebuild import vertex_url
    try:
        project = vertex_url.clean_project(body.get("vertex_project"))
    except vertex_url.VertexRouteError as exc:
        send_json_error(handler, exc.message, status=400)
        return True

    # The AI-Studio cross-feed (R14) needs the roster to find a rostered google
    # key (server-side; the key never enters the response). A manager-lookup
    # failure is non-fatal -- the cross-feed simply drops (manifest+grid stand).
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
    except Exception:  # noqa: BLE001 -- cross-feed is optional; degrade to manifest+grid
        agent_manager = None

    try:
        payload = asyncio.run(
            vertex_verify.verify_models(
                api_key, provider.strip().lower(),
                relay_dir=state.relay_dir, agent_manager=agent_manager,
                project=project,
            )
        )
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer (never leak the key)
        _log.exception("agent-capabilities verify-models: unexpected failure")
        send_json_error(handler, str(exc)[:200], status=500)
        return True

    _forget_learned(payload)
    send_json_response(handler, payload, status=200)
    return True


def _forget_learned(payload) -> None:
    """newmodels N3: a model the person has just verified starts clean -- what
    a provider's refusal taught HyperRelay for it is forgotten, so a refusal
    that was a one-off (or that the provider has since fixed) is asked again.
    Never fails the verify: a forget that cannot be saved is logged by
    learned.py."""
    models = payload.get("models") if isinstance(payload, dict) else None
    for entry in models if isinstance(models, list) else ():
        if isinstance(entry, dict) and entry.get("verified") is True:
            learned.forget(entry.get("model_id"))


# ===================================================================
# Internal -- capability resolution + JSON serialization
# ===================================================================

def _first_query_value(values):
    """``urllib.parse.parse_qs`` yields ``{key: [v, ...]}``; take the first
    non-empty value. Tolerates a bare string too (test-injected query dicts)."""
    if isinstance(values, (list, tuple)):
        return values[0] if values else None
    return values


def _get_preview(handler, query) -> bool:
    """Serve the record-less capability preview for the add view.

    ``GET /api/engine-rebuild/agent-capabilities/preview?provider=<p>&model=<m>``
    -- no roster lookup; the descriptor is resolved from the (provider, model)
    pair alone via ``preview_capabilities`` and serialized with the SAME
    ``send_json_response`` path the agent_id branch uses (one serialization, two
    entry points). 400 on a missing provider or model.
    """
    provider = _first_query_value(query.get("provider"))
    model = _first_query_value(query.get("model"))
    if not provider or not model:
        send_json_response(
            handler,
            {"error": "missing provider or model query parameter"},
            status=400,
        )
        return True

    try:
        payload = preview_capabilities(provider, model)
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer (mirrors _get_capabilities)
        _log.exception(
            "agent-capabilities preview: unexpected failure for %s/%s",
            provider,
            model,
        )
        send_json_response(handler, {"error": str(exc)[:200]}, status=500)
        return True

    send_json_response(handler, payload, status=200)
    return True


def _get_roster_defaults(handler, query) -> bool:
    """``GET .../roster-defaults?provider=<p>&model=<m>`` -- see
    ``server.engine_rebuild.roster_defaults.roster_defaults_for``. 400 on a
    missing provider or model."""
    provider = _first_query_value(query.get("provider"))
    model = _first_query_value(query.get("model"))
    if not provider or not model:
        send_json_response(
            handler,
            {"error": "missing provider or model query parameter"},
            status=400,
        )
        return True
    try:
        payload = roster_defaults_for(provider, model)
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer (mirrors _get_preview)
        _log.exception("agent-capabilities roster-defaults: failure for %s/%s", provider, model)
        send_json_response(handler, {"error": str(exc)[:200]}, status=500)
        return True
    send_json_response(handler, payload, status=200)
    return True


def _get_known_models(handler, query) -> bool:
    """Serve the manifest-derived known-models catalog for the add-view pick lists.

    ``GET /api/engine-rebuild/agent-capabilities/known-models?provider=<p>``
    -- returns ``{"provider": p, "models": [{"model_id", "display_name"}]}`` for
    the visible fallback pick lists (manual branch + Vertex/listing-failed
    fallback, Epic B B5-ii-c). Thin over ``known_models`` (the pure resolver);
    400 on a missing provider. A provider with no manifest entries returns an
    empty list (200) -- honest, never a fabricated catalog.
    """
    provider = _first_query_value(query.get("provider"))
    if not provider:
        send_json_response(
            handler,
            {"error": "missing provider query parameter"},
            status=400,
        )
        return True

    try:
        models = known_models(provider)
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer (mirrors _get_preview)
        _log.exception("agent-capabilities known-models: unexpected failure for %s", provider)
        send_json_response(handler, {"error": str(exc)[:200]}, status=500)
        return True

    send_json_response(handler, {"provider": provider, "models": models}, status=200)
    return True


def _saved_records() -> list:
    """Every roster record with RAW keys -- server-side only, never serialized.
    settingslift S4: plus a record for each key saved in the key list that no
    model uses yet, so a beginner's first key lists its models.
    keypool-b1 (decision 4, fold 9): a model on a key pool is left out, and
    each pool is asked ONCE, with its first key that is not waiting."""
    try:
        manager = state.get_agent_manager(state.relay_dir)
        records = manager.list_agents(redact_keys=False, include_disabled=True)
        from server import api_key_store, key_pool_store
        singles = [r for r in records if not key_pool_store.pool_id_of(r)]
        pooled = key_pool_store.live_records(manager._roster, getattr(manager, "relay_dir", None))
        return singles + api_key_store.unused_key_records(manager) + pooled
    except Exception:  # noqa: BLE001 -- no roster = no live sources, not a 500
        _log.exception("agent-capabilities live-models: roster unavailable")
        return []


def _post_live_models(handler) -> bool:
    """``POST .../live-models`` body ``{"provider": <p>}`` -- the provider's
    live list from the credentials already saved in the roster (sf-1b). Moved
    off GET 2026-09-23: it calls the provider with saved keys and writes the
    L2 cache (same contract detect-key already uses over POST). Thin over
    ``roster_listing.list_live_models``. 400 on a missing/invalid body or
    provider."""
    body = read_json_body(handler)
    if body is None:
        return True  # read_json_body already sent a 400
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True
    provider = body.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        send_json_error(handler, "Missing or invalid 'provider' field", status=400)
        return True
    provider = provider.strip()
    records, refusal = _records_with_typed_project(body)
    if refusal:
        send_json_error(handler, refusal, status=400)
        return True
    fetched_at = datetime.now(timezone.utc).isoformat()

    def _cache(models):
        write_models(models, relay_dir=state.relay_dir, fetched_at=fetched_at)

    try:
        payload = asyncio.run(roster_listing.list_live_models(
            provider, records, on_discovered=_cache))
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer (class only)
        _log.exception("agent-capabilities live-models: unexpected failure")
        send_json_response(
            handler, {"error": f"live listing failed ({type(exc).__name__})"},
            status=500)
        return True
    payload = _mark_live_plan_rows(payload, provider, body, records)
    send_json_response(handler, payload, status=200)
    return True


def _mark_live_plan_rows(payload: dict, provider: str, body: dict, records: list) -> dict:
    """modeldefaults-c2 (R3): mark rows not on the key's plan for Google/Vertex."""
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return payload
    from server.engine_rebuild import key_plan_facts
    surface = key_plan_facts.normalize_surface(provider)
    if not surface:
        return payload
    try:
        creds = _live_plan_creds(surface, body, records)
        if not creds:
            return payload
        marked = key_plan_facts.mark_model_rows(
            payload["models"], surface, creds, relay_dir=state.relay_dir,
        )
        return dict(payload, models=marked)
    except Exception:  # noqa: BLE001 -- fail open on fact read failure
        return payload


def _live_plan_creds(surface: str, body: dict, records: list) -> list[tuple[str, str]]:
    from server import api_key_store, key_pool_store
    from server.engine_rebuild import key_plan_facts, vertex_url
    key_id = body.get("api_key_id")
    if isinstance(key_id, str) and key_id.strip():
        am = state.get_agent_manager(state.relay_dir)
        resolved = key_pool_store.load_pool(am, key_id.strip())
        if isinstance(resolved, key_pool_store.ResolvedPool):
            return [(m.api_key, m.vertex_project) for m in resolved.members if m.api_key]
        raw = api_key_store.raw_for_id(am, key_id.strip())
        if not raw:
            return []
        try:
            proj = vertex_url.clean_project(body.get("vertex_project"))
        except vertex_url.VertexRouteError:
            proj = ""
        if not proj and surface == "vertex":
            proj = api_key_store.project_for_key(am, key_id.strip()) or ""
        return [(raw, proj)]
    seen: set[tuple[str, str]] = set()
    creds: list[tuple[str, str]] = []
    for rec in records or ():
        if not isinstance(rec, dict):
            continue
        if key_plan_facts.normalize_surface(rec.get("provider")) != surface:
            continue
        raw = rec.get("api_key")
        if isinstance(raw, str) and raw.strip():
            pair = (raw.strip(), str(rec.get("vertex_project") or "").strip())
            if pair not in seen:
                seen.add(pair)
                creds.append(pair)
    try:
        am = state.get_agent_manager(state.relay_dir)
        for pool in (getattr(am, "_roster", None) or {}).get(key_pool_store.POOLS_FIELD, []) or ():
            if key_plan_facts.normalize_surface(pool.get("provider")) != surface:
                continue
            res = key_pool_store.resolve(am._roster, pool.get("id"))
            if isinstance(res, key_pool_store.ResolvedPool):
                for m in res.members:
                    pair = (m.api_key, m.vertex_project)
                    if m.api_key and pair not in seen:
                        seen.add(pair)
                        creds.append(pair)
    except Exception:  # noqa: BLE001
        pass
    return creds


def _records_with_typed_project(body: dict) -> tuple[list, str]:
    """``(records, refusal)`` for a live list. argonglobal-b (round 7 fold 3):
    the Add a model dialog sends the Google Cloud project typed beside the key
    it chose (``vertex_project`` + ``api_key_id``), so that key is verified
    with that project -- the project travels with its key, never onto another
    one. A project number or any other shape is refused before any call."""
    from server.engine_rebuild import vertex_url
    try:
        project = vertex_url.clean_project(body.get("vertex_project"))
    except vertex_url.VertexRouteError as exc:
        return [], exc.message
    records = _saved_records()
    key_id = body.get("api_key_id")
    if not project or not isinstance(key_id, str) or not key_id:
        return records, ""
    from server import api_key_store
    raw = api_key_store.raw_for_id(state.get_agent_manager(state.relay_dir), key_id)
    if not raw:
        return records, ""
    return [dict(r, vertex_project=project) if isinstance(r, dict) and r.get("api_key") == raw
            else r for r in records], ""


def _azure_key(body: dict) -> str:
    """The key for a deployments call: typed in the body, or copied server-side
    from a saved Azure record named by ``key_from_agent``."""
    key = body.get("api_key")
    if isinstance(key, str) and key:
        return key
    agent_id = body.get("key_from_agent")
    if not isinstance(agent_id, str) or not agent_id:
        return ""
    for rec in _saved_records():
        if (isinstance(rec, dict) and rec.get("id") == agent_id
                and roster_listing.is_azure_openai_record(rec)):
            return rec.get("api_key") or ""
    return ""


def _post_azure_deployments(handler) -> bool:
    """``POST .../azure-deployments`` body ``{endpoint, api_key | key_from_agent,
    api_version?}`` -> ``{ok, chat_base_url, deployments: [{deployment, model}],
    error?}``. 400 when the endpoint or api-version is unusable (plain-English
    message). A failed listing is a 200 with ``ok: false`` -- the form falls back
    to a typed deployment name. The key is never echoed."""
    body = read_json_body(handler)
    if body is None:
        return True
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True
    try:
        base = azure_openai.chat_base_url(
            body.get("endpoint") or "", body.get("api_version") or "")
    except azure_openai.AzureEndpointError as exc:
        send_json_error(handler, str(exc), status=400)
        return True
    key = _azure_key(body)
    if not key:
        send_json_error(handler, "Enter the API key for this endpoint.", status=400)
        return True
    try:
        rows = asyncio.run(azure_openai.list_deployments(body.get("endpoint"), key))
        payload = {"ok": True, "chat_base_url": base, "deployments": rows}
    except Exception as exc:  # noqa: BLE001 -- class name only, never the key
        payload = {"ok": False, "chat_base_url": base, "deployments": [],
                   "error": f"Could not list deployments ({type(exc).__name__})."}
    send_json_response(handler, payload, status=200)
    return True


def _get_capabilities(handler, agent_id: str) -> bool:
    """Resolve capabilities for *agent_id* and write a JSON response."""
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
    except Exception as exc:  # noqa: BLE001 -- defensive boundary
        _log.exception("agent-capabilities: agent_manager lookup failed")
        send_json_response(
            handler,
            {"error": "agent manager unavailable", "detail": str(exc)},
            status=500,
        )
        return True

    try:
        payload = get_agent_capabilities(agent_id, agent_manager)
    except AgentLookupError:
        send_json_response(
            handler,
            {"error": "agent not found", "agent_id": agent_id},
            status=404,
        )
        return True
    except AgentMissingModelError:
        send_json_response(
            handler,
            {"error": "agent missing model field", "agent_id": agent_id},
            status=500,
        )
        return True
    except Exception as exc:  # noqa: BLE001 -- last-resort sanitizer
        _log.exception("agent-capabilities: unexpected failure for %s", agent_id)
        send_json_response(
            handler,
            {"error": str(exc)[:200]},
            status=500,
        )
        return True

    send_json_response(handler, payload, status=200)
    return True
