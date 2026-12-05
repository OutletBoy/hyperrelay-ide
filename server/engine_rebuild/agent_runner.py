"""agent_runner.py -- outer agent session loop with tool execution closed.

Wraps run_agent_loop. For each turn the inner loop emits:
    - Non-tool events (TextDelta, ThinkingDelta, token usage, etc.) are
      re-yielded verbatim to the caller.
    - ToolUseBlock events are collected (not yielded) until the turn
      terminates.
On a terminal TurnComplete:
    - If no tool_use collected, re-yield TurnComplete and stop.
    - If tool_use blocks collected, dispatch each through dispatcher_fn
      (adjacent read-only + concurrency-safe tools may EXECUTE as one
      parallel batch when the parallel_tool_execution feature flag is on
      and a registry handle is provided -- emission, pauses, and history
      construction always walk canonical block order either way),
      yield the resulting ToolResultBlock (frontend Tool Cards consume it),
      append an Anthropic tool_result dict to config.messages, and
      re-invoke run_agent_loop with the updated config.
Terminates on TurnError or on exceeding max_tool_iterations.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

from server.engine_rebuild.agent_loop import AgentLoopConfig, freeze_request_clock, run_agent_loop
from server.engine_rebuild.steer_delivery import absorb as absorb_steer
from server.engine_rebuild import approval_broker, plan_exit, question_broker, tool_progress, turn_cancel
from server.engine_rebuild.approval_broker import WaitOutcome
from server.engine_rebuild.call_record import record_tool_call  # ideaudit-a1: one row a call
from server.engine_rebuild.confinement.audit_hooks import record_card_decision
from server.engine_rebuild.confinement.egress import drop_call_quietly
from server.engine_rebuild.staging_flush import (
    COMMIT_FAILURE_CODES,
    _commit_staged,
    _compose_confinement_refusal,
    _compose_staging_commit_failure,
    default_tool_lookup,
    flush_staged,
    fresh_context,
    is_flush_point,
)
from server.engine_rebuild.stream_events import (
    ApprovalKeepAliveEvent, ApprovalRequestEvent, AttemptDropped,
    SafetyNoticeEvent,
    StreamEvent, ToolUseBlock, TurnComplete, TurnError,
)
from server.engine_rebuild.tool_base import BaseTool, ToolContext, card_preflight
from server.engine_rebuild.tool_batch import (
    execute_batch_parallel, get_parallel_cap, partition_tool_batches,
)
from server.engine_rebuild.tool_dispatcher import (
    DispatchLogEntry, ToolResultBlock,
)
from server.engine_rebuild.tool_turn_history import build_tool_turn
from server.engine_rebuild.turn_budget import (
    TurnBudget, apply_turn_budget, get_turn_budget_limit,
)

__all__ = ["run_agent_session", "DispatcherFn"]

_log = logging.getLogger(__name__)


def _drain_safety_notices(session_id: str) -> list[dict]:
    """Take this session's queued user-side safety notes (e2-s2a).

    Imported lazily rather than at module load: ``confinement.safety_notice``
    reaches the review-class registry, which reaches the band table, and this
    module is on the import path of the whole stream stack. A local import keeps
    that graph exactly as it was.

    Never raises -- an unavailable notice surface costs an explanation, never a
    turn.
    """
    try:
        from server.engine_rebuild.confinement import safety_notice

        return safety_notice.drain(session_id)
    except Exception:
        _log.warning("safety notice module unavailable", exc_info=True)
        return []

# A2a interactive-approval keepalive interval. While a human approval card is
# open the card has NO wall-clock timeout (Claude Code permission-prompt
# parity); the runner instead emits a heartbeat every this-many seconds so the
# synchronous http.server pump performs a write and can detect a dropped
# client (the only disconnect detector in this architecture).
APPROVAL_KEEPALIVE_SECONDS = 15.0

DispatcherFn = Callable[
    ...,
    Awaitable[tuple["ToolResultBlock", "DispatchLogEntry"]],
]


def _compose_deny(_action: str, card_kind=None) -> str:
    """Compose the tool_result content for a user-DENIED tool call (A2a).

    Behavioral intent: tell the model the human refused this specific tool
    call, instruct it not to retry the identical call, and steer it toward an
    alternative so the turn makes forward progress instead of looping. Terse
    operational text following the agent_runner ask_user_question precedent
    (authored inline, not a system prompt).
    """
    # uniform across non-accept/steer actions (_action kept for symmetry); sbsfix-a C:
    # a declined REACH card (a write outside the project) names the project as the way.
    text = (
        "The user declined this tool call. Do not retry the same call; "
        "choose a different approach or ask the user how to proceed."
    )
    if card_kind == "reach":
        text += (" It would have written outside the project; if it was writing a log or scratch "
                 "output, write it inside the project instead.")
    return text


def _compose_steer(steer_text: str) -> str:
    """Compose the tool_result content for a user-STEERED tool call (A2a).

    Behavioral intent: the user did not approve the tool as proposed and
    instead supplied a redirecting instruction. Surface that instruction as
    the authoritative next step and make clear the original call did NOT run.
    """
    instruction = (steer_text or "").strip()
    if not instruction:
        return (
            "The user did not approve this tool call and asked you to take a "
            "different action, but provided no specific instruction. Ask the "
            "user how they would like you to proceed. The tool did not run."
        )
    return (
        "The user did not approve this tool call as proposed and instead gave "
        "this instruction: " + instruction + " Follow it. The original tool "
        "call did not run."
    )


def _compose_interrupted() -> str:
    """Compose the tool_result content for an INTERRUPTED (cancel/stop) call (A2a).

    Behavioral intent: report that the call was stopped before it executed and
    that no on-disk or external state changed, so the model recovers from an
    accurate view. Pairs the assistant turn's tool_use with a tool_result so
    history stays well-formed (no dangling tool_use).
    """
    return (
        "This tool call was interrupted before it ran and did not execute. "
        "No changes were made."
    )


def _compose_dispatcher_exception(exc: Exception) -> str:
    """Compose the dispatcher_exception TurnError message (contract-break path).

    Wording is shared verbatim between the serial and parallel-batch dispatch
    paths so the existing behavioral-contract tests hold for both.
    """
    return (
        f"The tool-dispatch layer raised an exception, "
        f"breaking its contract that ordinary tool failures "
        f"must surface as a tool_result with is_error set "
        f"rather than propagating. Underlying error: {exc!r}."
    )


_VALID_GRANT_SCOPES = frozenset({"once", "session", "project"})


def _apply_grant_on_accept(
    *, card_kind: str, target: str | None, session_id: str, scope: str, tool_name: str,
    tool_use_id: str | None = None,
) -> None:
    """Apply a user-picked remembered grant on Accept, BEFORE the re-dispatch
    (T1-e1 T2 / rider 9 -- grant memory is the headline). The scope-button click
    IS the grant:
      * card_kind == "reach"  -> a path grant on `target` (GrantStore).
      * card_kind == "egress" -> a host grant on `target` (once/session in-memory
        or project-persisted, via the shared host-grant policy). An egress
        ``once`` with the card's ``tool_use_id`` is a CALL grant (webreach D2):
        keyed by that call, so a sibling fetch of the same site in a parallel
        batch can never spend it, and dropped when the call ends.
    A non-confinement card (empty card_kind) or a missing target is a no-op -- a
    plain approval that carries no jail boundary to widen. Best-effort audit
    record; NEVER raises into the accept path (lens 6: a grant/audit failure must
    not corrupt the tool run the user just approved)."""
    if (
        scope not in _VALID_GRANT_SCOPES
        or not target
        or card_kind not in ("reach", "egress")
    ):
        return
    # Spec rider B (2026-07-24): a REACH card no longer offers "Allow once", so a
    # once-scope reach accept can only arrive from a stale cached frontend or a
    # non-UI POST. Minting it would recreate the orphan hazard this redesign
    # removes: the approved run skips the gate entirely (tool_dispatcher.py:274-279)
    # so is_granted never consumes the grant, leaving it live for the NEXT write
    # under that path (grant_store.py:129-135). Drop it. EGRESS once is REQUIRED
    # (the a4caafa7 bare-Yes default) and is deliberately untouched.
    if card_kind == "reach" and scope == "once":
        _log.debug("grant-on-accept: dropped reach+once (rider B; UI no longer offers it)")
        return
    try:
        if card_kind == "reach":
            from server.engine_rebuild.confinement.grant_singleton import get_grant_store
            get_grant_store().grant(target, session_id, scope)
        elif scope == "once" and tool_use_id:  # egress, this one call
            from server.engine_rebuild.confinement.egress import EgressPolicy
            EgressPolicy.grant_call(session_id, tool_use_id, host=target)
        else:  # egress
            from server.engine_rebuild.confinement.egress import host_grant_policy
            host_grant_policy().grant_host(target, session_id=session_id, scope=scope)
    except Exception:
        _log.warning(
            "grant-on-accept: application failed (card_kind=%s scope=%s)",
            card_kind, scope, exc_info=True,
        )
        return
    # Forensic record of the widened boundary (P2 audit stream, additive kwarg).
    try:
        from server.engine_rebuild.tool_dispatcher import _get_audit_log
        from server.engine_rebuild import mode_state
        log = _get_audit_log()
        if log is not None:
            log.record(
                session_id,
                mode=mode_state.get_mode(session_id),
                tool_name=tool_name,
                tier="ASK_USER",
                never_auto=True,
                promoted=False,
                reason=f"user granted {scope} {card_kind} access on accept",
                resolved_path=target,
                grant_applied=f"{card_kind}:{scope}",
            )
    except Exception:
        _log.warning("grant-on-accept: audit record failed", exc_info=True)


async def run_agent_session(
    config: AgentLoopConfig,
    tool_ctx: ToolContext,
    dispatcher_fn: DispatcherFn,
    *,
    max_tool_iterations: int = 25,
    registry: "dict[str, BaseTool] | None" = None,
    storage=None,
) -> AsyncGenerator[StreamEvent, None]:
    """Run a full multi-turn session with tool execution closed.

    ``registry`` (T3, spec R1a) is the session tool registry, used for the
    INV-1 capability reads that decide parallel-batch admission and for the
    allow_offload lookups the aggregate budget needs. Omitting it (or leaving
    the ``parallel_tool_execution`` feature off) degrades to solo batches --
    the historical serial dispatch sequence (INV-3).

    ``storage`` (CQ-N1 fix) is the session's ToolResultStorage -- the SAME
    instance the dispatcher offloads into. The runner's PROCESS phase applies
    the per-turn AGGREGATE budget spillover here, in canonical block order,
    so which member of a turn spills is identical flag-on vs flag-off. When
    omitted, the aggregate budget still counts but cannot offload.
    """
    tool_iterations = 0
    # opus55bridge-c (D4): one clock per request, so every tool batch sends
    # the same system prompt (see agent_loop.freeze_request_clock).
    current_config = freeze_request_clock(config)

    # A2a no-re-block grant set (invariant 3), session-scoped. The interactive
    # approval pause adds a tool_use_id here immediately before the Accept
    # re-dispatch and discards it immediately after execute, so the grant is
    # one-shot and never leaks across tools or turns.
    _approved_ids: set[str] = set()
    _turn_steers: list[str] = []

    # Parallel batching requires BOTH the session feature flag and a registry
    # handle for the INV-1 capability reads; missing either degrades to the
    # serial path (INV-3). Evaluated once -- session features do not change
    # mid-session and the staging-area context rebuild preserves them.
    _parallel_enabled = (
        registry is not None
        and "parallel_tool_execution" in tool_ctx.enabled_features
    )
    _parallel_cap = get_parallel_cap()
    _hub = tool_progress.hub_of(tool_ctx)  # liveout B3: live output while a call runs

    while not turn_cancel.stopped(tool_ctx.session_id):  # stopall-a: never call the model again
        collected_tools: list[ToolUseBlock] = []
        terminal: TurnComplete | TurnError | None = None

        # Tool_use_ids seen in this attempt: a repeated ToolUseBlock inside one
        # attempt is dispatched once (a repeated id in the next history turn
        # is an Anthropic HTTP 400).
        _seen_tool_ids: set[str] = set()

        async with contextlib.aclosing(run_agent_loop(current_config)) as loop_events:
            async for event in loop_events:
                if isinstance(event, AttemptDropped):
                    # keypool-c1a: the model call is sent again from the start, and
                    # the route cuts this attempt's parts. Its tool calls go too,
                    # whatever id the replay mints, so none of them ever runs; the
                    # replay's calls (same id or new) are collected afresh.
                    collected_tools.clear()
                    _seen_tool_ids.clear()
                    yield event
                    continue
                if isinstance(event, ToolUseBlock):
                    if event.tool_use_id not in _seen_tool_ids:
                        _seen_tool_ids.add(event.tool_use_id)
                        collected_tools.append(event)
                        yield event  # forward to SSE stream + persistence; duplicates silently dropped
                    continue
                if isinstance(event, TurnError):
                    yield event
                    return
                if isinstance(event, TurnComplete):
                    terminal = event
                    yield event
                    continue
                from server.engine_rebuild.confinement import auto_walls as _steer_aw
                _steer_txt = _steer_aw.extract_steer_text(current_config.messages, event)
                if _steer_txt:
                    _turn_steers.append(_steer_txt)
                current_config = absorb_steer(current_config, event)  # phonesend-3 steer_delivery
                yield event

        if not collected_tools:
            return

        # opus55bridge-d: tool_use blocks are forwarded as they stream, so a
        # refusal that arrives AFTER one must stop the loop here -- the turn
        # handler already dropped the calls from the result; this is the
        # other half. Nothing runs, nothing is retried.
        if (isinstance(terminal, TurnComplete) and terminal.result is not None
                and terminal.result.stop_reason == "refusal"):
            return

        if tool_iterations >= max_tool_iterations:
            yield TurnError(
                code="max_tool_iterations",
                message=(
                    f"Session terminated by the per-session tool-invocation "
                    f"guard after reaching its configured ceiling of "
                    f"{max_tool_iterations} dispatches. This guard exists "
                    f"to bound runaway tool sequences and is not triggered "
                    f"by any individual tool reporting an error."
                ),
                retriable=False,
            )
            return
        tool_iterations += 1

        new_messages = list(current_config.messages)

        # -- Append the assistant turn that authored this batch of tool_use
        # blocks BEFORE the matching tool_result turn (tool_turn_history: for
        # Anthropic the model's own blocks in order, signed thinking included).
        turn_result = terminal.result if isinstance(terminal, TurnComplete) else None
        provider = getattr(getattr(current_config, "model_config", None), "provider", None)
        new_messages.append(build_tool_turn(turn_result, collected_tools, provider))

        # -- Dispatch each tool, collect all tool_result blocks, then
        # append a single user turn carrying them together.  Anthropic
        # requires every tool_use in the prior assistant turn to be
        # answered in the next user message as sibling blocks -- one
        # per-tool user turn would break the pairing contract.
        #
        # Execution shape (T3, spec R1a): blocks partition into batches.
        # Runs of adjacent INV-1-admissible tools may EXECUTE concurrently
        # (bounded gather); everything else runs solo. The PROCESS loop
        # below always walks canonical block order, so emission, pauses,
        # history construction, AND aggregate-budget spillover (CQ-N1) are
        # order-identical to the serial path regardless of completion order
        # (INV-2 / INV-3 / INV-4).
        turn_budget = TurnBudget(get_turn_budget_limit())
        from server.engine_rebuild.confinement import auto_walls as _turn_aw

        async def _dispatch_one(tu: ToolUseBlock):
            # Late-binding is intentional: defined per-iteration, consumed
            # only within it (current tool_ctx binding).
            with (_turn_aw.turn_steers_context(tuple(_turn_steers)),
                  tool_progress.running(_hub, tu.tool_use_id)):  # its ticks; closed when drained
                return await dispatcher_fn(tu, tool_ctx, approved_ids=_approved_ids)

        if _parallel_enabled:
            exec_batches = partition_tool_batches(collected_tools, registry)
        else:
            exec_batches = [[tu] for tu in collected_tools]

        tool_lookup = registry if registry is not None else default_tool_lookup()
        next_by_id = {
            collected_tools[i].tool_use_id: collected_tools[i + 1]
            for i in range(len(collected_tools) - 1)
        }

        batch_tool_results: list[dict[str, Any]] = []
        for exec_batch in exec_batches:
            # EXECUTE phase: parallel batches pre-run here; solo batches (and
            # the flag-off path) dispatch lazily inside the process loop so
            # the serial sequence stays byte-identical (INV-3).
            prefetched: dict[str, tuple[ToolResultBlock, DispatchLogEntry]] = {}
            if _parallel_enabled and len(exec_batch) > 1:
                try:
                    _t = asyncio.ensure_future(execute_batch_parallel(
                        exec_batch, _dispatch_one, cap=_parallel_cap))
                    async for _ev in tool_progress.pump(_t, _hub):  # every line before a result
                        yield _ev
                    triples = _t.result()
                except Exception as exc:
                    yield TurnError(
                        code="dispatcher_exception",
                        message=_compose_dispatcher_exception(exc),
                        retriable=False,
                    )
                    return
                prefetched = {
                    tu.tool_use_id: (block, log)
                    for tu, block, log in triples
                }

            # PROCESS phase: canonical block order, always.
            for tu in exec_batch:
                if tu.tool_use_id in prefetched:
                    result_block, log_entry = prefetched[tu.tool_use_id]
                else:
                    try:
                        _t = asyncio.ensure_future(_dispatch_one(tu))
                        async for _ev in tool_progress.pump(_t, _hub):
                            yield _ev
                        result_block, log_entry = _t.result()
                    except Exception as exc:
                        yield TurnError(
                            code="dispatcher_exception",
                            message=_compose_dispatcher_exception(exc),
                            retriable=False,
                        )
                        return
                _log.info(
                    "tool_dispatch tool=%s ms=%.2f err=%s size=%d reason=%s",
                    log_entry.tool_name, log_entry.duration_ms, log_entry.is_error,
                    log_entry.content_size, log_entry.error_reason,
                )
                record_tool_call(log_entry, tool_ctx, current_config)  # never raises
                if turn_cancel.stopped(tool_ctx.session_id):  # stopall-a: keep what ran, start nothing
                    # fix2: what ran is on disk before its result is kept -- the
                    # pump may end after any kept result, never reaching the batch
                    # end. A failed write is the turn's error, never "applied".
                    tool_ctx, staged_failure = flush_staged(tool_ctx, _commit_staged)
                    if staged_failure is not None:
                        yield staged_failure
                        return
                    yield turn_cancel.kept_result(result_block, log_entry)
                    continue

                # e2-s2a: drain the USER-side safety notes this dispatch queued
                # and put them on the wire.
                #
                # HERE, and not later, because the next thing this loop may do is
                # PAUSE on an approval card. A note explaining why the action was
                # held has to be readable while the card asking about it is open,
                # not after the user has already answered.
                #
                # Drained rather than read: a note is surfaced exactly once, so a
                # later tool call in the same turn cannot re-render it.
                #
                # The whole block is best-effort. A notice is an explanation; the
                # turn it explains must not fail because the explanation did.
                try:
                    for _n in _drain_safety_notices(tool_ctx.session_id):
                        yield SafetyNoticeEvent(
                            session_id=_n.get("session_id", ""),
                            feature_id=_n.get("feature_id", ""),
                            feature_name=_n.get("feature_name", ""),
                            toggleable=bool(_n.get("toggleable", False)),
                            settings_anchor=_n.get("settings_anchor", ""),
                            floor_text=_n.get("floor_text", ""),
                            summary=_n.get("summary", ""),
                            ts=_n.get("ts", ""),
                        )
                except Exception:
                    _log.warning("safety notice drain failed", exc_info=True)

                # -- A2 interactive approval: pause BEFORE execute ----------------
                # The dispatcher detected ASK_USER for free: it ran check_permission
                # and, on the ASK_USER tier, returned an error block WITHOUT
                # executing (error_reason == "permission_ask_user") -- so an
                # ASK_USER member of a parallel batch has run NOTHING (INV-5).
                # Pause here, surface the card, re-dispatch with the id granted
                # on Accept; auto-executed siblings' results sit in `prefetched`
                # untouched across the pause.
                # aimakeup C3: a tool that checks before it asks is refused here with no card;
                # otherwise its own view rides the card (re-read now; None on any failure).
                _refusal, _card_context = card_preflight(
                    tool_lookup.get(tu.name), tu.input, tool_ctx,
                ) if log_entry.error_reason == "permission_ask_user" else (None, None)
                if _refusal is not None:
                    result_block = ToolResultBlock(
                        tool_use_id=tu.tool_use_id, content=_refusal, is_error=True)
                elif log_entry.error_reason == "permission_ask_user":
                    decision = None
                    try:
                        # register + the ApprovalRequestEvent yield are INSIDE the try
                        # (A2a handback fix) so a disconnect AT the ApprovalRequestEvent
                        # yield -- the gap before the first keepalive -- still runs the
                        # finally cleanup (no leaked _pending).
                        from server.engine_rebuild.confinement import auto_walls as _aw
                        is_auto_paused = (log_entry.decision_reason or "").startswith(_aw.AUTO_PAUSE_PREFIX)
                        approval_broker.register_approval(tool_ctx.session_id)
                        yield ApprovalRequestEvent(        # payload-pin: the REAL input
                            session_id=tool_ctx.session_id,
                            tool_use_id=tu.tool_use_id,
                            tool_name=tu.name,
                            input=tu.input,
                            decision_reason=log_entry.decision_reason,
                            decision_resolved_path=log_entry.decision_resolved_path,
                            decision_never_auto=log_entry.decision_never_auto,
                            decision_card_kind=log_entry.decision_card_kind,
                            # A3-R5 (ADR-063): the reviewer's private recommendation rides
                            # the card here -- user-render-only, never the model's context.
                            a3_recommendation=log_entry.a3_recommendation,
                            a3_recommendation_reason=log_entry.a3_recommendation_reason,
                            a3_recommendation_reviewer=log_entry.a3_recommendation_reviewer,
                            # A3-R6 (ADR-064 dec 4): the "review expected but consult failed"
                            # hint flag rides the card (user-render-only).
                            a3_reviewer_unavailable=log_entry.a3_reviewer_unavailable,
                            auto_paused=is_auto_paused,
                            context=_card_context,
                        )
                        while True:
                            outcome, payload = await approval_broker.wait_or_keepalive(
                                tool_ctx.session_id, poll=APPROVAL_KEEPALIVE_SECONDS,
                            )
                            if outcome is WaitOutcome.RESOLVED:
                                decision = payload
                                break
                            # KEEPALIVE: emit a heartbeat so the synchronous pump
                            # gets a WRITE -- the only disconnect detector in this
                            # architecture. A dropped client raises BrokenPipe on
                            # the write -> the stream loop breaks -> aclose() throws
                            # GeneratorExit in here -> the finally cleans up.
                            yield ApprovalKeepAliveEvent(session_id=tool_ctx.session_id)
                    finally:
                        # catch #3: pop on GeneratorExit/normal exit; DO NOT yield in
                        # this finally (an async-gen that yields while closing raises
                        # "ignored GeneratorExit").
                        approval_broker.cancel_approval(tool_ctx.session_id)

                    action = (decision or {}).get("action", "deny")
                    try:  # realauto-a R3: the person answering auto's pause card resumes auto
                        if is_auto_paused:
                            _aw.answer_pause_card(tool_ctx.session_id, action=action, source="user")
                    except Exception:
                        _log.warning("auto pause resume failed; the chat stays paused", exc_info=True)
                    # The accept path rebinds log_entry to the POST-execute entry,
                    # so keep the card row for the decision audit.
                    _card_entry = log_entry
                    _outcome = "denied"
                    if action == "accept":
                        # T1-e1 T2: a scope-button Accept carries grant_scope -- apply
                        # the remembered grant BEFORE the re-dispatch (the click IS the
                        # grant; rider 9). card_kind + resolved_path come from the
                        # ASK_USER log_entry captured above (still the pre-execute one).
                        _grant_scope = (decision or {}).get("grant_scope")
                        # e1s (2026-07-23): a bare accept (Yes or Reviewer's Choice) on an
                        # EGRESS card is a ONCE grant for this call (webreach D2): egress
                        # re-verdicts in web_fetch on every hop. Egress only -- reach and
                        # plain accepts run one-shot via approved_ids (no orphan grant).
                        if not _grant_scope and log_entry.decision_card_kind == "egress":
                            _grant_scope = "once"
                        _outcome = f"accepted:{_grant_scope}" if _grant_scope else "accepted"
                        if _grant_scope:
                            _apply_grant_on_accept(
                                card_kind=log_entry.decision_card_kind,
                                target=log_entry.decision_resolved_path,
                                session_id=tool_ctx.session_id,
                                scope=_grant_scope,
                                tool_name=tu.name,
                                tool_use_id=tu.tool_use_id,
                            )
                        from server.engine_rebuild.web_search_delegate import (
                            remember_on_accept, with_unsaved_note)  # webfinish H2
                        _unsaved = remember_on_accept(log_entry.decision_card_kind,
                                                      _grant_scope, tu.name, tool_ctx.working_dir)
                        _approved_ids.add(tu.tool_use_id)      # no-re-block grant (invariant 3)
                        try:
                            _t = asyncio.ensure_future(_dispatch_one(tu))  # now executes
                            async for _ev in tool_progress.pump(_t, _hub):
                                yield _ev
                            result_block, log_entry = _t.result()
                            record_tool_call(log_entry, tool_ctx, current_config)
                            result_block = with_unsaved_note(result_block, _unsaved)
                        finally:
                            _approved_ids.discard(tu.tool_use_id)  # consume AFTER execute (one-shot)
                            # webreach D2: a call grant dies with its call, however it ended.
                            drop_call_quietly(tool_ctx.session_id, tu.tool_use_id)
                    elif action == "steer":
                        _outcome = "steered"
                        result_block = ToolResultBlock(
                            tool_use_id=tu.tool_use_id,
                            content=_compose_steer((decision or {}).get("steer_text", "")),
                            is_error=False,
                        )                                       # NO execute
                    elif action in ("cancel", "stop"):
                        _outcome = "interrupted"
                        # GRACEFUL interrupt: an explicit Stop routes here as a
                        # RESOLVED cancel, so the tool did NOT run and we still emit
                        # a "not run" result -> the assistant turn's tool_use is
                        # answered (no dangling tool_use). The UNGRACEFUL drop (tab
                        # crash) is the GeneratorExit path, backstopped by the
                        # interrupt-path-fix companion's persistence pairing.
                        result_block = ToolResultBlock(
                            tool_use_id=tu.tool_use_id,
                            content=_compose_interrupted(),
                            is_error=True,
                        )
                    else:  # deny
                        result_block = ToolResultBlock(
                            tool_use_id=tu.tool_use_id,
                            content=_compose_deny(action, log_entry.decision_card_kind),
                            is_error=True,
                        )                                       # NO execute
                    record_card_decision(tool_ctx.session_id, tu.name, _card_entry, _outcome)

                # -- AskUserQuestion pause/resume (question_broker; Stop answers it) --
                if tu.name == "ask_user_question" and question_broker.is_question(result_block):
                    yield question_broker.open_question(tool_ctx.session_id, result_block)
                    result_block = await question_broker.answer_block(tool_ctx.session_id, result_block)
                if plan_exit.is_plan_card(tu.name, result_block):  # toolsfirst S5: the plan card
                    _plan = plan_exit.PlanPause(tool_lookup.get(tu.name), tu, tool_ctx)
                    try:
                        async for _ev in _plan.events(APPROVAL_KEEPALIVE_SECONDS):
                            yield _ev
                    finally:
                        _plan.close()
                    result_block = _plan.result_block()

                # -- Aggregate turn budget (CQ-N1 fix): applied HERE, in the
                # canonical-order PROCESS phase, immediately before the block
                # is yielded/persisted -- the same code point for serial and
                # parallel execution, so which member of a turn spills is
                # deterministic and flag-independent. Synthesized bodies
                # (deny/steer/interrupt compositions still carry the stale
                # permission_ask_user reason; ask_user_question results are
                # the user's answer) count toward the budget but are never
                # offloaded -- they are instructions, not bulk tool output.
                result_block = apply_turn_budget(
                    result_block,
                    session_id=tool_ctx.session_id,
                    tool=registry.get(tu.name) if registry is not None else None,
                    storage=storage,
                    budget=turn_budget,
                    offload_ok=(
                        log_entry.error_reason is None
                        and tu.name != "ask_user_question"
                    ),
                )

                # -- Commit staged file operations atomically before the result
                # is yielded when this is the reply's LAST call (stopall-a-fix2:
                # a Stop or gone page can end the pump right after it, and every
                # kept result must describe what is on disk) OR when the next
                # tool in the reply does not stage writes (editchain-b F2:
                # commands, reads and searches see what earlier file tools wrote,
                # while contiguous file tools still commit once together).
                # A failed commit replaces that result and ends the reply
                # (stopall-d, minor 3; editchain-b F4); a non-empty commit
                # replaces the sealed StagingArea via fresh_context.
                next_tu = next_by_id.get(tu.tool_use_id)
                if next_tu is None or is_flush_point(
                    tool_lookup.get(tu.name),
                    tu.input,
                    tool_lookup.get(next_tu.name),
                    next_tu.input,
                ):
                    tool_ctx, staged_failure = flush_staged(tool_ctx, _commit_staged)
                    if staged_failure is not None:
                        yield staged_failure
                        return
                yield result_block
                batch_tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": result_block.tool_use_id,
                    "content": result_block.content,
                    "is_error": result_block.is_error,
                })
        new_messages.append({
            "role": "user",
            "content": batch_tool_results,
        })

        current_config = dataclasses.replace(
            current_config, messages=tuple(new_messages),
        )
