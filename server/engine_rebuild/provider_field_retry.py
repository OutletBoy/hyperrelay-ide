"""provider_field_retry -- a provider refusing an ASSUMED setting teaches us once.

newmodels N3 (the LA 2026-11-14). A model with no manifest row of its own is
sent what the model it continues takes (the resolver's ASSUMED layer) and
its route's facts (ROUTE). When the provider answers a 400 that names a
field this request carried BECAUSE of one of those axes, the refusal is
recorded as a LEARNED denial for that model (``capabilities/learned.py``),
so every later turn resolves without it, and this turn is sent ONCE more
without it. Every other 400 -- no body, a body we cannot read, a field we did
not add, an axis the model's own row, the provider's listing or the person
decided -- is returned exactly as before.

* Anthropic (``anthropic_stream``): the one retry is ``request_self_heal``'s
  (opus55bridge D7); ``watch_anthropic`` wraps its attempt and records what
  was refused, and ``limit_is_assumed`` turns on its output-limit retry for
  an assumed limit. The fields: ``thinking`` (thinking), ``output_config``
  (effort), the thinking-display and thinking-binding beta headers, and
  ``max_tokens`` over the model's limit.
* Vertex (``vertex_stream``): ``run_vertex`` sends the turn, and on a 400
  naming ``thinkingConfig`` (thinking and effort) or ``maxOutputTokens``
  sends it once more without that field and says so in one plain line.
* Tools and built-in search (fix round 1): a 400 refusing the tools an
  ASSUMED / ROUTE axis put on the wire learns ``tool_calling`` (or
  ``native_search``) off and the stream goes once more without them -- in
  ``request_self_heal`` (Anthropic, Responses) and ``openai_stream`` (chat
  completions); a refused built-in search (``anthropic_native_search``,
  ``gemini_grounding``) is learned off and runs through the delegate.

The error body is read capped at ``BODY_CAP`` bytes; a name past the cap is
not acted on. Nothing here raises past the bridge's own error: a learned
denial that cannot be saved is logged, and the retry runs anyway.
"""
from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any

from server.engine_rebuild.api_headers import (
    THINKING_BINDING_CONTROLS_HEADER, THINKING_DISPLAY_UPDATES_HEADER,
)
from server.engine_rebuild.capabilities import learned
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.request_self_heal import (
    _LEADING_PATH, _QUOTED, _error_object, anthropic_cap_limit, anthropic_named_field,
)
from server.engine_rebuild.stream_events import ModelNotice, StreamEvent, TurnError

BODY_CAP = 8192
_INFERRED = (Layer.ASSUMED, Layer.ROUTE)
_BETA = "anthropic-beta"
_SPLIT = re.compile(r"[.\[\]]+")

# Each beta header the bridge adds because of a capability axis -> that axis.
_BETA_AXES: dict[str, str] = {
    THINKING_DISPLAY_UPDATES_HEADER: "thinking_progress_updates",
    THINKING_BINDING_CONTROLS_HEADER: "thinking_block_binding",
}
_THINKING_OFF = {"thinking_supported": False, "thinking_adaptive": False}

# Vertex REST fields (either spelling Google uses in its errors) -> what the
# refusal denies, the plain words the person reads, and what the retry drops.
_VERTEX_THINKING = re.compile(r"thinking_?(config|level|budget)|include_?thoughts", re.I)
_VERTEX_LIMIT = re.compile(r"max_?output_?tokens", re.I)


# ---------------------------------------------------------------------------
# What this request owes to ASSUMED / ROUTE
# ---------------------------------------------------------------------------

def inferred_axes(model_id: Any) -> frozenset[str]:
    """The axes the wire's view of *model_id* took from ASSUMED or ROUTE
    (the record-less view the request builders read, model_router)."""
    profile = _wire_profile(model_id)
    return frozenset(a for a, layer in profile.provenance.items() if layer in _INFERRED)


def limit_is_assumed(model_id: Any) -> bool:
    """Whether the output limit sent for *model_id* is assumed, so a 400
    naming a lower limit may lower it (request_self_heal's cap retry)."""
    return "max_output_tokens" in inferred_axes(model_id)


def _record(model_id: Any, denies: dict[str, Any], inferred: frozenset[str]) -> bool:
    """Save the denials an inferred axis owes; True when saved (a save that
    fails is logged by learned.py and the caller's retry runs anyway)."""
    from server.engine_rebuild.capabilities.resolver import route_and_id

    kept = {axis: value for axis, value in denies.items() if axis in inferred}
    if not kept:
        return False
    routing, cap_id = route_and_id(model_id)
    return learned.record_denial(routing, cap_id, kept)


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

def _capped_message(err: TurnError) -> str:
    body = getattr(err.__cause__, "body", None)
    inner = body.get("error") if isinstance(body, dict) else None
    message = inner.get("message") if isinstance(inner, dict) else None
    return message[:BODY_CAP] if isinstance(message, str) else ""


def _betas(params: dict) -> list[str]:
    headers = params.get("extra_headers")
    raw = headers.get(_BETA, "") if isinstance(headers, dict) else ""
    return [v.strip() for v in str(raw).split(",") if v.strip()]


def field_axes(name: str, params: dict) -> dict[str, Any]:
    """The denials an Anthropic 400 naming *name* stands for, when *params*
    carries that field; {} for any other name (it is not ours to learn)."""
    if not name:
        return {}
    if name in _betas(params):
        axis = _BETA_AXES.get(name)
        return {axis: False} if axis else {}
    parts = tuple(p for p in _SPLIT.split(name) if p)
    if not parts or parts[0] not in params:
        return {}
    if parts[0] == "thinking":
        if "block_binding" in parts:
            return {"thinking_block_binding": False}
        if "display" in parts:
            return {"thinking_progress_updates": False}
        return dict(_THINKING_OFF)
    if parts[0] == "output_config" and parts[1:2] in ((), ("effort",)):
        return {"effort_supported": False}
    return {}


def _learn_anthropic(err: TurnError, params: dict, model_id: Any,
                     inferred: frozenset[str]) -> None:
    limit = anthropic_cap_limit(err, params.get("max_tokens"))
    if limit is not None:
        _record(model_id, {"max_output_tokens": limit}, inferred)
        return
    message = _capped_message(err)
    name = anthropic_named_field(err)
    if name and name in message:            # a name past the cap is not read
        _record(model_id, field_axes(name, params), inferred)


def watch_anthropic(
    model_id: Any,
    attempt: Callable[[dict], AsyncGenerator[StreamEvent, None]],
) -> Callable[[dict], AsyncGenerator[StreamEvent, None]]:
    """*attempt*, recording what each Anthropic 400 refused that an ASSUMED
    or ROUTE axis put on the wire. The error is re-raised unchanged, so the
    self-heal runner decides the one retry exactly as before."""
    inferred = inferred_axes(model_id)

    async def watched(params: dict) -> AsyncGenerator[StreamEvent, None]:
        try:
            async with aclosing(attempt(params)) as events:  # Stop closes it (stopall-c)
                async for event in events:
                    yield event
        except TurnError as err:
            if err.code == "bad_request" and inferred:
                _learn_anthropic(err, params, model_id, inferred)
            raise

    return watched


# ---------------------------------------------------------------------------
# Tools and built-in search a provider refused (newmodels fix round 1)
# ---------------------------------------------------------------------------
# A model with no row of its own is given tools and its route's web search by
# the ASSUMED and ROUTE layers (capabilities). When the provider refuses one
# of them, the refusal is LEARNED for that model (capabilities/learned.py) and
# the person still gets an answer this turn: the stream goes once more without
# the tools, and a refused search runs through the person's search delegate.
# Allow-list: only an axis ASSUMED or ROUTE decided is ever dropped -- the
# model's own row, the provider's listing and the person's choice never are.

_TOOL_FIELDS = ("tools", "tool_choice", "parallel_tool_calls")
_KIND_AXIS = {"tool": "tool_calling", "search": "native_search"}
_FUNCTION_TYPES = (None, "function", "custom")   # a tool HyperRelay runs itself
_DOMAIN_FIELDS = re.compile(r"allowed_domains|blocked_domains", re.I)
TOOLS_REMEMBERED_TEXT = ("This model refused HyperRelay's tools earlier, so HyperRelay "
                         "left them out of this message too.")


def tools_notice_text(saved: bool) -> str:
    keep = " and will leave them out for this model" if saved else ""
    return ("This model does not accept HyperRelay's tools, so HyperRelay sent your "
            f"message again without them{keep}. It can still answer, but cannot read "
            "files or run commands.")


def _wire_profile(model_id: Any):
    """The record-less profile the request builders read (model_router)."""
    from server.engine_rebuild.capabilities import resolve  # local: leaf -> spine
    from server.engine_rebuild.model_router import detect_provider
    mid = model_id if isinstance(model_id, str) else ""
    return resolve(mid, {"provider": detect_provider(mid).value, "model": mid})


def _learn_off(model_id: Any, axes: list[str]) -> bool:
    """Save *axes* as refused for *model_id*; True when saved (a failed save
    is logged by learned.py, and the caller's retry runs either way)."""
    from server.engine_rebuild.capabilities.resolver import route_and_id
    return learned.record_denial(*route_and_id(model_id), {a: False for a in axes})


def _tool_kind(entry: Any) -> str:
    """"tool" (a function / client tool), "search" (a built-in web search) or
    "" (anything else, never dropped)."""
    if not isinstance(entry, dict):
        return ""
    kind = entry.get("type")
    if kind in _FUNCTION_TYPES:
        return "tool"
    if isinstance(kind, str) and (kind.startswith("web_search") or kind == "x_search"):
        return "search"
    return ""


def _refused_kinds(name: str, tools: list) -> set[str]:
    """The tool kinds a 400 naming *name* refused: the whole list, one entry
    (``tools.N`` or its ``type``), or the function-tool settings. One tool's
    other fields (``tools.0.input_schema``) are a definition problem, not the
    model refusing tools: nothing."""
    parts = tuple(p for p in _SPLIT.split(name or "") if p)
    if not parts or parts[0] not in _TOOL_FIELDS:
        return set()
    if parts[0] != "tools":                 # the function tools' own settings
        return {"tool"} & {_tool_kind(t) for t in tools}
    rest = parts[1:]
    if not rest:                            # the list as a whole: what is in it
        return {_tool_kind(t) for t in tools} - {""}
    if not rest[0].isdigit() or int(rest[0]) >= len(tools) or rest[1:2] not in ((), ("type",)):
        return set()
    return {_tool_kind(tools[int(rest[0])])} - {""}


def _strip_tools(params: dict, kinds: set[str]) -> dict:
    healed = dict(params)
    kept = [t for t in params.get("tools") or () if _tool_kind(t) not in kinds]
    if kept:
        healed["tools"] = kept
    else:
        healed.pop("tools", None)
    if "tool" in kinds:
        for field in _TOOL_FIELDS[1:]:
            healed.pop(field, None)
    return healed


def without_refused_tools(model_id: Any, name: str,
                          params: dict) -> tuple[dict, bool] | None:
    """``(params without what a 400 naming *name* refused, whether the refusal
    was saved)`` when those tools are on the wire because of an ASSUMED or
    ROUTE axis; None for every other 400 (it is raised as before)."""
    tools = params.get("tools")
    kinds = _refused_kinds(name, tools) if isinstance(tools, list) and tools else set()
    if not kinds:
        return None
    inferred = inferred_axes(model_id)
    dropped = {k for k in kinds if _KIND_AXIS[k] in inferred}
    if not dropped:
        return None
    saved = _learn_off(model_id, sorted(_KIND_AXIS[k] for k in dropped))
    return _strip_tools(params, dropped), saved


def without_learned_tools(model_id: Any, params: dict) -> dict:
    """*params* without its function tools when the provider refused them for
    this model before (``tool_calling`` decided by LEARNED); else *params*
    itself. The learned file is read first (one stat), so a turn with nothing
    learned costs no resolve."""
    if not isinstance(params.get("tools"), list):
        return params
    from server.engine_rebuild.capabilities.resolver import route_and_id
    if learned.learned_layer(*route_and_id(model_id)).get("tool_calling") is not False:
        return params
    if _wire_profile(model_id).provenance.get("tool_calling") is not Layer.LEARNED:
        return params                       # a row or a listing has spoken since
    return _strip_tools(params, {"tool"})


def _capped_error_message(body: Any) -> str:
    """``error.message`` of a JSON error body read at most ``BODY_CAP``
    characters (a body cut there does not parse, so it is not acted on)."""
    message = _error_object((body or "")[:BODY_CAP] if isinstance(body, str) else "").get(
        "message")
    return message if isinstance(message, str) else ""


def chat_tools_retry(model_id: Any, status: int, body: Any,
                     payload: dict) -> tuple[dict, str] | None:
    """Chat completions: ``(payload without the refused tools, the notice)``
    for a 400 whose ``error.param`` (or the leading or quoted name in its
    message) names tools that an ASSUMED or ROUTE axis put on the wire; else
    None. Once only: the healed payload carries no tools left to refuse."""
    tools = payload.get("tools")
    if status != 400 or not any(_tool_kind(t) == "tool" for t in tools or ()):
        return None
    param =_error_object((body or "")[:BODY_CAP] if isinstance(body, str) else "").get("param")
    name = param if isinstance(param, str) and param else ""
    if not name:
        message = _capped_error_message(body)
        found = _LEADING_PATH.match(message) or _QUOTED.search(message)
        name = found.group(1) if found else ""
    unarmed = without_refused_tools(model_id, name, payload)
    if unarmed is None:
        return None
    healed, saved = unarmed
    return healed, tools_notice_text(saved)


# The words a provider's refusal of its built-in search names, per handler.
SEARCH_REFUSAL_WORDS = {
    "anthropic": re.compile(r"\btools\b|web_search", re.I),
    "google": re.compile(r"\btools\b|google_?search|grounding", re.I),
}


def search_refused(model_id: Any, response: Any, words: re.Pattern,
                   spellings: tuple = ()) -> bool:
    """Whether a built-in web search's 4xx is the provider refusing that
    search for a model whose search ASSUMED or ROUTE offered. The refusal is
    learned (a failed save is logged) for *model_id* and every other of its
    *spellings* whose search is inferred too, so each gate that reads one of
    them agrees; the caller then searches elsewhere. A key, a rate limit, a
    domain list or any other field is not a refusal."""
    status = getattr(response, "status_code", 0)
    if not isinstance(status, int) or not 400 <= status < 500 or status in (401, 403, 429):
        return False
    message = _capped_error_message(getattr(response, "text", ""))
    lead = _LEADING_PATH.match(message)     # "messages.0.content: ..." is not the tool
    if (not message or _DOMAIN_FIELDS.search(message) or not words.search(message)
            or (lead and _SPLIT.split(lead.group(1))[0] != "tools")):
        return False
    if "native_search" not in inferred_axes(model_id):
        return False
    for spelling in dict.fromkeys((model_id, *spellings)):
        if spelling == model_id or "native_search" in inferred_axes(spelling):
            _learn_off(spelling, ["native_search"])
    return True


def search_through_delegate(query: str, ctx: Any, refused_model: str, label: str):
    """Run THIS search through the person's web search delegate after the
    seat's own search was refused -- the delegate's own model and key, and
    no delegate of its own, so a refusal there cannot loop. With no delegate
    (or the delegate being the refused model) the one line naming the
    setting is raised."""
    from server.engine_rebuild.capabilities.resolver import route_and_id
    from server.engine_rebuild.tools import web_search as shell
    from server.engine_rebuild.tools.delegate_search import delegate_search

    delegate = (getattr(ctx, "web_search_delegate_model", None) or "").strip()
    if delegate and route_and_id(delegate)[1].lower() == route_and_id(refused_model)[1].lower():
        raise shell.WebSearchProviderError(
            f"{label} does not work with this model, and the web search delegate is "
            f"this same model. Pick another model in {shell._SETTING_PATH}.")
    if not delegate:
        raise shell.WebSearchProviderError(
            f"{label} does not work with this model. " + shell._no_source_line(refused_model))
    ctx_prime = dataclasses.replace(
        ctx, model=delegate, api_key=ctx.web_search_delegate_api_key,
        vertex_project=ctx.web_search_delegate_vertex_project,
        vertex_route=ctx.web_search_delegate_vertex_route,
        web_search_delegate_model=None, web_search_delegate_api_key=None)
    return delegate_search(query, ctx_prime)


# ---------------------------------------------------------------------------
# Vertex
# ---------------------------------------------------------------------------

def _vertex_text(err: TurnError) -> str:
    """The capped error text: the JSON message and field violations when the
    capped body parses, else the capped raw text."""
    raw = (getattr(err, "upstream_body", None) or "")[:BODY_CAP]
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw
    inner = parsed.get("error") if isinstance(parsed, dict) else None
    if not isinstance(inner, dict):
        return raw
    texts = [inner.get("message")]
    for detail in inner.get("details") or ():
        for violation in (detail.get("fieldViolations") or ()) if isinstance(detail, dict) else ():
            if isinstance(violation, dict):
                texts += [violation.get("field"), violation.get("description")]
    return " ".join(t for t in texts if isinstance(t, str))


def spoken_name(model_id: str) -> str:
    """The model's id in words, for a sentence the person reads
    ("claude-sonnet-6" -> "Claude Sonnet 6", "claude-opus-5-5" -> "Claude
    Opus 5.5", a Vertex path -> its last part)."""
    words: list[str] = []
    for seg in (s for s in model_id.rsplit("/", 1)[-1].split("-") if s):
        if seg.isdigit() and words and words[-1].replace(".", "").isdigit():
            words[-1] += "." + seg
        else:
            words.append(seg if seg[:1].isdigit() else seg.capitalize())
    return " ".join(words) or "This model"


def vertex_notice_text(model_name: str, label: str, remembered: bool = True) -> str:
    """The one line the person reads; it promises to remember only what was
    saved."""
    tail = (" and will leave it out for this model." if remembered else ".")
    return (f"{model_name} does not accept {label} here, so HyperRelay sent "
            f"your message again without it{tail}")


def _vertex_refusal(err: TurnError, context: Any, body: dict,
                    inferred: frozenset[str]) -> tuple[dict, Any, str] | None:
    """(denies, the context to retry with, plain label) for a Vertex 400
    naming a field this body carries because of an inferred axis; else None."""
    text = _vertex_text(err)
    generation = body.get("generationConfig") if isinstance(body, dict) else None
    generation = generation if isinstance(generation, dict) else {}
    if ("thinkingConfig" in generation and _VERTEX_THINKING.search(text)
            and {"thinking_supported", "effort_supported"} & inferred):
        from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
        retry = dataclasses.replace(
            context, thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
            effort_level=None)
        return ({**_THINKING_OFF, "effort_supported": False}, retry, "thinking")
    if ("maxOutputTokens" in generation and _VERTEX_LIMIT.search(text)
            and "max_output_tokens" in inferred):
        config = dataclasses.replace(context.model_config, max_output_known=False)
        retry = dataclasses.replace(context, model_config=config)
        return ({"max_output_tokens": None}, retry, "that reply length")
    return None


async def run_vertex(
    context: Any,
    once: Callable[[Any], AsyncGenerator[StreamEvent, None]],
    build_body: Callable[[Any], dict],
) -> AsyncGenerator[StreamEvent, None]:
    """Run the Vertex turn *once*; on a 400 naming an inferred field (and
    before anything reached the person), learn it and run it once more
    without that field. Every other error is raised unchanged."""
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
        model_id = context.model_config.model_id
        inferred = inferred_axes(model_id)
        found = _vertex_refusal(err, context, build_body(context), inferred) if inferred else None
        if found is None:
            raise
    denies, retry_context, label = found
    saved = _record(model_id, denies, inferred)
    yield ModelNotice(text=vertex_notice_text(spoken_name(model_id), label, saved))
    async with aclosing(once(retry_context)) as events:
        async for event in events:
            yield event
