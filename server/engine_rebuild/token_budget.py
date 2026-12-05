"""
Rebuild Engine -- Token Budget Tracking
========================================
Manages output-token budgets for extended generation sessions.  The user
requests a target output volume (e.g. "+500k", "spend 2M tokens") and the
agent loop consults this module each turn to decide whether to auto-continue.

All state is immutable -- callers receive new ``TokenBudget`` instances
after each update, keeping the pipeline free of shared mutable state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from server.engine_rebuild.stream_events import TurnResult


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TokenBudget:
    """Immutable snapshot of a token-output budget."""

    target_tokens: int
    current_output: int = 0
    active: bool = True


class BudgetStatus(Enum):
    """Discrete states a budget can occupy."""

    UNDER = "under"
    NEAR_LIMIT = "near_limit"
    EXCEEDED = "exceeded"
    INACTIVE = "inactive"


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

# Matches patterns like "+500k", "spend 2M tokens", "use 50000 tokens",
# "budget 1.5m".  Captures the numeric part and optional k/m suffix.
_BUDGET_PATTERN = re.compile(
    r"(?:^|\s)"                       # start or whitespace
    r"(?:\+|(?:spend|use|budget)\s+)"  # prefix: '+' or keyword
    r"(\d+(?:\.\d+)?)"                # capture: number (int or decimal)
    r"\s*"                            # optional whitespace
    r"([kKmM])?"                      # capture: optional multiplier
    r"(?:\s*tokens?)?"                # optional trailing "token(s)"
    r"(?:\s|$)",                       # end or whitespace
    re.IGNORECASE,
)

_MULTIPLIERS = {"k": 1_000, "m": 1_000_000}


def parse_token_target(text: str) -> int | None:
    """Extract a token budget from natural-language input.

    Returns the parsed integer target, or ``None`` if *text* contains
    no recognisable budget directive.
    """
    match = _BUDGET_PATTERN.search(text)
    if match is None:
        return None

    raw_number = float(match.group(1))
    suffix = match.group(2)

    if suffix is not None:
        raw_number *= _MULTIPLIERS[suffix.lower()]

    result = int(raw_number)
    return result if result > 0 else None


# ---------------------------------------------------------------------------
# Budget operations
# ---------------------------------------------------------------------------

def update_budget(budget: TokenBudget, turn_result: TurnResult) -> TokenBudget:
    """Return a new budget with *turn_result*'s output tokens accumulated.

    Automatically deactivates the budget when the target is reached.
    """
    new_output = budget.current_output + turn_result.output_tokens
    still_active = budget.active and new_output < budget.target_tokens
    return TokenBudget(
        target_tokens=budget.target_tokens,
        current_output=new_output,
        active=still_active,
    )


def check_status(budget: TokenBudget) -> BudgetStatus:
    """Classify the budget into one of four discrete states."""
    if not budget.active:
        return BudgetStatus.INACTIVE
    if budget.current_output >= budget.target_tokens:
        return BudgetStatus.EXCEEDED
    if budget.current_output >= budget.target_tokens * 0.9:
        return BudgetStatus.NEAR_LIMIT
    return BudgetStatus.UNDER


def should_auto_continue(budget: TokenBudget) -> bool:
    """Decide whether the agent loop should request another turn.

    Returns ``True`` when the budget is active and output has not yet
    reached the target threshold.
    """
    if not budget.active:
        return False
    status = check_status(budget)
    return status in (BudgetStatus.UNDER, BudgetStatus.NEAR_LIMIT)


# ---------------------------------------------------------------------------
# Prompt injection
# ---------------------------------------------------------------------------

def format_budget_section(budget: TokenBudget) -> str:
    """Compose a short prompt block informing the model of its output target.

    Returns an empty string when the budget is inactive or already spent.
    """
    if not budget.active or check_status(budget) == BudgetStatus.EXCEEDED:
        return ""

    remaining = budget.target_tokens - budget.current_output
    return (
        f"An output token target of {budget.target_tokens:,} is currently active. "
        f"Progress so far: {budget.current_output:,} of {budget.target_tokens:,} "
        f"tokens produced, with {remaining:,} remaining. "
        f"Continue generating substantive output toward completing this target."
    )
