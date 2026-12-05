"""
oneengine-a -- the new engine is the only engine a person can reach.

The old engine (server/engine/) is closed. Every route that used to start or
resume one of its turns, and the legacy V1 send routes beside it, now answer
one plain refusal instead of running anything. The page shows its `error`
text as is, so the words below are what the person reads.

Also here: the stored engine setting. `feature_flags.engine_mode` from any
past version ('stable', 'v1', 'v2', garbage) is read as the new engine and
rewritten once, so an old settings file loads without error and never sends
anywhere else.

Plan: docs/PLANS/rebuild-engine/2026-10-29-oneengine-the-new-engine-is-the-only-engine.md
Guide: docs/Master-Project-Guide/rebuild/backend/chat-io.md (One engine)
"""

from __future__ import annotations

import json

ONE_ENGINE = "rebuild"

OLD_ENGINE_REMOVED = (
    "The old engine is removed; this chat runs on the new engine. "
    "Reload the page and send your message again."
)

# Heartbeat ran each beat as a turn of the old engine (its route handler,
# in-process). It has no new-engine twin yet; until oneengine-remove moves it,
# starting it is refused in these words (a running beat ended with the restart).
HEARTBEAT_ON_OLD_ENGINE = (
    "Heartbeat ran on the old engine, which is removed. It is off until it "
    "moves to the new engine; your chats still run on the new engine."
)

# Every route that ran a turn on the old engine or the legacy V1 path. The
# owning modules (agents_chat.py, external_ai.py, this module for the relay
# trigger) answer each with refuse(); tests/test_oneengine_routes.py walks
# this tuple, so a route added here is proven refused by the same test.
OLD_ENGINE_ROUTES = (
    "/api/agent/v1/chat",
    "/api/agent/v1/approve",
    "/api/external_ai",
    "/api/external_ai/stream",
    "/api/relay/trigger",
    "/api/relay/trigger/stream",
)

# The relay trigger rows used to fall through to server.py, which handed them
# to the old engine's route handler. Registered in server/routes/__init__.py
# ahead of the generic /api/relay/ row so they never get that far.
_RELAY_TRIGGER_ROUTES = ("/api/relay/trigger", "/api/relay/trigger/stream")


def refusal_body(route: str, words: str = OLD_ENGINE_REMOVED) -> dict:
    """The JSON a refused old-engine route answers with."""
    return {
        "ok": False,
        "error": words,
        "message": words,
        "code": "old_engine_removed",
        "route": route,
        "engine": ONE_ENGINE,
    }


def _drain_body(handler) -> None:
    """Read the request body so the connection is left clean for the next request."""
    try:
        length = int(handler.headers.get("Content-Length", 0) or 0)
    except (TypeError, ValueError, AttributeError):
        length = 0
    if length > 0:
        try:
            handler.rfile.read(length)
        except Exception:
            pass


def refuse(handler, route: str, words: str = OLD_ENGINE_REMOVED) -> bool:
    """Answer *route* with the plain refusal (410 Gone). Always returns True (handled)."""
    _drain_body(handler)
    payload = json.dumps(refusal_body(route, words)).encode("utf-8")
    handler.send_response(410)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)
    return True


def handle_get(handler, path, query):
    return False


def handle_post(handler, path):
    """The relay trigger routes: refused. Anything else falls through."""
    route = (path or "").split("?", 1)[0]
    if route in _RELAY_TRIGGER_ROUTES:
        return refuse(handler, route)
    return False


def one_engine_flag(config) -> bool:
    """Set a stored engine setting from any past version to the one engine.

    Returns True when *config* was changed (the caller writes it back once).
    A missing setting, or a config with no feature_flags, is left alone: the
    page and the server already treat "missing" as the new engine.
    """
    if not isinstance(config, dict):
        return False
    flags = config.get("feature_flags")
    if not isinstance(flags, dict) or "engine_mode" not in flags:
        return False
    if flags.get("engine_mode") == ONE_ENGINE:
        return False
    flags["engine_mode"] = ONE_ENGINE
    return True


def write_back_once(config_path, config, write) -> None:
    """Write *config* (already set to the one engine) back to *config_path*.

    *write* is the caller's trusted JSON writer (settings.py passes
    write_json_trusted). The write is atomic, so a second device reading at the
    same moment never sees a truncated file, and a failed write is logged and
    swallowed: the read still serves the corrected config and the next page
    load tries again.
    """
    try:
        write(config_path, config, atomic=True, indent=2)
    except Exception as e:  # a full disk or a locked file must not fail the read
        print(f"[settings] engine setting rewrite failed, serving the new engine anyway: {e}")
