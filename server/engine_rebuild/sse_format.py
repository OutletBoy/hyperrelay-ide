"""
Rebuild Engine -- SSE Wire Format
==================================
Translates typed ``StreamEvent`` instances into Server-Sent Events (SSE)
strings ready for HTTP chunked-transfer responses.

Pure formatter -- no state, no I/O, no buffering.  Each call produces
a self-contained SSE frame (``event:`` + ``data:`` + blank-line terminator).

All event-name strings are sourced from ``WireEventCatalog`` in
``sse_event_catalog.py``, the single source of truth for the 22-event
wire surface.  Emitting an unregistered event type raises
``UnregisteredWireEvent`` at runtime; silent phantom frames are impossible.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

from server.engine_rebuild.sse_event_catalog import WireEventCatalog, UnregisteredWireEvent
from server.engine_rebuild.stream_events import (
    AdvisorBlock,
    ApprovalKeepAliveEvent,
    ApprovalRequestEvent,
    AttemptDropped,
    Citations,
    CompactionEvent,
    ContextAnalysisEvent,
    ContextSuggestionsEvent,
    ContextStatsEvent,
    HandoffEvent,
    InputTokensUsed,
    KeyRotated,
    KeyWaiting,
    MicrocompactionEvent,
    ModelNotice,
    PoolPaused,
    ModelRefusal,
    OutputTokensUsed,
    ProgressDelta,
    ProviderWaiting,
    SafetyNoticeEvent,
    MentionNotesEvent,
    StreamContinued,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnError,
    UserQuestionEvent,
    WebSearchEnd,
    WebSearchStart,
)
from server.engine_rebuild.stream_events_notices import ReplyModel  # modelname-b
from server.engine_rebuild.tool_progress import ToolOutputDelta, ToolRunning  # liveout-b1


# ---------------------------------------------------------------------------
# Backward-compatibility alias
# ---------------------------------------------------------------------------
# _SSE_NAMES is preserved for existing code that imports it directly
# (e.g. tests/test_rebuild_stream_client_event_coverage.py).
# It is now derived from the catalog rather than maintained independently,
# so the registry remains the single source of truth.

_SSE_NAMES: dict[type, str] = {
    event_type: WireEventCatalog.wire_name_for(event_type)
    for event_type in WireEventCatalog._build_typed_map()
}


# ---------------------------------------------------------------------------
# Payload serialization per event type
# ---------------------------------------------------------------------------

def _serialize_payload(event: StreamEvent) -> dict[str, Any]:
    """Build the JSON-serializable data dict for *event*."""

    if isinstance(event, TextDelta):
        return {"text": event.text}

    if isinstance(event, ThinkingDelta):
        return {"thinking": event.thinking}

    if isinstance(event, ProgressDelta):
        return {"text": event.text}

    if isinstance(event, ModelRefusal):
        # opus55bridge-d + refusalnotice RN-1: every field ships, by
        # construction; the catalog schema is pinned against these keys.
        return dataclasses.asdict(event)

    if isinstance(event, ModelNotice):
        return {"text": event.text}

    if isinstance(event, (KeyRotated, KeyWaiting, PoolPaused)):
        # keypool-a2: every field ships (names, never a key); the catalog
        # schema names the same fields.
        return dataclasses.asdict(event)

    if isinstance(event, (AttemptDropped, StreamContinued, ReplyModel, ProviderWaiting,
                          ToolOutputDelta, ToolRunning)):
        # keypool-c1a / c1b: any provider's retry, another key carrying on;
        # modelname-b: the answering model; slowwait: a provider not started
        # yet; liveout-b1: a running call's output and its still-running tick.
        # Every field ships.
        return dataclasses.asdict(event)

    if isinstance(event, ToolUseBlock):
        return {
            "tool_use_id": event.tool_use_id,
            "name": event.name,
            "input": event.input,
        }

    if isinstance(event, ToolResultBlock):
        return {
            "tool_use_id": event.tool_use_id,
            "content": event.content,
            "is_error": event.is_error,
        }

    if isinstance(event, AdvisorBlock):
        return {
            "tool_use_id": event.tool_use_id,
            "raw_input": event.raw_input,
            "extracted_text": event.extracted_text,
        }

    if isinstance(event, InputTokensUsed):
        return {"tokens": event.tokens}

    if isinstance(event, OutputTokensUsed):
        return {"tokens": event.tokens}

    if isinstance(event, HandoffEvent):
        return {
            "source_slug": event.source_slug,
            "target_slug": event.target_slug,
            "target_agent_id": event.target_agent_id,
            "chain": list(event.chain),
            "reason": event.reason,
            "blocked": event.blocked,
            "block_reason": event.block_reason,
        }

    if isinstance(event, UserQuestionEvent):
        return {
            "session_id": event.session_id,
            "questions": list(event.questions),
        }

    if isinstance(event, ApprovalRequestEvent):
        # Payload-pin (A2 invariant 2): `input` is the REAL tu.input shown on
        # the card and replayed verbatim on the Accept re-dispatch.
        # decision_* fields (Confinement T0, spec §6.3): the resolved effect
        # -- reason / resolved path / never_auto -- for the effect-not-command
        # card. a3_recommendation_* (A3-R5, ADR-063): the reviewer's PRIVATE
        # advisory on a band card (user-render-only). Dropped-layer note: this
        # hand-picked dict is the wire serializer; a field added to the event
        # dataclass or catalog schema but not here reaches the frontend as
        # undefined -- test_wire_serializer_carries_every_event_field locks that.
        return {
            "session_id": event.session_id,
            "tool_use_id": event.tool_use_id,
            "tool_name": event.tool_name,
            "input": event.input,
            "decision_reason": event.decision_reason,
            "decision_resolved_path": event.decision_resolved_path,
            "decision_never_auto": event.decision_never_auto,
            "decision_card_kind": event.decision_card_kind,
            "a3_recommendation": event.a3_recommendation,
            "a3_recommendation_reason": event.a3_recommendation_reason,
            "a3_recommendation_reviewer": event.a3_recommendation_reviewer,
            "a3_reviewer_unavailable": event.a3_reviewer_unavailable,
            "auto_paused": event.auto_paused,
            "context": event.context,   # aimakeup C3: the card's own view, or null
        }

    if isinstance(event, SafetyNoticeEvent):
        # e2-s2a. Every field ships, and the two that look redundant are not:
        # `toggleable` and `settings_anchor` are the two-case honesty contract,
        # and the component keys on the flag rather than on the anchor being
        # truthy so an empty anchor on a toggleable feature paints nothing rather
        # than silently degrading to the floor case.
        #
        # This branch is now covered generically:
        # tests/sprint_epic_e2/test_e2_s2a_notice_sse_pipeline.py derives the
        # event roster from the catalog AT TEST TIME and asserts every registered
        # type's wire dict matches its own field set. Before that test the only
        # field-level coverage constructed a single ApprovalRequestEvent, so a
        # field added to any OTHER event and forgotten here reached the frontend
        # as undefined with nothing to catch it.
        return {
            "session_id": event.session_id,
            "feature_id": event.feature_id,
            "feature_name": event.feature_name,
            "toggleable": event.toggleable,
            "settings_anchor": event.settings_anchor,
            "floor_text": event.floor_text,
            "summary": event.summary,
            "ts": event.ts,
        }

    if isinstance(event, MentionNotesEvent):
        # mentionexpand: the sentences the model also got, for the person.
        return {"notes": list(event.notes)}

    if isinstance(event, ApprovalKeepAliveEvent):
        # Heartbeat: the frontend ignores it. Its only job is to force a write
        # on the synchronous pump so a dropped client is detected.
        return {"session_id": event.session_id}

    if isinstance(event, TurnComplete):
        r = event.result
        return {
            "stop_reason": r.stop_reason,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "tool_call_count": len(r.tool_calls),
        }

    if isinstance(event, TurnError):
        return {
            "code": event.code,
            "message": event.message,
            "retriable": event.retriable,
        }

    if isinstance(event, CompactionEvent):
        # P9 PII discipline: numeric and enumerated fields only.
        # summary_text is deliberately excluded -- model-generated content
        # may contain user fragments and must not appear in telemetry frames.
        return {
            "tokens_saved": event.tokens_saved,
            "success": event.success,
            "model_used": event.model_used,
            "session_id_hash": event.session_id_hash,
        }

    if isinstance(event, MicrocompactionEvent):
        # P9 PII discipline: numeric and enumerated fields only.
        # The summary line replacing the collapsed batch is deliberately excluded
        # from this frame -- model-generated content may contain user fragments.
        # Fires AFTER tool_result_storage offload, BEFORE compact() gate (P3 ordering).
        return {
            "tokens_saved": event.tokens_saved,
            "success": event.success,
            "model_used": event.model_used,
            "session_id_hash": event.session_id_hash,
        }

    if isinstance(event, ContextStatsEvent):
        # (j) 11-field payload contract per Phase E REWRITE §11.
        # Numeric + strategy-enum + session-id-hash fields only.
        # No free-text content may appear in any field (Tier-2 by construction).
        # strategy is a ContextPressureStrategy string value (e.g. "normal") --
        # not free text, not model-generated.  session_id_hash is a SHA-256 hex
        # digest -- not the raw session identifier.  system_tokens / history_tokens
        # / manifest_tokens are 0 in E2/E3; Phase F integration populates them.
        return {
            "input_tokens": event.input_tokens,
            "output_tokens": event.output_tokens,
            "thinking_tokens": event.thinking_tokens,
            "tool_result_tokens": event.tool_result_tokens,
            "system_tokens": event.system_tokens,
            "history_tokens": event.history_tokens,
            "manifest_tokens": event.manifest_tokens,
            "soft_limit": event.soft_limit,
            "hard_limit": event.hard_limit,
            "strategy": event.strategy,
            "session_id_hash": event.session_id_hash,
            # chatsize-c: the chat's true size (numbers + one basis enum), or null.
            "fill": None if event.fill is None else {
                "tokens": event.fill.tokens,
                "window": event.fill.window,
                "window_known": event.fill.window_known,
                "basis": event.fill.basis,
                "age_sec": event.fill.age_sec,
            },
        }

    if isinstance(event, ContextAnalysisEvent):
        # P9 PII discipline: numeric and enumerated fields only.
        # usage_pct is a float fraction (0.0-1.0); strategy is the
        # ContextStrategy enum .value string (e.g. "none", "compact").
        # largest_components is deliberately excluded -- the component
        # breakdown stays in-process for agent_loop consumption only.
        # session_id_hash is a SHA-256 hex digest of the raw session_id.
        return {
            "usage_pct": event.usage_pct,
            "strategy": event.strategy,
            "total_tokens": event.total_tokens,
            "context_window": event.context_window,
            "session_id_hash": event.session_id_hash,
        }

    if isinstance(event, ContextSuggestionsEvent):
        # Tier-3 hard contract (LA P4 ratified 2026-04-28): every suggestion
        # field is numeric or enumerated only.  No free-form prose on the wire.
        # The frontend selects advisory-card templates using `kind` as an i18n
        # lookup key; `numeric_context` supplies integer display parameters.
        # session_id_hash is a SHA-256 hex digest of the raw session_id (P8).
        return {
            "suggestions": [
                {
                    "severity":        s.severity,
                    "kind":            s.kind,
                    "savings_tokens":  s.savings_tokens,
                    "numeric_context": dict(s.numeric_context),
                }
                for s in event.suggestions
            ],
            "session_id_hash": event.session_id_hash,
        }

    if isinstance(event, WebSearchStart):
        return {"query": event.query}

    if isinstance(event, WebSearchEnd):
        return {"query": event.query}

    if isinstance(event, Citations):
        # EXACT shape the card reads: web-search.js reads event.sources with
        # each s.url / s.title / s.index. A near-miss (e.g. nesting under a
        # "citations" key) passes the name-level parity gate but breaks render.
        # The dedup-by-url + 1-based index is done upstream in the Responses
        # parser; this branch is a pure structural projection.
        return {
            "sources": [
                {
                    "url": s.get("url", ""),
                    "title": s.get("title", ""),
                    "index": s.get("index", 0),
                }
                for s in event.sources
            ],
        }

    # Unreachable for registered types -- catalog lookup in format_sse_event()
    # already raised UnregisteredWireEvent for unknown types.  This assertion
    # catches the gap where a new type is registered in the catalog but its
    # _serialize_payload branch is missing, converting a silent wrong-payload
    # defect into a loud failure at the emission point.
    raise AssertionError(
        f"_serialize_payload has no branch for registered type "
        f"{type(event).__name__}; add a branch before landing a catalog entry."
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def format_sse_event(event: StreamEvent) -> str:
    """Convert a ``StreamEvent`` into an SSE-formatted string.

    Returns a complete SSE frame::

        event: text_delta
        data: {"text": "Hello"}

    The trailing blank line is the SSE frame terminator required by the
    specification (two newlines after the last field).

    The event name is sourced from ``WireEventCatalog`` via strict lookup.
    Passing an event whose type is absent from the catalog raises
    ``UnregisteredWireEvent`` rather than producing a phantom ``unknown``
    frame -- unregistered emissions are caught at the emission point
    instead of silently shipping malformed wire data.
    """
    event_name = WireEventCatalog.wire_name_for(type(event))
    data = json.dumps(_serialize_payload(event), separators=(",", ":"))
    return f"event: {event_name}\ndata: {data}\n\n"


def format_sse_stream_end() -> str:
    """Emit the terminal SSE event signaling that the stream is finished.

    Clients use this sentinel to close the event source cleanly rather
    than relying on connection-level EOF detection.  The event name is
    validated against ``WireEventCatalog`` so a catalog misconfiguration
    is caught at emission time.
    """
    event_name = WireEventCatalog.control_wire_name("stream_end")
    return f"event: {event_name}\ndata: {{}}\n\n"


def format_sse_turn_saved(payload: dict) -> str:
    """Emit the persistence-confirmation SSE frame.

    Sent AFTER the chat JSON has been written to disk and BEFORE the
    stream_end sentinel.  The frontend binds to this frame to trigger
    chat-history refresh, guaranteeing the next read sees the durable
    assistant turn rather than racing against in-flight persistence.

    Payload keys:
        turn_id -- integer turn index assigned by the persistence layer
        chat    -- chat filename the turn was appended to
        msg_id  -- unique message id generated for the assistant turn
    """
    event_name = WireEventCatalog.control_wire_name("turn_saved")
    body = json.dumps(payload, separators=(",", ":"))
    return f"event: {event_name}\ndata: {body}\n\n"
