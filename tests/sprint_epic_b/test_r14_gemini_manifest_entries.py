"""R14 (LA-RATIFIED 2026-07-11): the probe-verified current Gemini ids are EXACT
manifest entries (pick-list completeness). ADD-not-prune: the 6-id 200-set was
the operator project's allowlist; old family rows stay (they serve other
surfaces). Axes are verbatim parent copies -- a drift here means someone edited
the ratified data."""
from __future__ import annotations

import json
from pathlib import Path

_ENTRIES = json.loads(Path(
    "server/engine_rebuild/capabilities/manifest_data.json").read_text(
    encoding="utf-8"))["entries"]

# (new exact id, its pre-R14 longest-prefix parent)
_RATIFIED = [
    ("gemini-2.5-flash-lite", "gemini-2.5-flash"),
    ("gemini-3-flash-preview", "gemini-3-flash"),
    ("gemini-3.1-pro-preview", "gemini-3.1-pro"),
]


def test_ratified_entries_exist_with_verbatim_parent_axes():
    for new_id, parent in _RATIFIED:
        assert new_id in _ENTRIES, f"{new_id}: LA-ratified R14 entry missing"
        assert _ENTRIES[new_id]["axes"] == _ENTRIES[parent]["axes"], (
            f"{new_id}: axes must be a VERBATIM copy of {parent} (R14 ratified "
            "parent-copy; a capability change needs its own ratification)")


def test_old_family_rows_not_pruned():
    """ADD-not-prune: the stale-for-THIS-project rows still serve other surfaces."""
    for old in ("gemini-1.5-pro", "gemini-2.0-flash", "gemini-3-flash",
                "gemini-3-pro", "gemini-3.1-pro"):
        assert old in _ENTRIES, f"{old}: pruned -- forbidden by R14"
