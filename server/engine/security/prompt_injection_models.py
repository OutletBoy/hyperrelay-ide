from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class PromptFragmentSourceKind(str, Enum):
    CURRENT_FILE = "current_file"
    RECENT_FILES = "recent_files"
    ARTIFACT = "artifact"
    WORKING_MEMORY = "working_memory"
    SKILL = "skill"
    RELAY_CONTEXT = "relay_context"
    SEARCH_RESULT = "search_result"
    DOWNLOADED_CONTENT = "downloaded_content"
    IDENTITY_CONTENT = "identity_content"
    CODE_INTERACTION_HISTORY = "code_interaction_history"
    RETRIEVED_CONTEXT = "retrieved_context"
    WORKSPACE_INFO = "workspace_info"


class PromptFragmentTrustLevel(str, Enum):
    TRUSTED = "trusted"
    SEMI_TRUSTED = "semi_trusted"
    UNTRUSTED = "untrusted"


class PromptInjectionSeverity(str, Enum):
    INFO = "info"
    WARN = "warn"
    HIGH = "high"
    CRITICAL = "critical"


class PromptFragmentVerdict(str, Enum):
    ALLOW = "allow"
    DOWNGRADE = "downgrade"
    BLOCK = "block"


class PromptHandlingAction(str, Enum):
    WRAP = "wrap"
    SANITIZE = "sanitize"
    DROP = "drop"


@dataclass(frozen=True)
class PromptFragment:
    source_kind: PromptFragmentSourceKind | str
    content: str
    trust_level: PromptFragmentTrustLevel | str | None = None
    origin_path: Optional[str] = None
    origin_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "PromptFragment":
        raw_metadata = payload.get("metadata") or {}
        if not isinstance(raw_metadata, dict):
            raw_metadata = {"value": raw_metadata}
        return cls(
            source_kind=str(payload.get("source_kind") or payload.get("source") or "current_file"),
            content=str(payload.get("content") or payload.get("text") or payload.get("body") or ""),
            trust_level=payload.get("trust_level"),
            origin_path=_optional_str(payload.get("origin_path")),
            origin_id=_optional_str(payload.get("origin_id")),
            metadata=dict(raw_metadata),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_kind": _enum_value(self.source_kind),
            "trust_level": _enum_value(self.trust_level),
            "content": self.content,
            "origin_path": self.origin_path,
            "origin_id": self.origin_id,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class PromptInjectionFinding:
    rule_id: str
    severity: PromptInjectionSeverity | str
    category: str
    message: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    recommended_action: PromptHandlingAction | str = PromptHandlingAction.WRAP

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": _enum_value(self.severity),
            "category": self.category,
            "message": self.message,
            "evidence": dict(self.evidence or {}),
            "recommended_action": _enum_value(self.recommended_action),
        }


@dataclass(frozen=True)
class SanitizedPromptFragment:
    source_kind: PromptFragmentSourceKind | str
    trust_level: PromptFragmentTrustLevel | str
    verdict: PromptFragmentVerdict | str
    sanitized_content: str
    findings: List[PromptInjectionFinding] = field(default_factory=list)
    actions_taken: List[PromptHandlingAction | str] = field(default_factory=list)
    annotations: List[str] = field(default_factory=list)
    origin_path: Optional[str] = None
    origin_id: Optional[str] = None
    sha256_before: str = ""
    sha256_after: str = ""

    @property
    def blocked(self) -> bool:
        return _enum_value(self.verdict) == PromptFragmentVerdict.BLOCK.value

    @property
    def downgraded(self) -> bool:
        return _enum_value(self.verdict) == PromptFragmentVerdict.DOWNGRADE.value

    @property
    def content_changed(self) -> bool:
        return bool(self.sha256_before and self.sha256_after and self.sha256_before != self.sha256_after)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_kind": _enum_value(self.source_kind),
            "trust_level": _enum_value(self.trust_level),
            "verdict": _enum_value(self.verdict),
            "sanitized_content": self.sanitized_content,
            "origin_path": self.origin_path,
            "origin_id": self.origin_id,
            "sha256_before": self.sha256_before,
            "sha256_after": self.sha256_after,
            "blocked": self.blocked,
            "downgraded": self.downgraded,
            "content_changed": self.content_changed,
            "annotations": list(self.annotations or []),
            "actions_taken": [_enum_value(item) for item in self.actions_taken],
            "findings": [item.to_dict() for item in self.findings],
        }


@dataclass(frozen=True)
class PromptScanReport:
    policy_version: str
    fragment_count: int
    findings: List[PromptInjectionFinding] = field(default_factory=list)
    sanitized_fragments: List[SanitizedPromptFragment] = field(default_factory=list)
    dropped_fragments: List[SanitizedPromptFragment] = field(default_factory=list)
    summary: str = ""

    @property
    def blocked_fragment_count(self) -> int:
        return len(self.dropped_fragments)

    @property
    def downgraded_fragment_count(self) -> int:
        return sum(1 for item in self.sanitized_fragments if item.downgraded)

    @property
    def allowed_fragment_count(self) -> int:
        return sum(1 for item in self.sanitized_fragments if not item.downgraded)

    @property
    def all_fragments(self) -> List[SanitizedPromptFragment]:
        return list(self.sanitized_fragments) + list(self.dropped_fragments)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "fragment_count": self.fragment_count,
            "blocked_fragment_count": self.blocked_fragment_count,
            "downgraded_fragment_count": self.downgraded_fragment_count,
            "allowed_fragment_count": self.allowed_fragment_count,
            "summary": self.summary,
            "findings": [item.to_dict() for item in self.findings],
            "sanitized_fragments": [item.to_dict() for item in self.sanitized_fragments],
            "dropped_fragments": [item.to_dict() for item in self.dropped_fragments],
        }


def _optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _enum_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, Enum):
        return str(value.value)
    text = str(value).strip()
    return text or None
