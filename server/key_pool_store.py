"""Key pools: one saved, named list of keys from ONE provider, in the
person's order -- the read side (keypool-a1).

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-
rotation-in-the-engine.md. The Settings panel that makes and edits pools is
keypool-b; the send path that rotates through one is keypool-a2.

THE RECORD (the contract with keypool-b, fold 11). ``relay/roster.json`` holds
a top-level ``api_key_pools`` list beside ``api_keys``::

    {"id": "pool_...", "name": "Work Google", "provider": "google",
     "members": [{"name": "Work 1", "api_key": "<the key>",
                  "vertex_project": "<a Vertex key's own project>",
                  "paused": false, "created_at": "..."}]}

and a model record names its pool as ``"api_key_pool": "<pool id>"``. A
member is known by its key's FINGERPRINT (``api_key_store.fingerprint``),
recomputed from the key every time -- a stored id is never trusted. The
provider id is the saved-key store's (``google`` for AI Studio, ``vertex`` for
Google Cloud); a record in the detector's vocabulary is normalised by
``capabilities.detection.store_provider``.

Nothing here returns a key value except ``PoolMember.api_key``, which exists
for the server-side send and is hidden from ``repr``. Pool state (which key is
in use, which are resting) is NOT here: it lives in
``server/engine_rebuild/key_pool_state.py``, in its own file.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from server import api_key_store as keys

POOLS_FIELD = "api_key_pools"
AGENT_POOL_FIELD = "api_key_pool"


@dataclass(frozen=True)
class PoolMember:
    """One usable key of a pool. ``api_key`` never shows in ``repr``."""
    id: str
    name: str
    api_key: str = field(repr=False)
    vertex_project: str = ""


@dataclass(frozen=True)
class ResolvedPool:
    """A pool ready to send through: its usable keys, in order."""
    id: str
    name: str
    provider: str
    members: tuple[PoolMember, ...]


@dataclass(frozen=True)
class PoolRefusal:
    """Why a pool cannot be sent through, in words a person reads."""
    pool_id: str
    message: str


Resolution = Union[ResolvedPool, PoolRefusal]

GONE = ("The key pool this model uses is no longer saved. Add a key or a key pool "
        "to this model in Settings.")


def _store_provider(raw: Any) -> str:
    from server.engine_rebuild.capabilities.detection import store_provider
    return store_provider(raw)


def _pools(roster: Any) -> List[Dict[str, Any]]:
    pools = roster.get(POOLS_FIELD) if isinstance(roster, dict) else None
    return [p for p in pools if isinstance(p, dict)] if isinstance(pools, list) else []


def _members(pool: Dict[str, Any]) -> List[Dict[str, Any]]:
    members = pool.get("members")
    return [m for m in members if isinstance(m, dict)] if isinstance(members, list) else []


def _find(roster: Any, pool_id: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(pool_id, str) or not pool_id.strip():
        return None
    wanted = pool_id.strip()
    return next((p for p in _pools(roster) if p.get("id") == wanted), None)


def _raw(member: Dict[str, Any]) -> str:
    value = member.get("api_key")
    raw = value.strip() if isinstance(value, str) else ""
    return "" if raw == "Not set" else raw


def _project(member: Dict[str, Any]) -> Optional[str]:
    """The member's Google Cloud project, ``None`` when it has no usable one."""
    from server.engine_rebuild import vertex_url
    try:
        project = vertex_url.clean_project(member.get("vertex_project"))
    except vertex_url.VertexRouteError:
        return None
    return project or None


def pool_label(pool: Dict[str, Any]) -> str:
    name = " ".join(str(pool.get("name") or "").split())
    return name or "this key pool"


def resolve(roster: Any, pool_id: Any) -> Resolution:
    """The pool ``pool_id`` with its usable keys in order, or why not.

    A paused key, a key listed twice, a member with no key, and a Vertex key
    with no project are left out; when nothing is left the refusal says what
    to do. Never raises, whatever the record holds."""
    pool = _find(roster, pool_id)
    if pool is None:
        return PoolRefusal(str(pool_id or ""), GONE)
    pid, label = str(pool.get("id")), pool_label(pool)
    provider = _store_provider(pool.get("provider"))
    vertex = provider == "vertex"
    usable: List[PoolMember] = []
    seen: set = set()
    paused = no_project = 0
    for member in _members(pool):
        raw = _raw(member)
        if not raw:
            continue
        kid = keys.fingerprint(raw)
        if kid in seen:
            continue
        seen.add(kid)
        if member.get("paused") is True:
            paused += 1
            continue
        project = _project(member) if vertex else ""
        if project is None:
            no_project += 1
            continue
        name = " ".join(str(member.get("name") or "").split())[:keys.MAX_NAME]
        usable.append(PoolMember(kid, name or keys.preview(raw), raw, project))
    if usable:
        return ResolvedPool(pid, label, provider, tuple(usable))
    if no_project:
        return PoolRefusal(pid, "Every key in %s needs its Google Cloud project. Add the project "
                                "to a key in %s, or add a key to %s, in Settings." % (label, label, label))
    if paused:
        return PoolRefusal(pid, "Every key in %s is paused. Turn one back on, or add a key to %s, "
                                "in Settings." % (label, label))
    return PoolRefusal(pid, "%s has no keys yet. Add a key to %s in Settings." % (label, label))


def pool_id_of(agent: Any) -> str:
    """The pool a model record names, ``""`` when it names none."""
    value = agent.get(AGENT_POOL_FIELD) if isinstance(agent, dict) else None
    return value.strip() if isinstance(value, str) else ""


def resolve_for_agent(roster: Any, agent: Any) -> Optional[Resolution]:
    """``resolve`` for the pool a model record names; ``None`` when the
    record names no pool (a single-key model, unchanged)."""
    pool_id = pool_id_of(agent)
    return resolve(roster, pool_id) if pool_id else None


def public_pools(roster: Any) -> List[Dict[str, Any]]:
    """Every pool as a page may see it: names, previews, paused flags and
    counts -- never a key."""
    out = []
    for pool in _pools(roster):
        members = []
        for member in _members(pool):
            raw = _raw(member)
            if not raw:
                continue
            members.append({"id": keys.fingerprint(raw), "name": str(member.get("name") or ""),
                            "preview": keys.preview(raw), "paused": member.get("paused") is True,
                            "vertex_project": str(member.get("vertex_project") or ""),
                            "last_check": member.get("last_check") if isinstance(member.get("last_check"), dict)
                            else None})
        provider = _store_provider(pool.get("provider"))
        out.append({"id": str(pool.get("id") or ""), "name": pool_label(pool), "provider": provider,
                    "provider_label": keys.provider_label(provider), "count": len(members),
                    "members": members, "version": _version(pool),
                    "created_at": pool.get("created_at"), "terms_accepted_at": pool.get("terms_accepted_at"),
                    "used_by": [{"id": a.get("id"), "name": a.get("name") or a.get("id")}
                                for a in models_using(roster, str(pool.get("id") or ""))]})
    return out


def load_pool(am, pool_id: Any) -> Resolution:
    """``resolve`` against the roster on disk, re-read now (the same load and
    lock the saved-key store uses), so an edit from another device counts."""
    with keys._LOCK:
        return resolve(keys._fresh(am), pool_id)


# ===========================================================================
# keypool-b1: the pool as a saved key -- the fill, the strip and the writes.
# Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b1-the-pool-as-a-saved-key.md
# ===========================================================================

MAX_MEMBERS = 50   # a pool holds at most this many keys (the refusal names the limit)
MAX_POOLS = 50     # and a roster at most this many pools

TERMS_NOTICE = (
    "Each key in a pool is your own key from your own account. Using several keys to get past a "
    "provider's limits may break that provider's terms -- read them before you add keys. "
    "HyperRelay sends with one key at a time and moves to the next only when a key hits a limit.")
NO_TERMS = "Read the notice about using several keys and tick that you accept it, then make the pool."
POOL_GONE = "That key pool is no longer saved. Refresh the page to see the pools you have."
NOT_A_KEY = "That is a key pool, not a single key. Change it in the pool's own row."


def find_pool(roster: Any, pool_id: Any) -> Optional[Dict[str, Any]]:
    """The saved pool record named ``pool_id``, or ``None``."""
    return _find(roster, pool_id)


def member_ids(pool: Dict[str, Any]) -> List[str]:
    return [keys.fingerprint(_raw(m)) for m in _members(pool) if _raw(m)]


def pick_member(roster: Any, pool_id: Any, relay_dir: Optional[str],
                ready_only: bool = False) -> Optional[PoolMember]:
    """The key a non-stream reader uses now: the pool's current key while it
    is ready, else the next ready key after it (the stream's own order).
    ``ready_only``: ``None`` when every key is waiting (decision 4, the live
    model list); otherwise the current or first key. Read only -- it never
    moves the pool on -- and never raises."""
    res = resolve(roster, pool_id)
    if not isinstance(res, ResolvedPool):
        return None
    ids = [m.id for m in res.members]
    snap: Dict[str, Any] = {}
    cur = None
    if relay_dir:
        try:
            from server.engine_rebuild.key_pool_state import state_for
            state = state_for(relay_dir)
            snap, cur = state.snapshot(res.id, ids), state.current_of(res.id, ids)
        except Exception:   # noqa: BLE001 -- an unreadable state file: first key, never a crash
            snap, cur = {}, None
    start = ids.index(cur) + 1 if cur in ids else 0
    order = ([cur] if cur in ids else []) + ids[start:] + ids[:start]
    by_id = {m.id: m for m in res.members}
    ready = next((i for i in order if (snap.get(i) or {}).get("ready_at") is None), None)
    if ready:
        return by_id[ready]
    return None if ready_only else by_id[order[0]]


def fill_pool_keys(roster: Any, relay_dir: Optional[str]) -> None:
    """Fill every pool model's ``api_key`` IN MEMORY with its pool's key now
    (parent decision 1, fold 1), so every reader of a record's key works
    unchanged. A pool that cannot be used fills ``""``. Never raises."""
    agents = roster.get("agents") if isinstance(roster, dict) else None
    picked: Dict[str, str] = {}
    for agent in agents if isinstance(agents, list) else []:
        pid = pool_id_of(agent)
        if not pid:
            continue
        if pid not in picked:
            try:
                member = pick_member(roster, pid, relay_dir)
            except Exception:   # noqa: BLE001
                member = None
            picked[pid] = member.api_key if member else ""
        agent["api_key"] = picked[pid]


def strip_pool_keys(roster: Any) -> Any:
    """What is written to disk: a copy in which no pool model holds a key
    (fold 1). The live roster is never changed."""
    agents = roster.get("agents") if isinstance(roster, dict) else None
    if not isinstance(agents, list) or not any(pool_id_of(a) for a in agents):
        return roster
    out = dict(roster)
    out["agents"] = [dict(a, api_key="") if pool_id_of(a) else a for a in agents]
    return out


def pool_misfit(pool: Dict[str, Any], provider: str, model_name: str = "") -> Optional[str]:
    """Why a model on ``provider`` cannot use ``pool`` (a key works only with
    its own provider), or ``None`` when it can."""
    have, want = _store_provider(pool.get("provider")), _store_provider(provider)
    if not want or want == have:
        return None
    return "%s is a pool of %s keys; %s needs %s key." % (
        pool_label(pool), keys.provider_label(have), model_name or "this model",
        keys._with_article(keys.provider_label(want)))


def pool_holding(roster: Any, raw: str) -> Optional[Dict[str, Any]]:
    """The pool that already holds this key, or ``None``."""
    kid = keys.fingerprint(raw)
    return next((p for p in _pools(roster) if kid in member_ids(p)), None)


def models_using(roster: Any, pool_id: str) -> List[Dict[str, Any]]:
    agents = roster.get("agents") if isinstance(roster, dict) else None
    if not isinstance(agents, list) or not pool_id:
        return []
    return [a for a in agents if isinstance(a, dict) and pool_id_of(a) == pool_id]


def list_entries(roster: Any) -> List[Dict[str, Any]]:
    """Each pool as ONE entry of the saved-key list (fold 3): "Work Google,
    4 keys". Never a key, never a pool model's filled key."""
    out = []
    for view in public_pools(roster):
        users = models_using(roster, view["id"])
        out.append({"id": view["id"], "kind": "pool", "name": view["name"], "provider": view["provider"],
                    "provider_label": view["provider_label"], "count": view["count"],
                    "preview": "%d key%s" % (view["count"], "" if view["count"] == 1 else "s"),
                    "saved": True, "created_at": view.get("created_at"), "last_check": None,
                    "version": view["version"], "agent_ids": [a.get("id") for a in users],
                    "agent_names": [a.get("name") or a.get("id") for a in users],
                    "agent_models": [a.get("model") or "" for a in users]})
    return out


def live_records(roster: Any, relay_dir: Optional[str]) -> List[Dict[str, Any]]:
    """One record per pool for the live model list: its first key that is
    not waiting (decision 4), so a pool is asked once, never once per model.
    RAW keys: server-side only, never serialise."""
    out = []
    for pool in _pools(roster):
        member = pick_member(roster, pool.get("id"), relay_dir, ready_only=True)
        if member:
            out.append({"id": str(pool.get("id")), "provider": _store_provider(pool.get("provider")),
                        "model": "", "base_url": "", "api_key": member.api_key,
                        "vertex_project": member.vertex_project, "enabled": False})
    return out


# ------------------------------------------------------------- the writes

def _names(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _version(pool: Dict[str, Any]) -> int:
    value = pool.get("version")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _touch(pool: Dict[str, Any]) -> int:
    pool["version"] = _version(pool) + 1
    return pool["version"]


SAVE_FAILED = "The key pool could not be saved to disk, so nothing was changed. Try again."


def _commit(am) -> bool:
    """Write the roster (stripped, whole or not at all); False when the
    disk refused it -- the manager's own save only prints a failure, and a
    pool write must never answer "saved" when it was not. On failure this
    process goes back to what is on disk."""
    if not hasattr(am, "roster_path"):
        keys._save(am)
        return True
    from server.agent_roster_order import write_roster
    try:
        write_roster(am)
    except OSError as exc:
        print("[key_pool_store] save failed: %s" % type(exc).__name__)
        am._load_roster()
        return False
    fill_pool_keys(am._roster, getattr(am, "relay_dir", None))
    return True


def _answer(roster: Any, pool: Dict[str, Any], **extra: Any) -> Tuple[int, Dict[str, Any]]:
    view = next(v for v in public_pools(roster) if v["id"] == pool.get("id"))
    return 200, dict({"ok": True, "pool": view, "version": view["version"]}, **extra)


def key_problem(raw: Any) -> Optional[str]:
    """The words for a pasted key that is not a key, before any call; the
    route answers it on ``api_key`` with the passing kind "malformed"."""
    if raw is not None and not isinstance(raw, str):
        return keys.NOT_TEXT
    raw = (raw or "").strip()
    if not raw or raw == "Not set":
        return "Paste the key."
    return keys._key_problem(raw)


def clean_member_project(provider: str, raw_project: Any) -> Tuple[str, Optional[str]]:
    """(project, refusal) for a key's Google Cloud project. A Vertex key
    needs one; any other provider's key never stores one."""
    if provider != "vertex":
        return "", None
    from server.engine_rebuild import vertex_url
    try:
        project = vertex_url.clean_project(raw_project)
    except vertex_url.VertexRouteError as exc:
        return "", exc.message
    if not project:
        return "", ("A Google Vertex AI key needs its Google Cloud project. Type the project id "
                    "beside the key, then add it.")
    return project, None


def clean_pool_name(name: Any) -> str:
    return " ".join(name.split())[:keys.MAX_NAME] if isinstance(name, str) else ""


def _name_taken(roster: Any, name: str, except_id: str = "") -> bool:
    return any(p.get("id") != except_id and pool_label(p).lower() == name.lower() for p in _pools(roster))


def _note_if_alone(roster: Any, raw: str) -> Dict[str, Any]:
    """The same key saved on its own is allowed; the answer says both draw
    on one balance (brief point 32)."""
    alone = keys._find(roster, keys.fingerprint(raw))
    if not alone:
        return {}
    return {"note": "This key is also saved on its own as %s. Both draw on one balance, so a limit "
                    "on one is a limit on the other." % alone["name"]}


def precheck_new_key(roster: Any, raw: str, pool: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The refusals that need no provider call: the key is already in a
    pool, or the pool is full. Run before the call and again under the lock."""
    holder = pool_holding(roster, raw)
    if holder is not None:
        return "This key is already in %s." % pool_label(holder)
    if pool is not None and len(member_ids(pool)) >= MAX_MEMBERS:
        return ("%s already holds %d keys, the most a pool can hold. Make a second pool for more."
                % (pool_label(pool), MAX_MEMBERS))
    return None


def precheck_new_pool(roster: Any, name: str) -> Optional[str]:
    """The words for a new pool refused on its ``name`` (taken, or too many pools)."""
    if _name_taken(roster, name):
        return "A pool is already called %s. Pick another name." % name
    if len(_pools(roster)) >= MAX_POOLS:
        return ("You have %d key pools, the most HyperRelay keeps. Delete one you no longer use "
                "first." % MAX_POOLS)
    return None


def _member_record(raw: str, key_name: Any, project: str) -> Dict[str, Any]:
    member = {"name": clean_pool_name(key_name) or keys.preview(raw), "api_key": raw,
              "paused": False, "created_at": keys._now()}
    if project:
        member["vertex_project"] = project
    return member


def create_pool(am, name: str, provider: str, raw: str, key_name: Any = "",
                project: str = "") -> Tuple[int, Dict[str, Any]]:
    """Save a new pool with its first key. ``provider`` is the detector's
    pick, already checked by the route; the rest is checked again here
    under the lock, with the roster re-read fresh (fold 6)."""
    import uuid
    with keys._LOCK:
        roster = keys._fresh(am)
        refusal = precheck_new_pool(roster, name)
        if refusal:
            return 400, {"error": refusal, "field": "name"}
        dup = precheck_new_key(roster, raw)
        if dup:
            return 409, {"error": dup, "field": "api_key"}
        now = keys._now()
        pool = {"id": "pool_" + uuid.uuid4().hex[:12], "name": name, "provider": provider,
                "members": [_member_record(raw, key_name, project)], "created_at": now,
                "terms_accepted_at": now, "version": 1}
        if not isinstance(roster.get(POOLS_FIELD), list):
            roster[POOLS_FIELD] = []
        roster[POOLS_FIELD].append(pool)
        note = _note_if_alone(roster, raw)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return _answer(roster, pool, **note)


def add_member(am, pool_id: str, raw: str, key_name: Any = "", project: str = "") -> Tuple[int, Dict[str, Any]]:
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        dup = precheck_new_key(roster, raw, pool)
        if dup:
            return 409, {"error": dup, "field": "api_key"}
        pool["members"] = _members(pool) + [_member_record(raw, key_name, project)]
        _touch(pool)
        note = _note_if_alone(roster, raw)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return _answer(roster, pool, **note)


def _member(pool: Dict[str, Any], member_id: str) -> Optional[Dict[str, Any]]:
    return next((m for m in _members(pool) if _raw(m) and keys.fingerprint(_raw(m)) == member_id), None)


def _member_gone(pool: Dict[str, Any]) -> Dict[str, Any]:
    return {"error": "That key is no longer in %s. Refresh the page to see its keys." % pool_label(pool)}


def rename(am, pool_id: str, name: Any, member_id: str = "") -> Tuple[int, Dict[str, Any]]:
    """Rename the pool, or one of its keys when ``member_id`` is given."""
    clean = clean_pool_name(name)
    if not clean:
        return 400, {"error": "Give the key a name." if member_id else "Give the pool a name.", "field": "name"}
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        if member_id:
            member = _member(pool, member_id)
            if member is None:
                return 404, _member_gone(pool)
            member["name"] = clean
        elif _name_taken(roster, clean, except_id=str(pool.get("id"))):
            return 400, {"error": "A pool is already called %s. Pick another name." % clean, "field": "name"}
        else:
            pool["name"] = clean
        _touch(pool)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return _answer(roster, pool)


def reorder(am, pool_id: str, wanted: Any) -> Tuple[int, Dict[str, Any]]:
    """Put the keys in the person's order. An id no longer in the pool is
    skipped; a key added on another device since the page loaded stays, at
    the end -- never dropped."""
    if not isinstance(wanted, list) or not all(isinstance(i, str) for i in wanted) \
            or len(wanted) > MAX_MEMBERS:
        return 400, {"error": "Send the keys in their new order.", "field": "member_ids"}
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        rank = {mid: i for i, mid in enumerate(dict.fromkeys(wanted))}
        members = _members(pool)
        place = [rank.get(keys.fingerprint(_raw(m)) if _raw(m) else "", len(rank) + n)
                 for n, m in enumerate(members)]
        pool["members"] = [m for _, m in sorted(zip(place, members), key=lambda pair: pair[0])]
        _touch(pool)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return _answer(roster, pool)


def remove_member(am, pool_id: str, member_id: str) -> Tuple[int, Dict[str, Any]]:
    """Remove one key. Removing the last key leaves an empty pool; a model
    on it then says the pool has no keys yet."""
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        gone = _member(pool, member_id)
        if gone is None:
            return 404, _member_gone(pool)
        pool["members"] = [m for m in _members(pool) if m is not gone
                           and not (_raw(m) and keys.fingerprint(_raw(m)) == member_id)]
        _touch(pool)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return _answer(roster, pool)


def delete_pool(am, pool_id: str) -> Tuple[int, Dict[str, Any]]:
    """Delete a pool no model uses; one in use is refused, naming the models."""
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        users = [str(a.get("name") or a.get("id")) for a in models_using(roster, str(pool.get("id")))]
        if users:
            return 409, {"error": "%s is used by %s. Move %s to another key or pool first, then delete it."
                                  % (pool_label(pool), _names(users), "it" if len(users) == 1 else "them"),
                         "used_by": users}
        roster[POOLS_FIELD] = [p for p in _pools(roster) if p is not pool]
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
    _forget_rotation(getattr(am, "relay_dir", None), str(pool.get("id")))
    return 200, {"ok": True, "deleted": str(pool.get("id")), "name": pool_label(pool)}


def _forget_rotation(relay_dir: Optional[str], pool_id: str) -> None:
    """A deleted pool's resting keys and current key leave the rotation state
    (keypool-b2b, b1 nit 2). Best effort: the pool is already deleted, and a
    state that cannot be written only keeps an entry no pool reads."""
    if not relay_dir:
        return
    try:
        from server.engine_rebuild.key_pool_state import state_for
        state_for(relay_dir).forget_pool(pool_id)
    except Exception:   # noqa: BLE001 -- never turns a made delete into an error
        pass


def record_member_check(am, pool_id: str, member_id: str, kept: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Keep a Check now answer on the key: ``(200, {"version": ...})``, a
    404 when the pool or key went away while it was checked, or a 500 when
    the disk refused the save -- never a new version that was not saved."""
    with keys._LOCK:
        roster = keys._fresh(am)
        pool = _find(roster, pool_id)
        if pool is None:
            return 404, {"error": POOL_GONE}
        member = _member(pool, member_id)
        if member is None:
            return 404, _member_gone(pool)
        member["last_check"] = dict(kept)
        version = _touch(pool)
        if not _commit(am):
            return 500, {"error": SAVE_FAILED}
        return 200, {"version": version}
