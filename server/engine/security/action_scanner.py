from __future__ import annotations

from .action_rules import evaluate_deterministic
from .audit_store import ActionScannerAuditStore
from .models import (
    ActionFinding,
    ActionFindingSeverity,
    ActionScanDecision,
    ActionScanRequest,
    ActionScanVerdict,
)
from .policy import ActionScannerPolicy, default_action_scanner_policy


class ActionScanner:
    def __init__(self, relay_dir: str, policy: ActionScannerPolicy | None = None):
        self.policy = policy or default_action_scanner_policy()
        self.audit_store = ActionScannerAuditStore(relay_dir)

    def evaluate(self, request: ActionScanRequest) -> ActionScanVerdict:
        try:
            verdict = evaluate_deterministic(request, self.policy)
        except Exception as exc:
            verdict = ActionScanVerdict(
                decision=ActionScanDecision.REQUIRE_MANUAL,
                reason_summary=f"Manual review required: scanner failed closed ({exc}).",
                findings=[
                    ActionFinding(
                        rule_id="scanner.exception",
                        severity=ActionFindingSeverity.HIGH,
                        category="scanner_error",
                        message="Action scanner raised an exception and fell back to manual review.",
                        evidence={"error": str(exc)},
                    )
                ],
                display_warning=True,
            )

        audit_id = None
        try:
            audit_id = self.audit_store.append(request, verdict, policy_version=self.policy.version)
        except Exception:
            audit_id = None
        return verdict.with_audit_id(audit_id)

    def evaluate_payload(self, payload: dict) -> ActionScanVerdict:
        return self.evaluate(ActionScanRequest.from_dict(payload))
