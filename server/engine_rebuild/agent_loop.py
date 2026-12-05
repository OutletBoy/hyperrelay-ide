"""
Rebuild Engine -- Multi-Turn Agent Loop
========================================
Orchestrates a sequence of model turns, handling auto-continuation via
token budgets and yielding tool-use blocks back to the caller for
external execution.

The loop is intentionally *not* responsible for tool execution -- that
boundary belongs to Sprint 3.  When the model requests tool invocations
the loop yields the tool-use events and terminates, leaving the caller
to execute tools, append results to the conversation, and re-enter.

Key guarantees:
  - Every invocation yields exactly one ``TurnComplete`` per model turn.
  - The loop terminates on error, tool-use, normal completion, budget
    exhaustion, or the max-turns safety cap -- whichever fires first.
  - Token budget tracking is updated immutably after each turn.
  - No I/O beyond delegation to ``stream_turn``, ``assemble`` and, at the top
    of each step, ``steer_delivery.deliver_pending`` (messages the person sent
    while the answer arrived join the history; phonesend-3) and
    ``steer_delivery.deliver_notes`` (what HyperRelay tells the model,
    ``model_notes``; toolsfirst S1).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as _datetime
import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

# Phase B forward-declarations (Sprint 4 Phase B; call-site authored in Phase F).
# These imports are intentionally unused at this commit -- Phase F wires the
# actual between-turns invocation once the service is fully integrated.
# See Phase B plan §5 (P4 consumer named) and the marker comment in run_agent_loop.
from server.engine_rebuild.compact_service import (  # noqa: F401
    CompactionResult,
    compact,
    get_compaction_state,
    should_compact,
)

# Phase C forward-declarations (Sprint 4 Phase C; call-site authored in Phase F).
# Microcompaction fires AFTER tool_result_storage offload and BEFORE the Phase F
# compact() gate (P3 ordering).  These imports are intentionally unused at this
# commit -- Phase F wires the actual between-turns invocation in the correct
# position relative to compact().
# P4 between-turns invariant: the caller (Phase F) holds the asyncio.Lock
# before invoking microcompact_messages(); the function does not acquire it.
# Expected Phase F call-site pattern:
#
#   if should_microcompact(session_id=config.session_id,
#                          messages=ctx.history,
#                          model_id=config.model):
#       async with _microcompaction_lock:
#           updated_msgs, mc_result = await microcompact_messages(
#               messages=ctx.history,
#               model_id=config.model,
#               session_id=config.session_id,
#           )
#           if mc_result.success:
#               ctx.history = updated_msgs
#               yield mc_result._microcompaction_event
#   # --- Phase F compact() gate follows here ---
from server.engine_rebuild.microcompact_service import (  # noqa: F401
    MicrocompactionResult,
    get_microcompaction_state,
    microcompact_messages,
    should_microcompact,
)

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
from server.engine_rebuild.cache_telemetry import record_cache_usage
from server.engine_rebuild.completion_detector import (
    ACTION_AUTO_CONTINUE,
    LoopVerdict,
    evaluate_turn_result,
)
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.fast_mode import is_fast_mode_active
from server.engine_rebuild.handoff_dispatcher import process as process_handoff
from server.engine_rebuild.steer_delivery import deliver_notes, deliver_pending
from server.engine_rebuild.model_router import ModelConfig
from server.engine_rebuild.stream_events import (
    CacheTokensUsed,
    StreamEvent,
    TurnComplete,
)
from server.engine_rebuild.thinking_config import ThinkingSpec
from server.engine_rebuild.token_budget import TokenBudget, update_budget
from server.engine_rebuild.turn_handler import StreamFn, TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Loop configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AgentLoopConfig:
    """Immutable input bundle for a full agent-loop invocation.

    Encapsulates every parameter the loop needs so callers construct a
    single object rather than threading a dozen arguments.  Fields are
    frozen to prevent mutation mid-loop.
    """

    compilation_config: PromptCompilationConfig
    model_config: ModelConfig
    thinking_spec: ThinkingSpec
    effort_level: EffortLevel | None
    workload_kind: WorkloadKind
    messages: tuple[dict, ...]
    enabled_tools: tuple[dict, ...]
    token_budget: TokenBudget | None = None
    session_id: str | None = None
    max_turns: int = 10
    # Provider credential routed per-call.  Parsed from the inbound
    # request in ``parse_stream_request`` and threaded through TurnContext
    # to the provider bridges, replacing the previous env-mutation
    # pattern that created a TOCTOU race across concurrent requests.
    api_key: str = ""
    # Optional per-agent endpoint override, threaded per-request alongside
    # api_key (same TOCTOU-free pattern). "" = provider default endpoint.
    base_url: str = ""
    # The Google Cloud project paired with api_key (argonglobal), set by the
    # parser from whichever source gave the key; "" = none.
    vertex_project: str = ""
    # Handoff dispatch inputs -- both must be set for the loop to evaluate
    # a ``[!slug]`` directive on terminal turns.  ``session`` is a live
    # SessionSnapshot; the dispatcher mutates its metadata on admission.
    source_slug: str | None = None
    session: Any | None = None
    agent_manager: Any | None = None
    # mentionexpand: the plain sentences about @-mentioned files that were not
    # sent, or sent cut (mention_expand.expand_mentions). The model already has
    # them as a part of this turn; the stream route shows them to the person.
    mention_notes: tuple[str, ...] = ()
    # The key pool the send goes through (key_pool_stream.KeyPoolHandle;
    # keypool-a2), set by the parser from the record's ``api_key_pool``.
    # None = a single-key send, unchanged.
    key_pool: Any | None = field(default=None, compare=False, repr=False)
    # The person's temperature and top-p (sampling.Sampling, read by the parser
    # from the agent's parameters against the model's profile; aimakeup-d).
    # None = none set: every provider's own default stays.
    sampling: Any | None = None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _build_turn_context(
    config: AgentLoopConfig,
    system_blocks: tuple[str, ...],
    cache_breakpoints: tuple[int, ...] = (),
) -> TurnContext:
    """Construct a ``TurnContext`` from the loop config and compiled prompt.

    Fast-mode state is sampled once at turn-construction time via the env-var
    detector so that every streaming call within the turn sees a consistent
    snapshot regardless of any mid-flight env change.

    ``cache_breakpoints`` arrives from the SAME ``assemble()`` call that produced
    *system_blocks*, so the indices and the blocks they index can never drift
    apart: a breakpoint tuple paired with a different build is exactly the
    mismatch the bridge treats as a build error.
    """
    return TurnContext(
        messages=config.messages,
        system_blocks=system_blocks,
        enabled_tools=config.enabled_tools,
        model_config=config.model_config,
        thinking_spec=config.thinking_spec,
        effort_level=config.effort_level,
        workload_kind=config.workload_kind,
        session_id=config.session_id,
        is_fast_mode=is_fast_mode_active(model_id=config.model_config.model_id),
        api_key=config.api_key,
        base_url=config.base_url,
        vertex_project=config.vertex_project,
        cache_breakpoints=cache_breakpoints,
        key_pool=config.key_pool,
        sampling=config.sampling,
    )


def freeze_request_clock(config: Any) -> Any:
    """*config* with its prompt clock read once, for the whole request.

    Since toolsfirst S1 nothing in ``system`` reads this clock (the date rides
    each of the person's messages, ``model_notes``); it is kept as the one
    request clock any prompt part may read. Before S1, ``run_agent_loop``
    compiled the system prompt on every call (once per tool batch) with a
    minute-grained date block, so a tool loop that crossed a minute sent a
    different top-level ``system`` on its next request. A thinking block
    replayed after a changed ``system`` is invalid (Anthropic preserved thinking: a 400, or dropped with
    ``drop_block``), and the prompt cache restarts at the edit. Freezing the
    clock at request start keeps ``system`` append-only inside one request; the
    next request reads the clock again (opus55bridge-c, D4).

    A config already frozen, or one without a prompt (runner test stubs),
    comes back unchanged.
    """
    prompt = getattr(config, "compilation_config", None)
    if not dataclasses.is_dataclass(prompt) or not hasattr(prompt, "request_clock"):
        return config
    if prompt.request_clock is not None:
        return config
    clock = _datetime.datetime.now().astimezone()
    return dataclasses.replace(
        config,
        compilation_config=dataclasses.replace(prompt, request_clock=clock),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def run_agent_loop(
    config: AgentLoopConfig,
    stream_fn: StreamFn | None = None,
) -> AsyncGenerator[StreamEvent, None]:
    """Execute the multi-turn agent loop.

    Workflow per iteration:
      0. Join pending steer messages to the history (yield ``SteerDelivered``).
      1. Compile the system prompt via ``assemble()``.
      2. Build a ``TurnContext`` from *config* and the compiled segments.
      3. Stream a single model turn, yielding every event to the caller.
      4. On ``TurnComplete``, evaluate via ``completion_detector``:
         - **tool_use** -- yield the tool-call events and *return*.
           The caller executes tools and re-invokes with updated messages.
         - **error** / **max_turns** / **done** -- yield and terminate.
         - **auto_continue** -- update the token budget and loop back
           to step 1 for another turn.

    Parameters:
        config:     Frozen loop configuration (messages, model, budget, etc.).
        stream_fn:  LLM bridge callable.  When ``None``, defaults to
                    ``stream_api_call`` from the api_client module.

    Yields:
        ``StreamEvent`` instances -- text deltas, thinking deltas,
        tool-use blocks, token accounting, and terminal events.
    """

    if stream_fn is None:
        from server.engine_rebuild.api_client import stream_api_call
        stream_fn = stream_api_call

    # Mutable loop state -- only the budget changes between turns.
    active_budget: TokenBudget | None = config.token_budget
    turn_count: int = 0

    while True:
        turn_count += 1

        # -- Step 0: the person's words sent while this answer arrived -------
        # (phonesend-3, steer_delivery). Joined to the history before the
        # prompt is compiled, so this step's request carries them; the stream
        # is never restarted. The runner takes the new history from the event.
        config, steered = deliver_pending(config)
        if steered is not None:
            yield steered
        # toolsfirst S1: then what HyperRelay tells the model (model_notes),
        # after the person's words, as its own event -- never read as theirs.
        config, noted = deliver_notes(config)
        if noted is not None:
            yield noted

        # -- Step 1: Compile prompt ----------------------------------------
        # Off the turn's event loop (stopall-a-fix2): the setup is synchronous
        # file, git and tokenizer work -- seconds on a cold server -- and on
        # the loop it would keep a Stop from being heard until it ended.
        payload = await asyncio.to_thread(assemble, config.compilation_config)
        # No strip needed: C1 retired the sentinel entirely.  The cache
        # partition is metadata (`payload.cache_breakpoints` -- segment indices,
        # nothing inserted into the prompt), so every segment here is real
        # prompt content and goes to the wire as-is.  C2 threads those indices
        # onto the TurnContext below; `anthropic_stream` turns them into
        # `cache_control` markers, and every other bridge ignores them.
        system_blocks = tuple(payload.segments)

        # -- Step 2: Build turn context ------------------------------------
        ctx = _build_turn_context(
            config, system_blocks, payload.cache_breakpoints,
        )

        # -- Step 3: Stream one model turn ---------------------------------
        last_result = None

        # Closed with the loop (stopall-a item 10): a page that goes away, or a
        # Stop that cuts the pull, closes the provider call at once.
        async with contextlib.aclosing(stream_turn(ctx, stream_fn)) as turn_events:
            async for event in turn_events:
                if isinstance(event, CacheTokensUsed):
                    # CONSUMED HERE, DELIBERATELY NOT YIELDED.  `agent_runner` ends
                    # its pump with an unconditional `yield event`, so anything that
                    # escapes this loop reaches `format_sse_event`, which raises
                    # `UnregisteredWireEvent` for a type absent from the wire
                    # catalog rather than emitting a phantom frame.  Cache usage is
                    # telemetry, not frontend surface: this slice adds no wire
                    # event, and the cost dashboard that would consume one is C3's
                    # scope.  If C3 wants a live feed, it registers the type in the
                    # catalog + serializer and forwards it from here.
                    #
                    # The record is built HERE rather than in the bridge because the
                    # context dimensions the spec requires -- agent, mode, window --
                    # are loop-level facts the provider bridge does not have and
                    # must not be taught.  The bridge maps its own wire fields; the
                    # loop supplies the session context.  That split is what keeps a
                    # future provider to one mapping entry.
                    #
                    # markers_emitted rides the EVENT, not ctx metadata (C2-R):
                    # placement truth is bridge-level.  ctx.cache_breakpoints
                    # exists for EVERY provider while wire markers exist only
                    # where a bridge places them -- counting the metadata flagged
                    # healthy cold turns floor-suspect on every provider whose
                    # bridge places nothing, and under-counted the Anthropic
                    # bridge's own history markers.
                    lane = ""
                    if str(config.compilation_config.provider).lower() == "vertex":
                        from server.engine_rebuild import vertex_usage
                        lane = (vertex_usage.take_served(config.session_id) or {}).get("served", "")
                    record_cache_usage(
                        provider=config.compilation_config.provider,
                        model=config.model_config.model_id,
                        session_id=config.session_id,
                        agent_id=config.compilation_config.agent_id,
                        mode=config.compilation_config.interaction_mode,
                        markers_emitted=event.markers_emitted,
                        cache_written_tokens=event.cache_written_tokens,
                        cache_read_tokens=event.cache_read_tokens,
                        uncached_input_tokens=event.uncached_input_tokens,
                        source_fields=event.source_fields,
                        lane=lane,
                    )
                    continue

                yield event

                if isinstance(event, TurnComplete):
                    last_result = event.result

        # Safety: stream_turn guarantees exactly one TurnComplete, but
        # guard against degenerate bridge implementations.
        if last_result is None:
            _log.error(
                "stream_turn finished without yielding TurnComplete "
                "(turn %d, session %s)",
                turn_count,
                config.session_id,
            )
            return

        # -- Step 4: Update budget before deciding continuation -------------
        #    The verdict must see the budget *after* this turn's output is
        #    accounted for; otherwise it approves one extra turn past
        #    exhaustion.
        if active_budget is not None:
            active_budget = update_budget(active_budget, last_result)

        verdict: LoopVerdict = evaluate_turn_result(
            result=last_result,
            turn_count=turn_count,
            max_turns=config.max_turns,
            token_budget=active_budget,
        )

        _log.debug(
            "Turn %d verdict: action=%s, continue=%s -- %s",
            turn_count,
            verdict.next_action,
            verdict.should_continue,
            verdict.reason,
        )

        if not verdict.should_continue:
            # Terminal turn -- evaluate handoff directive before returning.
            # Only end_turn completions can initiate a relay; tool_use and
            # error paths are owned by the caller.  The dispatcher itself
            # decides admit-vs-block; this hook is a pure pass-through so
            # guard logic stays in one module.
            _gate_stop = last_result.stop_reason == "end_turn"
            _gate_src = bool(config.source_slug)
            _gate_sess = config.session is not None
            # PII scrub (Cluster 8 V2): demoted WARNING->DEBUG.
            # `assistant_text_head` and dispatcher-event repr can carry
            # user-text payload; ops channels must not aggregate these.
            # DEBUG remains available for in-IDE diagnostics.
            _log.debug(
                "[HANDOFF_TRACE agent_loop] terminal-turn gate: "
                "stop_reason=%r end_turn_ok=%s source_slug=%r src_ok=%s "
                "session_is_none=%s session_ok=%s agent_manager_is_none=%s "
                "assistant_text_head=%r",
                last_result.stop_reason,
                _gate_stop,
                config.source_slug,
                _gate_src,
                config.session is None,
                _gate_sess,
                config.agent_manager is None,
                (last_result.response_text or "")[:300],
            )
            if _gate_stop and _gate_src and _gate_sess:
                _log.debug("[HANDOFF_TRACE agent_loop] gate PASSED -- invoking dispatcher")
                handoff_event = process_handoff(
                    assistant_text=last_result.response_text,
                    session=config.session,
                    source_slug=config.source_slug,
                    agent_manager=config.agent_manager,
                )
                _log.debug(
                    "[HANDOFF_TRACE agent_loop] dispatcher returned: %r",
                    handoff_event,
                )
                if handoff_event is not None:
                    yield handoff_event
            else:
                _log.debug(
                    "[HANDOFF_TRACE agent_loop] gate SKIPPED -- "
                    "dispatcher not invoked"
                )
            return

        # -- Auto-continue path --------------------------------------------
        # <<<< PHASE F COMPACTION GATE (Sprint 4 Phase F) >>>>
        # Phase F wires the between-turns compaction check here, after the
        # prior turn's stream has fully flushed and before the next API
        # request is dispatched.  The caller must hold an asyncio.Lock for
        # the duration of the compact() call (P3 between-turns invariant;
        # SB-1.3 kappa fcd362b).  Expected call-site pattern:
        #
        #   if should_compact(history=ctx.history,
        #                     token_count=ctx.token_count,
        #                     limit=ctx.token_limit):
        #       async with _compaction_lock:
        #           result = await compact(
        #               history=ctx.history,
        #               model=compact_model,
        #               session_id=config.session_id,
        #           )
        #           if result.success:
        #               ctx.history = result.new_history
        #
        # compact_service imports (should_compact, compact, get_compaction_state,
        # CompactionResult) are already live at the top of this module.
        # <<<< END PHASE F COMPACTION GATE >>>>
        assert verdict.next_action == ACTION_AUTO_CONTINUE
