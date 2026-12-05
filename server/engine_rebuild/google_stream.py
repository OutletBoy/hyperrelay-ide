"""
Rebuild Engine -- Google Gemini Stream Normalizer
=================================================
Translates native Google Gemini SDK streaming events into the engine's
typed ``StreamEvent`` protocol.  Uses the ``google-genai`` SDK for all
API communication including async streaming, thinking parts, function
calls, and usage metadata extraction.

Gemini 2.5+ and 3.x models expose native reasoning via a ``thought``
boolean flag on content parts.  These are mapped directly to
``ThinkingDelta`` events -- no tag injection, no text parsing.

The single public function ``stream_google`` conforms to the
``StreamFn`` protocol consumed by ``api_client._retry_on_transient``.
"""
# TODO: EXTRACT (sec-9, modelsense-floor att3 item 13): over ~700 lines; next out: _translate_messages + _user_parts_from_blocks.

from __future__ import annotations

import base64
import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from google import genai  # noqa: F401 -- the SDK module (tests swap genai.Client)
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from server.engine_rebuild.google_connection import (  # noqa: F401 -- sdk_client_options re-exported
    close_send,
    new_client,
    open_http_client,
    sdk_client_options,
)
from server.engine_rebuild.reasoning_notice import WIRE_GOOGLE, tap_wire
from server.engine_rebuild.sampling import apply_sampling
from server.engine_rebuild.key_pool_errors import sdk_error_fields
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
    EffortLevel, declared_thinking_level, resolve_effort_for_provider)
from server.engine_rebuild.env_resolution import should_disable_thinking
from server.engine_rebuild.gemini_field_retry import run_gemini
from server.engine_rebuild.gemini_thinking_level import (
    BUDGET_CONTROL, LEVEL_CEILING as _LEVEL_CEILING, LEVEL_CONTROL,
    budget_level, level_word, thinking_control,
)
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.cache_usage_mapping import read_google_cache_usage
from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.refusal import refusal_from_gemini_chunk as _refusal_from_chunk
# Client-error wording lives in its own module (argonrow); the names stay
# importable here for the callers and tests that read them from this bridge.
from server.engine_rebuild.gemini_client_errors import (  # noqa: F401
    free_tier_refused as _free_tier_refused,
    google_client_error_message as _google_client_error_message,
)

_log = logging.getLogger(__name__)


# Gemini thinking: the level-or-budget choice and the thresholds live in
# server/engine_rebuild/gemini_thinking_level.py (read from the resolved
# capability axes, never from the model id -- argonrow).


# ---------------------------------------------------------------------------
# Message format translation
# ---------------------------------------------------------------------------

def _build_tool_use_name_index(
    messages: tuple[dict[str, Any], ...],
) -> dict[str, str]:
    """Build a ``tool_use_id -> name`` index from the entire ledger.

    Gemini's ``function_response`` Part requires the originating
    function name, not just an id -- the canonical ledger carries the
    name on the assistant's ``tool_use`` block.  A single forward pass
    across history is the cheapest way to resolve this at translation
    time, and the map is scoped to this call so it picks up any
    turn-local tool_use blocks as well.
    """
    index: dict[str, str] = {}
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "tool_use":
                continue
            call_id = block.get("id")
            name = block.get("name")
            if isinstance(call_id, str) and call_id and isinstance(name, str):
                index[call_id] = name
    return index


def _assistant_parts_from_blocks(
    blocks: list[dict[str, Any]],
) -> list[genai_types.Part]:
    """Project a typed-block assistant turn into Gemini Parts.

    ``text`` blocks become ``Part(text=...)``.  ``tool_use`` blocks
    become ``Part(function_call=FunctionCall(...))`` with the input
    dict forwarded verbatim -- Gemini expects the native args shape,
    not a JSON-serialized string.
    """
    parts: list[genai_types.Part] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                parts.append(genai_types.Part(text=text_value))
        elif btype == "tool_use":
            call_id = block.get("id") or ""
            name = block.get("name", "") or ""
            raw_input = block.get("input", {})
            args = raw_input if isinstance(raw_input, dict) else {}
            meta = block.get("provider_metadata") or {}
            sig_b64 = meta.get("gemini_thought_signature") if isinstance(meta, dict) else None
            sig_bytes = base64.b64decode(sig_b64) if sig_b64 else None
            part_kwargs: dict[str, Any] = {
                "function_call": genai_types.FunctionCall(
                    id=call_id,
                    name=name,
                    args=args,
                ),
            }
            if sig_bytes is not None:
                part_kwargs["thought_signature"] = sig_bytes
            parts.append(genai_types.Part(**part_kwargs))
    return parts


def _user_parts_from_blocks(
    blocks: list[dict[str, Any]],
    name_index: dict[str, str],
) -> list[genai_types.Part]:
    """Project a typed-block user turn into Gemini Parts.

    ``tool_result`` blocks become ``Part(function_response=...)`` with
    the originating name resolved from ``name_index``.  A block whose
    ``tool_use_id`` never appeared on a prior assistant turn is
    dropped rather than invented -- Gemini rejects a function_response
    whose name does not match an earlier function_call, and fabricating
    a placeholder name would hide the upstream history-assembly bug.

    Plain ``text`` blocks (multimodal user input in future slices) pass
    through as Part(text=...) for forward compatibility.
    """
    parts: list[genai_types.Part] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "tool_result":
            call_id = block.get("tool_use_id", "")
            name = name_index.get(call_id)
            if not name:
                _log.warning(
                    "Gemini translator dropping tool_result with no "
                    "matching tool_use (id=%r)", call_id,
                )
                continue
            payload = block.get("content", "")
            response = {
                "content": payload,
                "is_error": bool(block.get("is_error", False)),
            }
            parts.append(genai_types.Part(
                function_response=genai_types.FunctionResponse(
                    name=name,
                    response=response,
                ),
            ))
        elif btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                parts.append(genai_types.Part(text=text_value))
        elif btype == "image":
            source = block.get("source", {})
            b64_data = source.get("data", "")
            mime = source.get("media_type", "image/png")
            print(f"[Gemini] Translating image block: mime={mime}, b64_len={len(b64_data)}")
            try:
                raw_bytes = base64.b64decode(b64_data)
                parts.append(genai_types.Part(
                    inline_data=genai_types.Blob(mime_type=mime, data=raw_bytes),
                ))
                print(f"[Gemini] Image decoded OK: {len(raw_bytes)} bytes")
            except Exception as exc:
                _log.warning("Failed to decode image for Gemini: %r", exc)
    return parts


def _translate_messages(
    messages: tuple[dict[str, Any], ...],
) -> list[genai_types.Content]:
    """Convert engine message dicts into Gemini-native Content objects.

    Gemini uses ``"model"`` for assistant-produced turns and ``"user"``
    for human turns.  System messages are handled separately via
    ``system_instruction`` and are excluded here.

    The ledger's typed-block content (``{"type": "tool_use"}``,
    ``{"type": "tool_result"}``) projects onto Gemini's native
    ``function_call`` / ``function_response`` Parts.  Plain-string
    content is wrapped as a single text Part.
    """
    name_index = _build_tool_use_name_index(messages)
    contents: list[genai_types.Content] = []

    for msg in messages:
        role = msg.get("role", "user")
        if role == "system":
            continue

        gemini_role = "model" if role == "assistant" else "user"
        content = msg.get("content", "")

        if isinstance(content, list):
            if role == "assistant":
                parts = _assistant_parts_from_blocks(content)
            else:
                parts = _user_parts_from_blocks(content, name_index)
            if not parts:
                continue
            contents.append(genai_types.Content(
                role=gemini_role, parts=parts,
            ))
            continue

        text_value = content if isinstance(content, str) else ""
        contents.append(genai_types.Content(
            role=gemini_role,
            parts=[genai_types.Part(text=text_value)],
        ))
    return contents


# ---------------------------------------------------------------------------
# Tool schema translation
# ---------------------------------------------------------------------------

# JSON Schema keywords Gemini's function_declarations rejects.  Anthropic
# and OpenAI accept the full JSON Schema surface, so tool authors write
# native schemas and the Gemini translator prunes here rather than
# forcing every tool to be aware of provider quirks.
#
# NOTE (SB-3.16, 2026-04-26): "anyOf" was formerly listed here but the
# current Gemini Schema spec explicitly supports it
# (https://ai.google.dev/api/caching#schema).  It has been removed so
# discriminated-union / polymorphic tool schemas using anyOf reach the
# provider intact.
_GEMINI_UNSUPPORTED_KEYS: frozenset[str] = frozenset({
    "additionalProperties",
    "additional_properties",
    "$schema",
    "$ref",
    "patternProperties",
    "propertyNames",
    "const",
    "allOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
    "exclusiveMaximum",
    "exclusiveMinimum",
})


def _gemini_safe_schema(schema: Any) -> Any:
    """Return a deep copy of ``schema`` with Gemini-unsupported keys removed.

    Walks ``properties`` (dict of sub-schemas) and ``items`` (sub-schema
    or list) recursively.  Input is never mutated -- the same dict is
    handed to other provider normalizers where the stripped keys are
    valid and load-bearing.
    """
    if schema is None:
        return None
    if not isinstance(schema, dict):
        return schema

    cleaned: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _GEMINI_UNSUPPORTED_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            cleaned[key] = {
                prop_name: _gemini_safe_schema(prop_schema)
                for prop_name, prop_schema in value.items()
            }
        elif key == "items":
            if isinstance(value, list):
                cleaned[key] = [_gemini_safe_schema(item) for item in value]
            else:
                cleaned[key] = _gemini_safe_schema(value)
        elif isinstance(value, dict):
            cleaned[key] = _gemini_safe_schema(value)
        else:
            cleaned[key] = value
    return cleaned


def _translate_tools(
    enabled_tools: tuple[dict[str, Any], ...],
) -> list[genai_types.Tool] | None:
    """Convert engine tool schemas to Gemini function declarations.

    Returns None when no tools are provided (omitting the key entirely
    from the API request prevents Gemini from attempting function calls).
    """
    if not enabled_tools:
        return None

    declarations: list[genai_types.FunctionDeclaration] = []
    for tool_spec in enabled_tools:
        name = tool_spec.get("name", "")
        description = tool_spec.get("description", "")
        # Gemini expects input_schema / parameters as a Schema object
        raw_params = tool_spec.get("input_schema") or tool_spec.get("parameters")
        params = _gemini_safe_schema(raw_params)
        decl = genai_types.FunctionDeclaration(
            name=name,
            description=description,
            parameters=params,
        )
        declarations.append(decl)

    if not declarations:
        return None

    return [genai_types.Tool(function_declarations=declarations)]


# ---------------------------------------------------------------------------
# Request assembly
# ---------------------------------------------------------------------------

def _studio_thinking(
    control: str | None, level: str, budget: int,
) -> genai_types.ThinkingConfig:
    """The SDK ThinkingConfig for *control*: the level word, the budget, or
    neither (includeThoughts alone -- no knob is known for the model)."""
    if control == LEVEL_CONTROL:
        return genai_types.ThinkingConfig(include_thoughts=True,
                                          thinking_level=level)
    if control == BUDGET_CONTROL:
        return genai_types.ThinkingConfig(include_thoughts=True,
                                          thinking_budget=budget)
    return genai_types.ThinkingConfig(include_thoughts=True)


def _build_request_params(
    context: TurnContext,
) -> dict[str, Any]:
    """Assemble keyword arguments for the SDK streaming call.

    Returns a dict with keys: model, contents, config.
    """
    model_id = context.model_config.model_id

    # -- System instruction from prompt segments
    system_text = "\n\n".join(context.system_blocks) if context.system_blocks else None

    # -- Conversation history
    contents = _translate_messages(context.messages)

    # -- Thinking configuration: which knob (a level word, a budget, or
    # none) comes from the resolved axes (gemini_thinking_level).
    mc = context.model_config
    control = thinking_control(mc)
    thinking_cfg: genai_types.ThinkingConfig | None = None
    spec = context.thinking_spec

    if spec.mode == ThinkingMode.ENABLED:
        budget = spec.budget_tokens if spec.budget_tokens is not None else 10_000
        thinking_cfg = _studio_thinking(
            control, budget_level(mc, spec.budget_tokens), budget)
    elif spec.mode == ThinkingMode.ADAPTIVE:
        # Defensive: ADAPTIVE should not reach Gemini after Action 1 fix.
        # Treat as ENABLED with default budget as a safe fallback.
        _log.warning(
            "ThinkingMode.ADAPTIVE reached Gemini normalizer for %s "
            "-- falling back to ENABLED with default budget",
            model_id,
        )
        thinking_cfg = _studio_thinking(
            control, level_word(mc, _LEVEL_CEILING), 10_000)
    # DISABLED: thinking_cfg stays None -- omitted from config

    # Effort override. The asked level, as the nearest level the profile declares (level_word),
    # goes out as the SDK's upper-case word, as on Vertex (reasonday-d4); any other level takes
    # the resolver's {"thinking_config": {"thinking_budget": N}}, lifted into the SDK object
    # (an empty dict, or a non-reasoning model, leaves the thinking_cfg above untouched).
    asked = None if should_disable_thinking() else context.effort_level  # the switch wins, as on Vertex
    near = None if asked is None else EffortLevel(level_word(mc, asked.value).lower())
    declared = None if near is None else declared_thinking_level(near, mc)
    if declared is not None and control == LEVEL_CONTROL:
        thinking_cfg = _studio_thinking(control, declared.upper(), 0)
    elif asked is not None:
        effort_params = resolve_effort_for_provider(asked, mc)
        override_cfg = effort_params.get("thinking_config")
        if isinstance(override_cfg, dict):
            override_budget = override_cfg.get("thinking_budget")
            if isinstance(override_budget, int):
                thinking_cfg = _studio_thinking(
                    control, budget_level(mc, override_budget), override_budget)

    # -- Tool configuration
    # HOTFIX 2026-05-22 (Vertex parity): explicit functionCallingConfig
    # mode declaration. Gemini defaults to AUTO when the field is omitted,
    # but per Vertex/Gemini API docs an explicit AUTO improves tool-use
    # reliability vs leaving the field unset (the model treats absent
    # config as "no tool preference signaled" rather than "use tools when
    # appropriate"). Same logic mirrored in vertex_stream._build_request_body.
    translated_tools = _translate_tools(context.enabled_tools)
    tool_config_kwarg: dict[str, Any] = {}
    if translated_tools:
        tool_config_kwarg["tool_config"] = genai_types.ToolConfig(
            function_calling_config=genai_types.FunctionCallingConfig(
                mode=genai_types.FunctionCallingConfigMode.AUTO,
            ),
        )

    # -- Generation parameters (an unknown output limit is left unset: modelsense-floor)
    gen_config = genai_types.GenerateContentConfig(
        max_output_tokens=context.model_config.output_cap(),
        thinking_config=thinking_cfg,
        system_instruction=system_text,
        tools=translated_tools,
        **tool_config_kwarg,
    )

    return {
        "model": model_id,
        "contents": contents,
        "config": gen_config,
    }


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

def stream_google(context: TurnContext) -> AsyncGenerator[StreamEvent, None]:
    """One Gemini turn, sent once more without a field an assumed axis added
    when Google refuses it (gemini_field_retry, reasonday-b)."""
    return run_gemini(context, _stream_google_once, _build_request_params)


async def _stream_google_once(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a Gemini streaming session and yield normalized events.

    Raises ``TurnError`` on any SDK or API exception so the retry
    wrapper in ``api_client`` can catch and potentially retry.
    """
    api_key = context.api_key
    if not api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "Gemini credential missing from TurnContext; the route layer "
                "must thread api_key through AgentLoopConfig for every "
                "streaming call."
            ),
            retriable=False,
        )

    # stopkill: its own connection, never the SDK's aiohttp default (google_connection)
    http_client = open_http_client()
    client = None
    try:
        client = new_client(api_key, getattr(context, "base_url", ""), http_client)
        params = _build_request_params(context)
        apply_sampling(context, WIRE_GOOGLE, params)  # aimakeup-d: the person's temperature / top-p
        tap_wire(context, WIRE_GOOGLE, params)  # the reasoning notice reads what is sent

        response_stream = await client.aio.models.generate_content_stream(
            model=params["model"],
            contents=params["contents"],
            config=params["config"],
        )

        # One gate per turn: prevents multi-chunk usage_metadata from
        # being counted multiple times in the turn-handler accumulator.
        usage_gate = UsageGate()

        async for chunk in response_stream:
            # Streaming chunks may arrive with candidates=None during
            # the initial thinking phase -- skip those safely
            for candidate in chunk.candidates or ():
                content = candidate.content
                if content is None or content.parts is None:
                    continue

                for part in content.parts:
                    for ev in _normalize_part(part):
                        yield ev

            # opus55bridge-d: a blocked prompt (promptFeedback.blockReason)
            # or a policy finishReason is the provider refusing; one
            # normalized ModelRefusal, same words as every provider. Read
            # AFTER the chunk's own parts (refusalnotice F4): text that
            # arrives with the SAFETY finish was written before the stop.
            refusal = _refusal_from_chunk(chunk)
            if refusal is not None:
                yield refusal

            # Usage metadata may appear on any chunk (typically the last)
            for ev in _extract_usage(chunk, usage_gate):
                yield ev

    except genai_errors.ClientError as exc:
        # 400-499 range: auth failures, bad requests, permission denied.
        # Message text is class-split (429-wallet / 403-restriction / 404) for an
        # honest surface; retry classification is UNCHANGED (429 stays transient).
        # A free-tier key refused for a paid-only model (limit 0) is final:
        # no wait and no retry with the same key changes it (argonrow).
        retriable = getattr(exc, "code", 0) == 429 and not _free_tier_refused(exc)
        raise TurnError(
            code="client_error",
            message=_google_client_error_message(exc, context.model_config.model_id),
            retriable=retriable,
            **sdk_error_fields(exc),  # keypool-a1: status, body, wait
        ) from exc
    except genai_errors.ServerError as exc:
        # 500-599 range: transient server failures
        raise TurnError(
            code="server_error",
            message=str(exc),
            retriable=True,
            **sdk_error_fields(exc),
        ) from exc
    except genai_errors.APIError as exc:
        # Catch-all for any other API error (ClientError/ServerError already
        # matched above; a bare APIError carrying a 4xx wallet/restriction/404
        # still gets the honest split -- retry classification unchanged).
        status = getattr(exc, "code", 0)
        retriable = (status in {429, 500, 502, 503}
                     and not _free_tier_refused(exc))
        raise TurnError(
            code="api_error",
            message=_google_client_error_message(exc, context.model_config.model_id),
            retriable=retriable,
            **sdk_error_fields(exc),
        ) from exc
    except ConnectionError as exc:
        raise TurnError(
            code="connection_error",
            message=str(exc),
            retriable=True,
        ) from exc
    except httpx.TransportError as exc:
        # stopkill: the send rides httpx now; a dropped or refused connection
        # is the same passing trouble ConnectionError was, retried the same way.
        raise TurnError(
            code="connection_error",
            message=f"Could not reach Google ({type(exc).__name__}). Trying again may work.",
            retriable=True,
        ) from exc
    except httpx.HTTPError as exc:
        # stopkill-b: any other httpx failure (a reply that could not be
        # decoded, too many redirects) is retried as every sibling bridge does
        raise TurnError(
            code="transport_error",
            message=f"Google's reply could not be read ({type(exc).__name__}). Trying again may work.",
            retriable=True,
        ) from exc
    finally:  # Stop closes the request at once (stopall-c, stopkill)
        await close_send(http_client, client)


# ---------------------------------------------------------------------------
# Part normalization
# ---------------------------------------------------------------------------

def _normalize_part(part: genai_types.Part) -> list[StreamEvent]:
    """Convert a single Gemini content part into stream events."""
    events: list[StreamEvent] = []

    # Native thinking: part.thought is True for reasoning content
    if part.thought is True and part.text:
        events.append(ThinkingDelta(thinking=part.text))
        return events

    # Function call: model requesting tool execution
    if part.function_call is not None:
        fc = part.function_call
        # Gemini may provide an ID; generate one if absent
        call_id = fc.id if fc.id else f"gcall_{uuid.uuid4().hex[:12]}"
        sig = getattr(part, "thought_signature", None)
        metadata: dict[str, Any] | None = None
        if sig is not None:
            metadata = {
                "gemini_thought_signature": base64.b64encode(sig).decode("ascii"),
            }
        events.append(ToolUseBlock(
            tool_use_id=call_id,
            name=fc.name or "",
            input=fc.args if isinstance(fc.args, dict) else {},
            provider_metadata=metadata,
        ))
        return events

    # Regular text content
    if part.text:
        events.append(TextDelta(text=part.text))

    return events


# ---------------------------------------------------------------------------
# Usage metadata extraction
# ---------------------------------------------------------------------------

def _extract_usage(
    chunk: genai_types.GenerateContentResponse,
    gate: UsageGate,
) -> list[StreamEvent]:
    """Pull token accounting from a streaming chunk's usage_metadata.

    The ``gate`` argument enforces single-shot emission: Gemini may deliver
    ``usage_metadata`` on multiple chunks within a single turn (typically as
    a rolling cumulative total).  Without the gate, each chunk would produce
    an independent ``InputTokensUsed`` / ``OutputTokensUsed`` event and the
    turn-handler's ``+=`` accumulator would multiply the real count by the
    number of carrier chunks.  The gate allows the first non-zero observation
    of each counter to pass through and silently drops all subsequent ones.
    """
    events: list[StreamEvent] = []
    meta = chunk.usage_metadata
    if meta is None:
        return events

    # Prompt-cache receipt (C3), one-shot gated for the same rolling-total
    # reason as the counters below. Gemini's implicit caching is on by default
    # for 2.5+, so this fires with no request-shape change; a model reporting no
    # cached-content count yields no event rather than a fabricated zero.
    if not gate.cache_emitted:
        cache_event = read_google_cache_usage(meta)
        if cache_event is not None:
            events.append(cache_event)
            gate.cache_emitted = True

    if (
        not gate.prompt_emitted
        and meta.prompt_token_count is not None
        and meta.prompt_token_count > 0
    ):
        events.append(InputTokensUsed(tokens=meta.prompt_token_count))
        gate.prompt_emitted = True

    if (
        not gate.completion_emitted
        and meta.candidates_token_count is not None
        and meta.candidates_token_count > 0
    ):
        events.append(OutputTokensUsed(tokens=meta.candidates_token_count))
        gate.completion_emitted = True

    return events
