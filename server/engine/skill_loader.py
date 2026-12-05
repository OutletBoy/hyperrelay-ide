"""
Phase 45 M10: File-Based Skill Loader

Loads skill packages from .pinpals/skills/<id>/SKILL.md (file-based)
and merges with inline skills from customizations.json.

File-based skills use YAML frontmatter + markdown body:
    ---
    name: explain-code
    description: Explains code with diagrams
    version: "1.0"
    author: user
    source: user
    required_tools: [read_file, search]
    permissions:
      filesystem: read
    tags: [code, explanation]
    enabled: true
    ---
    When explaining code, always include:
    1. Start with an analogy...

Merge rules:
- File-based skills take precedence over inline on ID collision
- Inline skills (customizations.json) remain supported for backwards compat
- AI-created skills via skill_write can be stored either way

Functions are pure — no class state, no singletons.
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from server.engine.storage_paths import pinpals_dir

# Feature Q: PyYAML for proper nested YAML parsing (community skill format compatibility)
try:
    import yaml as _yaml
    _HAS_PYYAML = True
except ImportError:
    _HAS_PYYAML = False


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

SKILLS_DIR_NAME = "skills"
SKILL_MANIFEST_FILENAME = "SKILL.md"
MAX_SKILLS_TOTAL = 200
MAX_INSTRUCTIONS_LENGTH = 50_000
MAX_INJECTION_TOKENS = 3000  # Token budget for skill injection into prompt

# Tool activation states
ACTIVATION_FULL = "full"
ACTIVATION_DEGRADED = "degraded"
ACTIVATION_BLOCKED = "blocked"

# Valid permission levels
VALID_PERMISSION_LEVELS = frozenset({"none", "read", "write", "execute"})
VALID_PERMISSION_DOMAINS = frozenset({"filesystem", "shell", "network"})


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class SkillPermissions:
    """Declared permission requirements for a skill."""
    filesystem: str = "none"   # none | read | write
    shell: str = "none"        # none | execute
    network: str = "none"      # none | read | write

    def to_dict(self) -> Dict[str, str]:
        return {"filesystem": self.filesystem, "shell": self.shell, "network": self.network}

    @classmethod
    def from_dict(cls, d: Optional[Dict[str, Any]]) -> "SkillPermissions":
        if not d or not isinstance(d, dict):
            return cls()
        return cls(
            filesystem=str(d.get("filesystem", "none")),
            shell=str(d.get("shell", "none")),
            network=str(d.get("network", "none")),
        )


@dataclass
class LoadedSkill:
    """A skill loaded from either file or inline, ready for injection."""
    id: str
    name: str
    description: str = ""
    instructions: str = ""
    version: str = "1.0"
    author: str = ""
    source: str = "user"           # user | ai | imported | community | file
    origin: str = "inline"         # inline | file
    enabled: bool = True
    required_tools: List[str] = field(default_factory=list)
    permissions: SkillPermissions = field(default_factory=SkillPermissions)
    tags: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    skill_dir: Optional[str] = None  # Absolute path to skill folder (file-based only)
    activation: str = ACTIVATION_FULL  # full | degraded | blocked
    injection_mode: str = "auto"       # T1.5 Invariant L: auto | inline | catalog
    degraded_tools: List[str] = field(default_factory=list)  # Tools unavailable in degraded mode
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "instructions": self.instructions,
            "version": self.version,
            "author": self.author,
            "source": self.source,
            "origin": self.origin,
            "enabled": self.enabled,
            "required_tools": self.required_tools,
            "permissions": self.permissions.to_dict(),
            "tags": self.tags,
            "files": self.files,
            "activation": self.activation,
            "injection_mode": self.injection_mode,
            "degraded_tools": self.degraded_tools,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ════════════════════════════════════════════════════════════════
# YAML FRONTMATTER PARSER (PyYAML primary, lightweight fallback)
# ════════════════════════════════════════════════════════════════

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
    """
    Parse a SKILL.md file into (frontmatter_dict, instructions_body).

    Supports YAML frontmatter delimited by --- ... ---.
    Uses PyYAML when available for full nested YAML/JSON support (Feature Q).
    Falls back to lightweight parser if PyYAML is not installed.
    Returns ({}, full_content) if no frontmatter found.
    """
    content = content.strip()

    # Check for YAML frontmatter
    fm_match = re.match(r'^---\s*\n([\s\S]*?)\n---\s*\n?([\s\S]*)$', content)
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
            # safe_load returned non-dict (e.g., scalar) — fall through
        except Exception:
            pass  # Fall through to lightweight parser

    # Lightweight fallback (flat YAML only — no nested structures)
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
            # End of nested dict
            meta[current_key] = current_dict
            in_nested = False
            current_dict = {}
            current_key = None

        # Top-level key: value
        kv_match = re.match(r'^(\w[\w_-]*)\s*:\s*(.*)$', stripped)
        if kv_match:
            key = kv_match.group(1).strip()
            val_str = kv_match.group(2).strip()
            if not val_str:
                # Might be start of nested dict
                current_key = key
                in_nested = True
                current_dict = {}
            else:
                meta[key] = _parse_yaml_value(val_str)

    # Flush any remaining nested dict
    if in_nested and current_key:
        meta[current_key] = current_dict

    return meta


# ════════════════════════════════════════════════════════════════
# FEATURE Q: COMMUNITY SKILL COMPATIBILITY AUTO-MAPPING
# ════════════════════════════════════════════════════════════════

def _apply_openclaw_compat(
    meta: Dict[str, Any],
    required_tools: List[str],
    permissions: "SkillPermissions",
    tags: List[str],
) -> Tuple[List[str], "SkillPermissions", List[str]]:
    """Auto-map community metadata.openclaw fields for drop-in compatibility.

    When metadata.openclaw is detected in the parsed frontmatter:
    - If requires.bins or requires.anyBins exist → add run_terminal to required_tools
    - If any bins are required → set permissions.shell = "execute"
    - Add "openclaw" to tags for provenance tracking

    For non-community-format skills, returns inputs unchanged (no-op).

    Args:
        meta: Parsed frontmatter dict from parse_skill_md().
        required_tools: Current required_tools list.
        permissions: Current SkillPermissions instance.
        tags: Current tags list.

    Returns:
        Tuple of (required_tools, permissions, tags), potentially modified.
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

    # Auto-map: bins requirement → needs run_terminal tool + shell execute permission
    if has_bins:
        if "run_terminal" not in required_tools:
            required_tools = list(required_tools) + ["run_terminal"]
        if permissions.shell != "execute":
            permissions = SkillPermissions(
                filesystem=permissions.filesystem,
                shell="execute",
                network=permissions.network,
            )

    # Add community format tag for provenance tracking
    if "openclaw" not in tags:
        tags = list(tags) + ["openclaw"]

    return (required_tools, permissions, tags)


# ════════════════════════════════════════════════════════════════
# SKILL FRONTMATTER RE-READ UTILITY
# ════════════════════════════════════════════════════════════════

def get_skill_frontmatter(skill_dir: str) -> Dict[str, Any]:
    """Re-read and parse a skill's SKILL.md to get the raw frontmatter dict.

    LoadedSkill intentionally stores only the fields needed for prompt
    injection. API endpoints that need richer metadata (install_specs,
    eligibility requirements) call this to re-parse on demand.

    Args:
        skill_dir: Absolute path to the skill directory.

    Returns:
        Parsed frontmatter dict, or empty dict on failure.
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


# ════════════════════════════════════════════════════════════════
# FILE-BASED SKILL LOADING
# ════════════════════════════════════════════════════════════════

def _skills_dir(project_root: str) -> Path:
    """Return the .pinpals/skills/ directory path."""
    return pinpals_dir(project_root) / SKILLS_DIR_NAME


def _bundled_skills_dir() -> Path:
    """Return the bundled skills/ directory path (read-only, ships with HyperRelay)."""
    return Path(__file__).resolve().parent.parent.parent / SKILLS_DIR_NAME


def is_bundled_skill_path(path: Path) -> bool:
    """Check if a path is inside the bundled skills directory.

    B-INV-1: Bundled skills are read-only.
    """
    try:
        bundled = _bundled_skills_dir().resolve()
        return str(path.resolve()).startswith(str(bundled))
    except Exception:
        return False


def load_file_based_skills(project_root: str) -> List[LoadedSkill]:
    """
    Scan .pinpals/skills/*/SKILL.md and return loaded skills.

    Each subdirectory of .pinpals/skills/ is treated as a skill package.
    The SKILL.md file is required — directories without it are skipped.
    """
    skills_root = _skills_dir(project_root)
    if not skills_root.is_dir():
        return []

    loaded: List[LoadedSkill] = []

    for entry in sorted(skills_root.iterdir()):
        if not entry.is_dir():
            continue
        # Skip hidden directories and quarantine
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

        skill_id = entry.name
        name = str(meta.get("name", skill_id))
        description = str(meta.get("description", ""))
        version = str(meta.get("version", "1.0"))
        author = str(meta.get("author", ""))
        source = str(meta.get("source", "file"))
        enabled = bool(meta.get("enabled", True))
        tags = meta.get("tags", [])
        if not isinstance(tags, list):
            tags = [str(tags)]
        required_tools = meta.get("required_tools", [])
        if not isinstance(required_tools, list):
            required_tools = [str(required_tools)]
        permissions = SkillPermissions.from_dict(meta.get("permissions"))

        # Feature Q: community skill compatibility — auto-map metadata.openclaw fields
        required_tools, permissions, tags = _apply_openclaw_compat(
            meta, required_tools, permissions, tags
        )

        # T1.5: Read injection_mode from frontmatter (auto | inline | catalog)
        _raw_inj_mode = str(meta.get("injection_mode", "auto")).lower().strip()
        injection_mode = _raw_inj_mode if _raw_inj_mode in ("auto", "inline", "catalog") else "auto"

        # Collect bundled files (excluding SKILL.md itself)
        bundled_files = []
        for f in sorted(entry.iterdir()):
            if f.is_file() and f.name != SKILL_MANIFEST_FILENAME:
                bundled_files.append(f.name)

        # Validate instructions length
        if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
            print(f"[Skill Loader] WARN: {skill_id}: instructions too long ({len(instructions)}/{MAX_INSTRUCTIONS_LENGTH}), truncating")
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

        loaded.append(LoadedSkill(
            id=skill_id,
            name=name,
            description=description,
            instructions=instructions,
            version=version,
            author=author,
            source=source,
            origin="file",
            enabled=enabled,
            required_tools=required_tools,
            permissions=permissions,
            tags=tags,
            files=bundled_files,
            skill_dir=str(entry),
            injection_mode=injection_mode,
            created_at=created_at,
            updated_at=updated_at,
        ))

    return loaded


def load_bundled_skills() -> List[LoadedSkill]:
    """
    Load bundled skills from HyperRelay/skills/ directory.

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

        skill_id = entry.name
        name = str(meta.get("name", skill_id))
        description = str(meta.get("description", ""))
        version = str(meta.get("version", "1.0"))
        author = str(meta.get("author", ""))
        enabled = bool(meta.get("enabled", True))
        tags = meta.get("tags", [])
        if not isinstance(tags, list):
            tags = [str(tags)]
        required_tools = meta.get("required_tools", [])
        if not isinstance(required_tools, list):
            required_tools = [str(required_tools)]
        permissions = SkillPermissions.from_dict(meta.get("permissions"))

        # Feature Q: community skill compatibility — auto-map metadata.openclaw fields
        required_tools, permissions, tags = _apply_openclaw_compat(
            meta, required_tools, permissions, tags
        )

        # T1.5: Read injection_mode from frontmatter
        _raw_inj_mode = str(meta.get("injection_mode", "auto")).lower().strip()
        injection_mode = _raw_inj_mode if _raw_inj_mode in ("auto", "inline", "catalog") else "auto"

        bundled_files = []
        for f in sorted(entry.iterdir()):
            if f.is_file() and f.name != SKILL_MANIFEST_FILENAME:
                bundled_files.append(f.name)

        if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
            instructions = instructions[:MAX_INSTRUCTIONS_LENGTH]

        try:
            stat = skill_md_path.stat()
            created_at = datetime.fromtimestamp(stat.st_ctime, tz=timezone.utc).isoformat()
            updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        except Exception:
            now = datetime.now(timezone.utc).isoformat()
            created_at = now
            updated_at = now

        loaded.append(LoadedSkill(
            id=skill_id,
            name=name,
            description=description,
            instructions=instructions,
            version=version,
            author=author,
            source="bundled",
            origin="bundled",
            enabled=enabled,
            required_tools=required_tools,
            permissions=permissions,
            tags=tags,
            files=bundled_files,
            skill_dir=str(entry),
            injection_mode=injection_mode,
            created_at=created_at,
            updated_at=updated_at,
        ))

    if loaded:
        print(f"[Skill Loader] Loaded {len(loaded)} bundled skill(s)")
    return loaded


def load_inline_skills(project_root: str) -> List[LoadedSkill]:
    """
    Load inline skills from customizations.json → skills.items[].

    These are the pre-existing Phase 16 inline skills stored as JSON.
    """
    from server.engine.customizations import load_customizations

    cust_path = str(pinpals_dir(project_root) / "customizations.json")
    if not os.path.isfile(cust_path):
        return []

    try:
        cust = load_customizations(cust_path)
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to load customizations: {e}")
        return []

    skills_section = cust.get("skills", {})
    if not skills_section.get("enabled", True):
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


# ════════════════════════════════════════════════════════════════
# TOOL POLICY VALIDATION
# ════════════════════════════════════════════════════════════════

def validate_tool_policy(
    skill: LoadedSkill,
    session_tool_policy: Optional[Dict[str, Any]] = None,
) -> LoadedSkill:
    """
    Validate a skill's required_tools against the session's tool policy.

    Returns the same skill with activation state set:
    - FULL: All required tools available
    - DEGRADED: Some tools unavailable (listed in degraded_tools)
    - BLOCKED: Permissions exceed session ceiling

    If no session_tool_policy is provided, defaults to permissive (FULL).
    """
    if not session_tool_policy:
        # Permissive default (single-user local mode)
        skill.activation = ACTIVATION_FULL
        return skill

    allowed_tools = set(session_tool_policy.get("allowed_tools", []))
    blocked_tools = set(session_tool_policy.get("blocked_tools", []))
    permission_ceiling = session_tool_policy.get("permission_ceiling", {})

    # Check required tools
    if skill.required_tools:
        unavailable = []
        for tool in skill.required_tools:
            if tool in blocked_tools:
                unavailable.append(tool)
            elif allowed_tools and tool not in allowed_tools:
                unavailable.append(tool)

        if unavailable:
            skill.degraded_tools = unavailable
            skill.activation = ACTIVATION_DEGRADED

    # Check permission ceiling
    if permission_ceiling:
        perms = skill.permissions
        ceiling_fs = permission_ceiling.get("filesystem", "write")
        ceiling_shell = permission_ceiling.get("shell", "execute")
        ceiling_net = permission_ceiling.get("network", "write")

        # Simple level comparison: none < read < write < execute
        level_order = {"none": 0, "read": 1, "write": 2, "execute": 3}

        if level_order.get(perms.filesystem, 0) > level_order.get(ceiling_fs, 2):
            skill.activation = ACTIVATION_BLOCKED
            return skill
        if level_order.get(perms.shell, 0) > level_order.get(ceiling_shell, 3):
            skill.activation = ACTIVATION_BLOCKED
            return skill
        if level_order.get(perms.network, 0) > level_order.get(ceiling_net, 2):
            skill.activation = ACTIVATION_BLOCKED
            return skill

    if skill.activation != ACTIVATION_DEGRADED:
        skill.activation = ACTIVATION_FULL

    return skill


# ════════════════════════════════════════════════════════════════
# MAIN LOADER (MERGE + INJECT)
# ════════════════════════════════════════════════════════════════

def load_skills(
    project_root: str,
    session_tool_policy: Optional[Dict[str, Any]] = None,
) -> List[LoadedSkill]:
    """
    Load all skills: file-based + inline, merged and deduplicated.

    File-based skills take precedence on ID collision.
    Returns list of LoadedSkill with activation states set.
    """
    file_skills = load_file_based_skills(project_root)
    inline_skills = load_inline_skills(project_root)
    bundled_skills = load_bundled_skills()

    # Build ID map with merge precedence: inline (lowest) < bundled < workspace file (highest)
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

    # Validate tool policies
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


# ════════════════════════════════════════════════════════════════
# PROMPT INJECTION
# ════════════════════════════════════════════════════════════════

def get_skills_for_injection(
    skills: List[LoadedSkill],
    max_tokens: int = MAX_INJECTION_TOKENS,
) -> str:
    """
    Build a prompt-injection-ready text block from loaded skills.

    Only includes enabled, non-blocked skills.
    Respects token budget (rough estimate: 1 token ≈ 4 chars).
    """
    active_skills = [
        s for s in skills
        if s.enabled and s.activation != ACTIVATION_BLOCKED and s.instructions.strip()
    ]

    if not active_skills:
        return ""

    parts = ["<active_skills>"]
    budget_chars = max_tokens * 4
    used_chars = len(parts[0]) + len("</active_skills>")

    for skill in active_skills:
        # T1.5 Invariant L: Respect injection_mode precedence
        mode = getattr(skill, 'injection_mode', 'auto') or 'auto'

        header = f"\n<skill id=\"{skill.id}\" name=\"{skill.name}\""
        if skill.activation == ACTIVATION_DEGRADED:
            header += f" activation=\"degraded\" unavailable_tools=\"{','.join(skill.degraded_tools)}\""

        if mode == "catalog":
            # Catalog mode: reference only — minimal tokens
            header += " mode=\"catalog\">"
            body = f"(See .pinpals/skills/{skill.id}/SKILL.md for full instructions)"
            footer = "\n</skill>"
        else:
            # inline or auto: full body injection
            header += ">"
            body = skill.instructions.strip()
            footer = "\n</skill>"

        block_len = len(header) + len(body) + len(footer)
        if used_chars + block_len > budget_chars:
            if mode == "inline":
                # inline mode: truncate but always include
                remaining = budget_chars - used_chars - len(header) - len(footer) - 20
                if remaining > 100:
                    body = body[:remaining] + "... [truncated]"
                    block_len = len(header) + len(body) + len(footer)
                else:
                    break
            elif mode == "auto":
                # auto mode: try truncation, then fall back to catalog reference
                remaining = budget_chars - used_chars - len(header) - len(footer) - 20
                if remaining > 100:
                    body = body[:remaining] + "... [truncated]"
                    block_len = len(header) + len(body) + len(footer)
                else:
                    # Fall back to catalog reference to stay in budget
                    header = f"\n<skill id=\"{skill.id}\" name=\"{skill.name}\" mode=\"catalog\">"
                    body = f"(See .pinpals/skills/{skill.id}/SKILL.md for full instructions)"
                    footer = "\n</skill>"
                    block_len = len(header) + len(body) + len(footer)
                    if used_chars + block_len > budget_chars:
                        break
            else:
                break

        parts.append(header)
        parts.append(body)
        parts.append(footer)
        used_chars += block_len

    parts.append("\n</active_skills>")

    if len(parts) <= 2:
        return ""

    return "\n".join(parts)


# ════════════════════════════════════════════════════════════════
# FEATURE A: CATALOG INJECTION (replaces body injection at scale)
# ════════════════════════════════════════════════════════════════

# Token budget for catalog injection (~30 tokens per catalog entry, ~250 for inline body)
MAX_CATALOG_TOKENS = 3000
# Threshold for always-active full-body injection (chars, ~200 tokens)
ALWAYS_ACTIVE_BODY_LIMIT = 800


def _xml_escape(text: str) -> str:
    """Escape special characters for XML attribute values."""
    return (text
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&apos;"))


def get_skill_catalog_for_injection(
    skills: List[LoadedSkill],
    max_catalog_tokens: int = MAX_CATALOG_TOKENS,
    always_active_body_limit: int = ALWAYS_ACTIVE_BODY_LIMIT,
) -> str:
    """Build a catalog-injection prompt from loaded skills.

    Instead of injecting full skill bodies (~1000 tok/skill, limiting to 2-3 skills),
    this injects a lightweight catalog (~30 tok/skill) plus a directive telling the LLM
    to read_file the full SKILL.md on demand. This removes the 2-3 skill ceiling.

    Hybrid strategy:
    - Skills with always_active=True AND instructions ≤ always_active_body_limit
      get FULL body injection (they need to be active every turn).
    - All other eligible skills get catalog-only entries.

    Skills where model_invocable=False are excluded from the catalog
    (they're user-only, invoked via slash commands in Feature I).

    Args:
        skills: List of LoadedSkill objects.
        max_catalog_tokens: Token budget for the catalog (1 tok ≈ 4 chars).
        always_active_body_limit: Max instruction chars for full-body always-active injection.

    Returns:
        XML string for system prompt injection, or "" if no eligible skills.

    Invariants:
        A-INV-1: Catalog never exceeds max_catalog_tokens. Excess skills dropped with warning.
        A-INV-2: Every catalog path must point to a SKILL.md that exists on disk.
        A-INV-3: <skills_directive> always present when skills exist.
    """
    # Filter to eligible skills
    eligible = [
        s for s in skills
        if s.enabled and s.activation != ACTIVATION_BLOCKED
    ]

    if not eligible:
        return ""

    # Separate always-active (full body) from catalog-only
    always_active_skills: List[LoadedSkill] = []
    catalog_skills: List[LoadedSkill] = []

    for s in eligible:
        # Check model_invocable via metadata if available (Feature E integration)
        model_invocable = getattr(s, '_model_invocable', True)
        if not model_invocable:
            continue

        # H1 Fix: Respect injection_mode precedence (Invariant L)
        mode = getattr(s, 'injection_mode', 'auto') or 'auto'

        if mode == 'inline':
            # Forced full-body injection regardless of always_active or size
            if s.instructions.strip():
                always_active_skills.append(s)
            else:
                catalog_skills.append(s)
        elif mode == 'catalog':
            # Forced catalog-only (reference to SKILL.md)
            catalog_skills.append(s)
        else:
            # auto: existing behavior — always_active + size check
            if (getattr(s, '_always_active', False) and
                    s.instructions.strip() and
                    len(s.instructions.strip()) <= always_active_body_limit):
                always_active_skills.append(s)
            else:
                catalog_skills.append(s)

    if not always_active_skills and not catalog_skills:
        return ""

    budget_chars = max_catalog_tokens * 4
    parts: List[str] = []
    used_chars = 0

    # 1. Skills directive (always present when skills exist — A-INV-3)
    directive = (
        "<skills_directive>\n"
        "You have skills that extend your capabilities. Scan <available_skills> before replying.\n"
        "If a skill matches the user's request:\n"
        "- Skills with a `path` attribute: use read_file to load the SKILL.md, then follow its instructions.\n"
        "- Skills with inline instructions (no path): follow those instructions directly.\n"
        "Only activate one skill per turn unless the user explicitly requests multiple.\n"
        "</skills_directive>"
    )
    parts.append(directive)
    used_chars += len(directive)

    # 2. Always-active skills get full body injection
    if always_active_skills:
        parts.append("<always_active_skills>")
        used_chars += len("<always_active_skills>") + len("</always_active_skills>")

        for s in always_active_skills:
            name_esc = _xml_escape(s.name)
            body = s.instructions.strip()
            block = f'\n<skill id="{_xml_escape(s.id)}" name="{name_esc}">\n{body}\n</skill>'
            if used_chars + len(block) > budget_chars:
                print(f"[Skill Loader] WARN: Always-active skill '{s.id}' dropped -- over budget")
                continue
            parts.append(block)
            used_chars += len(block)

        parts.append("</always_active_skills>")

    # 3. Catalog entries for remaining skills
    if catalog_skills:
        parts.append("<available_skills>")
        used_chars += len("<available_skills>") + len("</available_skills>")
        dropped_count = 0

        for s in catalog_skills:
            name_esc = _xml_escape(s.name)
            desc_esc = _xml_escape(s.description or "")

            # Build path based on origin — A-INV-2
            # Use absolute skill_dir when available (bundled + file-based)
            # to ensure LLM read_file resolves correctly regardless of
            # which project workspace is active.
            if s.skill_dir:
                path = str(Path(s.skill_dir) / "SKILL.md")
            elif s.origin == "file":
                path = f".pinpals/skills/{s.id}/SKILL.md"
            elif s.origin == "bundled":
                path = f"skills/{s.id}/SKILL.md"
            else:
                path = ""  # inline — no file on disk

            if path:
                # Catalog-only entry: LLM reads SKILL.md on demand
                entry = f'\n<skill name="{name_esc}" path="{_xml_escape(path)}"'
                if desc_esc:
                    entry += f' description="{desc_esc}"'
                entry += '/>'
            else:
                # Inline skill: inject full body (no file to read_file)
                body = (s.instructions or '').strip()
                if not body:
                    # Skip inline skills with empty instructions
                    continue
                if len(body) > 3000:
                    body = body[:3000] + "... [truncated]"
                entry = f'\n<skill name="{name_esc}"'
                if desc_esc:
                    entry += f' description="{desc_esc}"'
                entry += f'>\n{body}\n</skill>'

            if used_chars + len(entry) > budget_chars:
                dropped_count += 1
                continue
            parts.append(entry)
            used_chars += len(entry)

        if dropped_count:
            print(f"[Skill Loader] WARN: {dropped_count} catalog skill(s) dropped -- over token budget")

        parts.append("</available_skills>")

    return "\n".join(parts)


# ════════════════════════════════════════════════════════════════
# FEATURE A: SESSION SNAPSHOT CACHE
# ════════════════════════════════════════════════════════════════

@dataclass
class SkillSnapshot:
    """Cached catalog prompt + metadata for a session.

    Invalidated when SkillFileWatcher bumps its version counter.
    Zero-cost per turn when version matches.
    """
    catalog_prompt: str
    version: int
    timestamp: float
    skill_ids: Set[str] = field(default_factory=set)


# Module-level snapshot cache
_snapshot_cache: Optional[SkillSnapshot] = None


def get_or_build_snapshot(
    skills: List[LoadedSkill],
    watcher_version: int = 0,
) -> SkillSnapshot:
    """Get cached snapshot or rebuild if version changed.

    Args:
        skills: Current list of loaded skills.
        watcher_version: Current version from SkillFileWatcher (0 = no watcher).

    Returns:
        SkillSnapshot with pre-rendered catalog prompt.

    Invariant A-INV-7: Stale snapshot never served when version changes.
    """
    global _snapshot_cache

    if _snapshot_cache is not None and _snapshot_cache.version == watcher_version:
        return _snapshot_cache

    catalog = get_skill_catalog_for_injection(skills)
    _snapshot_cache = SkillSnapshot(
        catalog_prompt=catalog,
        version=watcher_version,
        timestamp=time.time(),
        skill_ids={s.id for s in skills if s.enabled},
    )
    return _snapshot_cache


def invalidate_snapshot():
    """Force-invalidate the snapshot cache. For use by external callers."""
    global _snapshot_cache
    _snapshot_cache = None


# ════════════════════════════════════════════════════════════════
# FILE-BASED SKILL WRITING (for skill_write tool)
# ════════════════════════════════════════════════════════════════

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
    """
    Write a skill as a file-based package (.pinpals/skills/<id>/SKILL.md).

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

    # Build YAML frontmatter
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


# ════════════════════════════════════════════════════════════════
# H2 FIX: PER-SKILL CONFIG PERSISTENCE (Invariant L)
# Stores injection_mode overrides in .pinpals/skills/<id>/config.json
# ════════════════════════════════════════════════════════════════

VALID_INJECTION_MODES = frozenset({"auto", "inline", "catalog"})


def read_skill_config(project_root: str, skill_id: str) -> Dict[str, Any]:
    """Read per-skill config overrides from .pinpals/skills/<id>/config.json.

    Returns empty dict if no config file exists (all defaults apply).
    """
    config_path = _skills_dir(project_root) / skill_id / "config.json"
    if not config_path.exists():
        return {}
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to read config for '{skill_id}': {e}")
        return {}


def write_skill_config(project_root: str, skill_id: str, config: Dict[str, Any]) -> bool:
    """Write per-skill config overrides to .pinpals/skills/<id>/config.json.

    Creates the skill directory if it doesn't exist (for inline skills
    that don't have a file-based package yet).

    Returns True on success, False on failure.
    """
    skill_dir = _skills_dir(project_root) / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    config_path = skill_dir / "config.json"
    try:
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2)
        return True
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to write config for '{skill_id}': {e}")
        return False


def set_skill_injection_mode(project_root: str, skill_id: str, mode: str) -> bool:
    """Set the injection_mode for a specific skill.

    Validates mode against VALID_INJECTION_MODES, then persists to config.json.
    Also invalidates the snapshot cache so the change takes effect immediately.

    Args:
        project_root: Workspace root path.
        skill_id: Skill identifier.
        mode: One of 'auto', 'inline', 'catalog'.

    Returns:
        True on success, False on invalid mode or write failure.
    """
    if mode not in VALID_INJECTION_MODES:
        print(f"[Skill Loader] WARN: Invalid injection_mode '{mode}' for '{skill_id}'")
        return False

    config = read_skill_config(project_root, skill_id)
    config["injection_mode"] = mode
    success = write_skill_config(project_root, skill_id, config)

    if success:
        # Invalidate snapshot cache so next prompt build uses updated mode
        invalidate_snapshot()
        print(f"[Skill Loader] Set injection_mode='{mode}' for skill '{skill_id}'")

    return success


def apply_persisted_configs(project_root: str, skills: List[LoadedSkill]) -> None:
    """Apply persisted per-skill config overrides to loaded skills.

    Called after load_skills() to merge config.json overrides into
    LoadedSkill objects. Currently applies injection_mode.

    Mutates skills in place.
    """
    for skill in skills:
        config = read_skill_config(project_root, skill.id)
        if "injection_mode" in config:
            mode = config["injection_mode"]
            if mode in VALID_INJECTION_MODES:
                skill.injection_mode = mode


def delete_skill_file(project_root: str, skill_id: str) -> bool:
    """
    Delete a file-based skill package (.pinpals/skills/<id>/).

    Returns True if deleted, False if not found.
    """
    import shutil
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
