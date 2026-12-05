"""The order of the models in the roster -- one list, one save (rosterdrag).

Plan: docs/PLANS/ide-phone/2026-09-26-rosterdrag-dragging-a-model-card-reorders-the-list.md

A person drags a model card in Settings > Model & providers. The order they
leave is the order every model list in the IDE shows: Settings, the chat's
model picker, the phone's model sheet. It is stored as
``parameters.roster_order`` on each model AND as the order of the records in
``relay/roster.json``, so a reader that knows nothing about roster_order still
sees the person's order.

Why a route of its own: the page used to save the order with one
``/api/agents/manage`` update PER MODEL, each carrying that model's whole
parameters object. That was one file write per model (seconds on a long
list, a half-saved order in between), and every one of those updates went
through the per-provider parameter whitelist, so a reorder silently dropped
any saved setting the whitelist did not know for that provider (measured:
"pick the role automatically" on an Anthropic model). Here the order is
written once, under a lock, touching nothing but the order.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

# Two windows (or a PC and a phone) can save an order at the same moment; the
# server is threaded. Load, reorder and save happen under this lock, so the
# later save wins whole -- never a mix of the two. keypool-b1 fold 6: it is the
# saved-key store's lock, the one every roster write takes, so an order save
# and a key-pool save never write over each other.
from server.api_key_store import _LOCK  # noqa: E402
from server.key_pool_store import strip_pool_keys  # noqa: E402

# A roster is small; a list longer than this is not a person's order.
MAX_IDS = 10_000


def _saved_order(agent: Dict[str, Any]) -> float:
    params = agent.get("parameters") if isinstance(agent, dict) else None
    value = params.get("roster_order") if isinstance(params, dict) else None
    # bool is an int in Python; True is not a position.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return math.inf
    if not math.isfinite(value):
        return math.inf
    return float(value)


def sort_agents(agents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The person's order: saved positions first, then everything else in
    file order. Stable, so equal positions keep their file order."""
    indexed = list(enumerate(agents or []))
    indexed.sort(key=lambda pair: (_saved_order(pair[1]), pair[0]))
    return [agent for _index, agent in indexed]


def clean_order(raw: Any) -> Tuple[Optional[List[str]], str]:
    """Validate the ids a page sent. Returns (ids, "") or (None, reason)."""
    if not isinstance(raw, list):
        return None, "The order must be a list of model ids."
    if not raw:
        return None, "The order is empty."
    if len(raw) > MAX_IDS:
        return None, "The order lists too many models."
    seen = set()
    ids: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            return None, "Every entry in the order must be a model id."
        if item in seen:
            continue  # a repeated id keeps its first place
        seen.add(item)
        ids.append(item)
    return ids, ""


def final_order(current_ids: List[str], wanted: List[str]) -> List[str]:
    """Merge the order a page sent with what is on disk NOW.

    * an id the page sent that no longer exists (deleted in another window
      while this one was dragging) is dropped;
    * a model the page did not know about (added in another window) keeps
      its place relative to its neighbours on disk: it goes right after the
      model that sat before it, or first if nothing did.
    """
    present = set(current_ids)
    out = [i for i in wanted if i in present]
    placed = set(out)
    for position, agent_id in enumerate(current_ids):
        if agent_id in placed:
            continue
        before = None
        for earlier in reversed(current_ids[:position]):
            if earlier in placed:
                before = earlier
                break
        out.insert(out.index(before) + 1 if before is not None else 0, agent_id)
        placed.add(agent_id)
    return out


_last_seq = 0


def _next_seq() -> int:
    """A number that grows with every save, across restarts too (it starts
    from the clock), so the newest order is always the largest."""
    global _last_seq
    _last_seq = max(_last_seq + 1, time.time_ns() // 1000)
    return _last_seq


def apply_order(manager: Any, wanted: List[str]) -> Tuple[bool, Any]:
    """Save *wanted* as the roster's order. Returns (True, (final_ids, seq))
    or (False, reason). The only fields written are each record's position in
    the file and its ``parameters.roster_order``."""
    with _LOCK:
        # Read what is on disk now, not what this process last saw: another
        # window may have added or removed a model since the page loaded.
        manager._load_roster()
        agents = manager._roster.get("agents", [])
        by_id = {}
        for agent in agents:
            if isinstance(agent, dict) and agent.get("id") and agent["id"] not in by_id:
                by_id[agent["id"]] = agent
        current = [a["id"] for a in sort_agents(list(by_id.values()))]
        if not any(i in by_id for i in wanted):
            return False, "None of those models exist any more."
        order = final_order(current, wanted)
        records = []
        for position, agent_id in enumerate(order):
            agent = by_id[agent_id]
            params = agent.get("parameters")
            if not isinstance(params, dict):
                params = {}
                agent["parameters"] = params
            params["roster_order"] = position
            records.append(agent)
        # Anything not placed above -- a record without an id, or a second
        # record repeating an id -- is kept, at the end, never dropped.
        placed = set(id(r) for r in records)
        records.extend(a for a in agents if id(a) not in placed)
        manager._roster["agents"] = records
        try:
            write_roster(manager)
        except OSError as exc:
            # Nothing was saved: put this process back to what is on disk.
            manager._load_roster()
            return False, "The order could not be written to disk (%s)." % (
                exc.strerror or exc.__class__.__name__)
        return True, (order, _next_seq())


def load_roster(manager: Any) -> None:
    """AgentManager's roster load (keypool-b1 fix round 1), moved here so the
    manager does not grow. It holds the saved-key store's lock, so a reload
    never swaps the roster while a write is changing it (a write would then
    save the reloaded copy and lose its change). The roster is built whole in
    a local -- identity ids, the Epic B fields, every pool model's key -- and
    assigned once, so no reader ever sees a pool model without its key. A
    file that cannot be read keeps the last good roster; a missing one is
    created with the default."""
    from server.engine.identity.profile_binding import ensure_roster_identity_profile_ids
    from server.key_pool_store import fill_pool_keys
    with _LOCK:
        if not os.path.exists(manager.roster_path):
            manager._roster = manager._default_roster()
            manager._save_roster()
            print("[AgentManager] Created default roster.json")
            return
        try:   # only a file that cannot be opened or parsed as a roster is copied aside
            with open(manager.roster_path, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            if not isinstance(loaded, dict):
                raise ValueError("the roster is not a JSON object")
        except Exception as exc:   # noqa: BLE001
            print("[AgentManager] Error loading roster: %s" % exc)
            _copy_aside(manager)   # the next write saves the last good roster over this file
            manager._roster = manager._roster or manager._default_roster()   # the last good one
            return
        try:   # a later step failing on a readable file keeps the last good roster, no copy
            if ensure_roster_identity_profile_ids(loaded):
                try:   # saved BEFORE the Epic B fields: a read never persists them (lazy migration)
                    write_roster(manager, loaded)
                except Exception as exc:   # noqa: BLE001
                    print("[AgentManager] Failed to save roster: %s" % exc)
            for agent in loaded.get("agents", []):
                manager._ensure_epic_b_fields(agent)
            fill_pool_keys(loaded, manager.relay_dir)   # in memory only, never saved
        except Exception as exc:   # noqa: BLE001
            print("[AgentManager] Error loading roster: %s" % exc)
            manager._roster = manager._roster or manager._default_roster()   # the last good one
            return
        manager._roster = loaded
        print("[AgentManager] Loaded %d agents" % len(loaded.get("agents", [])))


def _copy_aside(manager: Any) -> None:
    """Keep a roster file that could not be read (a hand edit with a typo, a
    half-written file) as ``roster.json.unreadable-<time>`` before the next
    write saves the last good roster over it (keypool-b2b, b1 nit 4). The same
    file is copied once (by its size and time), a copy is never written over,
    and a copy that fails is said and never stops the load."""
    path = manager.roster_path
    try:
        st = os.stat(path)
        seen = (st.st_size, st.st_mtime_ns)
        if getattr(manager, "_unreadable_copied", None) == seen:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target, n = "%s.unreadable-%s" % (path, stamp), 1
        while os.path.exists(target):
            n += 1
            target = "%s.unreadable-%s-%d" % (path, stamp, n)
        shutil.copy2(path, target)
        manager._unreadable_copied = seen
        print("[AgentManager] Kept the unreadable roster as %s" % os.path.basename(target))
    except OSError as exc:
        print("[AgentManager] Could not keep a copy of the unreadable roster: %s" % exc)


def write_roster(manager: Any, roster: Optional[Dict[str, Any]] = None) -> None:
    """Write roster.json whole or not at all, and SAY when it fails (it
    raises). AgentManager._save_roster calls it too and prints a failure; a
    reorder that did not save must tell the person. No pool model's key is
    ever written (keypool-b1 fold 1): the copy on disk is stripped. ``roster``
    is the manager's own unless the load passes the one it is building."""
    path = manager.roster_path
    folder = os.path.dirname(path) or "."
    handle, tmp = tempfile.mkstemp(dir=folder, prefix=".roster-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(strip_pool_keys(manager._roster if roster is None else roster), out, indent=2)
        # On Windows the swap is refused while another reader (a GET of the
        # model list, which re-reads the file) holds roster.json open; that
        # lasts milliseconds, so try again briefly before calling it failed.
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def broadcast_order(order: List[str], seq: int, origin: str) -> None:
    """Tell every open window (the PC, a phone) the new order, so each one
    redraws its lists without a reload. Best effort: a window that misses it
    reads the same order at its next load."""
    try:
        from server.engine.stream_broker import StreamBroker

        StreamBroker.get_instance().broadcast_event(
            "roster_order", {"order": list(order), "seq": seq, "origin": origin}
        )
    except Exception as exc:  # the save already happened; say so and go on
        print(f"[WARN] roster order broadcast failed: {exc}")
