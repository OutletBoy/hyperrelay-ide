"""
Rebuild Engine -- Turn Completion Evaluation
=============================================
Encapsulates the decision logic for whether the multi-turn agent loop
should continue after a turn finishes.  Each evaluation produces an
immutable ``LoopVerdict`` describing the next action and its rationale.

Pure logic module -- no I/O, no side effects, no heuristics.
Decisions are driven exclusively by structured signals from the turn
result and token budget state.
"""

from __future__ import annotations

from dataclasses import dataclass

from server.engine_rebuild.stream_events import TurnResult
from server.engine_rebuild.token_budget import TokenBudget, should_auto_continue


# ---------------------------------------------------------------------------
# Verdict -- the loop's next-action descriptor
# ---------------------------------------------------------------------------

# Allowed next_action values (not an enum -- kept as plain strings for
# lightweight serialization and SSE compatibility).
ACTION_AUTO_CONTINUE = "auto_continue"
ACTION_TOOL_USE = "tool_use"
ACTION_DONE = "done"
ACTION_ERROR = "error"
ACTION_MAX_TURNS = "max_turns"
ACTION_REFUSED = "refused"
ACTION_POOL_PAUSED = "pool_paused"


@dataclass(frozen=True)
class LoopVerdict:
    """Immutable decision on whether the agent loop should continue.

    Attributes:
        should_continue:  True only when the loop must iterate again
                          without caller intervention (auto-continue).
        reason:           Human-readable explanation for the decision.
        next_action:      Machine-readable action tag -- one of the
                          ``ACTION_*`` constants defined above.
    """

    should_continue: bool
    reason: str
    next_action: str


# ---------------------------------------------------------------------------
# Public evaluator
# ---------------------------------------------------------------------------

def evaluate_turn_result(
    result: TurnResult,
    turn_count: int,
    max_turns: int,
    token_budget: TokenBudget | None,
) -> LoopVerdict:
    """Determine the next action after a model turn completes.

    Decision priority (first match wins):
      1. Error stop  -- the turn ended with an error signal.
      1b. Refusal    -- the provider declined; terminal, never retried.
      1c. Pool paused -- every key of the reply's pool rests; terminal.
      2. Safety cap  -- ``turn_count`` has reached ``max_turns``.
      3. Tool use    -- the model requested tool invocations; the caller
                        must execute them and re-enter the loop.
      4. Budget gate -- an active token budget still has headroom and
                        ``should_auto_continue`` approves another turn.
      5. Normal end  -- no continuation signals present.

    No keyword heuristics or speculative "is the model done?" guessing.
    Only structured API signals and budget arithmetic drive the outcome.
    """

    # 1 -- Error
    if result.stop_reason == "error":
        return LoopVerdict(
            should_continue=False,
            reason="Turn terminated with an error",
            next_action=ACTION_ERROR,
        )

    # 1b -- Refusal (opus55bridge-d): the provider declined. Terminal, and
    # never auto-continued -- a retry is the person's choice, not the loop's.
    if result.stop_reason == "refusal":
        return LoopVerdict(
            should_continue=False,
            reason="The provider declined the request",
            next_action=ACTION_REFUSED,
        )

    # 1c -- Every key resting (keypool-c1c): the reply ended finished on the
    # keys-paused card. Terminal before the budget step, so a token budget
    # never sends it again by itself; going on is the person's choice.
    if result.stop_reason == "pool_paused":
        return LoopVerdict(
            should_continue=False,
            reason="Every key of the reply's key pool is resting",
            next_action=ACTION_POOL_PAUSED,
        )

    # 2 -- Safety cap
    if turn_count >= max_turns:
        return LoopVerdict(
            should_continue=False,
            reason=f"Reached the {max_turns}-turn safety limit",
            next_action=ACTION_MAX_TURNS,
        )

    # 3 -- Tool use
    if result.stop_reason == "tool_use":
        return LoopVerdict(
            should_continue=False,
            reason="Model requested tool invocations",
            next_action=ACTION_TOOL_USE,
        )

    # 4 -- Budget-driven auto-continue
    if token_budget is not None and should_auto_continue(token_budget):
        return LoopVerdict(
            should_continue=True,
            reason="Token budget still has headroom; continuing automatically",
            next_action=ACTION_AUTO_CONTINUE,
        )

    # 5 -- Normal completion
    return LoopVerdict(
        should_continue=False,
        reason="Model signaled end of turn",
        next_action=ACTION_DONE,
    )
