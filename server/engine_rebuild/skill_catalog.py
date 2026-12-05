"""
Rebuild Engine -- Skill Catalog, Prompt Injection, Policy, and Snapshot Cache

Pure helpers and data classes for the moved skill loader:
- SkillPermissions, LoadedSkill, SkillSnapshot
- Tool policy validation (validate_tool_policy)
- Legacy body injection (get_skills_for_injection)
- Lazy catalog injection (get_skill_catalog_for_injection)
- Session snapshot cache (get_or_build_snapshot, invalidate_snapshot)
- Per-skill persisted injection_mode overrides (config.json)

Moved from server/engine/skill_loader.py (engineimports-a1); three named
changes in load_inline_skills (in skill_loader.py), none in this module.
Catalog and injection bytes are kept identical; behaviour changes wait for part d.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


# ================================================================
# CONSTANTS
# ================================================================

SKILLS_DIR_NAME = "skills"
MAX_INJECTION_TOKENS = 3000  # Token budget for skill injection into prompt

# Tool activation states
ACTIVATION_FULL = "full"
ACTIVATION_DEGRADED = "degraded"
ACTIVATION_BLOCKED = "blocked"

# Valid permission levels and domains
VALID_PERMISSION_LEVELS = frozenset({"none", "read", "write", "execute"})
VALID_PERMISSION_DOMAINS = frozenset({"filesystem", "shell", "network"})

# Token budget for catalog injection (~30 tokens per catalog entry, ~250 for inline body)
MAX_CATALOG_TOKENS = 3000
# Threshold for always-active full-body injection (chars, ~200 tokens)
ALWAYS_ACTIVE_BODY_LIMIT = 800

VALID_INJECTION_MODES = frozenset({"auto", "inline", "catalog"})


# ================================================================
# DATA CLASSES
# ================================================================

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


# ================================================================
# TOOL POLICY VALIDATION
# ================================================================

def validate_tool_policy(
    skill: LoadedSkill,
    session_tool_policy: Optional[Dict[str, Any]] = None,
) -> LoadedSkill:
    """Validate a skill's required_tools against the session's tool policy.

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


# ================================================================
# PROMPT INJECTION
# ================================================================

def get_skills_for_injection(
    skills: List[LoadedSkill],
    max_tokens: int = MAX_INJECTION_TOKENS,
) -> str:
    """Build a prompt-injection-ready text block from loaded skills.

    Only includes enabled, non-blocked skills.
    Respects token budget (rough estimate: 1 token ~ 4 chars).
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
        mode = getattr(skill, "injection_mode", "auto") or "auto"

        header = f"\n<skill id=\"{skill.id}\" name=\"{skill.name}\""
        if skill.activation == ACTIVATION_DEGRADED:
            header += f" activation=\"degraded\" unavailable_tools=\"{','.join(skill.degraded_tools)}\""

        if mode == "catalog":
            # Catalog mode: reference only -- minimal tokens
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


# ================================================================
# FEATURE A: CATALOG INJECTION (replaces body injection at scale)
# ================================================================

def _xml_escape(text: str) -> str:
    """Escape special characters for XML attribute values."""
    return (
        text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def get_skill_catalog_for_injection(
    skills: List[LoadedSkill],
    max_catalog_tokens: int = MAX_CATALOG_TOKENS,
    always_active_body_limit: int = ALWAYS_ACTIVE_BODY_LIMIT,
) -> str:
    """Build a catalog-injection prompt from loaded skills.

    Injects a lightweight catalog (~30 tok/skill) plus a directive telling the LLM
    to load the full SKILL.md on demand.

    Hybrid strategy:
    - Skills with always_active=True AND instructions <= always_active_body_limit
      get FULL body injection (they need to be active every turn).
    - All other eligible skills get catalog-only entries.

    Skills where model_invocable=False are excluded from the catalog.
    """
    eligible = [
        s for s in skills
        if s.enabled and s.activation != ACTIVATION_BLOCKED
    ]

    if not eligible:
        return ""

    always_active_skills: List[LoadedSkill] = []
    catalog_skills: List[LoadedSkill] = []

    for s in eligible:
        model_invocable = getattr(s, "_model_invocable", True)
        if not model_invocable:
            continue

        # H1 Fix: Respect injection_mode precedence (Invariant L)
        mode = getattr(s, "injection_mode", "auto") or "auto"

        if mode == "inline":
            if s.instructions.strip():
                always_active_skills.append(s)
            else:
                catalog_skills.append(s)
        elif mode == "catalog":
            catalog_skills.append(s)
        else:
            if (
                getattr(s, "_always_active", False)
                and s.instructions.strip()
                and len(s.instructions.strip()) <= always_active_body_limit
            ):
                always_active_skills.append(s)
            else:
                catalog_skills.append(s)

    if not always_active_skills and not catalog_skills:
        return ""

    budget_chars = max_catalog_tokens * 4
    parts: List[str] = []
    used_chars = 0

    # 1. Skills directive (always present when skills exist -- A-INV-3)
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

            # Build path based on origin -- A-INV-2
            if s.skill_dir:
                path = str(Path(s.skill_dir) / "SKILL.md")
            elif s.origin == "file":
                path = f".pinpals/skills/{s.id}/SKILL.md"
            elif s.origin == "bundled":
                path = f"skills/{s.id}/SKILL.md"
            else:
                path = ""  # inline -- no file on disk

            if path:
                entry = f'\n<skill name="{name_esc}" path="{_xml_escape(path)}"'
                if desc_esc:
                    entry += f' description="{desc_esc}"'
                entry += "/>"
            else:
                body = (s.instructions or "").strip()
                if not body:
                    continue
                if len(body) > 3000:
                    body = body[:3000] + "... [truncated]"
                entry = f'\n<skill name="{name_esc}"'
                if desc_esc:
                    entry += f' description="{desc_esc}"'
                entry += f">\n{body}\n</skill>"

            if used_chars + len(entry) > budget_chars:
                dropped_count += 1
                continue
            parts.append(entry)
            used_chars += len(entry)

        if dropped_count:
            print(f"[Skill Loader] WARN: {dropped_count} catalog skill(s) dropped -- over token budget")

        parts.append("</available_skills>")

    return "\n".join(parts)


# ================================================================
# FEATURE A: SESSION SNAPSHOT CACHE
# ================================================================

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


# ================================================================
# H2 FIX: PER-SKILL CONFIG PERSISTENCE (Invariant L)
# Stores injection_mode overrides in .pinpals/skills/<id>/config.json
# ================================================================

def _pinpals_dir(project_root: str) -> Path:
    """Return the workspace .pinpals/ directory under the RESOLVED root.

    The one shared root helper for skill_loader and skill_catalog: a relative,
    case-folded or short-name spelling of a root gives the same on-disk path, so
    every skill_dir and catalog path= is absolute and canonical.
    """
    return Path(project_root).resolve() / ".pinpals"


def _config_skills_dir(project_root: str) -> Path:
    return _pinpals_dir(project_root) / SKILLS_DIR_NAME


def read_skill_config(project_root: str, skill_id: str) -> Dict[str, Any]:
    """Read per-skill config overrides from .pinpals/skills/<id>/config.json.

    Returns empty dict if no config file exists (all defaults apply).
    """
    config_path = _config_skills_dir(project_root) / skill_id / "config.json"
    if not config_path.exists():
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to read config for '{skill_id}': {e}")
        return {}


def write_skill_config(project_root: str, skill_id: str, config: Dict[str, Any]) -> bool:
    """Write per-skill config overrides to .pinpals/skills/<id>/config.json.

    Creates the skill directory if it does not exist (for inline skills
    that do not have a file-based package yet).

    Returns True on success, False on failure.
    """
    skill_dir = _config_skills_dir(project_root) / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    config_path = skill_dir / "config.json"
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        return True
    except Exception as e:
        print(f"[Skill Loader] WARN: Failed to write config for '{skill_id}': {e}")
        return False


def set_skill_injection_mode(project_root: str, skill_id: str, mode: str) -> bool:
    """Set the injection_mode for a specific skill.

    Validates mode against VALID_INJECTION_MODES, then persists to config.json.
    Also invalidates the snapshot cache so the change takes effect immediately.
    """
    if mode not in VALID_INJECTION_MODES:
        print(f"[Skill Loader] WARN: Invalid injection_mode '{mode}' for '{skill_id}'")
        return False

    config = read_skill_config(project_root, skill_id)
    config["injection_mode"] = mode
    success = write_skill_config(project_root, skill_id, config)

    if success:
        invalidate_snapshot()
        print(f"[Skill Loader] Set injection_mode='{mode}' for skill '{skill_id}'")

    return success


def apply_persisted_configs(project_root: str, skills: List[LoadedSkill]) -> None:
    """Apply persisted per-skill config overrides to loaded skills.

    Mutates skills in place.
    """
    for skill in skills:
        config = read_skill_config(project_root, skill.id)
        if "injection_mode" in config:
            mode = config["injection_mode"]
            if mode in VALID_INJECTION_MODES:
                skill.injection_mode = mode
