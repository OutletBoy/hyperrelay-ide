"""
Circuit Breaker — Centralized Loop + Stall Detection (Phase 11)

Provider-agnostic, pure-function decision engine that detects:
  - Repeated tool signatures (L1: per-cycle, L2: global)
  - Repeating workflow patterns (L3: A→B→A→B cycles)
  - Stall conditions (no progress over N consecutive tool proposals)

All detection logic is deterministic — given identical state and input,
the output is always the same. No IO, no side effects beyond state mutation.

Usage:
    from server.engine.circuit_breaker import (
        CircuitBreakerConfig, ToolLoopState, evaluate_tool_proposal,
    )

    config = CircuitBreakerConfig()
    state = ToolLoopState()

    decision = evaluate_tool_proposal(
        state=state,
        signature="read_file:{...}",
        tool_name="read_file",
        is_read_tool=True,
        total_completed_ops=5,
        config=config,
    )

    if decision.triggered:
        # Stop tool execution, finalize response
        print(decision.trigger.reason, decision.trigger.message)
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Literal, Tuple


# ════════════════════════════════════════════════════════════════════════════
# TYPE DEFINITIONS
# ════════════════════════════════════════════════════════════════════════════

CircuitBreakerReason = Literal[
    "repeated_tool_signature",      # Same tool+params called too many times (L1)
    "repeating_workflow_pattern",    # A→B→A→B cycle detected (L3)
    "excessive_global_repeats",     # Global call count exceeded threshold (L2)
    "stall_no_progress",            # No new completed operations over N tool calls
]


# ════════════════════════════════════════════════════════════════════════════
# IMMUTABLE TRIGGER RECORD
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CircuitBreakerTrigger:
    """Immutable record of WHY the breaker fired."""
    reason: CircuitBreakerReason
    message: str                              # Human-readable explanation
    tool_name: str = ""                       # Tool that would have been called
    tool_signature: Optional[str] = None      # Full signature string
    repeat_count: Optional[int] = None        # Per-cycle count at trigger time
    global_repeat_count: Optional[int] = None # Cross-cycle count at trigger time
    workflow_tail: Optional[Tuple[str, ...]] = None  # Last N signatures for context


# ════════════════════════════════════════════════════════════════════════════
# DECISION OUTPUT
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CircuitBreakerDecision:
    """The breaker's verdict on a proposed tool call."""
    triggered: bool
    trigger: Optional[CircuitBreakerTrigger] = None
    inject_warning: bool = False              # True if global > warning_threshold
    warning_message: Optional[str] = None     # System note to inject into context


# ════════════════════════════════════════════════════════════════════════════
# CONFIGURATION (all thresholds in one place)
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class CircuitBreakerConfig:
    """
    All circuit breaker thresholds. Tunable without editing loop.py.

    Defaults match the pre-Phase 11 hardcoded values in AgentLoop.__init__
    to guarantee behavioral parity.
    """
    # ── Mode flag ──
    # BUG-15.4: When True, L1 (per-cycle) and L2 (global) count-based checks
    # are DISABLED. Only behavioral detection (L3 pattern loop, stall) remains.
    # Matches Windsurf/Antigravity: no per-tool numeric caps, only behavioral
    # loop detection (exact same tool + exact same args repeated N times).
    disable_count_limits: bool = False

    # ── Per-cycle (L1) — skipped when disable_count_limits=True ──
    max_repeated_tool_calls: int = 1
    max_repeated_read_tools: int = 10

    # ── Global (L2) — skipped when disable_count_limits=True ──
    max_global_tool_calls: int = 3
    max_global_read_tools: int = 20
    global_warning_threshold: int = 2      # Inject system note above this count

    # ── Pattern (L3) ──
    pattern_cycle_threshold: int = 2       # N full pattern cycles before trigger
    min_pattern_length: int = 2            # Shortest pattern to detect (e.g., A→B)
    max_workflow_length: int = 12          # Rolling window of recent signatures

    # ── Stall (NEW in Phase 11) ──
    stall_threshold: int = 6              # N tool calls with no progress → trigger
    stall_lookback: int = 3               # Only trigger if sig in last N recent sigs

    # ── Read-tool exemption list ──
    read_tools: Tuple[str, ...] = (
        "read_file", "search", "list_files", "ls", "grep_search",
    )


# ════════════════════════════════════════════════════════════════════════════
# MUTABLE TRACKING STATE
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class ToolLoopState:
    """
    Mutable tracking state for loop/stall detection.

    Owned by AgentLoop, mutated by evaluate_tool_proposal().
    """
    # Per-cycle repetition (cleared each thinking cycle)
    per_cycle_counts: Dict[str, int] = field(default_factory=dict)
    # Cross-cycle repetition (persists across thinking cycles)
    global_counts: Dict[str, int] = field(default_factory=dict)
    # Ordered tool signature sequence for pattern detection
    workflow_sequence: List[str] = field(default_factory=list)
    # Stall tracking
    last_progress_snapshot: int = 0        # sum of completed ops at last check
    stall_counter: int = 0                 # consecutive calls with no progress
    recent_signatures: List[str] = field(default_factory=list)  # last N sigs

    def reset_cycle(self) -> None:
        """Called at the start of each thinking cycle."""
        self.per_cycle_counts.clear()

    def reset_all(self) -> None:
        """Called at the start of each new user request."""
        self.per_cycle_counts.clear()
        self.global_counts.clear()
        self.workflow_sequence.clear()
        self.stall_counter = 0
        self.last_progress_snapshot = 0
        self.recent_signatures.clear()


# ════════════════════════════════════════════════════════════════════════════
# PATTERN LOOP DETECTION (extracted from AgentLoop._detect_pattern_loop)
# ════════════════════════════════════════════════════════════════════════════

def detect_pattern_loop(
    workflow_sequence: List[str],
    new_signature: str,
    config: CircuitBreakerConfig,
) -> bool:
    """
    Check if new_signature would complete a repeating workflow pattern.

    Requires N FULL pattern cycles (config.pattern_cycle_threshold) before
    flagging as a loop. This allows verification and iterative workflows
    while catching true loops.

    Example (loop detected after 2 cycles with default config):
    - Sequence: [read:a, write:b] × 2 times
    - New tool: read:a (would start 3rd cycle)
    - Result: LOOP detected

    Example (NOT a loop):
    - Sequence: [read:a, write:b] × 1 time
    - New tool: read:a (only 1 cycle, could be iterative refinement)
    - Result: OK, allow to proceed

    NOTE: This function does NOT mutate workflow_sequence. The caller
    (evaluate_tool_proposal) handles appending and trimming.

    Returns True if a pattern loop is detected.
    """
    threshold = config.pattern_cycle_threshold

    # Try different pattern lengths (2, 3, 4 tools, etc.)
    max_pattern_len = min(4, len(workflow_sequence) // threshold + 1)
    for pattern_len in range(config.min_pattern_length, max_pattern_len):
        # Need at least N full cycles to confirm it's truly looping
        min_history_needed = pattern_len * threshold

        if len(workflow_sequence) < min_history_needed:
            continue  # Not enough history for this pattern length

        # Extract the last N cycles
        cycles = []
        for i in range(threshold):
            start_idx = -(pattern_len * (i + 1))
            end_idx = -(pattern_len * i) if i > 0 else None
            cycle = workflow_sequence[start_idx:end_idx]
            cycles.append(cycle)

        # Check if ALL cycles match EXACTLY (same tools, same params)
        if len(set(tuple(c) for c in cycles)) == 1:
            # All cycles identical! Check if new tool would start next cycle
            if new_signature == cycles[0][0]:
                return True

    return False


# ════════════════════════════════════════════════════════════════════════════
# CENTRAL DECISION ENGINE
# ════════════════════════════════════════════════════════════════════════════

def evaluate_tool_proposal(
    state: ToolLoopState,
    signature: str,
    tool_name: str,
    is_read_tool: bool,
    total_completed_ops: int,
    config: CircuitBreakerConfig = None,
) -> CircuitBreakerDecision:
    """
    Pure-function decision engine for circuit breaking.

    Given the current loop state and a proposed tool call, returns a
    CircuitBreakerDecision indicating whether to block the call.

    Side effect: mutates `state` counts. The caller owns the state object.

    Args:
        state: Mutable tracking state (counts, sequences, stall counter).
        signature: Tool signature string from _get_tool_signature().
        tool_name: Raw tool name (e.g., "read_file").
        is_read_tool: Whether this tool qualifies for read-tool leniency.
        total_completed_ops: Sum of all completed operations (progress signal).
        config: Thresholds. Defaults to CircuitBreakerConfig() if None.

    Returns:
        CircuitBreakerDecision with triggered=True if the call should be blocked.
    """
    if config is None:
        config = CircuitBreakerConfig()

    # ── Step 1: Increment counters ──
    state.per_cycle_counts[signature] = state.per_cycle_counts.get(signature, 0) + 1
    repeat_count = state.per_cycle_counts[signature]

    state.global_counts[signature] = state.global_counts.get(signature, 0) + 1
    global_repeat_count = state.global_counts[signature]

    # ── Step 2: Determine thresholds based on read-tool leniency ──
    max_repeats = config.max_repeated_read_tools if is_read_tool else config.max_repeated_tool_calls
    max_global = config.max_global_read_tools if is_read_tool else config.max_global_tool_calls

    # ── Step 3: L1 — Per-cycle repetition check ──
    # BUG-15.4: Skipped when disable_count_limits=True (Auto/Heartbeat mode).
    # Windsurf/Antigravity have no per-tool numeric caps.
    if not config.disable_count_limits and repeat_count > max_repeats:
        trigger = CircuitBreakerTrigger(
            reason="repeated_tool_signature",
            message=(
                f"Tool '{tool_name}' proposed {repeat_count} times with the same "
                f"parameters in this cycle (limit: {max_repeats})."
            ),
            tool_name=tool_name,
            tool_signature=signature,
            repeat_count=repeat_count,
            global_repeat_count=global_repeat_count,
        )
        _update_sequence(state, signature, config)
        return CircuitBreakerDecision(triggered=True, trigger=trigger)

    # ── Step 4: L2 — Global repetition check ──
    # BUG-15.4: Skipped when disable_count_limits=True (Auto/Heartbeat mode).
    if not config.disable_count_limits and global_repeat_count > max_global:
        trigger = CircuitBreakerTrigger(
            reason="excessive_global_repeats",
            message=(
                f"Tool '{tool_name}' called {global_repeat_count} times globally "
                f"across all cycles (limit: {max_global})."
            ),
            tool_name=tool_name,
            tool_signature=signature,
            repeat_count=repeat_count,
            global_repeat_count=global_repeat_count,
        )
        _update_sequence(state, signature, config)
        return CircuitBreakerDecision(triggered=True, trigger=trigger)

    # ── Step 5: L3 — Pattern loop check (exempt read tools) ──
    is_pattern_loop = detect_pattern_loop(
        state.workflow_sequence, signature, config
    )

    if is_pattern_loop and not is_read_tool:
        # Build workflow tail for diagnostic context
        tail_len = min(6, len(state.workflow_sequence))
        workflow_tail = tuple(state.workflow_sequence[-tail_len:]) if tail_len > 0 else ()

        trigger = CircuitBreakerTrigger(
            reason="repeating_workflow_pattern",
            message=(
                f"Detected repeating workflow pattern ending with '{tool_name}'. "
                f"The same sequence of tool calls has repeated "
                f"{config.pattern_cycle_threshold} times."
            ),
            tool_name=tool_name,
            tool_signature=signature,
            repeat_count=repeat_count,
            global_repeat_count=global_repeat_count,
            workflow_tail=workflow_tail,
        )
        _update_sequence(state, signature, config)
        return CircuitBreakerDecision(triggered=True, trigger=trigger)

    # ── Step 6: Stall detection (NEW in Phase 11) ──
    if total_completed_ops == state.last_progress_snapshot:
        # No new completed operations since last check
        state.stall_counter += 1
    else:
        # Progress was made — reset stall counter
        state.stall_counter = 0
        state.last_progress_snapshot = total_completed_ops

    if state.stall_counter >= config.stall_threshold:
        # Only trigger if the proposed signature appears in recent history
        # This avoids killing a brand-new tool call that might make progress
        lookback = state.recent_signatures[-config.stall_lookback:]
        if signature in lookback:
            trigger = CircuitBreakerTrigger(
                reason="stall_no_progress",
                message=(
                    f"No new completed operations after {state.stall_counter} "
                    f"consecutive tool proposals. Tool '{tool_name}' appears to be "
                    f"stuck in a non-productive loop."
                ),
                tool_name=tool_name,
                tool_signature=signature,
                repeat_count=repeat_count,
                global_repeat_count=global_repeat_count,
            )
            _update_sequence(state, signature, config)
            return CircuitBreakerDecision(triggered=True, trigger=trigger)

    # ── Step 7: Update workflow sequence ──
    _update_sequence(state, signature, config)

    # ── Step 8: Warning injection (below trigger threshold) ──
    # BUG-15.4: Skipped when disable_count_limits=True — no count-based warnings.
    inject_warning = False
    warning_message = None
    if not config.disable_count_limits and global_repeat_count > config.global_warning_threshold:
        inject_warning = True
        warning_message = (
            "\n\n[SYSTEM NOTE] You are repeating yourself. You've called this tool "
            f"{global_repeat_count} times already. If your last attempt failed, try a DIFFERENT "
            "strategy. If it succeeded, move to the next step or finish. Do NOT re-read files "
            "you just wrote simply to verify them."
        )

    return CircuitBreakerDecision(
        triggered=False,
        inject_warning=inject_warning,
        warning_message=warning_message,
    )


# ════════════════════════════════════════════════════════════════════════════
# INTERNAL HELPERS
# ════════════════════════════════════════════════════════════════════════════

def _update_sequence(
    state: ToolLoopState,
    signature: str,
    config: CircuitBreakerConfig,
) -> None:
    """Append signature to workflow sequence and recent_signatures, trim to max length."""
    state.workflow_sequence.append(signature)
    if len(state.workflow_sequence) > config.max_workflow_length:
        state.workflow_sequence.pop(0)

    state.recent_signatures.append(signature)
    # Keep recent_signatures slightly larger than stall_lookback for safety
    max_recent = config.stall_lookback + 2
    if len(state.recent_signatures) > max_recent:
        state.recent_signatures.pop(0)
