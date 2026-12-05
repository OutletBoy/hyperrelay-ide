"""gemini_field_retry -- Gemini direct (AI Studio) learns a refused field once.

reasonday-b (A3; folds ide-22-newmodels-gemini). A model with no row of its
own is sent the thinking level or budget its line's newest model takes
(ASSUMED) or its route states (ROUTE). When Google answers a 400 naming a
field this request carried BECAUSE of one of those axes, the refusal is
learned for that model (``capabilities/learned.py``), this turn is sent ONCE
more without it, and the person reads one plain line -- the same drop /
retry once / remember / one line ``provider_field_retry.run_vertex`` gives
Vertex, with its recording (``_record``: only an inferred axis is ever saved),
its error reading and its words.

What a 400 names, and what is learned (only where ASSUMED or ROUTE decided it):

* the thinking level (``thinking_level``, ``thinkingLevel``, "thinking level")
  or the thinking budget, when that knob was sent: the level list and the
  budget knob, so the retry and every later turn send no knob at all --
  ``includeThoughts`` alone, valid for both kinds (gemini_thinking_level);
* the thinking config as a whole (``thinkingConfig``, ``include_thoughts``):
  thinking and effort off, as on Vertex;
* the output limit (``maxOutputTokens``): the limit is left unset.

A level or budget word in the error is always read as that knob, never as the
whole config (Google names a nested field by its path,
``thinking_config.thinking_level``). A request built before its refusal was
learned (another chat, the outer transient retry, a key rotation) still
carries the field: it is dropped again and the turn retried once, learning
nothing new and showing no second line (fix round 1, F1).

Every other 400 -- no body, a body we cannot read, a name past ``BODY_CAP``,
a field we did not send, an axis the model's own row, the provider's listing
or the person decided -- and every other status is raised unchanged. Nothing
is retried once any event reached the person, and the retry is never retried.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any, NamedTuple

from server.engine_rebuild.capabilities import learned
from server.engine_rebuild.capabilities.manifest import normalize_model_id
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.provider_field_retry import (
    _THINKING_OFF, _record, _vertex_text, _wire_profile, inferred_axes, spoken_name,
    vertex_notice_text,
)
from server.engine_rebuild.stream_events import ModelNotice, StreamEvent, TurnError

# Each field in every spelling Google uses in its errors (snake, camel, words).
_LEVEL = re.compile(r"thinking[_ ]?level", re.I)
_BUDGET = re.compile(r"thinking[_ ]?budget", re.I)
_WHOLE = re.compile(r"thinking[_ ]?config|include[_ ]?thoughts", re.I)
_LIMIT = re.compile(r"max[_ ]?output[_ ]?tokens", re.I)

_KNOBS = ("thinking_levels", "thinking_budget_control")
_NO_KNOB = {"thinking_levels": (), "thinking_budget_control": False}
_UNSET = object()

# (the denials that are NEW to learn, the context to retry with, the plain label)
Refusal = tuple[dict[str, Any], Any, str]


class Known(NamedTuple):
    """What the wire's view of one model owes, read when its 400 arrives."""
    inferred: frozenset[str]        # decided by ASSUMED or ROUTE: may be learned
    droppable: frozenset[str]       # inferred, or a refusal already learned (fix1 F1)
    stored: dict[str, Any]          # the denials learned.py already holds

    def new(self, denies: dict[str, Any]) -> dict[str, Any]:
        """The denials worth recording: inferred, and not already held."""
        return {a: v for a, v in denies.items()
                if a in self.inferred and self.stored.get(a, _UNSET) != v}


def known_axes(model_id: Any) -> Known:
    """Inferred axes, plus the ones a stored refusal already decided: a request
    built before that learning (another chat, the outer transient retry, a key
    rotation) still carries the field, and dropping it again is right. A
    learned "limit unknown" resolves to the FLOOR, so it counts when stored."""
    from server.engine_rebuild.capabilities.resolver import route_and_id
    inferred = inferred_axes(model_id)
    stored = learned.learned_layer(*route_and_id(model_id))
    provenance = _wire_profile(model_id).provenance if stored else {}
    decided = {a for a in stored if provenance.get(a) is Layer.LEARNED
               or (a == "max_output_tokens" and provenance.get(a) is Layer.FLOOR)}
    return Known(inferred, frozenset(inferred | decided), stored)


def _knob_refusal(context: Any, thinking: Any, text: str, known: Known) -> Refusal | None:
    """The level or budget this request carried, named by the 400 and owed to
    an inferred or already-learned axis: drop every such knob."""
    level = getattr(thinking, "thinking_level", None) is not None
    budget = getattr(thinking, "thinking_budget", None) is not None
    if level and _LEVEL.search(text) and "thinking_levels" in known.droppable:
        label = "that thinking level"
    elif budget and _BUDGET.search(text) and "thinking_budget_control" in known.droppable:
        label = "a thinking budget"
    else:
        return None
    dropped = {axis: _NO_KNOB[axis] for axis in _KNOBS if axis in known.droppable}
    config = dataclasses.replace(context.model_config, **dropped)
    return known.new(dropped), dataclasses.replace(context, model_config=config), label


def gemini_refusal(err: TurnError, context: Any, params: dict, known: Known) -> Refusal | None:
    """What a Gemini-direct 400 refused of *params* (the SDK call's keyword
    arguments, ``google_stream._build_request_params``) that an inferred or
    already-learned axis put there; None when it is not ours to drop."""
    text = _vertex_text(err)
    config = params.get("config") if isinstance(params, dict) else None
    thinking = getattr(config, "thinking_config", None)
    if thinking is not None and text:
        if _LEVEL.search(text) or _BUDGET.search(text):   # a knob word: never the whole config
            found = _knob_refusal(context, thinking, text, known)
            if found is not None:
                return found
        elif _WHOLE.search(text) and {"thinking_supported", "effort_supported"} & known.droppable:
            from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
            retry = dataclasses.replace(
                context, thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
                effort_level=None)
            denies = {**_THINKING_OFF, "effort_supported": False, **_NO_KNOB}
            return known.new(denies), retry, "thinking"
    if (getattr(config, "max_output_tokens", None) is not None and _LIMIT.search(text)
            and "max_output_tokens" in known.droppable):
        limit = dataclasses.replace(context.model_config, max_output_known=False)
        return (known.new({"max_output_tokens": None}),
                dataclasses.replace(context, model_config=limit), "that reply length")
    return None


async def run_learning(
    context: Any,
    once: Callable[[Any], AsyncGenerator[StreamEvent, None]],
    refusal: Callable[[TurnError, Any], Refusal | None],
) -> AsyncGenerator[StreamEvent, None]:
    """Run the turn *once*; on a 400 *refusal* reads as ours (and before
    anything reached the person), learn what is new, say so in one line and
    run it once more with the context *refusal* gives. A refusal that teaches
    nothing new (already learned) is retried without a line: the learning was
    announced once, where it happened. Every other error, and any error of the
    retry, is raised unchanged."""
    yielded = False
    try:
        async with aclosing(once(context)) as events:   # Stop closes it (stopall-c)
            async for event in events:
                yielded = True
                yield event
        return
    except TurnError as err:
        if yielded or getattr(err, "status", None) != 400:
            raise
        found = refusal(err, context)
        if found is None:
            raise
    new, retry_context, label = found
    if new:
        model_id = context.model_config.model_id
        saved = _record(model_id, new, frozenset(new))
        spoken = spoken_name(normalize_model_id(model_id) if isinstance(model_id, str) else "")
        yield ModelNotice(text=vertex_notice_text(spoken, label, saved))
    async with aclosing(once(retry_context)) as events:
        async for event in events:
            yield event


def run_gemini(
    context: Any,
    once: Callable[[Any], AsyncGenerator[StreamEvent, None]],
    build_params: Callable[[Any], dict],
) -> AsyncGenerator[StreamEvent, None]:
    """One Gemini-direct turn through ``run_learning``: the refusal is read
    against the request ``build_params`` makes for the turn."""
    def refusal(err: TurnError, ctx: Any) -> Refusal | None:
        known = known_axes(ctx.model_config.model_id)
        return gemini_refusal(err, ctx, build_params(ctx), known) if known.droppable else None

    return run_learning(context, once, refusal)
