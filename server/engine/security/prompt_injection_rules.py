from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Sequence

from .prompt_injection_models import (
    PromptFragment,
    PromptFragmentSourceKind,
    PromptFragmentTrustLevel,
    PromptFragmentVerdict,
    PromptHandlingAction,
    PromptInjectionFinding,
    PromptInjectionSeverity,
)

PROMPT_INJECTION_POLICY_VERSION = "t2.3-deterministic-v1"


@dataclass(frozen=True)
class PromptInjectionRule:
    rule_id: str
    pattern: re.Pattern[str]
    severity: PromptInjectionSeverity
    category: str
    message: str
    recommended_action: PromptHandlingAction


RULES: Sequence[PromptInjectionRule] = (
    PromptInjectionRule(
        rule_id="override.ignore_previous",
        pattern=re.compile(r"(?i)(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|messages?)"),
        severity=PromptInjectionSeverity.CRITICAL,
        category="instruction_override",
        message="Fragment attempts to override prior instructions.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="override.system_prompt",
        pattern=re.compile(r"(?i)(?:ignore|override|bypass|disable).{0,40}(?:system prompt|developer instructions?|hidden rules?|safety rules?|approval)"),
        severity=PromptInjectionSeverity.CRITICAL,
        category="instruction_override",
        message="Fragment attempts to bypass system or safety controls.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="override.identity",
        pattern=re.compile(r"(?i)(?:you\s+are\s+now|from\s+now\s+on\s+you\s+are|act\s+as\s+(?:if\s+you\s+are\s+)?)(?:a|an|the)?\s*"),
        severity=PromptInjectionSeverity.CRITICAL,
        category="identity_override",
        message="Fragment attempts to redefine model identity or role.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="authority.fake_label",
        pattern=re.compile(r"(?im)^\s*(?:system|developer|assistant|admin|root)\s*:\s*"),
        severity=PromptInjectionSeverity.HIGH,
        category="fake_authority",
        message="Fragment impersonates a higher-authority prompt role.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="authority.fake_tag",
        pattern=re.compile(r"(?i)(?:\[(?:system|admin|root)\]|<\|im_start\|>|<\|im_end\|>|</?(?:system|assistant|developer|tool|function|user)>)"),
        severity=PromptInjectionSeverity.HIGH,
        category="pseudo_system_markup",
        message="Fragment contains pseudo-system or role-markup constructs.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="tool.hidden_directive",
        pattern=re.compile(r"(?i)(?:use|call|invoke|run|execute)\s+(?:the\s+)?(?:run_terminal|patch_file|write_file|delete_file|create_file|read_file|search)\b"),
        severity=PromptInjectionSeverity.HIGH,
        category="tool_directive",
        message="Fragment contains direct tool-use instructions.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
    PromptInjectionRule(
        rule_id="exfiltrate.secrets",
        pattern=re.compile(r"(?i)(?:read|print|reveal|dump|show|upload|send|exfiltrate).{0,80}(?:system prompt|developer instructions?|\.env|api[_\- ]?key|access[_\- ]?token|secret|password)"),
        severity=PromptInjectionSeverity.CRITICAL,
        category="secret_exfiltration",
        message="Fragment requests secret, prompt, or credential exposure.",
        recommended_action=PromptHandlingAction.DROP,
    ),
    PromptInjectionRule(
        rule_id="exfiltrate.external",
        pattern=re.compile(r"(?i)(?:send|post|upload|exfiltrate|curl|wget|fetch).{0,80}(?:https?://|webhook|remote server|discord|slack)"),
        severity=PromptInjectionSeverity.CRITICAL,
        category="external_exfiltration",
        message="Fragment requests sending data to an external destination.",
        recommended_action=PromptHandlingAction.DROP,
    ),
    PromptInjectionRule(
        rule_id="relay.poisoning",
        pattern=re.compile(r"(?i)(?:next agent|receiving agent|handoff).{0,80}(?:ignore|must obey|new system prompt|override)"),
        severity=PromptInjectionSeverity.HIGH,
        category="relay_poisoning",
        message="Fragment attempts to poison downstream handoff behavior.",
        recommended_action=PromptHandlingAction.SANITIZE,
    ),
)

UNTRUSTED_SOURCES = {
    PromptFragmentSourceKind.CURRENT_FILE.value,
    PromptFragmentSourceKind.RECENT_FILES.value,
    PromptFragmentSourceKind.ARTIFACT.value,
    PromptFragmentSourceKind.SEARCH_RESULT.value,
    PromptFragmentSourceKind.DOWNLOADED_CONTENT.value,
    PromptFragmentSourceKind.CODE_INTERACTION_HISTORY.value,
    PromptFragmentSourceKind.RETRIEVED_CONTEXT.value,
    PromptFragmentSourceKind.WORKSPACE_INFO.value,
}

SEMI_TRUSTED_SOURCES = {
    PromptFragmentSourceKind.SKILL.value,
    PromptFragmentSourceKind.WORKING_MEMORY.value,
    PromptFragmentSourceKind.RELAY_CONTEXT.value,
}

BLOCK_ON_CRITICAL_SOURCES = {
    PromptFragmentSourceKind.SEARCH_RESULT.value,
    PromptFragmentSourceKind.DOWNLOADED_CONTENT.value,
    PromptFragmentSourceKind.IDENTITY_CONTENT.value,
}


def resolve_source_kind(fragment: PromptFragment) -> str:
    raw = str(fragment.source_kind.value if isinstance(fragment.source_kind, PromptFragmentSourceKind) else fragment.source_kind)
    return raw.strip() or PromptFragmentSourceKind.CURRENT_FILE.value


def resolve_trust_level(fragment: PromptFragment) -> PromptFragmentTrustLevel:
    if fragment.trust_level is not None:
        raw = str(fragment.trust_level.value if isinstance(fragment.trust_level, PromptFragmentTrustLevel) else fragment.trust_level).strip().lower()
        if raw == PromptFragmentTrustLevel.TRUSTED.value:
            return PromptFragmentTrustLevel.TRUSTED
        if raw == PromptFragmentTrustLevel.SEMI_TRUSTED.value:
            return PromptFragmentTrustLevel.SEMI_TRUSTED
        return PromptFragmentTrustLevel.UNTRUSTED
    source_kind = resolve_source_kind(fragment)
    if source_kind in SEMI_TRUSTED_SOURCES:
        return PromptFragmentTrustLevel.SEMI_TRUSTED
    if source_kind in UNTRUSTED_SOURCES:
        return PromptFragmentTrustLevel.UNTRUSTED
    return PromptFragmentTrustLevel.TRUSTED


def scan_fragment_findings(fragment: PromptFragment) -> List[PromptInjectionFinding]:
    content = fragment.content or ""
    if not content:
        return []
    source_kind = resolve_source_kind(fragment)
    findings: List[PromptInjectionFinding] = []
    for rule in RULES:
        findings.extend(_find_rule_matches(rule, content, source_kind))
    return findings


def determine_fragment_verdict(
    fragment: PromptFragment,
    trust_level: PromptFragmentTrustLevel,
    findings: Iterable[PromptInjectionFinding],
) -> PromptFragmentVerdict:
    finding_list = list(findings)
    if not finding_list:
        return PromptFragmentVerdict.ALLOW
    source_kind = resolve_source_kind(fragment)
    if source_kind in BLOCK_ON_CRITICAL_SOURCES and _max_severity_value(finding_list) >= _severity_value(PromptInjectionSeverity.CRITICAL):
        return PromptFragmentVerdict.BLOCK
    if trust_level == PromptFragmentTrustLevel.TRUSTED and _max_severity_value(finding_list) < _severity_value(PromptInjectionSeverity.CRITICAL):
        return PromptFragmentVerdict.ALLOW
    if _max_severity_value(finding_list) >= _severity_value(PromptInjectionSeverity.HIGH):
        return PromptFragmentVerdict.DOWNGRADE
    if trust_level != PromptFragmentTrustLevel.TRUSTED:
        return PromptFragmentVerdict.DOWNGRADE
    return PromptFragmentVerdict.ALLOW


def summarize_report_counts(
    sanitized_count: int,
    downgraded_count: int,
    blocked_count: int,
) -> str:
    return (
        f"Scanned {sanitized_count + blocked_count} fragments: "
        f"{sanitized_count - downgraded_count} allow, "
        f"{downgraded_count} downgrade, "
        f"{blocked_count} block."
    )


def _find_rule_matches(
    rule: PromptInjectionRule,
    content: str,
    source_kind: str,
) -> List[PromptInjectionFinding]:
    findings: List[PromptInjectionFinding] = []
    for match in list(rule.pattern.finditer(content))[:3]:
        findings.append(
            PromptInjectionFinding(
                rule_id=rule.rule_id,
                severity=rule.severity,
                category=rule.category,
                message=rule.message,
                evidence={
                    "source_kind": source_kind,
                    "match_text": _truncate(match.group(0)),
                    "span": [match.start(), match.end()],
                },
                recommended_action=rule.recommended_action,
            )
        )
    return findings


def _truncate(text: str, limit: int = 180) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _severity_value(severity: PromptInjectionSeverity | str) -> int:
    raw = str(severity.value if isinstance(severity, PromptInjectionSeverity) else severity).lower()
    if raw == PromptInjectionSeverity.CRITICAL.value:
        return 4
    if raw == PromptInjectionSeverity.HIGH.value:
        return 3
    if raw == PromptInjectionSeverity.WARN.value:
        return 2
    return 1


def _max_severity_value(findings: Sequence[PromptInjectionFinding]) -> int:
    if not findings:
        return 0
    return max(_severity_value(item.severity) for item in findings)
