"""
Feature E: Extended Metadata Support

Auto-detects and normalizes skill metadata from two formats:
1. HyperRelay native (flat YAML frontmatter)
2. Community format (nested metadata.pinpals or metadata.openclaw structure)

Produces a unified SkillMetadata dataclass regardless of input format.
Handles template variable expansion ({baseDir}), dual invocation toggles,
scripts/ directory detection, and install spec parsing.

All functions are pure — no class state, no singletons.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.skill_eligibility import (
    EligibilityRequirements,
    InstallOption,
)


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class SkillMetadata:
    """Unified skill metadata — normalized from either flat or nested format.

    This is the canonical representation used by all downstream consumers
    (loader, catalog injection, slash commands, eligibility, UI).
    """
    name: str = ""
    description: str = ""
    version: str = "1.0"
    author: str = ""
    source: str = "user"
    enabled: bool = True
    emoji: str = ""
    homepage: str = ""
    tags: List[str] = field(default_factory=list)
    requirements: EligibilityRequirements = field(default_factory=EligibilityRequirements)
    install_specs: List[InstallOption] = field(default_factory=list)
    required_tools: List[str] = field(default_factory=list)
    permissions: Dict[str, str] = field(default_factory=dict)
    always_active: bool = False
    user_invocable: bool = True
    model_invocable: bool = True
    has_scripts: bool = False
    script_files: List[str] = field(default_factory=list)
    skill_key: str = ""  # Alias/override for skill ID (micro-gap 17)
    raw_frontmatter: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "author": self.author,
            "source": self.source,
            "enabled": self.enabled,
            "emoji": self.emoji,
            "homepage": self.homepage,
            "tags": self.tags,
            "required_tools": self.required_tools,
            "permissions": self.permissions,
            "always_active": self.always_active,
            "user_invocable": self.user_invocable,
            "model_invocable": self.model_invocable,
            "has_scripts": self.has_scripts,
            "script_files": self.script_files,
            "skill_key": self.skill_key,
            "install_specs": [s.to_dict() for s in self.install_specs],
        }


# ════════════════════════════════════════════════════════════════
# FORMAT DETECTION + MAIN PARSER
# ════════════════════════════════════════════════════════════════

def parse_skill_metadata(
    frontmatter: Dict[str, Any],
    skill_dir: Optional[Path] = None,
) -> SkillMetadata:
    """Auto-detect metadata format and normalize to SkillMetadata.

    Args:
        frontmatter: Parsed YAML frontmatter dict from SKILL.md.
        skill_dir: Path to the skill directory (for scripts/ detection).

    Returns:
        Normalized SkillMetadata. Unknown keys are silently ignored (E-INV-2).

    Invariants:
        - E-INV-1: Both formats produce equivalent SkillMetadata for equivalent configs.
        - E-INV-2: Unknown keys silently ignored (forward compat).
        - E-INV-3: Existing flat-format skills continue to parse identically.
        - E-INV-6: user_invocable and model_invocable default to true.
    """
    if not frontmatter or not isinstance(frontmatter, dict):
        meta = SkillMetadata()
        if skill_dir:
            _detect_scripts(meta, skill_dir)
        return meta

    # Detect format: nested if metadata.pinpals or community (metadata.openclaw) exists
    metadata_block = frontmatter.get("metadata")
    if isinstance(metadata_block, dict) and "pinpals" in metadata_block:
        meta = _parse_extended_format(frontmatter)
    elif isinstance(metadata_block, dict) and "openclaw" in metadata_block:
        meta = _parse_openclaw_format(frontmatter)
    else:
        meta = _parse_flat_format(frontmatter)

    # Store raw frontmatter for debugging / future use
    meta.raw_frontmatter = frontmatter

    # Detect scripts/ directory if skill_dir provided
    if skill_dir:
        _detect_scripts(meta, skill_dir)

    return meta


# ════════════════════════════════════════════════════════════════
# FLAT FORMAT PARSER (HyperRelay native)
# ════════════════════════════════════════════════════════════════

def _parse_flat_format(fm: Dict[str, Any]) -> SkillMetadata:
    """Parse HyperRelay native flat YAML frontmatter.

    Example:
        ---
        name: Weather
        description: Get weather forecasts
        required_tools: [read_file]
        permissions:
          network: read
        ---
    """
    meta = SkillMetadata()

    meta.name = _str(fm.get("name", ""))
    meta.description = _str(fm.get("description", ""))
    meta.version = _str(fm.get("version", "1.0"))
    meta.author = _str(fm.get("author", ""))
    meta.source = _str(fm.get("source", "user"))
    meta.enabled = _bool(fm.get("enabled", True))
    meta.emoji = _str(fm.get("emoji", ""))
    meta.homepage = _str(fm.get("homepage", fm.get("url", "")))

    # Tags
    tags = fm.get("tags", [])
    meta.tags = _ensure_list(tags)

    # Required tools
    tools = fm.get("required_tools", [])
    meta.required_tools = _ensure_list(tools)

    # Permissions
    perms = fm.get("permissions")
    if isinstance(perms, dict):
        meta.permissions = {str(k): str(v) for k, v in perms.items()}

    # Always active
    meta.always_active = _bool(fm.get("always", False))

    # Invocation toggles (default true per E-INV-6)
    meta.user_invocable = _bool(fm.get("user_invocable", True))
    meta.model_invocable = _bool(fm.get("model_invocable", True))

    # Skill key alias (micro-gap 17)
    meta.skill_key = _str(fm.get("skill_key", ""))

    # Eligibility requirements (if present in flat format)
    meta.requirements = EligibilityRequirements.from_metadata(fm)

    # Install specs (if present in flat format)
    install_raw = fm.get("install", [])
    if isinstance(install_raw, list):
        meta.install_specs = [
            InstallOption.from_dict(spec)
            for spec in install_raw
            if isinstance(spec, dict)
        ]

    return meta


# ════════════════════════════════════════════════════════════════
# EXTENDED FORMAT PARSER (community-compatible nested)
# ════════════════════════════════════════════════════════════════

def _parse_extended_format(fm: Dict[str, Any]) -> SkillMetadata:
    """Parse community-compatible nested metadata.pinpals format.

    Example:
        ---
        name: GitHub
        metadata:
          pinpals:
            emoji: "🐙"
            always: false
            requires:
              bins: ["gh"]
              env: ["GITHUB_TOKEN"]
            install:
              - kind: brew
                formula: gh
        ---
    """
    meta = SkillMetadata()

    # Top-level fields (shared between formats)
    meta.name = _str(fm.get("name", ""))
    meta.description = _str(fm.get("description", ""))
    meta.version = _str(fm.get("version", "1.0"))
    meta.author = _str(fm.get("author", ""))
    meta.source = _str(fm.get("source", "user"))
    meta.enabled = _bool(fm.get("enabled", True))

    # Tags from top level
    tags = fm.get("tags", [])
    meta.tags = _ensure_list(tags)

    # Required tools from top level
    tools = fm.get("required_tools", [])
    meta.required_tools = _ensure_list(tools)

    # Permissions from top level
    perms = fm.get("permissions")
    if isinstance(perms, dict):
        meta.permissions = {str(k): str(v) for k, v in perms.items()}

    # Nested pinpals block
    pinpals = (fm.get("metadata") or {}).get("pinpals", {})
    if not isinstance(pinpals, dict):
        pinpals = {}

    # Pinpals-specific fields
    meta.emoji = _str(pinpals.get("emoji", fm.get("emoji", "")))
    meta.homepage = _str(pinpals.get("homepage", fm.get("homepage", fm.get("url", ""))))
    meta.always_active = _bool(pinpals.get("always", fm.get("always", False)))

    # Invocation toggles from pinpals block
    meta.user_invocable = _bool(pinpals.get("user_invocable", fm.get("user_invocable", True)))
    meta.model_invocable = _bool(pinpals.get("model_invocable", fm.get("model_invocable", True)))

    # Skill key alias
    meta.skill_key = _str(pinpals.get("skill_key", fm.get("skill_key", "")))

    # Eligibility requirements from the full frontmatter (from_metadata handles nesting)
    meta.requirements = EligibilityRequirements.from_metadata(fm)

    # Install specs from pinpals block
    install_raw = pinpals.get("install", fm.get("install", []))
    if isinstance(install_raw, list):
        meta.install_specs = [
            InstallOption.from_dict(spec)
            for spec in install_raw
            if isinstance(spec, dict)
        ]

    return meta


# ════════════════════════════════════════════════════════════════
# FEATURE Q: COMMUNITY SKILL FORMAT PARSER
# ════════════════════════════════════════════════════════════════

def _parse_openclaw_format(fm: Dict[str, Any]) -> SkillMetadata:
    """Parse community metadata.openclaw format.

    Community skills use JSON-in-YAML for the metadata block:
        ---
        name: obsidian
        description: Work with Obsidian vaults
        homepage: https://help.obsidian.md
        metadata:
          {
            "openclaw":
              {
                "emoji": "💎",
                "requires": { "bins": ["obsidian-cli"] },
                "primaryEnv": "SOME_TOKEN",
                "install": [{ "kind": "brew", "formula": "..." }]
              },
          }
        ---

    Feature Q: Enables drop-in loading of ~40 community skills.
    """
    meta = SkillMetadata()

    # Top-level fields (shared between all formats)
    meta.name = _str(fm.get("name", ""))
    meta.description = _str(fm.get("description", ""))
    meta.version = _str(fm.get("version", "1.0"))
    meta.author = _str(fm.get("author", ""))
    meta.source = _str(fm.get("source", "community"))
    meta.enabled = _bool(fm.get("enabled", True))
    meta.homepage = _str(fm.get("homepage", fm.get("url", "")))

    # Tags from top level, with community format provenance
    tags = fm.get("tags", [])
    meta.tags = _ensure_list(tags)
    if "openclaw" not in meta.tags:
        meta.tags.append("openclaw")

    # Community format block
    openclaw = (fm.get("metadata") or {}).get("openclaw", {})
    if not isinstance(openclaw, dict):
        openclaw = {}

    # Emoji from community format block
    meta.emoji = _str(openclaw.get("emoji", fm.get("emoji", "")))

    # Invocation toggles (default true)
    meta.always_active = _bool(openclaw.get("always", fm.get("always", False)))
    meta.user_invocable = _bool(openclaw.get("user_invocable", fm.get("user_invocable", True)))
    meta.model_invocable = _bool(openclaw.get("model_invocable", fm.get("model_invocable", True)))

    # Skill key alias
    meta.skill_key = _str(openclaw.get("skill_key", fm.get("skill_key", "")))

    # Auto-mapping: bins/anyBins → run_terminal required_tool + shell execute permission
    requires = openclaw.get("requires", {})
    if not isinstance(requires, dict):
        requires = {}
    bins = requires.get("bins", [])
    any_bins = requires.get("anyBins", requires.get("any_bins", []))
    if bins or any_bins:
        meta.required_tools = ["run_terminal"]
        meta.permissions = {"shell": "execute"}

    # Eligibility requirements (from_metadata handles community format nesting)
    meta.requirements = EligibilityRequirements.from_metadata(fm)

    # Install specs from community format block
    install_raw = openclaw.get("install", fm.get("install", []))
    if isinstance(install_raw, list):
        meta.install_specs = [
            InstallOption.from_dict(spec)
            for spec in install_raw
            if isinstance(spec, dict)
        ]

    return meta


# ════════════════════════════════════════════════════════════════
# TEMPLATE VARIABLE EXPANSION
# ════════════════════════════════════════════════════════════════

def expand_skill_templates(body: str, skill_dir: Optional[Path] = None) -> str:
    """Replace template variables in skill instruction body.

    Supported variables:
        {baseDir} — absolute path to the skill's directory

    Invariant E-INV-5: Never fails. Missing variable → left as literal string.
    If skill_dir is None, {baseDir} is left unexpanded.

    Args:
        body: The raw instruction body text from SKILL.md.
        skill_dir: Path to the skill directory.

    Returns:
        Body with template variables expanded.
    """
    if not body:
        return body

    if skill_dir is not None:
        try:
            resolved = str(skill_dir.resolve())
            body = body.replace("{baseDir}", resolved)
        except Exception:
            pass  # E-INV-5: Never fails

    return body


# ════════════════════════════════════════════════════════════════
# SCRIPTS DIRECTORY DETECTION
# ════════════════════════════════════════════════════════════════

_BUNDLED_SUBDIRS = frozenset({"scripts", "references", "assets"})


def _detect_scripts(meta: SkillMetadata, skill_dir: Path) -> None:
    """Detect scripts/, references/, assets/ subdirectories in a skill package.

    Modifies meta in-place. Sets has_scripts and script_files.
    """
    if not skill_dir or not skill_dir.is_dir():
        return

    scripts_dir = skill_dir / "scripts"
    if scripts_dir.is_dir():
        meta.has_scripts = True
        try:
            meta.script_files = sorted([
                f.name for f in scripts_dir.iterdir()
                if f.is_file() and not f.name.startswith(".")
            ])
        except Exception:
            meta.script_files = []


# ════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ════════════════════════════════════════════════════════════════

def _str(value: Any) -> str:
    """Safely convert to string."""
    if value is None:
        return ""
    return str(value)


def _bool(value: Any) -> bool:
    """Safely convert to bool. Handles YAML string booleans."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in ("true", "yes", "on", "1")
    return bool(value)


def _ensure_list(value: Any) -> List[str]:
    """Ensure value is a list of strings."""
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if value is None:
        return []
    return [str(value)]
