"""
Rebuild route -- the keys a turn's tools carry (argonglobal)
============================================================
Lifted out of ``engine_rebuild_stream`` (over its size limit) when the Google
Cloud project joined the ToolContext: the delegated-web-search resolution
(``_resolve_web_search_delegate``; the route re-exports the ``_ctx`` pair for
its callers) and the Vertex fields, so each key travels with its own project.
"""
from __future__ import annotations

from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.web_search_delegate import (
    delegate_ctx_fields, delegate_vertex_fields, resolve_web_search_delegate,
)
from server.routes.shared_state import state


def _resolve_web_search_delegate_ctx(
    handoff_manager, agent_id: str, model_id: str
) -> tuple[str | None, str | None]:
    """The ``(delegate_model, delegate_api_key)`` for the ToolContext."""
    return delegate_ctx_fields(
        *_resolve_web_search_delegate(handoff_manager, agent_id, model_id))


def _resolve_web_search_delegate(handoff_manager, agent_id: str, model_id: str):
    """``(delegate or None, active_model_capable)`` for delegated web search.

    Web search is NOT relay-gated. The delegate is a GLOBAL setting (config.json
    ``web_search.delegate_agent_id``, ADR-026 single-source), so both the active
    record lookup and the delegate resolution use the GLOBAL agent manager
    (``state.get_agent_manager``) -- NOT the handoff-context manager passed in,
    which is best-effort and ``None`` on relay-off / no-slug / no agent_cfg (by
    design for ``[!slug]`` dispatch; see stream_persistence._resolve_handoff_context).
    Reusing the handoff manager was F1: relay-off + a web-INCAPABLE active model +
    a configured delegate crashed the send (``None.get_agent``) and -- once the
    interim crash-guard a6e9e43 stopped the crash -- silently disabled the delegate.

    The handoff manager remains a fallback ONLY if the global accessor is missing,
    so a mis-wired startup degrades to no-delegate rather than crashing. Pure w.r.t.
    raising: never raises (delegated search going dark is preferable to a 500).
    The [!slug] handoff threading (config.agent_manager) is untouched -- this helper
    governs the web-search delegate alone.
    """
    manager = None
    try:
        _get_mgr = state.get_agent_manager
        if callable(_get_mgr):
            manager = _get_mgr(state.relay_dir or "./relay")
    except Exception:  # global accessor unwired / first-call guard -- fall back
        manager = None
    if manager is None:
        manager = handoff_manager  # last-resort fallback; None on relay-off
    active_record: dict = {}
    if manager is not None:
        try:
            active_record = manager.get_agent(agent_id) or {}
        except Exception:
            active_record = {}
    active_capable = model_supports_web_search(model_id, active_record)
    delegate = (
        resolve_web_search_delegate(state.relay_dir, manager)
        if not active_capable else None
    )
    return delegate, active_capable


def vertex_tool_fields(config, delegate, active_model_capable: bool) -> dict:
    """The ToolContext's Vertex fields (argonglobal): the turn's project and
    route beside the turn's key, and the delegate's own beside the delegate's
    key -- never one agent's project with another's key."""
    project, route = delegate_vertex_fields(delegate, active_model_capable)
    return {
        "vertex_project": config.vertex_project,
        "vertex_route": config.model_config.provider is Provider.VERTEX,
        "web_search_delegate_vertex_project": project,
        "web_search_delegate_vertex_route": route,
    }
