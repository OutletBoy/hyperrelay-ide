"""Rebuild Engine -- Shared Responses API stream normalizer (OpenAI + xAI).

Targets ``POST {base_url}/responses``. Mirrors ``xai_stream``'s
``StreamEvent`` contract through the Responses request / SSE shapes. Slice
1a carries chat + function-tools + thinking + usage at full Chat-Completions
parity (NO native web search -- that is Slice 1b).

xAI is OpenAI-compatible on the Responses API (``api.x.ai/v1/responses``), so
this single handler serves both providers behind a thin per-provider adapter
(base_url; the native tool set + OpenAI options arrive in later slices). The
field names (``input``, ``instructions``, ``input_text``, ``output_text``,
``function_call``, ``function_call_output``, ``response.*`` events) are the
Responses public-API contract -- CLAUDE.md Sec 4.5.5 public-API exempt. The
request / SSE SHAPE reference is the Stable engine
``server/engine/providers/openai_provider.py`` + ``openai_tools.py`` (original
HyperRelay IP per Sec 16.1; consulted for shape, never copied for expression).

Handler isolation: the tool-call accumulator + JSON helpers are duplicated
(not imported) from ``xai_stream`` per the codebase's per-handler convention.
"""
# TODO: EXTRACT (sec-9, modelsense-floor att3 item 13): over ~700 lines; next out: _process_responses_event + input translation.

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

import httpx

from server.engine_rebuild.reasoning_notice import WIRE_RESPONSES, tap_wire
from server.engine_rebuild.sampling import apply_sampling
from server.engine_rebuild.cache_usage_mapping import read_responses_cache_usage
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.refusal import make_refusal
from server.engine_rebuild.responses_stream_http import (  # re-export (sec-9 extraction)
    _PROVIDER_BASE_URLS,
    _RETRIABLE_STATUS,
    _raise_http_error,
    _resolve_base_url,
)
from server.engine_rebuild.request_self_heal import (
    OPENAI,
    openai_named_field,
    run_with_self_heal,
)
from server.engine_rebuild.utils.endpoint_url import join_endpoint

from server.engine_rebuild.model_router import Provider, model_web_search_capable
from server.engine_rebuild.openai_compat_history import (
    translate_messages as _openai_compat_translate,
)
from server.engine_rebuild.effort_system import reasoning_decision  # re-export: azuresafe
from server.engine_rebuild.stream_events import (
    ModelRefusal,
    Citations,
    InputTokensUsed,
    OutputTokensUsed,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)
from server.engine_rebuild.responses_stream_search import (  # re-export (§9 extraction)
    _collect_url_citations,
    _native_search_tools,
    _project_citation_sources,
    _web_search_event,
    _web_search_query,
)
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.cache_routing import PROMPT_CACHE_KEY_FIELD, cache_routing_key
from server.engine_rebuild.responses_stream_tools import (  # re-export (sec-9 extraction)
    _engine_tools_to_cc,
    _output_index,
    _translate_tools_responses,
)

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Transport constants (duplicated from xai_stream -- handler isolation)
# ---------------------------------------------------------------------------

# Long read timeout -- reasoning models can spend minutes composing the
# reasoning trace before the first visible token appears.
def _stream_timeout() -> httpx.Timeout:
    """Transport budget for one streaming call.

    Only READ is the user's (timeout_config key "llm_stream_read", shipped
    default 900s): reasoning models on high effort can spend minutes producing
    hidden reasoning tokens before the first visible character appears, and that
    wait is the one a user feels. Connect / write / pool stay ours and stay
    short -- they bound the socket dance around the wait, and raising them only
    makes an unreachable host take longer to be reported as unreachable.

    A FUNCTION, not a module constant: a constant is evaluated once at import,
    so it would freeze whatever was stored when the process started and ignore
    every later change. Called per request, at client construction.

    read=None when the user chose no limit -- httpx already reads None as
    unbounded, so the state needs no special case.
    """
    return httpx.Timeout(
        connect=15.0,
        read=resolve_timeout("llm_stream_read"),
        write=30.0,
        pool=30.0,
    )

_DONE_SENTINEL = "[DONE]"
_SSE_DATA_PREFIX = "data:"


# ---------------------------------------------------------------------------
# History translation (Chat-Completions messages -> Responses input items)
# ---------------------------------------------------------------------------
# Full Chat-Completions parity (spec Sec 2 dominant risk): a capable model
# migrates its ENTIRE turn to the Responses API, so the structured tool
# history the Rebuild ledger produces (assistant ``tool_calls`` arrays +
# ``role=tool`` results) must round-trip as Responses ``function_call`` /
# ``function_call_output`` items -- not only first-turn chat text.

def _assistant_content_parts(content: Any) -> list[dict[str, Any]]:
    """Project a CC assistant ``content`` (str OR list) to Responses output parts.

    Mirrors ``_user_content_parts`` but emits ``output_text`` (the assistant
    channel); assistant content carries no images -> text parts only. Slice 2:
    OpenAI histories may carry LIST assistant content (xAI Slice 1a saw string
    only); list content was previously DROPPED by the str-only branch, losing
    prior-turn assistant context."""
    if isinstance(content, str):
        return [{"type": "output_text", "text": content}] if content else []
    if not isinstance(content, list):
        return []
    parts: list[dict[str, Any]] = []
    for piece in content:
        if not isinstance(piece, dict):
            continue
        if piece.get("type") in ("text", "output_text"):
            text = piece.get("text", "")
            if text:
                parts.append({"type": "output_text", "text": text})
    return parts


def _user_content_parts(content: Any) -> list[dict[str, Any]]:
    """Project a CC user ``content`` (str OR multimodal list) to Responses parts."""
    if isinstance(content, str):
        return [{"type": "input_text", "text": content}] if content else []
    if not isinstance(content, list):
        return []
    parts: list[dict[str, Any]] = []
    for piece in content:
        if not isinstance(piece, dict):
            continue
        ptype = piece.get("type")
        if ptype == "text":
            text = piece.get("text", "")
            if text:
                parts.append({"type": "input_text", "text": text})
        elif ptype == "image_url":
            raw = piece.get("image_url")
            url = raw.get("url", "") if isinstance(raw, dict) else (raw or "")
            if url:
                # Responses vision shape (Stable openai_tools.py:144 -- flat url).
                parts.append({"type": "input_image", "image_url": url})
    return parts


def _assistant_tool_calls_to_items(
    tool_calls: Any,
) -> list[dict[str, Any]]:
    """Project CC assistant ``tool_calls`` into Responses ``function_call`` items.

    Each item is a TOP-LEVEL input item (sibling to message items), carrying
    ``call_id`` / ``name`` / ``arguments`` (JSON string) -- the documented
    Responses function-call input shape.
    """
    items: list[dict[str, Any]] = []
    for call in tool_calls or ():
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        items.append({
            "type": "function_call",
            "call_id": call.get("id", "") or "",
            "name": fn.get("name", "") or "",
            "arguments": fn.get("arguments", "") or "",
        })
    return items


def _cc_messages_to_responses_input(
    cc_messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Convert the OpenAI-compatible message list to Responses input items.

    Returns ``(instructions, input_items)``: system text collapses into the
    top-level ``instructions`` field; user/assistant text become ``message``
    items; assistant ``tool_calls`` become ``function_call`` items; ``role=tool``
    results become ``function_call_output`` items (always emitted -- even on
    empty output -- to preserve the ``call_id`` correlation the API requires).
    """
    instructions = ""
    items: list[dict[str, Any]] = []

    for msg in cc_messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")

        if role == "system":
            if content:
                instructions = content if not instructions else instructions + "\n\n" + content

        elif role == "user":
            parts = _user_content_parts(content)
            if parts:
                items.append({"type": "message", "role": "user", "content": parts})

        elif role == "tool":
            # sort_keys: C1-R clause C5 (07-07 spec Sec 3 C5), Sec 2.4 site 3.
            # Byte-stability only -- key order is not JSON semantics, so the
            # Responses payload's shape and fields are untouched.
            output = content if isinstance(content, str) else (
                "" if content is None
                else json.dumps(content, ensure_ascii=False, sort_keys=True)
            )
            items.append({
                "type": "function_call_output",
                "call_id": msg.get("tool_call_id", "") or "",
                "output": output,
            })

        else:  # assistant
            out_parts = _assistant_content_parts(content)
            if out_parts:
                items.append({
                    "type": "message",
                    "role": "assistant",
                    "content": out_parts,
                })
            items.extend(_assistant_tool_calls_to_items(msg.get("tool_calls")))

    return instructions, items


# ---------------------------------------------------------------------------
# Request assembly
# ---------------------------------------------------------------------------

def _build_responses_payload(context: TurnContext) -> dict[str, Any]:
    """Assemble the JSON body for the streaming Responses request.

    Mirrors ``xai_stream._build_payload`` but targets the Responses envelope:
    history -> ``input`` items + top-level ``instructions``; raw engine tools
    are wrapped to CC then flattened to the Responses tool shape. For capable
    xAI (grok-4/grok-code, Slice 1b) AND OpenAI (gpt-5.x/4.1, Slice 2), drops any
    function tool whose name collides with a native tool type, then appends the
    native search tools, which REPLACE the dispatched ``web_search`` function tool
    -- only where the mode searches unasked (webfinish H5, ``search_runs_unasked``).
    """
    cc_messages = _openai_compat_translate(context.system_blocks, context.messages)
    instructions, input_items = _cc_messages_to_responses_input(cc_messages)

    payload: dict[str, Any] = {
        "model": context.model_config.model_id,
        "instructions": instructions,
        "input": input_items,
        "stream": True,
        **context.model_config.output_cap_field("max_output_tokens"),  # unknown: omitted
    }

    # MM2 (compaction C-10): the chat's routing key on every Responses request
    # -- OpenAI, Azure and xAI alike -- so one chat's turns reach the server
    # holding its cache. Vendor lines and the every-model reasoning live in
    # cache_routing.py. No chat, no key.
    routing_key = cache_routing_key(context.session_id)
    if routing_key:
        payload[PROMPT_CACHE_KEY_FIELD] = routing_key

    tools = _translate_tools_responses(_engine_tools_to_cc(context.enabled_tools)) or []
    from server.engine_rebuild.web_search_delegate import search_runs_unasked
    native = _native_search_tools(
        context.model_config.model_id, context.model_config.provider
    ) if search_runs_unasked(context.session_id) else []
    if native:
        # xAI's native server-side search REPLACES HyperRelay's dispatched
        # web_search function tool (no xAI _PROVIDER_HANDLERS entry; coexisting
        # -> 400 "Duplicate tool names"). Drop any colliding function tool, THEN
        # append native; never re-add it (here the native search is the seat's).
        native_types = {t["type"] for t in native}
        tools = [t for t in tools if t.get("name") not in native_types] + native
    if tools:
        payload["tools"] = tools

    # Reasoning (request-side), OpenAI-ONLY: a top-level ``reasoning`` OBJECT
    # (OpenAI reasoning guide, re-read 2026-09-25: ``effort`` values are
    # per model -- the profile's ``effort_tiers``; ``summary:"auto"`` is what
    # makes the API stream ``response.reasoning_summary_text.delta``, the
    # parser's ThinkingDelta trigger). effort_system.reasoning_decision picks
    # the value: the asked level, snapped to what the model accepts, else the
    # budget value when ENABLED; xAI never gets an OpenAI reasoning object. A
    # refused level stops the run here, before any call.
    decision = reasoning_decision(context)
    if decision.note:
        _log.warning("Responses reasoning: %s", decision.note)
    if decision.refused:
        raise TurnError(code="reasoning_level_refused", message=decision.note, retriable=False)
    if decision.effort is not None:
        payload["reasoning"] = {"effort": decision.effort, "summary": "auto"}
    return payload


# ---------------------------------------------------------------------------
# Tool-call accumulator (duplicated shape from xai_stream -- handler isolation)
# ---------------------------------------------------------------------------
# The Responses API streams a function call across three events: an
# ``output_item.added`` carrying call_id + name, a run of
# ``function_call_arguments.delta`` argument fragments, and an
# ``output_item.done`` carrying the authoritative full ``arguments`` string.
# Slots are keyed by ``output_index`` so parallel tool calls accumulate
# independently.

class _ToolSlot:
    """Mutable accumulator for one in-flight Responses function call."""

    __slots__ = ("call_id", "name", "arg_fragments")

    def __init__(self) -> None:
        self.call_id: str | None = None
        self.name: str | None = None
        self.arg_fragments: list[str] = []


def _safe_parse_json(raw: str) -> tuple[dict[str, Any], str | None]:
    """Decode a buffered JSON argument string.

    Returns ``(parsed_dict, error_description)`` where ``error_description`` is
    ``None`` on success or a short diagnostic string on failure. An empty buffer
    is a valid empty-input case (no error).
    """
    if not raw:
        return {}, None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    if not isinstance(parsed, dict):
        return {}, f"tool arguments were {type(parsed).__name__}, expected object"
    return parsed, None


def _emit_tool_slot(idx: int, slot: _ToolSlot) -> list[StreamEvent]:
    """Emit the events for one accumulated slot.

    On a decode failure a ``TurnError(code="tool_argument_decode_failed",
    retriable=False)`` is emitted immediately BEFORE the ``ToolUseBlock`` (which
    still carries ``input={}``), harmonizing with the xai_stream contract
    (SB-3.21) so the turn handler records the call and the operator sees the
    fault.
    """
    events: list[StreamEvent] = []
    parsed, decode_err = _safe_parse_json("".join(slot.arg_fragments))
    call_id = slot.call_id or f"responses_call_{uuid.uuid4().hex[:12]}"
    if decode_err is not None:
        _log.warning(
            "Responses tool-call argument buffer failed to decode "
            "(index=%s, name=%s): %s",
            idx, slot.name, decode_err,
        )
        events.append(TurnError(
            code="tool_argument_decode_failed",
            message=(
                f"Tool call '{slot.name or 'unknown'}' at index {idx} produced "
                f"argument JSON that could not be decoded: {decode_err}"
            ),
            retriable=False,
        ))
    events.append(ToolUseBlock(
        tool_use_id=call_id,
        name=slot.name or "",
        input=parsed,
    ))
    return events


def _flush_one_slot(slots: dict[int, _ToolSlot], idx: int) -> list[StreamEvent]:
    """Pop and emit a single slot (the ``output_item.done`` path)."""
    slot = slots.pop(idx, None)
    if slot is None:
        return []
    return _emit_tool_slot(idx, slot)


def _flush_tool_slots(slots: dict[int, _ToolSlot]) -> list[StreamEvent]:
    """Emit every remaining slot in deterministic order, then clear (defensive
    end-of-stream flush for calls that never received an ``output_item.done``)."""
    events: list[StreamEvent] = []
    for idx in sorted(slots.keys()):
        events.extend(_emit_tool_slot(idx, slots[idx]))
    slots.clear()
    return events


def _slot_at(slots: dict[int, _ToolSlot], idx: int) -> _ToolSlot:
    """Return the slot at *idx*, creating it if absent."""
    slot = slots.get(idx)
    if slot is None:
        slot = _ToolSlot()
        slots[idx] = slot
    return slot


def _absorb_function_call_item(
    slots: dict[int, _ToolSlot], idx: int, item: dict[str, Any],
) -> None:
    """Fold a function_call item's id/name (and full arguments, if present) into
    its slot. The ``output_item.done`` item carries the authoritative complete
    ``arguments`` string, which is preferred over streamed fragments."""
    slot = _slot_at(slots, idx)
    call_id = item.get("call_id")
    if isinstance(call_id, str) and call_id:
        slot.call_id = call_id
    name = item.get("name")
    if isinstance(name, str) and name:
        slot.name = name
    full_args = item.get("arguments")
    if isinstance(full_args, str) and full_args:
        slot.arg_fragments = [full_args]


# ---------------------------------------------------------------------------
# Usage accounting
# ---------------------------------------------------------------------------

class _UsageEmitter:
    """Guards against emitting the same usage counter more than once."""

    __slots__ = ("input_sent", "output_sent", "cache_sent")

    def __init__(self) -> None:
        self.input_sent = False
        self.output_sent = False
        self.cache_sent = False


def _extract_usage(
    usage_block: dict[str, Any], emitter: _UsageEmitter,
) -> list[StreamEvent]:
    """Pull token counts from a Responses ``usage`` object, one-shot guarded.

    The Responses API reports ``input_tokens`` / ``output_tokens`` (verified vs
    the proven Stable ``parse_openai_usage``); the Chat-Completions
    ``prompt_tokens`` / ``completion_tokens`` names are accepted as a defensive
    fallback.

    The cache receipt (C3) reads ``input_tokens_details.cached_tokens`` -- a
    DIFFERENT container from the Chat-Completions bridge's
    ``prompt_tokens_details``. The two surfaces get separate readers because a
    copy-paste between them would report nothing at all, silently.
    """
    events: list[StreamEvent] = []
    if not emitter.cache_sent:
        cache_event = read_responses_cache_usage(usage_block)
        if cache_event is not None:
            events.append(cache_event)
            emitter.cache_sent = True
    if not emitter.input_sent:
        prompt = usage_block.get("input_tokens", usage_block.get("prompt_tokens"))
        if isinstance(prompt, int) and prompt > 0:
            events.append(InputTokensUsed(tokens=prompt))
            emitter.input_sent = True
    if not emitter.output_sent:
        completion = usage_block.get("output_tokens", usage_block.get("completion_tokens"))
        if isinstance(completion, int) and completion > 0:
            events.append(OutputTokensUsed(tokens=completion))
            emitter.output_sent = True
    return events


# Native web-search helpers extracted to responses_stream_search (§9 Slice 2).


# ---------------------------------------------------------------------------
# SSE event normalization
# ---------------------------------------------------------------------------
# Event-name table re-verified (Sec 14/Q4) against the proven Stable parser
# server/engine/providers/openai_provider.py + current OpenAI docs (2026-06):
#   response.output_text.delta            -> TextDelta
#   response.reasoning_text.delta /
#   response.reasoning_summary_text.delta -> ThinkingDelta  (substring match)
#   response.output_item.added (fn_call)  -> open a _ToolSlot
#   response.function_call_arguments.delta-> append to the slot
#   response.output_item.done (fn_call)   -> flush the slot -> ToolUseBlock
#   response.completed                    -> flush remaining + usage tokens

def _process_responses_event(
    event: dict[str, Any],
    tool_slots: dict[int, _ToolSlot],
    usage: _UsageEmitter,
    citation_acc: list[dict[str, Any]] | None = None,
) -> list[StreamEvent]:
    """Convert one decoded Responses SSE event into zero or more StreamEvents.

    ``citation_acc`` is the per-stream url_citation accumulator threaded by
    stream_responses; it is mutated in place as annotations arrive and drained
    into one Citations event at response.completed. It defaults to None so the
    existing 3-arg call sites (and unit tests that exercise text / tool / usage
    paths) keep working with citation handling disabled."""
    etype = event.get("type", "")
    if not isinstance(etype, str):
        etype = str(etype)

    # Native reasoning channel -> ThinkingDelta (covers reasoning_text.delta AND
    # reasoning_summary_text.delta; mirrors the proven parser's substring match).
    if "reasoning" in etype and ".delta" in etype:
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            return [ThinkingDelta(thinking=delta)]
        return []

    # opus55bridge-d: a refusal content part. The ``.done`` event carries the
    # whole text (``refusal``); the ``.delta`` pieces before it are skipped
    # so the person reads it once (OpenAI Responses streaming reference).
    if etype == "response.refusal.done":
        text = event.get("refusal")
        return [make_refusal(
            "openai", None,
            text if isinstance(text, str) else None, "response.refusal.done",
        )]
    if etype == "response.refusal.delta":
        return []

    # Visible answer text -> TextDelta.
    if "output_text.delta" in etype:
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            return [TextDelta(text=delta)]
        return []

    # Output item opened. A function_call opens a _ToolSlot; a web_search_call
    # (server-side native item, NOT a function call) opens the live search card.
    if "output_item.added" in etype:
        item = event.get("item") or {}
        if isinstance(item, dict):
            itype = item.get("type")
            if itype == "function_call":
                _absorb_function_call_item(tool_slots, _output_index(event), item)
            elif itype == "web_search_call":
                return _web_search_event(item)
        return []

    # Function call argument fragment -> buffer it.
    if "function_call_arguments.delta" in etype:
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            _slot_at(tool_slots, _output_index(event)).arg_fragments.append(delta)
        return []

    # Output item completed. function_call -> flush slot into a ToolUseBlock;
    # web_search_call -> close the live card; message -> harvest any
    # url_citation annotations for the deferred Citations event.
    if "output_item.done" in etype:
        item = event.get("item") or {}
        if isinstance(item, dict):
            itype = item.get("type")
            if itype == "function_call":
                idx = _output_index(event)
                _absorb_function_call_item(tool_slots, idx, item)
                return _flush_one_slot(tool_slots, idx)
            if itype == "web_search_call":
                return _web_search_event(item)
            if itype == "message" and citation_acc is not None:
                _collect_url_citations(item.get("content"), citation_acc)
        return []

    # Turn completed -> defensively flush any unfinished slots, then usage,
    # then the single deduped Citations event (Slice 1b-RENDER).
    if etype == "response.completed":
        events: list[StreamEvent] = []
        events.extend(_flush_tool_slots(tool_slots))
        response_obj = event.get("response")
        if isinstance(response_obj, dict):
            usage_block = response_obj.get("usage")
            if isinstance(usage_block, dict):
                events.extend(_extract_usage(usage_block, usage))
            # Stable-parity path: annotations may live only on the final
            # response object's message output[] rather than on a streamed
            # message item. Harvest both; dedup-by-url collapses any overlap.
            if citation_acc is not None:
                for out_item in response_obj.get("output", []) or ():
                    if isinstance(out_item, dict) and out_item.get("type") == "message":
                        _collect_url_citations(out_item.get("content"), citation_acc)
        if citation_acc:
            sources = _project_citation_sources(citation_acc)
            citation_acc.clear()
            if sources:
                events.append(Citations(sources=sources))
        return events

    return []


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

async def stream_responses(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a streaming Responses-API call and yield normalized events.

    Conforms to the ``StreamFn`` protocol consumed by
    ``api_client._retry_on_transient``. Transport / HTTP failures are RAISED
    as ``TurnError`` (so the retry wrapper can classify + re-attempt -- retry
    parity, spec Sec 3.1); tool-argument decode faults are YIELDED inline
    alongside their ``ToolUseBlock``.
    """
    api_key = context.api_key
    if not api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "Provider credential missing from TurnContext; the route layer "
                "must thread api_key through AgentLoopConfig for every Responses "
                "streaming call."
            ),
            retriable=False,
        )

    base_url = _resolve_base_url(context.model_config.provider, context.base_url)
    endpoint = join_endpoint(base_url, "/responses")  # keeps Azure ?api-version
    payload = _build_responses_payload(context)
    apply_sampling(context, WIRE_RESPONSES, payload)  # aimakeup-d: the person's temperature / top-p
    tap_wire(context, WIRE_RESPONSES, payload)  # the reasoning notice reads what is sent
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {api_key}",  # the key was required above
    }

    if context.model_config.provider is Provider.OPENAI:
        # opus55bridge D7: OpenAI documents error.param on a 400, so a named
        # setting is retried once without it and remembered for this model.
        # Other providers on this wire are not guessed at.
        stream = run_with_self_heal(
            provider=OPENAI, model=context.model_config.model_id, params=payload,
            attempt=lambda p: _stream_attempt(context, endpoint, p, headers),
            named_field=openai_named_field,
            chat=str(context.session_id or ""),  # told once per chat
        )
    else:
        stream = _stream_attempt(context, endpoint, payload, headers)
    async with aclosing(stream):  # Stop closes the request at once (stopall-c)
        async for stream_event in stream:
            yield stream_event


async def _stream_attempt(
    context: TurnContext,
    endpoint: str,
    payload: dict[str, Any],
    headers: dict[str, str],
) -> AsyncGenerator[StreamEvent, None]:
    """One POST: stream, normalize, raise transport/HTTP errors as TurnError."""
    tool_slots: dict[int, _ToolSlot] = {}
    usage_emitter = _UsageEmitter()
    citation_acc: list[dict[str, Any]] = []

    try:
        async with httpx.AsyncClient(timeout=_stream_timeout()) as client:
            async with client.stream(
                "POST", endpoint, json=payload, headers=headers,
            ) as response:
                if response.status_code >= 400:
                    body_bytes = await response.aread()
                    body_text = body_bytes.decode("utf-8", errors="replace")
                    _raise_http_error(response.status_code, body_text, getattr(response, "headers", None))

                async for line in response.aiter_lines():
                    if not line:
                        continue
                    stripped = line.strip()
                    if not stripped.startswith(_SSE_DATA_PREFIX):
                        continue
                    body = stripped[len(_SSE_DATA_PREFIX):].lstrip()
                    if not body or body == _DONE_SENTINEL:
                        continue
                    try:
                        event = json.loads(body)
                    except json.JSONDecodeError:
                        _log.debug(
                            "Discarding malformed Responses SSE payload: %.120s",
                            body,
                        )
                        continue
                    if not isinstance(event, dict):
                        continue
                    for stream_event in _process_responses_event(
                        event, tool_slots, usage_emitter, citation_acc,
                    ):
                        if isinstance(stream_event, ModelRefusal):
                            # this shared handler serves OpenAI AND xAI; the
                            # card names whichever provider actually refused
                            stream_event = make_refusal(
                                context.model_config.provider.value,
                                stream_event.category or None,
                                stream_event.explanation or None,
                                stream_event.vendor_signal,
                            )
                        yield stream_event

        # Defensive: flush tool calls that never received output_item.done /
        # response.completed before the stream closed.
        for stream_event in _flush_tool_slots(tool_slots):
            yield stream_event

    except TurnError:
        raise
    except httpx.ConnectError as exc:
        raise TurnError(
            code="connection_error", message=str(exc), retriable=True,
        ) from exc
    except httpx.TimeoutException as exc:
        raise TurnError(
            code="timeout", message=str(exc), retriable=True,
        ) from exc
    except httpx.HTTPError as exc:
        raise TurnError(
            code="transport_error", message=str(exc), retriable=True,
        ) from exc
