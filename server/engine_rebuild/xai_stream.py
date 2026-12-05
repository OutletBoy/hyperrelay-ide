"""
Rebuild Engine -- xAI Grok Stream Normalizer
============================================
Translates xAI's OpenAI-compatible streaming chat completions into the
engine's typed ``StreamEvent`` protocol. Grok reasoning models (e.g.
``grok-4``, ``grok-4-1-fast-reasoning``) surface their reasoning trace
on the native ``delta.reasoning_content`` field -- this module maps
that channel directly to ``ThinkingDelta`` events without any tag
parsing, prompt injection, or text-pattern extraction.

The public coroutine ``stream_xai`` conforms to the ``StreamFn``
protocol consumed by ``api_client._retry_on_transient``. All network
interaction happens through ``httpx``; xAI publishes no first-party
Python SDK that this engine depends on.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from server.engine_rebuild.reasoning_notice import WIRE_CHAT, tap_wire
from server.engine_rebuild.sampling import apply_sampling
from server.engine_rebuild.cache_usage_mapping import read_xai_cache_usage
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.refusal import refusal_from_chat_completions

from server.engine_rebuild.key_pool_errors import http_error_fields
from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    OutputTokensUsed,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)
from server.engine_rebuild.effort_system import (
    EffortLevel, resolve_effort_for_provider, xai_reasoning_effort,
)
from server.engine_rebuild.openai_compat_history import (
    translate_messages as _openai_compat_translate,
)
from server.engine_rebuild.model_router import ModelConfig
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.cache_routing import XAI_CONV_ID_HEADER, cache_routing_key

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Transport constants
# ---------------------------------------------------------------------------

_XAI_CHAT_URL = "https://api.x.ai/v1/chat/completions"


def _effective_chat_url(base_url: str | None) -> str:
    """Agent base_url override -> '<base>/chat/completions'; empty -> default."""
    if not base_url:
        return _XAI_CHAT_URL
    return base_url.rstrip("/") + "/chat/completions"


def _build_headers(api_key: str) -> dict[str, str]:
    """Auth header ONLY when a key exists -- keyless local endpoints get no
    Authorization header at all (never a malformed 'Bearer ')."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


# Long read timeout -- Grok reasoning models can spend minutes composing
# the reasoning trace before the first visible token appears.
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

_RETRIABLE_STATUS: frozenset[int] = frozenset({429, 500, 502, 503, 504, 529})

_DONE_SENTINEL = "[DONE]"
_SSE_DATA_PREFIX = "data:"


# ---------------------------------------------------------------------------
# Reasoning-effort from a thinking budget
# ---------------------------------------------------------------------------

# A thinking budget at or under this asks the "low" level, above it "high".
_EFFORT_LOW_CEIL: int = 6_000


def _reasoning_effort_for(
    model_config: ModelConfig,
    spec_mode: ThinkingMode,
    budget_tokens: int | None,
) -> str | None:
    """The optional ``reasoning_effort`` for an ENABLED thinking spec, or None.

    The word is one the model's capability row lists (``effort_tiers``, via
    ``effort_system.xai_reasoning_effort``); a row listing none -- grok-4 and
    the fast family, which reason on their own and reject the field, grok-3,
    any unknown id -- gets no field (modelsense-floor attempt 3: a row, never
    a name rule).
    """
    if spec_mode is not ThinkingMode.ENABLED:
        return None
    small = budget_tokens is not None and budget_tokens <= _EFFORT_LOW_CEIL
    return xai_reasoning_effort(EffortLevel.LOW if small else EffortLevel.HIGH, model_config)


# ---------------------------------------------------------------------------
# Message and tool translation
# ---------------------------------------------------------------------------

def _translate_messages(
    system_blocks: tuple[str, ...],
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Compose the OpenAI-compatible ``messages`` array for the request.

    Delegates to the shared history translator so xAI, OpenAI, and
    DeepSeek produce structurally identical wire payloads from a single
    canonical ledger projection.
    """
    return _openai_compat_translate(system_blocks, messages)


def _translate_tools(
    enabled_tools: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]] | None:
    """Wrap engine tool schemas in the OpenAI function-calling envelope.

    Returns ``None`` when no tools are configured so the ``tools`` key
    is omitted from the payload entirely -- xAI has historically
    rejected empty arrays on some model variants.
    """
    if not enabled_tools:
        return None
    wrapped: list[dict[str, Any]] = []
    for spec in enabled_tools:
        name = spec.get("name", "")
        params = spec.get("parameters") or spec.get("input_schema") or {}
        wrapped.append({
            "type": "function",
            "function": {
                "name": name,
                "description": spec.get("description", ""),
                "parameters": params,
            },
        })
    return wrapped or None


# ---------------------------------------------------------------------------
# Request assembly
# ---------------------------------------------------------------------------

def _build_payload(context: TurnContext) -> dict[str, Any]:
    """Assemble the JSON body for the streaming request."""
    model_id = context.model_config.model_id

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": _translate_messages(
            context.system_blocks, context.messages,
        ),
        "stream": True,
        **context.model_config.output_cap_field("max_tokens"),  # unknown limit: omitted
        # Request usage accounting on the terminal chunk (OpenAI-compat).
        "stream_options": {"include_usage": True},
    }

    tools = _translate_tools(context.enabled_tools)
    if tools is not None:
        payload["tools"] = tools

    effort = _reasoning_effort_for(
        context.model_config,
        context.thinking_spec.mode,
        context.thinking_spec.budget_tokens,
    )
    if effort is not None:
        payload["reasoning_effort"] = effort

    # Unified effort override (effort_system._resolve_xai): the level itself
    # when the model's capability row lists it, else the nearest listed level
    # below it; empty when the row lists none (grok-4 and the fast family,
    # which reason on their own, and any unknown id), so no field is sent.
    if context.effort_level is not None:
        effort_params = resolve_effort_for_provider(
            context.effort_level, context.model_config,
        )
        if effort_params:
            payload.update(effort_params)

    return payload


# ---------------------------------------------------------------------------
# Tool-call accumulator
# ---------------------------------------------------------------------------
# Tool calls arrive fragmented across chunks: the name/id appear once,
# then JSON argument fragments stream in. Buffer by ``index`` until the
# terminating ``finish_reason`` signal (or the stream ends), then emit
# a single ``ToolUseBlock`` per slot with parsed input.

class _ToolSlot:
    """Mutable accumulator for one in-flight tool call."""

    __slots__ = ("call_id", "name", "arg_fragments")

    def __init__(self) -> None:
        self.call_id: str | None = None
        self.name: str | None = None
        self.arg_fragments: list[str] = []


def _update_tool_slot(
    slots: dict[int, _ToolSlot],
    fragment: dict[str, Any],
) -> None:
    """Fold one ``delta.tool_calls`` element into the per-index slot."""
    idx = fragment.get("index", 0)
    if not isinstance(idx, int):
        idx = 0
    slot = slots.get(idx)
    if slot is None:
        slot = _ToolSlot()
        slots[idx] = slot

    call_id = fragment.get("id")
    if isinstance(call_id, str) and call_id:
        slot.call_id = call_id

    fn = fragment.get("function") or {}
    name = fn.get("name")
    if isinstance(name, str) and name:
        slot.name = name

    args_piece = fn.get("arguments")
    if isinstance(args_piece, str) and args_piece:
        slot.arg_fragments.append(args_piece)


def _flush_tool_slots(
    slots: dict[int, _ToolSlot],
) -> list[StreamEvent]:
    """Emit one ``ToolUseBlock`` per accumulated slot in deterministic order.

    When an argument buffer fails JSON decoding, a ``TurnError`` with
    ``code="tool_argument_decode_failed"`` and ``retriable=False`` is
    inserted immediately before the corresponding ``ToolUseBlock``.  The
    block is still emitted with ``input={}`` so downstream consumers can
    correlate the call by id and name and decide whether to abort or
    proceed with empty arguments.
    """
    events: list[StreamEvent] = []
    for idx in sorted(slots.keys()):
        slot = slots[idx]
        parsed, decode_err = _safe_parse_json("".join(slot.arg_fragments))
        call_id = slot.call_id or f"xai_call_{uuid.uuid4().hex[:12]}"
        if decode_err is not None:
            _log.warning(
                "xAI tool-call argument buffer failed to decode "
                "(index=%d, name=%s): %s",
                idx, slot.name, decode_err,
            )
            events.append(TurnError(
                code="tool_argument_decode_failed",
                message=(
                    f"Tool call '{slot.name or 'unknown'}' at index {idx} "
                    f"produced argument JSON that could not be decoded: "
                    f"{decode_err}"
                ),
                retriable=False,
            ))
        events.append(ToolUseBlock(
            tool_use_id=call_id,
            name=slot.name or "",
            input=parsed,
        ))
    slots.clear()
    return events


def _safe_parse_json(raw: str) -> tuple[dict[str, Any], str | None]:
    """Decode a buffered JSON argument string.

    Returns ``(parsed_dict, error_description)`` where ``error_description``
    is ``None`` on success or a short diagnostic string on failure.  An empty
    buffer is treated as a successful empty-input case (no error).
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


# ---------------------------------------------------------------------------
# Chunk normalization
# ---------------------------------------------------------------------------

class _UsageEmitter:
    """Guards against emitting the same usage counter more than once."""

    __slots__ = ("input_sent", "output_sent", "cache_sent")

    def __init__(self) -> None:
        self.input_sent = False
        self.output_sent = False
        self.cache_sent = False


def _process_chunk(
    chunk: dict[str, Any],
    tool_slots: dict[int, _ToolSlot],
    usage: _UsageEmitter,
) -> list[StreamEvent]:
    """Convert one decoded SSE chunk into zero or more stream events."""
    events: list[StreamEvent] = []

    # Usage metadata may appear standalone (final chunk with empty choices)
    # or alongside content. Emit once per counter per stream.
    usage_block = chunk.get("usage")
    if isinstance(usage_block, dict):
        events.extend(_extract_usage(usage_block, usage))

    choices = chunk.get("choices")
    if not isinstance(choices, list):
        return events

    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta") or {}

        # Native reasoning channel -> ThinkingDelta
        reasoning = delta.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            events.append(ThinkingDelta(thinking=reasoning))

        # Visible content -> TextDelta
        visible = delta.get("content")
        if isinstance(visible, str) and visible:
            events.append(TextDelta(text=visible))

        # Tool call fragments -> accumulator
        tc_list = delta.get("tool_calls")
        if isinstance(tc_list, list):
            for fragment in tc_list:
                if isinstance(fragment, dict):
                    _update_tool_slot(tool_slots, fragment)

        # When the model commits to tool calls, flush them now so the
        # turn handler records stop_reason=tool_use before the stream
        # closes.
        if choice.get("finish_reason") == "tool_calls":
            events.extend(_flush_tool_slots(tool_slots))

        # opus55bridge-d: xAI documents `refusal` ("The reason given by model
        # if the model is unable to generate a response"); it documents no
        # content_filter finish reason, so none is read here.
        refusal = refusal_from_chat_completions(
            "xai", refusal_text=delta.get("refusal"),
        )
        if refusal is not None:
            events.append(refusal)

    return events


def _extract_usage(
    usage_block: dict[str, Any],
    emitter: _UsageEmitter,
) -> list[StreamEvent]:
    """Pull prompt/completion token counts, honoring the one-shot guard.

    The cache receipt (C3) is new here in a way the other bridges' is not: the
    2026-07-07 oracle recorded xAI caching as NOT DOCUMENTED, so this bridge
    reported no cache metric by design. xAI now documents automatic caching on
    all Grok language models with ``prompt_tokens_details.cached_tokens``, so
    the honest gap is closed rather than perpetuated. xAI still documents no
    write field; the mapping leaves writes at 0 rather than inventing one.
    """
    events: list[StreamEvent] = []
    if not emitter.cache_sent:
        cache_event = read_xai_cache_usage(usage_block)
        if cache_event is not None:
            events.append(cache_event)
            emitter.cache_sent = True
    if not emitter.input_sent:
        prompt = usage_block.get("prompt_tokens")
        if isinstance(prompt, int) and prompt > 0:
            events.append(InputTokensUsed(tokens=prompt))
            emitter.input_sent = True
    if not emitter.output_sent:
        completion = usage_block.get("completion_tokens")
        if isinstance(completion, int) and completion > 0:
            events.append(OutputTokensUsed(tokens=completion))
            emitter.output_sent = True
    return events


# ---------------------------------------------------------------------------
# Error translation
# ---------------------------------------------------------------------------

def _raise_http_error(status: int, body_snippet: str, headers: Any = None) -> None:
    """Convert an HTTP status into a typed ``TurnError`` and raise it."""
    retriable = status in _RETRIABLE_STATUS
    if status in (401, 403):
        code = "auth_error"
    elif status == 429:
        code = "rate_limited"
    elif status >= 500:
        code = "server_error"
    else:
        code = "bad_request"
    raise TurnError(
        code=code,
        message=f"xAI HTTP {status}: {body_snippet[:400]}",
        retriable=retriable,
        **http_error_fields(status, body_snippet, headers),
    )


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

async def stream_xai(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a streaming xAI chat completion and yield normalized events.

    Raises ``TurnError`` on any transport or API failure so the retry
    wrapper in ``api_client`` can classify and potentially re-attempt
    the turn. The error's ``retriable`` flag is set according to the
    HTTP status or exception class.
    """
    api_key = context.api_key
    if not api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "xAI credential missing from TurnContext; the route layer "
                "must thread api_key through AgentLoopConfig for every "
                "streaming call."
            ),
            retriable=False,
        )

    payload = _build_payload(context)
    apply_sampling(context, WIRE_CHAT, payload)  # aimakeup-d: the person's temperature / top-p
    tap_wire(context, WIRE_CHAT, payload)  # the reasoning notice reads what is sent
    headers = _build_headers(api_key)
    # MM2 (compaction C-10): xAI routes requests sharing this header to the
    # server holding their cache (vendor line in cache_routing.py).
    routing_key = cache_routing_key(context.session_id)
    if routing_key:
        headers[XAI_CONV_ID_HEADER] = routing_key

    tool_slots: dict[int, _ToolSlot] = {}
    usage_emitter = _UsageEmitter()

    try:
        async with httpx.AsyncClient(timeout=_stream_timeout()) as client:
            async with client.stream(
                "POST", _effective_chat_url(context.base_url), json=payload, headers=headers,
            ) as response:
                if response.status_code >= 400:
                    body_bytes = await response.aread()
                    body_text = body_bytes.decode("utf-8", errors="replace")
                    _raise_http_error(response.status_code, body_text,
                                      getattr(response, "headers", None))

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
                        chunk = json.loads(body)
                    except json.JSONDecodeError:
                        _log.debug(
                            "Discarding malformed xAI SSE payload: %.120s",
                            body,
                        )
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    for event in _process_chunk(
                        chunk, tool_slots, usage_emitter,
                    ):
                        yield event

        # Flush any tool calls that did not receive a finish_reason marker
        # before the stream closed (defensive: some providers omit it when
        # the call is the last output of the turn).
        for event in _flush_tool_slots(tool_slots):
            yield event

    except TurnError:
        raise
    except httpx.ConnectError as exc:
        raise TurnError(
            code="connection_error",
            message=str(exc),
            retriable=True,
        ) from exc
    except httpx.TimeoutException as exc:
        raise TurnError(
            code="timeout",
            message=str(exc),
            retriable=True,
        ) from exc
    except httpx.HTTPError as exc:
        raise TurnError(
            code="transport_error",
            message=str(exc),
            retriable=True,
        ) from exc
