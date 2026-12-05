"""
Rebuild Engine -- the Anthropic thinking parameter
==================================================
The ``thinking`` value a Claude send carries, decided once (keypool-c1g item
3, plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1g-continue-
server-tidy.md). Moved out of ``anthropic_stream`` (sec-9; the C2-T gate and
its warnings unchanged), which re-exports every name.

* ``resolve_send_thinking`` -- the bridge's one resolver: the spec's shape for
  what the model accepts (``_resolve_thinking_param``), the between-call notes
  of an adaptive-only model (``_wants_progress_updates``), and the effort
  tier's budget under the same capability gate and clamp.
* ``sends_thinking`` -- whether that resolver gives the send thinking; what
  ``tool_turn_history.thinking_on`` reads for a Claude send, so a Continue's
  check and the send itself never disagree. Asked quietly: no warning, no
  latch (the send warns, once).

Reads the resolved capability profile (``thinking_budget_control``,
``thinking_progress_updates``), never a model name.
"""

from __future__ import annotations

import logging
from typing import Any

from server.engine_rebuild.effort_system import resolve_effort_for_provider
from server.engine_rebuild.thinking_config import ThinkingMode

__all__ = ["resolve_send_thinking", "reset_thinking_substitution_warned", "sends_thinking"]

_log = logging.getLogger(__name__)


def _quiet(*_args: Any, **_kwargs: Any) -> None:
    """The warning sink of a quiet resolve (``sends_thinking``)."""


# ---------------------------------------------------------------------------
# Thinking parameter  (C2-T)
# ---------------------------------------------------------------------------
# The provider's per-model thinking table (retrieved 2026-07-28) splits the
# Claude family in two, and the split is not a preference -- each side returns
# a 400 on the other side's shape:
#
#   "Adaptive only"  (Opus 5, Sonnet 5, Fable 5, Opus 4.8, Opus 4.7)
#       accepts  thinking={"type": "adaptive"}  + output_config.effort
#       REJECTS  thinking={"type": "enabled", "budget_tokens": N}
#   "Extended only"  (Opus 4.5, Sonnet 4.5, Haiku 4.5, Opus 4.1)
#       accepts  thinking={"type": "enabled", "budget_tokens": N}
#       REJECTS  thinking={"type": "adaptive"}
#   "Adaptive, extended (deprecated)"  (Opus 4.6, Sonnet 4.6) accepts both.
#
# ``ModelConfig.thinking_budget_control`` is which side a model is on.  Before
# C2-T this file never asked, so a ThinkingSpec of ENABLED emitted the manual
# shape unconditionally and the current flagships answered:
#
#   '"thinking.type.enabled" is not supported for this model. Use
#    "thinking.type.adaptive" and "output_config.effort" to control thinking
#    behavior.'
#
# Documented budget rules, same source: budget_tokens has a MINIMUM of 1,024
# ("The API rejects smaller values") and must be LESS THAN max_tokens.

#: Documented minimum for ``budget_tokens``. Verified against the provider's
#: "Budget rules and tuning" section 2026-07-28 -- not inherited from a prior
#: constant in this tree.
_MIN_THINKING_BUDGET_TOKENS = 1024


# Warn-once latch for the capability-substitution warning inside
# _resolve_thinking_param.  Module state on purpose (the web_fetch
# accessor-failure latch precedent): the gate runs per turn, the warning is
# per FACT, and the fact is "this model does not accept the enabled shape".
_SUBSTITUTION_WARNED_MODELS: set[str] = set()


def reset_thinking_substitution_warned() -> None:
    """Test hook: clear the substitution warn-once latch.

    Mirrors ``reset_cache_anchor_state`` -- process-global state needs an
    explicit reset seam or test outcomes depend on execution order.
    """
    _SUBSTITUTION_WARNED_MODELS.clear()


def _resolve_thinking_param(
    spec: Any,
    model_config: Any,
    max_output: int,
    *,
    warn: bool = True,
) -> dict[str, Any] | None:
    """The ``thinking`` value for this request, or None to omit the key.

    Returning None rather than raising is deliberate for the unsatisfiable
    window below: a turn that cannot carry a valid thinking budget can still
    answer without one, and failing the whole turn to protect a feature the
    request did not require would be the worse trade. ``warn=False``
    (``sends_thinking``): the same answer, no warning and no latch.
    """
    if spec.mode == ThinkingMode.ADAPTIVE:
        return {"type": "adaptive"}
    if spec.mode != ThinkingMode.ENABLED:
        return None  # DISABLED -- omit the key

    if not model_config.thinking_budget_control:
        # THE GATE.  Substitute the shape the provider's own error message
        # prescribes, and SAY SO.  An operator reaches ENABLED deliberately --
        # by setting HYPERRELAY_DISABLE_ADAPTIVE_THINKING or naming the mode --
        # so silently giving them adaptive would be the Sec 14 silent-
        # capability-gap anti-pattern wearing a different hat. The effort path
        # below supplies output_config.effort, the documented companion.
        #
        # Warned ONCE per model per process (post-seal CQ finding 3; the
        # web_fetch accessor-failure latch is the precedent): the gate runs
        # every turn, and a session pinned to an affected model would log
        # the identical line per turn until it reads as noise.  Keyed by
        # model id because the model IS the warning's subject -- a switch to
        # a second affected model is a new fact and earns its own warning.
        if warn and model_config.model_id not in _SUBSTITUTION_WARNED_MODELS:
            _SUBSTITUTION_WARNED_MODELS.add(model_config.model_id)
            _log.warning(
                "thinking.type=enabled is not accepted by model %r; substituting "
                "thinking.type=adaptive (the provider's documented replacement) "
                "and dropping the %s-token budget. The explicit thinking budget "
                "you configured is NOT in effect for this model -- steer depth "
                "with effort instead. (Logged once per model per process.)",
                model_config.model_id,
                spec.budget_tokens,
            )
        return {"type": "adaptive"}

    budget = _clamp_thinking_budget(
        spec.budget_tokens, max_output, model_config.model_id, warn=warn,
    )
    if budget is None:
        return None
    return {"type": "enabled", "budget_tokens": budget}


def _clamp_thinking_budget(
    requested: int,
    max_output: int,
    model_id: str,
    *,
    warn: bool = True,
) -> int | None:
    """*requested* brought inside both documented bounds, or None if it cannot be.

    The upper bound predates C2-T; the LOWER bound is the fix.  A sub-minimum
    budget used to pass straight through this clamp and 400 at the wire, which
    is what failed the first C2 probe run before the capability defect surfaced
    behind it.
    """
    log = _log.warning if warn else _quiet
    ceiling = max_output - 1
    if ceiling < _MIN_THINKING_BUDGET_TOKENS:
        # No value satisfies >= 1024 AND < max_tokens at once. Sending either
        # bound would be knowingly building a request the API rejects, so the
        # honest outcome is no thinking on this turn -- announced, never silent.
        log(
            "model %r has max_tokens=%d, which leaves no budget satisfying the "
            "documented rules (minimum %d, and strictly less than max_tokens); "
            "omitting extended thinking for this request rather than sending a "
            "budget the API rejects. Raise max_tokens above %d to restore it.",
            model_id, max_output, _MIN_THINKING_BUDGET_TOKENS,
            _MIN_THINKING_BUDGET_TOKENS,
        )
        return None

    clamped = min(requested, ceiling)
    if clamped < _MIN_THINKING_BUDGET_TOKENS:
        log(
            "thinking budget %d for model %r is below the documented minimum "
            "of %d (the API rejects smaller values); raising it to the minimum.",
            requested, model_id, _MIN_THINKING_BUDGET_TOKENS,
        )
        clamped = _MIN_THINKING_BUDGET_TOKENS
    return clamped


def _wants_progress_updates(model_config: Any) -> bool:
    """True when this model's between-tool-call notes need display="updates".

    Read from the manifest axis, never from an id list. The adaptive-only
    guard keeps a mis-declared extended-budget model from being sent a
    display value alongside a manual budget it was never tested with.
    """
    return bool(
        getattr(model_config, "thinking_progress_updates", False)
        and not getattr(model_config, "thinking_budget_control", False)
    )


def resolve_send_thinking(
    spec: Any,
    model_config: Any,
    effort_level: Any,
    max_output: int,
    *,
    warn: bool = True,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """``(the thinking value this send carries or None, the effort tier's
    other params)`` -- moved unchanged out of the bridge's request builder.

    The spec's shape (``_resolve_thinking_param``); an adaptive-only model
    with between-call notes is sent adaptive with display "updates" even
    when the spec is off (omitting the key is documented as adaptive there,
    and the notes would go quiet). An effort level adds the tier's budget
    only when the spec is DISABLED -- the caller's explicit spec wins -- and
    only under THE SAME GATE: a model that takes no budget drops it (the
    HYPERRELAY_DISABLE_THINKING + effort case), otherwise it is clamped to
    the documented window or dropped when none fits.
    """
    log = _log.warning if warn else _quiet
    thinking = _resolve_thinking_param(spec, model_config, max_output, warn=warn)
    if _wants_progress_updates(model_config):
        thinking = {**(thinking or {"type": "adaptive"}), "display": "updates"}
    if effort_level is None:
        return thinking, {}
    effort_params = dict(resolve_effort_for_provider(effort_level, model_config) or {})
    tier = effort_params.pop("thinking", None)
    if tier is None or spec.mode is not ThinkingMode.DISABLED:
        return thinking, effort_params
    if not isinstance(tier, dict):
        return tier, effort_params
    if not model_config.thinking_budget_control:
        log(
            "effort level %s resolved a manual thinking budget for "
            "model %r, which does not accept thinking.type=enabled; "
            "dropping the effort-derived budget. Depth is steered by "
            "output_config.effort on this model.",
            effort_level, model_config.model_id,
        )
        return thinking, effort_params
    if "budget_tokens" not in tier:
        return tier, effort_params
    clamped = _clamp_thinking_budget(
        tier["budget_tokens"], max_output, model_config.model_id, warn=warn,
    )
    return ({**tier, "budget_tokens": clamped} if clamped is not None else thinking), effort_params


def sends_thinking(spec: Any, model_config: Any, effort_level: Any) -> bool:
    """Whether a Claude send with this spec, model and effort carries
    thinking (adaptive or a budget) -- ``resolve_send_thinking`` at the cap
    the bridge sends (``output_cap(required=True)``), asked quietly."""
    thinking, _rest = resolve_send_thinking(
        spec, model_config, effort_level, model_config.output_cap(required=True), warn=False,
    )
    return isinstance(thinking, dict) and thinking.get("type") in ("adaptive", "enabled")
