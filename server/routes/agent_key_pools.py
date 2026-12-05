"""The key-pool routes (keypool-b1). Thin: validate -> key_pool_store.

    GET    /api/key-pools                       {pools, terms, max_keys}
    POST   /api/key-pools/create    {name, api_key, terms_accepted: true
                                     [, key_name, vertex_project, provider]}
    POST   /api/key-pools/add-key   {pool_id, api_key [, key_name, vertex_project]}
    POST   /api/key-pools/rename    {pool_id, name [, member_id]}
    POST   /api/key-pools/reorder   {pool_id, member_ids: [...]}
    POST   /api/key-pools/check     {pool_id, member_id}   ALWAYS 200 with {ok, kind, reason}
    POST   /api/key-pools/models    {pool_id}              the live model list
    DELETE /api/key-pools/<pool_id>                        refused while a model uses it
    DELETE /api/key-pools/<pool_id>/keys/<member_id>

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b1-the-pool-as-a-saved-key.md
(item 4, folds 6, 7 and 9). Its own prefix, never under /api/agents/keys
(fold 7). Every write answers with the pool's new ``version`` so a page on
another device can refresh; the last write wins.

The FIRST key of a new pool picks the provider through the add flow's
detector (it is probed on every provider its shape allows). Keys 2..N go
through keypool-a's provider-limited probe only, so they are never sent to
an unrelated provider. Check now and the live model list ask the provider at
most once a minute per key and per pool (fold 9). No answer carries a key.
"""
from __future__ import annotations

import asyncio
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from server import api_key_store as keys
from server import key_pool_store as pools
from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, read_json_body
from server.routes.agent_keys import _too_large
from server.routes.name_cap import refuse_long_names

PREFIX = "/api/key-pools"
CACHE_S = 60.0

# Why a key was turned down, sent as ``kind`` beside EVERY 400 on ``field:
# "api_key"`` here and in agent_keys.py (keypool-b2b fix rounds 1-2). The first
# two are the key's own fault, so the page opens that provider's setup guide
# at "make a key"; the PASSING ones -- the provider did not answer, HyperRelay
# cannot check or pool that provider's keys yet, or the paste is not a key
# (empty, not text, too long) -- no setup step fixes, so the page opens
# nothing. Closed set: the page's KEY_REFUSALS / PASSING_REFUSALS
# (provider-guide-data.js) are held to it by test_provider_guide.py; a 400 on
# api_key without a kind fails test_keypool_routes.py's source scan.
REFUSAL_KINDS = ("refused", "wrong_provider", "no_answer", "unsupported", "malformed")
PASSING_KINDS = ("no_answer", "unsupported", "malformed")
DEFINITE_NO = (400, 401, 403)   # a provider's own "this key is not mine"

_POSTS = {
    PREFIX + "/create": "create",
    PREFIX + "/add-key": "add",
    PREFIX + "/rename": "rename",
    PREFIX + "/reorder": "reorder",
    PREFIX + "/check": "check",
    PREFIX + "/models": "models",
}

_CACHE: Dict[Tuple[str, ...], Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
_clock = time.monotonic


def _am():
    return state.get_agent_manager(state.relay_dir)


# --------------------------------------------------- the provider calls
# Module-level so a test fakes each one; nothing else here reaches a network.

async def _detect(raw: str):
    from server.engine_rebuild.capabilities.detection import detect_provider_for_key
    return await detect_provider_for_key(raw)


async def _probe(raw: str, provider: str):
    from server.engine_rebuild.capabilities.detection import probe_for_provider
    return await probe_for_provider(raw, provider)


async def _live(provider: str, records: list, on_discovered=None):
    from server.engine_rebuild.capabilities import roster_listing
    return await roster_listing.list_live_models(provider, records, on_discovered=on_discovered)


def _cached(key: Tuple[str, ...]) -> Optional[Dict[str, Any]]:
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        return dict(hit[1]) if hit and _clock() - hit[0] < CACHE_S else None


def _keep(key: Tuple[str, ...], payload: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (_clock(), dict(payload))


def _forget(key: Tuple[str, ...]) -> None:
    with _CACHE_LOCK:
        _CACHE.pop(key, None)


def _forget_pool(pool_id: str) -> None:
    """Every answer kept for one pool -- its keys' Check now and its model
    list (keys are ``(what, pool_id, ...)``) -- once the pool is deleted
    (keypool-b2b, b1 nit 2)."""
    with _CACHE_LOCK:
        for key in [k for k in _CACHE if len(k) > 1 and k[1] == pool_id]:
            del _CACHE[key]


# ------------------------------------------------------------ the words

def _label(provider: str) -> str:
    from server.engine_rebuild.capabilities.detection import store_provider
    return keys.provider_label(store_provider(provider))


def _poolable_labels() -> str:
    from server.engine_rebuild.capabilities.detection import DETECTION_TABLE
    labels = list(dict.fromkeys(_label(r.provider) for r in DETECTION_TABLE))
    return pools._names(labels)


def _sibling(provider: str) -> str:
    """The other API of the same provider family (Google AI Studio <->
    Google Vertex AI), read from the detection table; ``""`` when none."""
    from server.engine_rebuild.capabilities.detection import DETECTION_TABLE, row_for
    row = row_for(provider)
    if row is None or not row.family:
        return ""
    kin = [r.provider for r in DETECTION_TABLE if r.family == row.family and r.provider != row.provider]
    return _label(kin[0]) if kin else ""


def _not_accepted(provider: str, pool_name: str = "") -> str:
    label = _label(provider)
    head = "%s did not accept this key, so %s." % (
        label, "it was not added to %s" % pool_name if pool_name else "the pool was not made")
    sibling = _sibling(provider)
    if sibling:
        return head + " If it is a %s key, add it to a pool of %s keys instead." % (sibling, sibling)
    return head + " Check it was copied whole, or make a new key."


def _labels(providers) -> str:
    return pools._names(list(dict.fromkeys(_label(p) for p in providers)))


def _no_answer(*providers: str) -> Tuple[str, str]:
    return ("%s did not answer, so the key could not be checked. Nothing was saved. Try again in a minute."
            % _labels(providers)), "no_answer"


def _at_limit(provider: str) -> str:
    return "%s says this key is at its limit right now. It is used once the limit lifts." % _label(provider)


Refusal = Optional[Tuple[str, str]]   # (the words, a REFUSAL_KINDS kind), or None: accepted
FirstKey = Tuple[str, Refusal, str]   # (store provider, refusal, note)


def _unsupported(name: Any) -> Tuple[str, str]:
    return "HyperRelay cannot make a pool of %s keys yet." % str(name).strip()[:40], "unsupported"


def _first_provider(raw: str, hint: Any) -> FirstKey:
    """(store provider, refusal, note) for a new pool's first key, through
    the add flow's detector. ``hint``: the provider the person chose (an
    AIza key may work on both Google APIs). The detector never raises on a
    network error -- it reports status 0 -- so the verdict is read from the
    statuses (keypool-b2b fix round 2): only a definite no is ``refused``."""
    from server.engine_rebuild.capabilities.detection import row_for, store_provider
    try:
        result = asyncio.run(_detect(raw))
    except Exception as exc:   # noqa: BLE001 -- never a crash, never the message
        print("[agent_key_pools] detect failed: %s" % type(exc).__name__)
        return "", ("HyperRelay could not check this key just now. Nothing was saved. "
                    "Try again in a minute.", "no_answer"), ""
    statuses = getattr(result, "statuses", None) or {}
    found = getattr(result, "provider", None)
    if isinstance(hint, str) and hint.strip():
        row = row_for(hint)
        if row is None:
            return "", _unsupported(hint), ""
        return _chosen_verdict(row.provider, statuses.get(row.provider), found)
    if found:
        if row_for(found) is None:
            return "", _unsupported(found), ""
        return store_provider(found), None, ""
    return _unfound_verdict(statuses)


def _chosen_verdict(provider: str, code: Any, found: Optional[str]) -> FirstKey:
    """The person chose ``provider``; ``code`` is its answer (None: the key's
    shape ruled it out, so it was not asked)."""
    from server.engine_rebuild.capabilities.detection import store_provider
    if code == 200:
        return store_provider(provider), None, ""
    if code == 429:   # a real key at its limit: kept, as keys 2..N are
        return store_provider(provider), None, _at_limit(provider)
    if code is not None and code not in DEFINITE_NO:   # 0 (no network), 5xx, anything unclear
        return "", _no_answer(provider), ""
    if found:
        return "", ("This key works with %s, not %s. Make the pool for %s, or paste a %s key."
                    % (_label(found), _label(provider), _label(found), _label(provider)),
                    "wrong_provider"), ""
    return "", (_not_accepted(provider), "refused"), ""


def _unfound_verdict(statuses: Dict[str, Any]) -> FirstKey:
    """No provider took the key: refused only when EVERY provider asked said
    a definite no. One at its limit takes it with the note; two at their
    limit, or any that did not answer, is ``no_answer`` -- never a guess."""
    from server.engine_rebuild.capabilities.detection import row_for, store_provider
    limited = [p for p, code in statuses.items() if code == 429]
    unclear = [p for p, code in statuses.items() if code not in DEFINITE_NO and code not in (200, 429)]
    if len(limited) == 1 and row_for(limited[0]) is not None:
        return store_provider(limited[0]), None, _at_limit(limited[0])
    if limited:
        return "", ("This key is at its limit right now with %s, so HyperRelay could not tell which "
                    "provider it is from. Nothing was saved. Try again once the limit lifts."
                    % _labels(limited), "no_answer"), ""
    if unclear:
        return "", _no_answer(*unclear), ""
    return "", ("HyperRelay could not tell which provider this key is from, so it cannot start a "
                "pool with it. Check the key was copied whole. Pools work with keys from %s."
                % _poolable_labels(), "refused"), ""


def _more_key_verdict(raw: str, provider: str, pool_name: str) -> Tuple[Refusal, str]:
    """(refusal, note) for keys 2..N: keypool-a's probe, limited to the
    pool's own provider."""
    try:
        probe = asyncio.run(_probe(raw, provider))
    except Exception as exc:   # noqa: BLE001
        print("[agent_key_pools] probe failed: %s" % type(exc).__name__)
        return _no_answer(provider), ""
    if not probe.known:
        return ("HyperRelay cannot check %s keys yet, so it cannot add keys to %s." % (
            _label(provider), pool_name), "unsupported"), ""
    if probe.looks_like:
        named = " or ".join(dict.fromkeys(_label(p) for p in probe.looks_like))
        return ("This looks like %s key; %s is a pool of %s keys." % (
            keys._with_article(named), pool_name, _label(provider)), "wrong_provider"), ""
    if probe.ok:
        return None, ""
    if probe.status == 429:
        return None, _at_limit(provider)
    if probe.status in (400, 401, 403):
        return (_not_accepted(provider, pool_name), "refused"), ""
    return _no_answer(provider), ""


# ------------------------------------------------------------- the routes

def handle_get(handler, path, query) -> bool:
    if path.split("?", 1)[0].rstrip("/") != PREFIX:
        return False
    try:
        send_json_response(handler, {"pools": _views(_am()), "terms": pools.TERMS_NOTICE,
                                     "max_keys": pools.MAX_MEMBERS})
    except Exception as exc:   # never echo: the message could hold roster text
        print("[agent_key_pools] list failed: %s" % type(exc).__name__)
        send_json_response(handler, {"ok": False, "error": "Could not read the key pools."}, status=500)
    return True


def _views(am) -> list:
    """Every pool as a page sees it, each key with its live state: ready,
    resting until a time, or on the hour wait (keypool-a's state)."""
    with keys._LOCK:
        roster = keys._fresh(am)
        views = pools.public_pools(roster)
    relay_dir = getattr(am, "relay_dir", None) or state.relay_dir
    snap_for = None
    if relay_dir and views:
        from server.engine_rebuild.key_pool_state import state_for
        snap_for = state_for(relay_dir)
    for view in views:
        ids = [m["id"] for m in view["members"]]
        snap = snap_for.snapshot(view["id"], ids) if snap_for else {}
        current = snap_for.current_of(view["id"], ids) if snap_for else None
        for member in view["members"]:
            member["state"] = snap.get(member["id"]) or {"kind": "", "streak": 0, "ready_at": None,
                                                         "hour_wait": False}
            member["current"] = member["id"] == current
    return views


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
    try:   # modelname-b: a name past the cap is refused in words before anything else
        status, payload = (refuse_long_names(body, *_NAME_FIELDS.get(action, ()))
                           or _ACTIONS[action](_am(), body))
    except Exception as exc:
        print("[agent_key_pools] %s failed: %s" % (action, type(exc).__name__))
        status, payload = 500, {"error": "Something went wrong. Nothing was changed."}
    if status != 200:
        payload.setdefault("ok", False)
    send_json_response(handler, payload, status=status)
    return True


def handle_delete(handler, path) -> bool:
    clean = path.split("?", 1)[0].rstrip("/")
    if not clean.startswith(PREFIX + "/"):
        return False
    parts = [urllib.parse.unquote(p) for p in clean[len(PREFIX) + 1:].split("/")]
    try:
        if len(parts) == 1 and parts[0]:
            status, payload = pools.delete_pool(_am(), parts[0])
            if status == 200:   # a deleted pool leaves no answer to be served from (by
                _forget_pool(payload["deleted"])   # its stored id: the address may carry spaces)
        elif len(parts) == 3 and parts[0] and parts[1] == "keys" and parts[2]:
            status, payload = pools.remove_member(_am(), parts[0], parts[2])
            if status == 200:   # a key added back later is checked fresh
                _forget(("check", parts[0], parts[2]))
        else:
            return False
    except Exception as exc:
        print("[agent_key_pools] delete failed: %s" % type(exc).__name__)
        status, payload = 500, {"error": "Something went wrong. Nothing was changed."}
    if status != 200:
        payload.setdefault("ok", False)
    send_json_response(handler, payload, status=status)
    return True


def _text(body: Dict[str, Any], name: str) -> str:
    value = body.get(name)
    return value.strip() if isinstance(value, str) else ""


def _create(am, body):
    if body.get("terms_accepted") is not True:
        return 400, {"error": pools.NO_TERMS, "field": "terms_accepted"}
    name = pools.clean_pool_name(body.get("name"))
    if not name:
        return 400, {"error": "Give the pool a name, like Work Google.", "field": "name"}
    problem = pools.key_problem(body.get("api_key"))
    if problem:
        return 400, {"error": problem, "field": "api_key", "kind": "malformed"}
    raw = body["api_key"].strip()
    with keys._LOCK:   # refuse what needs no call before any call
        roster = keys._fresh(am)
        refusal = pools.precheck_new_pool(roster, name)
        dup = pools.precheck_new_key(roster, raw)
    if refusal:
        return 400, {"error": refusal, "field": "name"}
    if dup:
        return 409, {"error": dup, "field": "api_key"}
    provider, refused, note = _first_provider(raw, body.get("provider"))
    if refused:
        return 400, {"error": refused[0], "field": "api_key", "kind": refused[1]}
    project, bad = pools.clean_member_project(provider, body.get("vertex_project"))
    if bad:
        return 400, {"error": bad, "field": "vertex_project"}
    return _with_note(pools.create_pool(am, name, provider, raw, body.get("key_name"), project), note)


def _with_note(answer: Tuple[int, Dict[str, Any]], note: str) -> Tuple[int, Dict[str, Any]]:
    """A saved key's answer with ``note`` (at its limit) beside the store's own."""
    status, payload = answer
    if status == 200 and note:
        payload["note"] = (payload["note"] + " " + note) if payload.get("note") else note
    return status, payload


def _add(am, body):
    pool_id = _text(body, "pool_id")
    problem = pools.key_problem(body.get("api_key"))
    if problem:
        return 400, {"error": problem, "field": "api_key", "kind": "malformed"}
    raw = body["api_key"].strip()
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = pools.find_pool(roster, pool_id)
        if pool is None:
            return 404, {"error": pools.POOL_GONE}
        dup = pools.precheck_new_key(roster, raw, pool)
        provider, name = pools._store_provider(pool.get("provider")), pools.pool_label(pool)
    if dup:
        return 409, {"error": dup, "field": "api_key"}
    project, bad = pools.clean_member_project(provider, body.get("vertex_project"))
    if bad:
        return 400, {"error": bad, "field": "vertex_project"}
    refused, note = _more_key_verdict(raw, provider, name)
    if refused:
        return 400, {"error": refused[0], "field": "api_key", "kind": refused[1]}
    return _with_note(pools.add_member(am, pool_id, raw, body.get("key_name"), project), note)


def _rename(am, body):
    return pools.rename(am, _text(body, "pool_id"), body.get("name"), _text(body, "member_id"))


def _reorder(am, body):
    return pools.reorder(am, _text(body, "pool_id"), body.get("member_ids"))


_CHECK_WORDS = {
    "ok": "This key works with %s.",
    "refused": "%s did not accept this key. Check it was copied whole, or make a new one.",
    "rate": "%s says this key is at its limit right now. It is used again once the limit lifts.",
    "no_answer": "%s did not answer. Try again in a minute.",
    "unknown": "HyperRelay cannot check %s keys yet.",
}


def _check_kind(probe) -> str:
    if not probe.known:
        return "unknown"
    if probe.ok:
        return "ok"
    if probe.status == 429:
        return "rate"
    return "refused" if probe.status in (400, 401, 403) else "no_answer"


def _check(am, body):
    pool_id, member_id = _text(body, "pool_id"), _text(body, "member_id")
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = pools.find_pool(roster, pool_id)
        if pool is None:
            return 404, {"error": pools.POOL_GONE}
        member = pools._member(pool, member_id)
        if member is None:
            return 404, pools._member_gone(pool)
        raw, provider = pools._raw(member), pools._store_provider(pool.get("provider"))
    relay_dir = getattr(am, "relay_dir", None) or state.relay_dir
    try:
        from server.engine_rebuild import key_plan_facts
        key_plan_facts.forget_key(raw, relay_dir=relay_dir)
    except Exception as exc:  # noqa: BLE001 -- Check key answers even if forget fails
        print("[agent_key_pools] forget plan facts skipped: %s" % type(exc).__name__)
    hit = _cached(("check", pool_id, member_id))
    if hit:
        return 200, dict(hit, cached=True)
    try:
        kind = _check_kind(asyncio.run(_probe(raw, provider)))
    except Exception as exc:   # noqa: BLE001
        print("[agent_key_pools] check failed: %s" % type(exc).__name__)
        kind = "no_answer"
    kept = {"ok": kind == "ok", "kind": kind, "reason": _CHECK_WORDS[kind] % _label(provider),
            "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
    status, saved = pools.record_member_check(am, pool_id, member_id, kept)
    if status != 200:   # gone on another device while it was checked, or not saved
        return status, saved
    result = dict(kept, member_id=member_id, pool_id=pool_id, version=saved["version"])
    _keep(("check", pool_id, member_id), result)
    return 200, dict(result, cached=False)


def _models(am, body):
    pool_id = _text(body, "pool_id")
    relay_dir = getattr(am, "relay_dir", None) or state.relay_dir
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = pools.find_pool(roster, pool_id)
        if pool is None:
            return 404, {"error": pools.POOL_GONE}
        resolved = pools.resolve(roster, pool_id)
        member = pools.pick_member(roster, pool_id, relay_dir, ready_only=True)
    if isinstance(resolved, pools.PoolRefusal):
        return 200, {"ok": False, "pool_id": pool_id, "models": [], "reason": resolved.message}
    if member is None:
        return 200, {"ok": False, "pool_id": pool_id, "models": [], "reason": (
            "Every key in %s is resting after a limit, so its model list cannot be read just now. "
            "Try again in a few minutes." % resolved.name)}
    creds = [(m.api_key, m.vertex_project) for m in resolved.members if m.api_key]

    def _with_plan_marks(payload_dict, *, cached_flag: bool):
        out = dict(payload_dict, cached=cached_flag)
        if isinstance(out.get("models"), list):
            try:
                from server.engine_rebuild import key_plan_facts
                out["models"] = key_plan_facts.mark_model_rows(
                    out["models"], resolved.provider, creds, relay_dir=relay_dir,
                )
            except Exception:  # noqa: BLE001 -- unreadable facts leave list unmarked
                out["models"] = [dict(r) if isinstance(r, dict) else r for r in out["models"]]
        return out

    hit = _cached(("models", pool_id))
    if hit:
        return 200, _with_plan_marks(hit, cached_flag=True)
    record = {"id": pool_id, "provider": resolved.provider, "model": "", "base_url": "",
              "api_key": member.api_key, "vertex_project": member.vertex_project, "enabled": False}
    fetched_at = datetime.now(timezone.utc).isoformat()

    def _cache(models):
        from server.engine_rebuild.capabilities.cache_writer import write_models
        write_models(models, relay_dir=state.relay_dir, fetched_at=fetched_at)

    payload = asyncio.run(_live(resolved.provider, [record], on_discovered=_cache))
    result = dict(payload, ok=bool(payload.get("live")), pool_id=pool_id)
    if result["ok"]:
        _keep(("models", pool_id), result)
    return 200, _with_plan_marks(result, cached_flag=False)


_NAME_FIELDS = {"create": ("name", "key_name"), "add": ("key_name",), "rename": ("name",)}
_ACTIONS = {"create": _create, "add": _add, "rename": _rename, "reorder": _reorder,
            "check": _check, "models": _models}
