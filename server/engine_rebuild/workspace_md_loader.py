"""
Rebuild Prompt Engine -- Hierarchical Instruction File Loader
==============================================================
Assembles instructional markdown from four priority tiers and produces
the text block injected through the ``memory`` dynamic section.  Also
exposes helpers for auto-creating a starter ``pinpals.md`` when neither
that file nor ``CLAUDE.md`` is present at the project root.

Priority ordering (ascending index = higher weight = loaded later):
  Tier 1 Managed:   ``<etc>/hyperrelay/CLAUDE.md`` -- enterprise-wide.
  Tier 2 User:      ``<home>/.hyperrelay/CLAUDE.md`` and
                    ``<home>/.hyperrelay/rules/*.md``.
  Tier 3 Project:   Every ancestor directory from filesystem root down
                    to the workspace root, scanning for
                    ``pinpals.md`` first, then ``CLAUDE.md`` as a
                    fallback (only one per directory).  Likewise,
                    ``.claude/pinpals.md`` first, then
                    ``.claude/CLAUDE.md``.  Also loads
                    ``.claude/rules/*.md``.
  Tier 4 Local:     ``CLAUDE.local.md`` in the workspace root only.

At Tier 3 each ancestor directory is checked for the primary instruction
file name (``pinpals.md``) before the legacy fallback (``CLAUDE.md``).
If ``pinpals.md`` exists in a directory, ``CLAUDE.md`` in that same
directory is skipped; when ``pinpals.md`` is absent, ``CLAUDE.md`` is
used instead.  Both filenames carry identical loading semantics -- only
the lookup precedence differs.  The dual-scan applies to both the
directory root and the ``.claude/`` subdirectory.  Tiers 1, 2, and 4
retain hardcoded filenames (``CLAUDE.md`` / ``CLAUDE.local.md``) because
those tiers are admin- or user-home-controlled and outside the scope of
the per-project primary-file contract.

The ``@<path>`` directive on a bare line pulls in another file.  Targets
are resolved relative to the including file's directory (or via
``~`` / absolute prefixes).  Included files land BEFORE the including
file so they carry lower priority in the final stack.  Cycles are
broken through a resolved-path set; missing targets are dropped
silently.  The directive is ignored inside fenced code blocks, and
inline backtick spans are stripped before the line is matched.
Indented (four-space) code blocks are not special-cased -- uncommon in
instruction files.

Safety gates applied during file loading (T1-16 ordering discipline):
  Path exclusion:  ``_PATH_EXCLUDE_PATTERNS`` holds zero or more glob
                   strings tested against each candidate file path BEFORE
                   the file is read.  Matching paths are silently dropped.
                   The default empty tuple disables this check entirely.
  Worktree skip:   Files located inside a nested git worktree boundary
                   (a ``.git`` file or directory strictly under the
                   workspace root) are silently dropped before any I/O.
                   The project's own ``.git`` at the workspace root is
                   not treated as a nested boundary.
  Depth cap:       ``_MAX_INCLUDE_DEPTH`` limits how deep a chain of
                   nested ``@include`` directives may go.  Chains that
                   exceed this depth are truncated silently; no exception
                   is raised and no content is lost from files already
                   appended within the limit.
  Binary content:  ``_is_binary_file`` probes the first ~512 bytes of
                   each candidate file for a NUL byte before any UTF-8
                   decode is attempted.  Binary files (images, compiled
                   artifacts, etc.) are silently dropped.  This gate fires
                   between the file-existence check and the UTF-8 read so
                   that binary instruction files that were accidentally
                   committed are handled gracefully rather than falling
                   through to a ``UnicodeDecodeError`` path.
  Content gate:    ``_CONTENT_SAFELIST`` holds zero or more compiled regex
                   patterns.  When non-empty, a file whose content matches
                   none of the patterns is silently dropped.  The default
                   empty tuple disables this check entirely.
  Comment strip:   ``_HTML_COMMENT_RE`` strips HTML comment blocks
                   (``<!-- ... -->``) from file content before the text
                   is appended and before ``@include`` directives are
                   extracted.  This prevents comment-wrapped directives
                   from being resolved and removes token-wasteful
                   annotation text before the content reaches the LLM.
  Frontmatter glob: ``_FRONTMATTER_RE`` detects YAML frontmatter at the
                   head of a file.  When present, the ``applies_to`` field
                   is matched as a glob pattern against the workspace root
                   path.  If the workspace root does not match, the file is
                   silently dropped.  Frontmatter is always stripped from
                   the content before accumulation regardless of the glob
                   outcome.  Files with no frontmatter or no ``applies_to``
                   field load normally (backward-compatible).
  External include: When an ``@include`` directive resolves to a path
                   outside the workspace root tree, the target is gated
                   through ``external_include_approved`` from
                   ``permission_engine``.  External includes are denied by
                   default (non-interactive sessions carry no approval
                   configuration).  Approval may be granted via
                   ``SessionPermConfig.yolo_mode`` or an explicit
                   ``external_include_allowlist`` entry.

No instructional strings are authored in this module.  All functions
are pure I/O or data shaping.  The single cache is module-level and
guarded by a lock so request-pool concurrency cannot corrupt it.
The template returned by ``generate_pinpals_template`` was composed in a
separate ``§4.5.9``-isolated session (research -> composing -> audit)
and is not considered authored in this module for IP purposes; it is
treated as a locked external input.

Observability: a module-level ``_log`` logger emits one DEBUG-level
record per gate decision made inside ``_load_file_with_includes``.
Operators diagnosing "why was my file not loaded?" can enable DEBUG
on ``server.engine_rebuild.workspace_md_loader`` to trace every gate
outcome.  No WARNING, INFO, or ERROR records are emitted during normal
operation; all gate drops are by design and are intentionally quiet at
higher log levels.
"""

from __future__ import annotations

import fnmatch
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

_log = logging.getLogger(__name__)

try:
    import yaml as _yaml
    _YAML_AVAILABLE = True
except ImportError:  # pragma: no cover
    _yaml = None  # type: ignore[assignment]
    _YAML_AVAILABLE = False

from server.engine_rebuild.worktree_manager import is_inside_nested_worktree
from server.engine_rebuild.permission_engine import (
    SessionPermConfig,
    external_include_approved,
)

# @include resolution is path-scoped, not tier-scoped: a higher-tier file may
# pull in content from any reachable path regardless of tier origin. The
# included content inherits the *including file's* tier tag.


# ---------------------------------------------------------------------------
# Dual-scan precedence table (Tier 3 only)
# ---------------------------------------------------------------------------

# Instruction filenames scanned at Tier 3 (user's project root and every
# ancestor directory).  The tuple is ordered by priority: the first name
# whose file exists at a given location wins; subsequent names are skipped.
WORKSPACE_INSTRUCTION_FILES: tuple[str, str] = ("pinpals.md", "CLAUDE.md")


# ---------------------------------------------------------------------------
# Data descriptor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MemoryEntry:
    """One loaded instruction file with its place in the priority stack."""

    tier: int
    path: str
    content: str
    priority_index: int


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

# Cache key = (workspace_resolved, user_home_override_resolved_or_None,
#              managed_etc_override_resolved_or_None). DI overrides are part
# of the key so test fixtures with varying override roots cannot share state.
_CacheKey = tuple[str, str | None, str | None]
_cache: dict[_CacheKey, list[MemoryEntry]] = {}
_cache_lock = threading.Lock()


def _path_under(candidate: str, prefix: str) -> bool:
    """True if *candidate* equals *prefix* or sits beneath it on the tree."""
    from server.pathguard import is_within_lexical
    return is_within_lexical(prefix, candidate)


def invalidate_cache(path: str | None = None) -> None:
    """Drop cached stacks.

    With *path=None* (default), wipe the entire cache. With a path supplied,
    drop only entries whose workspace key sits under that path tree, OR whose
    cached stack contains any source file under that tree -- a single user-
    or managed-tier file mutation can fan out across many workspace keys, so
    both the key and the contents are scanned.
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
            for key, entries in _cache.items()
            if _path_under(key[0], prefix)
            or any(_path_under(entry.path, prefix) for entry in entries)
        ]
        for key in doomed:
            _cache.pop(key, None)


# ---------------------------------------------------------------------------
# Safety constants
# ---------------------------------------------------------------------------

# Maximum number of nested @include levels resolved in a single chain.
# A cycle-dedup set already prevents infinite loops through revisited paths,
# but a long linear chain (A -> B -> C -> ... -> Z) can still traverse many
# levels without revisiting any node.  The cap cuts that off at a depth
# where legitimate real-world configurations stop.  Real instruction-file
# setups rarely nest more than 3-4 levels; 12 provides comfortable headroom
# for unusual layouts while blocking accidental runaway chains.  On cap
# exceeded the over-depth file is silently dropped, matching the existing
# "missing target dropped silently" pattern in _load_file_with_includes.
_MAX_INCLUDE_DEPTH: int = 12

# Compiled regex that matches HTML comment blocks (including multi-line).
# HTML does not support nested comments; the first "-->" closes the block
# regardless of any intervening "<!--".  re.DOTALL makes "." match newlines,
# handling multi-line comments correctly.  "?" makes the match non-greedy so
# adjacent comments are stripped individually rather than consumed as one block.
_HTML_COMMENT_RE: re.Pattern[str] = re.compile(r"<!--.*?-->", re.DOTALL)

# Allowlist of compiled regex patterns applied to each file's content before
# appending.  When this tuple is non-empty, a file whose content matches NONE
# of the patterns is silently dropped.  The default empty tuple disables the
# check entirely with zero per-file overhead.  Patterns are compiled once at
# module load time; do NOT recompile inside _load_file_with_includes.
# Override via monkeypatching in tests that exercise the safelist path.
_CONTENT_SAFELIST: tuple[re.Pattern[str], ...] = ()

# Glob patterns tested against each candidate file's resolved path string
# BEFORE the file is read.  Any path that matches at least one pattern is
# silently dropped.  The default empty tuple disables this check entirely
# with zero per-file overhead.  Override via monkeypatching in tests.
_PATH_EXCLUDE_PATTERNS: tuple[str, ...] = ()

# Regex that matches a YAML frontmatter block at the very start of a file.
# The block is delimited by --- on a line by itself, opening and closing.
# re.DOTALL makes "." match newlines so multi-line frontmatter is captured.
# The non-greedy .*? stops at the first closing ---, avoiding over-capture
# when a file contains multiple --- dividers.  The trailing \n? tolerates
# files whose frontmatter closing line is immediately followed by content
# without a blank line.  The pattern allows zero-content frontmatter (---\n---)
# by NOT requiring a newline before the closing ---; re.DOTALL + .*? handles
# both the empty-body case and the multi-line body case uniformly.
_FRONTMATTER_RE: re.Pattern[str] = re.compile(
    r"^---\n(.*?)---\n?", re.DOTALL
)


def _parse_applies_to_glob(frontmatter_text: str) -> list[str] | None:
    """Extract the ``applies_to`` glob list from a YAML frontmatter body, or None.

    The caller is expected to have already isolated the frontmatter body via
    ``_FRONTMATTER_RE`` (i.e. the text BETWEEN the opening and closing
    ``---`` delimiters, not the full file).  Passing a full file would force
    a redundant second regex pass; the caller already knows where the body
    starts and ends and should pass that slice directly.

    Returns a list of glob pattern strings when the body declares an
    ``applies_to`` field.  Returns ``None`` when the body has no
    ``applies_to`` key, or when the frontmatter YAML is malformed (tolerant:
    parse errors produce ``None`` rather than raising, matching the module's
    silent-drop failure posture).

    The returned list may contain one string (scalar ``applies_to``) or
    multiple strings (YAML list ``applies_to``).  An empty list is treated as
    equivalent to a missing field (no filtering applied).
    """
    if not _YAML_AVAILABLE:
        # Without PyYAML, fall back to a minimal line-scan for the common
        # scalar case: "applies_to: <pattern>".  List-style frontmatter is
        # not supported in the fallback path and returns None.
        for line in frontmatter_text.splitlines():
            stripped = line.strip()
            if stripped.startswith("applies_to:"):
                value = stripped[len("applies_to:"):].strip()
                if value:
                    return [value]
        return None
    try:
        parsed = _yaml.safe_load(frontmatter_text)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    raw = parsed.get("applies_to")
    if raw is None:
        return None
    if isinstance(raw, list):
        return [str(p) for p in raw if p]
    # Scalar value
    value = str(raw).strip()
    return [value] if value else None


# ---------------------------------------------------------------------------
# @include parsing
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s*```")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_INCLUDE_RE = re.compile(r"^\s*@(\S+)\s*$")


def _extract_include_paths(content: str) -> list[str]:
    """Return include targets from *content* while skipping fenced blocks."""
    targets: list[str] = []
    in_fence = False
    for raw_line in content.splitlines():
        if _FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        sanitised = _INLINE_CODE_RE.sub("", raw_line)
        match = _INCLUDE_RE.match(sanitised)
        if match:
            targets.append(match.group(1))
    return targets


def _resolve_include(target: str, including_dir: Path) -> Path:
    """Resolve an include target against the including file's directory."""
    if target.startswith("~"):
        return Path(target).expanduser().resolve()
    if target.startswith("/") or target.startswith("\\"):
        return Path(target).resolve()
    if len(target) >= 2 and target[1] == ":":
        return Path(target).resolve()
    return (including_dir / target).resolve()


# ---------------------------------------------------------------------------
# File loading with @include expansion
# ---------------------------------------------------------------------------

def _is_binary_file(path: Path) -> bool:
    """Return True when *path* appears to be a binary (non-text) file.

    Reads the first 512 bytes in binary mode and checks for the presence of a
    NUL byte (``\\x00``).  A NUL byte is a near-perfect binary-file indicator:
    it is structurally illegal in UTF-8 text and extremely rare in valid
    markdown content, while being ubiquitous in compiled binaries, images, and
    other non-text formats.  The 512-byte head sample keeps the probe cheap --
    most binary files expose a NUL byte within the first few bytes.

    Returns ``False`` on any I/O failure so that the caller's normal read path
    continues and can surface the failure via its own error handling.
    """
    try:
        # Bounded kernel read -- we never load more than 512 bytes regardless
        # of file size.  Using ``read_bytes()[:512]`` would slurp the entire
        # file into RAM before slicing, defeating the purpose of a head probe.
        with path.open("rb") as fh:
            head = fh.read(512)
    except (FileNotFoundError, PermissionError, OSError):
        return False
    return b"\x00" in head


def _approve_include_path(
    include_path: Path,
    workspace_root: Path | None,
    session_perm_config: SessionPermConfig | None,
) -> bool:
    """Return True if an ``@include`` candidate may proceed to recursive load.

    Implements Gate 10a: when the include target falls OUTSIDE
    *workspace_root*, the call delegates to
    :func:`~server.engine_rebuild.permission_engine.external_include_approved`
    which enforces default-deny under the session permission config.
    In-workspace includes always pass.  Drops are logged at DEBUG with the
    ``"external-include-denied"`` reason; approved or in-workspace paths are
    not logged here -- the eventual loaded/dropped decision lands at the
    recursive call's gates.
    """
    if workspace_root is None:
        # No workspace context (e.g. tier 1/2 loads): nothing is "external".
        return True
    from server.pathguard import is_within
    is_external = not is_within(workspace_root, include_path)
    if not is_external:
        return True
    if external_include_approved(include_path, workspace_root, session_perm_config):
        return True
    _log.debug("dropped %s via external-include-denied", include_path)
    return False


def _safe_read(path: Path) -> str | None:
    """Return file contents or ``None`` on any I/O failure."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError, UnicodeDecodeError):
        return None


def _load_file_with_includes(
    path: Path,
    tier: int,
    processed: set[str],
    accumulator: list[tuple[int, str, str]],
    depth: int = 0,
    workspace_root: Path | None = None,
    session_perm_config: SessionPermConfig | None = None,
) -> None:
    """Read *path* and recurse through @includes into *accumulator*.

    Included files are appended BEFORE the including file so they carry
    lower priority within the shared tier.  *processed* stores resolved
    absolute paths and breaks cycles.

    *workspace_root* is the resolved project root used by path-scoped gates
    (worktree-boundary check, frontmatter glob matching, external-include
    approval).  When ``None`` those gates are bypassed; all other gates still
    apply.

    *session_perm_config* is the session permission configuration forwarded to
    the external-include approval gate (Gate 10a).  When ``None``, external
    @include targets are denied by default.

    Gate evaluation order (T1-16 ordering discipline -- cheap gates first):

      1. Depth cap            -- silently drop when ``depth > _MAX_INCLUDE_DEPTH``.
      2. Path exclusion       -- silently drop when the raw path string matches
                                 any pattern in ``_PATH_EXCLUDE_PATTERNS``.
      3. Worktree boundary    -- silently drop when the file sits inside a nested
                                 git worktree (requires *workspace_root*).
      4. Resolve + cycle-dedup -- resolve the path; drop on OSError or revisit.
      5. File-existence check -- drop silently when the path is not a file.
      5a. Binary-content check -- ``_is_binary_file``; drop silently when the
                                  file's head bytes contain a NUL byte.
      6. Read content         -- ``_safe_read``; drop silently on any I/O failure.
      7. HTML comment strip   -- ``_HTML_COMMENT_RE`` applied before @include
                                 extraction and before accumulation.
      8. Frontmatter glob     -- parse ``applies_to`` from leading YAML frontmatter;
                                 drop if present and workspace root does not match.
                                 Strip the frontmatter block from content regardless.
      9. Content safelist     -- silently drop when ``_CONTENT_SAFELIST`` is
                                 non-empty and no pattern matches.
     10. @include extraction  -- recurse into discovered targets at ``depth + 1``.
                                 For each target, Gate 10a fires when the resolved
                                 path is outside *workspace_root*: the include is
                                 passed to ``external_include_approved``; denied
                                 targets are dropped silently.
     11. Accumulate           -- append ``(tier, resolved_path, content)`` to
                                 *accumulator*.
    """
    # Gate 1 -- Depth cap: silently drop over-depth includes.
    if depth > _MAX_INCLUDE_DEPTH:
        _log.debug("dropped %s via depth-cap (depth=%d > max=%d)", path, depth, _MAX_INCLUDE_DEPTH)
        return

    # Gate 2 -- Path exclusion: test raw path string against exclude patterns.
    if _PATH_EXCLUDE_PATTERNS:
        raw_str = str(path)
        for _pat in _PATH_EXCLUDE_PATTERNS:
            if fnmatch.fnmatch(raw_str, _pat):
                _log.debug("dropped %s via path-exclude (pattern=%r)", path, _pat)
                return

    # Gate 3 -- Worktree boundary: drop files inside a nested worktree.
    if workspace_root is not None and is_inside_nested_worktree(path, workspace_root):
        _log.debug("dropped %s via worktree-boundary", path)
        return

    # Gate 4 -- Resolve path + cycle-dedup.
    try:
        resolved_path = path.resolve()
    except OSError:
        return
    resolved = str(resolved_path)
    if resolved in processed:
        _log.debug("dropped %s via cycle-dedup", resolved)
        return

    # Gate 5 -- File-existence check.
    if not resolved_path.is_file():
        _log.debug("dropped %s via missing-target", resolved)
        return

    # Gate 5a -- Binary-content check: probe first ~512 bytes for a NUL byte.
    # Binary files are silently dropped before any UTF-8 decode is attempted.
    # This is faster than the decode-then-catch path and provides a distinct
    # log reason so operators can distinguish binary drops from UTF-8 failures.
    if _is_binary_file(resolved_path):
        _log.debug("dropped %s via binary-content", resolved)
        return

    # Gate 6 -- Read content.
    content = _safe_read(resolved_path)
    if content is None:
        _log.debug("dropped %s via read-failure", resolved)
        return
    processed.add(resolved)

    # Gate 7 -- Strip HTML comment blocks before extraction and accumulation.
    content = _HTML_COMMENT_RE.sub("", content)

    # Gate 8 -- Frontmatter glob: parse applies_to; drop on mismatch; strip block.
    fm_match = _FRONTMATTER_RE.match(content)
    if fm_match:
        # Strip the frontmatter from the content regardless of applies_to outcome.
        content = content[fm_match.end():]
        applies_to = _parse_applies_to_glob(fm_match.group(1))
        if applies_to is not None:
            # applies_to declared: test workspace_root against each glob pattern.
            # Match against workspace_root string (or raw path string as fallback).
            test_target = str(workspace_root) if workspace_root is not None else str(path)
            if not any(fnmatch.fnmatch(test_target, pat) for pat in applies_to):
                _log.debug("dropped %s via frontmatter-mismatch (applies_to=%r)", resolved, applies_to)
                return

    # Gate 9 -- Content safelist: drop files matching no allowlist pattern.
    if _CONTENT_SAFELIST and not any(p.search(content) for p in _CONTENT_SAFELIST):
        _log.debug("dropped %s via safelist (no pattern matched)", resolved)
        return

    # Gate 10 -- @include extraction and recursion.
    for raw_target in _extract_include_paths(content):
        include_path = _resolve_include(raw_target, resolved_path.parent)
        if not _approve_include_path(include_path, workspace_root, session_perm_config):
            continue
        _load_file_with_includes(
            include_path, tier, processed, accumulator, depth + 1,
            workspace_root, session_perm_config,
        )

    # Gate 11 -- Accumulate.
    _log.debug("loaded %s at tier %d", resolved, tier)
    accumulator.append((tier, resolved, content))


# ---------------------------------------------------------------------------
# Tier discovery helpers
# ---------------------------------------------------------------------------

def _sorted_md_files(directory: Path) -> list[Path]:
    """Return ``*.md`` files in *directory* sorted case-insensitively."""
    if not directory.is_dir():
        return []
    files = [p for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".md"]
    files.sort(key=lambda p: p.name.lower())
    return files


def _pick_instruction_file(directory: Path) -> Path | None:
    """Return the highest-priority instruction file in *directory* or None.

    Iterates ``WORKSPACE_INSTRUCTION_FILES`` in order, returning the first
    candidate whose path resolves to an existing file.  Returns ``None``
    when none of the candidates exist, indicating the directory contributes
    no root-level instruction file.
    """
    for filename in WORKSPACE_INSTRUCTION_FILES:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def _discover_directory_files(directory: Path) -> list[Path]:
    """Return project-tier files from *directory* in deterministic order.

    Performs the dual-scan at both the directory root and the ``.claude/``
    subdirectory: ``pinpals.md`` is checked before ``CLAUDE.md`` at each
    location.  If the primary name exists, the fallback name is skipped.
    ``rules/*.md`` files under ``.claude/`` are always included regardless
    of which root-level instruction file was selected.
    """
    found: list[Path] = []

    # Root-level instruction file: primary wins, fallback only if primary absent.
    root_file = _pick_instruction_file(directory)
    if root_file is not None:
        found.append(root_file)

    # .claude/ subdirectory instruction file: same dual-scan precedence.
    claude_subdir = directory / ".claude"
    claude_file = _pick_instruction_file(claude_subdir)
    if claude_file is not None:
        found.append(claude_file)

    found.extend(_sorted_md_files(claude_subdir / "rules"))
    return found


def _walk_project_ancestry(workspace_root: Path) -> list[Path]:
    """Collect project-tier files from filesystem root down to workspace."""
    ancestors: list[Path] = []
    current = workspace_root
    while True:
        ancestors.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    ancestors.reverse()

    files: list[Path] = []
    for directory in ancestors:
        files.extend(_discover_directory_files(directory))
    return files


def _load_tier_2(
    user_home: Path,
    processed: set[str],
    accumulator: list[tuple[int, str, str]],
    workspace_root: Path | None = None,
    session_perm_config: SessionPermConfig | None = None,
) -> None:
    """Load user-tier files under ``<home>/.hyperrelay/``."""
    user_dir = user_home / ".hyperrelay"
    main = user_dir / "CLAUDE.md"
    if main.is_file():
        _load_file_with_includes(
            main, 2, processed, accumulator,
            workspace_root=workspace_root,
            session_perm_config=session_perm_config,
        )
    for rule in _sorted_md_files(user_dir / "rules"):
        _load_file_with_includes(
            rule, 2, processed, accumulator,
            workspace_root=workspace_root,
            session_perm_config=session_perm_config,
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load_workspace_md(
    workspace_root: str,
    user_home_override: str | None = None,
    managed_etc_override: str | None = None,
    session_perm_config: SessionPermConfig | None = None,
) -> list[MemoryEntry]:
    """Load the four-tier memory stack rooted at *workspace_root*.

    At Tier 3 (project ancestry), each ancestor directory is scanned for
    the instruction file named in ``WORKSPACE_INSTRUCTION_FILES`` using
    first-match precedence: ``pinpals.md`` is checked before ``CLAUDE.md``,
    and only one file per directory is loaded.  Tiers 1, 2, and 4 retain
    their fixed filenames (``CLAUDE.md`` / ``CLAUDE.local.md``).

    The override parameters redirect the user-home and managed-etc
    lookups for test injection; production callers omit them.  Results
    are cached per resolved workspace path; mutate files and call
    :func:`invalidate_cache` to force a refresh.

    *session_perm_config* is forwarded to the external-include approval gate
    (Gate 10a) inside ``_load_file_with_includes``.  When ``None`` (default),
    external ``@include`` targets are denied silently.  Pass a
    :class:`~server.engine_rebuild.permission_engine.SessionPermConfig` with
    ``yolo_mode=True`` or a populated ``external_include_allowlist`` to permit
    specific or all external includes for this session.

    Note: ``session_perm_config`` is intentionally excluded from the cache key.
    The first call for a given workspace populates the cache by evaluating
    Gate 10a (external-include approval) under that call's permission config.
    Subsequent calls with a DIFFERENT ``session_perm_config`` receive the
    cached result -- the approval gate does NOT re-evaluate per call.  This
    works for the IDE's single-session-per-workspace model but is unsafe in
    a multi-tenant context where different sessions might share a process
    and therefore the cache.  Callers that need per-config isolation MUST
    call :func:`invalidate_cache` before switching configs (or before each
    call from an untrusted session).
    """
    workspace = Path(workspace_root).resolve()
    user_home = Path(user_home_override).resolve() if user_home_override else Path.home()
    managed_etc = (
        Path(managed_etc_override).resolve() if managed_etc_override else Path("/etc/hyperrelay")
    )
    cache_key: _CacheKey = (
        str(workspace),
        str(user_home) if user_home_override else None,
        str(managed_etc) if managed_etc_override else None,
    )
    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached is not None:
            return cached

    accumulator: list[tuple[int, str, str]] = []
    processed: set[str] = set()

    managed_file = managed_etc / "CLAUDE.md"
    if managed_file.is_file():
        _load_file_with_includes(
            managed_file, 1, processed, accumulator,
            workspace_root=workspace,
            session_perm_config=session_perm_config,
        )

    _load_tier_2(
        user_home, processed, accumulator,
        workspace_root=workspace,
        session_perm_config=session_perm_config,
    )

    for project_file in _walk_project_ancestry(workspace):
        _load_file_with_includes(
            project_file, 3, processed, accumulator,
            workspace_root=workspace,
            session_perm_config=session_perm_config,
        )

    local_file = workspace / "CLAUDE.local.md"
    if local_file.is_file():
        _load_file_with_includes(
            local_file, 4, processed, accumulator,
            workspace_root=workspace,
            session_perm_config=session_perm_config,
        )

    entries = [
        MemoryEntry(tier=tier, path=path, content=content, priority_index=idx)
        for idx, (tier, path, content) in enumerate(accumulator)
    ]

    with _cache_lock:
        _cache[cache_key] = entries
    return entries


def format_memory_block(entries: list[MemoryEntry]) -> str:
    """Render *entries* as a single text block or an empty string.

    An empty return value signals that the caller must omit the memory
    section entirely rather than emitting a bare heading.
    """
    if not entries:
        return ""
    chunks: list[str] = []
    for entry in entries:
        header = f"<!-- source: {entry.path} (tier {entry.tier}) -->"
        chunks.append(f"{header}\n{entry.content.rstrip()}")
    return "\n\n".join(chunks)


def generate_pinpals_template() -> str:
    """Return the starter template written to a new pinpals.md on auto-creation.

    The returned string is treated as a locked external input: it was composed
    in a §4.5.9-isolated session and audited against §4.5.7 Stage 2 divergence
    criteria before integration.  Modifying the literal here without a fresh
    isolated composition cycle is a clean-room breach.
    """
    return """\
# pinpals.md -- HyperRelay Project Instructions

This file is HyperRelay's project-instruction file for this directory.
When you start a conversation in this project, the HyperRelay assistant reads
this file and carries its contents as durable context throughout the session.
Whatever you write here becomes part of the assistant's working knowledge
for every chat in this codebase.

## What to put here

Some examples of what developers typically write:

- Naming and style conventions specific to this project (for instance,
  "all async handlers return typed Result objects, never bare exceptions").
- Directories or files the assistant should leave alone ("do not touch
  `legacy/payments/` -- it is frozen pending audit").
- The project's purpose or scope in plain terms ("this repo is the
  data-ingest pipeline only; the frontend lives in a separate repo").
- Domain vocabulary the assistant needs for accurate answers (for example,
  a short glossary of internal terms, service names, or data-model names
  that are not self-explanatory).

Keep entries specific. A well-scoped note about this codebase is more
useful than general programming guidance the assistant already carries.

## Coming from CLAUDE.md

If a `CLAUDE.md` file exists in this same directory, the assistant will
read it automatically as a fallback so you do not need to migrate your
existing instructions. When both files are present, `pinpals.md` (this
file) takes priority. You can migrate at your own pace or leave
`CLAUDE.md` in place indefinitely.

## This file is optional

The assistant works without this file. You can leave the body empty,
fill it gradually as you find yourself explaining the same context
repeatedly, or delete the file entirely if this project needs no
persistent context. There is no required format.
"""


def ensure_workspace_md_exists(project_root: str) -> Path | None:
    """Write a starter pinpals.md to *project_root* when no instruction file exists.

    Fires only when BOTH ``pinpals.md`` AND ``CLAUDE.md`` are absent from
    *project_root*.  If either file is already present, this is a no-op and
    returns ``None`` -- the existing file is left completely untouched.

    On successful creation, writes the template from
    :func:`generate_pinpals_template` to ``<project_root>/pinpals.md`` and
    returns the resolved :class:`~pathlib.Path`.  Returns ``None`` on any I/O
    failure (``PermissionError``, ``OSError``); the error is swallowed
    silently following the same pattern as :func:`_safe_read`.
    """
    root = Path(project_root)
    pinpals_path = root / "pinpals.md"
    claude_path = root / "CLAUDE.md"

    if pinpals_path.is_file() or claude_path.is_file():
        return None

    try:
        pinpals_path.write_text(generate_pinpals_template(), encoding="utf-8")
    except (PermissionError, OSError):
        return None
    # Caller responsibility: invalidate_cache(project_root) before the next
    # load_workspace_md if this root may have been cached as empty earlier
    # in the process lifetime.  This function deliberately does not invalidate
    # to keep the helper pure with respect to module-level cache state.
    return pinpals_path.resolve()
