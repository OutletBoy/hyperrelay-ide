"""grant_singleton.py -- the process-wide GrantStore accessor (T1-c wiring).

The `PermissionEngine` is constructed fresh per request (one production call
site, per the census), but path GRANTS must outlive any single engine instance
-- a grant recorded this turn must be visible to the next turn's engine and to
the do-time gate. So the store is a MODULE-LEVEL singleton, located ONCE at
first use.

Project-grant file location (family doc sec.3: "sibling of ide_state.json"):
IDE state persists under the relay dir (routes/misc.py `_post_ide_state` ->
relay/session_state.json), so the relay dir IS the project state dir. The
project-grant file lives at ``<relay_dir>/confinement/path-grants.json`` --
symmetric with the egress host-grant file at ``<relay_dir>/egress/host-grants.json``.

This wrapper is deliberately dependency-light: it imports only ``GrantStore``
and (lazily) ``shared_state``. It does NOT import ``permission_engine`` -- that
keeps the singleton importable from ``permission_engine`` (as ``_grant_store``),
from ``confinement.gate``, and from ``staging`` with no import cycle. It is NOT
re-exported through ``confinement/__init__`` for the same reason (see the gate
module note).

T1-c uses SESSION-scope grants (in-memory, keyed by the singleton instance), so
the project-file path is not on the T1-c hot path; project-scope persistence is
exercised by T1-e's grant UX. The one-time file resolution therefore only
affects project-scope persistence, which the live server binds before any
stream reaches it.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from server.engine_rebuild.confinement.grant_store import GrantStore

logger = logging.getLogger(__name__)

_store: GrantStore | None = None
_bound_to_relay = False   # True once _store's project file resolved under a REAL relay dir
_lock = threading.Lock()


def _relay_dir() -> str:
    try:
        from server.routes.shared_state import state
        return getattr(state, "relay_dir", "") or ""
    except Exception:
        return ""


def _resolve_project_file() -> Path:
    """Locate the project-grant JSON file under the relay dir. Falls back to a
    ``relay/``-relative path when the relay dir is not yet bound (tests / early
    bootstrap) -- in that state only in-memory session/once grants are used, so
    the fallback path is never actually read or written."""
    relay = _relay_dir()
    base = Path(relay) if relay else Path("relay")
    return base / "confinement" / "path-grants.json"


def get_grant_store() -> GrantStore:
    """Return the process-wide GrantStore.

    Rebind guard (T1-c CQ finding 2 -- the audit-log cached-forever bug class):
    a first call BEFORE the relay dir binds would otherwise bake the CWD-relative
    fallback path into the singleton for the life of the process. So the unbound
    state is never final: if the cached store was constructed pre-bind and the
    relay dir is truthy NOW, the store is re-constructed against the real
    project file (logged). Pre-bind session grants are discarded with it -- by
    the startup order no stream (and therefore no grant) exists pre-bind, and a
    logged swap beats a silently wrong persistence path.
    """
    global _store, _bound_to_relay
    with _lock:
        if _store is not None and not _bound_to_relay and _relay_dir():
            logger.warning(
                "confinement grant store: relay dir bound after first use -- "
                "rebinding project-grant file from the CWD fallback to the relay dir"
            )
            _store = None
        if _store is None:
            _store = GrantStore(project_file=_resolve_project_file())
            _bound_to_relay = bool(_relay_dir())
        return _store


def _reset_for_tests() -> None:
    """Drop the cached singleton so a fresh test starts from an empty store.
    Test-only hook -- never called on the live path."""
    global _store, _bound_to_relay
    with _lock:
        _store = None
        _bound_to_relay = False
