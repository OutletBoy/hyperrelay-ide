"""server/engine_rebuild/sidecar_sweep.py -- Orphan/stale .fork-backup sidecar
retention sweep (Track-3 S7b).

CONFIRM-GATED: this module DETECTS beyond-retention sidecars and DELETES only
the explicit candidate list handed to it. It NEVER auto-deletes on a timer. The
human confirm happens at the route/UI boundary (the Storage & Cleanup panel).
Deleting a sidecar is CAPABILITY-loss (manual un-revert), not data-loss -- the
user already chose to discard that tail via revert.

Retention predicate (OR -- the more retentive of the two): a sidecar is KEPT if
it is among the `keep_n` most-recent-by-mtime for its chat OR younger than
`max_age_days`. A CANDIDATE is one that is NEITHER. Recency + age both use file
mtime (robust; no filename-timestamp parsing). The chat_uuid is parsed from the
name ONLY to GROUP attributed sidecars per chat. Legacy timestamp-only sidecars
(unattributable) are judged by age alone (no per-chat rank).
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

_log = logging.getLogger(__name__)

# .fork-backup-<32hex chat_uuid>-<...>.json  (attributed)
_ATTRIBUTED = re.compile(r"^\.fork-backup-([0-9a-f]{32})-.*\.json$")
# any .fork-backup sidecar (attributed OR legacy timestamp-only)
_ANY_SIDECAR = re.compile(r"^\.fork-backup-.*\.json$")

_DEFAULT_KEEP_N = 5  # LA-confirmed 2026-06-23 (per chat)
_DEFAULT_MAX_AGE_DAYS = 30
_SECONDS_PER_DAY = 86400


@dataclass
class SidecarCandidate:
    path: str
    chat_uuid: Optional[str]  # None == legacy unattributable
    size_bytes: int
    mtime: float


def scan_orphan_sidecars(
    chats_dir: str,
    *,
    keep_n: int = _DEFAULT_KEEP_N,
    max_age_days: int = _DEFAULT_MAX_AGE_DAYS,
    now: Optional[float] = None,
) -> dict:
    """Detect beyond-retention .fork-backup sidecars under *chats_dir*.

    Returns {"candidates": [SidecarCandidate...], "count": int,
             "storage_bytes": int}. `count` == number of beyond-retention
    backups (each is one saved revert-backup; there is NO in-app restore today).
    """
    now = time.time() if now is None else now
    age_cutoff = now - max_age_days * _SECONDS_PER_DAY
    base = Path(chats_dir)

    groups: dict = {}
    try:
        entries = list(base.iterdir())
    except OSError as exc:
        _log.warning("sidecar_sweep: scan dir failed %s: %s", chats_dir, exc)
        return {"candidates": [], "count": 0, "storage_bytes": 0}

    for p in entries:
        name = p.name
        if not _ANY_SIDECAR.match(name):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        m = _ATTRIBUTED.match(name)
        uuid = m.group(1) if m else None
        groups.setdefault(uuid, []).append(
            SidecarCandidate(path=str(p), chat_uuid=uuid,
                             size_bytes=st.st_size, mtime=st.st_mtime)
        )

    candidates: List[SidecarCandidate] = []
    for uuid, items in groups.items():
        items.sort(key=lambda c: c.mtime, reverse=True)  # most-recent first
        for idx, c in enumerate(items):
            among_recent = uuid is not None and idx < keep_n
            younger = c.mtime >= age_cutoff
            if not among_recent and not younger:
                candidates.append(c)

    return {
        "candidates": candidates,
        "count": len(candidates),
        "storage_bytes": sum(c.size_bytes for c in candidates),
    }


def delete_sidecars(paths) -> dict:
    """Delete the EXACT candidate paths handed in. Best-effort per file (a
    failed unlink is logged + skipped -- the file survives for the next sweep).

    DEFENSE-IN-DEPTH: a path whose basename is not a .fork-backup-*.json sidecar
    is REFUSED (never unlinked) -- the caller must only pass scan candidates, and
    this guard makes a mis-call non-destructive.
    """
    removed = 0
    freed = 0
    for sp in paths:
        p = Path(sp)
        if not _ANY_SIDECAR.match(p.name):
            _log.warning("sidecar_sweep: REFUSED non-sidecar path %s", sp)
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        try:
            p.unlink()
            removed += 1
            freed += size
        except FileNotFoundError:
            pass
        except OSError as exc:
            _log.warning("sidecar_sweep: unlink failed %s: %s", sp, exc)
    return {"sidecars_removed": removed, "bytes_freed": freed}
