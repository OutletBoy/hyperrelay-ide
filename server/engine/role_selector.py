"""
Phase 15 — Dynamic Role Selection

Pure-function module that selects the optimal role per-request based on
context signals (verify intent, edit intent, default). All logic is
deterministic — given identical inputs, the output is always the same.

Zero I/O, zero network, zero side effects.

Usage:
    from server.engine.role_selector import (
        RoleSelectionPolicy, RoleSelectionDecision,
        select_role, resolve_role_selection_mode,
    )

    mode = resolve_role_selection_mode(agent_params)
    if mode is not None:
        policy = RoleSelectionPolicy(mode=mode)
        decision = select_role(
            policy=policy,
            user_message="Run tests and check for edge cases",
            force_tool_use=False,
            active_file=None,
            available_role_ids=frozenset({"default", "architect", "qa_engineer"}),
        )
        print(decision.role_id, decision.reason)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Literal, Optional, Tuple


# ════════════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════════════

RoleId = str

RoleSelectionMode = Literal["manual", "auto"]

_VALID_MODES: frozenset = frozenset({"manual", "auto"})

# Keyword triggers for verify-intent detection.
# Each keyword includes a trailing space or is a multi-word phrase to reduce
# false positives (same design decision as Phase 14 thinking keywords).
_VERIFY_KEYWORDS: Tuple[str, ...] = (
    "test ",
    "tests ",
    "verify ",
    "verification ",
    "edge case",
    "regression ",
    "coverage ",
    "lint ",
    "flake ",
    "assert ",
    "unit test",
    "integration test",
    "smoke test",
    "check for bug",
)


# ════════════════════════════════════════════════════════════════════════════
# Core Types
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class RoleSelectionPolicy:
    """Configuration for role selection behavior.

    Attributes:
        mode: "manual" (use configured role_id) or "auto" (dynamic selection).
        edit_role_id: Role to apply for edit-intent requests.
        verify_role_id: Role to apply for verify-intent requests.
        default_role_id: Fallback role when no intent is detected.
        verify_keywords: Keywords that trigger verify-intent detection.
    """
    mode: RoleSelectionMode = "manual"
    edit_role_id: RoleId = "architect"
    verify_role_id: RoleId = "qa_engineer"
    default_role_id: RoleId = "default"
    verify_keywords: Tuple[str, ...] = _VERIFY_KEYWORDS


@dataclass(frozen=True)
class RoleSelectionDecision:
    """Immutable result of a role selection computation.

    Attributes:
        role_id: The selected role ID.
        reason: Human-readable explanation of why this role was selected.
    """
    role_id: RoleId
    reason: str


# ════════════════════════════════════════════════════════════════════════════
# Public Functions
# ════════════════════════════════════════════════════════════════════════════

def auto_detect_role_id(
    intent: Literal["verify", "edit"],
    roles_metadata: Tuple[Dict, ...],
    fallback: str,
) -> str:
    """
    Scan available role metadata to find the best role ID for an intent.

    Uses keyword matching on role names and descriptions. This allows
    Phase 15 auto-selection to work with any custom role setup — users
    don't need roles named exactly 'qa_engineer' or 'architect'.

    Args:
        intent: "verify" (QA/testing) or "edit" (architecture/coding).
        roles_metadata: Tuple of role dicts with 'id', 'name', 'description'.
        fallback: Role ID to return if no match is found.

    Returns:
        Best matching role ID, or fallback if no match.
    """
    if intent == "verify":
        # Priority-ordered keywords for QA/testing roles
        keywords = ("qa", "red team", "test", "security", "bug", "detective", "debug")
    elif intent == "edit":
        keywords = ("architect", "engineer", "design", "structure", "developer", "code")
    else:
        return fallback

    # Scan roles in keyword priority order (first keyword match wins)
    for kw in keywords:
        for role in roles_metadata:
            role_id = role.get("id", "")
            name = (role.get("name") or "").lower()
            desc = (role.get("description") or "").lower()
            # Match against id, name, or description
            if kw in role_id.lower() or kw in name or kw in desc:
                # Skip default and raw_mode — they're not specialized roles
                if role_id in ("default", "raw_mode", "none"):
                    continue
                return role_id

    return fallback


def resolve_role_selection_mode(agent_params: Dict) -> Optional[str]:
    """
    Extract and validate role_selection_mode from agent parameters.

    Returns:
        "manual" or "auto" if valid, None if missing/invalid (legacy passthrough).
    """
    raw = agent_params.get("role_selection_mode")
    if raw is None or not isinstance(raw, str):
        return None
    normalized = raw.strip().lower()
    return normalized if normalized in _VALID_MODES else None


def select_role(
    *,
    policy: RoleSelectionPolicy,
    user_message: str,
    force_tool_use: bool,
    active_file: Optional[str],
    available_role_ids: FrozenSet[str],
    configured_role_id: Optional[str] = None,
) -> RoleSelectionDecision:
    """
    Deterministic role selection based on request context.

    Priority order (Invariant G):
      1. verify_keywords match in user_message → verify_role_id
      2. force_tool_use OR active_file present → edit_role_id
      3. Otherwise → default_role_id

    If the selected role_id is not in available_role_ids, falls back
    to default_role_id with reason "fallback_unknown_role".

    Args:
        policy: Role selection configuration.
        user_message: The user's current message text.
        force_tool_use: Whether edit-intent was detected (Phase 41 signal).
        active_file: Currently open file path, or None.
        available_role_ids: Set of role IDs that exist in the role store.
        configured_role_id: The agent's statically configured role_id (for manual mode).

    Returns:
        RoleSelectionDecision with selected role_id and reason.
    """
    # ── Manual mode: use configured role_id ──
    if policy.mode == "manual":
        role = configured_role_id or policy.default_role_id
        if role not in available_role_ids and available_role_ids:
            return RoleSelectionDecision(
                role_id=policy.default_role_id,
                reason=f"manual: configured role '{role}' not in available roles, fallback_unknown_role",
            )
        return RoleSelectionDecision(
            role_id=role,
            reason=f"manual: using configured role_id='{role}'",
        )

    # ── Auto mode: deterministic selection ──
    msg_lower = user_message.lower() if user_message else ""

    # Priority 1: Verify-intent keywords
    for kw in policy.verify_keywords:
        if kw in msg_lower:
            candidate = policy.verify_role_id
            if candidate in available_role_ids or not available_role_ids:
                return RoleSelectionDecision(
                    role_id=candidate,
                    reason=f"auto: verify keyword '{kw.strip()}' detected",
                )
            return RoleSelectionDecision(
                role_id=policy.default_role_id,
                reason=f"auto: verify keyword '{kw.strip()}' detected but role '{candidate}' not available, fallback_unknown_role",
            )

    # Priority 2: Edit-intent (force_tool_use OR active_file)
    if force_tool_use or active_file:
        candidate = policy.edit_role_id
        edit_signals = []
        if force_tool_use:
            edit_signals.append("force_tool_use")
        if active_file:
            edit_signals.append("active_file")
        signals_str = " + ".join(edit_signals)

        if candidate in available_role_ids or not available_role_ids:
            return RoleSelectionDecision(
                role_id=candidate,
                reason=f"auto: edit intent ({signals_str})",
            )
        return RoleSelectionDecision(
            role_id=policy.default_role_id,
            reason=f"auto: edit intent ({signals_str}) but role '{candidate}' not available, fallback_unknown_role",
        )

    # Priority 3: Default
    return RoleSelectionDecision(
        role_id=policy.default_role_id,
        reason="auto: no intent signals detected",
    )
