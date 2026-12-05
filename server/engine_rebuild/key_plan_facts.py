"""Rebuild Engine -- per-(surface, key, project, model) plan facts (modeldefaults-c2, R1).

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
(Revision 2026-11-23 21:12, R1-R5).

Remembers when Google says a key has ``limit: 0`` for a model (the model is not
on this key's plan), persisted atomically to ``<relay_dir>/key_plan_facts.json``:

* Raw API keys are NEVER stored on disk, kept in memory, logged, or returned.
  Buckets are keyed by a salted SHA-256 of ``(surface, key_fingerprint, project)``
  and carry only the one-way ``key_fingerprint`` so Check key can forget all
  facts for a key across surfaces/projects.
* Model ids are normalised via ``bare_model_id`` and lowercased (stripping both
  ``publishers/.../models/`` and ``models/``), so Vertex full paths and bare
  Gemini ids refer to the same fact within their surface.
* Each fact expires at the next midnight Pacific time, stored once when learned
  (a wall clock stepped backwards never extends expiry). Expired facts are
  ignored on read and pruned on write.
* Atomic writes (temp file in same folder + fsync + ``os.replace``), re-read
  when the file's ``(mtime_ns, size)`` signature changes, corrupt or missing
  files read cleanly as empty, and write errors are logged without key material
  and return ``False``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import tempfile
import threading
import time
from typing import Any, Iterable

from server import api_key_store
from server.engine_rebuild import gemini_client_errors as gce, vertex_url

FILENAME = "key_plan_facts.json"
_SCHEMA_VERSION = 1
_BUCKET_SALT = "hr-key-plan-v1:"
_LOG = logging.getLogger(__name__)
_LOCK = threading.RLock()
_CACHE: dict[str, tuple[tuple[int, int] | None, dict[str, Any]]] = {}

_GOOGLE_SURFACES = frozenset({"google", "google_ai_studio", "gemini"})
_VERTEX_SURFACES = frozenset({"vertex", "google_vertex", "vertex_ai"})


def normalize_surface(surface: Any) -> str:
    """Return ``'google'`` or ``'vertex'`` for Google surfaces, else ``''``."""
    raw = getattr(surface, "value", surface)
    if not isinstance(raw, str):
        return ""
    low = raw.strip().lower()
    if low in _GOOGLE_SURFACES:
        return "google"
    if low in _VERTEX_SURFACES:
        return "vertex"
    return ""


def normalize_model(model: Any) -> str:
    """Normalise a model id to its bare lower-case form."""
    if not isinstance(model, str):
        return ""
    bare = vertex_url.bare_model_id(model.strip())
    if bare.lower().startswith("models/"):
        bare = bare[7:]
    return bare.strip().lower()


def _normalize_project(surface: str, vertex_project: Any) -> str:
    if surface != "vertex" or not isinstance(vertex_project, str):
        return ""
    return vertex_project.strip().lower()


def _bucket_id(surface: str, key_fp: str, project: str) -> str:
    payload = f"{_BUCKET_SALT}{surface}:{key_fp}:{project}"
    return hashlib.sha256(payload.encode("utf-8", errors="surrogatepass")).hexdigest()[:32]


def resolve_relay_dir(relay_dir: str | None = None) -> str:
    """Resolve the relay folder without creating stray ``./relay`` under pytest."""
    if relay_dir is not None:
        return str(relay_dir).strip()
    env = os.environ.get("HYPERRELAY_RELAY_DIR", "").strip()
    if env:
        return env
    try:
        from server.routes import shared_state
        rd = str(getattr(shared_state, "relay_dir", "") or "").strip()
        if rd:
            return rd
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ""
    return "./relay"


def _file_path(relay_dir: str | None) -> str:
    base = resolve_relay_dir(relay_dir)
    if not base:
        return ""
    return os.path.join(base, FILENAME)


def zero_limit_words(model: str) -> str:
    """Plain words for a paid/non-free-tier Google ``limit: 0`` refusal."""
    display = vertex_url.model_display(model) if model else "this model"
    return (
        f"Google allows no requests for {display} on this key (limit: 0). "
        "Pick another model, or raise the quota on this key's plan."
    )


def save_refusal_words(model: str) -> str:
    """Plain words for an HTTP 409 save refusal (R4)."""
    display = vertex_url.model_display(model) if model else "This model"
    return (
        f"{display} is not on this key's plan: Google allows it no requests "
        "on this key. Pick another model, or use a paid key and press Check key."
    )


def _empty_doc() -> dict[str, Any]:
    return {"version": _SCHEMA_VERSION, "keys": {}}


def _stat_sig(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _is_live_entry(entry: Any, now: float) -> bool:
    if not isinstance(entry, dict):
        return False
    exp = entry.get("expires_at")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return False
    if not math.isfinite(exp):
        return False
    return now < float(exp)


def _load_locked(path: str) -> dict[str, Any]:
    sig = _stat_sig(path)
    cached = _CACHE.get(path)
    if cached is not None and cached[0] == sig:
        return cached[1]
    if sig is None:
        doc = _empty_doc()
        _CACHE[path] = (None, doc)
        return doc
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("key_plan_facts: unreadable file (%s); treating as empty", type(exc).__name__)
        doc = _empty_doc()
        _CACHE[path] = (sig, doc)
        return doc
    if not isinstance(raw, dict) or not isinstance(raw.get("keys"), dict):
        _LOG.warning("key_plan_facts: malformed schema; treating as empty")
        doc = _empty_doc()
        _CACHE[path] = (sig, doc)
        return doc
    clean_keys: dict[str, dict[str, Any]] = {}
    for bid, bucket in raw["keys"].items():
        if not isinstance(bid, str) or not isinstance(bucket, dict):
            continue
        models = bucket.get("models")
        if not isinstance(models, dict):
            continue
        clean_models = {
            str(m): dict(v)
            for m, v in models.items()
            if isinstance(m, str) and isinstance(v, dict)
        }
        if clean_models:
            clean_keys[bid] = {
                "key_fp": str(bucket.get("key_fp") or ""),
                "surface": str(bucket.get("surface") or ""),
                "models": clean_models,
            }
    doc = {"version": _SCHEMA_VERSION, "keys": clean_keys}
    _CACHE[path] = (sig, doc)
    return doc


def _prune_doc(doc: dict[str, Any], now: float) -> dict[str, Any]:
    kept_keys: dict[str, dict[str, Any]] = {}
    for bid, bucket in doc.get("keys", {}).items():
        if not isinstance(bucket, dict):
            continue
        models = bucket.get("models")
        if not isinstance(models, dict):
            continue
        live_models = {m: dict(v) for m, v in models.items() if _is_live_entry(v, now)}
        if live_models:
            kept_keys[bid] = {
                "key_fp": str(bucket.get("key_fp") or ""),
                "surface": str(bucket.get("surface") or ""),
                "models": live_models,
            }
    return {"version": _SCHEMA_VERSION, "keys": kept_keys}


def _write_locked(path: str, doc: dict[str, Any]) -> bool:
    parent = os.path.dirname(path) or "."
    tmp_path = ""
    try:
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".key_plan_facts.", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp_path, path)
        tmp_path = ""
        _CACHE[path] = (_stat_sig(path), doc)
        return True
    except OSError as exc:
        _LOG.warning("key_plan_facts: write failed (%s)", type(exc).__name__)
        return False
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def learn(
    surface: Any,
    api_key: str,
    model: str,
    *,
    vertex_project: str = "",
    reason: str = "",
    relay_dir: str | None = None,
    now: float | None = None,
) -> bool:
    """Record a ``limit: 0`` plan fact for ``(surface, api_key, project, model)``."""
    norm_surface = normalize_surface(surface)
    norm_model = normalize_model(model)
    if not norm_surface or not norm_model or not isinstance(api_key, str) or not api_key.strip():
        return False
    path = _file_path(relay_dir)
    if not path:
        return False
    ts = float(time.time() if now is None else now)
    key_fp = api_key_store.fingerprint(api_key.strip())
    proj = _normalize_project(norm_surface, vertex_project)
    bid = _bucket_id(norm_surface, key_fp, proj)
    expires_at = float(gce.next_pacific_midnight(ts))
    entry = {
        "reason": str(reason or "").strip() or zero_limit_words(norm_model),
        "learned_at": ts,
        "expires_at": expires_at,
    }
    with _LOCK:
        doc = _prune_doc(_load_locked(path), ts)
        bucket = doc["keys"].setdefault(
            bid, {"key_fp": key_fp, "surface": norm_surface, "models": {}},
        )
        bucket["key_fp"] = key_fp
        bucket["surface"] = norm_surface
        bucket["models"][norm_model] = entry
        return _write_locked(path, doc)


def clear(
    surface: Any,
    api_key: str,
    model: str,
    *,
    vertex_project: str = "",
    relay_dir: str | None = None,
    now: float | None = None,
) -> bool:
    """Clear a single ``(surface, api_key, project, model)`` fact after a good send."""
    norm_surface = normalize_surface(surface)
    norm_model = normalize_model(model)
    if not norm_surface or not norm_model or not isinstance(api_key, str) or not api_key.strip():
        return False
    path = _file_path(relay_dir)
    if not path:
        return False
    ts = float(time.time() if now is None else now)
    key_fp = api_key_store.fingerprint(api_key.strip())
    proj = _normalize_project(norm_surface, vertex_project)
    bid = _bucket_id(norm_surface, key_fp, proj)
    with _LOCK:
        doc = _load_locked(path)
        bucket = doc["keys"].get(bid)
        if not bucket or norm_model not in bucket.get("models", {}):
            return False
        pruned = _prune_doc(doc, ts)
        pb = pruned["keys"].get(bid)
        if pb and norm_model in pb["models"]:
            del pb["models"][norm_model]
            if not pb["models"]:
                del pruned["keys"][bid]
        return _write_locked(path, pruned)


def forget_fingerprint(
    key_fp: str,
    *,
    relay_dir: str | None = None,
    now: float | None = None,
) -> bool:
    """Forget every learned fact for a key fingerprint across all surfaces/projects."""
    if not isinstance(key_fp, str) or not key_fp.strip():
        return False
    path = _file_path(relay_dir)
    if not path:
        return False
    target = key_fp.strip()
    ts = float(time.time() if now is None else now)
    with _LOCK:
        doc = _load_locked(path)
        matched = [bid for bid, b in doc["keys"].items() if b.get("key_fp") == target]
        if not matched:
            return False
        pruned = _prune_doc(doc, ts)
        for bid in list(pruned["keys"].keys()):
            if pruned["keys"][bid].get("key_fp") == target:
                del pruned["keys"][bid]
        return _write_locked(path, pruned)


def forget_key(
    api_key: str,
    *,
    relay_dir: str | None = None,
    now: float | None = None,
) -> bool:
    """Forget every learned fact for a raw API key across all surfaces/projects."""
    if not isinstance(api_key, str) or not api_key.strip():
        return False
    return forget_fingerprint(
        api_key_store.fingerprint(api_key.strip()), relay_dir=relay_dir, now=now,
    )


def facts_for(
    surface: Any,
    api_key: str,
    *,
    vertex_project: str = "",
    relay_dir: str | None = None,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Return live ``{norm_model: fact_dict}`` for ``(surface, api_key, project)``."""
    norm_surface = normalize_surface(surface)
    if not norm_surface or not isinstance(api_key, str) or not api_key.strip():
        return {}
    path = _file_path(relay_dir)
    if not path:
        return {}
    ts = float(time.time() if now is None else now)
    key_fp = api_key_store.fingerprint(api_key.strip())
    proj = _normalize_project(norm_surface, vertex_project)
    bid = _bucket_id(norm_surface, key_fp, proj)
    with _LOCK:
        doc = _load_locked(path)
        bucket = doc["keys"].get(bid)
        if not bucket:
            return {}
        return {
            m: dict(entry)
            for m, entry in bucket.get("models", {}).items()
            if _is_live_entry(entry, ts)
        }


def fact_for(
    surface: Any,
    api_key: str,
    model: str,
    *,
    vertex_project: str = "",
    relay_dir: str | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Return the live fact dict for ``(surface, api_key, project, model)``, else ``None``."""
    norm_model = normalize_model(model)
    if not norm_model:
        return None
    return facts_for(
        surface, api_key, vertex_project=vertex_project, relay_dir=relay_dir, now=now,
    ).get(norm_model)


def all_keys_fact(
    surface: Any,
    creds: Iterable[tuple[str, str]],
    model: str,
    *,
    relay_dir: str | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Return a live fact iff EVERY credential in ``creds`` has a live fact for ``model``."""
    norm_surface = normalize_surface(surface)
    norm_model = normalize_model(model)
    if not norm_surface or not norm_model:
        return None
    clean_creds = [
        (k.strip(), str(p or "").strip())
        for k, p in (creds or ())
        if isinstance(k, str) and k.strip()
    ]
    if not clean_creds:
        return None
    first_fact: dict[str, Any] | None = None
    for raw_key, proj in clean_creds:
        fact = fact_for(
            norm_surface, raw_key, norm_model,
            vertex_project=proj, relay_dir=relay_dir, now=now,
        )
        if fact is None:
            return None
        if first_fact is None:
            first_fact = fact
    return first_fact


def mark_model_rows(
    rows: Iterable[dict[str, Any]],
    surface: Any,
    creds: Iterable[tuple[str, str]],
    *,
    relay_dir: str | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Return fresh row copies with ``not_on_plan`` marked where every cred has a live fact."""
    norm_surface = normalize_surface(surface)
    cred_list = [
        (k.strip(), str(p or "").strip())
        for k, p in (creds or ())
        if isinstance(k, str) and k.strip()
    ]
    out: list[dict[str, Any]] = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        copy = dict(row)
        copy.pop("not_on_plan", None)
        copy.pop("not_on_plan_reason", None)
        mid = copy.get("model_id") or ""
        if norm_surface and cred_list and isinstance(mid, str) and mid:
            fact = all_keys_fact(
                norm_surface, cred_list, mid, relay_dir=relay_dir, now=now,
            )
            if fact is not None:
                copy["not_on_plan"] = True
                copy["not_on_plan_reason"] = str(fact.get("reason") or "").strip() or zero_limit_words(mid)
        out.append(copy)
    return out
