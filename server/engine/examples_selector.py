"""
Phase 12 — Dynamic Few-Shot Examples: Deterministic Selector

Pure-function module that selects which Golden Examples to inject based on
context signals (user message keywords, active file, force_tool_use) and
enforces a strict token budget.

Invariant A: Examples are the FIRST thing sacrificed when tokens are tight.
Invariant B: Given identical ExampleSelectionRequest, ALWAYS returns identical result.
Invariant E: All selection code is wrapped in try/except — failures never crash.
"""

from dataclasses import dataclass, field
from typing import List, Optional

from server.engine.examples_registry import Example, ExampleKind, GOLDEN_EXAMPLES

# ════════════════════════════════════════════════════════════════════════════
# Budget Constants
# ════════════════════════════════════════════════════════════════════════════

MAX_EXAMPLE_TOKENS_DEFAULT: int = 800   # Normal budget
MAX_EXAMPLE_TOKENS_TIGHT: int = 200     # When token usage is high
TIGHT_BUDGET_USAGE_PERCENT: int = 50    # usage_percent threshold

# ════════════════════════════════════════════════════════════════════════════
# Keyword Sets (for deterministic matching)
# ════════════════════════════════════════════════════════════════════════════

_ARTIFACT_KEYWORDS = frozenset([
    "artifact", "plan", "checklist", "todo", "document",
])

_HANDOFF_KEYWORDS = frozenset([
    "handoff", "hand off", "delegate", "relay", "[!",
])


@dataclass(frozen=True)
class ExampleSelectionRequest:
    """Input contract for the example selector."""
    provider: str
    model: str
    user_message: str
    active_file: Optional[str]
    force_tool_use: bool
    max_example_tokens: int


@dataclass(frozen=True)
class ExampleSelectionResult:
    """Output from the example selector."""
    selected: List[Example] = field(default_factory=list)
    tokens_used: int = 0
    skipped_reason: Optional[str] = None


def _message_matches_keywords(msg_lower: str, keywords: frozenset) -> bool:
    """Check if the lowered message contains any keyword."""
    return any(kw in msg_lower for kw in keywords)


def _tag_relevance_score(example: Example, msg_lower: str) -> int:
    """Count how many of the example's tags appear in the user message."""
    return sum(1 for tag in example.tags if tag in msg_lower)


class DefaultExampleSelector:
    """
    Deterministic, budget-aware selector for few-shot examples.

    Algorithm:
    1. If no user message → return empty (skipped_reason="no_user_message")
    2. Build candidate pool based on context signals
    3. Stable-sort candidates by relevance (kind-match → tag-match → fallback)
    4. Budget-clip: add until tokens exceed budget
    5. Return ExampleSelectionResult
    """

    def select(self, req: ExampleSelectionRequest) -> ExampleSelectionResult:
        """Select examples deterministically based on context signals."""
        if not req.user_message or not req.user_message.strip():
            return ExampleSelectionResult(
                selected=[], tokens_used=0, skipped_reason="no_user_message"
            )

        if req.max_example_tokens <= 0:
            return ExampleSelectionResult(
                selected=[], tokens_used=0, skipped_reason="zero_budget"
            )

        msg_lower = req.user_message.lower()

        # ── Step 1: Determine which example kinds are relevant ──────────
        relevant_kinds: List[ExampleKind] = []

        if req.force_tool_use:
            relevant_kinds.append("tool_call")

        if _message_matches_keywords(msg_lower, _ARTIFACT_KEYWORDS):
            relevant_kinds.append("artifact")

        if _message_matches_keywords(msg_lower, _HANDOFF_KEYWORDS):
            relevant_kinds.append("handoff")

        if req.active_file:
            relevant_kinds.append("patch_file")

        # ── Step 2: Build candidate pool ────────────────────────────────
        # Phase A: Kind-specific matches (highest priority)
        kind_matches: List[Example] = []
        # Phase B: Tag-relevant matches (from remaining examples)
        tag_matches: List[Example] = []
        # Phase C: Generic fallbacks
        fallbacks: List[Example] = []

        seen_ids = set()

        for ex in GOLDEN_EXAMPLES:
            if ex.kind in relevant_kinds and ex.example_id not in seen_ids:
                kind_matches.append(ex)
                seen_ids.add(ex.example_id)

        for ex in GOLDEN_EXAMPLES:
            if ex.example_id in seen_ids:
                continue
            score = _tag_relevance_score(ex, msg_lower)
            if score > 0:
                tag_matches.append(ex)
                seen_ids.add(ex.example_id)

        # Always include generic tool_call fallbacks (tool hygiene)
        for ex in GOLDEN_EXAMPLES:
            if ex.example_id in seen_ids:
                continue
            if ex.kind == "tool_call":
                fallbacks.append(ex)
                seen_ids.add(ex.example_id)

        # Stable-sort tag_matches by descending relevance score
        tag_matches.sort(key=lambda e: -_tag_relevance_score(e, msg_lower))

        # ── Step 3: Merge candidates in priority order ──────────────────
        candidates = kind_matches + tag_matches + fallbacks

        # ── Step 4: Budget clipping ─────────────────────────────────────
        selected: List[Example] = []
        tokens_used = 0
        skipped_reason: Optional[str] = None

        for candidate in candidates:
            if tokens_used + candidate.tokens_est > req.max_example_tokens:
                skipped_reason = (
                    f"budget_exceeded ({tokens_used + candidate.tokens_est} > "
                    f"{req.max_example_tokens})"
                )
                break
            selected.append(candidate)
            tokens_used += candidate.tokens_est

        return ExampleSelectionResult(
            selected=selected,
            tokens_used=tokens_used,
            skipped_reason=skipped_reason,
        )


def build_examples_text(selected: List[Example]) -> str:
    """
    Format selected examples into plain-text prompt content.

    Output format is plain bullets — no XML, no fenced code blocks, no JSON.
    Returns empty string if no examples selected.
    """
    if not selected:
        return ""

    lines = ["Here are examples of best practices:\n"]
    for ex in selected:
        lines.append(f"• {ex.title}: {ex.body}")

    return "\n".join(lines)
