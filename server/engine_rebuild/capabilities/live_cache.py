"""L2 cache READER. B1 ships the reader only -- adapters/writers land in B4.
Missing cache file or missing model entry = empty layer (resolver degrades
through manifest -> floor with honest provenance). Read-only, synchronous,
pure given the snapshot -- resolution never performs network I/O (spec Sec 6)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from server.engine_rebuild.capabilities.manifest import normalize_model_id


def _cache_path(relay_dir: str | None = None) -> Path:
    base = Path(relay_dir or os.environ.get("HYPERRELAY_RELAY_DIR", "./relay"))
    return base / "capability_cache.json"


def _read_models(relay_dir: str | None = None) -> dict[str, Any]:
    """The cache's models mapping; {} on absent/unreadable/corrupt/wrong-shape.

    A valid JSON document is not necessarily a valid cache: a partial write or
    legacy shape can yield a top-level list, or a non-dict "models" value, and
    json.loads succeeds on both. Every reader in this module degrades through
    this single guard so the "never raises" contract holds for ALL corrupt
    shapes, not just unparseable ones (ii-c CQ finding #1, 2026-07-11).
    """
    p = _cache_path(relay_dir)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    models = raw.get("models")
    return models if isinstance(models, dict) else {}


def _live_entry(model_id: Any, relay_dir: str | None) -> Any:
    """The cache entry for *model_id*: the exact id first, else the one entry
    whose id matches in the manifest's spelling (``normalize_model_id``:
    case, and "." against "-") -- a provider lists ``gpt-5-5`` and a person
    types ``GPT-5.5`` (modelsense-floor attempt 3, item 8). Two entries that
    spell the same id two ways are ambiguous: no folded match."""
    wanted = (model_id if isinstance(model_id, str) else "").strip()
    if not wanted:
        return None
    models = _read_models(relay_dir)
    entry = models.get(wanted)
    if entry is not None:
        return entry
    folded = normalize_model_id(wanted)
    hits = [v for k, v in models.items() if isinstance(k, str) and normalize_model_id(k) == folded]
    return hits[0] if len(hits) == 1 else None


def live_layer(model_id: str, relay_dir: str | None = None) -> dict[str, Any]:
    """Partial profile for model_id from the on-disk L2 cache; {} when absent."""
    entry = _live_entry(model_id, relay_dir)
    axes = entry.get("axes") if isinstance(entry, dict) else None
    # A malformed value (a list, a string, a number) is no layer at all: the
    # model keeps its manifest row or the floor, and resolve() never raises
    # (modelsense-floor attempt 3, item 7).
    return dict(axes) if isinstance(axes, dict) else {}


def live_catalog(relay_dir: str | None = None) -> dict[str, str]:
    """The FULL L2 catalog as {model_id: display_name} ; {} when absent/corrupt.

    Added for the B5-ii-c live-union fix (LA live-caught 2026-07-11): a model
    discovered LIVE by an earlier detect/refresh (e.g. a day-one grok release)
    must appear in the known-models pick lists for its provider on a LATER
    manual add -- the cache is the only place the live discovery survives.
    display_name values were sanitized at write time (cache_writer's single
    sanitization point). Read-only; never raises.
    """
    out: dict[str, str] = {}
    for model_id, entry in _read_models(relay_dir).items():
        if not isinstance(entry, dict) or not isinstance(model_id, str):
            continue
        name = entry.get("display_name", "")
        out[model_id.strip()] = name if isinstance(name, str) else ""
    return out


def live_display_name(model_id: str, relay_dir: str | None = None) -> str:
    """The L2 cache entry's stored marketing name for model_id; "" when absent.

    Separate from ``live_layer`` (which returns axes ONLY -- merge consumes axes)
    so the R2 display_name gap is filled without disturbing the merge input.
    Absent file / entry / field / corrupt cache all degrade to "" (never raises).
    The value is ALREADY sanitized at write time (cache_writer's single
    sanitization point); this reader adds no second bound.
    """
    entry = _live_entry(model_id, relay_dir)
    if not isinstance(entry, dict):
        return ""
    name = entry.get("display_name", "")
    return name if isinstance(name, str) else ""
