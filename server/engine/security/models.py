from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ActionScanDecision(str, Enum):
    ALLOW_AUTO = "allow_auto"
    REQUIRE_MANUAL = "require_manual"
    BLOCK = "block"


class ActionFindingSeverity(str, Enum):
    INFO = "info"
    WARN = "warn"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class ActionScanRequest:
    tool_name: str
    tool_params: Dict[str, Any] = field(default_factory=dict)
    interaction_mode: str = "code"
    transport: str = "ide"
    chat_id: Optional[str] = None
    session_id: Optional[str] = None
    agent_id: Optional[str] = None
    project_root: str = ""
    active_terminal_cwd: Optional[str] = None
    auto_approve_requested: bool = False

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "ActionScanRequest":
        tool_name = str(payload.get("tool_name") or payload.get("tool") or "").strip()
        raw_params = payload.get("tool_params")
        if raw_params is None:
            raw_params = payload.get("params") or {}
        if not isinstance(raw_params, dict):
            raw_params = {"value": raw_params}
        return cls(
            tool_name=tool_name,
            tool_params=dict(raw_params),
            interaction_mode=str(payload.get("interaction_mode") or "code"),
            transport=str(payload.get("transport") or "ide"),
            chat_id=_optional_str(payload.get("chat_id")),
            session_id=_optional_str(payload.get("session_id")),
            agent_id=_optional_str(payload.get("agent_id")),
            project_root=str(payload.get("project_root") or ""),
            active_terminal_cwd=_optional_str(payload.get("active_terminal_cwd")),
            auto_approve_requested=bool(payload.get("auto_approve_requested", False)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "tool_params": dict(self.tool_params or {}),
            "interaction_mode": self.interaction_mode,
            "transport": self.transport,
            "chat_id": self.chat_id,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "project_root": self.project_root,
            "active_terminal_cwd": self.active_terminal_cwd,
            "auto_approve_requested": self.auto_approve_requested,
        }


@dataclass(frozen=True)
class ActionFinding:
    rule_id: str
    severity: ActionFindingSeverity | str
    category: str
    message: str
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": str(self.severity.value if isinstance(self.severity, Enum) else self.severity),
            "category": self.category,
            "message": self.message,
            "evidence": dict(self.evidence or {}),
        }


@dataclass(frozen=True)
class ActionScanVerdict:
    decision: ActionScanDecision | str
    reason_summary: str
    findings: List[ActionFinding] = field(default_factory=list)
    display_warning: bool = True
    audit_id: Optional[str] = None

    @property
    def decision_label(self) -> str:
        raw = str(self.decision.value if isinstance(self.decision, Enum) else self.decision)
        if raw == ActionScanDecision.ALLOW_AUTO.value:
            return "allow"
        if raw == ActionScanDecision.BLOCK.value:
            return "block"
        return "review"

    @property
    def review_required(self) -> bool:
        raw = str(self.decision.value if isinstance(self.decision, Enum) else self.decision)
        return raw == ActionScanDecision.REQUIRE_MANUAL.value

    @property
    def auto_execute_allowed(self) -> bool:
        raw = str(self.decision.value if isinstance(self.decision, Enum) else self.decision)
        return raw == ActionScanDecision.ALLOW_AUTO.value

    def with_audit_id(self, audit_id: Optional[str]) -> "ActionScanVerdict":
        return ActionScanVerdict(
            decision=self.decision,
            reason_summary=self.reason_summary,
            findings=list(self.findings or []),
            display_warning=self.display_warning,
            audit_id=audit_id,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision": str(self.decision.value if isinstance(self.decision, Enum) else self.decision),
            "decision_label": self.decision_label,
            "review_required": self.review_required,
            "auto_execute_allowed": self.auto_execute_allowed,
            "reason_summary": self.reason_summary,
            "display_warning": self.display_warning,
            "audit_id": self.audit_id,
            "findings": [item.to_dict() for item in self.findings],
        }


def _optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
