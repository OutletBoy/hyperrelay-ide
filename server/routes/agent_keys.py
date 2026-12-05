"""The saved-key routes (settingslift S4). Thin: validate -> api_key_store.

    GET  /api/agents/keys           every saved key: name, provider, preview,
                                    the models that use it, the last check.
    POST /api/agents/keys/add       {provider, name, api_key}   409 names a duplicate
    POST /api/agents/keys/rename    {id, name}
    POST /api/agents/keys/replace   {id, api_key}               the models move with it
    POST /api/agents/keys/remove    {id}                        models using it lose it
    POST /api/agents/keys/check     {id}   asks the provider for its model list;
                                    ALWAYS 200 with {ok, kind, reason} so a failure
                                    is shown in words, never read as success
    POST /api/agents/share-key      {to_agent_id, key_id | from_agent_id [, vertex_project]}
                                    copies a key into a model ON THE SERVER; a
                                    changed key clears the model's Google Cloud
                                    project unless the same request names one

keypool-b1: GET lists each key pool as ONE entry (``kind: "pool"``); a pool's
id sent to rename / replace / remove / check is refused in words (pools have
their own routes, server/routes/agent_key_pools.py); share-key with a pool's id,
or from a model on a pool, gives the model the pool, never its key.

The security ruling (plan, S4/S5 build input): no response here -- or
anywhere -- carries a saved key. ``GET /api/agents/key`` (which returned one in
full for the legacy key-sharing form) is removed; ``share-key`` replaces it.
tests/settings_redesign/test_api_keys.py sweeps every Settings GET for a key.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from server import api_key_store as store
from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, read_json_body
from server.routes.name_cap import refuse_long_names

# No key route needs more than a name and one key (at most MAX_KEY
# characters); anything bigger is refused before it is read.
MAX_BODY = 64 * 1024
# An oversized body up to this size is read and thrown away before the 413,
# so the client is not reset mid-send (Windows resets a socket closed with
# unread data, and the client then never sees the answer).
DRAIN_LIMIT = 1024 * 1024

_POSTS = {
    "/api/agents/keys/add": "add",
    "/api/agents/keys/rename": "rename",
    "/api/agents/keys/replace": "replace",
    "/api/agents/keys/remove": "remove",
    "/api/agents/keys/check": "check",
    "/api/agents/share-key": "share",
}


def _am():
    return state.get_agent_manager(state.relay_dir)


def handle_get(handler, path, query) -> bool:
    if path.rstrip("/") != "/api/agents/keys":
        return False
    try:
        send_json_response(handler, {"keys": store.list_keys(_am()), "key_prefixes": store.KEY_PREFIXES})
    except Exception as exc:   # never echo: the message could hold roster text
        print("[agent_keys] list failed: %s" % type(exc).__name__)
        send_json_response(handler, {"ok": False, "error": "Could not read the saved keys."}, status=500)
    return True


def handle_post(handler, path) -> bool:
    action = _POSTS.get(path.split("?", 1)[0].rstrip("/"))
    if action is None:
        return False
    if _too_large(handler):
        return True
    body = read_json_body(handler)
    if body is None:
        return True   # read_json_body already answered 400
    if not isinstance(body, dict):
        send_json_response(handler, {"ok": False, "error": "Send a JSON object."}, status=400)
        return True
    try:
        status, payload = _kinded(action, body, *_run(action, body))
    except Exception as exc:
        print("[agent_keys] %s failed: %s" % (action, type(exc).__name__))
        status, payload = 500, {"error": "Something went wrong. Nothing was changed."}
    if status != 200:
        payload.setdefault("ok", False)
    send_json_response(handler, payload, status=status)
    return True


def _too_large(handler) -> bool:
    """Answer 413 for a body over MAX_BODY, never parsing it. A body up to
    DRAIN_LIMIT is read in chunks and discarded first; the connection is
    closed after the answer either way."""
    try:
        length = int(handler.headers.get("Content-Length", 0) or 0)
    except (TypeError, ValueError):
        length = 0
    if length <= MAX_BODY:
        return False
    if length <= DRAIN_LIMIT:
        left = length
        try:
            while left > 0:
                chunk = handler.rfile.read(min(left, 64 * 1024))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass
    handler.close_connection = True
    send_json_response(handler, {"ok": False, "error": "That request is too large. A key is never "
                                 "that long -- paste only the key."}, status=413)
    return True


def _kinded(action, body, status, payload):
    """Every 400 on ``api_key`` says whose fault it was (keypool-b2b fix round
    2; the kinds are agent_key_pools.REFUSAL_KINDS). api_key_store refuses a
    key on add for its format only, and on replace for its format or because
    another provider's prefix names it (api_key_store.py add_key /
    replace_key; test_keypool_routes.py pins that count). A paste that is not
    a key is "malformed", which no setup step fixes, so the page opens no
    guide; a replacement from another provider is "wrong_provider"."""
    if status != 400 or not isinstance(payload, dict) or payload.get("field") != "api_key" or "kind" in payload:
        return status, payload
    from server.key_pool_store import key_problem
    if action == "replace" and not key_problem(body.get("api_key")):
        payload["kind"] = "wrong_provider"
    else:
        payload["kind"] = "malformed"
    return status, payload


def _is_pool(am, key_id) -> bool:
    """keypool-b1: a pool is one entry of the key list; its id is never a key's."""
    from server.key_pool_store import find_pool
    with store._LOCK:
        return find_pool(store._fresh(am), key_id) is not None


def _run(action, body):
    am = _am()
    if action in ("rename", "replace", "remove", "check") and _is_pool(am, body.get("id")):
        from server.key_pool_store import NOT_A_KEY
        return 400, {"error": NOT_A_KEY}
    refused = refuse_long_names(body, "name") if action in ("add", "rename") else None
    if refused:   # modelname-b: refused in words, never cut
        return refused
    if action == "add":
        return store.add_key(am, body.get("provider"), body.get("name"), body.get("api_key"))
    if action == "rename":
        return store.rename_key(am, body.get("id"), body.get("name"))
    if action == "replace":
        return store.replace_key(am, body.get("id"), body.get("api_key"))
    if action == "remove":
        return store.remove_key(am, body.get("id"))
    if action == "share":
        # argonglobal-b: the project rides only when the page sent one ("" clears it)
        paired = {"vertex_project": body["vertex_project"]} if "vertex_project" in body else {}
        return store.share_key(am, str(body.get("to_agent_id") or ""), str(body.get("key_id") or ""),
                               str(body.get("from_agent_id") or ""), **paired)
    return _check(am, str(body.get("id") or ""))


def _check(am, key_id):
    found = store.key_for_check(am, key_id)
    if not found:
        return 404, {"error": "That key is no longer saved."}
    entry, record = found
    try:
        from server.engine_rebuild import key_plan_facts
        relay_dir = getattr(am, "relay_dir", None) or state.relay_dir
        raw = record.get("api_key", "") if isinstance(record, dict) else ""
        if raw:
            key_plan_facts.forget_key(raw, relay_dir=relay_dir)
        else:
            key_plan_facts.forget_fingerprint(key_id, relay_dir=relay_dir)
    except Exception:  # noqa: BLE001 -- Check key still answers even if forget fails
        pass
    if record is None:   # an Azure key no model gives an address yet: ask nobody
        result = {"ok": False, "kind": "needs_address", "detail": "", "reason": store.AZURE_NO_ADDRESS}
    else:
        result = asyncio.run(check_record(record, entry["provider_label"]))
    kept = store.record_check(am, key_id, result)
    if not kept:   # removed or replaced in another window while it was checked
        return 404, {"error": "That key is no longer saved."}
    result["id"] = key_id
    result["at"] = kept["at"]   # the page keeps the newer of its own answer and the server's
    result["seq"] = kept["seq"]
    return 200, result


async def check_record(record, label):
    """Ask the provider for its model list with the record's key; write the
    model-list cache on success (the same write the refresh route makes)."""
    from server.engine_rebuild.capabilities import key_check
    from server.engine_rebuild.capabilities.adapters import ADAPTERS
    from server.engine_rebuild.capabilities.cache_writer import write_models
    from server.routes.agent_key_detect import _adapter_key_for_record

    raw = record.get("api_key", "")
    adapter = _adapter_key_for_record(record)
    discover = ADAPTERS.get(adapter) if adapter else None
    if discover is None:   # no checker for this kind: "unsupported", which no setup step fixes
        return {"ok": False, "kind": "unsupported", "detail": "",
                "reason": "HyperRelay cannot check this kind of key yet." + key_check.NOT_REFRESHED}
    try:
        models = await discover(raw, record.get("base_url", "") or "")
    except Exception as exc:
        return key_check.classify_exception(exc, label, raw)
    write_models(models, relay_dir=state.relay_dir, fetched_at=datetime.now(timezone.utc).isoformat())
    return key_check.success(label, len(models))
