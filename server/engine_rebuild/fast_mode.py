"""
Rebuild Prompt Engine -- Fast Mode Detection & Runtime Hardening
================================================================
Detects whether accelerated output mode is active for the current session
and enforces runtime safety gates against misuse.

Fast mode increases output generation speed without changing the underlying
model -- the same model powers both standard and fast modes.

Activation:   HYPERRELAY_FAST_MODE env var set to "1"
Suppression:  HYPERRELAY_DISABLE_FAST_MODE env var set to "1" (takes priority)

Runtime hardening (SB-3.37):
  Model gate -- the accelerated-output header is only emitted for Claude
  model families that accept the fast-mode beta header.  Non-Claude model
  IDs (incorrectly routed) are blocked here as a secondary safety layer
  even though HeaderContext.provider already guards the Anthropic path.

  Cooldown state machine -- after Anthropic returns a 429 rejecting the
  fast-mode header, the module enters a cooldown window.  During cooldown,
  is_fast_mode_active() returns False regardless of env-var state, so
  subsequent requests omit the header without operator intervention.
  Callers trigger the cooldown via notify_fast_mode_rejected().

  The cooldown is process-scoped (Option A architecture).  A future
  ADV-T9 session-scoped state machine can absorb or replace this module
  without changing the caller contract.

Dependencies: os, time (stdlib only).
"""

from __future__ import annotations

import os
import time


# ---------------------------------------------------------------------------
# Environment variable names
# ---------------------------------------------------------------------------

_ACTIVATION_VAR: str = "HYPERRELAY_FAST_MODE"
_SUPPRESSION_VAR: str = "HYPERRELAY_DISABLE_FAST_MODE"


# ---------------------------------------------------------------------------
# Model gate
# ---------------------------------------------------------------------------
# Fast mode is an Anthropic beta feature.  Only model IDs belonging to the
# Claude family should carry the header.  The secondary gate here prevents
# the header from being emitted on non-Claude model IDs that might be
# incorrectly threaded through an Anthropic route in future provider work.
#
# Rationale for "all claude-* prefixes" rather than a narrow allowlist:
# Anthropic's current beta-headers documentation (fetched 2026-04-24 from
# platform.claude.com/docs/en/api/beta-headers) does not publish a
# per-model restriction for fast-mode-2026-02-01.  The models overview
# (fetched 2026-04-24 from platform.claude.com/docs/en/docs/about-claude/
# models/overview) contains no fast-mode capability column.  Absent an
# explicit exclusion, the broadest safe gate is the provider boundary
# (claude-* prefix).  If Anthropic publishes a narrower restriction, this
# set should be replaced with the documented allowlist.
#
# Sources consulted 2026-04-24:
#   https://platform.claude.com/docs/en/api/beta-headers
#   https://platform.claude.com/docs/en/docs/about-claude/models/overview

_FAST_MODE_ELIGIBLE_PREFIX: str = "claude-"

# Short aliases that resolve to a Claude model -- gate these through as well
_FAST_MODE_ELIGIBLE_ALIASES: frozenset[str] = frozenset({
    "opus", "sonnet", "haiku", "default",
})


def _is_fast_mode_eligible_model(model_id: str) -> bool:
    """Return True if *model_id* is a Claude-family model eligible for fast mode.

    A model is eligible when its identifier either matches a known short
    alias for the current catalog default or begins with the Claude provider
    prefix.  Non-Claude models (GPT, Gemini, DeepSeek, Grok, etc.) return
    False even if fast mode is otherwise enabled.
    """
    lower = model_id.lower()
    if lower in _FAST_MODE_ELIGIBLE_ALIASES:
        return True
    return lower.startswith(_FAST_MODE_ELIGIBLE_PREFIX)


# ---------------------------------------------------------------------------
# Cooldown state machine (process-scoped, Option A architecture)
# ---------------------------------------------------------------------------

# Default cooldown window after a fast-mode 429 rejection.
# Rationale: Anthropic does not publish a retry-after recommendation for
# fast-mode-specific 429s (verified 2026-04-24).  60 seconds is short enough
# to allow a quick manual retry in an interactive IDE session while being
# long enough to avoid hammering the endpoint with back-to-back requests
# after a capacity-related rejection.  ADV-T9 may tune this value or replace
# the process-scoped cooldown with a session-scoped state machine.
_COOLDOWN_SECONDS: float = 60.0

# Module-level mutable state (protected by GIL for single-threaded use;
# see State Mutation & Concurrency in the guide).
_cooldown_until: float = 0.0  # time.monotonic() reference; 0.0 = not in cooldown


def _is_cooldown_active() -> bool:
    """Return True when the fast-mode cooldown window has not yet elapsed."""
    return time.monotonic() < _cooldown_until


def notify_fast_mode_rejected() -> None:
    """Record that the provider rejected the fast-mode header with a 429.

    Starts a cooldown window of ``_COOLDOWN_SECONDS``.  Subsequent calls to
    ``is_fast_mode_active`` will return ``False`` until the window expires,
    preventing repeated fast-mode 429s without operator action.

    Idempotent when called multiple times within an active cooldown: each
    call resets the window from the current moment, extending (never
    shortening) the remaining cooldown.
    """
    global _cooldown_until
    _cooldown_until = time.monotonic() + _COOLDOWN_SECONDS


def reset_fast_mode_cooldown() -> None:
    """Clear any active cooldown window.

    Intended for use in tests and in supervised recovery paths where the
    operator has explicitly confirmed that fast mode should be re-enabled.
    Do not call from production request-handling code.
    """
    global _cooldown_until
    _cooldown_until = 0.0


# ---------------------------------------------------------------------------
# Public detection API
# ---------------------------------------------------------------------------

def is_fast_mode_active(model_id: str | None = None) -> bool:
    """Check whether fast mode is enabled and safe to use for this turn.

    Evaluation order (all conditions must pass):
    1. Suppression override: ``HYPERRELAY_DISABLE_FAST_MODE=1`` returns False
       regardless of any other state.
    2. Activation flag: ``HYPERRELAY_FAST_MODE=1`` must be set.
    3. Cooldown gate: returns False while a 429-triggered cooldown is active.
    4. Model gate: returns False when *model_id* is provided and the model is
       not a Claude-family identifier.

    Args:
        model_id: Optional model identifier.  When provided, the model gate
            is applied.  When None (legacy call sites that have not yet been
            updated), the model gate is skipped -- this preserves backward
            compatibility with callers that do not thread a model_id.

    Returns:
        True only when all enabled gates pass.
    """
    # Gate 1 -- suppression wins unconditionally
    if os.environ.get(_SUPPRESSION_VAR) == "1":
        return False

    # Gate 2 -- activation flag must be present
    if os.environ.get(_ACTIVATION_VAR) != "1":
        return False

    # Gate 3 -- cooldown window
    if _is_cooldown_active():
        return False

    # Gate 4 -- model family check (only when a model_id is supplied)
    if model_id is not None and not _is_fast_mode_eligible_model(model_id):
        return False

    return True


def get_fast_mode_env_note(model_marketing_name: str) -> str | None:
    """Return a short note about fast mode for the environment block,
    or ``None`` if fast mode is not active.

    The *model_marketing_name* is embedded so the model can identify itself
    accurately even when running in accelerated mode.  The model gate is
    applied using the marketing name as a proxy -- if the marketing name
    does not look like a Claude identifier the gate blocks the note.
    """
    if not is_fast_mode_active(model_id=model_marketing_name):
        return None

    return (
        f"Accelerated output is enabled for {model_marketing_name}. "
        "This adjusts generation speed only -- the model identity and "
        "full capability set are unchanged."
    )
