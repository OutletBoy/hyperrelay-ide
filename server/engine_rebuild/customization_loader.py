"""
Rebuild Prompt Engine -- Universal Customization Layer (READ side)
===================================================================
Loader + scaffolder for the .pinpals/ directory schema. Reads the four
customization tiers (managed, user, project, local) and returns a
typed bundle that later pipeline stages can consult without touching
the filesystem again.

Scope fence (Sprint 1L-epsilon):
  Tier surfaces: rules, identity, soul, memories.
  Project-root file: HEARTBEAT.md (read into bundle.heartbeat; no tier).
  Deferred: dreams, SRE prompts, heartbeat pins, roster, MCP, RAG,
  profile library, agent safety, summarizer, skills (governed engine).

Tier precedence (lowest to highest):
  managed -> user -> project -> local

The bundle preserves per-tier entries in load order so downstream
consumers (tool gating, permission resolution) can apply their own
precedence semantics. ``merged_body`` is provided for the common case
of tier-ordered concatenation.

The scaffolder is idempotent: missing directories and stub files are
created; pre-existing content is never touched. The managed tier is
read-only from HyperRelay's perspective -- a system administrator
provisions it; on Windows hosts it is treated as permanently absent.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

Tier = Literal["managed", "user", "project", "local"]
Surface = Literal["rules", "identity", "soul", "memories"]

_SURFACES: tuple[Surface, ...] = ("rules", "identity", "soul", "memories")
_TIER_ORDER: tuple[Tier, ...] = ("managed", "user", "project", "local")
_SCHEMA_VERSION = 1
_MERGE_SEPARATOR = "\n\n---\n\n"

# File layout within every tier root (managed/user/project/local share structure).
# Key = surface, value = path fragment relative to the tier root.
_FILE_LAYOUT: dict[Surface, tuple[str, ...]] = {
    "rules":    ("customizations", "rules.md"),
    "identity": ("customizations", "identity.md"),
    "soul":     ("customizations", "SOUL.md"),
    "memories": ("memory", "memories.md"),
}

# Heartbeat lives at the project root (one per workspace), not inside any tier tree.
HEARTBEAT_FILENAME = "HEARTBEAT.md"

# Project tier places the tree under <ws>/.pinpals/; user under <home>/.pinpals/;
# managed under <etc>/pinpals/; local under <ws>/.pinpals.local/.
_PROJECT_ROOT_NAME = ".pinpals"
_USER_ROOT_NAME = ".pinpals"
_MANAGED_ROOT_NAME = "pinpals"          # sits under /etc, no leading dot
_LOCAL_ROOT_NAME = ".pinpals.local"

# Directories that must exist inside a scaffolded tier even when empty.
# .gitkeep files are placed in each so git preserves the structure.
_PROJECT_EMPTY_DIRS: tuple[tuple[str, ...], ...] = (
    ("chats",),
)

# User tier reserves the global learning tree (patterns/corrections/discoveries)
# and the shared role library (roles are user-scoped, not per-project).
_USER_LEARNING_SUBDIRS: tuple[str, ...] = ("corrections", "patterns", "discoveries")
_USER_ROLES_DIR: tuple[str, ...] = ("customizations", "roles")


# ---------------------------------------------------------------------------
# Data descriptors
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CustomizationEntry:
    """One resolved customization file pulled from a specific tier."""

    tier: Tier
    surface: Surface
    path: Path
    frontmatter: dict
    body: str


@dataclass(frozen=True)
class HeartbeatEntry:
    """Resolved HEARTBEAT.md from the workspace root.

    Heartbeat is per-project scheduling data that sits at the project root
    rather than inside any tier tree.  It carries no tier concept.
    """

    path: Path
    frontmatter: dict
    body: str


@dataclass(frozen=True)
class CustomizationBundle:
    """Ordered snapshot of customization entries for one workspace load.

    Entries are stored in tier-precedence order (managed first, local last)
    so that ``merged_body`` yields the canonical override cascade.
    ``heartbeat`` holds the project-root HEARTBEAT.md when present, or None
    when the file does not exist.
    """

    entries: tuple[CustomizationEntry, ...]
    workspace_root: Path
    heartbeat: HeartbeatEntry | None = None

    def by_surface(self, surface: str) -> tuple[CustomizationEntry, ...]:
        """Return all entries for *surface* in tier-precedence order."""
        return tuple(e for e in self.entries if e.surface == surface)

    def merged_body(self, surface: str) -> str:
        """Return every non-empty body for *surface* joined by a divider."""
        bodies = [e.body for e in self.by_surface(surface) if e.body]
        return _MERGE_SEPARATOR.join(bodies)


@dataclass(frozen=True)
class ScaffoldReceipt:
    """Record of what a scaffolder call actually created vs. preserved."""

    tier: str
    created: tuple[Path, ...]
    already_present: tuple[Path, ...]


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

_CacheKey = tuple[str, str | None, str | None, str | None]
_cache: dict[_CacheKey, CustomizationBundle] = {}
_cache_lock = threading.Lock()


def _path_under(candidate: str, prefix: str) -> bool:
    from server.pathguard import is_within_lexical
    return is_within_lexical(prefix, candidate)


def invalidate_customization_cache(path: str | Path | None = None) -> None:
    """Drop cached bundles.

    With *path* omitted, wipe the entire cache. With a path supplied, drop
    only entries whose workspace key sits under that tree OR whose bundle
    references any file under that tree. A mutation at the user or managed
    tier can fan out across many workspace keys, so both the cache key and
    the bundle contents are scanned.
    """
    if path is None:
        with _cache_lock:
            _cache.clear()
        return
    try:
        prefix = str(Path(path).resolve())
    except OSError:
        with _cache_lock:
            _cache.clear()
        return
    with _cache_lock:
        doomed = [
            key
            for key, bundle in _cache.items()
            if _path_under(key[0], prefix)
            or any(_path_under(str(entry.path), prefix) for entry in bundle.entries)
            or (
                bundle.heartbeat is not None
                and _path_under(str(bundle.heartbeat.path), prefix)
            )
        ]
        for key in doomed:
            _cache.pop(key, None)


# ---------------------------------------------------------------------------
# Frontmatter + body parsing
# ---------------------------------------------------------------------------

_FRONTMATTER_FENCE = "---"


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Separate leading YAML frontmatter from the body.

    Returns ``(frontmatter_dict, body)``. When no frontmatter is present
    or parsing fails, the frontmatter comes back as an empty dict and
    the entire *text* is treated as body. Failures are intentionally
    silent: instructional files must remain loadable even when their
    metadata is malformed.
    """
    if not text:
        return {}, ""

    lines = text.splitlines()
    # Strip leading blank lines before looking for the opening fence.
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines) or lines[start].strip() != _FRONTMATTER_FENCE:
        return {}, text.lstrip("\n")

    # Locate the closing fence.
    for end in range(start + 1, len(lines)):
        if lines[end].strip() == _FRONTMATTER_FENCE:
            raw_meta = "\n".join(lines[start + 1:end])
            body = "\n".join(lines[end + 1:]).lstrip("\n")
            try:
                parsed = yaml.safe_load(raw_meta) or {}
            except yaml.YAMLError:
                return {}, text.lstrip("\n")
            if not isinstance(parsed, dict):
                return {}, text.lstrip("\n")
            return parsed, body

    # No closing fence -- treat whole text as body.
    return {}, text.lstrip("\n")


def _safe_read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------
# Stub content producers
# ---------------------------------------------------------------------------

def _frontmatter_block(tier: Tier, surface: Surface) -> str:
    return (
        "---\n"
        f"tier: {tier}\n"
        f"surface: {surface}\n"
        f"schema_version: {_SCHEMA_VERSION}\n"
        "---\n"
    )


def _stub_content(tier: Tier, surface: Surface) -> str:
    """Return the initial file body the scaffolder should write.

    Every stub opens with YAML frontmatter followed by an empty body so
    the loader sees a clean zero-content file before the user populates it.
    """
    return _frontmatter_block(tier, surface) + "\n"


def _heartbeat_stub_content() -> str:
    """Return the initial body for a project-root HEARTBEAT.md.

    The file carries tier and schema metadata in frontmatter and a one-line
    comment that identifies the expected list format for Sprint 7D consumers.
    """
    return (
        "---\n"
        "tier: project\n"
        f"schema_version: {_SCHEMA_VERSION}\n"
        "---\n"
        "\n# Heartbeat tasks (one `- key: value` line per task)\n"
    )


# ---------------------------------------------------------------------------
# Heartbeat root helper
# ---------------------------------------------------------------------------

def heartbeat_path(workspace_root: Path) -> Path:
    """Return the canonical path for HEARTBEAT.md at *workspace_root*.

    The file lives directly at the project root -- one level above .pinpals/
    -- and is not part of the four-tier surface stack.
    """
    return Path(workspace_root) / HEARTBEAT_FILENAME


# ---------------------------------------------------------------------------
# Tier root resolution
# ---------------------------------------------------------------------------

def _project_tier_root(workspace_root: Path) -> Path:
    return workspace_root / _PROJECT_ROOT_NAME


def _local_tier_root(workspace_root: Path) -> Path:
    return workspace_root / _LOCAL_ROOT_NAME


def _user_tier_root(user_home: Path) -> Path:
    return user_home / _USER_ROOT_NAME


def _managed_tier_root(managed_etc: Path) -> Path:
    """Managed tree lives directly under the supplied etc root (no dot prefix).

    Windows hosts have no canonical /etc equivalent. Callers either pass
    an explicit override or accept that the default ``/etc/pinpals`` path
    is not a real directory on Windows -- the loader treats an absent
    root as an empty tier.
    """
    return managed_etc / _MANAGED_ROOT_NAME


# ---------------------------------------------------------------------------
# Per-tier loading
# ---------------------------------------------------------------------------

def _load_tier(tier: Tier, tier_root: Path) -> list[CustomizationEntry]:
    """Read every surface file under *tier_root*, skipping absentees."""
    if not tier_root.is_dir():
        return []
    entries: list[CustomizationEntry] = []
    for surface in _SURFACES:
        path = tier_root.joinpath(*_FILE_LAYOUT[surface])
        if not path.is_file():
            continue
        raw = _safe_read(path)
        if raw is None:
            continue
        fm, body = _split_frontmatter(raw)
        entries.append(
            CustomizationEntry(
                tier=tier,
                surface=surface,
                path=path,
                frontmatter=fm,
                body=body.strip(),
            )
        )
    return entries


# ---------------------------------------------------------------------------
# Scaffolder
# ---------------------------------------------------------------------------

def _ensure_file(path: Path, content: str,
                 created: list[Path], already: list[Path]) -> None:
    if path.exists():
        already.append(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    created.append(path)


def _ensure_dir_with_gitkeep(directory: Path,
                             created: list[Path], already: list[Path]) -> None:
    keep = directory / ".gitkeep"
    if keep.exists():
        already.append(keep)
        return
    directory.mkdir(parents=True, exist_ok=True)
    keep.write_text("", encoding="utf-8")
    created.append(keep)


def _scaffold_surfaces(tier_root: Path, tier: Tier,
                       created: list[Path], already: list[Path]) -> None:
    for surface in _SURFACES:
        path = tier_root.joinpath(*_FILE_LAYOUT[surface])
        _ensure_file(path, _stub_content(tier, surface), created, already)


def scaffold_project_tier(workspace_root: Path | str,
                          *, readme_content: str | None = None) -> ScaffoldReceipt:
    """Materialise the project-tier skeleton under ``<ws>/.pinpals/``.

    Creates the surface stubs, the reserved ``chats/`` and
    ``customizations/roles/`` directories, and the human-readable
    README.md. When *readme_content* is None, the README is left
    untouched (callers that cannot supply composed prose must skip it
    -- the loader does not compose instructional strings itself).
    The call is idempotent: anything already on disk is preserved.
    """
    workspace = Path(workspace_root).resolve()
    tier_root = _project_tier_root(workspace)
    tier_root.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    already: list[Path] = []

    if readme_content is not None:
        _ensure_file(tier_root / "README.md", readme_content, created, already)

    _scaffold_surfaces(tier_root, "project", created, already)

    # Heartbeat lives at the workspace root, not inside the .pinpals/ tree.
    _ensure_file(heartbeat_path(workspace), _heartbeat_stub_content(), created, already)

    for rel_parts in _PROJECT_EMPTY_DIRS:
        _ensure_dir_with_gitkeep(tier_root.joinpath(*rel_parts), created, already)

    return ScaffoldReceipt(tier="project",
                           created=tuple(created),
                           already_present=tuple(already))


def scaffold_user_tier(*, user_home_override: Path | str | None = None
                       ) -> ScaffoldReceipt:
    """Materialise the user-tier skeleton under ``<home>/.pinpals/``.

    Creates the surface stubs plus the reserved global learning tree
    (``memory/learning/{corrections,patterns,discoveries}/``). The call
    is idempotent; existing files are preserved.
    """
    user_home = (Path(user_home_override).resolve()
                 if user_home_override else Path.home())
    tier_root = _user_tier_root(user_home)
    tier_root.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    already: list[Path] = []

    _scaffold_surfaces(tier_root, "user", created, already)

    learning_root = tier_root / "memory" / "learning"
    for subdir in _USER_LEARNING_SUBDIRS:
        _ensure_dir_with_gitkeep(learning_root / subdir, created, already)

    _ensure_dir_with_gitkeep(tier_root.joinpath(*_USER_ROLES_DIR), created, already)

    return ScaffoldReceipt(tier="user",
                           created=tuple(created),
                           already_present=tuple(already))


# ---------------------------------------------------------------------------
# Public load entry point
# ---------------------------------------------------------------------------

def load_customization(workspace_root: Path | str,
                       *,
                       user_home_override: Path | str | None = None,
                       managed_etc_override: Path | str | None = None,
                       ) -> CustomizationBundle:
    """Load the four-tier customization bundle rooted at *workspace_root*.

    Tiers absent from disk contribute nothing -- a fresh host with no
    managed or user trees yields a project-only (or empty) bundle.
    Legacy ``.hyperrelay/`` directories are ignored entirely; the loader
    never reads them.

    Override parameters redirect the user-home and managed-etc roots for
    tests. The overrides are part of the cache key so fixtures with
    distinct roots cannot share cached state.
    """
    workspace = Path(workspace_root).resolve()
    user_home = (Path(user_home_override).resolve()
                 if user_home_override else Path.home())
    managed_etc = (Path(managed_etc_override).resolve()
                   if managed_etc_override else Path("/etc"))
    local_root = _local_tier_root(workspace)

    cache_key: _CacheKey = (
        str(workspace),
        str(user_home) if user_home_override else None,
        str(managed_etc) if managed_etc_override else None,
        str(local_root) if local_root.is_dir() else None,
    )
    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached is not None:
            return cached

    ordered: list[CustomizationEntry] = []
    ordered.extend(_load_tier("managed", _managed_tier_root(managed_etc)))
    ordered.extend(_load_tier("user", _user_tier_root(user_home)))
    ordered.extend(_load_tier("project", _project_tier_root(workspace)))
    ordered.extend(_load_tier("local", local_root))

    # Heartbeat is per-project, sitting at the workspace root outside the tier tree.
    hb_file = heartbeat_path(workspace)
    hb_entry: HeartbeatEntry | None = None
    if hb_file.is_file():
        raw_hb = _safe_read(hb_file)
        if raw_hb is not None:
            fm_hb, body_hb = _split_frontmatter(raw_hb)
            hb_entry = HeartbeatEntry(
                path=hb_file,
                frontmatter=fm_hb,
                body=body_hb.strip(),
            )

    bundle = CustomizationBundle(
        entries=tuple(ordered),
        workspace_root=workspace,
        heartbeat=hb_entry,
    )

    with _cache_lock:
        _cache[cache_key] = bundle
    return bundle


__all__ = [
    "CustomizationEntry",
    "HeartbeatEntry",
    "CustomizationBundle",
    "ScaffoldReceipt",
    "HEARTBEAT_FILENAME",
    "heartbeat_path",
    "load_customization",
    "scaffold_project_tier",
    "scaffold_user_tier",
    "invalidate_customization_cache",
]
