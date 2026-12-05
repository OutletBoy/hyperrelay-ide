"""Refreshing the saved model list (modelcache MC-1) -- the network half.

The store (``model_list_store``) answers every picker at once; this module
keeps it current:

* **Per key.** Each saved credential gets its own entry, keyed by a salted
  digest of (provider, key, base URL) -- the FINGERPRINT. The secret itself is
  never written, logged or returned. A changed key is a new fingerprint and a
  fresh list; a removed key's entry is dropped (``prune``).
* **Reuses the existing listing.** One credential's listing is exactly
  ``roster_listing.list_live_models`` over that credential's records -- the
  same adapters, the same Gemini AI Studio / Vertex handling, the same L2
  cache write via ``on_discovered``. No second key store, no second adapter
  table.
* **Isolated.** Providers and keys refresh in parallel, each under its own
  timeout, and each writes the moment it finishes, so one slow or failing
  provider never holds another's list back.
* **Single-flight.** Two refreshes of one key at once make ONE provider call:
  the second waits for the first and reuses its result; only the first writes.
* **Never a wipe.** A failed, timed-out or empty listing keeps the saved list
  and records why (exception class or reason only).
* **Unknown provider = the safe floor:** no list, no call, no crash.

Scheduling: ``refresh_in_background`` (a daemon thread, one per provider at a
time), ``needs_refresh`` (the on-open staleness rule), and ``start_timer``
(a periodic refresh of every provider with a saved key).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from server.engine_rebuild.capabilities import model_list_store as store
from server.engine_rebuild.capabilities import roster_listing

_log = logging.getLogger(__name__)

#: A saved list older than this is refreshed in the background when a picker opens.
STALE_AFTER_SECONDS = 10 * 60
#: After a failed attempt, an open does not retry sooner than this.
FAILURE_RETRY_SECONDS = 60
#: The periodic refresh of every provider with a saved key.
TIMER_INTERVAL_SECONDS = 60 * 60
TIMER_FIRST_DELAY_SECONDS = 90
#: One key's listing may take this long before it counts as failed.
PER_KEY_TIMEOUT_SECONDS = 45.0

_FP_SALT = "hyperrelay-model-list-v1"
_GEMINI = "google"
_KEYLESS = ("ollama", "lmstudio", "openai_compat")

# Roster provider id -> store provider group. Gemini's two surfaces (AI Studio,
# Vertex) share one list, as they do in roster_listing. Derived from
# roster_listing's own table so a provider it learns is listed here too.
_GROUPS: dict[str, str] = {p: p for p in roster_listing.listable_providers()}
_GROUPS.update({"google": _GEMINI, "vertex": _GEMINI, "google_ai_studio": _GEMINI})


def provider_group(provider: str) -> str:
    """The store group for a roster provider id; "" when it has no listing."""
    return _GROUPS.get((provider or "").strip().lower(), "")


def known_groups() -> list[str]:
    return sorted(set(_GROUPS.values()))


def fingerprint(group: str, api_key: str, base_url: str = "") -> str:
    digest = hashlib.sha256(
        f"{_FP_SALT}\0{group}\0{api_key}\0{base_url}".encode("utf-8")).hexdigest()
    return "fp-" + digest[:24]


def _record_group(record: dict[str, Any]) -> str:
    surface = roster_listing.record_surface(record)
    if surface in ("google_ai_studio", "vertex"):
        return _GEMINI
    return _GROUPS.get(surface, "")  # azure_openai / claude_code: no listing


def credential_groups(records: list[dict], group: str) -> dict[str, list[dict]]:
    """fingerprint -> the saved records carrying that credential, roster order."""
    out: dict[str, list[dict]] = {}
    if not group:
        return out
    for rec in records or []:
        if not isinstance(rec, dict) or _record_group(rec) != group:
            continue
        key = rec.get("api_key") or ""
        if not isinstance(key, str):
            continue
        keyless = group in _KEYLESS
        base = (rec.get("base_url") or "") if keyless else ""
        if (keyless and not base) or (not keyless and not key):
            continue
        out.setdefault(fingerprint(group, key, base), []).append(rec)
    return out


def in_use_ids(records: list[dict], group: str) -> set[str]:
    """Model ids the roster still uses for *group* (bare form for Vertex)."""
    used: set[str] = set()
    for rec in records or []:
        if not isinstance(rec, dict) or _record_group(rec) != group:
            continue
        for fld in ("model", "default_model"):
            mid = rec.get(fld)
            if isinstance(mid, str) and mid.strip():
                mid = mid.strip()
                used.add(mid)
                if mid.startswith("publishers/google/models/"):
                    used.add(mid[len("publishers/google/models/"):])
    return used


def providers_with_keys(records: list[dict]) -> list[str]:
    return [g for g in known_groups() if credential_groups(records, g)]


# ---------------------------------------------------------------------------
# single-flight
# ---------------------------------------------------------------------------

@dataclass
class _Flight:
    done: threading.Event = field(default_factory=threading.Event)
    result: tuple[list[dict], str] = ([], "")


_FLIGHTS: dict[str, _Flight] = {}
_FLIGHTS_LOCK = threading.Lock()


async def _list_one(group: str, recs: list[dict], adapters, verify,
                    on_discovered, timeout: float) -> tuple[list[dict], str]:
    """(models, error) for ONE credential. Never raises."""
    target = "google" if group == _GEMINI else group
    try:
        payload = await asyncio.wait_for(
            roster_listing.list_live_models(target, recs, adapters=adapters,
                                            verify=verify,
                                            on_discovered=on_discovered),
            timeout=timeout)
    except asyncio.TimeoutError:
        return [], "timed out"
    except Exception as exc:  # noqa: BLE001 -- class only, never the message
        return [], type(exc).__name__
    if payload.get("live"):
        # Only what the provider returned is saved: a row that just keeps the
        # person's pinned model in the picker is not a discovery (it would hide
        # a withdrawal, an empty listing and a full list's real size).
        return [m for m in payload.get("models") or []
                if not roster_listing.only_marks_a_pick(m)], ""
    errors = [s.get("error") for s in payload.get("sources") or [] if s.get("error")]
    return [], ", ".join(sorted(set(errors))) or "no listing available"


async def _refresh_key(relay_dir, group: str, fp: str, recs: list[dict],
                       in_use: set[str], *, adapters, verify, on_discovered,
                       timeout: float) -> dict[str, Any]:
    key = store.entry_key(group, fp)
    with _FLIGHTS_LOCK:
        flight = _FLIGHTS.get(key)
        leader = flight is None
        if leader:
            flight = _FLIGHTS[key] = _Flight()
    if not leader:
        await asyncio.to_thread(flight.done.wait, timeout + 5)
        models, err = flight.result
        return {"fingerprint": fp, "shared": True, "error": err, "count": len(models)}
    try:
        models, err = await _list_one(group, recs, adapters, verify,
                                      on_discovered, timeout)
        if not err and not models:
            err = "the provider returned no models"
        flight.result = (models, err)
        stamp = store.now_iso()

        def _fold(root: dict[str, Any]) -> None:
            entry = root["entries"].setdefault(key, store.new_entry(group, fp))
            if err:
                store.apply_failure(entry, err, stamp)
            else:
                store.apply_success(entry, models, stamp, in_use)
        try:
            store.update(relay_dir, _fold)
        except OSError as exc:
            _log.warning("model list store write failed (%s)", type(exc).__name__)
            err = err or f"could not save ({type(exc).__name__})"
        return {"fingerprint": fp, "shared": False, "error": err, "count": len(models)}
    finally:
        flight.done.set()
        with _FLIGHTS_LOCK:
            _FLIGHTS.pop(key, None)


def prune(relay_dir, records: list[dict]) -> int:
    """Drop every entry whose key is no longer saved (or whose provider has
    no listing). Returns how many were dropped; no write when none."""
    live = {store.entry_key(g, fp) for g in known_groups()
            for fp in credential_groups(records, g)}
    current = store.load(relay_dir)["entries"]
    if all(k in live for k in current):
        return 0
    dropped = [0]

    def _drop(root: dict[str, Any]) -> None:
        for k in [k for k in root["entries"] if k not in live]:
            del root["entries"][k]
            dropped[0] += 1
    store.update(relay_dir, _drop)
    return dropped[0]


async def refresh_provider(relay_dir, records: list[dict], provider: str, *,
                           adapters=None, verify=None, on_discovered=None,
                           timeout: float = PER_KEY_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Refresh every saved key of *provider* in parallel; prune removed keys."""
    group = provider_group(provider)
    if not group:
        return {"provider": provider, "known": False, "keys": []}
    groups = credential_groups(records, group)
    in_use = in_use_ids(records, group)
    try:
        prune(relay_dir, records)
    except OSError as exc:
        _log.warning("model list prune failed (%s)", type(exc).__name__)
    keys = await asyncio.gather(*(
        _refresh_key(relay_dir, group, fp, recs, in_use, adapters=adapters,
                     verify=verify, on_discovered=on_discovered, timeout=timeout)
        for fp, recs in groups.items()))
    return {"provider": group, "known": True, "keys": list(keys)}


async def refresh_all(relay_dir, records: list[dict], providers: list[str] | None = None,
                      **kw) -> list[dict[str, Any]]:
    """Refresh several providers side by side (default: every one with a key)."""
    targets = providers if providers is not None else providers_with_keys(records)
    return list(await asyncio.gather(
        *(refresh_provider(relay_dir, records, p, **kw) for p in targets)))


# ---------------------------------------------------------------------------
# the on-open rule, the background runner, the timer
# ---------------------------------------------------------------------------

def needs_refresh(relay_dir, records: list[dict], provider: str,
                  now: datetime | None = None) -> bool:
    """True when a picker opening *provider* should start a background refresh:
    a key with no saved list, a list older than ``STALE_AFTER_SECONDS``, an
    unusable or future (skewed) stamp -- unless the last attempt failed less
    than ``FAILURE_RETRY_SECONDS`` ago."""
    group = provider_group(provider)
    if not group:
        return False
    now = now or datetime.now(timezone.utc)
    entries = store.load(relay_dir)["entries"]
    for fp in credential_groups(records, group):
        entry = entries.get(store.entry_key(group, fp))
        if entry is None:
            return True
        tried, _ = store.age_seconds(entry.get("last_attempt_at"), now)
        if entry.get("last_error") and tried is not None and tried < FAILURE_RETRY_SECONDS:
            continue
        age, skewed = store.age_seconds(entry.get("updated_at"), now)
        if age is None or skewed or age >= STALE_AFTER_SECONDS:
            return True
    return False


_RUNNING: set[str] = set()
_RUNNING_LOCK = threading.Lock()


def is_refreshing(provider: str) -> bool:
    with _RUNNING_LOCK:
        return provider_group(provider) in _RUNNING


def refresh_in_background(relay_dir, records_fn: Callable[[], list[dict]],
                          provider: str, **kw) -> threading.Thread | None:
    """Start one daemon refresh for *provider*; None when one is already
    running for it or the provider has no listing."""
    group = provider_group(provider)
    if not group:
        return None
    with _RUNNING_LOCK:
        if group in _RUNNING:
            return None
        _RUNNING.add(group)

    def _run() -> None:
        try:
            asyncio.run(refresh_provider(relay_dir, records_fn(), group, **kw))
        except Exception as exc:  # noqa: BLE001 -- a background refresh never kills the IDE
            _log.warning("background model list refresh failed (%s)", type(exc).__name__)
        finally:
            with _RUNNING_LOCK:
                _RUNNING.discard(group)

    thread = threading.Thread(target=_run, daemon=True, name=f"model-list-{group}")
    thread.start()
    return thread


_TIMER: dict[str, Any] = {"thread": None, "stop": None}
_TIMER_LOCK = threading.Lock()


def start_timer(relay_dir, records_fn: Callable[[], list[dict]], *,
                interval: float = TIMER_INTERVAL_SECONDS,
                first_delay: float = TIMER_FIRST_DELAY_SECONDS, **kw) -> threading.Event:
    """Start the periodic refresh once per process; returns its stop event."""
    with _TIMER_LOCK:
        if _TIMER["thread"] is not None and _TIMER["thread"].is_alive():
            return _TIMER["stop"]
        stop = threading.Event()

        def _loop() -> None:
            delay = first_delay
            while not stop.wait(delay):
                delay = interval
                try:
                    records = records_fn()
                    for group in providers_with_keys(records):
                        refresh_in_background(relay_dir, records_fn, group, **kw)
                except Exception as exc:  # noqa: BLE001
                    _log.warning("model list timer tick failed (%s)", type(exc).__name__)

        thread = threading.Thread(target=_loop, daemon=True, name="model-list-timer")
        _TIMER.update(thread=thread, stop=stop)
        thread.start()
        return stop


def read_view(relay_dir, records: list[dict], provider: str,
              extra_in_use: set[str] | None = None) -> dict[str, Any]:
    """The instant answer for *provider* from the store, current keys only."""
    group = provider_group(provider)
    if not group:
        return {"provider": provider, "known": False, "saved": False,
                "updated_at": "", "age_seconds": None, "clock_skew": False,
                "models": [], "sources": []}
    entries = store.load(relay_dir)["entries"]
    mine = [entries[k] for k in (store.entry_key(group, fp)
                                 for fp in credential_groups(records, group))
            if k in entries]
    in_use = in_use_ids(records, group) | set(extra_in_use or ())
    return store.build_view(group, mine, in_use)
