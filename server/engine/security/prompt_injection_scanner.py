from __future__ import annotations

from typing import Iterable, List

from .prompt_injection_models import (
    PromptFragment,
    PromptScanReport,
    SanitizedPromptFragment,
)
from .prompt_injection_rules import (
    PROMPT_INJECTION_POLICY_VERSION,
    determine_fragment_verdict,
    resolve_trust_level,
    scan_fragment_findings,
    summarize_report_counts,
)
from .prompt_sanitizer import build_fail_soft_fragment, sanitize_fragment


class PromptInjectionFirewall:
    def __init__(self, policy_version: str = PROMPT_INJECTION_POLICY_VERSION):
        self.policy_version = policy_version

    def evaluate_fragment(self, fragment: PromptFragment) -> SanitizedPromptFragment:
        try:
            trust_level = resolve_trust_level(fragment)
            findings = scan_fragment_findings(fragment)
            verdict = determine_fragment_verdict(fragment, trust_level, findings)
            return sanitize_fragment(fragment, trust_level, verdict, findings)
        except Exception as exc:
            return build_fail_soft_fragment(fragment, exc)

    def evaluate_fragments(self, fragments: Iterable[PromptFragment]) -> PromptScanReport:
        sanitized_fragments: List[SanitizedPromptFragment] = []
        dropped_fragments: List[SanitizedPromptFragment] = []
        findings = []
        fragment_list = list(fragments)
        for fragment in fragment_list:
            result = self.evaluate_fragment(fragment)
            findings.extend(result.findings)
            if result.blocked:
                dropped_fragments.append(result)
            else:
                sanitized_fragments.append(result)
        summary = summarize_report_counts(
            sanitized_count=len(sanitized_fragments),
            downgraded_count=sum(1 for item in sanitized_fragments if item.downgraded),
            blocked_count=len(dropped_fragments),
        )
        return PromptScanReport(
            policy_version=self.policy_version,
            fragment_count=len(fragment_list),
            findings=findings,
            sanitized_fragments=sanitized_fragments,
            dropped_fragments=dropped_fragments,
            summary=summary,
        )

    def evaluate_payload(self, payload: dict) -> SanitizedPromptFragment:
        return self.evaluate_fragment(PromptFragment.from_dict(payload))

    def evaluate_fragment_payloads(self, payloads: Iterable[dict]) -> PromptScanReport:
        return self.evaluate_fragments(PromptFragment.from_dict(payload) for payload in payloads)
