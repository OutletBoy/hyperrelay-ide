"""
Rebuild Engine -- OpenAI Chat Completions Stream Normalizer
===========================================================
Maps OpenAI's Chat Completions streaming protocol onto the engine's
typed ``StreamEvent`` channel. Target surface covers current GPT-5.x
(``gpt-5``, ``gpt-5.1``, ``gpt-5.2`` and their mini/nano variants) and
the o-series reasoning models (``o1``, ``o3``, ``o4``). Non-reasoning
models (GPT-4 family) are supported transparently -- they simply never
populate ``delta.reasoning_content`` so no ``ThinkingDelta`` events are
produced, preserving the honest-gap contract from the multi-provider
parity rules.

The public coroutine ``stream_openai`` satisfies the ``StreamFn``
protocol used by ``api_client._retry_on_transient``. Transport is
``httpx`` against the hosted REST endpoint; the official python SDK is
intentionally avoided so this module shares a single transport stack
with the xAI bridge and sidesteps SDK-version coupling.
"""
# TODO: EXTRACT (sec-9, modelsense-floor att3 item 13): over ~700 lines; next out: _dispatch_chunk + _harvest_usage.

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from server.engine_rebuild.reasoning_notice import WIRE_CHAT, tap_wire
from server.engine_rebuild.sampling import apply_sampling
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.refusal import refusal_from_chat_completions

from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    ModelNotice,
    OutputTokensUsed,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)
from server.engine_rebuild.effort_system import resolve_effort_for_provider
from server.engine_rebuild.profile_reasoning import takes_reasoning_effort
from server.engine_rebuild.openai_compat_history import (
    translate_messages as _openai_compat_translate,
)
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.cache_usage_mapping import read_openai_chat_cache_usage
from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.provider_field_retry import chat_tools_retry, without_learned_tools
# HTTP error translation lives in openai_stream_http (keypool-a1, sec-9);
# re-exported so every caller of these names is unchanged.
from server.engine_rebuild.openai_stream_http import (  # noqa: F401
    _LOCAL_RUNTIME_LABELS, _RETRIABLE_HTTP, _classify_http_failure,
    _local_connection_error_message,
)

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Transport configuration
# ---------------------------------------------------------------------------

_OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


def _effective_chat_url(base_url: str | None, keyless: bool = False) -> str:
    """Agent base_url override -> '<base>/chat/completions'; empty -> default.

    LIVE-SMOKE FIX (B6-a, 2026-07-14): a KEYLESS local record stores base_url as
    the runtime ROOT (enumeration composes root + /api/tags), but the compat
    chat endpoint lives at <root>/v1/chat/completions -- the bare append 404'd
    against real Ollama. For keyless classes the join inserts /v1, idempotently
    (an operator-pasted .../v1 base, the vLLM convention, must not double up).
    Cloud overrides keep the bare append VERBATIM (cloud bases carry their own
    /v1 -- api.openai.com/v1)."""
    if not base_url:
        return _OPENAI_CHAT_URL
    base = base_url.rstrip("/")
    if keyless:
        if not base.endswith("/v1"):
            base += "/v1"
        return base + "/chat/completions"
    return base + "/chat/completions"


def _build_headers(api_key: str) -> dict[str, str]:
    """Auth header ONLY when a key exists -- keyless local endpoints get no
    Authorization header at all (never a malformed 'Bearer ')."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _http_timeout() -> httpx.Timeout:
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


_SSE_PREFIX = "data:"
_STREAM_END_MARKER = "[DONE]"


# ---------------------------------------------------------------------------
# Which models take reasoning_effort (reasonday-c A4)
# ---------------------------------------------------------------------------
# The resolved capability profile decides (profile_reasoning), never the
# id: a model the provider ships tomorrow is sent the field on day one, and
# an old preview whose row declares no level (o1-mini) is not. Token-cap
# field: openai and openai_compat always send ``max_completion_tokens``;
# a local class (ollama, lmstudio) keeps max_tokens unless the profile says
# the model takes reasoning_effort.


# ---------------------------------------------------------------------------
# Effort mapping
# ---------------------------------------------------------------------------
# HyperRelay exposes reasoning budget as a token count; OpenAI exposes it
# as a qualitative enum. Two numeric thresholds split the space into the
# three public levels. The ceilings were chosen to match the intuition
# that a sub-3k budget is a light think, sub-12k is a deliberate one,
# and anything larger is a deep-reasoning request.

_EFFORT_THRESHOLDS: tuple[tuple[int, str], ...] = (
    (3_000, "low"),
    (12_000, "medium"),
)
_EFFORT_CEILING = "high"


def _effort_from_budget(budget_tokens: int | None) -> str:
    """Project a token budget onto OpenAI's reasoning_effort enum."""
    if budget_tokens is None:
        return _EFFORT_CEILING
    for ceiling, level in _EFFORT_THRESHOLDS:
        if budget_tokens < ceiling:
            return level
    return _EFFORT_CEILING


# ---------------------------------------------------------------------------
# Request body construction
# ---------------------------------------------------------------------------

def _translate_messages(
    system_blocks: tuple[str, ...],
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Build the ``messages`` array for the Chat Completions payload.

    Delegates to the shared OpenAI-compatible history translator so the
    OpenAI / xAI / DeepSeek transports share one projection layer and
    cannot drift against the canonical typed-block ledger.
    """
    return _openai_compat_translate(system_blocks, messages)


def _translate_tools(
    enabled_tools: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]] | None:
    """Project engine tool specs into the OpenAI function-tool envelope.

    Absent configuration returns ``None`` so the ``tools`` key is simply
    omitted from the payload -- an empty array triggers unhelpful
    400-class errors on some model variants.
    """
    if not enabled_tools:
        return None
    wrapped: list[dict[str, Any]] = []
    for spec in enabled_tools:
        wrapped.append({
            "type": "function",
            "function": {
                "name": spec.get("name", ""),
                "description": spec.get("description", ""),
                "parameters": spec.get("parameters") or spec.get("input_schema") or {},
            },
        })
    return wrapped or None


def _build_payload(context: TurnContext) -> dict[str, Any]:
    """Compose the JSON body sent to ``/v1/chat/completions``."""
    model_id = context.model_config.model_id
    reasoning = takes_reasoning_effort(context.model_config)

    body: dict[str, Any] = {
        "model": model_id,
        "messages": _translate_messages(
            context.system_blocks, context.messages,
        ),
        "stream": True,
        # Usage block arrives on the terminal chunk only when explicitly
        # requested; omitting this key suppresses token accounting.
        "stream_options": {"include_usage": True},
    }

    # openai / openai_compat: max_completion_tokens is the default. A
    # manifest-absent id (an Azure deployment name) must still get it.
    # The cap is model_router.request_output_cap's one rule: a known limit goes
    # verbatim (cloud reasoning budgets are never raised -- an over-limit
    # max_completion_tokens can 400); an unknown one is omitted for a cloud
    # model and raised to model_router.REASONING_OUTPUT_FLOOR for a local
    # server, whose own default can be tiny (the B6 live-smoke catch: reasoning
    # spent a 4,096 budget and the answer was dropped).
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    _local = context.model_config.provider.value in KEYLESS_PROVIDERS
    cap = context.model_config.output_cap(required=_local)
    _provider = context.model_config.provider.value
    cap_field = "max_completion_tokens" if _provider in ("openai", "openai_compat") or reasoning else "max_tokens"
    if cap is not None:
        body[cap_field] = cap

    tools = _translate_tools(context.enabled_tools)
    if tools is not None:
        body["tools"] = tools

    if reasoning and context.thinking_spec.mode is ThinkingMode.ENABLED:
        body["reasoning_effort"] = _effort_from_budget(
            context.thinking_spec.budget_tokens,
        )

    # Unified effort override: when the turn carries an explicit
    # effort_level, the provider-native resolver wins over any
    # thinking_spec-derived value above.
    if context.effort_level is not None and reasoning:
        effort_params = resolve_effort_for_provider(
            context.effort_level, context.model_config,
        )
        if effort_params:
            body.update(effort_params)

    return body


# ---------------------------------------------------------------------------
# Tool-call accumulation
# ---------------------------------------------------------------------------
# The Chat Completions streaming contract fragments each tool call
# across many chunks: metadata (id, name) arrives on the first frame for
# a given ``index``, argument JSON then streams in as an opaque string
# that must be concatenated verbatim before a final ``json.loads``.
# Attempting to parse mid-stream is unsafe -- partial JSON is not valid
# JSON -- so fragments are held until the terminal ``tool_calls``
# finish_reason (or, defensively, stream end) before emission.

class _PendingCall:
    """Mutable buffer capturing one tool call as fragments arrive."""

    __slots__ = ("call_id", "name", "args_buffer", "index")

    def __init__(self, index: int) -> None:
        self.call_id: str | None = None
        self.name: str | None = None
        self.args_buffer: list[str] = []
        self.index: int = index


def _absorb_tool_fragment(
    pending: dict[int, _PendingCall],
    fragment: dict[str, Any],
) -> None:
    """Merge a single ``delta.tool_calls[]`` element into its slot."""
    idx = fragment.get("index", 0)
    if not isinstance(idx, int):
        idx = 0
    slot = pending.get(idx)
    if slot is None:
        slot = _PendingCall(idx)
        pending[idx] = slot

    fid = fragment.get("id")
    if isinstance(fid, str) and fid:
        slot.call_id = fid

    fn = fragment.get("function")
    if isinstance(fn, dict):
        fn_name = fn.get("name")
        if isinstance(fn_name, str) and fn_name:
            slot.name = fn_name
        args_piece = fn.get("arguments")
        if isinstance(args_piece, str) and args_piece:
            slot.args_buffer.append(args_piece)


def _drain_pending_calls(
    pending: dict[int, _PendingCall],
) -> list[StreamEvent]:
    """Emit one ``ToolUseBlock`` per accumulated call in index order.

    A structured ``TurnError`` event is produced -- and yielded alongside
    the successful blocks -- when any call's argument buffer fails to
    decode. The stream is never aborted on a parse failure; downstream
    consumers decide whether to retry or surface the error.
    """
    out: list[StreamEvent] = []
    for idx in sorted(pending.keys()):
        slot = pending[idx]
        raw = "".join(slot.args_buffer)
        parsed, parse_err = _decode_arguments(raw)
        call_id = slot.call_id or f"oai_call_{uuid.uuid4().hex[:12]}"
        if parse_err is not None:
            _log.warning(
                "OpenAI tool-call arguments failed to decode "
                "(index=%d, name=%s): %s",
                idx, slot.name, parse_err,
            )
            out.append(TurnError(
                code="tool_argument_decode_failed",
                message=(
                    f"Tool call '{slot.name or 'unknown'}' at index {idx} "
                    f"produced invalid JSON arguments: {parse_err}"
                ),
                retriable=False,
            ))
        out.append(ToolUseBlock(
            tool_use_id=call_id,
            name=slot.name or "",
            input=parsed,
        ))
    pending.clear()
    return out


def _decode_arguments(raw: str) -> tuple[dict[str, Any], str | None]:
    """Best-effort JSON decode; returns (value, error_message)."""
    if not raw:
        return {}, None
    try:
        decoded = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    if not isinstance(decoded, dict):
        return {}, f"tool arguments were {type(decoded).__name__}, expected object"
    return decoded, None


# ---------------------------------------------------------------------------
# Usage accounting
# ---------------------------------------------------------------------------

def _harvest_usage(
    usage: dict[str, Any],
    gate: UsageGate,
) -> list[StreamEvent]:
    """Extract prompt/completion token counts, honoring the one-shot gate.

    Reasoning models report hidden-reasoning tokens inside
    ``completion_tokens_details.reasoning_tokens``. Those are already
    included in ``completion_tokens`` per OpenAI's accounting contract,
    so no double-counting is necessary -- the nested field is logged
    for observability only.

    Prompt-cache fields (C3) are read from the SAME usage block via the
    per-provider mapping, one-shot gated like the other two counters. A
    provider or model reporting no cache fields yields no event -- Ollama's
    keyless ``/v1`` surface, which shares this bridge, documents no prompt
    caching at all and falls out that way with no local-class branch.
    """
    out: list[StreamEvent] = []

    if not gate.cache_emitted:
        cache_event = read_openai_chat_cache_usage(usage)
        if cache_event is not None:
            out.append(cache_event)
            gate.cache_emitted = True

    if not gate.prompt_emitted:
        pt = usage.get("prompt_tokens")
        if isinstance(pt, int) and pt > 0:
            out.append(InputTokensUsed(tokens=pt))
            gate.prompt_emitted = True

    if not gate.completion_emitted:
        ct = usage.get("completion_tokens")
        if isinstance(ct, int) and ct > 0:
            out.append(OutputTokensUsed(tokens=ct))
            gate.completion_emitted = True
            details = usage.get("completion_tokens_details")
            if isinstance(details, dict):
                rt = details.get("reasoning_tokens")
                if isinstance(rt, int) and rt > 0:
                    _log.debug(
                        "OpenAI reported %d hidden reasoning tokens "
                        "(included in completion_tokens=%d)",
                        rt, ct,
                    )

    return out


# ---------------------------------------------------------------------------
# Per-chunk dispatch
# ---------------------------------------------------------------------------

def _dispatch_chunk(
    chunk: dict[str, Any],
    pending: dict[int, _PendingCall],
    usage_gate: UsageGate,
    keyless: bool = False,
) -> list[StreamEvent]:
    """Translate a single decoded SSE payload into stream events.

    ``keyless`` marks a local-class (keyless) turn. The empirical probe
    (2026-07-14, live Ollama + qwen3:0.6b) proved Ollama's OpenAI-compat
    ``/v1/chat/completions`` streams reasoning under ``delta.reasoning`` (NOT
    ``reasoning_content``). The alias below maps that field, SCOPED to keyless
    turns so cloud paths stay byte-identical -- a stray ``reasoning`` key on a
    cloud provider's delta must never fire a phantom bubble. Defaults False so
    every cloud call site is untouched.
    """
    events: list[StreamEvent] = []

    # Terminal usage chunk -- always inspected before choices because
    # OpenAI sometimes delivers it on a frame whose choices array is
    # empty.
    usage_block = chunk.get("usage")
    if isinstance(usage_block, dict):
        events.extend(_harvest_usage(usage_block, usage_gate))

    choices = chunk.get("choices")
    if not isinstance(choices, list):
        return events

    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            delta = {}

        # Reasoning channel -> ThinkingDelta (no fallback, no tag parse)
        think = delta.get("reasoning_content")
        if isinstance(think, str) and think:
            events.append(ThinkingDelta(thinking=think))

        # Keyless-scoped alias: Ollama's /v1 compat surface streams reasoning
        # under `reasoning` (probe 2026-07-14), not `reasoning_content`. Map it
        # for local (keyless) turns ONLY -- cloud paths stay byte-identical.
        # Still no fallback, no tag parse.
        if keyless:
            alt_think = delta.get("reasoning")
            if isinstance(alt_think, str) and alt_think:
                events.append(ThinkingDelta(thinking=alt_think))

        # Visible text -> TextDelta
        visible = delta.get("content")
        if isinstance(visible, str) and visible:
            events.append(TextDelta(text=visible))

        # Tool-call fragments -> buffered accumulator
        tool_deltas = delta.get("tool_calls")
        if isinstance(tool_deltas, list):
            for frag in tool_deltas:
                if isinstance(frag, dict):
                    _absorb_tool_fragment(pending, frag)

        # Terminal tool-call signal: OpenAI marks the final frame with
        # finish_reason="tool_calls" and does NOT emit per-call
        # terminators. Flush the accumulator here so the turn handler
        # observes stop_reason=tool_use before stream close.
        if choice.get("finish_reason") == "tool_calls":
            events.extend(_drain_pending_calls(pending))

        # opus55bridge-d: chat chunk `delta.refusal` ("The refusal message
        # generated by the model") and finish_reason "content_filter"
        # (OpenAI chat streaming reference, 2026-09-23).
        refusal = refusal_from_chat_completions(
            "openai",
            refusal_text=delta.get("refusal"),
            finish_reason=choice.get("finish_reason"),
        )
        if refusal is not None:
            events.append(refusal)

    return events


# ---------------------------------------------------------------------------
# Legacy token-cap fallback (openai_compat only)
# ---------------------------------------------------------------------------
# Older compatible servers reject max_completion_tokens. One resend with
# max_tokens, remembered per base URL for the process lifetime. Never the
# other direction. Any other 400 propagates unchanged.

_LEGACY_MAX_TOKENS_BASES: set[str] = set()


def _downgrade_to_max_tokens(payload: dict[str, Any]) -> dict[str, Any]:
    """Swap max_completion_tokens -> max_tokens for a legacy-compat retry."""
    rewritten = dict(payload)
    cap = rewritten.pop("max_completion_tokens", None)
    if cap is not None:
        rewritten["max_tokens"] = cap
    return rewritten


def _should_retry_legacy_cap(
    provider: str, status: int, message: str, cache_key: str,
) -> bool:
    if provider != "openai_compat" or status != 400:
        return False
    if cache_key in _LEGACY_MAX_TOKENS_BASES:
        return False
    low = message.lower()
    use_at = low.find(" use ")
    head = low if use_at < 0 else low[:use_at]
    if "max_completion_tokens" not in head:
        return False
    return "unsupported" in head or "not supported" in head


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

async def stream_openai(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a Chat Completions stream and yield normalized events.

    All transport and protocol failures are funneled into ``TurnError``
    so the retry layer in ``api_client`` can decide whether to re-issue
    the turn. Argument-decode failures are surfaced as yielded events
    rather than raised exceptions -- a malformed tool payload is a
    recoverable data error, not a transport failure.
    """
    api_key = context.api_key
    # Local (keyless) provider classes may stream WITHOUT a key -- gated by the
    # ONE keyless truth (KEYLESS_PROVIDERS), exactly as the parser 400 and the
    # roster-save gate are. Every cloud class keeps the hard rejection VERBATIM:
    # a global relaxation would let a misconfigured cloud agent stream keyless
    # and fail confusingly downstream (spec Sec 5; a sec-14 defect). Function-
    # local import mirrors agent_manager's KEYLESS_PROVIDERS consumer -- one
    # truth, no second set, no import cycle. _build_headers already no-ops the
    # Authorization header on an empty key, so a keyless local request is headerless.
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    _keyless = context.model_config.provider.value in KEYLESS_PROVIDERS
    if not api_key and not _keyless:
        raise TurnError(
            code="missing_api_key",
            message=(
                "OpenAI credential missing from TurnContext; the route layer "
                "must thread api_key through AgentLoopConfig for every "
                "streaming call."
            ),
            retriable=False,
        )

    payload = _build_payload(context)
    apply_sampling(context, WIRE_CHAT, payload)  # aimakeup-d: the person's temperature / top-p
    tap_wire(context, WIRE_CHAT, payload)  # the reasoning notice reads what is sent
    model_id = context.model_config.model_id
    payload = without_learned_tools(model_id, payload)  # newmodels: refused tools stay out
    headers = _build_headers(api_key)
    url = _effective_chat_url(context.base_url, keyless=_keyless)
    cache_key = (context.base_url or "").rstrip("/")
    provider_id = context.model_config.provider.value
    if provider_id == "openai_compat" and cache_key in _LEGACY_MAX_TOKENS_BASES:
        payload = _downgrade_to_max_tokens(payload)

    pending: dict[int, _PendingCall] = {}
    usage_gate = UsageGate()

    try:
        while True:
            async with httpx.AsyncClient(timeout=_http_timeout()) as client:
                async with client.stream(
                    "POST", url, json=payload, headers=headers,
                ) as response:
                    if response.status_code >= 400:
                        body = await response.aread()
                        snippet = body.decode("utf-8", errors="replace")
                        if _should_retry_legacy_cap(
                            provider_id, response.status_code, snippet, cache_key,
                        ):
                            _LEGACY_MAX_TOKENS_BASES.add(cache_key)
                            payload = _downgrade_to_max_tokens(payload)
                            continue
                        healed = chat_tools_retry(model_id, response.status_code, snippet, payload)
                        if healed is not None:  # tools a ROUTE / ASSUMED axis granted, refused
                            payload, notice = healed
                            yield ModelNotice(text=notice)
                            continue
                        raise _classify_http_failure(
                            response.status_code, snippet, getattr(response, "headers", None),
                        )

                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        stripped = line.strip()
                        if not stripped.startswith(_SSE_PREFIX):
                            continue
                        body_text = stripped[len(_SSE_PREFIX):].lstrip()
                        if not body_text or body_text == _STREAM_END_MARKER:
                            continue
                        try:
                            parsed = json.loads(body_text)
                        except json.JSONDecodeError:
                            _log.debug(
                                "Dropping undecodable OpenAI SSE payload: %.120s",
                                body_text,
                            )
                            continue
                        if not isinstance(parsed, dict):
                            continue

                        # Provider-level error frames are sometimes pushed
                        # mid-stream with HTTP 200 already committed.
                        err_obj = parsed.get("error")
                        if isinstance(err_obj, dict):
                            raise TurnError(
                                code="stream_error",
                                message=str(err_obj.get("message") or err_obj),
                                retriable=False,
                            )

                        for event in _dispatch_chunk(parsed, pending, usage_gate, keyless=_keyless):
                            yield event

            # Defensive flush: if the server omitted the tool_calls
            # finish_reason marker (seen rarely when the tool call is the
            # final output), ensure pending calls still reach the consumer.
            for event in _drain_pending_calls(pending):
                yield event
            break

    except TurnError:
        raise
    except httpx.ConnectError as exc:
        raise TurnError(
            code="connection_error",
            message=_local_connection_error_message(exc, context),
            retriable=True,
        ) from exc
    except httpx.TimeoutException as exc:
        raise TurnError(
            code="timeout",
            message=_local_connection_error_message(exc, context),
            retriable=True,
        ) from exc
    except httpx.HTTPError as exc:
        raise TurnError(
            code="transport_error",
            message=str(exc),
            retriable=True,
        ) from exc
