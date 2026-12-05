"""
Overtime V2 — Contracts
========================
Typed dataclasses and enums for the Overtime autonomous job system.

Public types:

    OvertimeStatus      — Session lifecycle states
    DecisionKind        — Lead decision types
    AssignmentStatus    — Per-assignment lifecycle
    Assignment          — Single unit of work dispatched to a Special Agent
    VerificationResult  — Output of the built-in verification pass
    OvertimeSession     — Full job state for one chat-bound Overtime session

Created: Phase A — 2026-03-28
"""

from __future__ import annotations

import enum
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from uuid import uuid4


# ════════════════════════════════════════════════════════════════════════════
# Enums
# ════════════════════════════════════════════════════════════════════════════


class OvertimeStatus(str, enum.Enum):
    """Lifecycle states for an Overtime job session."""
    CONFIGURING  = "configuring"    # Brief/team being set up
    RUNNING      = "running"        # Lead + Special Agents active
    PAUSED       = "paused"         # User paused the job
    WAITING_USER = "waiting_user"   # Lead asked user a question
    COMPLETED    = "completed"      # Lead declared mission done
    FAILED       = "failed"         # Unrecoverable error
    STOPPED      = "stopped"        # User force-stopped


class DecisionKind(str, enum.Enum):
    """Types of decisions the Lead can produce."""
    DISPATCH_AGENT    = "dispatch_agent"         # Send task to a Special Agent
    APPROVE_AND_NEXT  = "approve_and_next"        # Accept result, continue
    REJECT_AND_RETRY  = "reject_and_retry"        # Re-dispatch same agent
    ASK_USER          = "ask_user"               # Pause and ask user
    COMPLETE_JOB      = "complete_job"            # Declare mission done
    PAUSE_JOB         = "pause_job"               # Self-pause


class AssignmentStatus(str, enum.Enum):
    """Per-assignment lifecycle states."""
    TODO       = "todo"
    ACTIVE     = "active"
    VERIFYING  = "verifying"
    DONE       = "done"
    FAILED     = "failed"
    BLOCKED    = "blocked"    # Max retries exceeded
    REVERTED   = "reverted"   # Rolled back by user or auto-revert


# ════════════════════════════════════════════════════════════════════════════
# Data Classes
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class Assignment:
    """Single unit of work dispatched to a Special Agent.

    Created by OvertimeRuntime.on_lead_dispatch() when the Lead emits
    a [!slug] handoff. Persisted inside OvertimeSession.assignments.
    """
    id: str                               = field(default_factory=lambda: f"asgn_{uuid4().hex[:8]}")
    description: str                      = ""
    assigned_agent_slug: str              = ""
    status: AssignmentStatus              = AssignmentStatus.TODO
    confidence: Optional[float]           = None     # 0.0–1.0, from [ASSIGNMENT_RESULT] block
    verification_status: Optional[str]    = None     # "pass" | "fail" | "skip"
    verification_output: Optional[str]    = None     # Raw test output for LOG tab
    artifacts: List[str]                  = field(default_factory=list)
    attempt: int                          = 1        # Incremented on re-dispatch
    pre_dispatch_checkpoint_id: str       = ""       # Checkpoint saved before this dispatch
    created_at: float                     = field(default_factory=time.time)
    completed_at: Optional[float]         = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "description": self.description,
            "assigned_agent_slug": self.assigned_agent_slug,
            "status": self.status.value,
            "confidence": self.confidence,
            "verification_status": self.verification_status,
            "verification_output": self.verification_output,
            "artifacts": self.artifacts,
            "attempt": self.attempt,
            "pre_dispatch_checkpoint_id": self.pre_dispatch_checkpoint_id,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Assignment":
        return cls(
            id=data.get("id", f"asgn_{uuid4().hex[:8]}"),
            description=data.get("description", ""),
            assigned_agent_slug=data.get("assigned_agent_slug", ""),
            status=AssignmentStatus(data.get("status", "todo")),
            confidence=data.get("confidence"),
            verification_status=data.get("verification_status"),
            verification_output=data.get("verification_output"),
            artifacts=data.get("artifacts", []),
            attempt=data.get("attempt", 1),
            pre_dispatch_checkpoint_id=data.get("pre_dispatch_checkpoint_id", ""),
            created_at=data.get("created_at", 0.0),
            completed_at=data.get("completed_at"),
        )


@dataclass
class VerificationResult:
    """Output of the built-in verification pass after a Special Agent completes.

    Phase A: schema only. Phase B wires the actual subprocess runner.
    """
    status: str                  = "skip"   # "pass" | "fail" | "skip"
    tests_run: int               = 0
    tests_passed: int            = 0
    error_output: Optional[str]  = None
    checks_run: List[str]        = field(default_factory=list)  # ["syntax", "import", "pytest"]
    duration_seconds: float      = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "tests_run": self.tests_run,
            "tests_passed": self.tests_passed,
            "error_output": self.error_output,
            "checks_run": self.checks_run,
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "VerificationResult":
        return cls(
            status=data.get("status", "skip"),
            tests_run=data.get("tests_run", 0),
            tests_passed=data.get("tests_passed", 0),
            error_output=data.get("error_output"),
            checks_run=data.get("checks_run", []),
            duration_seconds=data.get("duration_seconds", 0.0),
        )


@dataclass
class OvertimeSession:
    """Full job state for a single chat-bound Overtime session.

    Authoritative state object — persisted to disk between Lead cycles
    and across server restarts.
    """
    id: str                        = field(default_factory=lambda: f"ot_{uuid4().hex[:12]}")
    chat_file: str                 = ""
    status: OvertimeStatus         = OvertimeStatus.CONFIGURING

    # Lead agent
    lead_agent_id: str             = ""
    lead_agent_name: str           = "Lead"

    # Job definition
    job_goal: str                  = ""
    job_source_file: str           = ""           # Path to plan .md (Full Send / Load Plan)
    agent_team: List[str]          = field(default_factory=list)   # Ordered agent IDs/slugs
    auto_approve_level: str        = "semi_auto"  # "supervised" | "semi_auto" | "full_auto"
    verification_mode: str         = "auto"       # "auto" | "syntax_only" | "off"
    agent_dispatch_count: int      = 0

    # Assignment tracking (populates PLAN tab)
    assignments: List[Assignment]  = field(default_factory=list)

    # Current execution state
    current_assignee: str          = ""           # slug of active Special Agent
    current_phase: str             = ""           # Free-form phase label from Lead

    # Revertability — checkpoint log entries are plain dicts (id, label, timestamp, agent_slug)
    checkpoint_log: List[Dict[str, Any]]       = field(default_factory=list)

    # Lead <-> User direct channel
    lead_message_queue: List[Dict[str, Any]]   = field(default_factory=list)    # Pending user -> Lead msgs
    lead_channel_history: List[Dict[str, Any]] = field(default_factory=list)    # Full conversation log

    # V2 architecture flag — set True by start_job(), never overridden
    v2_enabled: bool               = True

    # Timestamps
    created_at: float              = field(default_factory=time.time)
    started_at: float              = 0.0
    completed_at: float            = 0.0

    def __post_init__(self):
        # Ensure ID is set (field default_factory handles it but guard for from_dict)
        if not self.id:
            self.id = f"ot_{uuid4().hex[:12]}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "chat_file": self.chat_file,
            "status": self.status.value,
            "lead_agent_id": self.lead_agent_id,
            "lead_agent_name": self.lead_agent_name,
            "job_goal": self.job_goal,
            "job_source_file": self.job_source_file,
            "agent_team": self.agent_team,
            "auto_approve_level": self.auto_approve_level,
            "verification_mode": self.verification_mode,
            "agent_dispatch_count": self.agent_dispatch_count,
            "assignments": [a.to_dict() for a in self.assignments],
            "current_assignee": self.current_assignee,
            "current_phase": self.current_phase,
            "checkpoint_log": self.checkpoint_log,
            "lead_message_queue": self.lead_message_queue,
            "lead_channel_history": self.lead_channel_history,
            "v2_enabled": self.v2_enabled,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OvertimeSession":
        assignments = [Assignment.from_dict(a) for a in data.get("assignments", [])]
        return cls(
            id=data.get("id", ""),
            chat_file=data.get("chat_file", ""),
            status=OvertimeStatus(data.get("status", "configuring")),
            lead_agent_id=data.get("lead_agent_id", ""),
            lead_agent_name=data.get("lead_agent_name", "Lead"),
            job_goal=data.get("job_goal", ""),
            job_source_file=data.get("job_source_file", ""),
            agent_team=data.get("agent_team", []),
            auto_approve_level=data.get("auto_approve_level", "semi_auto"),
            verification_mode=data.get("verification_mode", "auto"),
            agent_dispatch_count=data.get("agent_dispatch_count", 0),
            assignments=assignments,
            current_assignee=data.get("current_assignee", ""),
            current_phase=data.get("current_phase", ""),
            checkpoint_log=data.get("checkpoint_log", []),
            lead_message_queue=data.get("lead_message_queue", []),
            lead_channel_history=data.get("lead_channel_history", []),
            v2_enabled=data.get("v2_enabled", True),
            created_at=data.get("created_at", 0.0),
            started_at=data.get("started_at", 0.0),
            completed_at=data.get("completed_at", 0.0),
        )
