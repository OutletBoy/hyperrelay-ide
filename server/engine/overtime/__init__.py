"""
Overtime V2 — Autonomous Multi-Agent Job Execution
====================================================
Lead coordinates. Special Agents execute. Checkpoints protect.

Consumers import from this package, not individual modules directly.
"""

from server.engine.overtime.runtime import OvertimeRuntime
from server.engine.overtime.provisioning import get_or_provision_lead, LEAD_ROLE_TAG
from server.engine.overtime.contracts import (
    Assignment,
    AssignmentStatus,
    VerificationResult,
    OvertimeSession,
    OvertimeStatus,
    DecisionKind,
)

__all__ = [
    "OvertimeRuntime",
    "get_or_provision_lead",
    "LEAD_ROLE_TAG",
    "Assignment",
    "AssignmentStatus",
    "VerificationResult",
    "OvertimeSession",
    "OvertimeStatus",
    "DecisionKind",
]
