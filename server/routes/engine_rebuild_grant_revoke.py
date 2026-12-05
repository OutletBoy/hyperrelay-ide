"""POST /api/engine-rebuild/grants/revoke -- the validate-and-apply half.

Moved out of server/routes/engine_rebuild.py (permsafe-B R2, which touched the
revoke's error path) because that file is over the sec-9 size ceiling.
engine_rebuild.py re-exports both names, so its dispatch table, its approve
route (_VALID_GRANT_SCOPES) and every test keep addressing them there.
"""

import logging

from server.routes.handler_utils import is_save_refusal, save_refusal_body

_log = logging.getLogger(__name__)

# T1-e1 T2: the three grant scopes a scope-button click may carry. Validated at
# the route so a typo'd value is DROPPED + logged loudly (never silently applied,
# never turned into a deny) before it reaches the broker / accept branch.
_VALID_GRANT_SCOPES = frozenset({"once", "session", "project"})


def _apply_grant_revoke(data: dict) -> tuple[int, dict]:
    """Validate + apply a grant revocation. Pure (no HTTP handler) so tests
    exercise it directly. Revoke is the grant's mirror (lens 7): reach ->
    grant_store.revoke; egress -> egress.revoke_host. Bad input -> 400, stores
    untouched."""
    kind = (data or {}).get("kind")
    scope = (data or {}).get("scope")
    target = (data or {}).get("target")
    session_id = (data or {}).get("session_id", "")
    # isinstance guard FIRST (F2 fix): `x in frozenset` raises TypeError for any
    # unhashable x (list/dict) -- a malformed scope must hit the same clean 400,
    # never an unhandled 500.
    if (
        kind not in ("reach", "egress")
        or not isinstance(scope, str)
        or scope not in _VALID_GRANT_SCOPES
        or not target
    ):
        return 400, {
            "error": "invalid_revoke",
            "hint": (
                "kind must be 'reach' or 'egress', scope one of once|session|project, "
                "target a non-empty path (reach) or host (egress)."
            ),
        }
    try:
        if kind == "reach":
            from server.engine_rebuild.confinement.grant_singleton import get_grant_store
            get_grant_store().revoke(target, session_id, scope)
        else:  # egress
            from server.engine_rebuild.confinement.egress import host_grant_policy
            host_grant_policy().revoke_host(target, session_id=session_id, scope=scope)
    except Exception as exc:
        if is_save_refusal(exc):              # a running command changed the grant file
            return 409, save_refusal_body(exc)
        _log.warning("grant revoke failed (kind=%s scope=%s)", kind, scope, exc_info=True)
        return 500, {"error": "revoke_failed"}
    return 200, {"revoked": True, "kind": kind, "scope": scope, "target": target}
