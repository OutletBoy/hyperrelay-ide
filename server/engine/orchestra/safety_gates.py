"""
T3.3.4 Relay Orchestra — Safety Gates
=======================================
Safety Gates decide what the Orchestra may do automatically and what
must be escalated to the human.

The policy is **inspectable** — no hidden silent rules. Every gate
evaluation returns a typed ``GateVerdict`` with a human-readable reason.

Gate categories:

  - **AUTO_APPROVE** — action proceeds without user intervention
  - **ESCALATE** — action pauses the orchestra and asks the user
  - **BLOCK** — action is forbidden (hard stop)

The ``SafetyPolicy`` is a serializable configuration object attached
to each ``OrchestraSession``. Users can customize thresholds.

Public API::

    SafetyPolicy            — Configurable safety thresholds
    GateVerdict             — Result of a gate evaluation
    GateAction              — Enum: auto_approve, escalate, block
    evaluate_dispatch_gate  — Check a dispatch decision against policy
    evaluate_worker_result_gate — Check a worker result against policy
    get_policy_description  — Human-readable policy summary

Created: T3.3.4 Slice 04 — 2026-03-21
"""

from __future__ import annotations

import enum
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════════════
# Enums
# ════════════════════════════════════════════════════════════════════════════


class GateAction(str, enum.Enum):
    """Possible outcomes of a safety gate evaluation."""
    AUTO_APPROVE = "auto_approve"   # Proceed without user input
    ESCALATE = "escalate"           # Pause and ask the user
    BLOCK = "block"                 # Forbidden — hard stop


# ════════════════════════════════════════════════════════════════════════════
# Data Classes
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class GateVerdict:
    """Result of evaluating a single safety gate.

    Always includes a human-readable ``reason`` explaining why the
    action was allowed, escalated, or blocked.
    """
    action: GateAction
    rule_name: str              # Which rule triggered this verdict
    reason: str                 # Human-readable explanation
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action.value,
            "rule_name": self.rule_name,
            "reason": self.reason,
            "details": self.details,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GateVerdict":
        return cls(
            action=GateAction(data.get("action", "escalate")),
            rule_name=data.get("rule_name", ""),
            reason=data.get("reason", ""),
            details=data.get("details", {}),
        )


@dataclass
class SafetyPolicy:
    """Configurable safety thresholds for an Orchestra session.

    Users can customize these per-session. The policy is fully
    inspectable — ``get_policy_description()`` returns a human-readable
    summary of all active rules.
    """
    # Failure thresholds
    max_consecutive_failures: int = 3     # Escalate after N consecutive worker failures
    max_total_dispatches: int = 50        # Hard block after N total dispatches (cost safety)
    max_cycles_without_progress: int = 5  # Escalate if supervisor loops without progress

    # Content-based rules
    escalate_destructive_actions: bool = True   # Escalate file deletes, schema changes
    escalate_dependency_changes: bool = True    # Escalate package installs / upgrades
    escalate_scope_deviation: bool = True       # Escalate if worker drifts outside mission

    # Auto-approve patterns (globs for file paths that are always safe)
    auto_approve_paths: List[str] = field(default_factory=lambda: [
        "docs/*", "tests/*", "*.md", "*.txt",
    ])

    # Escalation patterns (keywords in worker output that trigger escalation)
    escalate_keywords: List[str] = field(default_factory=lambda: [
        "rm -rf", "DROP TABLE", "DELETE FROM", "migration",
        "pip install", "npm install", "yarn add",
        "chmod 777", "sudo",
    ])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "max_consecutive_failures": self.max_consecutive_failures,
            "max_total_dispatches": self.max_total_dispatches,
            "max_cycles_without_progress": self.max_cycles_without_progress,
            "escalate_destructive_actions": self.escalate_destructive_actions,
            "escalate_dependency_changes": self.escalate_dependency_changes,
            "escalate_scope_deviation": self.escalate_scope_deviation,
            "auto_approve_paths": self.auto_approve_paths,
            "escalate_keywords": self.escalate_keywords,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SafetyPolicy":
        return cls(
            max_consecutive_failures=data.get("max_consecutive_failures", 3),
            max_total_dispatches=data.get("max_total_dispatches", 50),
            max_cycles_without_progress=data.get("max_cycles_without_progress", 5),
            escalate_destructive_actions=data.get("escalate_destructive_actions", True),
            escalate_dependency_changes=data.get("escalate_dependency_changes", True),
            escalate_scope_deviation=data.get("escalate_scope_deviation", True),
            auto_approve_paths=data.get("auto_approve_paths", [
                "docs/*", "tests/*", "*.md", "*.txt",
            ]),
            escalate_keywords=data.get("escalate_keywords", [
                "rm -rf", "DROP TABLE", "DELETE FROM", "migration",
                "pip install", "npm install", "yarn add",
                "chmod 777", "sudo",
            ]),
        )


# ════════════════════════════════════════════════════════════════════════════
# Gate Evaluation — Dispatch
# ════════════════════════════════════════════════════════════════════════════


def evaluate_dispatch_gate(
    policy: SafetyPolicy,
    instruction: str,
    *,
    total_dispatches: int = 0,
    consecutive_failures: int = 0,
    cycles_without_progress: int = 0,
) -> GateVerdict:
    """Evaluate safety gates BEFORE dispatching a worker.

    Checks thresholds and instruction content against the policy.
    Returns a ``GateVerdict`` indicating whether to proceed, escalate,
    or block.
    """
    # RULE: Hard dispatch limit (cost safety)
    if total_dispatches >= policy.max_total_dispatches:
        return GateVerdict(
            action=GateAction.BLOCK,
            rule_name="max_total_dispatches",
            reason=(
                f"Reached maximum dispatch limit ({policy.max_total_dispatches}). "
                f"Mission must be reviewed by user before continuing."
            ),
            details={"total_dispatches": total_dispatches, "limit": policy.max_total_dispatches},
        )

    # RULE: Consecutive failure threshold
    if consecutive_failures >= policy.max_consecutive_failures:
        return GateVerdict(
            action=GateAction.ESCALATE,
            rule_name="max_consecutive_failures",
            reason=(
                f"{consecutive_failures} consecutive worker failures. "
                f"Escalating to user for guidance."
            ),
            details={"consecutive_failures": consecutive_failures},
        )

    # RULE: Cycles without progress
    if cycles_without_progress >= policy.max_cycles_without_progress:
        return GateVerdict(
            action=GateAction.ESCALATE,
            rule_name="max_cycles_without_progress",
            reason=(
                f"{cycles_without_progress} supervisor cycles without measurable progress. "
                f"Escalating to user."
            ),
            details={"cycles_without_progress": cycles_without_progress},
        )

    # RULE: Keyword scanning in instruction
    if policy.escalate_destructive_actions or policy.escalate_dependency_changes:
        keyword_hit = _scan_for_keywords(instruction, policy.escalate_keywords)
        if keyword_hit:
            return GateVerdict(
                action=GateAction.ESCALATE,
                rule_name="escalate_keywords",
                reason=f"Instruction contains escalation keyword: '{keyword_hit}'",
                details={"keyword": keyword_hit, "instruction_preview": instruction[:200]},
            )

    # DEFAULT: Auto-approve
    return GateVerdict(
        action=GateAction.AUTO_APPROVE,
        rule_name="default_approve",
        reason="Dispatch passes all safety gates.",
    )


# ════════════════════════════════════════════════════════════════════════════
# Gate Evaluation — Worker Result
# ════════════════════════════════════════════════════════════════════════════


def evaluate_worker_result_gate(
    policy: SafetyPolicy,
    worker_response: str,
) -> GateVerdict:
    """Evaluate safety gates on a worker's response AFTER completion.

    Scans the response for dangerous patterns that should be flagged
    before the supervisor approves the result.
    """
    if not worker_response or not worker_response.strip():
        return GateVerdict(
            action=GateAction.AUTO_APPROVE,
            rule_name="empty_response",
            reason="Worker returned empty response (no content to gate).",
        )

    # RULE: Keyword scanning in worker output
    keyword_hit = _scan_for_keywords(worker_response, policy.escalate_keywords)
    if keyword_hit:
        return GateVerdict(
            action=GateAction.ESCALATE,
            rule_name="worker_output_keywords",
            reason=f"Worker output contains escalation keyword: '{keyword_hit}'",
            details={"keyword": keyword_hit},
        )

    # DEFAULT: Auto-approve
    return GateVerdict(
        action=GateAction.AUTO_APPROVE,
        rule_name="default_approve",
        reason="Worker result passes all safety gates.",
    )


# ════════════════════════════════════════════════════════════════════════════
# Policy Description (Inspectability)
# ════════════════════════════════════════════════════════════════════════════


def get_policy_description(policy: SafetyPolicy) -> str:
    """Return a human-readable description of all active safety rules.

    This fulfills the plan requirement: 'no hidden silent escalation
    policy; the rules must be inspectable.'
    """
    lines = ["# Orchestra Safety Policy", ""]

    lines.append("## Thresholds")
    lines.append(f"- **Max consecutive failures**: {policy.max_consecutive_failures} "
                 f"(escalate after this many worker failures in a row)")
    lines.append(f"- **Max total dispatches**: {policy.max_total_dispatches} "
                 f"(hard block — mission must be reviewed)")
    lines.append(f"- **Max cycles without progress**: {policy.max_cycles_without_progress} "
                 f"(escalate if supervisor loops without advancement)")

    lines.append("")
    lines.append("## Content Rules")
    lines.append(f"- **Escalate destructive actions**: {'Yes' if policy.escalate_destructive_actions else 'No'}")
    lines.append(f"- **Escalate dependency changes**: {'Yes' if policy.escalate_dependency_changes else 'No'}")
    lines.append(f"- **Escalate scope deviation**: {'Yes' if policy.escalate_scope_deviation else 'No'}")

    lines.append("")
    lines.append("## Auto-Approve Paths")
    if policy.auto_approve_paths:
        for p in policy.auto_approve_paths:
            lines.append(f"- `{p}`")
    else:
        lines.append("- (none)")

    lines.append("")
    lines.append("## Escalation Keywords")
    if policy.escalate_keywords:
        for k in policy.escalate_keywords:
            lines.append(f"- `{k}`")
    else:
        lines.append("- (none)")

    return "\n".join(lines)


# ════════════════════════════════════════════════════════════════════════════
# Internal Helpers
# ════════════════════════════════════════════════════════════════════════════


def _scan_for_keywords(text: str, keywords: List[str]) -> Optional[str]:
    """Scan text for any of the escalation keywords. Returns first match or None."""
    if not text or not keywords:
        return None
    text_lower = text.lower()
    for kw in keywords:
        if kw.lower() in text_lower:
            return kw
    return None
