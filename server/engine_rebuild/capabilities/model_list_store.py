"""The saved model list (modelcache MC-1) -- one list per provider key, on disk.

Every model picker (chat model picker, phone model sheet, Settings Add model,
the dashboard seat Model control) opens from THIS file at once, and a
background refresh keeps it current (stale-while-revalidate). This module is
the storage half only: load / save / the pure rules for folding a fresh
listing into a saved one, and the read view. Network and scheduling live in
``model_list_refresh.py``; the HTTP surface in ``server/routes/model_list.py``.

File: ``<relay_dir>/model_list_cache.json``::

    {"version": 1,
     "entries": {
       "<provider>:<fingerprint>": {
         "provider": "xai", "fingerprint": "fp-...",
         "updated_at": "<ISO, last SUCCESSFUL listing>",
         "last_attempt_at": "<ISO, last attempt of any outcome>",
         "last_error": "" | "<exception class or reason, never a message>",
         "truncated": false,
         "models": [{"model_id", "display_name", "first_seen",
                     "new": bool, "withdrawn_at": "" | ISO}]}}}

Rules:

* Keyed by the key's FINGERPRINT (a salted digest), never the secret.
* A failed or empty listing never wipes a saved list; it records why.
* An id that appears after the first successful fill is ``new`` until a
  picker marks it seen; the first fill itself marks nothing new.
* An id the provider stops listing is kept with ``withdrawn_at``; the read
  view shows it (flagged ``withdrawn``) only while something still uses it,
  and a refresh drops it once unused past ``WITHDRAWN_RETENTION_SECONDS``.
* A corrupt, unreadable or wrong-shaped file reads as empty and is rewritten
  whole on the next save -- never a crash.
* Every write is atomic (tempfile + ``os.replace``) under one process-wide
  lock, so two refreshes finishing together never tear the file or lose each
  other's entry.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

_log = logging.getLogger(__name__)

STORE_FILENAME = "model_list_cache.json"
SCHEMA_VERSION = 1
#: A list larger than this is stored truncated and says so (``truncated``).
MAX_MODELS_PER_ENTRY = 5000
#: A withdrawn, unused id is dropped from the file after this long.
WITHDRAWN_RETENTION_SECONDS = 90 * 24 * 3600
#: ``updated_at`` this far in the FUTURE is treated as clock skew.
CLOCK_SKEW_TOLERANCE_SECONDS = 300

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# time helpers
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso(value: Any) -> datetime | None:
    """An aware datetime, or None for empty / unparseable input."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_seconds(value: Any, now: datetime | None = None) -> tuple[float | None, bool]:
    """(age in seconds, skewed). Age is None when *value* is unusable; a
    future stamp beyond the tolerance reads as age 0 with ``skewed`` True."""
    stamp = parse_iso(value)
    if stamp is None:
        return None, False
    now = now or datetime.now(timezone.utc)
    age = (now - stamp).total_seconds()
    if age < -CLOCK_SKEW_TOLERANCE_SECONDS:
        return 0.0, True
    return max(age, 0.0), False


# ---------------------------------------------------------------------------
# file I/O
# ---------------------------------------------------------------------------

def store_path(relay_dir: str | os.PathLike | None) -> Path:
    base = Path(relay_dir or os.environ.get("HYPERRELAY_RELAY_DIR", "./relay"))
    return base / STORE_FILENAME


def _empty() -> dict[str, Any]:
    return {"version": SCHEMA_VERSION, "entries": {}}


def load(relay_dir) -> dict[str, Any]:
    """The whole store; an empty one on absent / unreadable / corrupt input."""
    path = store_path(relay_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as exc:
        _log.warning("model list store unreadable (%s); treating as empty",
                     type(exc).__name__)
        return _empty()
    try:
        root = json.loads(raw)
    except ValueError:
        _log.warning("model list store corrupt; treating as empty")
        return _empty()
    if not isinstance(root, dict) or not isinstance(root.get("entries"), dict):
        return _empty()
    entries = {k: v for k, v in root["entries"].items()
               if isinstance(k, str) and _entry_ok(v)}
    return {"version": SCHEMA_VERSION, "entries": entries}


def _entry_ok(entry: Any) -> bool:
    return (isinstance(entry, dict) and isinstance(entry.get("models"), list)
            and isinstance(entry.get("provider"), str)
            and isinstance(entry.get("fingerprint"), str))


def save(relay_dir, root: dict[str, Any]) -> None:
    """Atomic whole-file write. Raises on a permanent write failure."""
    path = store_path(relay_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".model_list_cache.",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(root, fh, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace_with_retry(src: str, dst: str, attempts: int = 5) -> None:
    """``os.replace`` absorbing Windows' transient PermissionError while a
    reader or an indexer holds the destination for a moment."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def update(relay_dir, mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Load, mutate in place, save -- one read-modify-write under the lock."""
    with _LOCK:
        root = load(relay_dir)
        mutate(root)
        save(relay_dir, root)
        return root


def entry_key(provider: str, fingerprint: str) -> str:
    return f"{provider}:{fingerprint}"


# ---------------------------------------------------------------------------
# pure folding rules
# ---------------------------------------------------------------------------

def new_entry(provider: str, fingerprint: str) -> dict[str, Any]:
    return {"provider": provider, "fingerprint": fingerprint, "updated_at": "",
            "last_attempt_at": "", "last_error": "", "truncated": False,
            "models": []}


def apply_success(entry: dict[str, Any], fresh: Iterable[dict[str, Any]],
                  stamp: str, in_use: set[str] | frozenset = frozenset()) -> None:
    """Fold a SUCCESSFUL, NON-EMPTY listing into *entry* in place."""
    first_fill = not entry.get("updated_at")
    prior = {m.get("model_id"): m for m in entry.get("models", [])
             if isinstance(m, dict) and m.get("model_id")}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    truncated = False
    for m in fresh:
        mid = (m.get("model_id") or "").strip() if isinstance(m, dict) else ""
        if not mid or mid in seen:
            continue
        if len(rows) >= MAX_MODELS_PER_ENTRY:
            truncated = True
            break
        seen.add(mid)
        old = prior.get(mid)
        rows.append({
            "model_id": mid,
            "display_name": m.get("display_name") or (old or {}).get("display_name", ""),
            "first_seen": (old or {}).get("first_seen") or stamp,
            "new": bool(old.get("new")) if old else (not first_fill),
            "withdrawn_at": "",
        })
    now = parse_iso(stamp) or datetime.now(timezone.utc)
    for mid, old in prior.items():
        if mid in seen:
            continue
        gone_since = old.get("withdrawn_at") or stamp
        age, _ = age_seconds(gone_since, now)
        if mid not in in_use and age is not None and age > WITHDRAWN_RETENTION_SECONDS:
            continue  # long gone and nothing uses it
        if truncated and not old.get("withdrawn_at"):
            continue  # cut by the cap, not withdrawn -- do not claim otherwise
        rows.append({**old, "new": False, "withdrawn_at": gone_since})
    entry["models"] = rows
    entry["updated_at"] = stamp
    entry["last_attempt_at"] = stamp
    entry["last_error"] = ""
    entry["truncated"] = truncated


def apply_failure(entry: dict[str, Any], reason: str, stamp: str) -> None:
    """Record a failed / empty attempt; the saved models are left untouched."""
    entry["last_attempt_at"] = stamp
    entry["last_error"] = reason or "unknown"


def mark_seen(entry: dict[str, Any], model_ids: set[str]) -> bool:
    """Clear ``new`` on the given ids; True when anything changed."""
    changed = False
    for m in entry.get("models", []):
        if m.get("model_id") in model_ids and m.get("new"):
            m["new"] = False
            changed = True
    return changed


# ---------------------------------------------------------------------------
# the read view
# ---------------------------------------------------------------------------

def build_view(provider: str, entries: list[dict[str, Any]], in_use: set[str],
               now: datetime | None = None) -> dict[str, Any]:
    """The picker's answer for *provider* from its current keys' entries.

    One row per model id across every key: ``new`` when any key calls it new;
    ``withdrawn`` only when EVERY key that knows it has withdrawn it, and then
    only listed while *in_use* holds it. ``updated_at`` is the OLDEST
    successful refresh across the keys, so "updated N min ago" never
    overstates freshness.
    """
    now = now or datetime.now(timezone.utc)
    rows: dict[str, dict[str, Any]] = {}
    sources: list[dict[str, Any]] = []
    stamps: list[str] = []
    skewed_any = False
    for entry in entries:
        age, skewed = age_seconds(entry.get("updated_at"), now)
        skewed_any = skewed_any or skewed
        if entry.get("updated_at") and age is not None:
            stamps.append(entry["updated_at"])
        sources.append({
            "fingerprint": entry.get("fingerprint", ""),
            "updated_at": entry.get("updated_at", ""),
            "last_attempt_at": entry.get("last_attempt_at", ""),
            "error": entry.get("last_error", ""),
            "count": len(entry.get("models", [])),
            "truncated": bool(entry.get("truncated")),
        })
        for m in entry.get("models", []):
            mid = m.get("model_id")
            if not mid:
                continue
            withdrawn = bool(m.get("withdrawn_at"))
            row = rows.get(mid)
            if row is None:
                rows[mid] = {"model_id": mid,
                             "display_name": m.get("display_name") or "",
                             "new": bool(m.get("new")) and not withdrawn,
                             "withdrawn": withdrawn}
                continue
            row["withdrawn"] = row["withdrawn"] and withdrawn
            row["new"] = (row["new"] or bool(m.get("new"))) and not row["withdrawn"]
            if not row["display_name"] and m.get("display_name"):
                row["display_name"] = m["display_name"]
    models = [r for r in rows.values() if not r["withdrawn"] or r["model_id"] in in_use]
    models.sort(key=lambda r: r["model_id"])
    oldest = min(stamps, key=lambda s: parse_iso(s)) if stamps else ""
    age, _ = age_seconds(oldest, now)
    return {
        "provider": provider,
        "known": True,
        "saved": bool(stamps),
        "updated_at": oldest,
        "age_seconds": None if age is None else int(age),
        "clock_skew": skewed_any,
        "models": models,
        "sources": sources,
    }
