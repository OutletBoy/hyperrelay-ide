"""
Rebuild Engine -- Per-Turn Orchestrator
=======================================
Consumes raw stream events from an LLM bridge function, accumulates
text/thinking/tool-call state, handles errors gracefully, and produces
a terminal ``TurnComplete`` event with the assembled ``TurnResult``.

The orchestrator is provider-agnostic: any LLM bridge that conforms to
the ``StreamFn`` protocol can be plugged in.  In production this will be
the provider-specific streaming bridge; in tests it is a mock async
generator yielding pre-defined events.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Protocol

import logging

from server.engine_rebuild import call_record
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import ModelConfig
from server.engine_rebuild.thinking_config import ThinkingSpec
from server.engine_rebuild.workload import WorkloadKind
from server.engine_rebuild.stream_events import (
    AdvisorBlock,
    AttemptDropped,
    CacheTokensUsed,
    Citations,
    ContentBlockCaptured,
    ContextStatsEvent,
    InputTokensUsed,
    KeyRotated,
    KeyWaiting,
    ModelNotice,
    ModelRefusal,
    OutputTokensUsed,
    PoolPaused,
    ProviderWaiting,
    StreamContinued,
    StreamEvent,
    TextDelta,
    ProgressDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnComplete,
    TurnError,
    TurnResult,
    WebSearchEnd,
    WebSearchStart,
)

from server.engine_rebuild.refusal import finish_refusal, merge_refusals

_log = logging.getLogger(__name__)

# refusalnotice RN-1 (F1): the events that ARE model output. A refusal after
# any of these is mid-stream (billed so far); anything else -- usage and cache
# receipts, context stats, an event type added later -- is not output, so a
# new telemetry event can never make a refusal read as mid-stream.
_OUTPUT_EVENTS = (
    TextDelta, ThinkingDelta, ProgressDelta, ToolUseBlock, ContentBlockCaptured,
    AdvisorBlock, WebSearchStart, WebSearchEnd, Citations,
)

# keypool-c1a: the line the person reads with AttemptDropped, true either way.
_RESTART_WORDS = {
    True: "The reply is starting again, so what it wrote so far is cleared.",
    False: "The reply is starting again.",
}
# keypool-c1b: after another key carried the reply on, a restart goes back
# only to where that key took over; what came before it stays.
_RESTART_AFTER_CONTINUE_WORDS = {
    True: "The reply goes back to where the last key took over, so what came after that is cleared.",
    False: "The reply tries again from where the last key took over.",
}


@dataclass(frozen=True)
class StreamRestarted:
    """The retry wrapper is sending the request again from the start.

    Yielded by ``api_client._retry_on_transient`` before every attempt after
    the first; ``stream_turn`` consumes it and never forwards it -- it sends
    ``AttemptDropped`` on in its place (keypool-c1a). Only the attempt that
    finishes is the model's reply (refusalnotice RN-1, F3).
    """

    attempt: int


# ---------------------------------------------------------------------------
# Turn context -- all inputs the orchestrator needs for one turn
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TurnContext:
    """Immutable snapshot of everything required to execute a single turn.

    Fields:
        messages        -- conversation history (immutable snapshot)
        system_blocks   -- assembled system prompt segments
        enabled_tools   -- tool schemas available for this turn
        model_config    -- resolved model identity and capabilities
        thinking_spec   -- reasoning mode and budget for this request
        effort_level    -- optional effort intensity override
        workload_kind   -- session workload category (interactive, background, etc.)
        session_id      -- optional session correlation identifier
        is_fast_mode    -- whether accelerated output mode is active for this turn;
                           sourced from the HYPERRELAY_FAST_MODE environment variable
                           at loop construction time via fast_mode.is_fast_mode_active()
        api_key         -- provider credential for this specific turn. Threaded
                           per-request from parse_stream_request via
                           AgentLoopConfig so that provider bridges can construct
                           their SDK / HTTP client without reading any shared
                           process-global env var. Closes the inject_api_key /
                           restore_api_key TOCTOU race that allowed one request
                           to briefly observe another request's key.
        base_url        -- optional per-agent endpoint override, threaded
                           per-request alongside api_key. Empty string means
                           "use the provider's default endpoint" -- every
                           bridge falls back to its existing constant, so
                           pre-B0 behavior is bit-identical when unset.
        cache_breakpoints -- indices into ``system_blocks`` at which a prompt-
                           cache breakpoint belongs, carried verbatim from
                           ``PromptPayload.cache_breakpoints``. The contract is
                           the payload's: an index ``i`` marks
                           ``system_blocks[i]`` and closes the cached prefix
                           ``system_blocks[0..i]`` INCLUSIVE.

                           PROVIDER-NEUTRAL BY DESIGN (unified-chain spec Sec 3
                           P-3). The reorder that makes a prefix cacheable is
                           the universal layer and every automatic-prefix-
                           caching provider benefits from it with zero
                           provider-specific code; EXPLICIT markers are the
                           Anthropic-shaped exception. So this field is
                           metadata only -- each bridge decides what its wire
                           does with it, and today every bridge except
                           ``anthropic_stream`` correctly does nothing. A
                           future provider touches its own bridge and the Sec 14
                           audit row, never this field and never the assembler.

                           Empty tuple = no prefix cleared the provider's
                           minimum cacheable size; callers must handle that
                           rather than assume a breakpoint exists.
    """
    messages: tuple[dict[str, Any], ...]
    system_blocks: tuple[str, ...]
    enabled_tools: tuple[dict[str, Any], ...]
    model_config: ModelConfig
    thinking_spec: ThinkingSpec
    effort_level: EffortLevel | None = None
    workload_kind: WorkloadKind = WorkloadKind.INTERACTIVE
    session_id: str | None = None
    is_fast_mode: bool = False
    api_key: str = ""
    base_url: str = ""
    cache_breakpoints: tuple[int, ...] = ()
    # The Google Cloud project paired with api_key (argonglobal): read only by
    # the Vertex bridge's URL builder, for a model the manifest says is served
    # in a located region. "" = none given.
    vertex_project: str = ""
    # The reasoning notice's per-request tap (reasoning_notice.WireTap), set
    # by api_client.stream_api_call only; each bridge hands it the request it
    # built. Not part of the turn's identity.
    wire_tap: Any = field(default=None, compare=False, repr=False)
    # The key pool this turn sends through (key_pool_stream.KeyPoolHandle),
    # or None for a single-key send, which is unchanged (keypool-a2).
    key_pool: Any = field(default=None, compare=False, repr=False)
    # The person's temperature and top-p (sampling.Sampling), None = none set.
    # Each bridge's apply_sampling writes it into the request it built (aimakeup-d).
    sampling: Any = None


# ---------------------------------------------------------------------------
# StreamFn protocol -- the bridge contract
# ---------------------------------------------------------------------------

class StreamFn(Protocol):
    """Callable that accepts a TurnContext and yields StreamEvents.

    In production, this is the provider-specific LLM bridge.
    In tests, this is a mock async generator.
    """
    def __call__(self, context: TurnContext) -> AsyncGenerator[StreamEvent, None]: ...


# ---------------------------------------------------------------------------
# Core orchestrator
# ---------------------------------------------------------------------------

# TODO: EXTRACT -- stream_turn is past the 120-line function limit; split owned by the rebuild-engine program
async def stream_turn(
    context: TurnContext,
    stream_fn: StreamFn,
) -> AsyncGenerator[StreamEvent, None]:
    """Execute a single model turn, consuming events from *stream_fn*.

    Yields every event from the bridge as-is (allowing callers to react
    in real time), accumulates state internally, and produces a final
    ``TurnComplete`` event carrying the assembled ``TurnResult``.

    Error handling:
        If *stream_fn* raises ``TurnError``, it is caught, yielded as
        an event, and the turn terminates with stop_reason="error".
        A ``TurnComplete`` is still emitted after the error so callers
        always receive exactly one terminal event.
    """
    # The reply's text, reasoning, tool calls and (D9) captured blocks, with
    # where the current attempt began (keypool-c1b: ``_ReplyParts``).
    acc = _ReplyParts()
    text_parts, thinking_parts, tool_calls, captured = acc.text, acc.thinking, acc.tools, acc.captured
    # Provider-side UsageGate ensures at most one InputTokensUsed /
    # OutputTokensUsed event per bridge call.  However, the retry wrapper
    # in api_client.py can restart the underlying bridge on transient
    # failure, re-emitting all events from the new attempt into this same
    # stream_turn invocation.  Using last-seen assignment (= not +=) makes
    # the token counters idempotent under retry: the final successful
    # attempt's counts replace any prefix counts from earlier attempts.
    # For non-retry scenarios the behavior is unchanged because UsageGate
    # guarantees a single emission, so assignment and accumulation agree.
    input_tokens: int = 0
    output_tokens: int = 0
    usage = _CallUsage()  # chatsize-c C1: ONE request's usage (see _CallUsage)
    stop_reason: str = "end_turn"
    # opus55bridge-d: a provider refusal, held until the stream ends so a
    # refusal streamed in pieces arrives as ONE event. Once it is seen, the
    # rest of the response is not forwarded: vendor, "treat any partial
    # output as incomplete and discard it".
    refusal: ModelRefusal | None = None
    # refusalnotice RN-1: anything the model produced before a refusal
    # (_OUTPUT_EVENTS) makes it a mid-stream refusal; telemetry never does.
    seen_output = False
    # keypool-c1a: this attempt streamed something the page drew (a captured
    # block is history material, never drawn).
    shown = False

    events = None
    try:
        events = stream_fn(context)
        async for raw_event in events:
            if isinstance(raw_event, StreamRestarted):
                # The attempt so far is thrown away; the new one starts clean.
                # StreamRestarted itself is never passed on; AttemptDropped
                # tells the route and the page (keypool-c1a, plan fold 1).
                acc.restart()   # back to the start, or to the last continue
                usage = _CallUsage()
                seen_output = False
                stop_reason = "end_turn"
                yield AttemptDropped(attempt=raw_event.attempt, shown=shown,
                                     message=acc.restart_words(shown))
                shown = False
                continue

            if isinstance(raw_event, StreamContinued):
                # keypool-c1b: another key carries the reply on (_ReplyParts).
                output_tokens = acc.carry_on(output_tokens)
                usage = _CallUsage()
                seen_output = shown = False
                yield raw_event
                continue

            if refusal is None and isinstance(raw_event, _OUTPUT_EVENTS):
                seen_output = True
                shown = shown or not isinstance(raw_event, ContentBlockCaptured)

            if isinstance(raw_event, ModelRefusal):
                refusal = (raw_event if refusal is None
                           else merge_refusals(refusal, raw_event))
                continue

            if isinstance(raw_event, CacheTokensUsed):  # read; never passed on, as before
                usage.cache = raw_event
                continue

            if refusal is not None and not isinstance(
                raw_event, (InputTokensUsed, OutputTokensUsed),
            ):
                continue  # nothing after a refusal reaches the page

            if isinstance(raw_event, TextDelta):
                acc.add_text(raw_event.text)
                yield raw_event

            elif isinstance(raw_event, ThinkingDelta):
                thinking_parts.append(raw_event.thinking)
                yield raw_event

            elif isinstance(raw_event, ProgressDelta):
                # Display-only: a note for the person watching, between tool
                # calls. Neither the reply text nor reasoning -- its signed
                # thinking block reaches the tool loop as a ContentBlockCaptured
                # (D9), so nothing accumulates here (opus55bridge-b).
                yield raw_event

            elif isinstance(raw_event, ToolUseBlock):
                tool_calls.append(raw_event)
                stop_reason = "tool_use"
                yield raw_event

            elif isinstance(raw_event, AdvisorBlock):
                yield raw_event

            elif isinstance(raw_event, ModelNotice):
                # Display-only (opus55bridge D7): the bridge left off a
                # setting the provider rejected by name. Nothing accumulates.
                yield raw_event

            elif isinstance(raw_event, (KeyRotated, KeyWaiting, ProviderWaiting)):
                # keypool-a2: display-only; the waiting event reaches the pump
                # every second, so a Stop is seen while every key rests; slowwait:
                # the same for a provider that has not started yet.
                yield raw_event

            elif isinstance(raw_event, PoolPaused):
                # keypool-a2 / c1c: every key is on its hour wait -- the reply
                # ends here, FINISHED (not an error): what it wrote stands and
                # the card is saved with it. The finish check never
                # auto-continues it (completion_detector, its own branch).
                stop_reason = "pool_paused"
                yield raw_event

            elif isinstance(raw_event, ContentBlockCaptured):
                acc.capture(raw_event)

            elif isinstance(raw_event, (WebSearchStart, WebSearchEnd, Citations)):
                # Display-only native-search render events (Slice 1b-RENDER):
                # the provider stream (responses_stream) emits these for the
                # search-activity card + Sources footer. They carry no turn-
                # accumulation state, so forward verbatim. Without this branch
                # the closed if/elif drops them before the SSE serializer --
                # the card + footer never reach the client.
                yield raw_event

            elif isinstance(raw_event, InputTokensUsed):
                input_tokens = raw_event.tokens  # last-wins; retry-safe
                usage.prompt = raw_event.tokens
                yield raw_event

            elif isinstance(raw_event, OutputTokensUsed):
                # last-wins per attempt (retry-safe); a continued reply's
                # earlier keys are summed in through acc.carried (minor 11)
                output_tokens = usage.output = raw_event.tokens
                yield raw_event

            elif isinstance(raw_event, TurnComplete):
                # stream_fn should not yield TurnComplete -- that is our job.
                # Treat as a stop signal if received unexpectedly.
                break

            elif isinstance(raw_event, TurnError):
                stop_reason = "error"
                yield raw_event
                # Assemble partial result and terminate
                result = TurnResult(
                    response_text="".join(text_parts),
                    thinking_text="".join(thinking_parts),
                    tool_calls=tuple(tool_calls),
                    input_tokens=input_tokens,
                    output_tokens=acc.carried + output_tokens,
                    stop_reason=stop_reason,
                    workload_kind=context.workload_kind,
                    content_blocks=tuple(b for _, b in captured),
                )
                yield TurnComplete(result=result)
                return

    except TurnError as exc:
        stop_reason = "error"   # for the call's record; a refusal still stands
        if refusal is not None:
            # refusalnotice RN-1: the provider already declined; a broken
            # connection after that does not turn the refusal into an error.
            _log.info("stream broke after a refusal (%s); the refusal stands",
                      getattr(exc, "code", ""))
        else:
            async for event in _error_completion(
                exc, context, text_parts, thinking_parts, tool_calls,
                input_tokens, acc.carried + output_tokens, captured,
            ):
                yield event
            return
    except BaseException as exc:  # a Stop or a break; a yielded error stands (F1)
        stop_reason = "error" if stop_reason == "error" else call_record.ended_by(exc)
        raise
    finally:
        call_record.record_model_call(context, usage, stop_reason, refusal, acc)  # never raises
        # The send is closed with the turn, never left to a finalizer: a page
        # that goes away mid-wait closes the provider request (slowwait).
        aclose = getattr(events, "aclose", None)
        if aclose is not None:
            await aclose()

    output_tokens += acc.carried
    if refusal is not None:
        # The turn ends as a refusal: no reply text, no reasoning, and no
        # tool call runs (a tool_use streamed before it is dropped here and
        # by the agent runner). The completion detector never auto-continues
        # a refusal, so there is no silent retry. The text written before it
        # travels on the refusal itself, marked unfinished (refusalnotice).
        # keypool-c1b: a refusal by the key carrying a reply on refuses only
        # its own part; what earlier keys kept stays (plan check fold 12).
        provider = context.model_config.provider
        after_tool_call = bool(tool_calls)
        yield finish_refusal(
            refusal,
            platform=str(getattr(provider, "value", provider) or ""),
            model=context.model_config.model_id,
            stage="mid_stream" if seen_output else "before_output",
            after_tool_call=after_tool_call,
            partial_text=acc.refuse(),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        stop_reason = "refusal"

    # Normal completion -- assemble final result
    result = TurnResult(
        response_text="".join(text_parts),
        thinking_text="".join(thinking_parts),
        tool_calls=tuple(tool_calls),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        stop_reason=stop_reason,
        workload_kind=context.workload_kind,
        content_blocks=tuple(b for _, b in captured),
    )
    yield TurnComplete(result=result)

    # Emit per-turn context stats snapshot (Phase E E3).
    # Fires after TurnComplete so the stats reflect the fully-assembled turn.
    # Error path (TurnError) does NOT emit stats -- partial state is unreliable.
    # session_id=None is handled gracefully: get_session_stats_store raises,
    # so we skip the store lookup and build a minimal snapshot from local state.
    yield _build_context_stats_event(context, input_tokens, output_tokens, usage)


@dataclass
class _CallUsage:
    """One request's usage as the chat's size is read from it (chatsize-c C1):
    its prompt figure and cache receipt, both dropped when a request is
    replaced (a retry, another key, a continue), so a pair never mixes two
    requests. CacheTokensUsed is read here and, as before, never passed on:
    the wire has no frame for it (agent_loop's note)."""
    prompt: Any = None                  # InputTokensUsed.tokens, as sent
    cache: CacheTokensUsed | None = None
    output: Any = None                  # OutputTokensUsed.tokens; None = not given


class _ReplyParts:
    """What one model call has produced so far, and where its current attempt
    began (keypool-c1b) -- the turn's start, or the last ``StreamContinued``.

    * ``restart`` (a ``StreamRestarted``) drops what the attempt since that
      point added, never further (plan check fold 5).
    * ``carry_on`` (another key carries the reply on) keeps text, finished
      reasoning and captured blocks, drops only reasoning cut part-way after
      the last text, turns the not-yet-captured kept text into a captured text
      block so it reaches the tool loop's history (minor 9), numbers the next
      key's blocks after the ones kept (parent fold 3), and carries the
      attempt's output tokens into the sum (minor 11).
    """

    def __init__(self) -> None:
        self.text: list[str] = []
        self.thinking: list[str] = []
        self.tools: list[ToolUseBlock] = []
        # D9: the model's own blocks in stream order, as (index, block). History
        # material for the tool loop, never display, so never yielded.
        self.captured: list[tuple[int, dict[str, Any]]] = []
        self._uncaptured: list[str] = []   # text not yet in a captured text block
        self._thinking_mark = 0            # reasoning past here came after the last text
        self._point = (0, 0, 0, 0)         # text, thinking, tools, captured
        self._offset = 0                   # added to the attempt's block indexes
        self.carried = 0                   # output tokens of the attempts carried on
        self.continued = False             # another key carried this call on

    def add_text(self, text: str) -> None:
        self.text.append(text)
        self._uncaptured.append(text)
        self._thinking_mark = len(self.thinking)

    def capture(self, event: ContentBlockCaptured) -> None:
        # A block index that does not move forward means the retry wrapper
        # restarted the stream: only the attempt that finishes is the model's
        # reply, so start the attempt's list again (kept blocks stay).
        index = event.index + self._offset
        if len(self.captured) > self._point[3] and index <= self.captured[-1][0]:
            del self.captured[self._point[3]:]
        self.captured.append((index, event.block))
        if event.block.get("type") == "text":
            self._uncaptured.clear()

    def restart(self) -> None:
        text, thinking, tools, captured = self._point
        del self.text[text:], self.thinking[thinking:], self.tools[tools:], self.captured[captured:]
        self._uncaptured.clear()
        self._thinking_mark = len(self.thinking)

    def carry_on(self, output_tokens: int) -> int:
        """Start the next key's attempt here; the attempt's tokens (0) back."""
        del self.thinking[self._thinking_mark:]
        if self._uncaptured:
            self.captured.append((self._next_index(), {"type": "text",
                                                       "text": "".join(self._uncaptured)}))
            self._uncaptured.clear()
        self._point = (len(self.text), len(self.thinking), len(self.tools), len(self.captured))
        self._offset = self._next_index()
        self.carried += output_tokens
        self.continued = True
        return 0

    def refuse(self) -> str:
        """The attempt was refused: its text (returned, for the refusal card)
        and reasoning go, and no tool call runs; what was kept before the
        attempt stays (plan check fold 12)."""
        partial = "".join(self.text[self._point[0]:])
        del self.text[self._point[0]:], self.thinking[self._point[1]:]
        self.tools.clear()
        return partial

    def restart_words(self, shown: bool) -> str:
        """The line the person reads with ``AttemptDropped``, true either way."""
        return (_RESTART_AFTER_CONTINUE_WORDS if self.continued else _RESTART_WORDS)[shown]

    def _next_index(self) -> int:
        return self.captured[-1][0] + 1 if self.captured else 0


async def _error_completion(
    exc: TurnError,
    context: TurnContext,
    text_parts: list[str],
    thinking_parts: list[str],
    tool_calls: list[ToolUseBlock],
    input_tokens: int,
    output_tokens: int,
    captured: list[tuple[int, dict[str, Any]]],
) -> AsyncGenerator[StreamEvent, None]:
    """A raised TurnError: yield it, then the one terminal event."""
    yield exc
    yield TurnComplete(result=TurnResult(
        response_text="".join(text_parts),
        thinking_text="".join(thinking_parts),
        tool_calls=tuple(tool_calls),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        stop_reason="error",
        workload_kind=context.workload_kind,
        content_blocks=tuple(b for _, b in captured),
    ))


# ---------------------------------------------------------------------------
# Context stats emission helper (Phase E E3)
# ---------------------------------------------------------------------------

def _build_context_stats_event(
    context: TurnContext,
    input_tokens: int,
    output_tokens: int,
    usage: _CallUsage | None = None,
) -> ContextStatsEvent:
    """Build a ContextStatsEvent from the completed turn's state.

    chatsize-c C1: *usage* is read into the chat's true size and carried on
    the frame as ``fill`` (see context_fill.read_call_fill / keep_fill).

    Resolves the per-session ContextStatsStore (if session_id is available),
    records the turn's token counts, then calls compute_stats to get the
    immutable ContextStats snapshot.  Converts the snapshot to a
    ContextStatsEvent for SSE emission.

    When session_id is None or the store resolver fails, falls back to a
    synthetic snapshot using the turn's raw token counts so the event is
    always emitted -- callers must receive exactly one ContextStatsEvent
    per successful turn regardless of session state.  In the fallback
    path the session_id_hash field is set to the all-zeros sentinel
    ("0" * 64); downstream analytics consumers can treat this digest as
    a structurally distinct null-session marker (real SHA-256 outputs
    never produce the all-zeros string).

    PII discipline: strategy is forwarded as its string value (enum); no
    free-text content from the turn is included.  session_id_hash is the
    SHA-256 digest already computed inside compute_stats (not the raw id).
    """
    from server.engine_rebuild.context_stats import (
        get_session_stats_store,
        derive_strategy,
        _billable,
        _hash_session_id,
    )
    from server.engine_rebuild.token_counter import get_context_limit
    from server.engine_rebuild.catalog import TOKEN_COMPACT_RATIO
    from server.engine_rebuild import context_fill

    model = context.model_config.model_id
    session_id = context.session_id
    reading = context_fill.read_call_fill(context, usage)

    try:
        if not session_id:
            raise ValueError("no session_id")

        store = get_session_stats_store(session_id)
        store.record_turn(input_tokens, output_tokens)
        fill = context_fill.keep_fill(store, reading)

        messages_list = list(context.messages) if context.messages else None
        stats = store.compute_stats(model, session_id, messages=messages_list)

        # PII discipline: numeric fields + strategy enum string only.
        # turn_count is internal mutable state on the Store and is intentionally
        # absent from the (j) wire payload, so it is omitted from this log line
        # too -- the log mirrors the wire frame.
        _log.debug(
            "context_stats emitted: input=%d output=%d thinking=%d tool_result=%d "
            "system=%d history=%d manifest=%d soft=%d hard=%d strategy=%s",
            stats.input_tokens, stats.output_tokens,
            stats.thinking_tokens, stats.tool_result_tokens,
            stats.system_tokens, stats.history_tokens, stats.manifest_tokens,
            stats.soft_limit, stats.hard_limit, stats.strategy,
        )

        return ContextStatsEvent(
            input_tokens=stats.input_tokens,
            output_tokens=stats.output_tokens,
            thinking_tokens=stats.thinking_tokens,
            tool_result_tokens=stats.tool_result_tokens,
            system_tokens=stats.system_tokens,
            history_tokens=stats.history_tokens,
            manifest_tokens=stats.manifest_tokens,
            soft_limit=stats.soft_limit,
            hard_limit=stats.hard_limit,
            strategy=stats.strategy.value if hasattr(stats.strategy, "value") else str(stats.strategy),
            session_id_hash=stats.session_id_hash,
            fill=fill,
        )

    except Exception as exc:
        # Fallback: build a minimal snapshot from the turn's local token counts.
        # This path fires when session_id is None or the store lookup fails.
        # Phase F-owned fields (system/history/manifest) stay at honest zero
        # because no per-component breakdown is available without session state.
        _log.debug(
            "context_stats fallback (session_id=%r, reason=%s): "
            "emitting synthetic snapshot from turn tokens",
            session_id, exc,
        )
        hard_limit = get_context_limit(model)
        soft_limit = int(hard_limit * TOKEN_COMPACT_RATIO)
        input_tokens, output_tokens = _billable(input_tokens), _billable(output_tokens)
        total = input_tokens + output_tokens
        strategy = derive_strategy(total, hard_limit)
        session_hash = _hash_session_id(session_id) if session_id else "0" * 64

        return ContextStatsEvent(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=0,
            tool_result_tokens=0,
            system_tokens=0,
            history_tokens=0,
            manifest_tokens=0,
            soft_limit=soft_limit,
            hard_limit=hard_limit,
            strategy=strategy.value if hasattr(strategy, "value") else str(strategy),
            session_id_hash=session_hash,
            fill=context_fill.wire_fill(reading),
        )
