"""
Phase 8: Prompt Linting Engine

Pure-function lint engine for validating compiled system prompts.
Detects required/forbidden markers, duplication, contradictions, and budget violations.

This module is TEST/VERIFICATION ONLY — it must NEVER be imported in runtime paths.
All functions are pure (no IO, no side effects, no network calls).
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# ════════════════════════════════════════════════════════════════════════════
# CORE TYPES
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class PromptLintIssue:
    """A single lint issue found in a prompt."""
    rule_id: str                    # e.g., "HRLINT-REQ-V2-IDENTITY"
    severity: str                   # "error" | "warning"
    message: str                    # Human-readable description
    evidence: Optional[str] = None  # Snippet showing the problem

    def __str__(self) -> str:
        ev = f" | evidence: {self.evidence!r}" if self.evidence else ""
        return f"[{self.severity.upper()}] {self.rule_id}: {self.message}{ev}"


@dataclass(frozen=True)
class PromptLintResult:
    """Result of linting a prompt."""
    issues: List[PromptLintIssue]

    @property
    def ok(self) -> bool:
        """True if no errors (warnings are acceptable)."""
        return all(i.severity != "error" for i in self.issues)

    @property
    def errors(self) -> List[PromptLintIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> List[PromptLintIssue]:
        return [i for i in self.issues if i.severity == "warning"]


@dataclass(frozen=True)
class OccurrenceRule:
    """A max-occurrence rule: pattern must appear at most max_count times."""
    pattern: str
    max_count: int
    rule_id: str


@dataclass(frozen=True)
class ContradictionPair:
    """Two patterns that must not coexist in the same prompt."""
    pattern_a: str
    pattern_b: str
    rule_id: str


@dataclass(frozen=True)
class PromptLintConfig:
    """Configuration for linting a specific prompt mode."""
    # Required markers: (rule_id, marker_string) pairs
    required_markers: List[Tuple[str, str]]
    # Forbidden markers: (rule_id, marker_string) pairs
    forbidden_markers: List[Tuple[str, str]]
    # Max occurrence rules
    max_occurrences: List[OccurrenceRule]
    # Contradiction pairs
    contradiction_pairs: List[ContradictionPair]
    # Token budget for the prompt
    max_total_tokens: int


# ════════════════════════════════════════════════════════════════════════════
# LINT RULE FUNCTIONS (all pure — operate on prompt string only)
# ════════════════════════════════════════════════════════════════════════════

def _check_required_markers(
    prompt: str,
    markers: List[Tuple[str, str]]
) -> List[PromptLintIssue]:
    """Check that all required markers exist in the prompt."""
    issues = []
    for rule_id, marker in markers:
        if marker not in prompt:
            issues.append(PromptLintIssue(
                rule_id=rule_id,
                severity="error",
                message=f"Required marker not found: {marker!r}",
                evidence=None,
            ))
    return issues


def _check_forbidden_markers(
    prompt: str,
    markers: List[Tuple[str, str]]
) -> List[PromptLintIssue]:
    """Check that no forbidden markers exist in the prompt."""
    issues = []
    for rule_id, marker in markers:
        if marker in prompt:
            # Extract a short evidence snippet around the match
            idx = prompt.index(marker)
            start = max(0, idx - 20)
            end = min(len(prompt), idx + len(marker) + 20)
            snippet = prompt[start:end]
            issues.append(PromptLintIssue(
                rule_id=rule_id,
                severity="error",
                message=f"Forbidden marker found: {marker!r}",
                evidence=snippet,
            ))
    return issues


def _check_max_occurrences(
    prompt: str,
    rules: List[OccurrenceRule]
) -> List[PromptLintIssue]:
    """Check that patterns don't exceed their max occurrence count."""
    issues = []
    for rule in rules:
        count = prompt.count(rule.pattern)
        if count > rule.max_count:
            issues.append(PromptLintIssue(
                rule_id=rule.rule_id,
                severity="error",
                message=f"Pattern {rule.pattern!r} appears {count} times (max: {rule.max_count})",
                evidence=f"count={count}, max={rule.max_count}",
            ))
    return issues


def _check_contradictions(
    prompt: str,
    pairs: List[ContradictionPair]
) -> List[PromptLintIssue]:
    """Check that contradictory pattern pairs don't coexist."""
    issues = []
    for pair in pairs:
        a_present = pair.pattern_a in prompt
        b_present = pair.pattern_b in prompt
        if a_present and b_present:
            issues.append(PromptLintIssue(
                rule_id=pair.rule_id,
                severity="warning",
                message=f"Contradictory patterns coexist: {pair.pattern_a!r} AND {pair.pattern_b!r}",
                evidence=f"Both patterns found in prompt",
            ))
    return issues


def _check_token_budget(
    prompt: str,
    max_tokens: int
) -> List[PromptLintIssue]:
    """Check that the prompt doesn't exceed the token budget."""
    # Import here to keep module-level imports minimal (test-only module)
    from server.engine.token_counter import estimate_tokens

    token_count = estimate_tokens(prompt)
    if token_count > max_tokens:
        return [PromptLintIssue(
            rule_id="HRLINT-BUDGET-TOTAL",
            severity="warning",
            message=f"Prompt exceeds token budget: {token_count} tokens (max: {max_tokens})",
            evidence=f"tokens={token_count}, budget={max_tokens}",
        )]
    return []


# ════════════════════════════════════════════════════════════════════════════
# MAIN LINT FUNCTION
# ════════════════════════════════════════════════════════════════════════════

def lint_prompt(prompt: str, config: PromptLintConfig) -> PromptLintResult:
    """
    Lint a compiled system prompt against a set of rules.

    Pure function — no IO, no side effects (token estimation is CPU-only).

    Args:
        prompt: The compiled system prompt string to lint.
        config: Lint configuration with rules and thresholds.

    Returns:
        PromptLintResult with all detected issues.
    """
    issues: List[PromptLintIssue] = []

    issues.extend(_check_required_markers(prompt, config.required_markers))
    issues.extend(_check_forbidden_markers(prompt, config.forbidden_markers))
    issues.extend(_check_max_occurrences(prompt, config.max_occurrences))
    issues.extend(_check_contradictions(prompt, config.contradiction_pairs))
    issues.extend(_check_token_budget(prompt, config.max_total_tokens))

    return PromptLintResult(issues=issues)


# ════════════════════════════════════════════════════════════════════════════
# PER-MODE LINT CONFIGS (grounded against llm_bridge.py constants)
# ════════════════════════════════════════════════════════════════════════════

# V2 Config — XML hierarchy prompts (active path for all providers)
# Required tags sourced from V2_REQUIRED_TAGS (llm_bridge.py:566-576)
V2_LINT_CONFIG = PromptLintConfig(
    required_markers=[
        ("HRLINT-REQ-V2-IDENTITY", "<identity>"),
        ("HRLINT-REQ-V2-IDENTITY-CLOSE", "</identity>"),
        ("HRLINT-REQ-V2-SAFETY", "<safety_and_policies>"),
        ("HRLINT-REQ-V2-SAFETY-CLOSE", "</safety_and_policies>"),
        ("HRLINT-REQ-V2-CONFIDENTIALITY", "<confidentiality>"),
        ("HRLINT-REQ-V2-CONFIDENTIALITY-CLOSE", "</confidentiality>"),
        ("HRLINT-REQ-V2-ENVIRONMENT", "<environment>"),
        ("HRLINT-REQ-V2-ENVIRONMENT-CLOSE", "</environment>"),
        ("HRLINT-REQ-V2-TOOLCALLING", "<tool_calling>"),
        ("HRLINT-REQ-V2-TOOLCALLING-CLOSE", "</tool_calling>"),
        ("HRLINT-REQ-V2-COMPLETION", "<completion>"),
        ("HRLINT-REQ-V2-COMPLETION-CLOSE", "</completion>"),
        ("HRLINT-REQ-V2-TRUSTEDCONFIG", "<trusted_config>"),
        ("HRLINT-REQ-V2-TRUSTEDCONFIG-CLOSE", "</trusted_config>"),
        ("HRLINT-REQ-V2-UNTRUSTEDCTX", "<untrusted_context>"),
        ("HRLINT-REQ-V2-UNTRUSTEDCTX-CLOSE", "</untrusted_context>"),
        ("HRLINT-REQ-V2-RELAY", "<relay_system>"),
        ("HRLINT-REQ-V2-RELAY-CLOSE", "</relay_system>"),
    ],
    forbidden_markers=[],
    max_occurrences=[
        OccurrenceRule("<identity>", 1, "HRLINT-DUPE-IDENTITY"),
        OccurrenceRule("<tool_calling>", 1, "HRLINT-DUPE-TOOLCALLING"),
        OccurrenceRule("<safety_and_policies>", 1, "HRLINT-DUPE-SAFETY"),
    ],
    contradiction_pairs=[
        ContradictionPair(
            "DO NOT output fenced code blocks",
            "Always output code in fenced blocks",
            "HRLINT-CONTRA-FENCEDCODE",
        ),
    ],
    max_total_tokens=6000,  # BASE_PROMPT_TARGET_TOKENS from Phase 7
)


# V1 Config — Legacy prompt assembly
# Required markers sourced from REQUIRED_SAFETY_BLOCKS (llm_bridge.py:358-364)
V1_LINT_CONFIG = PromptLintConfig(
    required_markers=[
        ("HRLINT-REQ-V1-ENVIRONMENT", "## EXECUTION ENVIRONMENT"),
        ("HRLINT-REQ-V1-CONFIDENTIALITY", "## CONFIDENTIALITY"),
    ],
    forbidden_markers=[],
    max_occurrences=[
        OccurrenceRule("CORE IDENTITY:", 2, "HRLINT-DUPE-V1-IDENTITY"),
    ],
    contradiction_pairs=[
        ContradictionPair(
            "DO NOT output fenced code blocks",
            "Always output code in fenced blocks",
            "HRLINT-CONTRA-FENCEDCODE",
        ),
    ],
    max_total_tokens=8000,  # V1 is typically larger; allow more headroom
)


# V1_SLIM Config — Cleaned up V1 with legacy blocks removed
# Forbidden markers sourced from LEGACY_BLOCK_MARKERS (llm_bridge.py:350-356)
V1_SLIM_LINT_CONFIG = PromptLintConfig(
    required_markers=[
        ("HRLINT-REQ-SLIM-IDENTITY", "<identity>"),
        ("HRLINT-REQ-SLIM-COMMUNICATION", "<communication>"),
    ],
    forbidden_markers=[
        ("HRLINT-FORBIDDEN-SLIM-ASCIIBOX",
         "==================================================\nCORE IDENTITY:"),
        ("HRLINT-FORBIDDEN-SLIM-TELEGRAPHIC",
         "SYSTEM STATUS (Tier 1 Priority)"),
        ("HRLINT-FORBIDDEN-SLIM-INTRORULES",
         "CRITICAL IDENTITY RULES:"),
        ("HRLINT-FORBIDDEN-SLIM-FENCEDCODE",
         "CRITICAL OUTPUT RULE (ENFORCED):"),
    ],
    max_occurrences=[
        OccurrenceRule("<identity>", 1, "HRLINT-DUPE-SLIM-IDENTITY"),
    ],
    contradiction_pairs=[],
    max_total_tokens=6000,  # Slim should be smaller than V1
)
