"""
Phase 14 — Thinking Protocol (System 2 Toggle)

Pure-function module that provides a deterministic thinking mode decision
engine.  Maps a single ``thinking_mode`` agent-config knob to provider-
specific flags consumed by ``LLMBridge.call_llm``.

Invariant A: Single knob — ``thinking_mode`` is the only user-facing setting.
Invariant B: Deterministic — AUTO triggers depend only on static context
             signals (force_tool_use, user_message keywords, active_file).
Invariant C: Safe defaults — missing ``thinking_mode`` → ``None`` (legacy
             passthrough; existing ``agent_params`` flags honoured as-is).
Invariant D: Request-scoped — ``ThinkingDecision`` is attached to the
             ``LLMRequest`` object; ``agent_params`` is NEVER mutated.
Invariant E: Non-fatal — all call-site usage is wrapped in try/except.
Invariant F: Offline — zero I/O, zero network, zero heavy imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Literal, Optional, Any

# ─────────────────────────────────────────────────────────────────────
# Types
# ─────────────────────────────────────────────────────────────────────

ThinkingMode = Literal["off", "auto", "on"]

_VALID_MODES = frozenset({"off", "auto", "on"})


@dataclass(frozen=True)
class ThinkingPolicy:
    """Immutable policy container read from agent configuration."""
    mode: ThinkingMode = "off"


@dataclass(frozen=True)
class ThinkingDecision:
    """
    Immutable result of ``decide_thinking()``.

    Consumed by ``call_llm()`` to set request-scoped provider flags:
      - ``enabled``  → Gemini ``thinking_enabled``, Claude ``extended_thinking_enabled``
      - ``reasoning_effort`` → OpenAI / XAI ``reasoning_effort`` (optional)
    """
    enabled: bool
    reason: str
    reasoning_effort: Optional[str] = None


# ─────────────────────────────────────────────────────────────────────
# AUTO-mode complexity keywords  (deterministic, no regex)
#
# These are checked via ``keyword in message_lower``.  Each keyword
# ends with a space or hyphen to avoid false positives on substrings
# (e.g. "fix " won't match "prefix").
# ─────────────────────────────────────────────────────────────────────

_COMPLEXITY_KEYWORDS: tuple[str, ...] = (
    "fix ",
    "debug ",
    "refactor ",
    "implement ",
    "rewrite ",
    "optimize ",
    "migrate ",
    "restructure ",
    "redesign ",
    "architect ",
    "multi-step",
    "multi step",
    "bug ",
    "error ",
    "crash ",
    "broken ",
)


# ─────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────

def resolve_thinking_mode(agent_params: Dict[str, Any]) -> Optional[ThinkingMode]:
    """
    Extract ``thinking_mode`` from agent parameters.

    Returns
    -------
    ThinkingMode | None
        The validated mode string, or ``None`` if the key is absent or
        invalid (legacy passthrough — existing provider flags honoured).
    """
    raw = agent_params.get("thinking_mode")
    if raw is None:
        return None
    mode_str = str(raw).strip().lower()
    if mode_str in _VALID_MODES:
        return mode_str  # type: ignore[return-value]
    return None


def decide_thinking(
    *,
    policy: ThinkingPolicy,
    user_message: str,
    active_file: Optional[str],
    force_tool_use: bool,
) -> ThinkingDecision:
    """
    Deterministic thinking toggle.

    Parameters
    ----------
    policy
        The ``ThinkingPolicy`` derived from agent config.
    user_message
        The current user prompt text.
    active_file
        Path of the file currently open in the IDE, or ``None``.
    force_tool_use
        Whether the loop determined edit-intent + active-file (Phase 41).

    Returns
    -------
    ThinkingDecision
        ``enabled=True/False`` with a human-readable ``reason``.

    Decision matrix (mode → result):

    - ``off``  → always disabled
    - ``on``   → always enabled
    - ``auto`` → enabled when complexity signals are present:
        1. ``force_tool_use`` is True (edit-intent + active file, per Phase 41)
        2. ``active_file`` is set AND ``user_message`` contains a complexity keyword
        3. Otherwise → disabled
    """
    mode = policy.mode

    # ── OFF ──────────────────────────────────────────────────────
    if mode == "off":
        return ThinkingDecision(
            enabled=False,
            reason="thinking_mode=off",
        )

    # ── ON ───────────────────────────────────────────────────────
    if mode == "on":
        return ThinkingDecision(
            enabled=True,
            reason="thinking_mode=on (always enabled)",
        )

    # ── AUTO ─────────────────────────────────────────────────────
    # Trigger 1: force_tool_use already validated by Phase 41
    # (requires BOTH active file AND edit-intent keywords)
    if force_tool_use:
        return ThinkingDecision(
            enabled=True,
            reason="auto: force_tool_use=True (edit-intent + active file)",
        )

    # Trigger 2: active file + complexity keyword in message
    if active_file:
        msg_lower = user_message.lower()
        for kw in _COMPLEXITY_KEYWORDS:
            if kw in msg_lower:
                return ThinkingDecision(
                    enabled=True,
                    reason=f"auto: complexity keyword '{kw.strip()}' + active_file",
                )

    # No triggers matched
    return ThinkingDecision(
        enabled=False,
        reason="auto: no complexity signals detected",
    )
