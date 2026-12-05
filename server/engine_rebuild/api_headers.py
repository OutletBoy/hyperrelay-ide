"""
Rebuild Prompt Engine -- Anthropic Beta Header Assembly
=======================================================
Registry-driven module that determines which ``anthropic-beta`` header
strings must accompany a given API request.  Each header is paired with
a predicate that evaluates a frozen :class:`HeaderContext`; the public
:func:`assemble_beta_headers` function collects all headers whose
predicates fire.

Only Anthropic requests produce headers.  Non-Anthropic providers return
an empty list immediately -- other providers manage their own header
logic in dedicated modules (future sprints).

Beta header lifecycle notes:
- 2026-04-24 audit (SB-3.34/35/36): Prompt caching graduated to GA; no
  beta header is required.  Extended output header updated to
  "output-300k-2026-03-24" (Batch API).  Fine-grained tool streaming
  graduated to GA (uses eager_input_streaming param).
- 2026-04-26 audit (SB-3.20 D-7): Effort graduated to GA across all
  supported models; the "effort-2025-11-24" header is deprecated and
  removed from the registry.  Sending it is a wire-level correctness
  defect.  Sources: platform.claude.com/docs/en/build-with-claude/effort
  (2026-04-26); platform.claude.com/docs/en/api/beta-headers (2026-04-26).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable



# ============================================================================
# HEADER CONTEXT
# ============================================================================

@dataclass(frozen=True)
class HeaderContext:
    """Immutable snapshot of the request properties that drive header selection."""

    model: str
    provider: str  # Only "anthropic" activates this module
    is_fast_mode: bool = False
    has_thinking: bool = False
    has_budget_control: bool = False  # RESERVED: was budget-control gate; effort is now GA (SB-3.20)
    has_extended_output: bool = False
    cache_breakpoints_present: bool = False  # Reserved -- prompt caching is GA (no header needed)
    # The request sets thinking.display="updates" (opus55bridge-b): the value is
    # rejected with a 400 unless its beta header rides along.
    thinking_display_updates: bool = False
    # The model's manifest row binds replayed thinking to its prefix
    # (opus55bridge-c): thinking.block_binding is rejected without this beta.
    thinking_block_binding: bool = False
    # The model's manifest row says it takes adaptive thinking (opus55bridge
    # D7): such a model interleaves thinking natively and never gets the old
    # interleaved-thinking beta, whatever its id looks like.
    thinking_adaptive: bool = False


# ============================================================================
# BETA HEADER STRING CONSTANTS
# ============================================================================
# Values sourced from official Anthropic API documentation (2026-04).
# Format: lowercase-alphanumeric-with-hyphens, date-stamped.
#
# Lifecycle as of 2026-04-24 audit (SB-3.34/35/36):
#   - "prompt-caching-2024-07-31" REMOVED: prompt caching graduated to GA;
#     cache_control markers are accepted without any beta opt-in header.
#   - EXTENDED_OUTPUT_HEADER updated from "output-128k-2025-02-19" to the
#     current "output-300k-2026-03-24" (Batch API extended output beta).
#     The sync Messages API no longer requires a header for 128k output.
#   - "fine-grained-tool-streaming-2025-05-14" not added: graduated to GA
#     via the eager_input_streaming tool parameter (no header needed).
# Sources: platform.claude.com/docs/en/about-claude/models/overview (2026-04-24),
#          platform.claude.com/docs/en/docs/build-with-claude/batch-processing (2026-04-24),
#          platform.claude.com/docs/en/agents-and-tools/tool-use/fine-grained-tool-streaming (2026-04-24),
#          platform.claude.com/docs/en/docs/build-with-claude/prompt-caching (2026-04-24).
#
# Lifecycle as of 2026-04-26 audit (SB-3.20 D-7):
#   - "effort-2025-11-24" REMOVED: effort graduated to GA on all supported
#     models (Opus 4.7, Opus 4.6, Sonnet 4.6, Opus 4.5).  The effort docs
#     state "no beta header required"; the beta-headers reference no longer
#     lists this header.  Sending it is a wire-level correctness defect.
# Sources: platform.claude.com/docs/en/build-with-claude/effort (2026-04-26),
#          platform.claude.com/docs/en/api/beta-headers (2026-04-26).

INTERLEAVED_THINKING_HEADER: str = "interleaved-thinking-2025-05-14"
# EFFORT_HEADER ("effort-2025-11-24") REMOVED SB-3.20 (2026-04-26): effort is GA.
EXTENDED_OUTPUT_HEADER: str = "output-300k-2026-03-24"
FAST_MODE_HEADER: str = "fast-mode-2026-02-01"
# thinking.display="updates" (beta): progress-update thinking blocks come back
# as readable text while reasoning stays hidden. Without this header the value
# "is rejected with the same 400 invalid_request_error as an unknown display
# value". Source: platform.claude.com/docs/en/build-with-claude/thinking
# (read 2026-09-23, "Controlling thinking display" + "Progress updates").
THINKING_DISPLAY_UPDATES_HEADER: str = "thinking-display-updates-2026-08-18"
# thinking.block_binding (beta): "Both the field and the `input_transformations`
# array require the `thinking-binding-controls-2026-08-01` beta header"; the
# field without it is a 400 ("block_binding: Extra inputs are not permitted").
# Source: platform.claude.com/docs/en/build-with-claude/preserved-thinking
# (read 2026-09-23, "What the API does with an invalid block").
THINKING_BINDING_CONTROLS_HEADER: str = "thinking-binding-controls-2026-08-01"


# ============================================================================
# PREDICATE FUNCTIONS
# ============================================================================
# Note: effort is GA across ALL supported models and needs no header -- the
# effort header was removed entirely (SB-3.20).

def _needs_interleaved_thinking(ctx: HeaderContext) -> bool:
    """A request that sends manual thinking to a model whose profile says it
    interleaves only with the interleaved-thinking beta (Opus 4.5, Sonnet 4.5
    and earlier Claude 4 models: platform.claude.com/docs/en/build-with-claude/
    extended-thinking, read 2026-11-17).

    An adaptive model never does: adaptive thinking interleaves on its own.
    Read from the profile (``interleaved_beta_unneeded``), never the id
    (reasonday-d1): a row that says the header does nothing skips it; a model
    with no row -- the floor -- keeps it, which the API ignores where unneeded."""
    if not ctx.has_thinking or ctx.thinking_adaptive:
        return False
    from server.engine_rebuild.profile_reasoning import needs_interleaved_beta  # local: leaf
    return needs_interleaved_beta(ctx.model)


def _needs_effort(_ctx: HeaderContext) -> bool:
    """RETIRED -- effort graduated to GA; no beta header is required.

    The ``effort-2025-11-24`` header was removed from the registry at
    SB-3.20 (2026-04-26).  This predicate is retained as an archaeological
    marker: it preserves the function's name in the module namespace so
    a future contributor cannot create a new function under the same
    identifier with surprising semantics, and it gives ``grep`` a hit when
    auditing why effort is no longer emitted.  It is NOT registered in
    ``_HEADER_REGISTRY`` and provides no import-time failure detection;
    re-registration would silently restore the deprecated header.  The
    test suite owns the re-registration guard via
    ``test_needs_effort_not_registered``.
    Sources: platform.claude.com/docs/en/build-with-claude/effort (2026-04-26).
    """
    return False  # header deprecated; always suppress


def _needs_extended_output(ctx: HeaderContext) -> bool:
    """Extended output capacity requires a beta opt-in header."""
    return ctx.has_extended_output


def _needs_fast_mode(ctx: HeaderContext) -> bool:
    """Fast-mode streaming acceleration requires a beta opt-in header."""
    return ctx.is_fast_mode


def _needs_thinking_display_updates(ctx: HeaderContext) -> bool:
    """thinking.display="updates" is a beta value and needs its header."""
    return ctx.thinking_display_updates


def _needs_thinking_binding_controls(ctx: HeaderContext) -> bool:
    """A binding model's request carries thinking.block_binding, a beta field."""
    return ctx.thinking_block_binding


# ============================================================================
# HEADER REGISTRY
# ============================================================================
# Ordered list of (header_value, predicate) pairs.  Adding a new header is a
# single append -- no branching logic to modify.

_HEADER_REGISTRY: list[tuple[str, Callable[[HeaderContext], bool]]] = [
    (INTERLEAVED_THINKING_HEADER, _needs_interleaved_thinking),
    # (effort-2025-11-24, _needs_effort) REMOVED SB-3.20 (2026-04-26): effort is GA.
    (EXTENDED_OUTPUT_HEADER, _needs_extended_output),
    (FAST_MODE_HEADER, _needs_fast_mode),
    (THINKING_DISPLAY_UPDATES_HEADER, _needs_thinking_display_updates),
    (THINKING_BINDING_CONTROLS_HEADER, _needs_thinking_binding_controls),
]


# ============================================================================
# PUBLIC API
# ============================================================================

def has_cache_breakpoints(params: dict[str, Any]) -> bool:
    """Return True if *params* carries any ``cache_control`` marker.

    Anthropic's prompt-caching feature is exercised by placing a
    ``{"type": "ephemeral"}`` dict under the ``cache_control`` key on
    individual system blocks, tool definitions, or message content parts.
    This utility walks those three locations and is retained as a
    caller-facing detection helper (e.g. for telemetry, conditional
    logging, or future header logic).

    Note: prompt caching is a GA feature as of 2026-04 and no longer
    requires a beta header.  The ``cache_breakpoints_present`` field on
    :class:`HeaderContext` is preserved for future use cases but does not
    currently drive any entry in ``_HEADER_REGISTRY``.

    Args:
        params: The assembled request keyword-argument dict as produced by
            the bridge's ``_build_request_params`` (before it is splatted
            into the SDK call).

    Returns:
        ``True`` when at least one block or part carries a ``cache_control``
        key; ``False`` when none do or when the relevant keys are absent.
    """
    # System blocks -- list of {"type": "text", "text": ..., "cache_control": ...}
    for block in params.get("system", []):
        if isinstance(block, dict) and "cache_control" in block:
            return True

    # Tool definitions -- list of {"name": ..., "cache_control": ...}
    for tool in params.get("tools", []):
        if isinstance(tool, dict) and "cache_control" in tool:
            return True

    # Message turns -- each turn's "content" may be a list of parts
    for msg in params.get("messages", []):
        if not isinstance(msg, dict):
            continue
        content = msg.get("content", [])
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and "cache_control" in part:
                    return True

    return False


def assemble_beta_headers(context: HeaderContext) -> list[str]:
    """Collect every beta header string whose predicate fires for *context*.

    Returns an empty list when:
    - *context.provider* is not ``"anthropic"``
    - No beta features are required (e.g., Claude 4.6 GA capabilities)
    """
    if context.provider != "anthropic":
        return []
    return [header for header, predicate in _HEADER_REGISTRY if predicate(context)]


def registered_beta_headers() -> tuple[str, ...]:
    """Every header the registry can emit, in registry (wire) order.

    Read by ``cache_header_latch`` to keep a latched header in the same
    position it was first sent in, and by its classification test, so a new
    registry entry cannot ship without a latch decision.
    """
    return tuple(header for header, _predicate in _HEADER_REGISTRY)
