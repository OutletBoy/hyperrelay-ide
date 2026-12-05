"""L3 -- the in-repo manifest. Tri-state per [A] axis (absent | offer | deny);
positive-entries-only seeding discipline; exact-id-first then longest-prefix
matching (the audited reference pattern). FAILS LOUD on malformed data."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from server.engine_rebuild.capabilities.profile import AXIS_CLASSES, AxisClass

_DEFAULT_PATH = Path(__file__).parent / "manifest_data.json"
_TRISTATE = {"offer", "deny"}


@dataclass(frozen=True)
class Manifest:
    version: int
    entries: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class ManifestEntryMatch:
    """Merged view for one model id: axes {} when nothing matched (= ABSENT).

    ``meta`` carries the matched entry's ENTRY-LEVEL fields (every key that is
    NOT ``axes`` -- e.g. display_name, knowledge_cutoff). Metadata never enters
    ``axes``/merge_axes (the namespace stays pure for the merge engine); the
    resolver reads it directly. ``exact`` is computed HERE, where the match
    happens (C3-D1): the resolver used to re-derive it by raw string
    comparison, which disagrees with normalised matching exactly on
    cross-spelling exact hits (a dotted row matched by a hyphenated query
    would have lost its exact-only metadata, e.g. display_name).
    ``matched_key`` remains the row's literal spelling for messages/audit."""
    matched_key: str = ""
    axes: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    exact: bool = False


def normalize_model_id(model_id: str) -> str:
    """Canonical lookup spelling: trimmed, lowercased, '.' -> '-'.

    Anthropic model versions circulate dotted in prose (claude-opus-4.8) and
    hyphenated on the API (claude-opus-4-8).  Comparing raw spellings made
    each one resolve its own row -- by 2026-07-28 the manifest carried four
    identical duplicate PAIRS from patching that class one instance at a
    time.  Every comparison in this module goes through here, both sides.
    """
    return (model_id or "").strip().lower().replace(".", "-")


def load_manifest(path: Path | None = None) -> Manifest:
    p = path or _DEFAULT_PATH
    raw = json.loads(p.read_text(encoding="utf-8"))  # raises on garbage: loud
    entries = raw["entries"]
    if not isinstance(entries, dict):
        raise ValueError("manifest entries must be an object")
    for key, entry in entries.items():
        axes = entry.get("axes", {})
        for axis, value in axes.items():
            if axis not in AXIS_CLASSES:
                raise ValueError(f"manifest {key!r}: unknown axis {axis!r}")
            if AXIS_CLASSES[axis] is AxisClass.AUTHORITATIVE and value not in _TRISTATE:
                raise ValueError(
                    f"manifest {key!r}: [A] axis {axis!r} must be 'offer'|'deny', got {value!r}"
                )
    # C3-D1: two keys that normalise identically are ONE model with TWO rows.
    # Identical today, one doc-correction away from silently disagreeing, with
    # the winner decided by which spelling a caller uses.  Fails loud, same as
    # every other malformed-data condition above.
    seen: dict[str, str] = {}
    for key in entries:
        canon = normalize_model_id(key)
        if canon in seen:
            raise ValueError(
                f"manifest keys {seen[canon]!r} and {key!r} normalise to the "
                f"same id {canon!r} -- one model must have one row; merge them."
            )
        seen[canon] = key
    return Manifest(version=int(raw.get("version", 1)), entries=entries)


def _entry_meta(entry: dict[str, Any]) -> dict[str, Any]:
    """Entry-level metadata = every key that is NOT ``axes`` (display_name,
    knowledge_cutoff, ...). Kept separate from axes so metadata never reaches
    the merge engine."""
    return {k: v for k, v in entry.items() if k != "axes"}


def match_manifest(manifest: Manifest, model_id: str) -> ManifestEntryMatch:
    mid = normalize_model_id(model_id)
    if not mid:
        return ManifestEntryMatch()
    # exact first -- both sides normalised, so dotted and hyphenated
    # spellings of one model resolve one row (C3-D1)
    for key, entry in manifest.entries.items():
        if normalize_model_id(key) == mid:
            return ManifestEntryMatch(
                matched_key=key,
                axes=dict(entry.get("axes", {})),
                meta=_entry_meta(entry),
                exact=True,
            )
    # longest-prefix, normalised the same way -- half-applying the
    # normalisation would leave the fallback path with the old defect
    best_key, best_len = "", 0
    for key in manifest.entries:
        k = normalize_model_id(key)
        if mid.startswith(k) and len(k) > best_len:
            best_key, best_len = key, len(k)
    if best_key:
        best_entry = manifest.entries[best_key]
        return ManifestEntryMatch(
            matched_key=best_key,
            axes=dict(best_entry.get("axes", {})),
            meta=_entry_meta(best_entry),
            exact=False,
        )
    return ManifestEntryMatch()
