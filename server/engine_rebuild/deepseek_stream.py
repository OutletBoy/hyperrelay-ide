"""
Rebuild Engine -- DeepSeek Stream Normalizer
============================================
Bridges DeepSeek's OpenAI-compatible streaming endpoint into the typed
``StreamEvent`` protocol used by the rebuild engine. DeepSeek exposes
two distinct model surfaces:

* ``deepseek-reasoner`` -- reasoning model whose server streams a
  ``delta.reasoning_content`` string for chain-of-thought tokens ahead
  of the final ``delta.content`` answer. This channel maps straight to
  ``ThinkingDelta`` events. Per the current provider docs, function
  calling is NOT supported on this model surface; this module surfaces
  that capability gap explicitly rather than silently forwarding an
  unsupported ``tools`` payload.

* ``deepseek-chat`` -- non-reasoning model. Only ``delta.content``
  arrives -- no reasoning channel. This module emits zero
  ``ThinkingDelta`` events for chat and never fabricates reasoning by
  parsing visible text or injecting pseudo-tag instructions.

Entry point ``stream_deepseek`` matches the ``StreamFn`` protocol
consumed by the retry wrapper in ``api_client``.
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
from server.engine_rebuild.cache_usage_mapping import read_deepseek_cache_usage
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.refusal import refusal_from_chat_completions

from server.engine_rebuild.openai_compat_history import (
    translate_messages as _openai_compat_translate,
)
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
from server.engine_rebuild.turn_handler import TurnContext

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Transport configuration
# ---------------------------------------------------------------------------

_DEEPSEEK_CHAT_URL = "https://api.deepseek.com/v1/chat/completions"


def _effective_chat_url(base_url: str | None) -> str:
    """Agent base_url override -> '<base>/chat/completions'; empty -> default."""
    if not base_url:
        return _DEEPSEEK_CHAT_URL
    return base_url.rstrip("/") + "/chat/completions"


def _build_headers(api_key: str) -> dict[str, str]:
    """Auth header ONLY when a key exists -- keyless local endpoints get no
    Authorization header at all (never a malformed 'Bearer ')."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


# DeepSeek reasoner can spend a long time composing chain-of-thought
# before the first visible byte; grant generous read budget.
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

_RETRIABLE_STATUS: frozenset[int] = frozenset({429, 500, 502, 503, 504})

_SSE_DATA_PREFIX = "data:"
_DONE_SENTINEL = "[DONE]"

# ADR-026 single-source: the wire-side tool-DROP below (_build_payload) and the
# offering-side gate (agent_capabilities.model_supports_tool_calling) agree by
# construction -- the drop IS that gate, which reads the resolved profile's
# ``tool_calling`` axis (the reasoner rows state it), never a name prefix
# (reasonday-d2).
from server.engine_rebuild.agent_capabilities import (  # noqa: E402
    model_supports_tool_calling,
)


def _drops_tools(model_id: str) -> bool:
    """True when the model cannot take the ``tools`` param (its profile says
    it does not call tools, as DeepSeek's reasoner rows do)."""
    return not model_supports_tool_calling(model_id)


# ---------------------------------------------------------------------------
# Request translation
# ---------------------------------------------------------------------------

def _translate_messages(
    system_blocks: tuple[str, ...],
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Build the OpenAI-compatible ``messages`` array for DeepSeek.

    Delegates to the shared history translator. DeepSeek accepts the
    same wire shape as OpenAI -- a reasoning_content echo guard is no
    longer necessary because the shared translator never surfaces that
    field on outbound messages in the first place.
    """
    return _openai_compat_translate(system_blocks, messages)


def _translate_tools(
    enabled_tools: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]] | None:
    """Wrap engine tool schemas in the OpenAI function-calling envelope."""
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


def _build_payload(context: TurnContext) -> dict[str, Any]:
    """Assemble the JSON body for a streaming chat completion request.

    Honors the reasoner capability gap: when the target model is on
    the reasoning surface, tools are never attached to the payload.
    The gap is logged once at turn-start so operators can see it.
    """
    model_id = context.model_config.model_id
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": _translate_messages(
            context.system_blocks, context.messages,
        ),
        "stream": True,
        **context.model_config.output_cap_field("max_tokens"),  # unknown limit: omitted
        "stream_options": {"include_usage": True},
    }

    if _drops_tools(model_id):
        if context.enabled_tools:
            _log.info(
                "DeepSeek reasoner (%s) does not support function calling "
                "-- dropping %d tool schema(s) for this turn",
                model_id, len(context.enabled_tools),
            )
    else:
        tools = _translate_tools(context.enabled_tools)
        if tools is not None:
            payload["tools"] = tools

    return payload


# ---------------------------------------------------------------------------
# Tool-call accumulation
# ---------------------------------------------------------------------------
# Streamed tool calls split across chunks. One slot per ``index`` holds
# the accumulating JSON fragments until a terminating signal arrives.

class _ToolSlot:
    """Mutable buffer holding one in-flight tool call."""

    __slots__ = ("call_id", "name", "arg_fragments")

    def __init__(self) -> None:
        self.call_id: str | None = None
        self.name: str | None = None
        self.arg_fragments: list[str] = []


def _absorb_tool_fragment(
    slots: dict[int, _ToolSlot],
    fragment: dict[str, Any],
) -> None:
    """Merge a single ``delta.tool_calls`` element into its slot."""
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
    fn_name = fn.get("name")
    if isinstance(fn_name, str) and fn_name:
        slot.name = fn_name

    args_piece = fn.get("arguments")
    if isinstance(args_piece, str) and args_piece:
        slot.arg_fragments.append(args_piece)


def _drain_tool_slots(
    slots: dict[int, _ToolSlot],
) -> list[StreamEvent]:
    """Convert accumulated slots into ordered ``ToolUseBlock`` events."""
    events: list[StreamEvent] = []
    for idx in sorted(slots.keys()):
        slot = slots[idx]
        raw = "".join(slot.arg_fragments)
        parsed, parse_failed = _decode_argument_buffer(raw)
        call_id = slot.call_id or f"ds_call_{uuid.uuid4().hex[:12]}"
        if parse_failed:
            # Surface the parse failure as a non-fatal structured error so
            # the turn can still complete. Stream continues; the tool
            # block emits with an empty input dict so downstream code
            # can still correlate the call by id/name.
            events.append(TurnError(
                code="tool_argument_parse_error",
                message=(
                    f"DeepSeek tool call {call_id} ({slot.name or 'unknown'}) "
                    f"returned arguments that were not valid JSON"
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


def _decode_argument_buffer(raw: str) -> tuple[dict[str, Any], bool]:
    """Decode an accumulated JSON argument string.

    Returns ``(parsed_dict, parse_failed)``. Empty buffers decode
    successfully to an empty dict and are not treated as failures.
    """
    if not raw:
        return {}, False
    try:
        decoded = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        _log.warning(
            "DeepSeek tool argument buffer failed JSON decode: %.120s", raw,
        )
        return {}, True
    if not isinstance(decoded, dict):
        return {}, True
    return decoded, False


# ---------------------------------------------------------------------------
# Chunk dispatch
# ---------------------------------------------------------------------------

class _UsageEmitter:
    """Single-shot guard so each usage counter emits at most once."""

    __slots__ = ("input_sent", "output_sent", "cache_sent")

    def __init__(self) -> None:
        self.input_sent = False
        self.output_sent = False
        self.cache_sent = False


_FINISH_REASON_FLUSH: frozenset[str] = frozenset({"tool_calls"})


def _handle_chunk(
    chunk: dict[str, Any],
    tool_slots: dict[int, _ToolSlot],
    usage: _UsageEmitter,
) -> list[StreamEvent]:
    """Translate one decoded SSE chunk into zero or more stream events.

    Ordering within a single chunk: reasoning first, then visible text,
    then tool-call fragments. This mirrors DeepSeek's documented ordering
    (reasoning_content precedes content; the two are mutually exclusive
    per delta but this routine is tolerant of any combination).
    """
    events: list[StreamEvent] = []

    usage_block = chunk.get("usage")
    if isinstance(usage_block, dict):
        events.extend(_harvest_usage(usage_block, usage))

    choices = chunk.get("choices")
    if not isinstance(choices, list):
        return events

    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta") or {}

        # Reasoning channel: reasoner-only; chat never populates this.
        reasoning = delta.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            events.append(ThinkingDelta(thinking=reasoning))

        visible = delta.get("content")
        if isinstance(visible, str) and visible:
            events.append(TextDelta(text=visible))

        tc_list = delta.get("tool_calls")
        if isinstance(tc_list, list):
            for fragment in tc_list:
                if isinstance(fragment, dict):
                    _absorb_tool_fragment(tool_slots, fragment)

        finish_reason = choice.get("finish_reason")
        if isinstance(finish_reason, str) and finish_reason in _FINISH_REASON_FLUSH:
            events.extend(_drain_tool_slots(tool_slots))

        # opus55bridge-d: "content_filter if content was omitted due to a
        # flag from our content filters" (DeepSeek API docs, 2026-09-23).
        refusal = refusal_from_chat_completions(
            "deepseek", finish_reason=finish_reason,
        )
        if refusal is not None:
            events.append(refusal)

    return events


def _harvest_usage(
    usage_block: dict[str, Any],
    emitter: _UsageEmitter,
) -> list[StreamEvent]:
    """Pull token counters, honoring the single-shot guard.

    DeepSeek's context caching is automatic and default-on, so the cache receipt
    (C3) needs no request-shape change -- only this read. Note the mapping maps
    ``prompt_cache_miss_tokens`` to UNCACHED tokens, never to a write count:
    DeepSeek documents no cache-write field, and a miss is not a write receipt.
    """
    events: list[StreamEvent] = []
    if not emitter.cache_sent:
        cache_event = read_deepseek_cache_usage(usage_block)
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
# HTTP error classification
# ---------------------------------------------------------------------------

def _raise_http_error(status: int, body_snippet: str, headers: Any = None) -> None:
    """Map an HTTP status into a typed ``TurnError`` and raise it."""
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
        message=f"DeepSeek HTTP {status}: {body_snippet[:400]}",
        retriable=retriable,
        **http_error_fields(status, body_snippet, headers),
    )


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

async def stream_deepseek(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a DeepSeek streaming chat completion and yield normalized events.

    Raises ``TurnError`` on any transport or API failure so the retry
    wrapper can classify and potentially re-attempt the turn.
    """
    api_key = context.api_key
    if not api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "DeepSeek credential missing from TurnContext; the route "
                "layer must thread api_key through AgentLoopConfig for every "
                "streaming call."
            ),
            retriable=False,
        )

    payload = _build_payload(context)
    apply_sampling(context, WIRE_CHAT, payload)  # aimakeup-d: the person's temperature / top-p
    tap_wire(context, WIRE_CHAT, payload)  # the reasoning notice reads what is sent
    headers = _build_headers(api_key)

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
                            "Skipping malformed DeepSeek SSE payload: %.120s",
                            body,
                        )
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    for event in _handle_chunk(
                        chunk, tool_slots, usage_emitter,
                    ):
                        yield event

        # Defensive drain: flush any tool slots whose terminating
        # ``finish_reason`` was omitted before the stream closed.
        for event in _drain_tool_slots(tool_slots):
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
