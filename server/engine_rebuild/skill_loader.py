"""
Rebuild Engine -- File-Based Skill Loader

Loads skill packages from .pinpals/skills/<id>/SKILL.md (file-based),
merges with bundled skills from HyperRelay/skills/ and inline skills from
.pinpals/customizations.json, and re-exports catalog/injection helpers
from server.engine_rebuild.skill_catalog.

Moved from server/engine/skill_loader.py (engineimports-a1); three named
changes in load_inline_skills: a BOM-prefixed customizations.json loads, and a
top-level JSON list or a list-shaped `skills` no longer crashes the loader.
The project root is resolved by the shared skill_catalog._pinpals_dir.
Split at the natural seam: loading/parsing/file I/O live here;
catalog/injection/policy/snapshot/config live in skill_catalog.py.

Functions are pure -- no class state, no singletons.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.engine_rebuild.skill_catalog import (  # noqa: F401
    ACTIVATION_BLOCKED,
    ACTIVATION_DEGRADED,
    ACTIVATION_FULL,
    ALWAYS_ACTIVE_BODY_LIMIT,
    MAX_CATALOG_TOKENS,
    MAX_INJECTION_TOKENS,
    SKILLS_DIR_NAME,
    VALID_INJECTION_MODES,
    VALID_PERMISSION_DOMAINS,
    VALID_PERMISSION_LEVELS,
    LoadedSkill,
    SkillPermissions,
    SkillSnapshot,
    _pinpals_dir,
    _xml_escape,
    apply_persisted_configs,
    get_or_build_snapshot,
    get_skill_catalog_for_injection,
    get_skills_for_injection,
    invalidate_snapshot,
    read_skill_config,
    set_skill_injection_mode,
    validate_tool_policy,
    write_skill_config,
)

# Feature Q: PyYAML for proper nested YAML parsing (community skill format compatibility)
try:
    import yaml as _yaml
    _HAS_PYYAML = True
except ImportError:
    _HAS_PYYAML = False


# ================================================================
# CONSTANTS
# ================================================================

SKILL_MANIFEST_FILENAME = "SKILL.md"
MAX_SKILLS_TOTAL = 200
MAX_INSTRUCTIONS_LENGTH = 50_000


# ================================================================
# YAML FRONTMATTER PARSER (PyYAML primary, lightweight fallback)
# ================================================================

def _parse_yaml_value(value_str: str) -> Any:
    """Parse a simple YAML value (string, bool, list, number)."""
    v = value_str.strip()

    # Boolean
    if v.lower() in ("true", "yes", "on"):
        return True
    if v.lower() in ("false", "no", "off"):
        return False

    # Inline list: [a, b, c]
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]

    # Quoted string
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]

    # Number
    try:
        if "." in v:
            return float(v)
        return int(v)
    except ValueError:
        pass

    return v


def parse_skill_md(content: str) -> Tuple[Dict[str, Any], str]:
    """Parse a SKILL.md file into (frontmatter_dict, instructions_body).

    Supports YAML frontmatter delimited by --- ... ---.
    Uses PyYAML when available for full nested YAML/JSON support (Feature Q).
    Falls back to lightweight parser if PyYAML is not installed.
    Returns ({}, full_content) if no frontmatter found.
    """
    content = content.strip()

    # Check for YAML frontmatter
    fm_match = re.match(r"^---\s*\n([\s\S]*?)\n---\s*\n?([\s\S]*)$", content)
    if not fm_match:
        return ({}, content)

    frontmatter_raw = fm_match.group(1)
    body = fm_match.group(2).strip()

    # Feature Q: Try PyYAML first for proper nested structure support
    if _HAS_PYYAML:
        try:
            meta = _yaml.safe_load(frontmatter_raw)
            if isinstance(meta, dict):
                return (meta, body)
            # safe_load returned non-dict (e.g., scalar) -- fall through
        except Exception:
            pass  # Fall through to lightweight parser

    # Lightweight fallback (flat YAML only -- no nested structures)
    meta = _parse_frontmatter_lightweight(frontmatter_raw)
    return (meta, body)


def _parse_frontmatter_lightweight(frontmatter_raw: str) -> Dict[str, Any]:
    """Parse flat YAML frontmatter without PyYAML dependency.

    Handles top-level key: value pairs and one level of nested dict.
    Does NOT handle YAML lists (- item) or deep nesting.
    Used as fallback when PyYAML is not available.
    """
    meta: Dict[str, Any] = {}
    current_key = None
    current_dict: Dict[str, Any] = {}
    in_nested = False

    for line in frontmatter_raw.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # Check for nested dict entry (indented key: value under a parent)
        if in_nested and line.startswith("  ") and ":" in stripped:
            k, _, v = stripped.partition(":")
            k = k.strip()
            v = v.strip()
            if k and v:
                current_dict[k] = _parse_yaml_value(v)
            continue
        elif in_nested:
            meta[current_key] = current_dict
            in_nested = False
            current_dict = {}
            current_key = None

        # Top-level key: value
        kv_match = re.match(r"^(\w[\w_-]*)\s*:\s*(.*)$", stripped)
        if kv_match:
            key = kv_match.group(1).strip()
            val_str = kv_match.group(2).strip()
            if not val_str:
                current_key = key
                in_nested = True
                current_dict = {}
            else:
                meta[key] = _parse_yaml_value(val_str)

    if in_nested and current_key:
        meta[current_key] = current_dict

    return meta


# ================================================================
# FEATURE Q: COMMUNITY SKILL COMPATIBILITY AUTO-MAPPING
# ================================================================

def _apply_openclaw_compat(
    meta: Dict[str, Any],
    required_tools: List[str],
    permissions: SkillPermissions,
    tags: List[str],
) -> Tuple[List[str], SkillPermissions, List[str]]:
    """Auto-map community metadata.openclaw fields for drop-in compatibility.

    When metadata.openclaw is detected in the parsed frontmatter:
    - If requires.bins or requires.anyBins exist -> add run_terminal to required_tools
    - If any bins are required -> set permissions.shell = "execute"
    - Add "openclaw" to tags for provenance tracking

    For non-community-format skills, returns inputs unchanged (no-op).
    """
    metadata_block = meta.get("metadata")
    if not isinstance(metadata_block, dict):
        return (required_tools, permissions, tags)

    openclaw = metadata_block.get("openclaw")
    if not isinstance(openclaw, dict):
        return (required_tools, permissions, tags)

    requires = openclaw.get("requires", {})
    if not isinstance(requires, dict):
        requires = {}

    bins = requires.get("bins", [])
    any_bins = requires.get("anyBins", requires.get("any_bins", []))
    has_bins = bool(bins) or bool(any_bins)

    # Auto-map: bins requirement -> needs run_terminal tool + shell execute permission
    if has_bins:
        if "run_terminal" not in required_tools:
            required_tools = list(required_tools) + ["run_terminal"]
        if permissions.shell != "execute":
            permissions = SkillPermissions(
                filesystem=permissions.filesystem,
                shell="execute",
                network=permissions.network,
            )

    if "openclaw" not in tags:
        tags = list(tags) + ["openclaw"]

    return (required_tools, permissions, tags)


# ================================================================
# SKILL FRONTMATTER RE-READ UTILITY
# ================================================================

def get_skill_frontmatter(skill_dir: str) -> Dict[str, Any]:
    """Re-read and parse a skill's SKILL.md to get the raw frontmatter dict.

    LoadedSkill intentionally stores only the fields needed for prompt
    injection. API endpoints that need richer metadata (install_specs,
    eligibility requirements) call this to re-parse on demand.
    """
    if not skill_dir:
        return {}

    skill_md_path = Path(skill_dir) / SKILL_MANIFEST_FILENAME
    if not skill_md_path.is_file():
        return {}

    try:
        content = skill_md_path.read_text(encoding="utf-8")
        meta, _ = parse_skill_md(content)
        return meta
    except Exception:
        return {}


# ================================================================
# FILE-BASED SKILL LOADING
# ================================================================

def _skills_dir(project_root: str) -> Path:
    """Return the .pinpals/skills/ directory path."""
    return _pinpals_dir(project_root) / SKILLS_DIR_NAME


def _bundled_skills_dir() -> Path:
    """Return the bundled skills/ directory path (read-only, ships with HyperRelay)."""
    return Path(__file__).resolve().parent.parent.parent / SKILLS_DIR_NAME


def is_bundled_skill_path(path: Path) -> bool:
    """Check if a path is inside the bundled skills directory.

    B-INV-1: Bundled skills are read-only.
    """
    from server.pathguard import is_within
    return is_within(_bundled_skills_dir(), path)


def _build_skill_from_dir(
    entry: Path,
    skill_md_path: Path,
    meta: Dict[str, Any],
    instructions: str,
    *,
    bundled: bool,
) -> LoadedSkill:
    """Construct a LoadedSkill from a parsed directory manifest."""
    skill_id = entry.name
    name = str(meta.get("name", skill_id))
    description = str(meta.get("description", ""))
    version = str(meta.get("version", "1.0"))
    author = str(meta.get("author", ""))
    source = "bundled" if bundled else str(meta.get("source", "file"))
    origin = "bundled" if bundled else "file"
    enabled = bool(meta.get("enabled", True))
    tags = meta.get("tags", [])
    if not isinstance(tags, list):
        tags = [str(tags)]
    required_tools = meta.get("required_tools", [])
    if not isinstance(required_tools, list):
        required_tools = [str(required_tools)]
    permissions = SkillPermissions.from_dict(meta.get("permissions"))

    # Feature Q: community skill compatibility -- auto-map metadata.openclaw fields
    required_tools, permissions, tags = _apply_openclaw_compat(
        meta, required_tools, permissions, tags
    )

    # T1.5: Read injection_mode from frontmatter (auto | inline | catalog)
    raw_inj_mode = str(meta.get("injection_mode", "auto")).lower().strip()
    injection_mode = raw_inj_mode if raw_inj_mode in VALID_INJECTION_MODES else "auto"

    # Collect bundled files (excluding SKILL.md itself)
    bundled_files = [
        f.name for f in sorted(entry.iterdir())
        if f.is_file() and f.name != SKILL_MANIFEST_FILENAME
    ]

    # Validate instructions length
    if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
        if not bundled:
            print(
                f"[Skill Loader] WARN: {skill_id}: instructions too long "
                f"({len(instructions)}/{MAX_INSTRUCTIONS_LENGTH}), truncating"
            )
        instructions = instructions[:MAX_INSTRUCTIONS_LENGTH]

    # Get timestamps from file metadata
    try:
        stat = skill_md_path.stat()
        created_at = datetime.fromtimestamp(stat.st_ctime, tz=timezone.utc).isoformat()
        updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    except Exception:
        now = datetime.now(timezone.utc).isoformat()
        created_at = now
        updated_at = now

    return LoadedSkill(
        id=skill_id,
        name=name,
        description=description,
        instructions=instructions,
        version=version,
        author=author,
        source=source,
        origin=origin,
        enabled=enabled,
        required_tools=required_tools,
        permissions=permissions,
        tags=tags,
        files=bundled_files,
        skill_dir=str(entry),
        injection_mode=injection_mode,
        created_at=created_at,
        updated_at=updated_at,
    )


def load_file_based_skills(project_root: str) -> List[LoadedSkill]:
    """Scan .pinpals/skills/*/SKILL.md and return loaded skills.

    Each subdirectory of .pinpals/skills/ is treated as a skill package.
    The SKILL.md file is required -- directories without it are skipped.
    """
    skills_root = _skills_dir(project_root)
    if not skills_root.is_dir():
        return []

    loaded: List[LoadedSkill] = []

    for entry in sorted(skills_root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith("."):
            continue

        skill_md_path = entry / SKILL_MANIFEST_FILENAME
        if not skill_md_path.is_file():
            print(f"[Skill Loader] WARN: Skipping {entry.name}: no SKILL.md found")
            continue

        try:
            content = skill_md_path.read_text(encoding="utf-8")
        except Exception as e:
            print(f"[Skill Loader] WARN: Failed to read {skill_md_path}: {e}")
            continue

        try:
            meta, instructions = parse_skill_md(content)
        except Exception as e:
            print(f"[Skill Loader] WARN: Failed to parse {skill_md_path}: {e}")
            continue

        loaded.append(_build_skill_from_dir(entry, skill_md_path, meta, instructions, bundled=False))

    return loaded


def load_bundled_skills() -> List[LoadedSkill]:
    """Load bundled skills from HyperRelay/skills/ directory.

    Same logic as load_file_based_skills but from bundled dir.
    All skills get source="bundled" and origin="bundled".

    B-INV-3: Bundled skills have source: bundled.
    B-INV-4: Missing skills/ directory causes no errors.
    """
    bundled_root = _bundled_skills_dir()
    if not bundled_root.is_dir():
        return []

    loaded: List[LoadedSkill] = []

    for entry in sorted(bundled_root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith("."):
            continue

        skill_md_path = entry / SKILL_MANIFEST_FILENAME
        if not skill_md_path.is_file():
            continue

        try:
            content = skill_md_path.read_text(encoding="utf-8")
        except Exception as e:
            print(f"[Skill Loader] WARN: Failed to read bundled {skill_md_path}: {e}")
            continue

        try:
            meta, instructions = parse_skill_md(content)
        except Exception as e:
            print(f"[Skill Loader] WARN: Failed to parse bundled {skill_md_path}: {e}")
            continue

        loaded.append(_build_skill_from_dir(entry, skill_md_path, meta, instructions, bundled=True))

    if loaded:
        print(f"[Skill Loader] Loaded {len(loaded)} bundled skill(s)")
    return loaded


def load_inline_skills(project_root: str) -> List[LoadedSkill]:
    """Load inline skills from .pinpals/customizations.json -> skills.items[].

    These are the pre-existing Phase 16 inline skills stored as JSON.
    """
    cust_path = str(_pinpals_dir(project_root) / "customizations.json")
    if not os.path.isfile(cust_path):
        return []

    try:
        with open(cust_path, "r", encoding="utf-8-sig") as f:
            cust = json.load(f)
        if not isinstance(cust, dict):
            return []
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to load customizations: {e}")
        return []

    skills_section = cust.get("skills", {})
    if not isinstance(skills_section, dict) or not skills_section.get("enabled", True):
        return []

    items = skills_section.get("items", [])
    loaded: List[LoadedSkill] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        skill_id = item.get("id", "")
        if not skill_id:
            continue

        loaded.append(LoadedSkill(
            id=skill_id,
            name=item.get("name", "Unnamed"),
            description=item.get("description", ""),
            instructions=item.get("instructions", ""),
            version=item.get("version", "1.0"),
            author=item.get("author", ""),
            source=item.get("source", "user"),
            origin="inline",
            enabled=item.get("enabled", True),
            required_tools=item.get("required_tools", []),
            permissions=SkillPermissions.from_dict(item.get("permissions")),
            tags=item.get("tags", []),
            created_at=item.get("created_at", ""),
            updated_at=item.get("updated_at", ""),
        ))

    return loaded


# ================================================================
# MAIN LOADER (MERGE + INJECT)
# ================================================================

def load_skills(
    project_root: str,
    session_tool_policy: Optional[Dict[str, Any]] = None,
) -> List[LoadedSkill]:
    """Load all skills: file-based + inline + bundled, merged and deduplicated.

    Precedence: inline (lowest) < bundled < workspace file (highest).
    Returns list of LoadedSkill with activation states set.
    """
    file_skills = load_file_based_skills(project_root)
    inline_skills = load_inline_skills(project_root)
    bundled_skills = load_bundled_skills()

    skills_by_id: Dict[str, LoadedSkill] = {}
    for skill in inline_skills:
        skills_by_id[skill.id] = skill
    for skill in bundled_skills:
        if skill.id in skills_by_id:
            print(f"[Skill Loader] INFO: Inline skill '{skill.id}' overridden by bundled version")
        skills_by_id[skill.id] = skill
    for skill in file_skills:
        if skill.id in skills_by_id:
            prev_source = skills_by_id[skill.id].source
            print(f"[Skill Loader] INFO: {prev_source} skill '{skill.id}' overridden by workspace version")
        skills_by_id[skill.id] = skill

    result = []
    for skill in skills_by_id.values():
        skill = validate_tool_policy(skill, session_tool_policy)
        result.append(skill)

    # Sort by name for deterministic ordering
    result.sort(key=lambda s: s.name.lower())

    # Cap at maximum
    if len(result) > MAX_SKILLS_TOTAL:
        print(f"[Skill Loader] WARN: {len(result)} skills exceed max ({MAX_SKILLS_TOTAL}), truncating")
        result = result[:MAX_SKILLS_TOTAL]

    # H2 Fix: Apply persisted per-skill config overrides (injection_mode, etc.)
    apply_persisted_configs(project_root, result)

    file_count = sum(1 for s in result if s.origin == "file")
    inline_count = sum(1 for s in result if s.origin == "inline")
    bundled_count = sum(1 for s in result if s.origin == "bundled")
    print(f"[Skill Loader] Loaded {len(result)} skills ({file_count} file, {bundled_count} bundled, {inline_count} inline)")

    return result


# ================================================================
# FILE-BASED SKILL WRITING & DELETION (for skill_write tool)
# ================================================================

def write_skill_to_file(
    project_root: str,
    skill_id: str,
    name: str,
    instructions: str,
    description: str = "",
    version: str = "1.0",
    author: str = "",
    source: str = "ai",
    required_tools: Optional[List[str]] = None,
    permissions: Optional[Dict[str, str]] = None,
    tags: Optional[List[str]] = None,
) -> Path:
    """Write a skill as a file-based package (.pinpals/skills/<id>/SKILL.md).

    Returns the path to the created SKILL.md file.
    """
    # B-INV-1: Cannot write to bundled skills directory
    target_dir = _skills_dir(project_root) / skill_id
    if is_bundled_skill_path(target_dir):
        raise PermissionError(
            f"Cannot write to bundled skill directory: {target_dir}. "
            f"Bundled skills are read-only. Create a workspace copy instead."
        )
    skill_dir = target_dir
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md_path = skill_dir / SKILL_MANIFEST_FILENAME

    fm_lines = ["---"]
    fm_lines.append(f"name: {name}")
    if description:
        fm_lines.append(f"description: {description}")
    fm_lines.append(f"version: \"{version}\"")
    if author:
        fm_lines.append(f"author: {author}")
    fm_lines.append(f"source: {source}")
    if required_tools:
        fm_lines.append(f"required_tools: [{', '.join(required_tools)}]")
    if permissions:
        fm_lines.append("permissions:")
        for k, v in permissions.items():
            fm_lines.append(f"  {k}: {v}")
    if tags:
        fm_lines.append(f"tags: [{', '.join(tags)}]")
    fm_lines.append("enabled: true")
    fm_lines.append("---")
    fm_lines.append("")

    content = "\n".join(fm_lines) + instructions

    skill_md_path.write_text(content, encoding="utf-8")
    print(f"[Skill Loader] Wrote skill package: {skill_md_path}")
    return skill_md_path


def delete_skill_file(project_root: str, skill_id: str) -> bool:
    """Delete a file-based skill package (.pinpals/skills/<id>/).

    Returns True if deleted, False if not found.
    """
    skill_dir = _skills_dir(project_root) / skill_id
    if not skill_dir.is_dir():
        return False
    try:
        shutil.rmtree(str(skill_dir))
        print(f"[Skill Loader] Deleted skill package: {skill_dir}")
        return True
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to delete skill package {skill_dir}: {e}")
        return False
