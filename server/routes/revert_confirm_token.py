"""
Confirm-token registry for the Rebuild engine's revert preview/execute flow.

A confirm-token is a single-use, session-scoped opaque string issued by
``POST /api/engine-rebuild/revert/preview`` and consumed by
``POST /api/engine-rebuild/revert/execute``. It binds a user's preview
approval to the exact request shape and the exact session that approved
it, so a token leaked to another session or replayed against a tampered
body cannot land an unintended revert.

Storage shape: token-keyed ``dict[str, dict]`` (Path X per Sprint 12
Wave 1A Task 1A-3 dispatch). Each entry carries ``issued_at`` (epoch
seconds), ``payload`` (the body fields the preview approved), and
``session_id`` (defense-in-depth). Lookup by token is O(1); single-use
semantics are a pop on consume.

Lifetime is process-local. The TTL window is 30 seconds (Section 7.7);
expired entries are GC'd lazily on every issue/consume call rather than
via a background timer. A process restart invalidates all live tokens.

This module is consumed by ``server/routes/engine_rebuild_revert.py``
only. The route module retains the body-binding equality check (which
fields constitute a "matching" preview-vs-execute pair) because the
field set is the route's contract; this module knows only the
token/session identity dimension.
"""

from __future__ import annotations

import secrets
import time


# Public TTL constant. Underscore-prefixed alias preserved for any caller
# that already references the module-internal name; new call sites should
# prefer the unprefixed form.
CONFIRM_TOKEN_TTL_SECONDS = 30
_CONFIRM_TOKEN_TTL_SECONDS = CONFIRM_TOKEN_TTL_SECONDS

# Token registry. Keys are tokens; values are entry dicts with keys
# {"issued_at": float, "payload": dict, "session_id": str}.
# Module-private: external callers use issue_confirm_token /
# consume_confirm_token (and the diagnostic clear/inspect helpers below).
_TOKENS: dict[str, dict] = {}


def _purge_expired_tokens(now: float | None = None) -> None:
    """Drop registry entries older than the TTL window.

    Lazy GC: invoked from issue_confirm_token and consume_confirm_token
    so the registry never grows unboundedly without a background timer.
    Tests pin ``now`` to make TTL behavior deterministic.
    """
    threshold = (now if now is not None else time.time()) - CONFIRM_TOKEN_TTL_SECONDS
    stale = [tok for tok, entry in _TOKENS.items() if entry["issued_at"] < threshold]
    for tok in stale:
        _TOKENS.pop(tok, None)


def issue_confirm_token(payload: dict, session_id: str) -> str:
    """Generate a fresh token bound to (payload, session_id) and store it.

    Returns the opaque token string the caller hands to the client. The
    payload is shallow-copied so a later mutation of the caller's dict
    does not retroactively alter what we approved.

    Token entropy: ``secrets.token_urlsafe(24)`` -> 192 bits of randomness,
    URL-safe characters; sufficient against a guessing adversary within
    the 30-second TTL window.
    """
    _purge_expired_tokens()
    token = secrets.token_urlsafe(24)
    _TOKENS[token] = {
        "issued_at": time.time(),
        "payload": dict(payload),
        "session_id": session_id,
    }
    return token


def consume_confirm_token(token: str, session_id: str) -> dict | None:
    """Pop a token from the registry and return its bound payload.

    Returns ``None`` if any of the following hold:
      - the token is not in the registry (never issued / already consumed
        / TTL-expired and purged);
      - the token's bound session_id does not match the caller's
        session_id (defense-in-depth against token leakage across
        sessions).

    On a match the entry is removed before the payload is returned, so
    a second consume call with the same token will see ``None``. This is
    the single-use property the spec mandates.
    """
    _purge_expired_tokens()
    entry = _TOKENS.pop(token, None)
    if entry is None or entry["session_id"] != session_id:
        return None
    return entry["payload"]


# ---------------------------------------------------------------------------
# Diagnostic helpers (test fixtures + introspection only; not part of the
# preview/execute hot path).
# ---------------------------------------------------------------------------


def _clear_registry() -> None:
    """Wipe the registry. Test fixtures use this for between-test isolation."""
    _TOKENS.clear()


def _registry_size() -> int:
    """Return the current registry entry count (post lazy GC if recently called)."""
    return len(_TOKENS)
