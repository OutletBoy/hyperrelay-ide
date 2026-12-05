"""L2 capability cache WRITER -- write-on-success (spec Sec 10).

Read-modify-write of the B1 ``live_cache`` file (``capability_cache.json``).
The resolver only READS this cache; B4-ii is the write side of the add/refresh
path. Semantics (all binding):

- **Write-on-success.** An EMPTY discovery list is a NO-OP, never a wipe -- a
  failed or empty refresh must never destroy the last-good cache (spec Sec 10,
  addendum R4). This holds even over a corrupt existing file.
- **Per-model upsert.** Each discovered model's entry is updated; every OTHER
  model's entry is preserved. Never a wholesale replacement -- this is what
  lets a discontinued model's last-good entry survive so a still-selected agent
  keeps resolving (Sec-15 warn-don't-swap depends on it).
- **Per-axis merge (vertexroster F1).** Within one entry, each axis the write
  CARRIES lands (``False`` / ``0`` are data); an axis it lacks, or carries as
  ``None`` / ``""`` / an empty container, never erases the stored value. Two
  surfaces can list the same bare id (a Vertex row often has no axes, AI Studio
  reports them), so the emptier listing must never wipe the richer one. The
  display name follows the same rule.
- **Corrupt/absent tolerance.** An unreadable existing cache is treated as ``{}``
  with a WARNING -- the add-flow never crashes on a bad cache.
- **Atomic.** tempfile + ``os.replace`` (the roster's atomic-save precedent) so a
  crash mid-write never leaves a half-written cache.

**THE single sanitization point (R10-1 / R11-1).** ``display_name`` is a
provider-controlled string that flows through ``resolve() -> get_marketing_name()``
into the system-prompt env block. The B4-i adapters pass it RAW on purpose; this
writer is the ONE place it is bounded, so the guard cannot fall in the crack
between the two dispatches. Positive allowlist, STRIP-not-reject: keep only
``[A-Za-z0-9 .()\\-/]``, collapse whitespace, cap 120. If a LEGITIMATE provider
name observed at build needs a char outside the set, WIDEN ``_ALLOWED`` by that
char in the same commit citing the observed name -- never pre-widen speculatively.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from server.engine_rebuild.capabilities.live_cache import _cache_path

logger = logging.getLogger(__name__)
_WRITE_LOCK = threading.Lock()

# Marketing names are a narrow charset -- anything outside is STRIPPED (never a
# whole-name reject). WIDEN here (with the observed name cited) if a real
# provider name ever needs another char; do NOT pre-widen.
_ALLOWED = re.compile(r"[^A-Za-z0-9 .()\-/]")
_WHITESPACE = re.compile(r"\s+")
_MAX_DISPLAY_NAME = 120


def sanitize_display_name(value: Any) -> str:
    """Bound a provider-controlled display name for safe env-block use.

    Non-str -> ``""``. Any whitespace (newlines/tabs/etc) becomes a single space
    (words are not merged), everything outside the positive allowlist is
    dropped, runs of space collapse, ends are trimmed, and the result is capped
    at 120 chars.
    """
    if not isinstance(value, str):
        return ""
    # 1) normalize all whitespace to a single space FIRST so newlines/tabs don't
    #    silently merge adjacent words when the control char is later stripped.
    s = _WHITESPACE.sub(" ", value)
    # 2) drop everything outside the positive allowlist (space is allowlisted).
    s = _ALLOWED.sub("", s)
    # 3) collapse any spaces that stripping adjoined; trim ends; hard-cap.
    s = _WHITESPACE.sub(" ", s).strip()
    return s[:_MAX_DISPLAY_NAME]


def _is_empty(value: Any) -> bool:
    """An axis value that carries no data: ``None``, ``""`` or an empty
    container. ``False`` and ``0`` ARE data (a reported "no")."""
    if value is None:
        return True
    if isinstance(value, (str, dict, list, tuple, set)):
        return len(value) == 0
    return False


def write_models(
    models: Iterable[Any],
    relay_dir: str | None = None,
    fetched_at: str = "",
) -> None:
    """Upsert discovered models into the L2 cache (write-on-success).

    ``models`` -- an iterable of ``DiscoveredModel`` (or any object exposing
    ``model_id`` / ``display_name`` / ``axes``). ``fetched_at`` is a
    caller-supplied ISO-8601 string (the route passes
    ``datetime.now(timezone.utc).isoformat()``) so the writer stays
    pure-testable; it defaults to ``""``.
    """
    models = [m for m in (models or [])]
    if not models:
        return  # write-on-success: empty discovery is a NO-OP, never a wipe

    with _WRITE_LOCK:
        path = _cache_path(relay_dir)
        root: dict[str, Any] = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    raise ValueError("cache root is not a JSON object")
                root = loaded
            except (OSError, ValueError) as exc:
                logger.warning(
                    "capability cache at %s unreadable (%s); rebuilding fresh",
                    path, exc,
                )
                root = {}

        entries = root.get("models")
        if not isinstance(entries, dict):
            entries = {}

        for m in models:
            model_id = (getattr(m, "model_id", "") or "").strip()
            if not model_id:
                continue
            prior = entries.get(model_id)
            prior = prior if isinstance(prior, dict) else {}
            axes = prior.get("axes")
            axes = dict(axes) if isinstance(axes, dict) else {}
            # Unknown axis keys stored as-given: merge.py:33 drops unknowns at
            # READ, so a second filter here would split the authority. One place.
            axes.update({k: v for k, v in dict(getattr(m, "axes", {}) or {}).items()
                         if not _is_empty(v)})
            name = sanitize_display_name(getattr(m, "display_name", ""))
            if not name:
                kept = prior.get("display_name")
                name = kept if isinstance(kept, str) else ""
            entries[model_id] = {
                "axes": axes,
                "display_name": name,
                "fetched_at": fetched_at,
            }

        root["models"] = entries  # preserves any other top-level cache keys
        _atomic_write(path, root)


def _atomic_write(path: Path, data: dict[str, Any]) -> None:
    """Write ``data`` as JSON via tempfile + rename in ``path``'s directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp",
                               prefix="capability_cache.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        _replace_with_retry(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace_with_retry(src: str, dst: str, attempts: int = 4,
                        backoff: float = 0.05) -> None:
    """``os.replace`` absorbing Windows' transient PermissionError (WinError 5).

    Two concurrent refreshes (one per settings card) can collide on the rename
    while the destination is momentarily held by the other's replace/read; the
    collision is transient, so a short bounded retry resolves it. A PERMANENT
    denial still raises after the attempts are exhausted (write-on-success must
    fail loudly, never silently drop the write). The lost-update window between
    two DISTINCT refreshes' read-modify-write is accepted: the next refresh
    restores, and the crash -- not the stale entry -- was the live defect.
    """
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(backoff * (attempt + 1))
