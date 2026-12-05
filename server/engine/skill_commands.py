"""
Feature I: Slash Commands

User types `/github` in chat → skill auto-triggered. Requires
`user_invocable: true` (or not explicitly `false`) in metadata.

Provides command spec generation, name sanitization, collision resolution,
fuzzy matching for autocomplete, and dispatch mode parsing.

Functions are pure — no class state, no singletons.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

SKILL_COMMAND_MAX_LENGTH = 32
SKILL_COMMAND_DESCRIPTION_MAX_LENGTH = 100
SKILL_COMMAND_FALLBACK = "skill"

# Reserved names that cannot be used as skill commands
DEFAULT_RESERVED_NAMES: frozenset = frozenset({
    "help", "clear", "reset", "stop", "undo", "redo",
    "settings", "config", "status", "version", "exit",
    "new", "open", "save", "close", "run", "debug",
})

# Dispatch kinds
DISPATCH_DEFAULT = "default"       # Skill instructions injected as context
DISPATCH_TOOL = "tool"             # Direct tool invocation, bypassing LLM

# Arg modes
ARG_MODE_RAW = "raw"               # Pass user text directly as tool arg
ARG_MODE_PARSED = "parsed"         # Parse key=value pairs


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class SkillCommandSpec:
    """Specification for a slash command backed by a skill."""
    name: str                              # Sanitized command name (max 32 chars)
    skill_id: str                          # ID of the backing skill
    skill_name: str                        # Original skill display name
    description: str                       # Truncated to 100 chars
    emoji: str = ""                        # Skill emoji for autocomplete display
    dispatch_kind: str = DISPATCH_DEFAULT  # "default" or "tool"
    dispatch_tool: str = ""                # Tool name for tool dispatch
    arg_mode: str = ARG_MODE_PARSED        # "raw" or "parsed"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "description": self.description,
            "emoji": self.emoji,
            "dispatch_kind": self.dispatch_kind,
            "dispatch_tool": self.dispatch_tool,
            "arg_mode": self.arg_mode,
        }


# ════════════════════════════════════════════════════════════════
# NAME SANITIZATION
# ════════════════════════════════════════════════════════════════

def sanitize_skill_command_name(raw: str) -> str:
    """Sanitize a skill name into a valid command name.

    Rules:
    - Lowercase
    - Replace non-alphanumeric chars with underscore
    - Collapse consecutive underscores
    - Strip leading/trailing underscores
    - Trim to SKILL_COMMAND_MAX_LENGTH chars
    - If empty after sanitization → SKILL_COMMAND_FALLBACK

    Args:
        raw: Raw skill name or ID.

    Returns:
        Sanitized command name string.
    """
    if not raw:
        return SKILL_COMMAND_FALLBACK

    # Lowercase and replace non-alphanumeric
    name = raw.lower()
    name = re.sub(r'[^a-z0-9]', '_', name)
    # Collapse consecutive underscores
    name = re.sub(r'_+', '_', name)
    # Strip leading/trailing underscores
    name = name.strip('_')
    # Trim to max length
    name = name[:SKILL_COMMAND_MAX_LENGTH]
    # Strip trailing underscore after trim
    name = name.rstrip('_')

    return name if name else SKILL_COMMAND_FALLBACK


def resolve_unique_command_name(base: str, used: Set[str]) -> str:
    """Resolve naming collision by appending _2, _3... suffix.

    Args:
        base: Desired command name.
        used: Set of already-used command names.

    Returns:
        Unique command name.
    """
    if base not in used:
        return base

    suffix = 2
    while True:
        candidate = f"{base}_{suffix}"
        if len(candidate) > SKILL_COMMAND_MAX_LENGTH:
            # Trim base to make room for suffix
            trim = SKILL_COMMAND_MAX_LENGTH - len(f"_{suffix}")
            candidate = f"{base[:trim]}_{suffix}"
        if candidate not in used:
            return candidate
        suffix += 1


# ════════════════════════════════════════════════════════════════
# DESCRIPTION TRUNCATION
# ════════════════════════════════════════════════════════════════

def truncate_description(desc: str, max_len: int = SKILL_COMMAND_DESCRIPTION_MAX_LENGTH) -> str:
    """Truncate description to max_len chars with ellipsis if needed."""
    if not desc:
        return ""
    desc = desc.strip()
    if len(desc) <= max_len:
        return desc
    return desc[:max_len - 1] + "\u2026"


# ════════════════════════════════════════════════════════════════
# DISPATCH MODE PARSING
# ════════════════════════════════════════════════════════════════

def parse_dispatch_mode(metadata: Any) -> Tuple[str, str, str]:
    """Parse dispatch mode from skill metadata.

    Looks for command-dispatch, command-tool, command-arg-mode fields
    in the raw frontmatter or metadata object.

    Args:
        metadata: SkillMetadata object or dict with raw_frontmatter.

    Returns:
        Tuple of (dispatch_kind, dispatch_tool, arg_mode).
    """
    fm = {}
    if isinstance(metadata, dict):
        fm = metadata
    elif hasattr(metadata, 'raw_frontmatter'):
        fm = getattr(metadata, 'raw_frontmatter', {}) or {}

    dispatch_kind = str(fm.get("command-dispatch", DISPATCH_DEFAULT)).lower()
    if dispatch_kind not in (DISPATCH_DEFAULT, DISPATCH_TOOL):
        dispatch_kind = DISPATCH_DEFAULT

    dispatch_tool = str(fm.get("command-tool", "")) if dispatch_kind == DISPATCH_TOOL else ""
    arg_mode = str(fm.get("command-arg-mode", ARG_MODE_PARSED)).lower()
    if arg_mode not in (ARG_MODE_RAW, ARG_MODE_PARSED):
        arg_mode = ARG_MODE_PARSED

    return dispatch_kind, dispatch_tool, arg_mode


# ════════════════════════════════════════════════════════════════
# COMMAND SPEC GENERATION
# ════════════════════════════════════════════════════════════════

def build_skill_command_specs(
    skills: List[Any],
    reserved_names: Optional[Set[str]] = None,
) -> List[SkillCommandSpec]:
    """Generate command specs for all user-invocable skills.

    Filters out skills where user_invocable=False.
    Resolves name collisions with _2, _3 suffixes.
    Excludes reserved command names.

    Args:
        skills: List of LoadedSkill objects (with optional _user_invocable attr).
        reserved_names: Set of reserved names. Defaults to DEFAULT_RESERVED_NAMES.

    Returns:
        List of SkillCommandSpec objects.
    """
    if reserved_names is None:
        reserved_names = DEFAULT_RESERVED_NAMES

    used_names: Set[str] = set(reserved_names)
    specs: List[SkillCommandSpec] = []

    for skill in skills:
        # Check user_invocable (Feature E integration)
        user_invocable = getattr(skill, '_user_invocable', True)
        if not user_invocable:
            continue

        # Must be enabled
        enabled = getattr(skill, 'enabled', True)
        if not enabled:
            continue

        skill_id = getattr(skill, 'id', '')
        skill_name = getattr(skill, 'name', '') or skill_id
        description = getattr(skill, 'description', '') or ''
        emoji = getattr(skill, '_emoji', '')

        # Sanitize command name
        base_name = sanitize_skill_command_name(skill_name)

        # Skip if base name is reserved (before collision resolution)
        if base_name in reserved_names:
            base_name = sanitize_skill_command_name(skill_id)
            if base_name in reserved_names:
                continue

        # Resolve collisions
        cmd_name = resolve_unique_command_name(base_name, used_names)
        used_names.add(cmd_name)

        # Parse dispatch mode
        metadata = getattr(skill, '_metadata', None)
        dispatch_kind, dispatch_tool, arg_mode = parse_dispatch_mode(metadata)

        specs.append(SkillCommandSpec(
            name=cmd_name,
            skill_id=skill_id,
            skill_name=skill_name,
            description=truncate_description(description),
            emoji=emoji,
            dispatch_kind=dispatch_kind,
            dispatch_tool=dispatch_tool,
            arg_mode=arg_mode,
        ))

    return specs


# ════════════════════════════════════════════════════════════════
# AUTOCOMPLETE / FUZZY MATCH
# ════════════════════════════════════════════════════════════════

def autocomplete_commands(
    query: str,
    specs: List[SkillCommandSpec],
    max_results: int = 10,
) -> List[SkillCommandSpec]:
    """Fuzzy match slash command query against available specs.

    Matches on command name and description. Results sorted by relevance.

    Args:
        query: User's partial input (without leading /).
        specs: Available command specs.
        max_results: Maximum results to return.

    Returns:
        List of matching SkillCommandSpec objects, sorted by relevance.
    """
    if not query:
        return specs[:max_results]

    query_lower = query.lower().strip()
    scored: List[Tuple[float, SkillCommandSpec]] = []

    for spec in specs:
        score = 0.0

        # Exact prefix match on name (highest priority)
        if spec.name.startswith(query_lower):
            score += 2.0
        # Substring match on name
        elif query_lower in spec.name:
            score += 1.5
        # Substring match on skill_name
        elif query_lower in spec.skill_name.lower():
            score += 1.0
        # Substring match on description
        elif query_lower in spec.description.lower():
            score += 0.5
        else:
            # Character-level fuzzy: check if all query chars appear in order
            idx = 0
            for char in query_lower:
                found = spec.name.find(char, idx)
                if found >= 0:
                    idx = found + 1
                else:
                    break
            else:
                score += 0.3

        if score > 0:
            scored.append((score, spec))

    scored.sort(key=lambda x: (-x[0], x[1].name))
    return [spec for _, spec in scored[:max_results]]
