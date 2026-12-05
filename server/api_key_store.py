"""Saved API keys: one list, named by the person, never sent to a page.

settingslift S4 (docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md).

WHERE KEYS LIVE -- unchanged: ``relay/roster.json``, in plain text, as today
(encryption at rest is its own slice, secretsatrest). Two places in that file
hold a key:

* each model record's ``api_key`` -- what the engine sends to the provider;
* the top-level ``api_keys`` list -- a key the person saved and NAMED, with
  the day it was added and the last "Check key" answer, whether or not any
  model uses it yet.

The person sees ONE list: the union of both, one entry per distinct key. A
key is known by its FINGERPRINT (``k_`` + 20 hex of a SHA-256 over a fixed
label and the key), so a key typed twice is recognised without ever being
shown, and a page names a key by that id. A fingerprint cannot be turned
back into the key; it is only ever compared.

Nothing returned by the public functions here carries a key value except
``raw_for_id``, which exists for the server-side copy into a model record
(``POST /api/agents/manage`` with ``api_key_id``) and is never serialised.

The store works through the roster AgentManager already owns (same load, same
save, same file); every write reloads first so it never saves a stale roster.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.RLock()
_FP_LABEL = b"hyperrelay-key-fingerprint-v1\0"

# The surface roster_listing assigns an Azure OpenAI record (an ``openai``
# record with an Azure address); the list names such a key by it.
AZURE_OPENAI = "azure_openai"

# The names a person reads. A provider not listed reads as its id, so a new
# provider never breaks the list (the page keeps its own label map too).
PROVIDER_LABELS = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google AI Studio",
    "vertex": "Google Vertex AI",
    "xai": "xAI",
    "deepseek": "DeepSeek",
    AZURE_OPENAI: "Azure OpenAI",
}

MAX_NAME = 60
# No provider issues a key anywhere near this long; a paste that is, is not a key.
MAX_KEY = 8192


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider or "", provider or "the provider")


def known_providers() -> set:
    """The provider ids a saved key may carry: every roster provider the
    server lists models for (``roster_listing.listable_providers`` -- the same
    registry the live model list and Check key read) and the Azure surface
    that module assigns. Never a list of its own here."""
    from server.engine_rebuild.capabilities.roster_listing import listable_providers
    return set(listable_providers()) | {AZURE_OPENAI}


def _load_prefixes() -> List[Dict[str, Any]]:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "api_key_prefixes.json")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)["prefixes"]


# The one prefix table (server/api_key_prefixes.json); the page gets it from
# GET /api/agents/keys, so the two can never disagree.
KEY_PREFIXES = _load_prefixes()


def prefix_of(raw: str) -> Optional[Dict[str, Any]]:
    value = str(raw or "").strip()
    for row in KEY_PREFIXES:
        if value.startswith(row["prefix"]):
            return row
    return None


def _with_article(label: str) -> str:
    """"an OpenAI", "an xAI" (said "ex"), "a Google AI Studio" -- as the page."""
    return ("an " if re.match(r"^[AEIOUaeiou]|^x[A-Z]", label) else "a ") + label


def wrong_provider(raw: str, provider: str) -> Optional[str]:
    """A pasted key whose recognised prefix belongs to ANOTHER provider; an
    unrecognised prefix is allowed (None)."""
    hit = prefix_of(raw)
    if not provider or not hit or hit["provider"] == provider or provider in hit.get("also", []):
        return None   # no provider on the key: nothing to compare with
    return "This looks like %s key; this entry is for %s." % (
        _with_article(provider_label(hit["provider"])), provider_label(provider))


NOT_TEXT = "Paste the key as text."


def _key_problem(raw: str) -> Optional[str]:
    if len(raw) > MAX_KEY:
        return ("That is longer than any API key (%d characters at most). Paste only the key." % MAX_KEY)
    return None


def fingerprint(raw: str) -> str:
    return "k_" + hashlib.sha256(_FP_LABEL + raw.encode("utf-8")).hexdigest()[:20]


PREVIEW_HIDDEN_MIN = 16   # a preview always hides at least this much of the key


def preview(raw: str) -> str:
    """What a page may show -- exactly what Add a key promises: at most the
    key's last four characters, after the label every key from that provider
    starts with ("sk-ant-", "AIza", from the one prefix table) when it has
    one; a key with no recognised label shows only its last four. Always
    PREVIEW_HIDDEN_MIN characters stay hidden, so a short key is never mostly
    on screen."""
    if len(raw) < PREVIEW_HIDDEN_MIN + 4:
        return "..." + raw[-2:] if len(raw) >= PREVIEW_HIDDEN_MIN + 2 else "..."
    hit = prefix_of(raw)
    head = hit["prefix"] if hit else ""   # the provider's label, never key material
    if len(raw) - len(head) - 4 < PREVIEW_HIDDEN_MIN:
        head = ""
    return head + "..." + raw[-4:]


def legacy_preview(raw: str) -> str:
    """The preview the old delete-key route matches on (agent_manager)."""
    return raw[:4] + "***" + raw[-4:] if len(raw) > 8 else "***"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _agent_provider(agent: Dict[str, Any]) -> str:
    """The key's provider as the person knows it: an Azure key rides on an
    ``openai`` record with an Azure address and is offered only for Azure."""
    provider = agent.get("provider") or ""
    if provider == "openai":
        from server.engine_rebuild.capabilities.roster_listing import is_azure_openai_record
        if is_azure_openai_record(agent):
            return AZURE_OPENAI
    return provider


def _is_pretend_model(agent: Dict[str, Any]) -> bool:
    """The pre-S4 "Add key" saved a key as a switched-off model named after
    the key, with the model id ``pending`` and an id starting ``key-``."""
    return (str(agent.get("id", "")).startswith("key-") and agent.get("model") == "pending"
            and agent.get("enabled") is False)


def _real_key(value: Any) -> str:
    raw = value if isinstance(value, str) else ""
    return "" if raw in ("", "Not set") else raw


def _saved_project(agent: Dict[str, Any]) -> str:
    """A Vertex model's Google Cloud project id, ``""`` for any other model
    or a saved value that is not a project id (argonglobal-b)."""
    if _agent_provider(agent) != "vertex":
        return ""
    from server.engine_rebuild import vertex_url
    try:
        return vertex_url.clean_project(agent.get("vertex_project"))
    except vertex_url.VertexRouteError:
        return ""


# --------------------------------------------------------------- the roster

def _fresh(am) -> Dict[str, Any]:
    am._load_roster()
    roster = am._roster
    if not isinstance(roster.get("api_keys"), list):
        roster["api_keys"] = []
    return roster


def roster_write(method):
    """keypool-b1 fold 6: every AgentManager roster write takes this store's
    lock and re-reads the roster from disk first, so a model save on one
    device never writes an older roster over a pool or key saved on another."""
    @functools.wraps(method)
    def wrapped(am, *args, **kwargs):
        with _LOCK:
            am._load_roster()
            return method(am, *args, **kwargs)
    return wrapped


def _uses_pool(agent: Dict[str, Any]) -> bool:
    """A model on a key pool uses the pool; it never holds a key of its own
    here, whatever its record was filled with in memory (fold 3)."""
    from server.key_pool_store import pool_id_of
    return bool(pool_id_of(agent))


def _adopt_pretend_models(am, roster) -> bool:
    """Move pre-S4 pretend models into the key list (once; returns changed)."""
    agents = roster.get("agents", [])
    keep, changed = [], False
    for agent in agents:
        if not _is_pretend_model(agent):
            keep.append(agent)
            continue
        changed = True
        raw = _real_key(agent.get("api_key"))
        if raw and not _registry_entry(roster, fingerprint(raw)):
            roster["api_keys"].append({
                "id": fingerprint(raw), "name": _unique_name(roster, agent.get("api_key_name")
                                                            or agent.get("name") or "Saved key"),
                "provider": agent.get("provider") or "", "api_key": raw,
                "created_at": agent.get("api_key_created_at") or _now(), "last_check": None,
            })
        if roster.get("active_agent_id") == agent.get("id"):
            roster["active_agent_id"] = None
    if changed:
        roster["agents"] = keep
    return changed


def _registry_entry(roster, key_id: str) -> Optional[Dict[str, Any]]:
    for entry in roster.get("api_keys", []):
        if entry.get("id") == key_id:
            return entry
    return None


def _entries(roster) -> List[Dict[str, Any]]:
    """Every distinct key, in the order a person met them: the named list
    first, then keys only a model holds. Internal: carries ``_raw``."""
    by_id: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for entry in roster.get("api_keys", []):
        raw = _real_key(entry.get("api_key"))
        if not raw:
            continue
        kid = fingerprint(raw)
        if kid in by_id:
            continue
        by_id[kid] = {"id": kid, "name": entry.get("name") or "", "provider": entry.get("provider") or "",
                      "created_at": entry.get("created_at"), "last_check": entry.get("last_check"),
                      "saved": True, "agent_ids": [], "agent_names": [], "agent_models": [], "_raw": raw}
        order.append(kid)
    for agent in roster.get("agents", []):
        raw = _real_key(agent.get("api_key"))
        if not raw or _is_pretend_model(agent) or _uses_pool(agent):
            continue
        kid = fingerprint(raw)
        item = by_id.get(kid)
        if item is None:
            item = by_id[kid] = {"id": kid, "name": "", "provider": _agent_provider(agent),
                                 "created_at": agent.get("api_key_created_at"), "last_check": None,
                                 "saved": False, "agent_ids": [], "agent_names": [], "agent_models": [],
                                 "_raw": raw}
            order.append(kid)
        if not item["name"] and agent.get("api_key_name"):
            item["name"] = str(agent["api_key_name"])
        if not item["created_at"] and agent.get("api_key_created_at"):
            item["created_at"] = agent["api_key_created_at"]
        if not item["saved"] and _agent_provider(agent) == AZURE_OPENAI:
            item["provider"] = AZURE_OPENAI   # one Azure holder makes it an Azure key
        if "vertex_project" not in item:
            project = _saved_project(agent)
            if project:   # argonglobal-b: the project a Vertex model paired with this key
                item["vertex_project"] = project
        item["agent_ids"].append(agent.get("id"))
        item["agent_names"].append(agent.get("name") or agent.get("id"))
        item["agent_models"].append(agent.get("model") or "")
    items = [by_id[k] for k in order]
    taken = {i["name"].lower() for i in items if i["name"]}
    for item in items:   # a key nobody named reads as "<Provider> key"
        if not item["name"]:
            item["name"] = _next_free(taken, provider_label(item["provider"]) + " key")
            taken.add(item["name"].lower())
    return items


def _next_free(taken, base: str) -> str:
    name, n = base, 2
    while name.lower() in taken:
        name, n = "%s %d" % (base, n), n + 1
    return name


def _unique_name(roster, wanted: str) -> str:
    taken = {e.get("name", "").lower() for e in roster.get("api_keys", [])}
    return _next_free(taken, str(wanted)[:MAX_NAME])


def _public(item: Dict[str, Any]) -> Dict[str, Any]:
    raw = item["_raw"]
    out = {k: v for k, v in item.items() if not k.startswith("_")}
    out["provider_label"] = provider_label(item["provider"])
    out["preview"] = preview(raw)   # never legacy_preview: its first 4 + last 4 is most of a short key
    return out


def _find(roster, key_id: str) -> Optional[Dict[str, Any]]:
    for item in _entries(roster):
        if item["id"] == key_id:
            return item
    return None


def _clean_name(name: Any) -> str:
    return " ".join(str(name or "").split())[:MAX_NAME]


def _name_taken(roster, name: str, except_id: str = "") -> Optional[Dict[str, Any]]:
    for item in _entries(roster):
        if item["id"] != except_id and item["name"].lower() == name.lower():
            return item
    return None


def _save(am):
    am._save_roster()


# ------------------------------------------------------------ what routes call

def list_keys(am) -> List[Dict[str, Any]]:
    with _LOCK:
        roster = _fresh(am)
        if _adopt_pretend_models(am, roster):
            _save(am)
        from server.key_pool_store import list_entries
        return [_public(i) for i in _entries(roster)] + list_entries(roster)   # a pool is one entry


def adopt_pretend_models(am) -> bool:
    """Called before the model list is read, so a pre-S4 pretend model never
    shows as a model again."""
    with _LOCK:
        roster = _fresh(am)
        changed = _adopt_pretend_models(am, roster)
        if changed:
            _save(am)
        return changed


def raw_for_id(am, key_id: str) -> str:
    """The key itself, for a server-side copy into a model. Never serialise."""
    with _LOCK:
        item = _find(_fresh(am), key_id or "")
        return item["_raw"] if item else ""


def project_for_key(am, key_id: str) -> str:
    """The Google Cloud project saved with a key (the first Vertex model that
    uses it with one), ``""`` when none -- the project travels with its key
    (argonglobal-b, round 7 minor 5)."""
    with _LOCK:
        item = _find(_fresh(am), key_id or "")
        return (item or {}).get("vertex_project", "")


def unused_key_records(am) -> List[Dict[str, Any]]:
    """Records for keys saved in the list that no model uses yet, so the live
    model list (Add a model) can ask the provider with a key added a minute
    ago. RAW keys: server-side only, never serialise."""
    with _LOCK:
        out = []
        for item in _entries(_fresh(am)):
            if item["agent_ids"]:
                continue
            if item["provider"] == AZURE_OPENAI:
                continue   # no model gives it an Azure address; OpenAI is not its service
            out.append({"id": item["id"], "provider": item["provider"], "model": "", "base_url": "",
                        "api_key": item["_raw"], "enabled": False})
        return out


# Not a failure: the key waits on the person (kind "needs_address"), so the
# page shows a neutral state and names the next step.
AZURE_NO_ADDRESS = ("This Azure key cannot be checked until a model gives its Azure address. "
                    "Add an Azure model that uses this key, then check it.")


def key_for_check(am, key_id: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """(public entry, a record to check it with). The record is a model that
    uses the key (its address), or a bare one for a key no model uses yet.
    An Azure key is checked only at an Azure address a model gives it; with
    none the record is None and the check says so (``AZURE_NO_ADDRESS``) --
    the key is never sent to OpenAI's own address."""
    with _LOCK:
        roster = _fresh(am)
        item = _find(roster, key_id or "")
        if not item:
            return None
        azure = item["provider"] == AZURE_OPENAI
        record = None
        for agent in roster.get("agents", []):
            if agent.get("id") in item["agent_ids"] and (not azure or _agent_provider(agent) == AZURE_OPENAI):
                record = dict(agent)
                break
        if record is None:
            if azure:
                return _public(item), None
            record = {"provider": item["provider"], "model": "", "base_url": ""}
        record["api_key"] = item["_raw"]
        return _public(item), record


def add_key(am, provider: str, name: str, raw: str) -> Tuple[int, Dict[str, Any]]:
    if raw is not None and not isinstance(raw, str):
        return 400, {"error": NOT_TEXT, "field": "api_key"}
    provider = str(provider or "").strip()
    name = _clean_name(name)
    raw = str(raw or "").strip()
    if not raw:
        return 400, {"error": "Paste the key.", "field": "api_key"}
    if _key_problem(raw):
        return 400, {"error": _key_problem(raw), "field": "api_key"}
    if not provider:
        return 400, {"error": "Choose the provider this key is from.", "field": "provider"}
    if provider not in known_providers():
        return 400, {"error": "HyperRelay does not know that provider. Choose one from the list.",
                     "field": "provider"}
    if not name:
        return 400, {"error": "Give the key a name, like Work or Personal.", "field": "name"}
    with _LOCK:
        roster = _fresh(am)
        same = _find(roster, fingerprint(raw))
        if same:
            return 409, {"error": "This key is already saved as %s -- pick it from the list." % same["name"],
                         "duplicate": {"id": same["id"], "name": same["name"]}}
        if _name_taken(roster, name):
            return 400, {"error": "A key is already called %s. Pick another name." % name, "field": "name"}
        roster["api_keys"].append({"id": fingerprint(raw), "name": name, "provider": provider,
                                   "api_key": raw, "created_at": _now(), "last_check": None})
        from server.key_pool_store import pool_holding, pool_label
        holder = pool_holding(roster, raw)
        _save(am)
        answer = {"ok": True, "key": _public(_find(roster, fingerprint(raw)))}
        if holder is not None:   # allowed, with the one-balance note (brief point 32)
            answer["note"] = ("This key is also in the pool %s. Both draw on one balance, so a limit "
                              "on one is a limit on the other." % pool_label(holder))
        return 200, answer


def _ensure_saved(roster, item) -> Dict[str, Any]:
    entry = _registry_entry(roster, item["id"])
    if entry is None:
        entry = {"id": item["id"], "name": item["name"], "provider": item["provider"],
                 "api_key": item["_raw"], "created_at": item["created_at"] or None, "last_check": None}
        roster["api_keys"].append(entry)
    return entry


def rename_key(am, key_id: str, name: str) -> Tuple[int, Dict[str, Any]]:
    name = _clean_name(name)
    if not name:
        return 400, {"error": "Give the key a name.", "field": "name"}
    with _LOCK:
        roster = _fresh(am)
        item = _find(roster, key_id or "")
        if not item:
            return 404, {"error": "That key is no longer saved."}
        if _name_taken(roster, name, except_id=item["id"]):
            return 400, {"error": "A key is already called %s. Pick another name." % name, "field": "name"}
        _ensure_saved(roster, item)["name"] = name
        for agent in roster.get("agents", []):
            if agent.get("id") in item["agent_ids"] and agent.get("api_key_name"):
                agent["api_key_name"] = name
        _save(am)
        return 200, {"ok": True, "key": _public(_find(roster, item["id"]))}


def replace_key(am, key_id: str, raw: str) -> Tuple[int, Dict[str, Any]]:
    if raw is not None and not isinstance(raw, str):
        return 400, {"error": NOT_TEXT, "field": "api_key"}
    raw = str(raw or "").strip()
    if not raw:
        return 400, {"error": "Paste the new key.", "field": "api_key"}
    if _key_problem(raw):
        return 400, {"error": _key_problem(raw), "field": "api_key"}
    with _LOCK:
        roster = _fresh(am)
        item = _find(roster, key_id or "")
        if not item:
            return 404, {"error": "That key is no longer saved."}
        wrong = wrong_provider(raw, item["provider"])
        if wrong:
            return 400, {"error": wrong, "field": "api_key"}
        same = _find(roster, fingerprint(raw))
        if same:
            return 409, {"error": "This key is already saved as %s -- pick it from the list." % same["name"],
                         "duplicate": {"id": same["id"], "name": same["name"]}}
        entry = _ensure_saved(roster, item)
        entry.update({"id": fingerprint(raw), "api_key": raw, "last_check": None})
        for agent in roster.get("agents", []):
            if agent.get("id") in item["agent_ids"]:
                agent["api_key"] = raw
        _save(am)
        return 200, {"ok": True, "key": _public(_find(roster, fingerprint(raw)))}


def remove_key(am, key_id: str) -> Tuple[int, Dict[str, Any]]:
    with _LOCK:
        roster = _fresh(am)
        item = _find(roster, key_id or "")
        if not item:
            return 404, {"error": "That key is no longer saved."}
        roster["api_keys"] = [e for e in roster["api_keys"] if _real_key(e.get("api_key")) != item["_raw"]]
        cleared = []
        for agent in roster.get("agents", []):
            if _real_key(agent.get("api_key")) == item["_raw"] and not _uses_pool(agent):
                agent["api_key"] = ""
                cleared.append(agent.get("name") or agent.get("id"))
        _save(am)
        return 200, {"ok": True, "removed": item["name"], "cleared": cleared}


def forget_legacy_preview(am, key_preview: str) -> None:
    """The old delete-key route removes by preview; drop the named entry too."""
    with _LOCK:
        roster = _fresh(am)
        keep = [e for e in roster["api_keys"] if legacy_preview(_real_key(e.get("api_key"))) != key_preview]
        if len(keep) != len(roster["api_keys"]):
            roster["api_keys"] = keep
            _save(am)


def record_check(am, key_id: str, result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Keep the answer on the key; returns what was kept (with its time), or
    None when the key went away while it was being checked."""
    with _LOCK:
        roster = _fresh(am)
        item = _find(roster, key_id or "")
        if not item:
            return None
        entry = _ensure_saved(roster, item)
        before = entry.get("last_check") if isinstance(entry.get("last_check"), dict) else {}
        seq = before.get("seq") if isinstance(before.get("seq"), int) else 0
        # numbered and timed to the millisecond, so a page can tell which of
        # two checks made in the same second is the newer
        kept = {"ok": bool(result.get("ok")), "kind": result.get("kind") or ("ok" if result.get("ok") else "other"),
                "reason": result.get("reason") or "", "seq": seq + 1,
                "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
        entry["last_check"] = kept
        _save(am)
        return dict(kept)


def share_key(am, to_agent_id: str, key_id: str = "", from_agent_id: str = "",
              vertex_project: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
    """Copy a saved key into a model, on the server (the security ruling that
    replaced ``GET /api/agents/key``). By the key's id, or by a model that
    already holds it. The provider must match: a key works only with its own.

    argonglobal-b (round 7 fold 2): the Google Cloud project travels with the
    key. ``vertex_project`` (``None`` = the page sent none) is checked first
    and stored with the key; a CHANGED key with no project named clears the
    old one. A refused change leaves the record, project included, as it was.
    A project belongs to a Vertex model only: for any other model it is never
    checked or stored (fix round 2 item 6)."""
    project, refusal = None, None
    if vertex_project is not None:
        from server.engine_rebuild import vertex_url
        try:
            project = vertex_url.clean_project(vertex_project)
        except vertex_url.VertexRouteError as exc:
            refusal = {"error": exc.message, "field": "vertex_project"}
    with _LOCK:
        roster = _fresh(am)
        target = next((a for a in roster.get("agents", []) if a.get("id") == to_agent_id), None)
        if not to_agent_id or target is None:
            return 404, {"error": "That model is no longer in the list."}
        if _agent_provider(target) != "vertex":
            project, refusal = None, None
        if refusal:
            return 400, refusal
        from server.key_pool_store import find_pool, pool_id_of
        if not key_id and from_agent_id:
            source = next((a for a in roster.get("agents", []) if a.get("id") == from_agent_id), None)
            if source and _uses_pool(source):   # fold 4: the pool travels, never its key
                return _share_pool(am, roster, target, pool_id_of(source))
            raw = _real_key(source.get("api_key")) if source else ""
            key_id = fingerprint(raw) if raw else ""
        if key_id and find_pool(roster, key_id) is not None:   # a pool picked from the key list
            return _share_pool(am, roster, target, key_id)
        item = _find(roster, key_id or "") if key_id else None
        if not item:
            return 404 if key_id or from_agent_id else 400, {"error": "Choose a saved key."}
        want = _agent_provider(target)
        if item["provider"] and want and item["provider"] != want:
            return 400, {"error": "The %s key is for %s; %s needs a %s key." % (
                item["name"], provider_label(item["provider"]), target.get("name") or to_agent_id,
                provider_label(want))}
        changed = _uses_pool(target) or _real_key(target.get("api_key")) != item["_raw"]
        target["api_key"] = item["_raw"]
        target.pop("api_key_pool", None)   # a single key chosen: the model leaves its pool
        if project is not None:
            target["vertex_project"] = project
        elif changed and target.get("vertex_project"):
            target["vertex_project"] = ""
        _save(am)
        return 200, {"ok": True, "message": "%s now uses the %s key." % (
            target.get("name") or to_agent_id, item["name"]), "key_id": item["id"]}


def _share_pool(am, roster, target, pool_id: str) -> Tuple[int, Dict[str, Any]]:
    """Point a model at a key pool (keypool-b1 fold 4): the record names the
    pool and holds no key of its own; the pool's provider must be the model's."""
    from server.key_pool_store import find_pool, pool_label, pool_misfit, AGENT_POOL_FIELD
    pool = find_pool(roster, pool_id)
    name = target.get("name") or target.get("id")
    if pool is None:
        return 404, {"error": "That key pool is no longer saved. Choose another key or pool."}
    misfit = pool_misfit(pool, _agent_provider(target), name)
    if misfit:
        return 400, {"error": misfit}
    target[AGENT_POOL_FIELD], target["api_key"] = str(pool.get("id")), ""
    _save(am)
    return 200, {"ok": True, "message": "%s now uses the pool %s." % (name, pool_label(pool)),
                 "pool_id": str(pool.get("id"))}
