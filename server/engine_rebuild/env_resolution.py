"""
Rebuild Prompt Engine -- Environment Variable Override Registry
===============================================================
Centralised resolution layer for operator-level overrides driven by
environment variables.  All helpers are pure functions: they read
``os.environ``, return a typed value, and produce no side effects.

Env-var registry (all use the HYPERRELAY_ prefix):

  HYPERRELAY_DISABLE_THINKING
      Set to "1" to suppress extended reasoning entirely for every
      request, regardless of model capability or caller intent.
      Useful in latency-sensitive deployments or when billing for
      reasoning tokens is undesirable.

  HYPERRELAY_DISABLE_ADAPTIVE_THINKING
      Set to "1" to prevent the API from self-managing the reasoning
      budget.  Thinking remains active but is forced into ENABLED mode
      (fixed budget) instead of ADAPTIVE mode.  Has no effect when
      HYPERRELAY_DISABLE_THINKING is also set.

  HYPERRELAY_MAX_THINKING_TOKENS
      Integer value.  When present and parseable, overrides the
      per-model default thinking-token budget.  Applies only when
      thinking is in ENABLED mode (budget path).

  HYPERRELAY_EFFORT_LEVEL
      String value matching one of: minimal, low, medium, high, max
      (case-insensitive).  Replaces the caller-supplied effort level
      at the top of the resolution pipeline.

  HYPERRELAY_ALWAYS_ENABLE_EFFORT
      Set to "1" to force effort resolution to proceed even for models
      where the capability catalogue would normally skip effort
      configuration.  Intended for advanced testing and provider
      validation; exercise caution in production.

  HYPERRELAY_EXPOSE_PENDING_STUBS
      Set to "1" to surface stub tools (tools not yet fully implemented)
      in the session registry so they become visible to the model.  By
      default stub tools are hidden from the model to conserve token
      budget and prevent the model from receiving error responses for
      capabilities that are not yet operational.  Enable only for
      development and integration testing workflows.

Precedence rule: env-var overrides are consulted BEFORE any catalogue
lookup or caller-supplied value.  An env-var override wins
unconditionally.  This allows operators to adjust behaviour across all
sessions without modifying request payloads or redeploying the service.
The one exception is HYPERRELAY_DISABLE_THINKING, which yields
ThinkingMode.DISABLED even when the caller explicitly requests ENABLED
or ADAPTIVE -- the suppression flag is an absolute gate.

Related: SB-3.17, audit findings C-2/C-3/C-4/D-5/D-6 from Cluster
S2-MAP-EFFORT-ROUTING V2 at seal 96c8c1f.
SB-3.15, theta-prime F-MAJOR-2 from Cluster S3K-INTEGRATION-STUBS V2
at seal 636d033.
"""

from __future__ import annotations

import os


# ---------------------------------------------------------------------------
# Environment variable name constants (private; consumed only by the helpers
# in this module and by the test suite which imports them via the private
# name to avoid string-literal repetition.  Operators reference the variables
# by their literal HYPERRELAY_* names from the docstring above.)
# ---------------------------------------------------------------------------

_DISABLE_THINKING_VAR: str = "HYPERRELAY_DISABLE_THINKING"
_DISABLE_ADAPTIVE_THINKING_VAR: str = "HYPERRELAY_DISABLE_ADAPTIVE_THINKING"
_MAX_THINKING_TOKENS_VAR: str = "HYPERRELAY_MAX_THINKING_TOKENS"
_EFFORT_LEVEL_VAR: str = "HYPERRELAY_EFFORT_LEVEL"
_ALWAYS_ENABLE_EFFORT_VAR: str = "HYPERRELAY_ALWAYS_ENABLE_EFFORT"
_EXPOSE_PENDING_STUBS_VAR: str = "HYPERRELAY_EXPOSE_PENDING_STUBS"

#: Recognisable values for the EFFORT_LEVEL_VAR, case-normalised.
_VALID_EFFORT_VALUES: frozenset[str] = frozenset({
    "minimal", "low", "medium", "high", "max",
})


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def should_disable_thinking() -> bool:
    """Return True when HYPERRELAY_DISABLE_THINKING is set to "1".

    When True, the thinking pipeline should be bypassed and the request
    should be issued with ThinkingMode.DISABLED regardless of model
    capability or caller intent.
    """
    return os.environ.get(_DISABLE_THINKING_VAR) == "1"


def should_disable_adaptive_thinking() -> bool:
    """Return True when HYPERRELAY_DISABLE_ADAPTIVE_THINKING is set to "1".

    When True, the thinking configuration pipeline should skip the
    ADAPTIVE branch and fall through to ENABLED (fixed-budget) mode.
    Has no effect when ``should_disable_thinking()`` returns True.
    """
    return os.environ.get(_DISABLE_ADAPTIVE_THINKING_VAR) == "1"


def max_thinking_tokens_override() -> int | None:
    """Return the operator-specified thinking-token ceiling, or None.

    Reads HYPERRELAY_MAX_THINKING_TOKENS and parses it as a positive
    integer.  Returns None when the variable is absent, empty, or not
    parseable as an integer -- the caller falls through to its own
    budget derivation logic.
    """
    raw = os.environ.get(_MAX_THINKING_TOKENS_VAR, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    # Negative or zero tokens are nonsensical; treat as absent.
    return value if value > 0 else None


def effort_level_env_override() -> str | None:
    """Return the operator-specified effort level string, or None.

    Reads HYPERRELAY_EFFORT_LEVEL and normalises it to lowercase.
    Returns None when the variable is absent or its value does not
    match any recognised effort level.  The caller (effort_system) is
    responsible for mapping the string to its EffortLevel enum value --
    this module does not import from effort_system to avoid a circular
    dependency.

    Recognised values (case-insensitive): minimal, low, medium, high, max.
    """
    raw = os.environ.get(_EFFORT_LEVEL_VAR, "").strip().lower()
    if raw in _VALID_EFFORT_VALUES:
        return raw
    return None


def always_enable_effort_override() -> bool:
    """Return True when HYPERRELAY_ALWAYS_ENABLE_EFFORT is set to "1".

    When True, the effort resolution pipeline should proceed even for
    models that would normally be bypassed due to missing capability
    catalogue entries.  Intended for testing and validation workflows.
    """
    return os.environ.get(_ALWAYS_ENABLE_EFFORT_VAR) == "1"


def expose_pending_stubs() -> bool:
    """Return True when HYPERRELAY_EXPOSE_PENDING_STUBS is set to "1".

    When True, stub tools that are not yet fully implemented are made
    visible in the session registry so the model can attempt to invoke
    them (useful for integration testing and pre-release validation).

    When False (the default), stub tools override ``is_enabled()`` to
    return False, keeping them invisible to the model and preventing
    unnecessary token expenditure on tool descriptions and error
    responses for capabilities that are not yet operational.
    """
    return os.environ.get(_EXPOSE_PENDING_STUBS_VAR) == "1"
