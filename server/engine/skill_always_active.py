"""
Feature G: Always-Active Skills

Skills with `always: true` AND instructions ≤ 800 chars are injected as
full body directly into the prompt, outside the catalog. They bypass
eligibility checks entirely.

This module provides filtering and validation utilities for always-active
skill management. The actual injection is handled by
`get_skill_catalog_for_injection()` in skill_loader.py (Feature A).

Invariants:
- G-INV-1: Always-active skills with instructions > 800 chars fall back to catalog entry.
- G-INV-2: Total always-active injection capped at 1000 tokens (~4000 chars).
- G-INV-3: `always: true` bypasses ALL eligibility checks (bins, env, OS).
"""

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

ALWAYS_ACTIVE_BODY_LIMIT = 800       # Max chars for full-body injection
ALWAYS_ACTIVE_TOKEN_CAP = 1000       # Total token cap (~4000 chars)
ALWAYS_ACTIVE_CHAR_CAP = ALWAYS_ACTIVE_TOKEN_CAP * 4


# ════════════════════════════════════════════════════════════════
# FILTERING
# ════════════════════════════════════════════════════════════════

def classify_always_active(
    skills: List[Any],
    body_limit: int = ALWAYS_ACTIVE_BODY_LIMIT,
) -> Tuple[List[Any], List[Any]]:
    """Classify skills into always-active (full body) and catalog-only.

    Always-active criteria:
    1. Skill has _always_active=True (from metadata `always: true`)
    2. Instructions are non-empty
    3. Instructions length ≤ body_limit chars

    Skills exceeding body_limit fall back to catalog (G-INV-1).

    Args:
        skills: List of LoadedSkill objects.
        body_limit: Max instruction chars for always-active qualification.

    Returns:
        Tuple of (always_active_skills, catalog_skills).
    """
    always_active: List[Any] = []
    catalog: List[Any] = []

    for s in skills:
        is_always = getattr(s, '_always_active', False)
        instructions = getattr(s, 'instructions', '') or ''

        if is_always and instructions.strip() and len(instructions.strip()) <= body_limit:
            always_active.append(s)
        else:
            catalog.append(s)

    return always_active, catalog


def cap_always_active_injection(
    skills: List[Any],
    char_cap: int = ALWAYS_ACTIVE_CHAR_CAP,
) -> Tuple[List[Any], List[Any]]:
    """Apply total character cap to always-active skills.

    If the combined instructions exceed char_cap, excess skills
    are moved to the catalog list (G-INV-2).

    Args:
        skills: Pre-classified always-active skills.
        char_cap: Maximum total chars for all always-active instructions.

    Returns:
        Tuple of (accepted_skills, overflow_skills).
    """
    accepted: List[Any] = []
    overflow: List[Any] = []
    used_chars = 0

    for s in skills:
        instructions = (getattr(s, 'instructions', '') or '').strip()
        if used_chars + len(instructions) <= char_cap:
            accepted.append(s)
            used_chars += len(instructions)
        else:
            overflow.append(s)

    return accepted, overflow


def should_bypass_eligibility(skill: Any) -> bool:
    """Check if a skill should bypass all eligibility checks.

    G-INV-3: `always: true` bypasses ALL eligibility checks.

    Args:
        skill: A LoadedSkill or similar object.

    Returns:
        True if the skill has always_active=True.
    """
    return bool(getattr(skill, '_always_active', False))
