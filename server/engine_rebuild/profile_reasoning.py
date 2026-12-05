"""Rebuild Engine -- which reasoning field a request carries, from the profile.

reasonday-c (A4, plan docs/PLANS/rebuild-engine/
2026-11-17-reasonday-c-no-name-gates-and-the-loop-words.md). Two request
paths used to decide reasoning by the model's NAME: the OpenAI
chat-completions bridge (``openai_stream``) sent ``reasoning_effort`` only to
ids starting o1 / o3 / o4 / gpt-5, minus ``o1-mini``; the old non-streaming
route (``server/routes/external_ai_nonstream.py``) chose Gemini's level or
budget by ``"gemini-3"`` / ``"gemini-2"`` in the id. A model a provider
ships tomorrow got nothing. Both read the RESOLVED capability profile here
(CLAUDE.md sec-4.6): a new manifest row, or the provider's route facts, is
the whole onboarding, and a model the profile says does not reason gets no
field -- the safe floor.
"""
from __future__ import annotations

from typing import Any

from server.engine_rebuild.capabilities import resolver
from server.engine_rebuild.gemini_thinking_level import (
    _LEVEL_ORDER, BUDGET_CONTROL, LEVEL_CONTROL, level_word, thinking_control,
)
from server.engine_rebuild.model_router import ModelConfig, Provider, detect_provider

# The level the old route sent when the agent named none (unchanged).
_NONSTREAM_DEFAULT_LEVEL = "high"

# reasonday-d1: a Claude model's effort range is DATA on its row. Six name
# sets used to decide it (effort_system: which ids take output_config.effort,
# which keep xhigh, which take max, which default to medium; api_headers: the
# interleaved-thinking beta; thinking_config: interleaving), so a Claude model
# released tomorrow lost xhigh and the loop refused it. The words below are
# Anthropic's whole effort vocabulary, lowest first (platform.claude.com/docs/
# en/build-with-claude/effort, read 2026-11-17); which a model takes is its
# profile's ``effort_tiers``.
EFFORT_WORDS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
# A depth-control model whose profile lists no levels keeps the four the
# roster always offered; one that states no default runs at ``high``, the
# effort page's default "on every model that supports effort" except the rows
# that say otherwise (claude-opus-5-5's ``effort_default``).
_UNLISTED_LEVELS: tuple[str, ...] = ("low", "medium", "high", "max")
FALLBACK_EFFORT_DEFAULT = "high"


def profile_of(model_id: Any) -> Any:
    """The record-less profile ``model_router.get_model_config`` reads: for a
    bare id, an object without an axis, or a ModelConfig whose axis says "ask
    the profile"."""
    from server.engine_rebuild.capabilities import resolve
    mid = model_id if isinstance(model_id, str) else ""
    return resolve(mid, {"provider": detect_provider(mid).value, "model": mid})


# A ModelConfig field holding this value has no answer of its own (a legacy
# constructor that named neither axis): the profile answers (modelcfgaxes).
_ASK_PROFILE: dict[str, Any] = {"effort_default": "", "interleaved_beta_unneeded": None}


def _axis(subject: Any, name: str) -> Any:
    """*name* from the config or profile in hand when it carries the axis;
    otherwise (an id, an object without it, or a ModelConfig whose field is
    the "ask the profile" default) from the same record-less resolution that
    config was built from."""
    if not isinstance(subject, str) and hasattr(subject, name):
        value = getattr(subject, name)
        if not (isinstance(subject, ModelConfig) and name in _ASK_PROFILE
                and value == _ASK_PROFILE[name]):
            return value
    mid = subject if isinstance(subject, str) else getattr(subject, "model_id", "")
    return getattr(profile_of(mid), name)


def effort_words(model_config: Any) -> tuple[str, ...]:
    """The effort words the profile lists, in EFFORT_WORDS order."""
    tiers = {str(t).lower() for t in (getattr(model_config, "effort_tiers", ()) or ())}
    return tuple(w for w in EFFORT_WORDS if w in tiers)


def offered_effort_levels(model_config: Any) -> list[str]:
    """What a depth-control model offers: its listed words, else the four."""
    return list(effort_words(model_config) or _UNLISTED_LEVELS)


def takes_effort_field(model_config: Any) -> bool:
    """An Anthropic request may carry ``output_config.effort`` for a model whose
    profile states effort AND lists its levels (a manual-budget model such as
    Opus 4.6); the depth-control class is the caller's other way in."""
    return (getattr(model_config, "provider", None) is Provider.ANTHROPIC
            and bool(getattr(model_config, "supports_effort", False))
            and bool(effort_words(model_config)))


def keeps_xhigh(model_config: Any) -> bool:
    """An asked xhigh is kept only where the profile states effort and lists
    xhigh (an OpenAI or Gemini row states no output_config effort: its own
    path reads the raw ask)."""
    return (bool(getattr(model_config, "supports_effort", False))
            and "xhigh" in effort_words(model_config))


def takes_max(model_config: Any) -> bool:
    """The profile states effort and lists max (a learned refusal of the
    effort field clears ``supports_effort``, and with it max)."""
    return (bool(getattr(model_config, "supports_effort", False))
            and "max" in effort_words(model_config))


def max_runs_as_max(model_config: Any) -> bool:
    """MAX keeps its own tier only where the request carries the level itself
    (``takes_effort_field``: Anthropic's output_config.effort) for a model
    that takes max. Elsewhere -- Vertex's Gemini-shaped Claude body, any
    budget-only wire -- MAX runs as HIGH, as it always has there."""
    return takes_max(model_config) and takes_effort_field(model_config)


def budget_below_cap(thinking_cfg: Any, cap: Any, model_config: Any) -> Any:
    """A REST thinkingConfig whose thinkingBudget reaches the request's
    maxOutputTokens, brought under it by the Anthropic direct path's own clamp
    (minimum 1024, below max_tokens). If no valid budget fits, the request
    goes without thinkingConfig (the clamp logs it). A budget below the cap,
    a dynamic one (-1) or an unknown cap (None) is left as it is. Only a model
    whose profile says Anthropic (``capability_family``) is clamped: Gemini
    rows send what they always sent (their budget-versus-cap question is
    IMPROVEMENTS row 424)."""
    budget = thinking_cfg.get("thinkingBudget") if isinstance(thinking_cfg, dict) else None
    if not isinstance(budget, int) or not isinstance(cap, int) or budget < cap:
        return thinking_cfg
    if _axis(model_config, "capability_family") != Provider.ANTHROPIC.value:
        return thinking_cfg
    from server.engine_rebuild.anthropic_thinking import _clamp_thinking_budget  # local: leaf
    clamped = _clamp_thinking_budget(budget, cap, str(getattr(model_config, "model_id", "")))
    return None if clamped is None else {**thinking_cfg, "thinkingBudget": clamped}


def effort_default(model_config: Any) -> str:
    """The level a depth-control model runs at when nothing is saved: the
    row's ``effort_default`` when it offers that level, else ``high``, else
    the highest offered level below it."""
    levels = offered_effort_levels(model_config)
    stated = str(_axis(model_config, "effort_default") or "")
    if stated.lower() in levels:
        return stated.lower()
    if FALLBACK_EFFORT_DEFAULT in levels:
        return FALLBACK_EFFORT_DEFAULT
    below = [w for w in levels if EFFORT_WORDS.index(w) < EFFORT_WORDS.index("high")]
    return (below or levels)[-1]


def nearest_offered_below(model_config: Any, word: str) -> str | None:
    """The highest offered level at or below *word*, or None."""
    at = EFFORT_WORDS.index(word) if word in EFFORT_WORDS else -1
    fits = [w for w in offered_effort_levels(model_config) if EFFORT_WORDS.index(w) <= at]
    return fits[-1] if fits else None


def needs_interleaved_beta(model_id: Any) -> bool:
    """Manual thinking carries Anthropic's interleaved-thinking beta header
    unless the row says the header does nothing for this model; the floor (a
    model with no row) keeps sending it -- the API ignores it where unneeded
    (extended-thinking page, read 2026-11-17)."""
    return not bool(_axis(model_id, "interleaved_beta_unneeded"))


def interleaves_thinking(model_id: Any) -> bool:
    """A Claude model that thinks interleaves its thinking with tool calls
    when it thinks adaptively (automatic) or its row does not say the
    interleaved beta is useless to it (Haiku 4.5 cannot interleave;
    extended-thinking page, read 2026-11-17). A ModelConfig answers the
    interleaved fact itself (``_axis``); the family, thinking and adaptive
    facts come from its id's profile, as before."""
    is_profile = (hasattr(model_id, "interleaved_beta_unneeded")
                  and not isinstance(model_id, ModelConfig))
    p = model_id if is_profile else profile_of(getattr(model_id, "model_id", model_id))
    unneeded = (_axis(model_id, "interleaved_beta_unneeded")
                if isinstance(model_id, ModelConfig) else p.interleaved_beta_unneeded)
    return (p.capability_family == Provider.ANTHROPIC.value and bool(p.thinking_supported)
            and bool(p.thinking_adaptive or not unneeded))


def _route_lists_effort_words(route: str) -> bool:
    """True when *route*'s row in ``route_facts.json`` lists the provider's
    ``reasoning_effort`` words (``effort_tiers``): the provider's knob."""
    return bool((resolver._cached_route_facts().get(route) or {}).get("effort_tiers"))


def _thinking_from(model_config: Any) -> Any:
    """The layer that decided ``thinking_supported`` when the id is resolved
    as the request parser resolves it (no record), or None when the profile
    in hand says otherwise (the person or the provider's listing changed it)."""
    from server.engine_rebuild.capabilities import resolve
    profile = resolve(getattr(model_config, "model_id", ""), {})
    if profile.thinking_supported != getattr(model_config, "supports_thinking", None):
        return None
    return profile.provenance.get("thinking_supported")


def takes_reasoning_effort(model_config: Any) -> bool:
    """True when an OpenAI-shaped request for this model carries
    ``reasoning_effort``.

    * The profile must say the model reasons (``supports_thinking``), and
      must not declare only ``none`` (``NO_REASONING_DECLARED``: an old
      preview such as o1-mini, or an operator's "this endpoint takes no
      level").
    * A route that lists the provider's words (``openai``) takes the field
      for every model it serves that reasons.
    * A route that states no knob (``openai_compat``, ``ollama``,
      ``lmstudio``) takes it only on the model's OWN facts: the reasoning
      knob another provider's route lent an id by its name (a local
      ``gpt-oss:20b`` resolved as an OpenAI id) does not count; a stated
      level (``supports_effort`` or ``effort_tiers``) does; and so does a
      known row (MANIFEST) of a family whose route lists the words (a
      ``gpt-5-mini`` behind a compatible endpoint). A local server's
      thinking model states none of these and keeps today's body.
    """
    from server.engine_rebuild.capabilities.profile import Layer
    from server.engine_rebuild.effort_system import NO_REASONING_DECLARED  # local: cycle
    if not getattr(model_config, "supports_thinking", False):
        return False
    tiers = tuple(getattr(model_config, "effort_tiers", ()) or ())
    if tiers == NO_REASONING_DECLARED:
        return False
    provider = getattr(model_config, "provider", None)
    if _route_lists_effort_words(str(getattr(provider, "value", provider) or "")):
        return True
    layer = _thinking_from(model_config)
    if layer is Layer.ROUTE:
        return False
    if getattr(model_config, "supports_effort", False) or tiers:
        return True
    family, _mid = resolver.route_and_id(getattr(model_config, "model_id", ""))
    return layer is Layer.MANIFEST and _route_lists_effort_words(family)


def gemini_fields_for(model_config: Any, asked: Any) -> dict[str, Any]:
    """The non-streaming route's Gemini thinking fields for *model_config*:
    a level word when the profile lists levels, the dynamic budget (-1) when
    it takes a budget, nothing otherwise (``thinking_control``; a guessed
    knob is a 400 for one of the two kinds). The level is one the model
    declares (``level_word``); a word outside Gemini's set (``xhigh``,
    ``max``, junk, none) asks for the old default, ``high``."""
    control = thinking_control(model_config)
    if control == BUDGET_CONTROL:
        return {"thinking_budget_token_count": -1}
    if control != LEVEL_CONTROL:
        return {}
    want = asked.strip().lower() if isinstance(asked, str) else ""
    if want not in _LEVEL_ORDER:
        want = _NONSTREAM_DEFAULT_LEVEL
    return {"thinking_level": level_word(model_config, want)}


def gemini_thinking_fields(model_id: Any, asked: Any) -> dict[str, Any]:
    """``gemini_fields_for`` on *model_id*'s resolved profile."""
    from server.engine_rebuild.model_router import get_model_config
    return gemini_fields_for(get_model_config(model_id if isinstance(model_id, str) else ""),
                             asked)
