"""A model's defaults, as the roster shows them and the request honours them.

settingslift S5 (spec C14 + the LA's S5 lines). Two things live here:

* ``roster_defaults_for`` -- what the roster's "Defaults for <model>" panel
  offers for one (provider, model): the Effort levels and the marked default
  (derived in ``effort_system``), and the model's own reply limit for
  Longest reply. Served by
  ``GET /api/engine-rebuild/agent-capabilities/roster-defaults``.
* ``carried_levels`` / ``roster_saved_level`` (reasonday-d4) -- which levels a
  non-Claude model's request carries from the roster's saved word, read from
  the capability route's own reader, and the level a request runs at.
* ``longest_reply_tokens`` -- the one rule that turns the saved Longest reply
  into the request's output cap. ``parse_stream_request`` applies it to the
  request's ``ModelConfig.max_output_tokens``, which every Rebuild bridge
  already sends as its provider's output-limit field.

Saved shape on ``agent.parameters``: ``max_tokens_mode`` is ``"auto"``,
``"max"`` or ``"custom"``; ``max_tokens`` carries the number for ``custom``.
Only ``custom`` changes the request. A ``max_tokens`` saved by the older knob
with no mode is left alone on purpose: that knob never reached a Rebuild
request, and its saved value was usually the model's limit copied in by the
form, not a choice.
"""
from __future__ import annotations

import dataclasses

from server.engine_rebuild.catalog import get_marketing_name
from server.engine_rebuild.effort_system import (
    EFFORT_LABELS, EffortLevel, resolve_effort_for_provider, roster_effort_options,
)
from server.engine_rebuild.env_resolution import should_disable_thinking
from server.engine_rebuild.model_router import (
    REASONING_OUTPUT_FLOOR, ModelConfig, Provider, get_model_config, request_output_cap,
)
from server.engine_rebuild.request_self_heal import learned_cap

LONGEST_REPLY_MODES: frozenset[str] = frozenset({"auto", "max", "custom"})
# The smallest Custom cap: OpenAI's Responses API refuses a very small
# max_output_tokens, so a Custom number below this is raised to it (the
# roster's box shows the same floor, served by ``roster_defaults_for``).
LONGEST_REPLY_FLOOR = 256


def longest_reply_tokens(parameters: dict | None, model_max: int) -> int | None:
    """The output cap a saved Longest reply asks for, or ``None`` to keep the
    model's own limit. Raised to ``LONGEST_REPLY_FLOOR``, then clamped to
    ``model_max`` (never above what the model can write)."""
    if not isinstance(parameters, dict) or parameters.get("max_tokens_mode") != "custom":
        return None
    try:
        wanted = int(parameters.get("max_tokens"))
    except (TypeError, ValueError):
        return None
    if wanted < 1:
        return None
    return min(max(wanted, LONGEST_REPLY_FLOOR), int(model_max))


def apply_longest_reply(parameters: dict | None, config: ModelConfig) -> ModelConfig:
    """*config* with the person's saved Longest reply as its output cap (the
    parser's call), else unchanged. For a model whose limit nobody knows
    (``max_output_known`` False) the choice is bounded by
    ``REASONING_OUTPUT_FLOOR``, not the 4096 safe-floor placeholder, and the
    cap it sets is then a known one, so every bridge sends it
    (modelsense-floor attempt 2), marked as the person's own
    (``max_output_chosen``): a provider that names a lower ceiling lowers it
    and the person is told (attempt 4)."""
    bound = config.max_output_tokens if config.max_output_known else max(
        config.max_output_tokens, REASONING_OUTPUT_FLOOR)
    cap = longest_reply_tokens(parameters, bound)
    if cap is None:
        return config
    return dataclasses.replace(config, max_output_tokens=cap, max_output_known=True,
                               max_output_chosen=not config.max_output_known)


def _cap_required(provider: str) -> bool:
    """Whether *provider*'s bridge must put a number on the wire even when the
    limit is unknown -- the same ``required=`` the bridges pass to
    ``request_output_cap`` (the Anthropic Messages API needs ``max_tokens``;
    a local server's own default can be tiny). Pinned against every bridge's
    real request body by ``tests/test_modelsense.py``
    (``test_the_served_unknown_cap_is_the_cap_the_bridge_sends``)."""
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS  # local: leaf->route
    return provider == "anthropic" or provider in KEYLESS_PROVIDERS


# ---------------------------------------------------------------------------
# Effort for every model (reasonday-d4): which levels the request CARRIES
# ---------------------------------------------------------------------------
# The roster panel and the request read one answer: the levels the model's
# resolved profile offers on the axis its route uses (agent_capabilities.
# effort_offer -- the capability route's own reader -- or the profile's
# thinking_levels), in the model's own words, kept to the words a request's
# EffortLevel can carry (GPT's "none" cannot). Claude is not read here: its
# depth-control class keeps its own rule (effort_system), and its other models'
# requests do not carry a roster level -- both exactly as before this job.

def _default_of(levels: list[str], stated: object) -> str:
    stated = str(stated or "").strip().lower()
    if stated in levels:
        return stated
    return "medium" if "medium" in levels else levels[-1]


def carried_levels(config: ModelConfig) -> dict:
    """``{"key", "levels", "default"}`` for a model whose request carries the
    roster's saved word -- ``key`` is the saved parameter it reads (the chat
    box's chips write the same one) -- else ``{"levels": [], "reason"}`` with
    ``reason`` ``"budget"`` (thought of by a token budget, not a level) or
    ``"none"`` (no thinking setting)."""
    from server.engine_rebuild.agent_capabilities import effort_offer  # local: it imports effort_system
    from server.engine_rebuild.profile_reasoning import _axis

    family = _axis(config, "capability_family")
    levels: list[str] = []
    key, stated = "reasoning_effort", None
    if family != Provider.ANTHROPIC.value:
        _knob, _max, offered, stated = effort_offer(
            config, _axis(config, "effort_default"), is_anthropic=False)
        levels = [w for w in offered if w in EFFORT_LABELS]
        if not levels and config.supports_thinking:
            key, stated = "thinking_level", config.thinking_level_default
            levels = [w for w in (config.thinking_levels or ()) if w in EFFORT_LABELS]
    if levels:
        return {"key": key, "levels": levels, "default": _default_of(levels, stated)}
    # "budget" only where the request really carries a budget (tested by
    # behaviour, as the effort knob is): grok-4 reasons on its own -> "none".
    sent = resolve_effort_for_provider(EffortLevel.HIGH, config)
    budget = "budget_tokens" in (sent.get("thinking") or {}) or "thinking_budget" in (
        sent.get("thinking_config") or {})
    return {"levels": [], "reason": "budget" if budget else "none"}


def roster_saved_level(parameters: dict | None, config: ModelConfig) -> EffortLevel | None:
    """The level a non-Claude request runs at from the agent's saved word
    (``resolve_request_effort`` step 3): ``reasoning_effort`` when this model
    offers it, else -- for a model on the thinking-level axis -- the older
    ``thinking_level`` key a Google agent's form and the chat box write, else
    the model's default. Read only. None for a model whose request carries no
    roster level, and for a request with no saved parameters at all (not a
    roster agent: the old no-ask path, unchanged), and whenever the operator's
    ``HYPERRELAY_DISABLE_THINKING`` switch is on: the roster's default must
    never turn thinking on under it (reasonday-d4 fix round 1)."""
    if not isinstance(parameters, dict) or should_disable_thinking():
        return None
    offer = carried_levels(config)
    if not offer["levels"]:
        return None
    keys = ["reasoning_effort"] + (["thinking_level"] if offer["key"] == "thinking_level" else [])
    for name in keys:
        word = parameters.get(name)
        if isinstance(word, str) and word.strip().lower() in offer["levels"]:
            return EFFORT_LABELS[word.strip().lower()]
    return EFFORT_LABELS[offer["default"]]


def _refused(provider: str, model: str) -> bool:
    """The provider refused this model's level field and it was remembered
    (reasonday-b's learned layer decided the axis)."""
    from server.engine_rebuild.capabilities import resolve
    from server.engine_rebuild.capabilities.profile import Layer

    prov = resolve(model, {"provider": provider, "model": model}).provenance
    return any(prov.get(axis) is Layer.LEARNED for axis in ("thinking_levels", "effort_supported"))


def roster_defaults_for(provider: str, model: str) -> dict:
    """The panel's description of one model's defaults (JSON-ready).

    ``longest_reply.model_max_known`` says whether the model's reply limit is
    a fact. When it is not, ``model_max`` is the Custom box's upper bound
    (``REASONING_OUTPUT_FLOOR``, the bound ``apply_longest_reply`` enforces --
    never the safe floor's 4,096 placeholder) and ``unknown_cap`` is what the
    request really carries without a Custom choice: ``None`` (no cap, the
    provider's own default) or the number a provider that requires one gets
    (modelsense-floor attempt 3). Once the provider has NAMED the model's
    limit (a 400 the self-heal read, ``request_self_heal.learned_cap``), that
    limit is served as the model's own, with ``learned_limit`` (attempt 4):
    it is what every later request carries.

    ``effort`` is ``roster_effort_options`` on the config the request starts
    from (the parser's own provider rule for Vertex and the keyless routes),
    so the marked default is the level a new chat runs at; a model whose
    level field the provider refused says so (``reason`` ``"refused"``)."""
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS  # local: leaf->route

    config = get_model_config(model)
    if provider in KEYLESS_PROVIDERS or provider == Provider.VERTEX.value:
        config = dataclasses.replace(config, provider=Provider(provider))
    effort = roster_effort_options(config)
    if not effort["wired"]:
        effort["reason"] = "refused" if _refused(provider, model) else carried_levels(config)["reason"]
    known = bool(config.max_output_known)
    learned = None if known else learned_cap(provider, config.model_id)
    reply = {
        "wired": True,
        "model_max": int(config.max_output_tokens) if known else REASONING_OUTPUT_FLOOR,
        "floor": LONGEST_REPLY_FLOOR,
        "model_max_known": known,
        "unknown_cap": None if known else request_output_cap(
            config, required=_cap_required(provider)),
    }
    if learned is not None:
        reply.update(model_max=learned, model_max_known=True, unknown_cap=None,
                     learned_limit=learned)
    return {
        "provider": provider,
        "model": model,
        "display_name": get_marketing_name(model),
        "effort": effort,
        "longest_reply": reply,
    }
