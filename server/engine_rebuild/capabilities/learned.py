"""LEARNED -- what a provider refused for one model, kept across restarts.

newmodels N3 (the LA 2026-11-14). A model with no row of its own is sent the
settings its line's newest model takes (ASSUMED) and its route's facts
(ROUTE). When the provider answers a 400 naming one of those settings, the
bridge (``provider_field_retry``) records the refusal here and the resolver
narrows that axis from then on. Deny-only: a boolean axis is stored False, the
output limit as the number the provider named (or None: "not known after
all"), the Gemini level list as "none" (read back as ``()``: no level is
sent; reasonday-b); merge.py applies it only where ASSUMED or ROUTE decided the axis, so a
manifest row or the provider's own listing that appears later wins at once.

One file in the runtime folder (``capability_learned.json`` beside the
capability cache; the folder is ``relay_dir`` or ``HYPERRELAY_RELAY_DIR``,
never anything from the model id). Keyed by route and model, in the
manifest's spelling, so a dotted and a dashed id are one model and Anthropic
direct and Vertex are two routes. Reads never raise (a missing, torn or
foreign file is "nothing learned") and are cached on the file's size and
time; writes read, merge and replace the file atomically under one lock, so
two turns learning at once both keep theirs. Bounded: the oldest entries go
past ``_MAX_MODELS`` (the key is reachable from a typed model id).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from server.engine_rebuild.capabilities.cache_writer import _atomic_write  # house atomic save
from server.engine_rebuild.capabilities.manifest import normalize_model_id

_log = logging.getLogger(__name__)

FILENAME = "capability_learned.json"
_VERSION = 1
_MAX_MODELS = 2048
# The axes a refusal may narrow: those a request builder turns into a field
# the provider can refuse (provider_field_retry maps each field to these).
DENIABLE = frozenset({
    "thinking_supported", "thinking_adaptive", "thinking_progress_updates",
    "thinking_block_binding", "effort_supported", "native_search",
    "search_max_uses_supported", "max_output_tokens", "tool_calling",
    "thinking_levels", "thinking_budget_control",
})
_NUMERIC = frozenset({"max_output_tokens"})
# A list axis is only ever denied whole: stored as this word, read back as ().
_LISTS = frozenset({"thinking_levels"})
_NO_LIST = "none"

_LOCK = threading.Lock()
_READ_CACHE: dict[str, tuple[tuple[int, int], dict[str, dict[str, Any]]]] = {}


def learned_path(relay_dir: str | None = None) -> Path:
    base = Path(relay_dir or os.environ.get("HYPERRELAY_RELAY_DIR", "./relay"))
    return base / FILENAME


def _key(routing: str, model_id: Any) -> str:
    mid = normalize_model_id(model_id if isinstance(model_id, str) else "")
    return f"{(routing or '').strip().lower()}:{mid}" if mid else ""


def _clean(entry: Any) -> dict[str, Any]:
    """Only well-formed denials survive a read: a boolean axis as False, the
    limit as a positive int or None, a list axis as () (stored "none"; a
    caller may pass ()). Anything else is dropped, never raised."""
    if not isinstance(entry, dict):
        return {}
    denies = entry.get("deny")
    out: dict[str, Any] = {}
    for axis, value in (denies.items() if isinstance(denies, dict) else ()):
        if axis not in DENIABLE:
            continue
        if axis in _LISTS:
            if value == _NO_LIST or (isinstance(value, tuple) and not value):
                out[axis] = ()
        elif axis in _NUMERIC:
            if value is None or (isinstance(value, int) and not isinstance(value, bool)
                                 and value > 0):
                out[axis] = value
        elif value is False:
            out[axis] = False
    return out


def _read(path: Path) -> dict[str, dict[str, Any]]:
    """The models mapping as stored ({} on missing, torn or foreign)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    models = raw.get("models") if isinstance(raw, dict) else None
    return models if isinstance(models, dict) else {}


def _models(path: Path) -> dict[str, dict[str, Any]]:
    try:
        st = path.stat()
    except OSError:
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _READ_CACHE.get(str(path))
    if hit is not None and hit[0] == stamp:
        return hit[1]
    models = _read(path)
    if len(_READ_CACHE) >= 16:              # one folder in use; tests make many
        _READ_CACHE.clear()
    _READ_CACHE[str(path)] = (stamp, models)
    return models


def learned_layer(routing: str, model_id: Any,
                  relay_dir: str | None = None) -> dict[str, Any]:
    """The denials learned for *model_id* on *routing*: {axis: False | int |
    None | ()}; {} when none. Never raises."""
    key = _key(routing, model_id)
    if not key:
        return {}
    return _clean(_models(learned_path(relay_dir)).get(key))


def record_denial(routing: str, model_id: Any, denies: dict[str, Any],
                  relay_dir: str | None = None) -> bool:
    """Add *denies* to what is learned for *model_id* on *routing*. True when
    saved; False (logged, never raised) when there was nothing valid to save
    or the file could not be written -- the turn's own retry runs either way."""
    key = _key(routing, model_id)
    wanted = _clean({"deny": denies})
    if not key or not wanted:
        return False
    path = learned_path(relay_dir)
    with _LOCK:
        models = dict(_read(path))          # fresh, never the read cache
        entry = models.pop(key, None)
        merged = _clean(entry)
        for axis, value in wanted.items():
            old = merged.get(axis)
            if axis in _NUMERIC and isinstance(old, int) and isinstance(value, int):
                value = min(old, value)     # a limit only ever goes down
            merged[axis] = value
        stored = {a: (_NO_LIST if a in _LISTS else v) for a, v in merged.items()}
        models[key] = {"deny": stored, "at": int(time.time())}
        while len(models) > _MAX_MODELS:
            models.pop(next(iter(models)), None)
        _READ_CACHE.pop(str(path), None)
        try:
            _atomic_write(path, {"version": _VERSION, "models": models})
        except OSError as exc:
            _log.warning(
                "could not save what %s refused for model %r (%s); it is left "
                "out of this reply and will be asked again next time",
                routing, model_id, type(exc).__name__)
            return False
    return True


def clear(routing: str, model_id: Any, relay_dir: str | None = None) -> bool:
    """Forget everything learned for *model_id* on *routing* (the person
    resets the model). True when something was removed and saved."""
    key = _key(routing, model_id)
    if not key:
        return False
    path = learned_path(relay_dir)
    with _LOCK:
        models = dict(_read(path))
        if models.pop(key, None) is None:
            return False
        _READ_CACHE.pop(str(path), None)
        try:
            _atomic_write(path, {"version": _VERSION, "models": models})
        except OSError as exc:
            _log.warning("could not clear what was learned for %r (%s)",
                         model_id, type(exc).__name__)
            return False
    return True


# A model id as a Vertex seat may spell it (its own bare id resolves on the
# provider's direct route; the publisher path resolves on Vertex).
_VERTEX_PATHS = ("publishers/google/models/", "publishers/anthropic/models/")


def forget(model_id: Any, relay_dir: str | None = None) -> bool:
    """Forget what was learned for *model_id* under every key a seat could
    have recorded it with: the id as given and, for a bare id, its Vertex
    publisher path (and the reverse). True when anything was removed."""
    from server.engine_rebuild.capabilities.resolver import route_and_id  # leaf->spine
    mid = model_id.strip() if isinstance(model_id, str) else ""
    if not mid:
        return False
    bare = next((mid[len(p):] for p in _VERTEX_PATHS if mid.lower().startswith(p)), mid)
    spellings = {mid, bare, *(p + bare for p in _VERTEX_PATHS)}
    removed = False
    for spelling in sorted(spellings):
        removed = clear(*route_and_id(spelling), relay_dir=relay_dir) or removed
    return removed
