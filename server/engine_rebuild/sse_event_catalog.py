"""
Rebuild Engine -- Wire Event Catalog
=====================================
Single source of truth for all SSE wire-event names and their payload
schemas.  Every event the Rebuild engine places on the HTTP wire MUST
be registered here; emitting an unregistered name raises at runtime
rather than producing an undetectable phantom frame.

The catalog covers 38 events:
  - 35 typed events: driven by StreamEvent subclasses via format_sse_event()
  - 3 terminal/control events: stream_end, turn_saved, error

Both counts above are PINNED (e2-s2a): hand-written prose about a machine-readable registry
rots silently, so tests/sprint_epic_e2/test_e2_s2a_notice_sse_pipeline.py derives them from
the registry itself and asserts the sentence matches.

Epic A / A2a registers two of the typed events -- approval_request and
approval_keepalive -- so the interactive-approval pause renders through
format_sse_event when activated. They are backend-DORMANT under the
engine_dispatcher.js force-stamp until A2b wires the frontend card; their
frontend `case` branches land in A2b (see the A2a dormant-event exclusion in
tests/test_rebuild_stream_client_event_coverage.py).

JSON-schema export (json_schema()) supports cross-language contract
enforcement -- the parity test reads this export and compares it to the
frontend switch clause inventory.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from server.engine_rebuild.sse_event_catalog_notices import notice_entries as _notice_entries
from server.engine_rebuild.sse_event_catalog_live import live_entries as _live_entries
from server.engine_rebuild.context_fill_event import FILL_SCHEMA


# ---------------------------------------------------------------------------
# Exception for unregistered emissions
# ---------------------------------------------------------------------------

class UnregisteredWireEvent(ValueError):
    """Raised when code attempts to emit a wire-event name that is not
    registered in the catalog.

    Indicates either a new event type was added to stream_events.py without
    a corresponding catalog entry, or a call site constructed an event-name
    string that was never declared.

    Attributes:
        event_type_name -- str representation of the offending event type
    """

    def __init__(self, event_type_name: str) -> None:
        self.event_type_name = event_type_name
        super().__init__(
            f"Wire event not registered in WireEventCatalog: '{event_type_name}'. "
            f"Add an entry to the dict returned by WireEventCatalog._build_typed_map() "
            f"(for typed events) or WireEventCatalog._CONTROL_ENTRIES (for control events) "
            f"before emitting this event."
        )


# ---------------------------------------------------------------------------
# Catalog entry shape
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _CatalogEntry:
    """Internal registry record for one wire-event.

    Fields:
        wire_name      -- SSE event-name string placed on the wire
        payload_schema -- JSON-Schema dict describing the data payload shape;
                          uses JSON Schema Draft-07 property convention
        description    -- human-readable purpose note (engineering rationale)
    """
    wire_name: str
    payload_schema: dict[str, Any]
    description: str


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------

class WireEventCatalog:
    """Authoritative inventory of every SSE wire-event the Rebuild engine emits.

    Class-level only -- not intended to be instantiated.  All access goes
    through class methods and class-level dicts.

    Two registries are maintained internally:
    - _TYPED_MAP: maps Python event-class type -> catalog entry.
      Used by format_sse_event() for strict type-driven lookup.
    - _CONTROL_MAP: maps control-event name string -> catalog entry.
      Used by format_sse_stream_end(), format_sse_turn_saved(), and
      write_sse_error() for fixed-name lookup.

    Neither map is exposed directly; callers use the access methods below.
    """

    # -- Typed event entries (keyed by Python class; imported lazily to avoid
    #    circular imports at module-load time -- stream_events imports nothing
    #    from engine_rebuild, so a top-level import is safe here, but the
    #    lazy pattern makes the dependency explicit.)

    @classmethod
    def _build_typed_map(cls) -> dict[type, _CatalogEntry]:
        """Build the type -> entry mapping once on first access."""
        from server.engine_rebuild.refusal_event import MODEL_REFUSAL_SCHEMA
        from server.engine_rebuild.stream_events import (
            AttemptDropped, TextDelta,
            ThinkingDelta,
            ProgressDelta,
            ModelRefusal,
            ToolUseBlock,
            ToolResultBlock,
            AdvisorBlock,
            InputTokensUsed,
            OutputTokensUsed,
            HandoffEvent,
            UserQuestionEvent,
            ApprovalRequestEvent,
            ApprovalKeepAliveEvent,
            MentionNotesEvent,
            CompactionEvent,
            MicrocompactionEvent,
            ContextStatsEvent,
            ContextAnalysisEvent,
            ContextSuggestionsEvent,
            WebSearchStart,
            WebSearchEnd,
            Citations,
            TurnComplete,
            TurnError,
        )
        return {
            TextDelta: _CatalogEntry(
                wire_name="text_delta",
                payload_schema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                description="Incremental visible-text token from the model output stream.",
            ),
            ThinkingDelta: _CatalogEntry(
                wire_name="thinking_delta",
                payload_schema={
                    "type": "object",
                    "properties": {"thinking": {"type": "string"}},
                    "required": ["thinking"],
                },
                description="Incremental reasoning token from the model's native thinking channel.",
            ),
            ProgressDelta: _CatalogEntry(
                wire_name="progress_delta",
                payload_schema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
                description=(
                    "A progress note the model wrote between tool calls for the "
                    "person watching; shown in the chat, never in the thought bubble."
                ),
            ),
            ModelRefusal: _CatalogEntry(
                wire_name="model_refusal",
                payload_schema=MODEL_REFUSAL_SCHEMA,
                description=(
                    "The provider declined the request (any provider's refusal "
                    "or safety stop, normalized): the model it ran on, before "
                    "any output or mid-stream, the unfinished text, and the "
                    "billing line. The page drops the partial reply and shows "
                    "the plain-words card."
                ),
            ),
            ToolUseBlock: _CatalogEntry(
                wire_name="tool_use",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "tool_use_id": {"type": "string"},
                        "name": {"type": "string"},
                        "input": {"type": "object"},
                    },
                    "required": ["tool_use_id", "name", "input"],
                },
                description="Model invoking a tool; carries the call ID, tool name, and input parameters.",
            ),
            ToolResultBlock: _CatalogEntry(
                wire_name="tool_result",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "tool_use_id": {"type": "string"},
                        "content": {"type": "string"},
                        "is_error": {"type": "boolean"},
                    },
                    "required": ["tool_use_id", "content", "is_error"],
                },
                description="Canonical outcome of a tool invocation yielded back into the stream.",
            ),
            AdvisorBlock: _CatalogEntry(
                wire_name="advisor",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "tool_use_id": {"type": "string"},
                        "raw_input": {"type": "object"},
                        "extracted_text": {"type": ["string", "null"]},
                    },
                    "required": ["tool_use_id", "raw_input", "extracted_text"],
                },
                description="Advisor server-tool block pre-parsed from the raw API shape.",
            ),
            InputTokensUsed: _CatalogEntry(
                wire_name="input_tokens",
                payload_schema={
                    "type": "object",
                    "properties": {"tokens": {"type": "integer"}},
                    "required": ["tokens"],
                },
                description="Prompt token count reported by the provider for this request.",
            ),
            OutputTokensUsed: _CatalogEntry(
                wire_name="output_tokens",
                payload_schema={
                    "type": "object",
                    "properties": {"tokens": {"type": "integer"}},
                    "required": ["tokens"],
                },
                description="Completion token count reported by the provider for this request.",
            ),
            HandoffEvent: _CatalogEntry(
                wire_name="handoff",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "source_slug": {"type": "string"},
                        "target_slug": {"type": "string"},
                        "target_agent_id": {"type": "string"},
                        "chain": {"type": "array", "items": {"type": "string"}},
                        "reason": {"type": ["string", "null"]},
                        "blocked": {"type": "boolean"},
                        "block_reason": {"type": ["string", "null"]},
                    },
                    "required": [
                        "source_slug", "target_slug", "target_agent_id",
                        "chain", "reason", "blocked", "block_reason",
                    ],
                },
                description="Active turn transferring control to another agent in the roster.",
            ),
            UserQuestionEvent: _CatalogEntry(
                wire_name="user_question",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "questions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "question": {"type": "string"},
                                    "header": {"type": "string"},
                                    "options": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "label": {"type": "string"},
                                                "description": {"type": "string"},
                                            },
                                            "required": ["label", "description"],
                                        },
                                    },
                                    "multiSelect": {"type": "boolean"},
                                },
                                "required": ["question", "header", "options", "multiSelect"],
                            },
                        },
                    },
                    "required": ["session_id", "questions"],
                },
                description=(
                    "Agent is asking the operator a structured question; "
                    "the turn pauses until the operator submits answers."
                ),
            ),
            ApprovalRequestEvent: _CatalogEntry(
                wire_name="approval_request",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "tool_use_id": {"type": "string"},
                        "tool_name": {"type": "string"},
                        "input": {"type": "object"},
                        "decision_reason": {"type": "string"},
                        "decision_resolved_path": {"type": ["string", "null"]},
                        "decision_never_auto": {"type": "boolean"},
                        "decision_card_kind": {"type": "string"},
                        "a3_recommendation": {"type": "string"},
                        "a3_recommendation_reason": {"type": "string"},
                        "a3_recommendation_reviewer": {"type": "string"},
                        "a3_reviewer_unavailable": {"type": "boolean"},
                        "auto_paused": {"type": "boolean"},
                        "context": {"type": ["object", "null"]},
                    },
                    "required": ["session_id", "tool_use_id", "tool_name", "input"],
                },
                description=(
                    "Interactive tool-approval request (Epic A / A2a). Emitted "
                    "when a tool resolves to the ASK_USER permission tier; the "
                    "turn pauses BEFORE execute until the operator resolves the "
                    "decision via /api/engine-rebuild/approve. `input` is the "
                    "REAL tool input (payload-pin invariant), replayed verbatim "
                    "on the Accept re-dispatch. Backend-DORMANT under the "
                    "force-stamp until A2b wires the approval card. "
                    "`decision_reason` / `decision_resolved_path` / "
                    "`decision_never_auto` (Confinement T0, spec §6.3) carry the "
                    "permission verdict's fields so the card can render the "
                    "resolved effect instead of only the raw params. "
                    "`a3_recommendation` / `a3_recommendation_reason` / "
                    "`a3_recommendation_reviewer` (A3-R5, ADR-063) carry the reviewer's "
                    "PRIVATE advisory on a band card -- USER-render-only, never injected "
                    "into the model's context. `a3_reviewer_unavailable` (A3-R6, ADR-064 dec 4) "
                    "is True when review failed after failover; `auto_paused` (K9) is True on an auto-mode pause card."
                ),
            ),
            ApprovalKeepAliveEvent: _CatalogEntry(
                wire_name="approval_keepalive",
                payload_schema={
                    "type": "object",
                    "properties": {"session_id": {"type": "string"}},
                    "required": ["session_id"],
                },
                description=(
                    "Heartbeat emitted every keepalive interval while an "
                    "approval is pending (Epic A / A2a). The frontend ignores "
                    "it; its sole purpose is to force a wfile.write so the "
                    "synchronous pump detects a dropped client (the only "
                    "disconnect detector for the no-wall-clock-timeout card)."
                ),
            ),
            TurnComplete: _CatalogEntry(
                wire_name="turn_complete",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "stop_reason": {"type": "string"},
                        "input_tokens": {"type": "integer"},
                        "output_tokens": {"type": "integer"},
                        "tool_call_count": {"type": "integer"},
                    },
                    "required": ["stop_reason", "input_tokens", "output_tokens", "tool_call_count"],
                },
                description="Turn finished; carries a summary of the assembled result.",
            ),
            TurnError: _CatalogEntry(
                wire_name="turn_error",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "message": {"type": "string"},
                        "retriable": {"type": "boolean"},
                    },
                    "required": ["code", "message", "retriable"],
                },
                description="Typed turn-level error; may be retriable depending on the error code.",
            ),
            CompactionEvent: _CatalogEntry(
                wire_name="compaction",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "tokens_saved": {"type": "integer"},
                        "success": {"type": "boolean"},
                        "model_used": {"type": "string"},
                        "session_id_hash": {"type": "string"},
                    },
                    "required": ["tokens_saved", "success", "model_used", "session_id_hash"],
                },
                description=(
                    "Between-turns compaction pass completed; carries PII-safe numeric and "
                    "enumerated fields only. The replacement summary is excluded from this "
                    "frame to satisfy P9 telemetry discipline (model-generated text may "
                    "contain user fragments). Emitted at DEBUG log level; WARNING level is "
                    "reserved for provider API failures that exhaust retry budget."
                ),
            ),
            MicrocompactionEvent: _CatalogEntry(
                wire_name="microcompaction",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "tokens_saved": {"type": "integer"},
                        "success": {"type": "boolean"},
                        "model_used": {"type": "string"},
                        "session_id_hash": {"type": "string"},
                    },
                    "required": ["tokens_saved", "success", "model_used", "session_id_hash"],
                },
                description=(
                    "Between-turns redundant-tool-result microcompaction pass completed "
                    "(Sprint 4 Phase C). Fires after tool_result_storage offload and before "
                    "the compact() gate (P3 ordering). Carries only PII-safe fields: "
                    "tokens_saved, success, model_used, session_id_hash. The summary line "
                    "replacing the collapsed batch is excluded per P9 telemetry discipline."
                ),
            ),
            ContextStatsEvent: _CatalogEntry(
                wire_name="context_stats",
                payload_schema={
                    "type": "object",
                    "properties": {
                        **{name: {"type": "integer"} for name in (
                            "input_tokens", "output_tokens", "thinking_tokens",
                            "tool_result_tokens", "system_tokens", "history_tokens",
                            "manifest_tokens", "soft_limit", "hard_limit")},
                        "strategy": {"type": "string"},
                        "session_id_hash": {"type": "string"},
                        "fill": FILL_SCHEMA,  # chatsize-c: true size, or null
                    },
                    "required": [
                        "input_tokens", "output_tokens", "thinking_tokens",
                        "tool_result_tokens", "system_tokens", "history_tokens",
                        "manifest_tokens", "soft_limit", "hard_limit",
                        "strategy", "session_id_hash", "fill",
                    ],
                },
                description=(
                    "Per-turn context-window usage snapshot (Sprint 4 Phase E). "
                    "Emitted after TurnComplete on every successful turn. "
                    "Carries the (j) 11-field payload contract per Phase E REWRITE §11 -- "
                    "input_tokens, output_tokens, thinking_tokens, tool_result_tokens, "
                    "system_tokens, history_tokens, manifest_tokens, soft_limit, hard_limit, "
                    "strategy, session_id_hash -- plus fill (chatsize-c): the chat's true "
                    "size as last read, or null; input/output_tokens are billed sums. "
                    "PII-safe numeric and enumerated fields only; "
                    "no free-text content appears. Logged at DEBUG level; WARNING reserved "
                    "for stat-computation failures. Frontend uses this frame to update "
                    "context-pressure indicators (Sprint 12E rendering)."
                ),
            ),
            ContextAnalysisEvent: _CatalogEntry(
                wire_name="context_analysis",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "usage_pct": {"type": "number"},
                        "strategy": {"type": "string"},
                        "total_tokens": {"type": "integer"},
                        "context_window": {"type": "integer"},
                        "session_id_hash": {"type": "string"},
                    },
                    "required": [
                        "usage_pct", "strategy", "total_tokens",
                        "context_window", "session_id_hash",
                    ],
                },
                description=(
                    "Pre-turn context-window pressure summary (Sprint 4 Phase D D1). "
                    "Emitted once per agent_loop turn at the between-turns analysis gate "
                    "(Phase F wiring). Carries only PII-safe numeric and enumerated fields: "
                    "usage_pct (utilization fraction), strategy (pressure band string), "
                    "total_tokens and context_window (integer bounds), session_id_hash "
                    "(SHA-256 digest). The full component breakdown stays in-process. "
                    "Frontend uses this frame to update the Context Wheel (Sprint 12E)."
                ),
            ),
            ContextSuggestionsEvent: _CatalogEntry(
                wire_name="context_suggestions",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "suggestions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "severity":        {"type": "string"},
                                    "kind":            {"type": "string"},
                                    "savings_tokens":  {"type": ["integer", "null"]},
                                    "numeric_context": {
                                        "type": "object",
                                        "additionalProperties": {"type": "integer"},
                                    },
                                },
                                "required": [
                                    "severity", "kind",
                                    "savings_tokens", "numeric_context",
                                ],
                            },
                        },
                        "session_id_hash": {"type": "string"},
                    },
                    "required": ["suggestions", "session_id_hash"],
                },
                description=(
                    "Pre-turn advisory list emitted by context_suggestions.py "
                    "(Sprint 4 Phase D D2). Emitted alongside ContextAnalysisEvent "
                    "each pre-turn check. Tier-3 hard contract per LA P4 ratified "
                    "2026-04-28: each suggestion carries only numeric and enumerated "
                    "fields; the frontend selects advisory-card templates using each "
                    "suggestion's `kind` value as an i18n lookup key (Sprint 12E "
                    "localization). `numeric_context` values are int only; keys are "
                    "stable enum-style identifiers. PII-safe: no free-form prose, no "
                    "message content, no file paths on the wire."
                ),
            ),
            WebSearchStart: _CatalogEntry(
                wire_name="web_search_start",
                payload_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                description=(
                    "A provider-native web search began this turn (Slice 1b-RENDER). "
                    "Emitted when a server-side web_search_call item opens on the "
                    "xAI/OpenAI Responses API. Drives the live search-activity card "
                    "(web-search.js start handler reads `query`)."
                ),
            ),
            WebSearchEnd: _CatalogEntry(
                wire_name="web_search_end",
                payload_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                description=(
                    "A provider-native web search completed this turn (Slice 1b-RENDER). "
                    "Marks the live search-activity card done (web-search.js end "
                    "handler reads `query`)."
                ),
            ),
            Citations: _CatalogEntry(
                wire_name="citations",
                payload_schema={
                    "type": "object",
                    "properties": {
                        "sources": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "url": {"type": "string"},
                                    "title": {"type": "string"},
                                    "index": {"type": "integer"},
                                },
                                "required": ["url", "title", "index"],
                            },
                        },
                    },
                    "required": ["sources"],
                },
                description=(
                    "Deduped source set grounding the answer -- the Sources footer "
                    "(Slice 1b-RENDER). Emitted once at response.completed after "
                    "url_citation annotations are deduplicated by URL (first wins, "
                    "preserving provider relevance order) and assigned a 1-based "
                    "index. Shape matches web-search.js citations exactly: "
                    "sources[] of {url, title, index}."
                ),
            ),
            **_notice_entries(_CatalogEntry), **_live_entries(_CatalogEntry),  # liveout-b1
        } | {t: _CatalogEntry(**t.WIRE) for t in (MentionNotesEvent, AttemptDropped)}

    # Control-event entries (non-typed; emitted by dedicated helpers)
    _CONTROL_ENTRIES: dict[str, _CatalogEntry] = {
        "stream_end": _CatalogEntry(
            wire_name="stream_end",
            payload_schema={
                "type": "object",
                "properties": {},
            },
            description=(
                "Session-level terminal sentinel; clients close the EventSource "
                "connection on receipt rather than relying on connection-level EOF."
            ),
        ),
        "turn_saved": _CatalogEntry(
            wire_name="turn_saved",
            payload_schema={
                "type": "object",
                "properties": {
                    "turn_id": {"type": "integer"},
                    "chat": {"type": "string"},
                    "msg_id": {"type": "string"},
                },
                "required": ["turn_id", "chat", "msg_id"],
            },
            description=(
                "Persistence confirmation; emitted after the assistant turn is written "
                "to disk and before stream_end, guaranteeing the frontend's next read "
                "observes durable data."
            ),
        ),
        "error": _CatalogEntry(
            wire_name="error",
            payload_schema={
                "type": "object",
                "properties": {
                    "error": {"type": "string"},
                },
                "required": ["error"],
            },
            description=(
                "Server-level error frame pushed before connection close when the "
                "stream handler encounters an unrecoverable exception."
            ),
        ),
    }

    # -- Internal cache for the typed map (built once, never mutated after)
    _typed_map_cache: dict[type, _CatalogEntry] | None = None

    @classmethod
    def _typed_map(cls) -> dict[type, _CatalogEntry]:
        if cls._typed_map_cache is None:
            cls._typed_map_cache = cls._build_typed_map()
        return cls._typed_map_cache

    # ---------------------------------------------------------------------------
    # Public access methods
    # ---------------------------------------------------------------------------

    @classmethod
    def wire_name_for(cls, event_type: type) -> str:
        """Return the registered SSE wire-event name for a typed StreamEvent class.

        Args:
            event_type: the Python class of the event (e.g. TextDelta).

        Returns:
            The registered wire-name string (e.g. "text_delta").

        Raises:
            UnregisteredWireEvent: if event_type has no catalog entry.
        """
        entry = cls._typed_map().get(event_type)
        if entry is None:
            raise UnregisteredWireEvent(event_type.__name__)
        return entry.wire_name

    @classmethod
    def control_wire_name(cls, name: str) -> str:
        """Validate and return a control-event wire name.

        Args:
            name: the control event name to look up (e.g. "stream_end").

        Returns:
            The same name string, confirming it is registered.

        Raises:
            UnregisteredWireEvent: if name is not in the control registry.
        """
        if name not in cls._CONTROL_ENTRIES:
            raise UnregisteredWireEvent(name)
        return name

    @classmethod
    def json_schema(cls) -> dict[str, Any]:
        """Export the full wire-event inventory as a JSON-schema-adjacent dict.

        The returned structure is not a strict JSON Schema document for the
        entire message; it is a cross-language contract manifest listing every
        registered event with its name and payload schema; the parity test and
        documentation tooling read it for the full typed-event inventory.

        Returns:
            Dict with key 'events' -> list of dicts, one per registered event,
            each with 'name', 'payload_schema', and 'description'.
        """
        events: list[dict[str, Any]] = []

        for entry in cls._typed_map().values():
            events.append({
                "name": entry.wire_name,
                "payload_schema": entry.payload_schema,
                "description": entry.description,
            })

        for entry in cls._CONTROL_ENTRIES.values():
            events.append({
                "name": entry.wire_name,
                "payload_schema": entry.payload_schema,
                "description": entry.description,
            })

        return {"events": events}
