"""
T3.3.4 Relay Orchestra — Contracts
====================================
Typed dataclasses and enums for the Orchestra supervision system.

Public types::

    OrchestraStatus     — Session lifecycle states
    DecisionKind        — Supervisor decision types
    SupervisorDecision  — Typed decision envelope
    WorkerResult        — Typed result from a worker dispatch
    MissionBinding      — Mission document linked to a session
    WorkerSlot          — Worker agent + role label
    OrchestraSession    — Full orchestration state for one chat
    SafetyPolicyConfig  — Serializable safety thresholds for session persistence

Created: T3.3.4 Slice 01 — 2026-03-21
Updated: T3.3.4 Slice 03 — 2026-03-21 (WorkerResult, worker_results tracking)
Updated: T3.3.4 Slice 04 — 2026-03-21 (SafetyPolicy, escalation tracking)
Updated: Orchestra V2 Phase 0 — 2026-03-24 (v2_enabled feature flag)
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


class OrchestraStatus(str, enum.Enum):
    """Lifecycle states for an Orchestra session."""
    CONFIGURING = "configuring"    # Mission/roster being set up
    RUNNING = "running"            # Supervisor loop active
    PAUSED = "paused"              # User paused the loop
    WAITING_USER = "waiting_user"  # Escalation — needs human input
    COMPLETED = "completed"        # Mission declared done by supervisor
    FAILED = "failed"              # Unrecoverable error
    KILLED = "killed"              # User force-stopped


class DecisionKind(str, enum.Enum):
    """Types of decisions the Supervisor can produce.

    Slice 01 provides the full enum; actual dispatch logic is wired
    in Slice 03 (Worker Dispatch + Owner-Return).
    """
    DISPATCH_WORKER = "dispatch_worker"        # Send instruction to a worker
    APPROVE_AND_CONTINUE = "approve_and_continue"  # Accept worker result, continue
    REJECT_AND_REDIRECT = "reject_and_redirect"    # Reject result, re-route
    REQUEST_USER_DECISION = "request_user_decision"  # Escalate to human
    COMPLETE_MISSION = "complete_mission"       # Declare mission done
    PAUSE_ORCHESTRA = "pause_orchestra"         # Self-pause (e.g. stuck)


# ════════════════════════════════════════════════════════════════════════════
# Data Classes
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class SupervisorDecision:
    """A single typed decision from the Supervisor.

    This is the atomic output of each supervisor review cycle.
    The decision is deterministic and auditable — no free-form text
    escapes without being wrapped in a typed envelope.
    """
    kind: DecisionKind
    target_worker_id: str = ""        # For DISPATCH_WORKER / REJECT_AND_REDIRECT
    instruction: str = ""             # What the supervisor wants done
    reasoning: str = ""               # Why (for audit trail)
    timestamp: float = 0.0

    def __post_init__(self):
        if self.timestamp == 0.0:
            self.timestamp = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind.value,
            "target_worker_id": self.target_worker_id,
            "instruction": self.instruction,
            "reasoning": self.reasoning,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SupervisorDecision":
        return cls(
            kind=DecisionKind(data.get("kind", "pause_orchestra")),
            target_worker_id=data.get("target_worker_id", ""),
            instruction=data.get("instruction", ""),
            reasoning=data.get("reasoning", ""),
            timestamp=data.get("timestamp", 0.0),
        )


@dataclass
class WorkerResult:
    """Result from a single worker dispatch.

    Created by ``worker_dispatch.py`` after calling a Worker agent.
    Tracked in ``OrchestraSession.worker_results`` for audit trail.
    """
    worker_id: str                     # Agent ID of the worker
    worker_name: str = ""              # Human-readable name
    role: str = ""                     # Worker role label
    cycle_number: int = 0              # Supervisor cycle that dispatched this
    instruction: str = ""              # What the supervisor asked for
    response_text: str = ""            # Worker's full response
    response_summary: str = ""         # Truncated summary for supervisor context
    success: bool = True               # False if LLM call failed
    error: str = ""                    # Error message if failed
    dispatched_at: float = 0.0
    completed_at: float = 0.0
    duration_seconds: float = 0.0

    def __post_init__(self):
        if self.dispatched_at == 0.0:
            self.dispatched_at = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "worker_name": self.worker_name,
            "role": self.role,
            "cycle_number": self.cycle_number,
            "instruction": self.instruction,
            "response_text": self.response_text,
            "response_summary": self.response_summary,
            "success": self.success,
            "error": self.error,
            "dispatched_at": self.dispatched_at,
            "completed_at": self.completed_at,
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkerResult":
        return cls(
            worker_id=data.get("worker_id", ""),
            worker_name=data.get("worker_name", ""),
            role=data.get("role", ""),
            cycle_number=data.get("cycle_number", 0),
            instruction=data.get("instruction", ""),
            response_text=data.get("response_text", ""),
            response_summary=data.get("response_summary", ""),
            success=data.get("success", True),
            error=data.get("error", ""),
            dispatched_at=data.get("dispatched_at", 0.0),
            completed_at=data.get("completed_at", 0.0),
            duration_seconds=data.get("duration_seconds", 0.0),
        )


@dataclass
class MissionBinding:
    """Links a mission markdown document to an Orchestra session.

    The mission is the persistent objective the Supervisor reasons against.
    ``raw_markdown`` holds the original text; ``goal``, ``success_criteria``,
    and ``constraints`` are extracted metadata (populated by mission.py).
    """
    path: str = ""                              # File path to mission .md
    raw_markdown: str = ""                      # Full markdown content
    goal: str = ""                              # Extracted goal
    success_criteria: List[str] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    role_hints: List[str] = field(default_factory=list)
    loaded_at: float = 0.0

    def __post_init__(self):
        if self.loaded_at == 0.0 and self.raw_markdown:
            self.loaded_at = time.time()

    @property
    def is_loaded(self) -> bool:
        return bool(self.raw_markdown.strip())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "raw_markdown": self.raw_markdown,
            "goal": self.goal,
            "success_criteria": self.success_criteria,
            "constraints": self.constraints,
            "role_hints": self.role_hints,
            "loaded_at": self.loaded_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MissionBinding":
        return cls(
            path=data.get("path", ""),
            raw_markdown=data.get("raw_markdown", ""),
            goal=data.get("goal", ""),
            success_criteria=data.get("success_criteria", []),
            constraints=data.get("constraints", []),
            role_hints=data.get("role_hints", []),
            loaded_at=data.get("loaded_at", 0.0),
        )


@dataclass
class WorkerSlot:
    """A worker agent and its assigned role in the orchestra."""
    agent_id: str
    role: str = "coder"           # coder | tester | researcher | documenter
    agent_name: str = ""          # Human-readable name (for UI/audit)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "role": self.role,
            "agent_name": self.agent_name,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkerSlot":
        return cls(
            agent_id=data.get("agent_id", ""),
            role=data.get("role", "coder"),
            agent_name=data.get("agent_name", ""),
        )


@dataclass
class OrchestraSession:
    """Full orchestration state for a single chat-bound Orchestra session.

    This is the authoritative state object — persisted to disk between
    supervisor cycles and across server restarts.
    """
    id: str = ""
    chat_file: str = ""
    status: OrchestraStatus = OrchestraStatus.CONFIGURING

    # Agents
    supervisor_agent_id: str = ""
    supervisor_agent_name: str = ""
    workers: List[WorkerSlot] = field(default_factory=list)

    # Mission
    mission: MissionBinding = field(default_factory=MissionBinding)

    # Runtime state
    current_phase: str = ""               # Free-form phase label
    current_assignee: str = ""            # agent_id of active worker
    last_decision: Optional[SupervisorDecision] = None
    decision_history: List[SupervisorDecision] = field(default_factory=list)
    worker_results: List["WorkerResult"] = field(default_factory=list)
    supervisor_cycle_count: int = 0
    worker_dispatch_count: int = 0        # Total dispatches (Slice 03)
    escalation_message: str = ""          # Non-empty when WAITING_USER

    # Safety (Slice 04) — stored as dicts to avoid circular imports
    safety_policy_config: Dict[str, Any] = field(default_factory=dict)
    escalation_history: List[Dict[str, Any]] = field(default_factory=list)
    active_escalation: Optional[Dict[str, Any]] = None

    # Audit trail (Slice 08 — Stream/Audit Surface)
    event_log: List[Dict[str, Any]] = field(default_factory=list)

    # User directives (B.4 — Live User→Supervisor Messaging)
    user_directives: List[Dict[str, Any]] = field(default_factory=list)

    # Supervisor popup chat history (B.7 — Chat Persistence & Memory)
    supervisor_chat_history: List[Dict[str, Any]] = field(default_factory=list)

    # V2 architecture flag (Orchestra V2 Phase 0)
    # Once a session starts, it stays on its version for its entire lifetime.
    v2_enabled: bool = False

    # SEW — Supervisor Execution Workflow (Orchestra V2 Phase 1D)
    workflow_stage: str = "CLASSIFYING"   # CLASSIFYING → PLANNING → AUDITING → EXECUTING_SLICE → VERIFYING → DOCUMENTING → COMPLETE
    mission_class: str = ""               # "trivial" / "standard" / "complex" — set after classification
    slice_attempt_count: int = 0           # Failure recovery counter — reset on success, increment on failure (SEW-4)

    # Timestamps
    created_at: float = 0.0
    started_at: float = 0.0
    completed_at: float = 0.0

    def __post_init__(self):
        if not self.id:
            self.id = f"orch_{uuid4().hex[:12]}"
        if self.created_at == 0.0:
            self.created_at = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "chat_file": self.chat_file,
            "status": self.status.value,
            "supervisor_agent_id": self.supervisor_agent_id,
            "supervisor_agent_name": self.supervisor_agent_name,
            "workers": [w.to_dict() for w in self.workers],
            "mission": self.mission.to_dict(),
            "current_phase": self.current_phase,
            "current_assignee": self.current_assignee,
            "last_decision": self.last_decision.to_dict() if self.last_decision else None,
            "decision_history": [d.to_dict() for d in self.decision_history],
            "worker_results": [r.to_dict() for r in self.worker_results],
            "supervisor_cycle_count": self.supervisor_cycle_count,
            "worker_dispatch_count": self.worker_dispatch_count,
            "escalation_message": self.escalation_message,
            "safety_policy_config": self.safety_policy_config,
            "escalation_history": self.escalation_history,
            "active_escalation": self.active_escalation,
            "event_log": self.event_log,
            "user_directives": self.user_directives,
            "supervisor_chat_history": self.supervisor_chat_history,
            "v2_enabled": self.v2_enabled,
            "workflow_stage": self.workflow_stage,
            "mission_class": self.mission_class,
            "slice_attempt_count": self.slice_attempt_count,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OrchestraSession":
        workers = [WorkerSlot.from_dict(w) for w in data.get("workers", [])]
        mission = MissionBinding.from_dict(data.get("mission", {}))
        last_dec_raw = data.get("last_decision")
        last_decision = SupervisorDecision.from_dict(last_dec_raw) if last_dec_raw else None
        history = [SupervisorDecision.from_dict(d) for d in data.get("decision_history", [])]
        w_results = [WorkerResult.from_dict(r) for r in data.get("worker_results", [])]

        return cls(
            id=data.get("id", ""),
            chat_file=data.get("chat_file", ""),
            status=OrchestraStatus(data.get("status", "configuring")),
            supervisor_agent_id=data.get("supervisor_agent_id", ""),
            supervisor_agent_name=data.get("supervisor_agent_name", ""),
            workers=workers,
            mission=mission,
            current_phase=data.get("current_phase", ""),
            current_assignee=data.get("current_assignee", ""),
            last_decision=last_decision,
            decision_history=history,
            worker_results=w_results,
            supervisor_cycle_count=data.get("supervisor_cycle_count", 0),
            worker_dispatch_count=data.get("worker_dispatch_count", 0),
            escalation_message=data.get("escalation_message", ""),
            safety_policy_config=data.get("safety_policy_config", {}),
            escalation_history=data.get("escalation_history", []),
            active_escalation=data.get("active_escalation"),
            event_log=data.get("event_log", []),
            user_directives=data.get("user_directives", []),
            supervisor_chat_history=data.get("supervisor_chat_history", []),
            v2_enabled=data.get("v2_enabled", False),
            workflow_stage=data.get("workflow_stage", "CLASSIFYING"),
            mission_class=data.get("mission_class", ""),
            slice_attempt_count=data.get("slice_attempt_count", 0),
            created_at=data.get("created_at", 0.0),
            started_at=data.get("started_at", 0.0),
            completed_at=data.get("completed_at", 0.0),
        )
