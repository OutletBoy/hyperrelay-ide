"""
T3.3.4 Relay Orchestra — Escalation Engine
=============================================
The Escalation Engine is the boundary between autonomous progress and
human intervention.

When a safety gate fires ESCALATE, or the supervisor explicitly requests
user input, the escalation engine:

  1. Packages the blocker into a structured ``EscalationRecord``
  2. Pauses the orchestra (WAITING_USER state)
  3. Emits an SSE event for frontend / Telegram consumption
  4. Holds the loop until the user responds
  5. Applies the user's reply as a redirect back into the supervisor

The escalation is **structured** — the user gets numbered options and
context, not a wall of text. This allows quick replies from Telegram
or the IDE.

Public API::

    EscalationRecord        — Structured blocker with options
    create_escalation       — Build an escalation from a gate verdict or decision
    format_escalation_message — Human-readable escalation for UI/Telegram
    apply_user_response     — Convert user reply into supervisor action

Created: T3.3.4 Slice 04 — 2026-03-21
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from server.engine.orchestra.safety_gates import GateVerdict, GateAction

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════════════
# Data Classes
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class EscalationRecord:
    """A structured escalation requiring human input.

    Contains the blocker summary, numbered response options, and
    context for quick user decision-making.
    """
    id: str = ""                        # Unique escalation ID
    trigger: str = ""                   # What triggered: "gate", "supervisor", "failure"
    rule_name: str = ""                 # Safety rule that fired (if gate-triggered)
    summary: str = ""                   # One-line summary of the blocker
    details: str = ""                   # Expanded context
    options: List[str] = field(default_factory=list)  # Numbered response options
    cycle_number: int = 0               # Which supervisor cycle
    created_at: float = 0.0
    resolved_at: float = 0.0
    user_response: str = ""             # What the user chose
    resolved: bool = False

    def __post_init__(self):
        if not self.id:
            self.id = f"esc_{int(time.time() * 1000) % 1_000_000:06d}"
        if self.created_at == 0.0:
            self.created_at = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "trigger": self.trigger,
            "rule_name": self.rule_name,
            "summary": self.summary,
            "details": self.details,
            "options": self.options,
            "cycle_number": self.cycle_number,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
            "user_response": self.user_response,
            "resolved": self.resolved,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EscalationRecord":
        return cls(
            id=data.get("id", ""),
            trigger=data.get("trigger", ""),
            rule_name=data.get("rule_name", ""),
            summary=data.get("summary", ""),
            details=data.get("details", ""),
            options=data.get("options", []),
            cycle_number=data.get("cycle_number", 0),
            created_at=data.get("created_at", 0.0),
            resolved_at=data.get("resolved_at", 0.0),
            user_response=data.get("user_response", ""),
            resolved=data.get("resolved", False),
        )


# ════════════════════════════════════════════════════════════════════════════
# Public API
# ════════════════════════════════════════════════════════════════════════════


def create_escalation_from_gate(
    verdict: GateVerdict,
    *,
    cycle_number: int = 0,
    instruction: str = "",
) -> EscalationRecord:
    """Create an escalation record from a safety gate verdict."""
    options = _build_gate_options(verdict)

    details = verdict.reason
    if instruction:
        details += f"\n\nBlocked instruction: {instruction[:300]}"

    return EscalationRecord(
        trigger="gate",
        rule_name=verdict.rule_name,
        summary=f"Safety gate triggered: {verdict.rule_name}",
        details=details,
        options=options,
        cycle_number=cycle_number,
    )


def create_escalation_from_supervisor(
    message: str,
    *,
    cycle_number: int = 0,
    options: Optional[List[str]] = None,
) -> EscalationRecord:
    """Create an escalation from a supervisor's REQUEST_USER_DECISION."""
    return EscalationRecord(
        trigger="supervisor",
        rule_name="supervisor_request",
        summary="Supervisor requests your decision",
        details=message,
        options=options or [
            "Approve and continue",
            "Reject and provide new instructions",
            "Pause the orchestra",
            "Stop the mission",
        ],
        cycle_number=cycle_number,
    )


def create_escalation_from_failure(
    error: str,
    *,
    cycle_number: int = 0,
    worker_name: str = "",
    consecutive_failures: int = 0,
) -> EscalationRecord:
    """Create an escalation from repeated worker failures."""
    summary = f"Worker '{worker_name}' failed {consecutive_failures} times"
    details = f"Latest error: {error[:500]}"

    return EscalationRecord(
        trigger="failure",
        rule_name="repeated_failure",
        summary=summary,
        details=details,
        options=[
            "Retry with the same worker",
            "Redirect to a different worker",
            "Provide new instructions",
            "Stop the mission",
        ],
        cycle_number=cycle_number,
    )


def format_escalation_message(record: EscalationRecord) -> str:
    """Format an escalation record as a human-readable message.

    Suitable for both IDE display and Telegram.
    """
    lines = [
        f"**Orchestra Escalation** (cycle #{record.cycle_number})",
        "",
        f"**{record.summary}**",
        "",
        record.details,
        "",
        "**Your options:**",
    ]

    for i, opt in enumerate(record.options, 1):
        lines.append(f"  {i}. {opt}")

    lines.append("")
    lines.append(f"_Reply with the option number or your own instructions._")

    return "\n".join(lines)


def apply_user_response(
    record: EscalationRecord,
    response: str,
) -> Dict[str, Any]:
    """Convert a user's escalation response into an actionable directive.

    Returns a dict with ``action`` (continue, redirect, pause, stop, instruct)
    and any relevant parameters.
    """
    record.user_response = response
    record.resolved = True
    record.resolved_at = time.time()

    response_stripped = response.strip()

    # Check if it's a numbered option
    if response_stripped.isdigit():
        idx = int(response_stripped) - 1
        if 0 <= idx < len(record.options):
            return _option_to_directive(record.options[idx], record)

    # Check for common command words
    response_lower = response_stripped.lower()

    if response_lower in ("stop", "kill", "abort"):
        return {"action": "stop", "reason": "User requested stop"}
    if response_lower in ("pause", "wait"):
        return {"action": "pause", "reason": "User requested pause"}
    if response_lower in ("continue", "resume", "yes", "approve", "ok"):
        return {"action": "continue", "reason": "User approved continuation"}
    if response_lower.startswith("retry"):
        return {"action": "retry", "reason": "User requested retry"}

    # Free-form text → treat as new instructions for the supervisor
    return {
        "action": "instruct",
        "instruction": response_stripped,
        "reason": "User provided custom instructions",
    }


# ════════════════════════════════════════════════════════════════════════════
# Internal Helpers
# ════════════════════════════════════════════════════════════════════════════


def _build_gate_options(verdict: GateVerdict) -> List[str]:
    """Build response options based on which gate triggered."""
    if verdict.action == GateAction.BLOCK:
        return [
            "Override block and continue (risky)",
            "Provide new instructions",
            "Stop the mission",
        ]
    # ESCALATE
    if verdict.rule_name == "max_consecutive_failures":
        return [
            "Retry with the same worker",
            "Redirect to a different worker",
            "Provide new instructions",
            "Stop the mission",
        ]
    if verdict.rule_name == "max_cycles_without_progress":
        return [
            "Continue (I believe progress is being made)",
            "Provide new direction",
            "Stop the mission",
        ]
    if verdict.rule_name in ("escalate_keywords", "worker_output_keywords"):
        return [
            "Approve this action (I trust it)",
            "Reject and provide alternatives",
            "Stop the mission",
        ]
    # Generic escalation options
    return [
        "Approve and continue",
        "Reject and provide new instructions",
        "Pause the orchestra",
        "Stop the mission",
    ]


def _option_to_directive(
    option_text: str, record: EscalationRecord
) -> Dict[str, Any]:
    """Convert a named option into an actionable directive."""
    opt_lower = option_text.lower()

    if "stop" in opt_lower or "kill" in opt_lower:
        return {"action": "stop", "reason": f"User chose: {option_text}"}
    if "pause" in opt_lower:
        return {"action": "pause", "reason": f"User chose: {option_text}"}
    if "retry" in opt_lower or "same worker" in opt_lower:
        return {"action": "retry", "reason": f"User chose: {option_text}"}
    if "redirect" in opt_lower or "different worker" in opt_lower:
        return {"action": "redirect", "reason": f"User chose: {option_text}"}
    if "approve" in opt_lower or "continue" in opt_lower or "trust" in opt_lower:
        return {"action": "continue", "reason": f"User chose: {option_text}"}
    if "override" in opt_lower:
        return {"action": "override", "reason": f"User chose: {option_text}"}
    if "new instructions" in opt_lower or "provide" in opt_lower or "direction" in opt_lower:
        return {"action": "instruct", "instruction": "", "reason": f"User chose: {option_text}"}

    # Fallback: treat as instruction
    return {"action": "instruct", "instruction": option_text, "reason": "User selected option"}
