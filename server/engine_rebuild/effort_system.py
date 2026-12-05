"""
Rebuild Prompt Engine -- Effort Level System
=============================================
Maps user-facing effort levels to reasoning token budgets and API
configuration dicts.  Higher effort = larger thinking budget = deeper
reasoning.  Models that lack effort support receive empty configuration.

Env-var overrides (via env_resolution) are consulted at the entry point
of resolve_effort_for_provider before the capability gate, so
HYPERRELAY_EFFORT_LEVEL and HYPERRELAY_ALWAYS_ENABLE_EFFORT take effect
across all request paths.
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable

from server.engine_rebuild.env_resolution import (
    always_enable_effort_override,
    effort_level_env_override,
    should_disable_thinking,
)
from server.engine_rebuild.model_router import ModelConfig, Provider, get_model_config
from server.engine_rebuild.gemini_thinking_level import gemini_budget_params, level_word
from server.engine_rebuild import profile_reasoning as _pr


# ============================================================================
# EFFORT LEVELS
# ============================================================================

class EffortLevel(Enum):
    """User-facing reasoning intensity control."""

    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


# ============================================================================
# MODEL SUPPORT DETECTION -- read from the resolved profile (reasonday-d1)
# ============================================================================
# Which levels a model takes is its profile's ``effort_tiers`` (the manifest
# row, the provider's listing, or the route's facts for a model with no row);
# the reads live in ``profile_reasoning``. No model name decides any of it.


def is_effort_capable(model: str) -> bool:
    """True when an Anthropic request for *model* carries ``output_config.effort``
    (``get_effort_config``): its profile states effort and lists its levels,
    or it is in the ``effort_is_depth_control`` class."""
    config = get_model_config(model)
    return bool(config.supports_effort) and (
        _pr.takes_effort_field(config) or effort_is_depth_control(config))


def is_max_effort_capable(model: str) -> bool:
    """True when MAX runs as MAX for *model* (``profile_reasoning.
    max_runs_as_max``: its profile lists max and the request carries the
    level itself) -- ``resolve_effort_for_provider`` keeps it and the chat
    picker offers it (``agent_capabilities``). Every other MAX runs as HIGH."""
    return _pr.max_runs_as_max(get_model_config(model))


# ============================================================================
# PUBLIC API
# ============================================================================

def effort_is_depth_control(model_config: ModelConfig) -> bool:
    """True for an Anthropic model whose thinking depth is set ONLY by
    ``output_config.effort``: thinking-capable, effort-capable, and no manual
    budget (``thinking_budget_control`` False -- the adaptive-only class in
    the provider's per-model thinking table).  Read from the resolved
    capability profile, never from the id, so a new row in the manifest is
    the whole onboarding (opus55bridge D2)."""
    return (
        model_config.provider is Provider.ANTHROPIC
        and model_config.supports_thinking
        and model_config.supports_effort
        and not model_config.thinking_budget_control
    )


def get_effort_config(
    level: EffortLevel, model: str, model_config: ModelConfig | None = None,
) -> dict:
    """``{"effort": level}`` (Anthropic ``output_config``) when the RESOLVED
    profile declares effort AND lists its levels or is in the
    ``effort_is_depth_control`` class; else ``{}``, safe to unpack. The name
    never decides (reasonday-d1): an unknown id runs at the floor, which
    declares none. Without *model_config* the profile is resolved here."""
    if model_config is None:
        model_config = get_model_config(model)
    if not model_config.supports_effort:
        return {}
    if not (_pr.takes_effort_field(model_config) or effort_is_depth_control(model_config)):
        return {}
    return {"effort": level.value}


# ============================================================================
# THE ROSTER'S EFFORT KNOB -> THE REQUEST'S EFFORT LEVEL
# ============================================================================
# The roster stores the knob at ``parameters.reasoning_effort``.  What the
# roster offers and marks as the default is DERIVED here and served to the
# page by ``roster_defaults.roster_defaults_for`` -- the page carries no copy
# (settingslift S5, spec C14 / F11).
EFFORT_LABELS: dict[str, EffortLevel] = {
    "minimal": EffortLevel.MINIMAL,  # reasonday-d4: Gemini's lowest level
    "low": EffortLevel.LOW,
    "medium": EffortLevel.MEDIUM,
    "high": EffortLevel.HIGH,
    "xhigh": EffortLevel.XHIGH,
    "max": EffortLevel.MAX,
}
# The levels in order and the fallback default; which a model offers and its
# default are its profile's ``effort_tiers`` / ``effort_default``
# (profile_reasoning, reasonday-d1).
ROSTER_EFFORT_DEFAULT = _pr.FALLBACK_EFFORT_DEFAULT
ROSTER_EFFORT_LEVELS: tuple[str, ...] = _pr.EFFORT_WORDS


def roster_effort_default(model_config: ModelConfig) -> str:
    """The level a depth-control model runs at when nothing is saved: its
    profile's ``effort_default``, else ``ROSTER_EFFORT_DEFAULT``."""
    return _pr.effort_default(model_config)


def roster_effort_options(model_config: ModelConfig) -> dict:
    """What the roster's Effort control offers for one model: the levels its
    profile lists (``xhigh`` only where listed) and its default.

    Claude's depth-control class: exactly as before (no ``key``). Every other
    model: ``roster_defaults.carried_levels`` (reasonday-d4) -- its own levels
    and the saved ``key``, or ``wired`` False (the route adds the ``reason``).
    """
    if effort_is_depth_control(model_config):
        return {"wired": True, "levels": _pr.offered_effort_levels(model_config),
                "default": roster_effort_default(model_config)}
    from server.engine_rebuild import roster_defaults  # local: it imports this module
    offer = roster_defaults.carried_levels(model_config)
    if not offer["levels"]:
        return {"wired": False, "levels": [], "default": None}
    return {"wired": True, "levels": offer["levels"], "default": offer["default"], "key": offer["key"]}


def resolve_request_effort(
    raw_request_effort: str | None,
    agent_parameters: dict | None,
    model_config: ModelConfig,
) -> EffortLevel | None:
    """The effort level one Rebuild request runs at.

    1. An explicit request-body value wins -- except ``xhigh`` for a model
       whose profile does not list it (``profile_reasoning.keeps_xhigh``):
       the depth-control class runs at the highest level it offers below
       xhigh; every other model gets ``None``. A body ``minimal``
       counts only for a model that offers it (else ``None``, as before
       ``minimal`` joined EFFORT_LABELS).
    2. For the ``effort_is_depth_control`` class, the roster's saved knob when
       it is a level this model offers, else the model's default
       (``roster_effort_default``) -- the same default the roster marks.
       Never ``None`` for this class, so the request always says what the
       screen says.
    3. Every other model (reasonday-d4): the saved word or the default the
       roster marks (``roster_defaults.roster_saved_level``); ``None`` for a
       model that offers no level and for a request without saved parameters.
    """
    from server.engine_rebuild import roster_defaults as _rd  # local: it imports this module
    if raw_request_effort:
        level = EFFORT_LABELS.get(str(raw_request_effort).lower().strip())
        if level is EffortLevel.MINIMAL and "minimal" not in _rd.carried_levels(model_config)["levels"]:
            return None
        if level is not EffortLevel.XHIGH or _pr.keeps_xhigh(model_config) or (
                "xhigh" in (getattr(model_config, "thinking_levels", ()) or ())):
            return level  # carbonrow R2: a Gemini row listing xhigh keeps it
        if not effort_is_depth_control(model_config):
            return None
        below = _pr.nearest_offered_below(model_config, "xhigh")
        return EFFORT_LABELS[below or roster_effort_default(model_config)]
    if not effort_is_depth_control(model_config):
        return _rd.roster_saved_level(agent_parameters, model_config)
    saved = str((agent_parameters or {}).get("reasoning_effort") or "").lower().strip()
    if saved in _pr.offered_effort_levels(model_config):
        return EFFORT_LABELS[saved]
    return EFFORT_LABELS[roster_effort_default(model_config)]


# ============================================================================
# PROVIDER-NATIVE EFFORT RESOLUTION
# ============================================================================
# Each provider exposes reasoning-budget control through a different API
# shape.  The per-provider resolver functions below accept the unified
# HyperRelay effort enum and return a kwargs dict whose keys are the
# provider's public API field names.  Callers merge the returned dict
# into their per-provider payload construction -- the shape of the merge
# is the caller's concern because every provider's payload is different.
#
# Any model without the supports_thinking capability produces an empty
# dict -- no reasoning channel means no knob to turn.  The public API
# field names (thinking.budget_tokens, reasoning_effort, thinking_config
# etc.) are dictated by provider contracts and are exempt from clean-room
# nomenclature rules (Section 4.5.5).

_ANTHROPIC_BUDGET_BY_LEVEL: dict[EffortLevel, int | None] = {
    EffortLevel.MINIMAL: None,   # no provider knob for this tier on Anthropic
    EffortLevel.LOW: None,
    EffortLevel.MEDIUM: 8_000,
    EffortLevel.HIGH: 16_000,
    EffortLevel.XHIGH: 24_000,
    EffortLevel.MAX: 32_000,
}

_OPENAI_ENUM_BY_LEVEL: dict[EffortLevel, str | None] = {
    EffortLevel.MINIMAL: None,   # "minimal" only where the profile lists it (_resolve_openai)
    EffortLevel.LOW: "low",
    EffortLevel.MEDIUM: "medium",
    EffortLevel.HIGH: "high",
    EffortLevel.XHIGH: "high",
    EffortLevel.MAX: "high",
}

# xAI's reasoning_effort words, lowest first. Which of them a model takes is
# its capability row's ``effort_tiers`` (the xAI model list's
# supportedEfforts / ``capabilities.reasoning_effort``), never its name
# (modelsense-floor attempt 3, item 5; sec-4.6).
_XAI_EFFORT_ORDER: tuple[EffortLevel, ...] = (
    EffortLevel.MINIMAL, EffortLevel.LOW, EffortLevel.MEDIUM,
    EffortLevel.HIGH, EffortLevel.XHIGH, EffortLevel.MAX,
)


def _resolve_anthropic(level: EffortLevel, _config: ModelConfig) -> dict:
    budget = _ANTHROPIC_BUDGET_BY_LEVEL.get(level)
    if budget is None:
        return {}
    return {"thinking": {"type": "enabled", "budget_tokens": budget}}


# An operator's explicit "this endpoint takes no reasoning level" (an empty
# list or only "none"), kept distinct from () = nothing declared.
NO_REASONING_DECLARED: tuple[str, ...] = ("none",)


def _resolve_openai(level: EffortLevel, config: ModelConfig) -> dict:
    # "minimal" is sent only to a model whose RESOLVED profile lists it in
    # effort_tiers (gpt-5 does; gpt-5.1 lists none / low / ... instead), never
    # by its name (reasonday-c A4); NO_REASONING_DECLARED (o1-mini, or an
    # override of ["none"] / []) sends no knob (reasonday-d3 D1).
    tiers = tuple(config.effort_tiers or ())
    if tiers == NO_REASONING_DECLARED:
        return {}
    if level is EffortLevel.MINIMAL and "minimal" in tiers:
        return {"reasoning_effort": "minimal"}
    value = _OPENAI_ENUM_BY_LEVEL.get(level)
    if value is None:
        return {}
    return {"reasoning_effort": value}


def _resolve_google(level: EffortLevel, _config: ModelConfig) -> dict:
    return gemini_budget_params(level.value)  # table: gemini_thinking_level


def _resolve_vertex(level: EffortLevel, _config: ModelConfig) -> dict:
    return gemini_budget_params(level.value, vertex=True)  # + MINIMAL / LOW


def xai_reasoning_effort(level: EffortLevel, config: ModelConfig) -> str | None:
    """The xAI ``reasoning_effort`` word for *level* (see ``_resolve_xai``), or
    None. Also used by ``xai_stream`` for a thinking budget."""
    return _resolve_xai(level, config).get("reasoning_effort")


def _resolve_xai(level: EffortLevel, config: ModelConfig) -> dict:
    """The xAI ``reasoning_effort`` for *level*: the level itself when the
    model's row lists it, else the nearest listed level below it, else none.

    A row listing no levels (grok-4 and the fast family, which reason on their
    own and 400 on the field; grok-3, grok-3-mini and any unknown id, for
    which no readable xAI source lists levels) gets no field -- the safe
    floor. The notice (``reasoning_notice``) tells the person when a level they
    set is not sent.
    """
    listed = {str(t).lower() for t in config.effort_tiers}
    at = _XAI_EFFORT_ORDER.index(level) if level in _XAI_EFFORT_ORDER else -1
    for candidate in reversed(_XAI_EFFORT_ORDER[: at + 1]):
        if candidate.value in listed:
            return {"reasoning_effort": candidate.value}
    return {}


def _resolve_deepseek(_level: EffortLevel, _config: ModelConfig) -> dict:
    # DeepSeek's reasoner surface has no exposed effort parameter; the
    # model reasons by default and cannot be throttled via the API.
    return {}


_EffortResolver = Callable[[EffortLevel, ModelConfig], dict]

_PROVIDER_EFFORT_RESOLVERS: dict[Provider, _EffortResolver] = {
    Provider.ANTHROPIC: _resolve_anthropic,
    Provider.OPENAI: _resolve_openai,
    Provider.GOOGLE: _resolve_google,
    # Vertex: the AI Studio tiers plus MINIMAL / LOW budgets (vertexsafe).
    Provider.VERTEX: _resolve_vertex,
    Provider.XAI: _resolve_xai,
    Provider.DEEPSEEK: _resolve_deepseek,
}


def _apply_env_effort_override(level: EffortLevel) -> EffortLevel:
    """HYPERRELAY_EFFORT_LEVEL replaces *level* when present and valid."""
    env_level_str = effort_level_env_override()
    if env_level_str is not None:
        # Map the raw string to an EffortLevel member by value.
        try:
            return EffortLevel(env_level_str)
        except ValueError:
            # Unreachable: effort_level_env_override only returns validated
            # strings, but guard defensively rather than crash.
            pass
    return level


def declared_thinking_level(
    level: EffortLevel,
    model_config: ModelConfig,
) -> str | None:
    """The asked level as the model's own thinking-level word, or None.

    A word only when the RESOLVED capability profile lists it in
    ``thinking_levels`` (Gemini 3.x declares minimal / low / medium /
    high); the id is never read, so a new model's manifest row is the whole
    onboarding and an unknown model (no levels) gets None -- the caller
    keeps its budget path.  The env override and the thinking-capability
    gate apply exactly as in ``resolve_effort_for_provider``.  A level above
    the profile's top goes out as the top (``level_word``: max is XHIGH on a
    row listing xhigh, carbonrow R2; HIGH on the rest, as the budget sent).
    """
    level = _apply_env_effort_override(level)
    if not model_config.supports_thinking and not always_enable_effort_override():
        return None
    declared = tuple(getattr(model_config, "thinking_levels", ()) or ())
    word = level_word(model_config, level.value).lower()
    return word if word in declared else None


def resolve_effort_for_provider(
    level: EffortLevel,
    model_config: ModelConfig,
) -> dict:
    """Translate a unified effort level into provider-native API kwargs.

    Resolution priority (highest to lowest):
    0. HYPERRELAY_EFFORT_LEVEL env var -- replaces *level* when present
       and valid.  Parsed from the raw string returned by
       ``effort_level_env_override()``.
    1. Caller-supplied *level* (after env-var substitution).

    Capability gate: the model must carry ``supports_thinking`` unless
    HYPERRELAY_ALWAYS_ENABLE_EFFORT is set to "1", in which case the
    gate is bypassed (intended for testing and provider validation).

    Returns a dict keyed by the target provider's public API parameter
    names (e.g., ``thinking`` for Anthropic, ``reasoning_effort`` for
    OpenAI and xAI, ``thinking_config`` for Google).  The caller merges
    the result into its own payload construction at provider-appropriate
    locations.

    EffortLevel.MAX is downgraded to EffortLevel.HIGH for a model whose
    profile does not list ``max`` (``is_max_effort_capable``), so a model
    without the largest tier is never sent its budget.

    An empty dict is returned when:
      * the model lacks ``supports_thinking`` capability (and the
        always-enable override is not set),
      * the target provider has no known effort resolver, or
      * the tier has no API knob there (Anthropic MINIMAL/LOW; Gemini MINIMAL/
        LOW on AI Studio only, Vertex has LOW_EFFORT_BUDGETS; xAI below its row).

    Callers must tolerate an empty dict as a no-op.
    """
    # --- Env-var layer (highest priority) ---
    level = _apply_env_effort_override(level)

    # --- Capability gate ---
    if not model_config.supports_thinking and not always_enable_effort_override():
        return {}

    resolver = _PROVIDER_EFFORT_RESOLVERS.get(model_config.provider)
    if resolver is None:
        return {}

    # Downgrade MAX to HIGH for models that do not support the full MAX budget.
    effective_level = level
    if level is EffortLevel.MAX and not _pr.max_runs_as_max(model_config):
        effective_level = EffortLevel.HIGH

    return resolver(effective_level, model_config)


# ============================================================================
# THE OPENAI RESPONSES WIRE: reasoning.effort FROM THE ASKED LEVEL
# ============================================================================
# The Responses API takes ``reasoning: {"effort": <value>}``.  The accepted
# values are PER MODEL (OpenAI reasoning guide, re-read 2026-09-25,
# developers.openai.com/api/docs/guides/reasoning: "Supported values are
# model-dependent and can include none, minimal, low, medium, high, xhigh,
# and max"; each model page lists its own subset).  Which subset a model
# takes is a capability-profile fact (the ``effort_tiers`` axis), never a
# list of model names here.  This tuple is the whole vocabulary, in order of
# increasing reasoning; tests pin every EffortLevel value and every manifest
# OpenAI ``effort_tiers`` value inside it.
OPENAI_REASONING_EFFORTS: tuple[str, ...] = (
    "none", "minimal", "low", "medium", "high", "xhigh", "max",
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReasoningWireDecision:
    """What one Responses request sends for reasoning, and why.

    ``effort`` is the ``reasoning.effort`` value, or None for no reasoning
    field.  ``asked`` is the word the request asked for, as sent (None when
    it asked nothing) -- recognised or not.  ``note`` is a plain sentence,
    never empty when ``effort`` differs from ``asked``.  ``refused`` means
    the run must not start: the nearest accepted level is more than one
    step ABOVE the ask, so sending it would silently cost more.
    """
    effort: str | None
    asked: str | None = None
    note: str = ""
    refused: bool = False


def _steps_up(frm: str, to: str) -> int:  # negative = *to* is below *frm*
    return OPENAI_REASONING_EFFORTS.index(to) - OPENAI_REASONING_EFFORTS.index(frm)


def nearest_openai_effort(asked: str, accepted: Iterable[str]) -> str | None:
    """The accepted value closest to *asked*; a tie goes to the HIGHER level.

    ``none`` is a target only for an ask of ``none``: asking for a level is
    asking for reasoning, so such an ask is never turned into no reasoning.
    None when *asked* is not a word of the vocabulary or nothing usable is
    accepted.
    """
    order = OPENAI_REASONING_EFFORTS
    if asked not in order:
        return None
    allowed = set(accepted)
    usable = [v for v in order if v in allowed and (v != "none" or asked == "none")]
    if not usable:
        return None
    target = order.index(asked)
    return min(usable, key=lambda v: (abs(order.index(v) - target), -order.index(v)))


def budget_path_levels() -> tuple[str, ...]:
    """What the budget path can produce (openai_stream's thresholds + ceiling):
    the values a reasoning model whose profile lists no levels was always sent."""
    from server.engine_rebuild.openai_stream import (  # local: it imports this module
        _EFFORT_CEILING, _EFFORT_THRESHOLDS,
    )
    return tuple(dict.fromkeys([lv for _, lv in _EFFORT_THRESHOLDS] + [_EFFORT_CEILING]))


def _decide_default(
    model_id: str, declared: tuple[str, ...], legacy: str | None,
) -> ReasoningWireDecision:
    # No level asked: the budget value, bound by what the model declares.
    if legacy is None or not declared:
        return ReasoningWireDecision(legacy)
    if declared == NO_REASONING_DECLARED:
        return ReasoningWireDecision(None)
    sent = nearest_openai_effort(legacy, declared)
    if sent == legacy:
        return ReasoningWireDecision(sent)
    if sent is None or _steps_up(legacy, sent) > 1:
        return ReasoningWireDecision(None, None, (
            f"No reasoning level was sent: the default level '{legacy}' is not one "
            f"model '{model_id}' accepts ({', '.join(declared)})."
        ))
    return ReasoningWireDecision(sent, None, (
        f"The default reasoning level '{legacy}' is not accepted by model "
        f"'{model_id}'; sent the nearest accepted level '{sent}'."
    ))


def decide_openai_reasoning(
    asked: str | None,
    model_config: ModelConfig,
    *,
    legacy_effort: str | None,
    budget_levels: tuple[str, ...],
    thinking_disabled: bool,
) -> ReasoningWireDecision:
    """The reasoning decision for one OpenAI Responses request.

    * No level asked: *legacy_effort* (the budget value the path has always
      sent when thinking is ENABLED, else None), bound by the model's
      declared levels.
    * A level asked (any word -- a typo too): HYPERRELAY_EFFORT_LEVEL still
      wins, the thinking switch still wins, an unknown word falls back to the
      no-ask decision with a note, then the nearest value in the model's
      ``effort_tiers``.  A reasoning model whose profile lists no tiers
      (thinking ENABLED, e.g. o3) uses *budget_levels*.  Anything else is the
      safe floor: no reasoning field, and the note says the level was not
      sent.  A nearest level more than one step ABOVE the ask is refused.
    """
    model_id = model_config.model_id
    declared = tuple(v for v in model_config.effort_tiers if v in OPENAI_REASONING_EFFORTS)
    if asked is None:
        return _decide_default(model_id, declared, legacy_effort)
    env_word = effort_level_env_override()
    word = env_word or asked
    env_note = (
        f"Reasoning level '{asked}' was replaced by '{word}' from HYPERRELAY_EFFORT_LEVEL. "
        if word != asked else ""
    )
    if thinking_disabled:
        return ReasoningWireDecision(None, asked, (
            f"{env_note}Reasoning level '{word}' was not sent: thinking is switched "
            f"off on this server (HYPERRELAY_DISABLE_THINKING)."
        ))
    if word not in OPENAI_REASONING_EFFORTS:
        fallback = _decide_default(model_id, declared, legacy_effort)
        sent = f"sent the default '{fallback.effort}'" if fallback.effort else "sent no level"
        return ReasoningWireDecision(fallback.effort, asked, (
            f"Reasoning level '{asked}' is not a reasoning level (use one of: "
            f"{', '.join(OPENAI_REASONING_EFFORTS)}); {sent}. {fallback.note}"
        ).strip())
    accepted = declared or (budget_levels if legacy_effort is not None else ())
    sent = None if declared == NO_REASONING_DECLARED else nearest_openai_effort(word, accepted)
    if sent is None:
        why = (
            "it declares that it takes no reasoning level"
            if declared == NO_REASONING_DECLARED else
            "it does not declare which reasoning levels it accepts. For a custom "
            "endpoint, list them in the agent's capability_overrides.effort_tiers"
        )
        return ReasoningWireDecision(None, asked, (
            f"{env_note}Reasoning level '{word}' was not sent to model '{model_id}': {why}."
        ))
    if sent == word:
        return ReasoningWireDecision(sent, asked, env_note.strip())
    if _steps_up(word, sent) > 1:
        return ReasoningWireDecision(None, asked, (
            f"{env_note}Refused: reasoning level '{word}' is not accepted by model "
            f"'{model_id}', and the nearest level it accepts, '{sent}', is more than "
            f"one step higher and would cost more than asked. Ask for a level it "
            f"accepts ({', '.join(accepted)})."
        ), refused=True)
    return ReasoningWireDecision(sent, asked, (
        f"{env_note}Reasoning level '{word}' is not accepted by model '{model_id}'; "
        f"sent the nearest accepted level '{sent}'."
    ))


def reasoning_decision(context) -> ReasoningWireDecision:
    """What this Responses request sends as ``reasoning.effort``, and a note
    when the asked level was changed or not sent.  OpenAI only; every other
    provider gets ``effort=None`` (xAI must never receive an OpenAI reasoning
    object).  *context* is a ``turn_handler.TurnContext`` (not imported: that
    module imports this one).  The ask is the parser's raw word
    (``model_config.effort_asked``), else the context's ``effort_level``.
    Public so a caller can refuse a run whose asked level did not reach the
    wire before any call is made."""
    from server.engine_rebuild.openai_stream import _effort_from_budget  # local: cycle
    from server.engine_rebuild.thinking_config import ThinkingMode

    cfg = context.model_config
    if cfg.provider is not Provider.OPENAI:
        return ReasoningWireDecision(effort=None)
    spec = context.thinking_spec
    legacy = _effort_from_budget(spec.budget_tokens) if spec.mode is ThinkingMode.ENABLED else None
    level = context.effort_level
    asked = cfg.effort_asked or (level.value if level is not None else None)
    return decide_openai_reasoning(
        asked, cfg, legacy_effort=legacy, budget_levels=budget_path_levels(),
        thinking_disabled=should_disable_thinking(),
    )


def declared_effort_tiers(model: str, provider: str, declared: list | tuple) -> tuple[str, ...]:
    """The reasoning levels an operator declared for a custom-endpoint model.

    An empty list, or only ``none``, is ``NO_REASONING_DECLARED``.  Values
    outside the OpenAI vocabulary are dropped and logged, never sent; a list
    of only such values declares nothing (``()``).  The rest resolve THROUGH
    the capability profile (the declaration is the profile's USER layer for
    the ``effort_tiers`` axis only -- no other axis is widened at the wire).
    """
    from server.engine_rebuild.capabilities import resolve  # local: leaf->spine

    words = [str(v).strip().lower() for v in declared]
    kept = tuple(dict.fromkeys(w for w in words if w in OPENAI_REASONING_EFFORTS))
    dropped = [w for w in words if w not in OPENAI_REASONING_EFFORTS]
    if dropped:
        _log.warning(
            "model %r: declared reasoning levels %r are not OpenAI reasoning "
            "levels and are ignored (accepted words: %s)",
            model, dropped, ", ".join(OPENAI_REASONING_EFFORTS),
        )
    if not words or kept == NO_REASONING_DECLARED:
        return NO_REASONING_DECLARED
    if not kept:
        return ()
    profile = resolve(model, {
        "provider": provider, "model": model,
        "capability_overrides": {"effort_tiers": list(kept)},
    })
    return tuple(v for v in profile.effort_tiers if v in OPENAI_REASONING_EFFORTS)


def _declaration_source(data: dict, agent_cfg: dict | None, model: str):
    """``(declared list or None, error_dict or None)`` for a custom endpoint.

    The body's ``capability_overrides`` wins (validated whole); else the agent
    record's, ONLY when that record is for this model (the roster falls back
    to the active agent).  A hand-edited record's ``effort_tiers`` is validated
    the same way -- a clear 400, never a crash; non-object overrides declare
    nothing here (other axes are not this path's to judge)."""
    from server.agent_record_validation import validate_capability_fields

    body = data.get("capability_overrides")
    if body is not None:
        ok, msg = validate_capability_fields({"capability_overrides": body})
        if not ok:
            return None, {"error": "invalid_field", "field": "capability_overrides", "message": msg}
        return body.get("effort_tiers"), None
    if not agent_cfg or agent_cfg.get("model") != model:
        return None, None
    saved = agent_cfg.get("capability_overrides")
    if not isinstance(saved, dict) or "effort_tiers" not in saved:
        return None, None
    ok, msg = validate_capability_fields(
        {"capability_overrides": {"effort_tiers": saved["effort_tiers"]}})
    if not ok:
        return None, {
            "error": "invalid_field", "field": "agent.capability_overrides.effort_tiers",
            "message": (
                f"This agent's saved list of reasoning levels is not valid ({msg}). "
                f"Save it as a list of words such as [\"low\", \"medium\", \"high\"]."
            ),
        }
    return saved["effort_tiers"], None


def apply_request_reasoning(
    data: dict, agent_cfg: dict | None, model_config: ModelConfig, base_url: str,
) -> tuple[ModelConfig | None, dict | None]:
    """The parser's one call for the Responses reasoning inputs: ``(config,
    None)`` or ``(None, error_dict)``.  OpenAI only; other providers pass
    untouched.  Records the body's raw effort word in ``effort_asked``
    (stripped, lower-cased -- recognised or not) and, for a custom endpoint
    only, the declared ``effort_tiers``."""
    if model_config.provider is not Provider.OPENAI:
        return model_config, None
    if (base_url or "").strip():
        declared, err = _declaration_source(data, agent_cfg, model_config.model_id)
        if err is not None:
            return None, err
        if declared is not None:
            tiers = declared_effort_tiers(model_config.model_id, "openai", declared)
            model_config = dataclasses.replace(model_config, effort_tiers=tiers)
    raw = data.get("effort_level")
    asked = "" if raw is None else str(raw).strip().lower()
    if asked:
        model_config = dataclasses.replace(model_config, effort_asked=asked)
    return model_config, None
