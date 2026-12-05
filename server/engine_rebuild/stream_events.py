"""
Rebuild Engine -- Stream Event Definitions
==========================================
Pure typed event definitions for the streaming pipeline.  Each event
represents a discrete unit of information yielded by an LLM bridge
during a single turn.

No logic lives here -- only frozen dataclasses and a union type alias.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Optional

# User-channel notice events live in their own module (sec-9, opus55bridge D7)
# and are re-exported here, so every ``stream_events.X`` import keeps working.
from server.engine_rebuild.stream_events_notices import (  # noqa: F401 -- re-exported
    KeyRotated, KeyWaiting, ModelNotice, PoolPaused, ProviderWaiting, SafetyNoticeEvent,
    StreamContinued,)
from server.engine_rebuild.workload import WorkloadKind
# refusalnotice RN-1: the refusal event lives in its own module (sec-9);
# re-exported here so every existing import keeps working.
from server.engine_rebuild.refusal_event import ModelRefusal  # noqa: F401
from server.engine_rebuild.mention_notes_event import MentionNotesEvent  # noqa: F401 -- re-export
from server.engine_rebuild.context_fill_event import ContextFill  # noqa: F401 -- re-export


# ---------------------------------------------------------------------------
# Incremental content events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TextDelta:
    """Incremental text token from the model's visible output."""
    text: str


@dataclass(frozen=True)
class ThinkingDelta:
    """Incremental reasoning token from the model's thinking channel."""
    thinking: str


@dataclass(frozen=True)
class ProgressDelta:
    """A progress note the model wrote for the person watching, between tool calls.

    Not reasoning: some models (Anthropic ``thinking_progress_updates`` class)
    return these notes in their own ``thinking`` blocks, readable only under
    ``thinking.display = "updates"``. The bridge re-types them here so the UI
    shows them where narration between tool calls shows, never inside the
    private thought bubble.
    """
    text: str


# ---------------------------------------------------------------------------
# Structured block events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolUseBlock:
    """Model is invoking a tool with the given name and input.

    ``provider_metadata`` is a generic side-channel for provider-specific
    per-call state that must round-trip with the tool_use block into the
    next turn's history.  Present examples: Gemini's ``thought_signature``
    (base64-encoded bytes).  Absent for providers that do not require
    per-call continuation state.  Keys live under namespaced strings
    (e.g. ``gemini_thought_signature``) so future providers can extend
    without collisions.
    """
    tool_use_id: str
    name: str
    input: dict[str, Any]
    provider_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class AdvisorBlock:
    """Advisor server tool block, pre-parsed from the raw API shape."""
    tool_use_id: str
    raw_input: dict[str, Any]
    extracted_text: str | None


@dataclass(frozen=True)
class ContentBlockCaptured:
    """One finished content block of the model's reply, kept for replay.

    History material, never display: the turn handler collects these in
    order into ``TurnResult.content_blocks`` and does not forward them, so no
    SSE frame exists for this type. ``index`` is the provider's position of
    the block in its content array; a restarted stream starts again at 0.
    ``block`` is the provider's own wire shape (e.g. a signed ``thinking``
    block), sent back unmodified inside the same tool-use turn.
    """
    index: int
    block: dict[str, Any]


# ---------------------------------------------------------------------------
# Token accounting events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InputTokensUsed:
    """Prompt token count reported by the API for this request."""
    tokens: int


@dataclass(frozen=True)
class OutputTokensUsed:
    """Completion token count reported by the API for this request."""
    tokens: int


@dataclass(frozen=True)
class CacheTokensUsed:
    """Prompt-cache accounting reported by the API for this request.

    PROVIDER-GENERIC ON PURPOSE.  Explicit cache markers are an Anthropic-shaped
    exception, but the usage RECEIPT is universal -- OpenAI reports
    ``prompt_tokens_details.cached_tokens``, DeepSeek reports
    ``prompt_cache_hit_tokens`` / ``prompt_cache_miss_tokens``, and Gemini and
    xAI report their own.  One typed event keeps a future provider to a single
    mapping entry in its own bridge instead of a new event type plus every
    consumer that must learn it.

    Emitted only when the provider actually reports cache fields.  A provider or
    model that reports none gets NO event: fabricating zeros would be
    indistinguishable from a genuine "the provider declined to cache" reading
    and would poison the floor self-check that consumes exactly that signature.

    Fields:
        cache_written_tokens  -- tokens written to the cache this request
        cache_read_tokens     -- tokens served FROM the cache this request
        uncached_input_tokens -- input tokens charged at full price
        source_fields         -- the provider field names these numbers were
                                 mapped from, so the mapping is auditable under
                                 the Sec 14 chain without reading the bridge
        markers_emitted       -- cache markers this BRIDGE actually PLACED on
                                 the request wire; 0 for every bridge that
                                 places none (all non-Anthropic bridges today).
                                 Bridge-side truth, not an API field: the
                                 provider never reports it, and the loop must
                                 not re-derive it from assembler metadata,
                                 which exists for every provider while wire
                                 markers do not (C2-R).  A bridge accumulates
                                 this from its own placement decisions, never
                                 by re-scanning the assembled payload -- the
                                 scan is the TEST side's independent oracle,
                                 and deriving both sides from it would make
                                 the placed-vs-scanned equality proof vacuous.

    **NEVER infer a cache hit from a drop in ``uncached_input_tokens``.** It
    counts only the tokens after the last breakpoint hit, so it EXCLUDES cache
    reads by definition, and a silently-declined sub-floor request carries a
    perfectly normal value. Read the two cache fields directly or not at all.
    """
    cache_written_tokens: int
    cache_read_tokens: int
    uncached_input_tokens: int
    source_fields: tuple[str, ...]
    markers_emitted: int = 0


# ---------------------------------------------------------------------------
# Turn result -- immutable summary of a completed turn
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TurnResult:
    """Assembled output of a single model turn.

    Fields:
        response_text   -- concatenated visible text from all TextDelta events
        thinking_text   -- concatenated reasoning from all ThinkingDelta events
        tool_calls      -- tool use blocks collected during the turn (ordered)
        input_tokens    -- total prompt tokens consumed
        output_tokens   -- total completion tokens consumed
        stop_reason     -- why the turn ended: "end_turn", "tool_use",
                           "max_tokens", "refusal", "error", or "pool_paused"
                           (every key of the pool rests: a finished state)
        workload_kind   -- session workload category that produced this turn
        content_blocks  -- the model's own content array in the order it
                           streamed (from ContentBlockCaptured), for the
                           tool loop to send back unmodified; empty for a
                           bridge that captures none
    """
    response_text: str
    thinking_text: str
    tool_calls: tuple[ToolUseBlock, ...]
    input_tokens: int
    output_tokens: int
    stop_reason: str
    workload_kind: WorkloadKind
    content_blocks: tuple[dict[str, Any], ...] = ()


# ---------------------------------------------------------------------------
# Agent-routing events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HandoffEvent:
    """Signals that the active turn is transferring control to another agent.

    Fields:
        source_slug     -- slug of the agent relinquishing control
        target_slug     -- slug of the agent receiving control
        target_agent_id -- stable ID of the target agent (may differ from slug)
        chain           -- ordered list of slugs visited so far this conversation
        reason          -- human-readable description of why the transfer was
                           requested, or None if no rationale was provided
        blocked         -- True when the dispatcher refused the transfer
        block_reason    -- explanation of why the transfer was refused,
                           or None when blocked is False
    """
    source_slug: str
    target_slug: str
    target_agent_id: str
    chain: list[str]
    reason: str | None
    blocked: bool
    block_reason: str | None


@dataclass(frozen=True)
class AttemptDropped:
    """The model call is being sent again from the start (a same-key retry or
    another key of a pool): what this attempt streamed is dropped. Any
    provider's retry sends it (keypool-c1a); the route cuts the attempt out of
    the saved reply and the page clears it. ``attempt``: the number of the
    send about to start (2 = the first retry); ``shown``: the dropped attempt
    had streamed output; ``message``: the plain line the person reads."""
    attempt: int
    shown: bool = False
    message: str = "The reply is starting again."

    #: The catalog entry's fields (``sse_event_catalog._CatalogEntry(**WIRE)``).
    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "attempt_dropped",
        "payload_schema": {"type": "object", "properties": {
            "attempt": {"type": "integer"}, "shown": {"type": "boolean"},
            "message": {"type": "string"}}, "required": ["attempt", "shown", "message"]},
        "description": ("keypool-c1a: the model call is sent again from the start; "
                        "clear what the dropped attempt streamed. Never saved."),
    }


# ---------------------------------------------------------------------------
# Terminal events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TurnComplete:
    """Terminal event -- the turn finished and the assembled result is attached."""
    result: TurnResult


class TurnError(Exception):
    """Typed error event that doubles as a raisable exception.

    Can be yielded as a stream event *or* raised inside the streaming
    pipeline.  The turn handler catches raised instances, yields them
    as events, and terminates the turn gracefully.
    """

    def __init__(self, code: str, message: str, retriable: bool = False,
                 upstream_body: str | None = None, status: int | None = None,
                 retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retriable = retriable
        # The provider's whole error body, untruncated, for a reader that
        # needs a documented field of it (request_self_heal reads OpenAI's
        # error.param). Not part of equality or the wire.
        self.upstream_body = upstream_body
        # The HTTP status and the wait the provider named (Retry-After or
        # Google's RetryInfo), for the key pool's classifier (keypool-a1,
        # key_pool_errors). Additive: not part of equality or the wire.
        self.status = status
        self.retry_after_s = retry_after_s

    def __repr__(self) -> str:
        return f"TurnError(code={self.code!r}, message={self.message!r}, retriable={self.retriable})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TurnError):
            return NotImplemented
        return (self.code, self.message, self.retriable) == (other.code, other.message, other.retriable)

    def __hash__(self) -> int:
        return hash((self.code, self.message, self.retriable))


# ---------------------------------------------------------------------------
# Tool-execution outcome event
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolResultBlock:
    """Canonical outcome of a tool invocation, yielded into the stream and
    appended to the conversation as an Anthropic-shape tool_result block.

    ``storage_ref`` is an out-of-band metadata channel populated when the
    dispatcher persisted a large result body to its session-scoped store.
    The cross-provider history translators project only ``content``,
    ``tool_use_id`` and ``is_error`` onto outbound prompts, so any data
    placed on this attribute stays out of the visible prompt text on every
    provider wire. Consumers (frontend tool cards, future retrieval
    plumbing) read it directly off the in-process block without touching
    the conversation history. ``Any`` typing avoids a hard import of the
    storage module here, preserving this file's role as a pure event
    schema with no behavioural dependencies.
    """
    tool_use_id: str
    content: str
    is_error: bool = False
    storage_ref: Any | None = None


# ---------------------------------------------------------------------------
# Interactive pause events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UserQuestionEvent:
    """The agent is asking the operator a structured question.

    Emitted by agent_runner when the ask_user_question tool fires.
    The SSE stream stays open; the agent loop blocks until the operator
    submits answers via the answer endpoint.

    Fields:
        session_id  -- session that owns this pending question
        questions   -- list of question dicts, each with question text,
                       header chip, options (label + description), and
                       multiSelect flag
    """
    session_id: str
    questions: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ApprovalRequestEvent:
    """The agent is requesting interactive approval before executing a tool
    (Epic A / A2a).

    Emitted by agent_runner when a tool resolves to the ASK_USER permission
    tier. The SSE stream stays open; the runner pauses BEFORE execute and
    blocks until the operator resolves the decision via the approve endpoint.

    ``input`` is the REAL ``tu.input`` shown on the card -- the payload-pin
    invariant (A2 invariant 2): the model cannot alter the executed input
    between the card and execution because the same ``tu.input`` is replayed
    on the re-dispatch granted by Accept.

    Fields:
        session_id   -- session that owns this pending approval
        tool_use_id  -- the tool call awaiting approval (one-shot key)
        tool_name    -- the tool being approved (display + audit)
        input        -- the exact tool input shown on the card and executed
                        verbatim on Accept (payload-pin)
        decision_reason        -- the permission engine's verdict reason
                                  (Confinement T0 effect card, spec §6.3)
        decision_resolved_path -- the resolved path the verdict was made
                                  against, if any (Confinement T0)
        decision_never_auto    -- True if this action class is never
                                  auto-approved in any mode (Confinement T0)
        a3_recommendation      -- A3-R5 (ADR-063): the reviewer's PRIVATE advisory on
                                  a band card -- "allow"|"card"|"refuse_recommend"|"".
                                  USER-RENDER-ONLY: rendered on the card, NEVER injected
                                  into the model's context (the addendum-1 isolation).
        a3_recommendation_reason      -- the reviewer's scrubbed reason (user-only)
        a3_recommendation_reviewer    -- the reviewer's display name (card attribution)
        a3_reviewer_unavailable       -- A3-R6 (ADR-064 dec 4): review was EXPECTED on
                                         this card but the consult failed after failover.
                                         USER-render-only signal for the subtle "Reviewer
                                         unavailable" hint; False for a deliberately-OFF
                                         reviewer (a clean card -- no per-card nag).
    """
    session_id: str
    tool_use_id: str
    tool_name: str
    input: dict[str, Any] = field(default_factory=dict)
    decision_reason: str = ""
    decision_resolved_path: Optional[str] = None
    decision_never_auto: bool = False
    decision_card_kind: str = ""   # T1-e1 T3: "reach" | "egress" | "" -- which
                                   # grant-scope buttons the card renders (empty = none)
    # A3-R5 (ADR-063 dec-1/3): the reviewer's private recommendation (user-render-only).
    a3_recommendation: str = ""            # "allow" | "card" | "refuse_recommend" | ""
    a3_recommendation_reason: str = ""     # scrubbed reviewer reason
    a3_recommendation_reviewer: str = ""   # reviewer display name
    # A3-R6 (ADR-064 dec 4): "review expected but consult failed after failover" hint flag.
    a3_reviewer_unavailable: bool = False
    # realauto-b K9: True when auto mode paused and this card is the pause card.
    auto_paused: bool = False
    context: Optional[dict[str, Any]] = None  # aimakeup C3: tool.approval_context, the card's own view


@dataclass(frozen=True)
class ApprovalKeepAliveEvent:
    """Heartbeat frame emitted while an approval is pending (Epic A / A2a).

    The frontend IGNORES this event. Its sole purpose is to force a
    ``wfile.write`` on the synchronous http.server pump every keepalive
    interval -- a dropped client raises BrokenPipe on that write, which is
    the ONLY disconnect detector in this architecture (the human card has no
    wall-clock timeout). The broken write breaks the stream loop and triggers
    the runner's GeneratorExit cleanup.

    Fields:
        session_id  -- session whose approval is still pending
    """
    session_id: str


# ---------------------------------------------------------------------------
# Service-lifecycle events
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CompactionEvent:
    """Signals that a context compaction pass completed between turns.

    Carries only PII-safe numeric and enumerated fields (P9 discipline).
    The summary_text produced by the compaction pass is deliberately excluded
    from this frame -- model-generated content may contain user fragments and
    must not appear in telemetry.  Downstream analytics correlate this event
    with the session timeline using session_id_hash (non-reversible).

    Fields:
        tokens_saved      -- reduction in token count achieved by the pass
        success           -- True when compaction produced a usable replacement
                             history; False indicates a provider error or
                             validation failure
        model_used        -- provider model identifier used for the compaction
                             call (enum value, not free text)
        session_id_hash   -- SHA-256 hex digest of the session_id; allows
                             cross-event correlation without exposing the raw
                             session identifier
    """
    tokens_saved: int
    success: bool
    model_used: str
    session_id_hash: str


@dataclass(frozen=True)
class MicrocompactionEvent:
    """Signals that a between-turns redundant-tool-result microcompaction pass completed.

    Carries only PII-safe numeric and enumerated fields (P9 discipline).
    The summary line produced by the microcompaction pass is deliberately excluded
    from this frame -- model-generated content may contain user fragments and
    must not appear in telemetry.  Downstream analytics correlate this event
    with the session timeline using session_id_hash (non-reversible).

    Fires AFTER tool_result_storage offload and BEFORE the Phase F compact() gate
    (P3 ordering; Sprint 4 Phase C).

    Fields:
        tokens_saved      -- reduction in token count achieved by the pass
        success           -- True when microcompaction produced usable replacement
                             messages; False indicates a provider error or
                             validation failure
        model_used        -- provider model identifier used for the microcompaction
                             call (enum value, not free text)
        session_id_hash   -- SHA-256 hex digest of the session_id; allows
                             cross-event correlation without exposing the raw
                             session identifier
    """
    tokens_saved: int
    success: bool
    model_used: str
    session_id_hash: str


# ---------------------------------------------------------------------------
# Context statistics event (Sprint 4 Phase E E3)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextStatsEvent:
    """Per-turn snapshot of context-window token usage.

    Emitted by turn_handler.stream_turn immediately after TurnComplete on every
    successful turn.  Carries only PII-safe numeric and enumerated fields per the
    (j) payload contract from Phase E REWRITE §11 -- no free-text content appears
    in any field, making this event Tier-2 (no BCG composition gate) by
    construction.

    Field set is locked to the 11-field (j) contract; the field list and order
    mirror ContextStats exactly.  Adding, removing, or renaming any field here
    is a breaking SSE wire change -- update both ContextStats and the
    test_j_contract_field_set_lock guard if a contract change is intended.

    chatsize-c adds ``fill`` after the eleven: the chat's true size (a
    ``ContextFill``), or None when no call has reported a usable size yet.

    Fields (in (j) contract order):
        input_tokens        -- billed prompt tokens summed over every provider call
                               of the session (NOT the chat's size: see ``fill``)
        output_tokens       -- billed completion tokens summed over every call
        thinking_tokens     -- reasoning-channel tokens; non-zero only for Anthropic and
                               Google when thinking content is present in the canonical
                               message ledger (E2 provider matrix)
        tool_result_tokens  -- tokens consumed by tool_result blocks in the canonical ledger
        system_tokens       -- baseline-overhead component (Phase F integration; 0 in E2/E3)
        history_tokens      -- tiered-history component (Phase F integration; 0 in E2/E3)
        manifest_tokens     -- baseline-overhead component (Phase F integration; 0 in E2/E3)
        soft_limit          -- compaction trigger threshold
                               (int(hard_limit * compact_ratio))
        hard_limit          -- hard context-window ceiling for the session model
        strategy            -- pressure category string value (e.g. "normal",
                               "approaching_soft", "over_soft", "approaching_hard")
        session_id_hash     -- SHA-256 hex digest of the raw session_id; allows
                               cross-event correlation without exposing the identifier
    """
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    tool_result_tokens: int
    system_tokens: int
    history_tokens: int
    manifest_tokens: int
    soft_limit: int
    hard_limit: int
    strategy: str
    session_id_hash: str
    fill: ContextFill | None = None


# ---------------------------------------------------------------------------
# Context analysis event (Sprint 4 Phase D D1)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextSuggestion:
    """Single advisory item emitted inside a ContextSuggestionsEvent.

    Tier-3 hard contract (LA P4 ratified 2026-04-28): ALL fields carry only
    numeric or enumerated values.  NO free-form English prose appears in any
    field.  The frontend renders advisory cards by using the `kind` field as
    an i18n lookup key (Sprint 12E will implement full localization).  The
    `numeric_context` dict supplies integer parameters the rendering layer
    uses to fill in quantitative display values (e.g. "uses 12,000 tokens").

    Fields:
        severity        -- enum literal: "info" | "warning"
        kind            -- enum literal identifying the advisory category;
                           acts as the i18n key for title/detail rendering.
                           Stable wire values (renaming breaks frontend i18n):
                           "single_tool_result" | "file_read_group" |
                           "memory_injection" | "context_capacity" |
                           "auto_compact_disabled"
        savings_tokens  -- estimated token reduction the user could achieve by
                           acting on this suggestion; None when the potential
                           saving is not applicable or not quantifiable
        numeric_context -- dict[str, int] carrying integer parameters for the
                           advisory kind; keys are stable enum-style identifiers
                           (e.g. "actual_tokens", "threshold_tokens"); values
                           are int only -- no strings, no message fragments,
                           no file paths
    """
    severity:        str
    kind:            str
    savings_tokens:  int | None
    numeric_context: dict[str, int]


@dataclass(frozen=True)
class ContextSuggestionsEvent:
    """Pre-turn advisory list emitted by context_suggestions.py (Sprint 4 Phase D D2).

    Carries the sorted list of ContextSuggestion items produced by
    generate_context_suggestions() for the current pre-turn gate.  Emitted
    alongside ContextAnalysisEvent each pre-turn.  The IDE frontend consumes
    this event to render Advisory Cards (Sprint 12E migration).

    Tier-3 hard contract: every suggestion in the list satisfies the
    ContextSuggestion numeric+enum-only field contract.  NO free-form English
    on the wire.  The frontend selects advisory-card templates using each
    suggestion's `kind` value as an i18n lookup key.

    Fields:
        suggestions       -- sorted list of ContextSuggestion items; ordering is
                             warnings-first, then savings_tokens descending within
                             each severity band
        session_id_hash   -- SHA-256 hex digest of the raw session_id; allows
                             cross-event timeline correlation in analytics without
                             exposing the session identifier (P8 PII discipline)
    """
    suggestions:      list[ContextSuggestion]
    session_id_hash:  str


@dataclass(frozen=True)
class ContextAnalysisEvent:
    """Pre-turn context-window pressure summary emitted by context_analysis.py.

    Produced once per agent_loop turn (at the between-turns analysis gate,
    Phase F wiring) and forwarded to the frontend so the IDE can render a
    context-pressure indicator. Carries only PII-safe numeric and enumerated
    fields per P9 discipline; the full ContextAnalysis.largest_components
    breakdown stays in-process and is never included in this wire frame.

    Fields:
        usage_pct        -- token utilization as a fraction of the context
                            window (0.0 to 1.0, clamped); multiply by 100
                            for a percentage display
        strategy         -- recommended compaction action string value
                            ("none", "microcompact", "compact", "critical")
                            derived from ContextStrategy enum; directly
                            JSON-serializable without a marshaling step
        total_tokens     -- total estimated token count for the current
                            history plus active system blocks
        context_window   -- integer context-window ceiling for the session
                            model at the time of analysis
        session_id_hash  -- SHA-256 hex digest of the raw session_id; allows
                            cross-event timeline correlation in analytics
                            without exposing the session identifier
    """
    usage_pct: float
    strategy: str
    total_tokens: int
    context_window: int
    session_id_hash: str


# ---------------------------------------------------------------------------
# Native web-search render events (Slice 1b-RENDER)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WebSearchStart:
    """A provider-native web search began this turn.

    Emitted when a server-side ``web_search_call`` item opens (xAI / OpenAI
    Responses API). Drives the live search-activity card (web-search.js
    ``start`` handler reads ``query``). ``query`` may be the empty string when
    the provider does not surface the search term on the opening item.
    """
    query: str


@dataclass(frozen=True)
class WebSearchEnd:
    """A provider-native web search completed this turn.

    Emitted when the ``web_search_call`` item closes. Marks the live card as
    done (web-search.js ``end`` handler reads ``query``).
    """
    query: str


@dataclass(frozen=True)
class Citations:
    """The deduped source set grounding the model's answer (Sources footer).

    Emitted once at ``response.completed`` after the provider's
    ``url_citation`` annotations are deduplicated by URL (first occurrence
    wins, preserving provider relevance order) and assigned a 1-based
    ``index``. Each entry is ``{"url": str, "title": str, "index": int}`` --
    the exact shape web-search.js ``citations`` reads (``s.url`` / ``s.title``
    / ``s.index``). ``Any`` value typing keeps this file a pure event schema.
    """
    sources: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Union type
# ---------------------------------------------------------------------------

StreamEvent = (
    TextDelta | ThinkingDelta | ProgressDelta | ModelRefusal | ModelNotice
    | ToolUseBlock | AdvisorBlock
    | ContentBlockCaptured
    | InputTokensUsed | OutputTokensUsed | CacheTokensUsed
    | HandoffEvent
    | ToolResultBlock
    | UserQuestionEvent
    | ApprovalRequestEvent | ApprovalKeepAliveEvent
    | SafetyNoticeEvent | MentionNotesEvent | KeyRotated | KeyWaiting | PoolPaused
    | CompactionEvent | MicrocompactionEvent
    | ContextStatsEvent
    | ContextAnalysisEvent
    | ContextSuggestionsEvent
    | WebSearchStart | WebSearchEnd | Citations
    | AttemptDropped | StreamContinued | ProviderWaiting
    | TurnComplete | TurnError
)
