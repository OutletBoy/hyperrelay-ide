"""The person's temperature and top-p, on the wire of every Rebuild bridge.

aimakeup part d (plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-
your-ai-from-five-layers.md, "Part d, re-read against master 13f22a1a4"). The
values were saved on the agent and never sent; now:

* ``sampling_for`` -- the parser's call: the agent's two numbers read against
  the model's RESOLVED capability profile (``ModelConfig.temperature_max``;
  None = the model does not take sampling), clamped to ``[0, max]`` and top-p
  to ``[0, 1]``. Never a model-name list: an unknown model gets the floor
  profile's answer. Unset or junk (a string, a bool, NaN) is not sent, so the
  provider's own default stays. Top-p follows the temperature axis -- the
  profile has no separate one.
* ``apply_sampling`` -- each bridge's ONE call, on the request it just built,
  right before ``reasoning_notice.tap_wire`` (Vertex: inside the serializer,
  before the bytes). What a provider refuses beside its thinking switch is
  read from ``RULES`` -- each provider's current official docs, dated -- and
  the switch is read from the request itself. Never raises: sampling must
  never break the send.
* ``send_with_sampling`` -- ``api_client.stream_api_call``'s wrapper around
  the send: a value the provider refuses anyway (a 400 whose field path or
  error parameter names it, before any output) is sent again without it, the
  turn completes, and once that resend gets through the refusal is remembered
  for the model with one plain note. A value held back (beside thinking,
  one-of, refused earlier) is said once per chat.

ONE refusal record (fix round 1): ``request_self_heal`` leaves these two
fields to this module, so ``_plan`` knows every refusal on the next turn and
removes it before the one-of decision.

Stop words and seed stay parked (plan design point 5).
"""
from __future__ import annotations

import dataclasses
import json
import logging
import math
import re
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any

from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.reasoning_notice import (
    WIRE_ANTHROPIC, WIRE_CHAT, WIRE_GOOGLE, WIRE_RESPONSES, WIRE_VERTEX,
)
from server.engine_rebuild.stream_events import ModelNotice, ModelRefusal, StreamEvent, TurnError
from server.engine_rebuild.turn_handler import _OUTPUT_EVENTS

_log = logging.getLogger(__name__)

TEMPERATURE = "temperature"
TOP_P = "top_p"
_FIELDS = (TEMPERATURE, TOP_P)

# Why a value the person set was not sent (the held notes; the profile's own
# "does not take it" is never said -- the knob is not offered there).
HELD_THINKING = "thinking"
HELD_LEVEL = "level"        # a reasoning level of "none": not thinking, still held
HELD_ONE_OF = "one_of"
HELD_REFUSED = "refused"
HELD_ZERO = "zero"          # a top-p of 0 on a wire that needs it above 0


@dataclasses.dataclass(eq=False)
class Sampling:
    """The person's values for one request, and what the bridge did with them.
    ``sent`` and ``held`` are filled by ``apply_sampling``; a request gets its
    own record (``send_with_sampling``), shared by its retries and keys."""

    temperature: float | None = None
    top_p: float | None = None
    sent: set[str] = dataclasses.field(default_factory=set)
    held: dict[str, str] = dataclasses.field(default_factory=dict)
    told: bool = False

    def value(self, name: str) -> float | None:
        return self.temperature if name == TEMPERATURE else self.top_p

    def fresh(self, drop: frozenset[str] = frozenset()) -> "Sampling":
        """A new record with the same values (minus *drop*), nothing applied."""
        return Sampling(None if TEMPERATURE in drop else self.temperature,
                        None if TOP_P in drop else self.top_p)


# ---------------------------------------------------------------------------
# The provider rules, as data (read 2026-12-01 from each provider's docs)
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class WireRule:
    """One provider's documented sampling rule on one wire.

    temperature_max      -- the API's own ceiling (None: the profile decides)
    temperature_thinking -- temperature may be sent beside the thinking switch
    top_p_thinking       -- the band top-p may be sent in beside thinking
                            (None: not sent beside thinking)
    one_of               -- send at most one of the two (temperature first)
    top_p_zero_ok        -- a top-p of 0 is accepted
    thinks_unless_off    -- thinking is on unless the request turns it off
    """

    temperature_max: float | None
    temperature_thinking: bool
    top_p_thinking: tuple[float, float] | None
    one_of: bool
    top_p_zero_ok: bool
    thinks_unless_off: bool
    doc: str
    read: str


_READ = "2026-12-01"
RULES: dict[str, WireRule] = {
    # thinking#sampling-parameters: before API version 2026-10-21 (this
    # engine sends the SDK's 2023-06-01) temperature is incompatible with
    # thinking and top-p is allowed between 0.95 and 1. Sending both is a 400
    # on the newest models and unconfirmed on older ones: one of, the safe side.
    # The 0-1 range is no longer on the API page (2026-10-21 removed sampling);
    # 1.0 is every Claude row's manifest value -- a lower cap only avoids a 400.
    "anthropic": WireRule(1.0, False, (0.95, 1.0), True, True, False,
                          "https://platform.claude.com/docs/en/build-with-claude/thinking"
                          "#sampling-parameters", _READ),
    # Chat Completions (OpenAI and every compatible endpoint): temperature
    # 0-2, top_p 0-1; reasoning models take neither (the latest-model guide:
    # "omit temperature, top_p"). A level on the wire, even "none": not sent.
    "chat": WireRule(2.0, False, None, False, True, False,
                     "https://developers.openai.com/api/reference/resources/chat", _READ),
    "responses": WireRule(2.0, False, None, False, True, False,
                          "https://developers.openai.com/api/reference/resources/responses",
                          _READ),
    # GenerationConfig temperature [0, 2] and topP; nothing refused beside
    # a thinking config (ignored on Gemini 3.6 Flash and later).
    "google": WireRule(2.0, True, (0.0, 1.0), False, True, False,
                       "https://aistudio.google.com/api-reference/generate-content/"
                       "generate-content.md", _READ),
    "vertex": WireRule(2.0, True, (0.0, 1.0), False, True, False,
                       "https://cloud.google.com/vertex-ai/generative-ai/docs/"
                       "model-reference/inference", _READ),
    # Chat Completions and Responses: temperature 0-2 (sampled at most 1),
    # top_p up to 1; only penalties and stop are refused by reasoning models.
    "xai": WireRule(2.0, True, (0.0, 1.0), False, True, False,
                    "https://docs.grok.com/developers/rest-api-reference/inference/"
                    "chat-completions.md", _READ),
    # Thinking mode is on by default; it "does not support the temperature"
    # (no error, no effect) and top-p there is model-dependent. top_p > 0.
    "deepseek": WireRule(2.0, False, None, False, False, True,
                         "https://api-docs.deepseek.com/guides/thinking_mode", _READ),
}

_ROUTES = {WIRE_ANTHROPIC: "anthropic", WIRE_CHAT: "chat", WIRE_RESPONSES: "responses",
           WIRE_GOOGLE: "google", WIRE_VERTEX: "vertex"}


def rule_for(route: str, provider: Any) -> WireRule | None:
    """The rule for *route* as *provider* serves it; None for a wire with no
    rule (then nothing is sent)."""
    if route in (WIRE_CHAT, WIRE_RESPONSES) and provider is Provider.XAI:
        return RULES["xai"]
    if route == WIRE_CHAT and provider is Provider.DEEPSEEK:
        return RULES["deepseek"]
    key = _ROUTES.get(route)
    return RULES[key] if key else None


# ---------------------------------------------------------------------------
# The agent's values against the profile (the parser's call)
# ---------------------------------------------------------------------------

def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _profile_max(model_config: Any) -> float | None:
    if getattr(model_config, "temperature_supported", True) is False:
        return None
    return _number(getattr(model_config, "temperature_max", None))


def sampling_for(agent_params: Any, model_config: Any) -> Sampling | None:
    """The values to send for this agent and model, or None when there is
    nothing to send (unset, junk, or a model whose profile takes none)."""
    if not isinstance(agent_params, dict):
        return None
    ceiling = _profile_max(model_config)
    if ceiling is None or ceiling < 0:
        return None
    temperature = _number(agent_params.get(TEMPERATURE))
    top_p = _number(agent_params.get(TOP_P))
    if temperature is None and top_p is None:
        return None
    return Sampling(
        None if temperature is None else max(0.0, min(ceiling, temperature)),
        None if top_p is None else max(0.0, min(1.0, top_p)),
    )


# ---------------------------------------------------------------------------
# The built request (each bridge's call)
# ---------------------------------------------------------------------------

def _thinking(route: str, rule: WireRule, params: Any) -> str | None:
    """Why *params* holds sampling back as thinking, read from the request the
    bridge built: ``HELD_THINKING`` when it carries its provider's thinking
    switch, ``HELD_LEVEL`` when the only switch is a reasoning level of
    "none" (not thinking, but unconfirmed, so still held), else None."""
    if route == WIRE_ANTHROPIC:
        on = (params.get("thinking") or {}).get("type") in ("enabled", "adaptive")
        return HELD_THINKING if on else None
    if route == WIRE_GOOGLE:
        on = getattr(params.get("config"), "thinking_config", None) is not None
        return HELD_THINKING if on else None
    if route == WIRE_VERTEX:
        return HELD_THINKING if "thinkingConfig" in (params.get("generationConfig") or {}) else None
    thinking = params.get("thinking")
    off = isinstance(thinking, dict) and thinking.get("type") == "disabled"
    if rule.thinks_unless_off:
        return None if off else HELD_THINKING
    reasoning = params.get("reasoning")
    levels = [str(params.get("reasoning_effort") or "").strip().lower()]
    if isinstance(reasoning, dict):
        levels.append(str(reasoning.get("effort") or "").strip().lower())
    switch = isinstance(thinking, dict) and not off
    if not (levels[0] or (isinstance(reasoning, dict) and reasoning) or switch):
        return None
    named = [level for level in levels if level]
    return HELD_LEVEL if named and set(named) == {"none"} and not switch else HELD_THINKING


def _write(route: str, params: Any, values: dict[str, float], record: Sampling) -> None:
    """Write *values* where *route*'s API wants them, recording each field in
    ``record.sent`` as it is written (a fault part-way keeps the record true)."""
    for name, value in values.items():
        if route == WIRE_GOOGLE:
            setattr(params["config"], name, value)
        elif route == WIRE_VERTEX:
            params.setdefault("generationConfig", {})["topP" if name == TOP_P else name] = value
        else:
            params[name] = value
        record.sent.add(name)


def _plan(record: Sampling, rule: WireRule, thinking: str | None,
          refused: frozenset[str]) -> tuple[dict[str, float], dict[str, str]]:
    """What goes on the wire and what is held back, and why. A field refused
    for this model is removed BEFORE the one-of decision, so a refused
    temperature never also holds back top-p."""
    send: dict[str, float] = {}
    held: dict[str, str] = {}
    temperature, top_p = record.temperature, record.top_p
    if temperature is not None:
        cap = rule.temperature_max
        temperature = temperature if cap is None else min(temperature, cap)
        if thinking and not rule.temperature_thinking:
            held[TEMPERATURE] = thinking
        elif TEMPERATURE in refused:
            held[TEMPERATURE] = HELD_REFUSED
        else:
            send[TEMPERATURE] = temperature
    if top_p is not None:
        band = rule.top_p_thinking
        if thinking and (band is None or not band[0] <= top_p <= band[1]):
            held[TOP_P] = thinking
        elif TOP_P in refused:
            held[TOP_P] = HELD_REFUSED
        elif rule.one_of and TEMPERATURE in send:
            held[TOP_P] = HELD_ONE_OF
        elif top_p > 0 or rule.top_p_zero_ok:
            send[TOP_P] = top_p
        else:
            held[TOP_P] = HELD_ZERO
    return send, held


def apply_sampling(context: Any, route: str, params: Any) -> Any:
    """Write the person's values into *params* (the request a bridge built
    for *route*) where that API wants them, and return *params*. A no-op when
    nothing is set, for a wire with no rule, and for a request it cannot
    read; never raises."""
    record = getattr(context, "sampling", None)
    if not isinstance(record, Sampling):
        return params
    try:
        cfg = context.model_config
        rule = rule_for(route, cfg.provider)
        if rule is None or not isinstance(params, dict):
            return params
        refused = _refused_for(cfg.provider, cfg.model_id)
        send, held = _plan(record, rule, _thinking(route, rule, params), refused)
        record.held.update(held)
        _write(route, params, send, record)
    except Exception:  # noqa: BLE001 - sampling must never break the send
        dropped = [name for name in _FIELDS if record.value(name) is not None
                   and name not in record.sent and name not in record.held]
        log = _log.warning if dropped else _log.debug
        log("sampling: the person's %s not sent on the %s request",
            " and ".join(dropped) or "values", route, exc_info=True)
    return params


# ---------------------------------------------------------------------------
# What the provider refused, remembered per model; what each chat was told
# ---------------------------------------------------------------------------

_MEMORY_MAX = 512
_LOCK = threading.Lock()
_REFUSED: dict[tuple[str, str], frozenset[str]] = {}
_TOLD: dict[tuple, None] = {}


def reset_sampling_memory() -> None:
    """Forget every refusal and every note told (tests; a restart starts empty)."""
    with _LOCK:
        _REFUSED.clear()
        _TOLD.clear()


def _put(table: dict, key: Any, value: Any) -> None:
    """Bounded FIFO insert; the caller holds _LOCK."""
    table.pop(key, None)
    while len(table) >= _MEMORY_MAX:
        table.pop(next(iter(table)), None)
    table[key] = value


def _provider_key(provider: Any) -> str:
    return str(getattr(provider, "value", provider) or "")


def _refused_for(provider: Any, model_id: Any) -> frozenset[str]:
    with _LOCK:
        return _REFUSED.get((_provider_key(provider), str(model_id or "")), frozenset())


def _learn(context: Any, fields: frozenset[str]) -> None:
    cfg = context.model_config
    key = (_provider_key(cfg.provider), str(cfg.model_id or ""))
    with _LOCK:
        _put(_REFUSED, key, _REFUSED.get(key, frozenset()) | fields)


def _first_time(context: Any, reason: str, fields: frozenset[str]) -> bool:
    """Whether this chat (no chat id: this model) has not been told this yet;
    marks it told."""
    key = (str(getattr(context, "session_id", "") or ""),
           str(context.model_config.model_id or ""), reason, fields)
    with _LOCK:
        if key in _TOLD:
            return False
        _put(_TOLD, key, None)
    return True


# ---------------------------------------------------------------------------
# The words
# ---------------------------------------------------------------------------

def _label(fields: frozenset[str]) -> tuple[str, str]:
    """("your temperature setting", "it") -- the plain name and its pronoun."""
    if fields >= {TEMPERATURE, TOP_P}:
        return "your temperature and top-p settings", "them"
    return ("your temperature setting" if TEMPERATURE in fields
            else "your top-p setting"), "it"


def refused_text(fields: frozenset[str]) -> str:
    what, it = _label(fields)
    return (f"This model does not accept {what}, so HyperRelay sent your message "
            f"again without {it} and will leave {it} out for this model.")


def held_text(reason: str, fields: frozenset[str]) -> str:
    what, it = _label(fields)
    if reason == HELD_ONE_OF:
        return ("This model takes a temperature or a top-p setting but not both, so "
                "HyperRelay sent your temperature setting and left out your top-p setting.")
    if reason == HELD_REFUSED:
        return (f"This model refused {what} earlier, so HyperRelay left {it} "
                "out of this message too.")
    if reason == HELD_ZERO:
        return ("This model does not take a top-p setting of 0, so HyperRelay sent "
                "your message without it.")
    if reason == HELD_LEVEL:
        return (f"HyperRelay leaves out {what} for reasoning models, even with "
                f"reasoning turned off, so it sent your message without {it}.")
    return (f"This model does not use {what} while it thinks, so HyperRelay sent "
            f"your message without {it}.")


def _held_notes(context: Any, record: Sampling) -> list[str]:
    """The notes for what this request held back, each once per chat."""
    if record.told or not record.held:
        return []
    record.told = True
    by_reason: dict[str, set[str]] = {}
    for name, reason in record.held.items():
        by_reason.setdefault(reason, set()).add(name)
    return [held_text(reason, frozenset(names))
            for reason, names in sorted(by_reason.items())
            if _first_time(context, reason, frozenset(names))]


# ---------------------------------------------------------------------------
# The send (api_client.stream_api_call's wrapper)
# ---------------------------------------------------------------------------

# A refusal names OUR field the provider's own way, never by the bare word
# anywhere in the body (a tool schema or the prompt may quote it):
# * ``error.param`` (OpenAI and the compatible wires);
# * the error message LEADING with the field path -- Anthropic's
#   ``temperature: ...``, or OpenAI's ``Unsupported parameter: 'temperature'``;
# * the generation-config field path (Gemini / Vertex field violations).
_OURS = {"temperature": TEMPERATURE, "top_p": TOP_P}
_GEN_PATH = re.compile(r"\bgeneration_?config\.(temperature|top_?p)\b", re.I)
_LEAD = re.compile(r"""^\s*[`'"]?([A-Za-z_][\w.\[\]-]*)[`'"]?(?=[\s:]|$)""")
_UNSUPPORTED = re.compile(r"""^\s*unsupported (?:parameter|value)\s*:\s*[`'"]([\w.\[\]-]+)[`'"]""",
                          re.I)
_PATH_SPLIT = re.compile(r"[.\[\]]+")
_BODY_CAP = 8192
_CAUSES = 4                       # how deep a re-raised error's causes are read
_SPOKEN = _OUTPUT_EVENTS + (ModelRefusal,)


def _field(path: Any) -> str | None:
    """Our field *path* names: the bare top-level name, or the same name
    under the generation config; anything deeper (a tool's schema) is not."""
    parts = [p for p in _PATH_SPLIT.split(path) if p] if isinstance(path, str) else []
    if len(parts) == 2 and parts[0].replace("_", "").lower() == "generationconfig":
        return _OURS.get(parts[1]) or (TOP_P if parts[1] == "topP" else None)
    return _OURS.get(parts[0]) if len(parts) == 1 else None


def _lead_field(message: Any) -> str | None:
    if not isinstance(message, str):
        return None
    match = _UNSUPPORTED.match(message) or _LEAD.match(message)
    return _field(match.group(1)) if match else None


def _error_object(raw: Any) -> dict | None:
    """The ``error`` object of a body (text or parsed), or None."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if len(raw) <= 8 * _BODY_CAP else None
        except ValueError:
            return None
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if not isinstance(raw, dict):
        return None
    inner = raw.get("error")
    return inner if isinstance(inner, dict) else raw


def named_fields(err: BaseException) -> frozenset[str]:
    """The sampling fields a provider error names as refused (see above),
    read from *err* and the errors it was raised from."""
    found: set[str] = set()
    node: Any = err
    for _depth in range(_CAUSES):
        if node is None:
            break
        bodies = (getattr(node, "upstream_body", None), getattr(node, "body", None))
        for raw in bodies:
            obj = _error_object(raw)
            if obj is not None:
                found.update(f for f in (_field(obj.get("param")),
                                         _lead_field(obj.get("message"))) if f)
            elif isinstance(raw, str):
                found.update(f for f in (_lead_field(raw),) if f)
            text = (raw if isinstance(raw, str)
                    else json.dumps(raw, default=str) if isinstance(raw, (dict, list)) else "")
            found.update(TOP_P if name.lower().replace("_", "") == "topp" else TEMPERATURE
                         for name in _GEN_PATH.findall(text[:_BODY_CAP]))
        found.update(f for f in (_lead_field(getattr(node, "message", None)),) if f)
        node = node.__cause__
    return frozenset(found)


def _refused_fields(err: TurnError, record: Sampling) -> frozenset[str]:
    """The sent sampling fields a 400 names, or empty."""
    if not record.sent or not (err.status == 400 or err.code == "bad_request"):
        return frozenset()
    return frozenset(record.sent) & named_fields(err)


async def send_with_sampling(
    context: Any,
    send: Callable[[Any], AsyncGenerator[StreamEvent, None]],
) -> AsyncGenerator[StreamEvent, None]:
    """Run *send* for *context* with a request-own sampling record. A 400
    naming a value it sent, before any output, is answered by sending again
    without that value (once per value). The refusal is learned for the model,
    with one plain note, only once a resend without it gets past its first
    event with no error -- a resend that fails too learns and says nothing.
    Held values are said once per chat."""
    record = getattr(context, "sampling", None)
    if not isinstance(record, Sampling):
        async with aclosing(send(context)) as events:
            async for event in events:
                yield event
        return
    record = record.fresh()
    context = dataclasses.replace(context, sampling=record)
    pending: list[frozenset[str]] = []    # refused, dropped, not yet proven
    while True:
        refused: frozenset[str] = frozenset()
        spoke = False
        try:
            async with aclosing(send(context)) as events:
                async for event in events:
                    if isinstance(event, TurnError) and not spoke:
                        refused = _refused_fields(event, record)
                        if refused:
                            break
                        pending.clear()          # the resend failed too: nothing learned
                    # a notice can come before the provider answers; anything else
                    # means the resend got through
                    proven = [] if isinstance(event, ModelNotice) else _settle(context, pending)
                    for text in proven + _held_notes(context, record):
                        yield ModelNotice(text=text)
                    spoke = spoke or isinstance(event, _SPOKEN)
                    yield event
        except TurnError as err:
            refused = frozenset() if spoke else _refused_fields(err, record)
            if not refused:
                raise
        if not refused:
            for text in _settle(context, pending):    # a resend with no events at all
                yield ModelNotice(text=text)
            return
        pending.append(refused)
        record = record.fresh(drop=refused)
        context = dataclasses.replace(context, sampling=record)


def _settle(context: Any, pending: list[frozenset[str]]) -> list[str]:
    """Learn every refusal a resend has now proven, mark this chat told, and
    return the notes; empties *pending*."""
    notes = []
    for fields in pending:
        _learn(context, fields)
        _first_time(context, HELD_REFUSED, fields)
        notes.append(refused_text(fields))
    if len(pending) > 1:
        _first_time(context, HELD_REFUSED, frozenset().union(*pending))
    pending.clear()
    return notes
