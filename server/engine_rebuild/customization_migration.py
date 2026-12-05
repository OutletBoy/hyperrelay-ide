"""
Rebuild Prompt Engine -- One-Time Customization Migration (Sprint 1L-gamma)
===========================================================================
Copies legacy HyperRelay customization data into the .pinpals/ schema
that the β loader already scaffolds. Migration is:

  * Receipt-gated -- runs at most once per tier+workspace pair.
  * Non-destructive -- legacy files are read, never mutated; target
    files with existing content are preserved and reported as skips.
  * Governed-engine-first -- when both a customizations.json stub and a
    dedicated governed engine store hold a surface, the governed store
    wins per Sprint 1L discovery findings.
  * Silent -- no prompts, no CLI noise. Activity is logged through the
    standard logger at DEBUG/INFO/WARNING.

Scope fence (locked by the Lead Architect):
  Project-tier surfaces : rules, identity, soul, memories
                         (heartbeat deferred to Sprint 7D)
  User-tier surfaces    : learning (corrections/patterns/discoveries)
  relay/config.json     : NEVER read, written, or referenced.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Mapping

from server.engine_rebuild import _migration_adapters as adapters
from server.engine_rebuild.customization_loader import (
    invalidate_customization_cache,
    scaffold_project_tier,
    scaffold_user_tier,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 1
RECEIPT_FILENAME = ".migration_receipt.json"
PINPALS_ROOT = ".pinpals"

_PROJECT_SURFACES: tuple[str, ...] = ("rules", "identity", "soul", "memories")

# Heartbeat is no longer a tier-surface; Sprint 7D owns root-file mapping.
# The skip reason is preserved verbatim so migration receipts remain interpretable.
_HEARTBEAT_SKIP_DETAIL = (
    "heartbeat legacy data shape requires Sprint 7D mapping"
)

_TARGET_LAYOUT: Mapping[str, tuple[str, ...]] = {
    "rules":    ("customizations", "rules.md"),
    "identity": ("customizations", "identity.md"),
    "soul":     ("customizations", "SOUL.md"),
    "memories": ("memory", "memories.md"),
}

# Hardcoded exclusion: migration MUST never touch this file.
_FORBIDDEN_SOURCE_NAMES: frozenset[str] = frozenset({"config.json"})


# ---------------------------------------------------------------------------
# Receipt dataclasses
# ---------------------------------------------------------------------------

SkipReason = Literal[
    "already_has_content",
    "source_absent",
    "conflict",
    "excluded",
]


@dataclass(frozen=True)
class SurfaceSkip:
    surface: str
    reason: SkipReason
    detail: str


@dataclass(frozen=True)
class MigrationReceipt:
    tier: Literal["project", "user"]
    workspace_root: Path | None
    timestamp: str
    surfaces_migrated: tuple[str, ...]
    surfaces_skipped: tuple[SurfaceSkip, ...]
    legacy_hints: tuple[str, ...]
    schema_version: int
    content_hash: str


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _compute_hash(surface_bodies: Mapping[str, str]) -> str:
    """Hash sorted surface names zipped with written body lengths."""
    parts = sorted(f"{name}:{len(body)}" for name, body in surface_bodies.items())
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _atomic_write(path: Path, content: str) -> None:
    """tmp-file + ``os.replace`` so crashes leave the target untouched."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".migration_",
                                   suffix=".tmp")
    tmp = Path(raw_tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp, path)
    except Exception as _write_exc:
        logger.warning(
            "_atomic_write to '%s' failed -- cleaning up temp file and re-raising: %s",
            path,
            _write_exc,
            exc_info=True,
        )
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError, UnicodeDecodeError):
        return None


def _body_after_frontmatter(text: str) -> str:
    """Return the portion of *text* following an optional leading YAML block."""
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or lines[idx].strip() != "---":
        return text.strip()
    for end in range(idx + 1, len(lines)):
        if lines[end].strip() == "---":
            return "\n".join(lines[end + 1:]).strip()
    return text.strip()


def _stub_body_is_empty(raw: str) -> bool:
    """True when the stub has no meaningful body yet.

    Comment-only lines (starting with ``#``) are not treated as real content
    so a stub carrying only a header comment still reads as empty for migration
    purposes.  Any non-comment, non-whitespace content blocks migration.
    """
    body = _body_after_frontmatter(raw)
    if not body:
        return True
    stripped = "\n".join(line for line in body.splitlines()
                         if line.strip() and not line.lstrip().startswith("#")).strip()
    return not stripped


def _guard_forbidden(path: Path) -> None:
    """Hard-fail if a caller tries to route migration through the secrets file."""
    if path.name in _FORBIDDEN_SOURCE_NAMES and path.parent.name == "relay":
        raise RuntimeError(
            f"Refusing to read secrets file: {path}. "
            "Migration may not touch relay/config.json."
        )


# ---------------------------------------------------------------------------
# Receipt I/O
# ---------------------------------------------------------------------------

def _receipt_path(tier: str, workspace_root: Path | None,
                  user_home: Path) -> Path:
    if tier == "project":
        assert workspace_root is not None
        return workspace_root / PINPALS_ROOT / RECEIPT_FILENAME
    return user_home / PINPALS_ROOT / RECEIPT_FILENAME


def _serialize_receipt(receipt: MigrationReceipt) -> str:
    payload = {
        "tier": receipt.tier,
        "workspace_root": str(receipt.workspace_root) if receipt.workspace_root else None,
        "timestamp": receipt.timestamp,
        "surfaces_migrated": list(receipt.surfaces_migrated),
        "surfaces_skipped": [asdict(s) for s in receipt.surfaces_skipped],
        "legacy_hints": list(receipt.legacy_hints),
        "schema_version": receipt.schema_version,
        "content_hash": receipt.content_hash,
    }
    return json.dumps(payload, indent=2)


def _load_receipt(path: Path) -> dict | None:
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def is_migrated(tier: Literal["project", "user"],
                workspace_root: Path | str | None = None,
                *,
                user_home_override: Path | None = None) -> bool:
    """True when a matching-schema receipt exists on disk for *tier*.

    A receipt whose schema_version differs from the current code is
    treated as absent so a fresh migration pass runs and overwrites it.
    """
    home = Path(user_home_override).resolve() if user_home_override else Path.home()
    ws = Path(workspace_root).resolve() if workspace_root else None
    path = _receipt_path(tier, ws, home)
    data = _load_receipt(path)
    if not isinstance(data, dict):
        return False
    return data.get("schema_version") == SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Hint detection
# ---------------------------------------------------------------------------

def _gather_legacy_hints(workspace_root: Path) -> tuple[tuple[str, ...], list[str]]:
    """Return (log_lines, hint_entries) for informational signals.

    Hints are informational only -- neither triggers migration action.
    """
    hints: list[str] = []
    logs: list[str] = []

    hyperrelay_dir = workspace_root / ".hyperrelay"
    if hyperrelay_dir.is_dir():
        msg = (f"legacy .hyperrelay/ tree at {hyperrelay_dir} "
               "-- consider manual review")
        hints.append(msg)
        logs.append(msg)

    cust_stub = workspace_root / PINPALS_ROOT / "customizations.json"
    if cust_stub.is_file():
        data = adapters._load_json(cust_stub)  # type: ignore[attr-defined]
        if isinstance(data, dict):
            stale_sections: list[str] = []
            for key in ("workflows", "memories", "continuous_learning", "skills"):
                section = data.get(key, {})
                if isinstance(section, dict):
                    items = section.get("items", [])
                    if isinstance(items, list) and items:
                        stale_sections.append(key)
            if stale_sections:
                joined = ", ".join(stale_sections)
                msg = (f"customizations.json at {cust_stub} carries unused "
                       f"sections: {joined}")
                hints.append(msg)
                logs.append(msg)

    return tuple(logs), hints


# ---------------------------------------------------------------------------
# Project tier
# ---------------------------------------------------------------------------

def migrate_project_tier(
    workspace_root: Path | str,
    *,
    dry_run: bool = False,
    legacy_source_overrides: dict[str, Path] | None = None,
) -> MigrationReceipt:
    """One-time move of legacy project data into ``<ws>/.pinpals/``.

    Args:
        workspace_root: Project root. ``.pinpals/`` will be scaffolded here
            if the β loader has not already materialised it.
        dry_run: When True, every detection and translation step runs but
            nothing is written to disk (no target files, no receipt).
        legacy_source_overrides: Per-surface path override dict. Keys are
            surface names ('rules', 'identity', ...). Used by tests to
            point at synthetic legacy fixtures.

    Returns a fully populated :class:`MigrationReceipt`.
    """
    overrides = dict(legacy_source_overrides or {})
    for value in overrides.values():
        _guard_forbidden(Path(value))

    ws = Path(workspace_root).resolve()
    user_home = Path.home()

    # Receipt-gated short-circuit.
    if is_migrated("project", ws) and not dry_run:
        return MigrationReceipt(
            tier="project",
            workspace_root=ws,
            timestamp=_now_iso(),
            surfaces_migrated=(),
            surfaces_skipped=(),
            legacy_hints=(),
            schema_version=SCHEMA_VERSION,
            content_hash=_compute_hash({}),
        )

    # β scaffold is idempotent -- safe to call on every migration.
    try:
        scaffold_project_tier(ws)
    except OSError as exc:
        logger.warning("scaffold failed for %s -- aborting migration (%s)", ws, exc)
        raise

    migrated: list[str] = []
    skipped: list[SurfaceSkip] = []
    surface_bodies: dict[str, str] = {}

    relay_dir = _infer_relay_dir(ws)

    for surface in _PROJECT_SURFACES:
        target_path = ws / PINPALS_ROOT / Path(*_TARGET_LAYOUT[surface])
        stub_raw = _read_text(target_path)
        if stub_raw is None:
            skipped.append(SurfaceSkip(surface, "conflict",
                                        f"target missing: {target_path}"))
            continue
        if not _stub_body_is_empty(stub_raw):
            skipped.append(SurfaceSkip(surface, "already_has_content",
                                        f"{target_path} already carries body"))
            continue

        result = _resolve_project_surface(
            surface, ws, relay_dir, overrides.get(surface)
        )
        if result is None:
            skipped.append(SurfaceSkip(surface, "source_absent",
                                        "no legacy data found"))
            continue

        new_content = _stub_with_body(stub_raw, result.body)
        if not dry_run:
            try:
                _atomic_write(target_path, new_content)
            except OSError as exc:
                skipped.append(SurfaceSkip(surface, "conflict",
                                            f"write failed: {exc}"))
                continue
        migrated.append(surface)
        surface_bodies[surface] = result.body

    # Heartbeat is now a workspace-root file, not a tier surface.
    # Record the Sprint 7D deferral so receipts remain interpretable.
    skipped.append(SurfaceSkip("heartbeat", "conflict", _HEARTBEAT_SKIP_DETAIL))

    # Non-destructive orphan check: pre-epsilon installs may have a stale
    # nested heartbeat stub from the old schema; leave it untouched.
    legacy_hb = ws / PINPALS_ROOT / "customizations" / "heartbeat.md"
    if legacy_hb.is_file():
        logger.debug(
            "pre-epsilon heartbeat stub present at %s -- leaving in place "
            "(no consumer until Sprint 7D)",
            legacy_hb,
        )

    # Learning exclusion at the project tier.
    _append_learning_exclusion(ws, skipped)

    log_lines, hints = _gather_legacy_hints(ws)
    for line in log_lines:
        logger.warning("legacy hint -- %s", line)

    receipt = MigrationReceipt(
        tier="project",
        workspace_root=ws,
        timestamp=_now_iso(),
        surfaces_migrated=tuple(migrated),
        surfaces_skipped=tuple(skipped),
        legacy_hints=tuple(hints),
        schema_version=SCHEMA_VERSION,
        content_hash=_compute_hash(surface_bodies),
    )

    if not dry_run:
        _atomic_write(_receipt_path("project", ws, user_home),
                      _serialize_receipt(receipt))
        invalidate_customization_cache(ws)

    return receipt


def _infer_relay_dir(workspace_root: Path) -> Path:
    """Best-effort resolution of the relay directory.

    In typical HyperRelay installs ``relay/`` sits next to the project.
    For fixtures, tests supply legacy_source_overrides so this probe is
    not load-bearing -- it only matters when a real legacy presets file
    lives at the canonical location.
    """
    candidates = [
        workspace_root / "relay",
        workspace_root.parent / "relay",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return workspace_root / "relay"


def _resolve_project_surface(surface: str,
                             workspace_root: Path,
                             relay_dir: Path,
                             override: Path | None) -> adapters.AdapterResult | None:
    if override is not None:
        _guard_forbidden(override)
    if surface == "rules":
        return adapters.resolve_rules(workspace_root, relay_dir, override)
    if surface == "identity":
        return adapters.resolve_identity(workspace_root, override)
    if surface == "soul":
        return adapters.resolve_soul(workspace_root, override)
    if surface == "memories":
        return adapters.resolve_memories(workspace_root, override)
    return None


def _append_learning_exclusion(workspace_root: Path,
                               skipped: list[SurfaceSkip]) -> None:
    cust_stub = workspace_root / PINPALS_ROOT / "customizations.json"
    if not cust_stub.is_file():
        return
    data = adapters._load_json(cust_stub)  # type: ignore[attr-defined]
    if not isinstance(data, dict):
        return
    block = data.get("continuous_learning", {})
    if not isinstance(block, dict):
        return
    items = block.get("items", [])
    if isinstance(items, list) and items:
        skipped.append(SurfaceSkip(
            "learning", "excluded",
            "learning data belongs at the user tier; not migrated into project-tier .pinpals/"
        ))


def _stub_with_body(stub_raw: str, body: str) -> str:
    """Inject *body* under the stub's existing frontmatter block.

    The stub structure is frontmatter (between ``---`` fences) followed
    by optional placeholder lines. We preserve the frontmatter verbatim
    and write a fresh body beneath it.
    """
    lines = stub_raw.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or lines[idx].strip() != "---":
        return stub_raw.rstrip() + "\n\n" + body.rstrip() + "\n"
    for end in range(idx + 1, len(lines)):
        if lines[end].strip() == "---":
            frontmatter = "\n".join(lines[idx:end + 1])
            return frontmatter + "\n\n" + body.rstrip() + "\n"
    return stub_raw.rstrip() + "\n\n" + body.rstrip() + "\n"


# ---------------------------------------------------------------------------
# User tier (Learning only in this slice)
# ---------------------------------------------------------------------------

def migrate_user_tier(
    *,
    dry_run: bool = False,
    user_home_override: Path | None = None,
    legacy_source_overrides: dict[str, Path] | None = None,
) -> MigrationReceipt:
    """One-time move of legacy learning data into ``~/.pinpals/memory/learning/``.

    Learning is declared GLOBAL by the Lead Architect -- it never lands
    in a project-tier ``.pinpals/``. When no legacy source is supplied
    via *legacy_source_overrides*, this call no-ops with a
    ``source_absent`` skip for learning; other user-tier surfaces are
    out-of-scope for Sprint 1L-gamma and are not migrated here.
    """
    overrides = dict(legacy_source_overrides or {})
    for value in overrides.values():
        _guard_forbidden(Path(value))

    home = Path(user_home_override).resolve() if user_home_override else Path.home()

    if is_migrated("user", None, user_home_override=home) and not dry_run:
        return MigrationReceipt(
            tier="user",
            workspace_root=None,
            timestamp=_now_iso(),
            surfaces_migrated=(),
            surfaces_skipped=(),
            legacy_hints=(),
            schema_version=SCHEMA_VERSION,
            content_hash=_compute_hash({}),
        )

    try:
        scaffold_user_tier(user_home_override=home)
    except OSError as exc:
        logger.warning("user-tier scaffold failed -- aborting migration (%s)", exc)
        raise

    migrated: list[str] = []
    skipped: list[SurfaceSkip] = []
    surface_bodies: dict[str, str] = {}

    learning_override = overrides.get("learning")
    plan = adapters.resolve_learning(learning_override)
    if plan is None:
        skipped.append(SurfaceSkip("learning", "source_absent",
                                    "no legacy learning source supplied"))
    else:
        learning_root = home / PINPALS_ROOT / "memory" / "learning"
        written_any = False
        for entry in plan.files:
            target = learning_root / entry.subdir / entry.filename
            if target.exists():
                # Non-destructive: never overwrite a pre-existing per-item file.
                continue
            if not dry_run:
                try:
                    _atomic_write(target, entry.body)
                except OSError as exc:
                    logger.warning("learning file write failed %s (%s)", target, exc)
                    continue
            written_any = True
        if written_any:
            migrated.append("learning")
            surface_bodies["learning"] = "|".join(
                f"{f.subdir}/{f.filename}" for f in plan.files
            )
        else:
            skipped.append(SurfaceSkip("learning", "already_has_content",
                                        "no new learning files to add"))

    receipt = MigrationReceipt(
        tier="user",
        workspace_root=None,
        timestamp=_now_iso(),
        surfaces_migrated=tuple(migrated),
        surfaces_skipped=tuple(skipped),
        legacy_hints=(),
        schema_version=SCHEMA_VERSION,
        content_hash=_compute_hash(surface_bodies),
    )

    if not dry_run:
        _atomic_write(_receipt_path("user", None, home),
                      _serialize_receipt(receipt))
        invalidate_customization_cache(home)

    return receipt


__all__ = [
    "MigrationReceipt",
    "SurfaceSkip",
    "SCHEMA_VERSION",
    "migrate_project_tier",
    "migrate_user_tier",
    "is_migrated",
]
