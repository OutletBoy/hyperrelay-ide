"""model_list.py -- the saved model list routes (modelcache MC-1).

Thin: validate -> call ``model_list_refresh`` -> serialize. Every model picker
reads the saved list first and never waits on a provider.

    GET  /api/models/list?provider=<p>[&in_use=<id>,<id>][&refresh=0]
        The saved list for <p>, answered from disk at once:
        ``{provider, known, saved, updated_at, age_seconds, clock_skew,
        refreshing, models: [{model_id, display_name, new, withdrawn}],
        sources: [{fingerprint, updated_at, last_attempt_at, error, count,
        truncated}]}``. When a key has no saved list, or it is stale, a
        background refresh starts (``refreshing: true``) unless ``refresh=0``.
        ``in_use`` names ids the caller still uses (per-chat choices live in
        the browser), so a withdrawn one stays listed, flagged ``withdrawn``.
        Unknown provider: 200 with ``known: false`` and no models.

    POST /api/models/refresh  {provider?: <p>, wait?: bool}
        Refresh one provider (or every provider with a saved key). By default
        it starts in the background and answers at once
        (``{started: [<p>...]}``); ``wait: true`` refreshes, then answers with
        each provider's fresh view.

    POST /api/models/seen  {provider: <p>, model_ids: [<id>...]}
        A picker showed these ids; their ``new`` flag clears.

Key hygiene: keys are read server-side only (``redact_keys=False``) and
reach a provider only inside the adapters' auth headers. No key, and no
exception message, enters a response or a log line here; fingerprints are
salted digests.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from server.routes.shared_state import state
from server.routes.handler_utils import (
    send_json_response, send_json_error, read_json_body,
)
from server.engine_rebuild.capabilities import model_list_refresh as refresh
from server.engine_rebuild.capabilities import model_list_store as store
from server.engine_rebuild.capabilities.cache_writer import write_models

_log = logging.getLogger(__name__)

_PREFIX = "/api/models/"
_LIST = _PREFIX + "list"
_REFRESH = _PREFIX + "refresh"
_SEEN = _PREFIX + "seen"
_MAX_IN_USE = 500
_MAX_SEEN = 5000


def _saved_records() -> list:
    """Every roster record with RAW keys -- server-side only, never serialized."""
    try:
        manager = state.get_agent_manager(state.relay_dir)
        return manager.list_agents(redact_keys=False, include_disabled=True)
    except Exception:  # noqa: BLE001 -- no roster = no keys, not a 500
        _log.warning("model list: roster unavailable")
        return []


def _write_l2(models) -> None:
    """Keep the L2 capability cache fed, as every live listing does."""
    write_models(models, relay_dir=state.relay_dir,
                 fetched_at=datetime.now(timezone.utc).isoformat())


def _one(query: dict, name: str) -> str:
    values = query.get(name) or [""]
    return values[0] if isinstance(values, list) else str(values)


def _view(records: list, provider: str, in_use: set[str] | None = None) -> dict[str, Any]:
    view = refresh.read_view(state.relay_dir, records, provider, in_use)
    view["refreshing"] = refresh.is_refreshing(provider)
    return view


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------

def handle_get(handler, path, query) -> bool:
    if path != _LIST:
        return False
    provider = _one(query, "provider").strip().lower()
    if not provider:
        send_json_error(handler, "Missing 'provider' query parameter", status=400)
        return True
    in_use = {s.strip() for s in _one(query, "in_use").split(",") if s.strip()}
    in_use = set(sorted(in_use)[:_MAX_IN_USE])
    records = _saved_records()
    if _one(query, "refresh") != "0" and refresh.needs_refresh(
            state.relay_dir, records, provider):
        refresh.refresh_in_background(state.relay_dir, _saved_records, provider,
                                      on_discovered=_write_l2)
    send_json_response(handler, _view(records, provider, in_use))
    return True


# ---------------------------------------------------------------------------
# POST
# ---------------------------------------------------------------------------

def _body(handler) -> dict | None:
    body = read_json_body(handler)
    if body is None:
        return None  # read_json_body already sent a 400
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return None
    return body


def _post_refresh(handler) -> bool:
    body = _body(handler)
    if body is None:
        return True
    provider = body.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider.strip()):
        send_json_error(handler, "Invalid 'provider' field", status=400)
        return True
    records = _saved_records()
    targets = ([refresh.provider_group(provider) or provider.strip().lower()]
               if provider else refresh.providers_with_keys(records))
    if body.get("wait") is True:
        known = [p for p in targets if refresh.provider_group(p)]
        try:
            asyncio.run(refresh.refresh_all(state.relay_dir, records, known,
                                            on_discovered=_write_l2))
        except Exception as exc:  # noqa: BLE001 -- class only
            _log.warning("model list refresh failed (%s)", type(exc).__name__)
        send_json_response(handler, {
            "providers": [_view(_saved_records(), p) for p in targets]})
        return True
    started = [p for p in targets
               if refresh.refresh_in_background(state.relay_dir, _saved_records, p,
                                                on_discovered=_write_l2)]
    send_json_response(handler, {
        "started": started,
        "already_running": [p for p in targets
                            if p not in started and refresh.is_refreshing(p)],
        "unknown": [p for p in targets if not refresh.provider_group(p)],
    })
    return True


def _post_seen(handler) -> bool:
    body = _body(handler)
    if body is None:
        return True
    provider = body.get("provider")
    ids = body.get("model_ids")
    if not isinstance(provider, str) or not provider.strip():
        send_json_error(handler, "Missing or invalid 'provider' field", status=400)
        return True
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        send_json_error(handler, "'model_ids' must be a list of strings", status=400)
        return True
    group = refresh.provider_group(provider)
    wanted = set(ids[:_MAX_SEEN])
    changed = [0]

    def _clear(root: dict) -> None:
        for entry in root["entries"].values():
            if entry.get("provider") == group and store.mark_seen(entry, wanted):
                changed[0] += 1

    if group and wanted:
        try:
            store.update(state.relay_dir, _clear)
        except OSError as exc:
            send_json_error(handler, f"could not save ({type(exc).__name__})",
                            status=500)
            return True
    send_json_response(handler, {"ok": True, "updated_keys": changed[0]})
    return True


def handle_post(handler, path) -> bool:
    if path == _REFRESH:
        return _post_refresh(handler)
    if path == _SEEN:
        return _post_seen(handler)
    return False


def after_roster_change(provider: str | None) -> None:
    """A key was added, changed or removed: drop lists of keys no longer
    saved, and warm the list of *provider* in the background. Never raises."""
    try:
        records = _saved_records()
        refresh.prune(state.relay_dir, records)
        if provider and refresh.provider_group(provider):
            refresh.refresh_in_background(state.relay_dir, _saved_records, provider,
                                          on_discovered=_write_l2)
    except Exception as exc:  # noqa: BLE001 -- a roster save never fails on this
        _log.warning("model list roster hook failed (%s)", type(exc).__name__)


def start_timer() -> None:
    """The periodic refresh of every provider with a saved key (server start)."""
    refresh.start_timer(state.relay_dir, _saved_records, on_discovered=_write_l2)
