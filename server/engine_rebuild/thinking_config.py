"""
Rebuild Prompt Engine -- Thinking Configuration
================================================
Determines whether extended reasoning (thinking) should be active for a
given model, what token budget to allocate, and whether thinking blocks
require redaction from conversation history before re-injection.

Env-var overrides (via env_resolution) are consulted at the top of
resolve_thinking_config BEFORE any catalogue lookup, so operator-level
suppression and budget caps take effect across all request paths.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

# Reuse the established descriptor-layer Vertex strip (single-source; guarantees
# the capability RESOLVER and the capability DESCRIPTOR normalize identically and
# can never diverge). agent_capabilities does not import this module, so this is
# cycle-free -- vertex_stream's identical stripper DOES import thinking_config, so
# reusing it would cycle; agent_capabilities is the safe reuse target.
from server.engine_rebuild.agent_capabilities import _bare_model_id
from server.engine_rebuild.env_resolution import (
    max_thinking_tokens_override,
    should_disable_adaptive_thinking,
    should_disable_thinking,
)
from server.engine_rebuild.model_router import detect_provider, get_model_config

if TYPE_CHECKING:  # annotation-only; no runtime import (keeps the resolve() call cycle-safe)
    from server.engine_rebuild.capabilities import CapabilityProfile


# ============================================================================
# THINKING MODE
# ============================================================================

class ThinkingMode(Enum):
    """How the API should handle extended reasoning for a request."""

    ADAPTIVE = "adaptive"   # API decides whether to reason based on query
    ENABLED = "enabled"     # Explicit budget allocated for reasoning
    DISABLED = "disabled"   # No reasoning blocks produced


# ============================================================================
# THINKING CONFIGURATION
# ============================================================================

@dataclass(frozen=True)
class ThinkingSpec:
    """Immutable reasoning configuration for a single API request."""

    mode: ThinkingMode
    budget_tokens: int | None = None  # Explicit budget for ENABLED; None otherwise


# ============================================================================
# PUBLIC API
# ============================================================================

#: Sentinel value returned when a model is entirely unknown to the router.
#: Matches the prior flat default minus one (preserving old behavior for
#: unrecognized models while keeping the -1 sentinel margin intact).
_UNKNOWN_MODEL_BUDGET: int = 9_999


def get_default_thinking_budget(model: str) -> int:
    """Return the appropriate default thinking-token budget for *model*.

    Derives the budget as ``max_output_tokens - 1`` using the model's
    capability record from the routing layer.  The ``-1`` sentinel margin
    ensures the thinking budget never equals the model's hard output ceiling,
    which can trigger off-by-one validation rejections on some provider APIs.

    For model IDs that the router cannot classify (``Provider.UNKNOWN`` with
    no catalog entry), the function returns a conservative fallback of
    ``9_999`` tokens -- preserving the prior behaviour for unrecognized
    models.
    """
    from server.engine_rebuild.model_router import Provider  # local to avoid top-level cycle risk
    config = get_model_config(model)
    if config.provider is Provider.UNKNOWN and config.max_output_tokens == 4_096:
        # Router's last-resort default for completely unrecognized models;
        # return our own conservative sentinel instead of max_output - 1.
        return _UNKNOWN_MODEL_BUDGET
    return config.max_output_tokens - 1


def _resolve_profile(model: str) -> "CapabilityProfile":
    """Resolve *model*'s capability profile through the single capability layer.

    B3.5-ii (capability-axes-through-layer): the thinking axes now come from the
    resolution layer instead of a direct catalog-table read. The layer's manifest
    match reproduces the former exact-plus-longest-prefix semantics, so dated
    variants (e.g. ``claude-sonnet-4-6-20250514``) still inherit their base
    model's flags.

    The ``resolve`` import is function-local, kept for consistency with this
    module's lazy-import pattern. B3.5-iii note (CQ-2 correction): a top-level
    import would NOT actually cycle here -- this module imports
    ``agent_capabilities`` at load (which imports ``capabilities`` at its own
    top), so the package is already initialized before this body runs, and
    nothing in ``capabilities`` imports ``thinking_config`` back. (Contrast
    ``model_router.get_model_config``, whose local ``resolve`` import IS genuinely
    cyclic: ``capabilities`` imports ``model_router`` at top, so ``model_router``
    cannot import it at top.)
    """
    from server.engine_rebuild.capabilities import resolve
    return resolve(model, {"provider": detect_provider(model).value, "model": model})


def _lookup_thinking_support(model: str) -> bool:
    """Check if a model supports thinking (any mode)."""
    return _resolve_profile(model).thinking_supported


def _lookup_adaptive_support(model: str) -> bool:
    """Check if a model supports adaptive thinking (API-managed budget)."""
    return _resolve_profile(model).thinking_adaptive


def resolve_thinking_config(
    model: str,
    provider: str,
    explicit_mode: ThinkingMode | None = None,
    explicit_budget: int | None = None,
) -> ThinkingSpec:
    """Build a ThinkingSpec for the given model and provider.

    Resolution priority (highest to lowest):
    0. Env-var overrides (HYPERRELAY_DISABLE_THINKING,
       HYPERRELAY_DISABLE_ADAPTIVE_THINKING) -- consulted first, before
       any catalogue lookup or caller-supplied value.
    1. Caller-supplied *explicit_mode* (after env-var suppression checks).
    2. Models with thinking + adaptive support default to ADAPTIVE.
    3. Models with thinking but no adaptive support default to ENABLED
       (budget derived per-model via ``get_default_thinking_budget``).
    4. All others default to DISABLED.

    Budget resolution for ENABLED mode (highest to lowest):
    0. HYPERRELAY_MAX_THINKING_TOKENS env var.
    1. Caller-supplied *explicit_budget*.
    2. Per-model default from ``get_default_thinking_budget``.

    DISABLED always yields ``budget_tokens=None``.
    """
    # Vertex-routed Google models carry a ``publishers/google/models/`` prefix.
    # detect_provider classifies that as VERTEX (correct for ROUTING), but the
    # catalogue lookups below key on the underlying model family, so without
    # normalization a Vertex-routed Gemini resolves off no catalog match and
    # falls through to DISABLED. Normalize to the bare id here -- capability
    # resolution ONLY; the wire target (routing) is untouched, and non-Vertex
    # ids pass through the stripper unchanged.
    model = _bare_model_id(model)

    # --- Env-var gate (layer 0, takes precedence over everything) ---
    if should_disable_thinking():
        return ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None)

    # Adaptive suppression: if set, skip the ADAPTIVE branch below AND
    # downgrade any caller-supplied explicit_mode == ADAPTIVE to ENABLED.
    # This honours the documented precedence (env-var > caller > catalog)
    # for the adaptive sub-mode.
    force_skip_adaptive = should_disable_adaptive_thinking()

    # --- Mode resolution ---
    if explicit_mode is not None:
        # Caller intent wins, except when the env-var gate suppresses the
        # adaptive sub-mode -- in that case the operator override applies
        # uniformly regardless of caller request.
        if explicit_mode is ThinkingMode.ADAPTIVE and force_skip_adaptive:
            mode = ThinkingMode.ENABLED
        else:
            mode = explicit_mode
    else:
        has_thinking = _lookup_thinking_support(model)
        if not has_thinking:
            mode = ThinkingMode.DISABLED
        elif _lookup_adaptive_support(model) and not force_skip_adaptive:
            mode = ThinkingMode.ADAPTIVE
        else:
            # Model supports thinking but not adaptive, OR adaptive is
            # suppressed by env var -- use explicit budget path.
            mode = ThinkingMode.ENABLED

    if mode is ThinkingMode.DISABLED:
        return ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None)

    if mode is ThinkingMode.ENABLED:
        # Budget priority: env-var override > explicit_budget > per-model default.
        env_budget = max_thinking_tokens_override()
        if env_budget is not None:
            budget = env_budget
        elif explicit_budget is not None:
            budget = explicit_budget
        else:
            budget = get_default_thinking_budget(model)
        return ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=budget)

    # ADAPTIVE -- API manages budget autonomously
    return ThinkingSpec(mode=ThinkingMode.ADAPTIVE, budget_tokens=None)


def should_redact_thinking(model: str) -> bool:
    """Whether this model can produce thinking blocks a history builder may drop.

    True for every model that can produce thinking blocks. This is NOT a rule
    that thinking must be stripped. The provider's thinking page (read
    2026-09-23) says: "Pass every `thinking` block back to the API complete and
    unmodified, alongside the `tool_use` block it accompanied" (required inside
    a tool-use turn), and "You don't need to prune old thinking yourself. Pass
    all thinking blocks back in multi-turn conversations". Removing ALL of a
    conversation's thinking between user turns is allowed (the model loses
    that reasoning); removing some and keeping later ones, or editing one, is
    not (preserved thinking: a 400, or dropped under ``drop_block``). No live
    request path calls this today (opus55bridge-c trace).

    B3.5-ii: resolved through the capability layer (``thinking_supported``)
    rather than the former exact-only catalog-table ``.get``. This FIXES a
    latent leak (B3.5 plan ADDENDUM R3, delta-2): exact-miss flagship ids such
    as ``claude-opus-4-8`` / ``claude-sonnet-4-8`` -- absent as exact
    catalog-table keys, so the old ``.get`` reported False and their thinking
    was NOT stripped -- now resolve True via the layer's longest-prefix match
    and are correctly redacted from re-injected history. HISTORY-only; the live
    thought bubble is unaffected.
    """
    return _resolve_profile(model).thinking_supported


def supports_interleaved_thinking(model: str) -> bool:
    """Whether the model can intersperse thinking blocks with text content.

    A Claude model that thinks adaptively (automatic) or takes the
    interleaved-thinking beta does; Claude 3.x, Haiku 4.5 and non-Anthropic
    providers produce all thinking upfront. Read from the profile, never the
    id (reasonday-d1: ``profile_reasoning.interleaves_thinking``).
    """
    from server.engine_rebuild.profile_reasoning import interleaves_thinking  # local: cycle-safe
    return interleaves_thinking(model)
