"""
Rebuild Engine -- Vertex AI / Agent Platform Stream Normalizer
==============================================================
Pure-HTTP async streaming normalizer for the Vertex AI streamed
generateContent endpoint at aiplatform.googleapis.com.  Mirrors
google_stream.py's event-emission contract but talks raw JSON-over-SSE
instead of the google-genai SDK because the LA-verified auth path uses
x-goog-api-key (no ADC / service account); the SDK's Vertex mode does
not currently support this auth shape.

Single public entry point ``stream_vertex`` conforms to the ``StreamFn``
protocol consumed by ``api_client._retry_on_transient``.

Endpoint: built by vertex_url (the one Vertex URL builder) + ``?alt=sse``;
a model with a manifest location goes to its project's location (argonglobal).

HOTFIX 2026-05-22 -- Vertex parity hotfix:
Sprint 12.8a shipped Vertex with INBOUND parsing only (TextDelta /
ThinkingDelta / ToolUseBlock-thoughtSignature). Every OUTBOUND
capability was unwired -- no outbound tools array, no tool_use/tool_result
translation in conversation history, no thoughtSignature round-trip on
outbound assistant turns, no thinking_config in request, no effort
resolution, no tool_config. The Sprint 12.8a empirical proof set (7
fixture-replay tripwires) covered all inbound channels but the §14
multi-provider audit dimension missed outbound parity. This hotfix
closes 7 P0/P1 parity gaps against google_stream.py + adds matching
function_calling_config to google_stream.py per the relay's intent.
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from server.engine_rebuild.reasoning_notice import WIRE_VERTEX, tap_wire
from server.engine_rebuild.timeout_config import resolve_timeout

from server.engine_rebuild.effort_system import (
    EffortLevel,
    declared_thinking_level,
    resolve_effort_for_provider,
)
from server.engine_rebuild.env_resolution import should_disable_thinking
from server.engine_rebuild.gemini_thinking_level import (
    BUDGET_CONTROL,
    LEVEL_CEILING as _LEVEL_CEILING,
    LEVEL_CONTROL,
    budget_level,
    budget_to_thinking_level as _budget_to_thinking_level,  # noqa: F401
    default_thinking_level,
    level_word,
    thinking_control,
)
from server.engine_rebuild.model_router import request_output_cap
from server.engine_rebuild.profile_reasoning import budget_below_cap
from server.engine_rebuild.google_stream import _gemini_safe_schema
from server.engine_rebuild.key_pool_errors import http_error_fields
from server.engine_rebuild.provider_field_retry import run_vertex
from server.engine_rebuild.stream_events import (
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.turn_handler import TurnContext
# The cache reader stays importable here: the sec-14 P-4 check
# (tests/sprint_cache/test_c3_provider_cache_mappings.py) looks on the bridge.
from server.engine_rebuild.cache_usage_mapping import read_vertex_cache_usage  # noqa: F401
from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.vertex_usage import extract_usage as _extract_usage, note_request
from server.engine_rebuild.refusal import refusal_from_gemini
from server.engine_rebuild import vertex_priority, vertex_url
from server.engine_rebuild.gemini_client_errors import frame_error_status, vertex_call_error
from server.engine_rebuild.sampling import apply_sampling

_log = logging.getLogger(__name__)
# Which statuses are retried: gemini_client_errors.google_http_error (5xx only).


# Gemini thinking: server/engine_rebuild/gemini_thinking_level.py (whether a
# request carries a level or a budget is read from the resolved capability
# axes, never from the model id -- argonrow; the thresholds; the level sent
# before any asked level).


# ---------------------------------------------------------------------------
# URL + body assembly
# ---------------------------------------------------------------------------

def _build_endpoint(model_id: str, project: str = "", location: str | None = None) -> str:
    """The stream URL from the one builder (vertex_url): a model with no
    location keeps today's URL byte for byte; a located one needs a project
    (raises ``VertexRouteError`` without one, before any call)."""
    return vertex_url.method_url(model_id, "streamGenerateContent",
                                 project=project, location=location)


def _build_tool_use_name_index(
    messages: tuple[dict[str, Any], ...],
) -> dict[str, str]:
    """Build a ``tool_use_id -> name`` index from the entire ledger.

    Vertex's ``functionResponse`` Part requires the originating function
    name. Mirrors google_stream.py:78-106 logic verbatim in semantics
    but stays inline here so the REST translator has no SDK coupling.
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


def _assistant_parts_from_blocks_rest(
    blocks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Project a typed-block assistant turn into Vertex REST Parts.

    HOTFIX 2026-05-22: ``text`` blocks become ``{"text": ...}``. ``tool_use``
    blocks become ``{"functionCall": {"id": ..., "name": ..., "args": ...}}``
    with provider_metadata.gemini_thought_signature round-tripped as the
    sibling ``thoughtSignature`` field (base64-encoded continuation token).
    Mirrors google_stream._assistant_parts_from_blocks but emits raw REST
    dicts instead of genai_types.Part objects.
    """
    parts: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                parts.append({"text": text_value})
        elif btype == "tool_use":
            # HOTFIX-beta2 2026-05-22: Vertex REST API rejects an `id` field
            # inside functionCall with HTTP 400 ("Unknown name 'id' at
            # 'contents[N].parts[M].function_call'"). The Gemini REST schema
            # for FunctionCall accepts {name, args} only; the SDK path
            # (google_stream.py) accepts an id kwarg on genai_types.FunctionCall
            # but the SDK silently drops it before wire serialization. The
            # HyperRelay-internal call_id is preserved as the synthesized
            # `vertex_<uuid>` value at receive time (vertex_stream._normalize_part
            # line ~158) for TRC-card tracking and revert affordances; Gemini
            # itself matches functionResponse -> functionCall by `name`, not by
            # `id`, so dropping the outbound id loses no correctness.
            name = block.get("name", "") or ""
            raw_input = block.get("input", {})
            args = raw_input if isinstance(raw_input, dict) else {}
            part: dict[str, Any] = {
                "functionCall": {
                    "name": name,
                    "args": args,
                },
            }
            meta = block.get("provider_metadata") or {}
            sig_b64 = meta.get("gemini_thought_signature") if isinstance(meta, dict) else None
            if isinstance(sig_b64, str) and sig_b64:
                # Vertex REST accepts the base64 string directly as
                # thoughtSignature (verified per the captured fixture).
                # No re-encoding needed.
                part["thoughtSignature"] = sig_b64
            parts.append(part)
    return parts


def _user_parts_from_blocks_rest(
    blocks: list[dict[str, Any]],
    name_index: dict[str, str],
) -> list[dict[str, Any]]:
    """Project a typed-block user turn into Vertex REST Parts.

    HOTFIX 2026-05-22: ``tool_result`` blocks become ``{"functionResponse":
    {"name": ..., "response": ...}}`` with the originating function name
    resolved from the name_index. Plain ``text`` blocks pass through. A
    tool_result whose tool_use_id never appeared on a prior assistant turn
    is dropped (Vertex rejects orphan function responses; fabricating a
    placeholder name would hide upstream history-assembly bugs).
    """
    parts: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "tool_result":
            call_id = block.get("tool_use_id", "")
            name = name_index.get(call_id)
            if not name:
                _log.warning(
                    "Vertex translator dropping tool_result with no "
                    "matching tool_use (id=%r)", call_id,
                )
                continue
            payload = block.get("content", "")
            parts.append({
                "functionResponse": {
                    "name": name,
                    "response": {
                        "content": payload,
                        "is_error": bool(block.get("is_error", False)),
                    },
                },
            })
        elif btype == "image":
            source = block.get("source", {})
            b64_data = source.get("data", "")
            mime = source.get("media_type", "image/png")
            _log.debug("Vertex image block: mime=%s, b64_len=%d", mime, len(b64_data))
            parts.append({
                "inlineData": {
                    "mimeType": mime,
                    "data": b64_data,
                },
            })
        elif btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                parts.append({"text": text_value})
    return parts


def _translate_messages(
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Convert HyperRelay's ledger format to Vertex contents[] schema.

    Each message becomes a ``{role, parts: [...]}`` entry where ``role``
    is ``"user"`` or ``"model"`` per Vertex convention.

    HOTFIX 2026-05-22: full ledger support added. Text content (string
    OR typed text-block) becomes ``{text: ...}``. Typed ``tool_use``
    blocks become ``{functionCall: {...}}`` with thoughtSignature
    round-trip. Typed ``tool_result`` blocks become ``{functionResponse:
    {...}}``. Prior to this hotfix the translator dropped tool_use /
    tool_result silently, breaking multi-turn tool work entirely.
    """
    name_index = _build_tool_use_name_index(messages)
    contents: list[dict[str, Any]] = []
    for msg in messages:
        role_in = msg.get("role")
        gemini_role = "user" if role_in == "user" else "model"
        raw_content = msg.get("content", "")
        if isinstance(raw_content, str):
            if raw_content:
                contents.append({
                    "role": gemini_role,
                    "parts": [{"text": raw_content}],
                })
            continue
        if isinstance(raw_content, list):
            if role_in == "assistant":
                parts = _assistant_parts_from_blocks_rest(raw_content)
            else:
                parts = _user_parts_from_blocks_rest(raw_content, name_index)
            if parts:
                contents.append({"role": gemini_role, "parts": parts})
    return contents


# ---------------------------------------------------------------------------
# Tool schema translation -- REST shape
# ---------------------------------------------------------------------------

def _translate_tools_rest(
    enabled_tools: "tuple[dict[str, Any], ...]",
) -> "list[dict[str, Any]] | None":
    """Convert engine tool schemas to Vertex REST function declarations.

    HOTFIX 2026-05-22: Vertex/AI-Studio REST shape is
    ``[{"functionDeclarations": [{name, description, parameters}, ...]}]``.
    Reuses ``_gemini_safe_schema`` (imported from google_stream) for the
    JSON-Schema pruning that strips Gemini-unsupported keywords -- the
    pruner returns pure dicts so it works identically for SDK and REST
    consumers. Returns None when no tools are provided so the request
    body can omit the key entirely.
    """
    if not enabled_tools:
        return None
    declarations: list[dict[str, Any]] = []
    for tool_spec in enabled_tools:
        name = tool_spec.get("name", "")
        description = tool_spec.get("description", "")
        raw_params = tool_spec.get("input_schema") or tool_spec.get("parameters")
        params = _gemini_safe_schema(raw_params)
        decl: dict[str, Any] = {
            "name": name,
            "description": description,
        }
        if params is not None:
            decl["parameters"] = params
        declarations.append(decl)
    if not declarations:
        return None
    return [{"functionDeclarations": declarations}]


# ---------------------------------------------------------------------------
# Thinking config builder -- REST shape
# ---------------------------------------------------------------------------

def _build_thinking_config_rest(context: TurnContext) -> "dict[str, Any] | None":
    """Build the REST-shape thinkingConfig dict for the Vertex request body.

    HOTFIX 2026-05-22: mirrors google_stream._build_request_params thinking
    config logic but emits raw dicts instead of genai_types.ThinkingConfig
    objects. Order:

    * HYPERRELAY_DISABLE_THINKING=1: None -- no thinking config, whatever
      level is asked (vertexsafe addendum 3 B1).
    * The knob comes from the resolved axes (``thinking_control``): a
      profile with levels gets a level word, never a budget; one with budget
      control and no levels gets a budget; one with neither gets
      ``includeThoughts`` alone. Never the model id (argonrow).
    * The spec: ENABLED on a level model sends MEDIUM when no level is asked
      and the profile lists ``medium`` (``default_thinking_level``; an
      operator budget still maps through the thresholds); a budget model
      sends the spec's budget; ADAPTIVE falls back to ENABLED; DISABLED is None.
    * An asked level the resolved profile declares goes out as that word
      (``declared_thinking_level``); any other asked level takes
      ``resolve_effort_for_provider``'s Vertex budget (as the nearest
      declared level on a level model).
      No level asked (None, blank, or text that is no level) keeps the spec.
    """
    if should_disable_thinking():
        return None
    mc = context.model_config
    control = thinking_control(mc)
    spec = context.thinking_spec
    asked = _asked_level(context.effort_level)

    thinking_cfg: "dict[str, Any] | None" = None

    if spec.mode == ThinkingMode.ENABLED:
        budget = spec.budget_tokens if spec.budget_tokens is not None else 10_000
        thinking_cfg = _rest_thinking(
            control, default_thinking_level(mc, spec.budget_tokens), budget)
    elif spec.mode == ThinkingMode.ADAPTIVE:
        _log.warning(
            "ThinkingMode.ADAPTIVE reached Vertex normalizer for %s "
            "-- falling back to ENABLED with default budget",
            mc.model_id,
        )
        thinking_cfg = _rest_thinking(
            control, level_word(mc, _LEVEL_CEILING), 10_000)

    # Effort override. A level the resolved capability profile declares goes
    # on the wire as that level (vertexsafe: a budget round trip turned LOW
    # into nothing and every level into MEDIUM); otherwise the resolver's
    # provider-native budget tier. No level asked (None or "") keeps the above.
    declared = (
        declared_thinking_level(asked, mc) if asked is not None else None
    )
    if declared is not None:
        thinking_cfg = {
            "includeThoughts": True,
            "thinkingLevel": declared.upper(),
        }
    elif asked is not None:
        effort_params = resolve_effort_for_provider(asked, mc)
        override_cfg = effort_params.get("thinking_config")
        if isinstance(override_cfg, dict):
            override_budget = override_cfg.get("thinking_budget")
            if isinstance(override_budget, int):
                thinking_cfg = _rest_thinking(
                    control, budget_level(mc, override_budget), override_budget)

    return thinking_cfg


def _rest_thinking(control: "str | None", level: str, budget: int) -> dict[str, Any]:
    """The REST thinkingConfig for *control*: the level word, the budget, or
    neither (``includeThoughts`` alone -- no knob is known for the model)."""
    if control == LEVEL_CONTROL:
        return {"includeThoughts": True, "thinkingLevel": level}
    if control == BUDGET_CONTROL:
        return {"includeThoughts": True, "thinkingBudget": budget}
    return {"includeThoughts": True}


def _asked_level(value: Any) -> "EffortLevel | None":
    """The level asked on the turn, or None for none: an EffortLevel as is;
    text (the context is typed, but a caller may pass the raw word) read as
    that level; blank or unknown text is no level, never a crash."""
    if isinstance(value, EffortLevel):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return EffortLevel(value.strip().lower())
        except ValueError:
            return None
    return None


def _build_request_body(context: TurnContext) -> dict[str, Any]:
    """Compose the JSON body for :streamGenerateContent.

    The endpoint URL embeds the model id; the body itself carries no
    ``model`` field.

    HOTFIX 2026-05-22: adds the previously-missing outbound capabilities:
    (a) ``tools`` array with functionDeclarations (was unwired -- Gemini
        had no idea which tools existed); (b) ``toolConfig.functionCallingConfig``
        set to AUTO mode (matches Gemini's default but explicit declaration
        improves reliability per Vertex docs); (c) ``generationConfig.thinkingConfig``
        with level-vs-budget branching (read from the resolved axes since
        argonrow) + effort_level override application, budget below the cap.
    The conversation history translator (``_translate_messages``) handles
    tool_use / tool_result blocks + thoughtSignature round-trip per the
    sibling hotfix in that function.
    """
    generation_config: dict[str, Any] = {}
    cap = request_output_cap(context.model_config)  # unknown limit: omitted
    if cap is not None:
        generation_config["maxOutputTokens"] = cap
    thinking_cfg = budget_below_cap(_build_thinking_config_rest(context), cap, context.model_config)
    if thinking_cfg is not None:
        generation_config["thinkingConfig"] = thinking_cfg

    body: dict[str, Any] = {
        "contents": _translate_messages(context.messages),
        "generationConfig": generation_config,
    }

    system_text = "\n\n".join(b for b in context.system_blocks if b)
    if system_text:
        body["systemInstruction"] = {"parts": [{"text": system_text}]}

    tools_payload = _translate_tools_rest(context.enabled_tools)
    if tools_payload is not None:
        body["tools"] = tools_payload
        # Explicit AUTO mode declaration. Mirrors the AUTO default Gemini
        # would apply implicitly, but per Vertex REST docs an explicit
        # functionCallingConfig improves tool-use reliability vs leaving
        # the field omitted (the model treats absent config as "no tool
        # preference signaled" rather than "use tools when appropriate").
        body["toolConfig"] = {
            "functionCallingConfig": {
                "mode": "AUTO",
            },
        }

    return body


def serialize_request_body(context: TurnContext) -> bytes:
    """Serialize the Vertex REST body to the exact bytes that go on the wire.

    Exists as a named seam for one reason: byte-stability is a property of the
    SERIALIZED form, and a dict compares equal under any key order -- so a test
    that only inspects ``_build_request_body``'s return value cannot see the
    drift this function exists to prevent.  ``stream_vertex`` calls this rather
    than dumping inline, so the tested serializer and the shipped serializer are
    the same code.

    One field set is added first: the person's temperature / top-p go into
    ``generationConfig`` (``apply_sampling``, aimakeup-d) before the bytes.
    ``sort_keys=True`` (C1-R clause C5, 07-07 spec Sec 3 C5, Sec 2.4 site 4)
    then normalizes KEY ORDER ONLY: nothing else is added, removed, retyped,
    or reordered within any array (``contents``, ``parts`` and
    ``functionDeclarations`` keep their semantic sequence) -- only reproducible.
    """
    return json.dumps(  # aimakeup-d: the person's temperature / top-p, before the bytes
        apply_sampling(context, WIRE_VERTEX, _build_request_body(context)), sort_keys=True
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Per-part normalization (text-only for Task 1; thinking + tool added later)
# ---------------------------------------------------------------------------

async def _normalize_part(
    part: dict[str, Any],
) -> AsyncGenerator[StreamEvent, None]:
    """Normalize a single Vertex JSON part to StreamEvents.

    Vertex SSE part shapes (verified via captured fixtures under
    verification/fixtures/vertex_streaming/):
        {"text": "...", "thought": True}   -> ThinkingDelta
        {"text": "..."}                    -> TextDelta
        {"functionCall": {...}}            -> ToolUseBlock  (Task 3)

    The thought flag is the native reasoning channel for Gemini 2.5+ and
    3.x models exposed by Vertex AI; mapped directly per CLAUDE.md sec14
    no-injection rule. No tag parsing, no text-shape heuristics.
    """
    if part.get("thought") is True and "text" in part:
        thinking = part.get("text") or ""
        if thinking:
            yield ThinkingDelta(thinking=thinking)
        return

    if "text" in part:
        text = part.get("text") or ""
        if text:
            yield TextDelta(text=text)
        return

    function_call = part.get("functionCall")
    if isinstance(function_call, dict):
        name = function_call.get("name") or ""
        raw_args = function_call.get("args")
        args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}

        # Vertex does not emit a per-call id on functionCall parts (verified
        # via the captured fixture). Synthesize a stable UUID-based id so
        # the downstream tool_result block has a unique correlation key
        # within the turn. Namespace prefix distinguishes the source.
        call_id = function_call.get("id") or f"vertex_{uuid.uuid4().hex[:16]}"

        # thoughtSignature is a base64-encoded continuation token that lives
        # SIBLING to functionCall on the same part (verified via
        # verification/fixtures/vertex_streaming/text_with_tool_call.sse).
        # Round-tripped via provider_metadata so the next turn's tool_use
        # block carries it back to Vertex per the ToolUseBlock docstring
        # contract. Namespaced key "gemini_thought_signature" keeps the
        # provider_metadata dict cross-provider safe.
        thought_signature = part.get("thoughtSignature")
        metadata: dict[str, Any] | None = None
        if isinstance(thought_signature, str) and thought_signature:
            metadata = {"gemini_thought_signature": thought_signature}

        yield ToolUseBlock(
            tool_use_id=call_id,
            name=name,
            input=args,
            provider_metadata=metadata,
        )


# ---------------------------------------------------------------------------
# Public streaming entry point
# ---------------------------------------------------------------------------

def _refusal_from_payload(parsed: dict[str, Any]):
    """Vertex refusal signals on one SSE payload (opus55bridge-d), or None:
    ``promptFeedback.blockReason`` or a policy ``finishReason``."""
    feedback = parsed.get("promptFeedback") or {}
    refusal = refusal_from_gemini(
        "vertex", block_reason=feedback.get("blockReason"),
    )
    if refusal is not None:
        return refusal
    for candidate in parsed.get("candidates") or []:
        if isinstance(candidate, dict):
            refusal = refusal_from_gemini(
                "vertex", finish_reason=candidate.get("finishReason"),
            )
            if refusal is not None:
                return refusal
    return None


def stream_vertex(context: TurnContext) -> AsyncGenerator[StreamEvent, None]:
    """One Vertex turn, sent once more without a setting an assumed axis
    added when Google refuses it (provider_field_retry, newmodels N3)."""
    return run_vertex(context, _stream_vertex_once, _build_request_body)


async def _stream_vertex_once(
    context: TurnContext,
) -> AsyncGenerator[StreamEvent, None]:
    """Open a Vertex streaming session and yield normalized events.

    Every failure RAISES a ``TurnError``, as every other bridge does, so
    ``api_client._retry_on_transient`` retries a 500/502/503 or a dropped
    connection; a 429 and every other 4xx are not retried (argonglobal A1,
    A3). The person sees plain words and Google's reason codes, never the
    raw body (``gemini_client_errors.google_http_error``). An ``error`` frame
    on an HTTP 200, or a payload that is not a JSON object, is an error too
    (A2). A located model with no project is refused before any call.
    """
    if not context.api_key:
        raise TurnError(
            code="missing_api_key",
            message=(
                "Vertex credential missing from TurnContext; the route "
                "layer must thread api_key through AgentLoopConfig for "
                "every Vertex streaming call."
            ),
            retriable=False,
        )
    config = context.model_config
    try:
        endpoint = _build_endpoint(config.model_id, context.vertex_project,
                                   config.vertex_location)
    except vertex_url.VertexRouteError as exc:
        raise TurnError(code=exc.code, message=exc.message, retriable=False) from None

    def _failure(status: int, body, headers=None) -> TurnError:
        verdict = vertex_call_error(status, body, endpoint=endpoint, model_id=config.model_id,
                                    project_set=bool(context.vertex_project))
        raw = body if isinstance(body, str) else json.dumps(body)
        return TurnError(code=verdict.code, message=verdict.message,  # keypool-a1: + status, wait
                         retriable=verdict.retriable, **http_error_fields(status, raw, headers))

    headers = {
        "x-goog-api-key": context.api_key,
        "content-type": "application/json",
        "accept": "text/event-stream",
    }
    headers.update(vertex_priority.request_headers(context))  # vertexpriority P2: the Priority lane
    body_bytes = serialize_request_body(context)
    tap_wire(context, WIRE_VERTEX, body_bytes)  # the reasoning notice reads what is sent
    note_request(context, body_bytes)  # geminicache: digests for the loop's cache line

    usage_gate = UsageGate()

    try:
        async with httpx.AsyncClient() as client:
            async with client.stream(
                "POST",
                endpoint,
                params={"alt": "sse"},
                headers=headers,
                content=body_bytes,
                timeout=resolve_timeout("vertex_stream"),
            ) as response:
                if response.status_code != 200:
                    err_bytes = await response.aread()
                    raise _failure(response.status_code,
                                   err_bytes.decode("utf-8", errors="replace"),
                                   getattr(response, "headers", None))

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(payload)
                    except json.JSONDecodeError as exc:
                        _log.warning(
                            "Vertex SSE JSON decode failed: %s", exc,
                        )
                        continue
                    # A2: Google can end a 200 stream with an error object.
                    frame_status = frame_error_status(parsed)
                    if frame_status is not None:
                        raise _failure(frame_status, parsed)
                    if not isinstance(parsed, dict):
                        raise TurnError(
                            code="vertex_bad_frame",
                            message="Google Cloud sent a reply HyperRelay could not read.",
                            retriable=False,
                        )

                    for candidate in parsed.get("candidates") or []:
                        if not isinstance(candidate, dict):
                            continue
                        content = candidate.get("content") or {}
                        for part in content.get("parts") or []:
                            async for event in _normalize_part(part):
                                yield event

                    # opus55bridge-d; after the payload's own parts, which
                    # were written before the stop (refusalnotice F4)
                    refusal = _refusal_from_payload(parsed)
                    if refusal is not None:
                        yield refusal

                    async for event in _extract_usage(parsed, usage_gate, context):
                        yield event

    except httpx.HTTPError as exc:
        raise TurnError(
            code="vertex_http_error",
            message=f"Could not reach Google Cloud ({type(exc).__name__}). Trying again may work.",
            retriable=True,
        ) from None
