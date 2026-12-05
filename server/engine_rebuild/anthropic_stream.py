"""
Rebuild Engine -- Anthropic Stream Normalizer
=============================================
Translates raw Anthropic SDK streaming events into the engine's typed
``StreamEvent`` protocol.  Handles thinking blocks, tool-use input
accumulation, server-initiated tool detection (advisor), and token
usage extraction.

The single public function ``stream_anthropic`` is called by
``api_client._retry_on_transient`` and yields ``StreamEvent`` instances.
On SDK errors it **raises** ``TurnError`` so the retry wrapper can
decide whether to retry or surface the failure.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import replace
from typing import Any

import anthropic

from server.engine_rebuild.reasoning_notice import WIRE_ANTHROPIC, tap_wire
from server.engine_rebuild.sampling import apply_sampling
from server.engine_rebuild.advisor_handler import (
    extract_advisor_result,
    parse_advisor_tool_use,
)
from server.engine_rebuild.anthropic_block_capture import (
    capture_delta,
    capture_start,
    capture_stop,
)
from server.engine_rebuild.anthropic_beta_headers import apply_beta_headers
# The prompt-cache receipt reader lives beside every other provider's reader;
# the telemetry registry names it here as ``_read_cache_usage``.
from server.engine_rebuild.cache_usage_mapping import (
    read_anthropic_cache_usage as _read_cache_usage,
)
from server.engine_rebuild.effort_system import get_effort_config
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild import provider_field_retry as field_retry
from server.engine_rebuild.refusal import refusal_from_anthropic
from server.engine_rebuild.request_self_heal import (
    ANTHROPIC,
    anthropic_named_field,
    anthropic_cap_limit,
    run_with_self_heal,
)
from server.engine_rebuild.stream_events import (
    AdvisorBlock,
    CacheTokensUsed,
    InputTokensUsed,
    OutputTokensUsed,
    ProgressDelta,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)
from server.engine_rebuild.fast_mode import notify_fast_mode_rejected
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.turn_handler import TurnContext

_log = logging.getLogger(__name__)

_ADVISOR_TOOL_NAME = "advisor"


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

async def stream_anthropic(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open an Anthropic streaming session and yield normalized events.

    Raises ``TurnError`` on any SDK exception so that the retry wrapper
    in ``api_client`` can catch and potentially retry.
    """
    if not context.api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "Anthropic credential missing from TurnContext; the route "
                "layer must thread api_key through AgentLoopConfig for "
                "every streaming call."
            ),
            retriable=False,
        )
    client = anthropic.AsyncAnthropic(
        api_key=context.api_key,
        **({"base_url": context.base_url} if context.base_url else {}),
    )
    params, markers_placed = _build_request_params_counted(context)
    apply_sampling(context, WIRE_ANTHROPIC, params)  # aimakeup-d: the person's temperature / top-p
    tap_wire(context, WIRE_ANTHROPIC, params)  # the reasoning notice reads what is sent

    # opus55bridge D7: a 400 that names a setting is retried once without it,
    # and the drop is remembered for this model (request_self_heal). newmodels
    # N3: a setting an ASSUMED or ROUTE axis added is also LEARNED, so later
    # turns resolve without it (provider_field_retry).
    model_id = context.model_config.model_id
    events = run_with_self_heal(
        provider=ANTHROPIC,
        model=model_id,
        params=params,
        attempt=field_retry.watch_anthropic(
            model_id, lambda p: _stream_attempt(client, context, p, markers_placed)),
        named_field=anthropic_named_field,
        # an unknown or assumed output limit -- ours or the person's own
        # number -- may sit above the model's real ceiling; lowering the
        # person's is told
        cap_limit=(anthropic_cap_limit if _cap_may_exceed(context.model_config)
                   or field_retry.limit_is_assumed(model_id) else None),
        cap_chosen=bool(getattr(context.model_config, "max_output_chosen", False)),
        chat=str(context.session_id or ""),  # told once per chat
    )
    async with aclosing(events):  # Stop closes the request at once (stopall-c)
        async for se in events:
            yield se


async def _stream_attempt(
    client: Any,
    context: TurnContext,
    params: dict[str, Any],
    markers_placed: int,
) -> AsyncGenerator[StreamEvent, None]:
    """One request: open the stream, yield normalized events, and map SDK
    exceptions to ``TurnError`` (the cause is kept for the self-heal reader)."""
    try:
        async with client.messages.stream(**params) as stream:
            # Per-block state keyed by content-block index
            block_types: dict[int, str] = {}
            block_meta: dict[int, dict[str, Any]] = {}
            json_buffers: dict[int, list[str]] = {}
            captures: dict[int, dict[str, Any]] = {}

            progress_updates = _wants_progress_updates(context.model_config)
            async for event in stream:
                for se in _process_event(
                    event, block_types, block_meta, json_buffers,
                    progress_updates=progress_updates, captures=captures,
                ):
                    if isinstance(se, CacheTokensUsed):
                        # The bridge stamps what IT placed onto the receipt
                        # it forwards (C2-R).  Placement truth exists only
                        # here: the provider never reports it, and the
                        # loop's assembler metadata over-counts every bridge
                        # that places nothing and under-counts this one's
                        # history markers.
                        se = replace(se, markers_emitted=markers_placed)
                    yield se

    except anthropic.AuthenticationError as exc:
        raise TurnError(
            code="auth_error", message=str(exc), retriable=False,
        ) from exc
    except anthropic.BadRequestError as exc:
        raise TurnError(
            code="bad_request", message=str(exc), retriable=False,
        ) from exc
    except anthropic.PermissionDeniedError as exc:
        raise TurnError(
            code="forbidden", message=str(exc), retriable=False,
        ) from exc
    except anthropic.RateLimitError as exc:
        # If fast mode was active on this request, the 429 may be a capacity
        # rejection of the accelerated-output header.  Notify the cooldown
        # state machine so subsequent turns omit the header automatically.
        if context.is_fast_mode:
            notify_fast_mode_rejected()
        raise TurnError(
            code="rate_limited", message=str(exc), retriable=True,
        ) from exc
    except anthropic.InternalServerError as exc:
        raise TurnError(
            code="server_error", message=str(exc), retriable=True,
        ) from exc
    except anthropic.APIConnectionError as exc:
        raise TurnError(
            code="connection_error", message=str(exc), retriable=True,
        ) from exc
    except anthropic.APIStatusError as exc:
        # Catch-all for status codes without dedicated exception classes
        # (e.g. 502 Bad Gateway, 503 Service Unavailable, 529 Overloaded)
        retriable = exc.status_code in {429, 500, 502, 503, 529}
        raise TurnError(
            code="api_error", message=str(exc), retriable=retriable,
        ) from exc
    except anthropic.APIError as exc:
        raise TurnError(
            code="api_error", message=str(exc), retriable=True,
        ) from exc


# ---------------------------------------------------------------------------
# Event processing  (sync generator -- called from the async loop)
# ---------------------------------------------------------------------------

def _process_event(
    event: Any,
    block_types: dict[int, str],
    block_meta: dict[int, dict[str, Any]],
    json_buffers: dict[int, list[str]],
    *,
    progress_updates: bool = False,
    captures: dict[int, dict[str, Any]] | None = None,
) -> list[StreamEvent]:
    """Convert a single SDK event into zero or more StreamEvents.

    ``captures`` (D9): per-stream state; each finished block also yields a
    ``ContentBlockCaptured`` for replay (see anthropic_block_capture). It runs
    beside the display branches, so display never decides replay.

    ``progress_updates`` is True when the request asked for
    ``thinking.display = "updates"``. Under that value the provider returns
    reasoning blocks EMPTY and only progress-update blocks with text, and marks
    them no other way: "treat a block as a progress update as soon as one of
    its thinking_delta events carries non-empty text" (vendor thinking docs,
    2026-09-23). So a non-empty thinking delta becomes a ``ProgressDelta``
    (shown between tool calls), and an empty one is dropped -- the vendor's
    rule for this mode is "render those and nothing else", and an empty
    delta would only open an empty thought bubble. With the flag False
    nothing changes.
    """
    ev_type = getattr(event, "type", None)
    results: list[StreamEvent] = []

    if ev_type == "message_start":
        usage = getattr(getattr(event, "message", None), "usage", None)
        # NEVER infer a cache hit from a drop in input_tokens (it excludes cache
        # reads by definition); see cache_usage_mapping.read_anthropic_cache_usage.
        if usage and getattr(usage, "input_tokens", None):
            results.append(InputTokensUsed(tokens=usage.input_tokens))
        cache_event = _read_cache_usage(usage)
        if cache_event is not None:
            results.append(cache_event)

    elif ev_type == "content_block_start":
        cb = event.content_block
        idx = event.index
        block_types[idx] = cb.type
        if cb.type in ("tool_use", "server_tool_use"):
            block_meta[idx] = {"id": cb.id, "name": cb.name}
            json_buffers[idx] = []
        capture_start(captures, idx, cb)

    elif ev_type == "content_block_delta":
        delta = event.delta
        delta_type = getattr(delta, "type", None)
        capture_delta(captures, event.index, delta)
        if delta_type == "text_delta":
            results.append(TextDelta(text=delta.text))
        elif delta_type == "thinking_delta":
            if not progress_updates:
                results.append(ThinkingDelta(thinking=delta.thinking))
            elif delta.thinking:
                results.append(ProgressDelta(text=delta.thinking))
            # else: an empty reasoning delta under "updates" -- nothing to show
        elif delta_type == "input_json_delta":
            idx = event.index
            if idx in json_buffers:
                json_buffers[idx].append(delta.partial_json)
        # signature_delta has no display event; capture_delta above keeps it

    elif ev_type == "content_block_stop":
        idx = event.index
        btype = block_types.get(idx)
        if (captured := capture_stop(captures, idx)) is not None:
            results.append(captured)

        if btype == "tool_use" and idx in block_meta:
            meta = block_meta[idx]
            parsed_input = _safe_parse_json(
                "".join(json_buffers.get(idx, [])),
            )
            results.append(ToolUseBlock(
                tool_use_id=meta["id"],
                name=meta["name"],
                input=parsed_input,
            ))

        elif btype == "server_tool_use" and idx in block_meta:
            results.extend(_handle_server_tool(
                block_meta[idx], json_buffers.get(idx, []),
            ))

        # Clean up per-block state
        block_types.pop(idx, None)
        block_meta.pop(idx, None)
        json_buffers.pop(idx, None)

    elif ev_type == "message_delta":
        usage = getattr(event, "usage", None)
        if usage and getattr(usage, "output_tokens", None) is not None:
            results.append(OutputTokensUsed(tokens=usage.output_tokens))
        # opus55bridge-d: "In the event stream, `stop_details` arrives on the
        # `message_delta` event alongside `stop_reason`" (vendor, 2026-09-23).
        # A refusal is an HTTP 200, so nothing else would ever mark the turn.
        delta = getattr(event, "delta", None)
        refusal = refusal_from_anthropic(
            getattr(delta, "stop_reason", None),
            getattr(delta, "stop_details", None),
        )
        if refusal is not None:
            results.append(refusal)

    # Helper events ("text", "input_json"), pings, message_stop,
    # and unrecognized types are intentionally ignored.
    elif ev_type not in (
        "text", "input_json", "message_stop", "ping", None,
    ):
        _log.debug("Skipping unrecognized stream event type: %s", ev_type)

    return results


# ---------------------------------------------------------------------------
# Server tool handling
# ---------------------------------------------------------------------------

def _handle_server_tool(
    meta: dict[str, Any],
    json_parts: list[str],
) -> list[StreamEvent]:
    """Build the appropriate event for a completed server_tool_use block."""
    parsed_input = _safe_parse_json("".join(json_parts))

    if meta["name"] == _ADVISOR_TOOL_NAME:
        # Validate via advisor_handler
        raw_block = {
            "type": "server_tool_use",
            "id": meta["id"],
            "name": _ADVISOR_TOOL_NAME,
            "input": parsed_input,
        }
        parsed = parse_advisor_tool_use(raw_block)
        # Attempt text extraction from the input payload
        extracted: str | None = None
        if parsed and isinstance(parsed_input, dict):
            # Try direct text field first, then advisor result extraction
            extracted = parsed_input.get("text")
            if extracted is None:
                result_proxy = {
                    "type": "advisor_tool_result",
                    "content": parsed_input,
                }
                extracted = extract_advisor_result(result_proxy)

        return [AdvisorBlock(
            tool_use_id=meta["id"],
            raw_input=parsed_input,
            extracted_text=extracted if isinstance(extracted, str) else None,
        )]

    # Non-advisor server tools are surfaced as regular tool blocks
    return [ToolUseBlock(
        tool_use_id=meta["id"],
        name=meta["name"],
        input=parsed_input,
    )]


# ---------------------------------------------------------------------------
# Prompt-cache markers  (extracted -- see anthropic_cache_markers)
# ---------------------------------------------------------------------------
# Marker PLACEMENT moved out at C2-T.  This module normalizes SDK events into
# typed StreamEvents; deciding where a cache_control marker belongs is a
# separate concern that had grown to roughly half the file.
#
# reset_cache_anchor_state and count_cache_markers are RE-EXPORTED, not
# re-implemented: existing callers bind them as attributes of THIS module
# (tests/sprint_cache/test_c2_anthropic_attach.py and
# verification/test_c2_cache_probes.py both do bridge.<name>()), and the anchor
# store is stateful -- a second copy would mean a second store and an anchor
# that silently never matches.
from server.engine_rebuild.anthropic_cache_markers import (  # noqa: F401
    apply_cache_markers,
    count_cache_markers,
    normalize_message_content,
    reset_cache_anchor_state,
)


# ---------------------------------------------------------------------------
# Thinking parameter  (extracted -- see anthropic_thinking)
# ---------------------------------------------------------------------------
# The thinking resolver moved out at keypool-c1g (item 3) so the Continue
# check reads the very answer this bridge sends.  RE-EXPORTED: callers bind
# these as attributes of THIS module (tests/sprint_cache/
# test_c2t_thinking_capability_gate.py, request_self_heal), and the warn-once
# latch is module state -- one copy, one latch.
from server.engine_rebuild.anthropic_thinking import (  # noqa: F401,E402
    _MIN_THINKING_BUDGET_TOKENS,
    _SUBSTITUTION_WARNED_MODELS,
    _clamp_thinking_budget,
    _resolve_thinking_param,
    _wants_progress_updates,
    reset_thinking_substitution_warned,
    resolve_send_thinking,
)


# ---------------------------------------------------------------------------
# Request parameter assembly
# ---------------------------------------------------------------------------

def _build_request_params_counted(
    context: TurnContext,
) -> tuple[dict[str, Any], int]:
    """Assemble keyword arguments for ``client.messages.stream()``.

    Returns ``(params, markers_placed)``.  The second element is
    ``apply_cache_markers``' placed count, which ``stream_anthropic`` stamps
    onto the ``CacheTokensUsed`` receipt (C2-R) -- placement happens inside
    this function, so the count must leave it or it dies here.
    """
    params: dict[str, Any] = {
        "model": context.model_config.model_id,
        "max_tokens": context.model_config.output_cap(required=True),  # never the 4096 floor
        "messages": normalize_message_content(context.messages),
        "system": [
            {"type": "text", "text": block}
            for block in context.system_blocks
        ],
    }

    # Tools -- omit key entirely when empty
    if context.enabled_tools:
        params["tools"] = list(context.enabled_tools)

    # Prompt-cache markers.  Applied here, before the beta-header context is
    # built, so the beta-header step below observes the real shape.
    markers_placed = apply_cache_markers(context, params)

    # Thinking configuration: one resolver (anthropic_thinking, keypool-c1g item
    # 3) decides the thinking this send carries -- the spec's shape for what the
    # MODEL accepts, the between-call notes, the effort tier's budget -- and
    # the Continue check reads the same answer (``sends_thinking``).
    max_output = params["max_tokens"]
    spec = context.thinking_spec
    thinking, effort_params = resolve_send_thinking(
        spec, context.model_config, context.effort_level, max_output,
    )
    progress_updates = _wants_progress_updates(context.model_config)
    if thinking is not None:
        params["thinking"] = thinking
    # DISABLED (and an unsatisfiable budget window): omit the thinking key
    if context.effort_level is not None:
        if effort_params:
            params.update(effort_params)
        effort_cfg = get_effort_config(
            context.effort_level, context.model_config.model_id,
            context.model_config,
        )
        if effort_cfg:
            params["output_config"] = effort_cfg

    # opus55bridge-c (D4) -- the safety net for replayed thinking, never the
    # fix. A model whose row binds (manifest axis) answers a replayed block
    # after an edited system/tools/earlier message with a 400; "drop_block"
    # drops that block and every later thinking block instead. The field lives
    # on the thinking object, so it is added only where one is sent.
    binds = bool(getattr(context.model_config, "thinking_block_binding", False))
    sent = params.get("thinking")
    if binds and isinstance(sent, dict) and sent.get("type") in ("adaptive", "enabled"):
        params["thinking"] = {
            **sent, "block_binding": {"prefix_mismatch_behavior": "drop_block"},
        }

    # Beta headers for features that have not yet graduated to GA, through the
    # C62 per-chat latch (compaction C-10) -- see anthropic_beta_headers.py.
    apply_beta_headers(
        params, context, provider=Provider.ANTHROPIC.value,
        has_thinking=spec.mode != ThinkingMode.DISABLED,
        progress_updates=progress_updates, binds=binds,
    )

    return params, markers_placed


def _cap_may_exceed(model_config: Any) -> bool:
    """Whether the cap sent may sit above the model's real ceiling: its limit
    is not a fact about the model (ours, or the person's own number)."""
    return (not getattr(model_config, "max_output_known", True)
            or bool(getattr(model_config, "max_output_chosen", False)))


def _build_request_params(context: TurnContext) -> dict[str, Any]:
    """The params dict alone -- the seam existing suites build against.

    The bridge itself uses ``_build_request_params_counted`` so the placed
    count survives to the usage receipt; everything that only needs the wire
    shape keeps this signature.
    """
    params, _ = _build_request_params_counted(context)
    return params


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def _safe_parse_json(raw: str) -> dict[str, Any]:
    """Parse accumulated JSON fragments, returning ``{}`` on failure."""
    if not raw:
        return {}
    try:
        result = json.loads(raw)
        return result if isinstance(result, dict) else {}
    except (json.JSONDecodeError, ValueError):
        _log.warning(
            "Failed to parse accumulated tool input JSON: %.100s", raw,
        )
        return {}
