"""
Phase 13 — Output Budget Reservation (Hard Guardrails)

Enforces a hard maximum input token budget on every LLM request so the model
always has sufficient context window headroom to produce its answer (including
tool calls and thinking tokens).

Formula:
    max_input_tokens = model_context_limit - desired_output_tokens - safety_buffer_tokens

If the computed input exceeds max_input_tokens, chat history messages are
trimmed oldest-first until within budget.  The current user message is NEVER
trimmed.  If trimming cannot resolve the overflow, the system falls back to
the minimal safe set (last message only) and logs a warning.

All functions are pure (no I/O, no side effects) except for logging in the
integration layer (llm_bridge.py).

Cross-phase hooks:
    - Phase 14 (Thinking Protocol): get_desired_output_tokens() returns an
      elevated reservation when thinking_enabled=True.
    - Phase 7 (Token Measurement): Uses estimate_tokens() and get_token_limit()
      from token_counter.py.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from server.engine.token_counter import estimate_tokens, get_token_limit

# ════════════════════════════════════════════════════════════════
# Budget Constants
# ════════════════════════════════════════════════════════════════

# Default output reservation (tokens the model needs to generate its answer).
# 4096 provides adequate headroom for tool calls + text responses.
# For Gemini 1M context this is negligible; for Claude 200K it's ~2%.
DEFAULT_DESIRED_OUTPUT_TOKENS: int = 4096

# When thinking mode is enabled (Phase 14 hook), reserve more for reasoning
# chains that can easily exceed 10K tokens.
THINKING_DESIRED_OUTPUT_TOKENS: int = 16384

# Safety buffer absorbs token-estimation errors.  estimate_tokens() already
# carries a 10% internal buffer; this adds a flat additional cushion for
# ~12% total safety margin.
DEFAULT_SAFETY_BUFFER_TOKENS: int = 512

# Minimum messages to keep even when trimming aggressively.
# (System prompt is separate — this is the conversation-messages floor.)
MIN_MESSAGES_FLOOR: int = 1  # At minimum: the current user message


# ════════════════════════════════════════════════════════════════
# Data Classes
# ════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class OutputBudgetConfig:
    """Immutable configuration for output budget reservation."""
    desired_output_tokens: int = DEFAULT_DESIRED_OUTPUT_TOKENS
    safety_buffer_tokens: int = DEFAULT_SAFETY_BUFFER_TOKENS


@dataclass(frozen=True)
class InputBudgetResult:
    """Immutable result of input budget computation."""
    model_context_limit: int
    desired_output_tokens: int
    safety_buffer_tokens: int
    max_input_tokens: int            # = limit - output - buffer
    system_prompt_tokens: int
    messages_tokens: int
    tools_tokens: int
    total_input_tokens: int          # = system + messages + tools
    headroom: int                    # = max_input - total_input (negative = over budget)
    over_budget: bool
    overflow_tokens: int             # How many tokens over (0 if within budget)


@dataclass
class TrimResult:
    """Result of message trimming."""
    trimmed_messages: List[Dict[str, Any]]
    messages_removed: int
    tokens_before: int
    tokens_after: int
    tokens_saved: int
    fell_back_to_minimal: bool       # True if we had to drop to last-msg-only
    warning: Optional[str] = None


# ════════════════════════════════════════════════════════════════
# Pure Functions
# ════════════════════════════════════════════════════════════════

def compute_input_budget(
    *,
    model: str,
    system_prompt_tokens: int,
    messages_tokens: int,
    tools_tokens: int,
    config: OutputBudgetConfig,
) -> InputBudgetResult:
    """
    Compute the input token budget for a model request.

    Formula:
        max_input = context_limit - desired_output - safety_buffer

    Args:
        model: Model name for context limit lookup.
        system_prompt_tokens: Pre-computed system prompt token count.
        messages_tokens: Pre-computed messages token count.
        tools_tokens: Pre-computed tools token count.
        config: Output budget configuration.

    Returns:
        InputBudgetResult with complete budget analysis.
    """
    limit = get_token_limit(model)
    max_input = limit - config.desired_output_tokens - config.safety_buffer_tokens
    total_input = system_prompt_tokens + messages_tokens + tools_tokens
    headroom = max_input - total_input
    over = total_input > max_input
    overflow = max(0, total_input - max_input)

    return InputBudgetResult(
        model_context_limit=limit,
        desired_output_tokens=config.desired_output_tokens,
        safety_buffer_tokens=config.safety_buffer_tokens,
        max_input_tokens=max_input,
        system_prompt_tokens=system_prompt_tokens,
        messages_tokens=messages_tokens,
        tools_tokens=tools_tokens,
        total_input_tokens=total_input,
        headroom=headroom,
        over_budget=over,
        overflow_tokens=overflow,
    )


def _estimate_messages_tokens(messages: List[Dict[str, Any]]) -> int:
    """Estimate token count for a list of message dicts (JSON-serialized)."""
    import json

    if not messages:
        return 0
    try:
        return estimate_tokens(json.dumps(messages, ensure_ascii=False))
    except (TypeError, ValueError):
        return estimate_tokens(str(messages))


def trim_messages_to_budget(
    messages: List[Dict[str, Any]],
    *,
    max_messages_tokens: int,
    model: str,
) -> TrimResult:
    """
    Deterministically trim messages to fit within a token budget.

    Strategy:
        1. Remove oldest messages first (index 0 = oldest).
        2. ALWAYS preserve the last message (current user prompt).
        3. After each removal, re-estimate tokens.
        4. If still over budget after removing all but last message,
           fall back to minimal set and log warning.

    Args:
        messages: List of message dicts (oldest first, newest last).
        max_messages_tokens: Maximum token budget for messages.
        model: Model name (for logging context only).

    Returns:
        TrimResult with trimmed messages and metrics.
    """
    if not messages:
        return TrimResult(
            trimmed_messages=[],
            messages_removed=0,
            tokens_before=0,
            tokens_after=0,
            tokens_saved=0,
            fell_back_to_minimal=False,
        )

    tokens_before = _estimate_messages_tokens(messages)

    # If already within budget, no trimming needed
    if tokens_before <= max_messages_tokens:
        return TrimResult(
            trimmed_messages=list(messages),
            messages_removed=0,
            tokens_before=tokens_before,
            tokens_after=tokens_before,
            tokens_saved=0,
            fell_back_to_minimal=False,
        )

    # Trim oldest messages first, always preserving the LAST message
    trimmed = list(messages)
    original_count = len(messages)

    while len(trimmed) > MIN_MESSAGES_FLOOR:
        # Remove oldest message (index 0)
        trimmed.pop(0)

        current_tokens = _estimate_messages_tokens(trimmed)

        if current_tokens <= max_messages_tokens:
            return TrimResult(
                trimmed_messages=trimmed,
                messages_removed=original_count - len(trimmed),
                tokens_before=tokens_before,
                tokens_after=current_tokens,
                tokens_saved=tokens_before - current_tokens,
                fell_back_to_minimal=False,
            )

    # Fell back to minimal set (only last message remains)
    tokens_after = _estimate_messages_tokens(trimmed)

    return TrimResult(
        trimmed_messages=trimmed,
        messages_removed=original_count - len(trimmed),
        tokens_before=tokens_before,
        tokens_after=tokens_after,
        tokens_saved=tokens_before - tokens_after,
        fell_back_to_minimal=True,
        warning=(
            f"Fell back to minimal message set ({len(trimmed)} msg). "
            f"Still {tokens_after} tokens (budget: {max_messages_tokens})."
        ),
    )


def get_desired_output_tokens(
    *,
    model: str,
    thinking_enabled: bool = False,
) -> int:
    """
    Get the desired output token reservation for a model.

    Phase 14 hook: When thinking is enabled, the model needs significantly
    more output capacity for internal reasoning chains.

    Args:
        model: Model name (reserved for future per-model overrides).
        thinking_enabled: Whether thinking/reasoning mode is active.

    Returns:
        Number of tokens to reserve for output.
    """
    if thinking_enabled:
        return THINKING_DESIRED_OUTPUT_TOKENS
    return DEFAULT_DESIRED_OUTPUT_TOKENS
