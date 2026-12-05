"""
Rebuild route -- where one send goes (provider, model, key, endpoint)
=====================================================================
``parse_stream_request`` resolves the send target from the request body
first and the agent record second. Lifted out of the parser (refusalnotice
addendum F2) so the refusal-retry guard runs BEFORE any of the agent's
fields are merged in: a "try again" whose agent has moved to another
provider or endpoint is refused plainly here, and its key is never read.
``settle_vertex_project`` pairs a Google Cloud project with the key
(argonglobal).

A record that names a KEY POOL (``api_key_pool``, keypool-a2 fold 6) sends
through it unless the request brings its own key: the target carries the
pool's handle (``SendTarget.pool``) and the pool's current key, so the
parser's missing-key check reads "a key or a pool" with no change of its own.
A pool that cannot be used is refused here in words that say what to do.
"""

from __future__ import annotations

import logging

from server.key_pool_store import pool_id_of
from server.routes.stream_refusal import check_retry_target

_log = logging.getLogger(__name__)


class SendTarget(tuple):
    """``(provider, model, api_key, base_url)``. ``pool`` is the
    ``key_pool_stream.KeyPoolHandle`` of a send through a key pool, else
    None (a single-key send, unchanged)."""

    pool = None


def _pool_of(data: dict, agent_cfg: dict | None) -> str:
    """The pool this send goes through: the record's, unless the request
    brings its own key (that key is the send's, as today)."""
    return "" if data.get("api_key") else pool_id_of(agent_cfg)


def resolve_send_target(
    data: dict, agent_cfg: dict | None,
) -> tuple[SendTarget | None, dict | None]:
    """``(SendTarget, None)`` or ``(None, error)``.

    Each field comes from the body when present, else the agent record
    (``agent_cfg`` is the parser's own ``_resolve_agent_config`` result).
    Missing fields come back empty; the parser reports which is missing.
    """
    retry_err = check_retry_target(data, agent_cfg)
    if retry_err is not None:
        return None, retry_err
    cfg = agent_cfg or {}
    provider = data.get("provider") or cfg.get("provider") or ""
    model = data.get("model") or cfg.get("model") or ""
    base_url = data.get("base_url") or cfg.get("base_url") or ""
    pool_id = _pool_of(data, agent_cfg)
    if not pool_id:
        return SendTarget((provider, model, data.get("api_key") or cfg.get("api_key") or "",
                           base_url)), None
    handle, pool_err = _pool_handle(pool_id, provider)
    if pool_err is not None:
        return None, pool_err
    target = SendTarget((provider, model, handle.current().api_key, base_url))
    target.pool = handle
    return target, None


def _pool_refusal(code: str, message: str) -> dict:
    return {"error": code, "field": "api_key_pool", "message": message}


def _pool_handle(pool_id: str, provider: str):
    """``(KeyPoolHandle, None)`` or ``(None, error)``: the pool read fresh
    from the roster (an edit on another device counts), and the one shared
    state for this relay folder (two chats on one pool share it)."""
    from server import api_key_store, key_pool_store
    from server.engine_rebuild.capabilities.detection import store_provider
    from server.engine_rebuild.key_pool_state import state_for
    from server.engine_rebuild.key_pool_stream import KeyPoolHandle
    from server.routes.shared_state import state

    relay_dir = state.relay_dir or "./relay"
    try:
        manager = state.get_agent_manager(relay_dir)

        def reload():
            return key_pool_store.load_pool(manager, pool_id)

        resolution = reload()
    except Exception:  # noqa: BLE001 -- an unreadable roster is a plain refusal, never a 500
        _log.warning("key pool %s: the roster could not be read", pool_id, exc_info=True)
        return None, _pool_refusal("key_pool_unusable", "The key pool this model uses could not be "
                                   "read just now. Try again, or check it in Settings.")
    if isinstance(resolution, key_pool_store.PoolRefusal):
        return None, _pool_refusal("key_pool_unusable", resolution.message)
    if provider and store_provider(provider) != resolution.provider:
        held = api_key_store.provider_label(resolution.provider)
        wanted = api_key_store.provider_label(store_provider(provider))
        return None, _pool_refusal("key_pool_wrong_provider", (
            "%s holds %s keys, but this model runs on %s. Choose a key or a key pool of %s keys "
            "for this model in Settings." % (resolution.name, held, wanted, wanted)))
    return KeyPoolHandle(resolution, state_for(relay_dir), reload=reload), None


def settle_vertex_project(
    data: dict, agent_cfg: dict | None, base_url: str, model_config,
) -> tuple[str, dict | None]:
    """``(project, None)`` or ``("", error)``: the Google Cloud project this
    send carries (argonglobal).

    A send on the Vertex bridge carries its key's project for EVERY model
    (vertexglobal G5): with one, a model with no location row goes to
    Google's global region; a bad saved project is a plain 400 here. Every
    other bridge carries none, so its request is unchanged. The project
    travels WITH the key: a request that brings its own key takes the project
    only from the request (``vertex_project``), never from the agent record;
    a send on the record's key takes the record's. A record stored as
    ``google`` with a Vertex address keeps its AI Studio bridge (plan round 3
    fold 5); a located model on it is refused here, before any call."""
    from server.engine_rebuild import vertex_priority, vertex_url
    from server.engine_rebuild.model_router import Provider

    location = model_config.vertex_location
    if model_config.provider is not Provider.VERTEX:
        if location and location != vertex_url.DEFAULT_REGION \
                and vertex_url.is_vertex_address(base_url):
            chosen = vertex_priority.chosen_location(model_config.model_id, location)
            name = vertex_url.model_display(model_config.model_id)
            return "", {
                "error": "vertex_agent_needed", "field": "provider",
                "message": (f"Re-add this agent as a Google Cloud (Vertex) agent "
                            f"to use {name}: it runs in Google's {chosen} region, "
                            "which this agent's saved setup cannot reach."),
            }
        return "", None
    if _pool_of(data, agent_cfg):
        # keypool-a2 decision 7: each pool key carries its own project, set
        # with the key on every send (key_pool_stream); the record's is unused.
        return "", None
    source = data if data.get("api_key") else (agent_cfg or {})
    try:
        return vertex_url.clean_project(source.get("vertex_project")), None
    except vertex_url.VertexRouteError as exc:
        return "", {"error": exc.code, "field": "vertex_project", "message": exc.message}

