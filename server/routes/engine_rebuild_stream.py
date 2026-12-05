"""
Engine Rebuild Route -- Stream Mode Orchestrator
================================================
Top-level orchestration for stream-mode Rebuild-engine requests.

Owns the async-to-sync SSE bridge (``run_sse_loop``) and the main route
entry point (``handle_stream``).  All request deserialization, SSE plumbing,
and chat persistence live in dedicated sub-modules:

- ``stream_request_parser`` -- request validation and AgentLoopConfig assembly
- ``sse_header_emitter``    -- HTTP/SSE header writes and error framing
- ``stream_persistence``    -- chat JSON persistence and handoff context resolution
- ``stream_parts``          -- the reply's content parts, their draft on disk, the
                               interrupt helpers and the final save

A request with ``continue_of`` (keypool-c1d) writes on a paused reply instead
of a new one: ``_stream`` claims it (``stream_parts.claim_continue``) before
the stream opens, ``run_sse_loop(resume=...)`` starts from its saved parts,
and however the request ends an unsaved claim goes back to paused.
"""

import asyncio
import functools
import logging
import os
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild.agent_loop import AgentLoopConfig
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild import tool_progress, turn_cancel
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.sse_format import (
    format_sse_event,
    format_sse_stream_end,
    format_sse_turn_saved,
)
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.stream_events import (
    ToolResultBlock, ToolUseBlock, TurnComplete, TurnError,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.web_search_delegate import (
    delegate_ctx_fields,
)
from server.engine_rebuild import task_runners
from server.routes.handler_utils import send_json_response
from server.routes.shared_state import state
from server.routes.stream_tool_keys import (  # noqa: F401 -- _ctx re-exported for callers
    _resolve_web_search_delegate, _resolve_web_search_delegate_ctx, vertex_tool_fields,
)
from server.routes.stream_request_parser import (
    parse_stream_request,
    _resolve_agent_config,
    _load_yolo_mode,  # noqa: F401 -- re-exported for callers
    _load_feature_flags,
    _resolve_yolo,
    _resolve_session_id,
    _seed_session_mode,
)
from server.routes.chat_history_writer import _persist_error_entry, refusal_status
from server.routes.engine_rebuild_turn import take_continue_hold, turn_scope
from server.routes.sse_header_emitter import open_sse_stream, write_sse_error
from server.routes.stream_limits import read_tool_ceiling
from server.routes.stream_request_continue import settle_stream_end, tool_steps_left
from server.routes.stream_turn_binding import bind_turn_key, pooled_dispatcher
from server.routes.stream_parts import (  # noqa: F401 -- the interrupt helpers re-exported for callers
    StreamParts, _apply_interrupt_marker, _pair_dangling_tool_use, claim_continue,
    error_answer, release_continue, reply_model_frame, reply_stop_reason, save_reply,
)
from server.routes.stream_persistence import _resolve_handoff_context

_log = logging.getLogger(__name__)


# ===================================================================
# Sprint 12.7 Failure-Persistence: error classification helpers
# ===================================================================
# Build an error_payload dict in the same shape the frontend ErrorHandler
# classifyError emits, so the persisted entry feeds the .eh-error-card
# renderer with no post-load translation. Schema fields:
#   code (str), status (int|None), message (str), severity (str),
#   retryable (bool), classified_at (str ISO-8601 UTC).
# Mirrors js/ui/error-handler.js:228-354 (classifyError) without copying
# its source; both ends derive the same conclusions from the same HTTP
# semantics independently.

# Map HTTP status -> (code, severity, retryable). Anything not listed
# falls through to UNKNOWN.
_HTTP_STATUS_CODES: dict[int, tuple[str, str, bool]] = {
    400: ("CLIENT_ERROR", "persistent", False),
    401: ("CLIENT_ERROR", "persistent", False),
    403: ("CLIENT_ERROR", "persistent", False),
    404: ("CLIENT_ERROR", "persistent", False),
    429: ("RATE_LIMIT", "transient", True),
    500: ("SERVER_ERROR", "transient", True),
    502: ("SERVER_ERROR", "transient", True),
    503: ("SERVER_ERROR", "transient", True),
    504: ("SERVER_ERROR", "transient", True),
}


def _extract_http_status(exc: BaseException) -> "int | None":
    """Best-effort HTTP status extraction from an upstream provider error.

    Provider SDKs surface status codes in different attribute names:
      - httpx.HTTPStatusError: response.status_code
      - anthropic / openai / google: status_code attribute
      - generic: parse first 3-digit token in str(exc) matching 4xx/5xx.
    """
    response = getattr(exc, "response", None)
    if response is not None:
        status = getattr(response, "status_code", None)
        if isinstance(status, int):
            return status
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    status = getattr(exc, "http_status", None)
    if isinstance(status, int):
        return status
    # Final fallback: look for a 3-digit 4xx/5xx token in the message.
    text = str(exc)
    for token in text.split():
        stripped = token.strip(".,:;()[]{}")
        if len(stripped) == 3 and stripped.isdigit():
            value = int(stripped)
            if 400 <= value <= 599:
                return value
    return None


def _classify_error_payload(exc: BaseException) -> dict:
    """Classify an upstream-provider exception into an error_payload dict
    matching the frontend classifyError schema. Sprint 12.7 Failure-
    Persistence.

    Handles two error-surface shapes the Rebuild engine emits:
      - ``TurnError`` instances yielded by agent_runner with code +
        message + retriable fields already classified by the provider
        stream (e.g. google_stream.py:496-525 maps SDK error classes
        into TurnError(code="client_error", retriable=...). When the
        TurnError carries an HTTP status (extractable from its message
        or chained __cause__), prefer that over the TurnError's
        coarse-grained code so the renderer surfaces the precise
        category (RATE_LIMIT for 429, etc.).
      - Generic ``Exception`` subclasses raised through the pipeline
        without TurnError translation (the backstop path).
    """
    message = str(exc) or exc.__class__.__name__
    status = _extract_http_status(exc)
    code = "UNKNOWN"
    severity = "persistent"
    retryable = False

    if isinstance(exc, TurnError):
        # The TurnError carries a coarse classification. Map it to the
        # frontend's error-code vocabulary so the renderer picks the
        # right title + icon. The retriable flag on the TurnError is
        # authoritative -- the per-provider stream already decided
        # whether the failure is worth retrying based on SDK signals.
        retryable = bool(exc.retriable)
        turn_code = (exc.code or "").lower()
        if turn_code == "client_error":
            code = "RATE_LIMIT" if status == 429 else "CLIENT_ERROR"
            severity = "transient" if status == 429 else "persistent"
        elif turn_code in ("server_error", "api_error"):
            code = "SERVER_ERROR"
            severity = "transient"
        elif turn_code in ("connection_error", "network_error"):
            code = "NETWORK_TIMEOUT"
            severity = "transient"
        elif turn_code in ("stream_disconnect", "stream_error"):
            code = "STREAM_DISCONNECT"
            severity = "transient"
        elif turn_code in ("max_tool_iterations", "dispatcher_exception",
                            "staging_commit_failed"):
            code = "CLIENT_ERROR"
            severity = "persistent"
        else:
            # Unrecognized TurnError code: fall through to status-based
            # classification if we have a status, otherwise leave UNKNOWN.
            if status is not None:
                mapping = _HTTP_STATUS_CODES.get(status)
                if mapping is not None:
                    code, severity, _retryable_from_status = mapping
                    # Preserve TurnError's retriable judgment.
    elif status is not None:
        mapping = _HTTP_STATUS_CODES.get(status)
        if mapping is not None:
            code, severity, retryable = mapping
        elif 500 <= status <= 599:
            code, severity, retryable = "SERVER_ERROR", "transient", True
        elif 400 <= status <= 499:
            code, severity, retryable = "CLIENT_ERROR", "persistent", False
    else:
        lowered = message.lower()
        if any(token in lowered for token in (
            "stream", "sse", "eventsource", "incomplete", "disconnect",
        )):
            code, severity, retryable = "STREAM_DISCONNECT", "transient", True
        elif any(token in lowered for token in (
            "timeout", "timed out", "network", "econnrefused", "err_connection",
        )):
            code, severity, retryable = "NETWORK_TIMEOUT", "transient", True
        elif any(token in lowered for token in ("json", "parse", "unexpected token")):
            code, severity, retryable = "PARSE_ERROR", "persistent", False

    return {
        "code": code,
        "status": status,
        "message": message,
        "severity": severity,
        "retryable": retryable,
        "classified_at": datetime.now(timezone.utc).isoformat(),
    }


# ===================================================================
# Async-to-sync SSE bridge
# ===================================================================

def run_sse_loop(
    handler,
    config: AgentLoopConfig,
    tool_ctx: ToolContext,
    dispatcher_fn,
    *,
    chat_path: "Path | None" = None,
    agent_name: str = "",
    agent_id: str = "",
    registry: "dict | None" = None,
    storage: "ToolResultStorage | None" = None,
    resume: "dict | None" = None,
    action_id: str = "",
) -> "tuple[list[dict], str, bool, bool]":
    """Bridge async agent session into synchronous SSE writes.

    Returns (parts, entry_id, client_disconnected, stopped).
      parts             -- accumulated content parts, in the chat content-part
                           schema (stream_parts)
      entry_id          -- stable message ID generated once at entry
      client_disconnected -- True if a BrokenPipe/ConnectionReset interrupted the stream
      stopped           -- True if an explicit /stop cancelled this turn
                           (interrupt-path-fix; stopall-a: the turn's own
                           ``turn_cancel`` token). Tracked SEPARATELY from
                           client_disconnected so the CAUSE (user Stop vs tab
                           close) stays distinguishable; the persisted
                           ``interrupted`` flag is their OR.

    Critical Pre-Condition (1): entry_id is generated ONCE here and never
    regenerated -- except where the answer read a steer message (phonesend-3):
    that entry is closed and the answer goes on under a new id, after the
    person's words.  The same ID is used for every intermediate upsert and the
    final finalize upsert in handle_stream, so the chat file has one entry per
    answer part (upsert semantics, not append semantics).

    ``resume`` (keypool-c1d): a Continue's claimed entry -- its id is the
    entry id, and the parts start from its saved ones (``StreamParts``).
    ``action_id``: the send this stream answers (its chat hold's id), so a
    Stop kept for that send before the stream began starts it cancelled.
    """
    # stopall-a: this turn's own cancel token (turn_cancel), keyed by the
    # session id the /stop route resolves too, begun FIRST and inside the try,
    # so every exit ends it. A fresh token per turn: a late Stop for an earlier
    # reply never ends this one (matched by the send's id, never by clock),
    # and this one ending never clears another reply's Stop. Tools run marked,
    # so a Stop waits for a running tool and keeps its result, and none starts
    # after it.
    token = loop = agen = acc = None
    try:
        token = turn_cancel.begin(tool_ctx.session_id, chat_path.name if chat_path else "",
                                  action_id)
        # Critical Pre-Condition (1): stable entry_id for the whole turn
        entry_id, _max_tools = _entry_and_tool_ceiling(resume)
        # The reply's parts and their draft on disk (stream_parts, keypool-c1a).
        acc = StreamParts(chat_path=chat_path, entry_id=entry_id, sender=agent_name,
                          target=agent_id, config=config, resume=resume)
        client_disconnected = stopped = False  # stopped: an explicit /stop halted the pump
        any_frame_sent = False  # True once at least one SSE frame reaches the client
        # modelname-b: the live bubble names the answering model from its first
        # frame; a Continue keeps the reply's saved model, so it sends none.
        if not resume and not token.cancelled:
            _start = reply_model_frame(config)
            try:
                if _start:
                    handler.wfile.write(_start.encode("utf-8"))
                    handler.wfile.flush()
            except OSError:   # a gone page: the first event's write says so
                pass
        loop = asyncio.new_event_loop()
        agen = run_agent_session(  # liveout B2: the turn's live-output hub rides the context
            config, tool_progress.with_hub(tool_ctx), turn_cancel.tool_guard(dispatcher_fn, token),
            max_tool_iterations=_max_tools, registry=registry, storage=storage,
        )
        event = error = None  # error: the TurnError the reply ended on (stopall-d-fix item 1)
        in_tools, live = False, True  # live: the page still takes live events (liveout B5)
        while True:
            # Interrupt-path-fix: a PUMP-level halt cuts the response off at
            # the last delivered token (a turn-boundary check would let it
            # stream to its natural end and still "save complete").
            event = _next_event(loop, agen, token, acc, in_tools=in_tools,
                                after_result=isinstance(event, ToolResultBlock))
            in_tools = _tool_phase(event, in_tools)
            if event is turn_cancel.STOPPED:
                stopped = True
                # keypool-c1c: a Stop while every key rests saves the reply
                # finished with the card (stopped by you); any other Stop is
                # today's interrupt. The card is drafted before the save.
                acc.stop_in_wait(getattr(config, "key_pool", None))
                break
            if event is turn_cancel.END:
                break
            if isinstance(event, tool_progress.LIVE_EVENTS):  # B5: shown, never saved; a failed
                live = live and tool_progress.write_live(handler.wfile, event)  # write stops them
                continue  # never the turn: the next non-live write ends it, as today
            if not acc.take(event):
                continue  # a steer seal: not wire
            if isinstance(event, TurnError):
                # Sprint 12.7 Failure-Persistence: agent_runner YIELDS
                # TurnError (it never raises it), so the failure is saved
                # here, before its frame is written (_persist_error).
                error = event
                _persist_error(chat_path, agent_name, agent_id, event, "yielded TurnError", resume)
            frame = format_sse_event(event)
            _trace_handoff(event, frame)
            try:
                handler.wfile.write(frame.encode("utf-8"))
                handler.wfile.flush()
                any_frame_sent = True
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                client_disconnected = True
                break
        _close_parts(acc, shown=any_frame_sent or not client_disconnected)
        settle_stream_end(acc, resume, clean=not (error or client_disconnected or stopped))
    except Exception as exc:  # the route saves and shows it; the draft answers every call
        if acc is not None:
            acc.parts = _pair_dangling_tool_use(acc.parts, error_answer(exc))
            acc.save_draft()
        raise
    finally:
        _close_turn(loop, agen, token)

    parts = _final_parts(acc.parts, client_disconnected or stopped, error)
    return parts, acc.entry_id, client_disconnected, stopped


def _next_event(loop, agen, token, acc: StreamParts, after_result: bool = False,
                in_tools: bool = False):
    """The pump's next event, or ``turn_cancel.STOPPED`` / ``END`` (stopall-a).

    The pull itself hears Stop (``turn_cancel.next_or_stop``): the turn's wait
    points end at once, anything else is cut within the grace, and a running
    tool is waited for. After Stop the pump takes only what answers a tool
    call the reply already made -- the result of a tool that ran is kept,
    a call that never ran is answered "not run" -- then ends; nothing else
    (no new model call, card or note) reaches the page. The token is read
    again AFTER the pull: an event that arrived inside the grace after Stop
    is cut too (stopall-a-fix item 5), never shown or saved.

    *after_result*: the event just taken was a tool result. When it answered
    the reply's last call, the runner's batch end comes next, and a failed
    write of the batch's files reports there: one more pull takes that error
    only (stopall-a-fix2), so a Stop in that instant never loses it.

    *in_tools*: the model's call is over and its tools run. A note, card or
    question the runner sends there after Stop is dropped and the pull goes on
    while a call is unanswered, so the batch reaches its answers -- its staged
    files written -- before the pump stops (stopall-d, minor 1). Each such
    pull is still cut after the grace unless a tool is running."""
    if token.cancelled and not _unanswered_tool_call(acc.parts):
        if not after_result:
            return turn_cancel.STOPPED
        event = loop.run_until_complete(turn_cancel.next_or_stop(agen, token))
        return event if isinstance(event, TurnError) else turn_cancel.STOPPED
    while True:
        event = loop.run_until_complete(turn_cancel.next_or_stop(agen, token))
        if event is turn_cancel.END:
            return turn_cancel.STOPPED if token.cancelled else event
        if not token.cancelled or isinstance(event, (ToolResultBlock, TurnError)):
            return event
        if event is turn_cancel.STOPPED or not in_tools:
            return turn_cancel.STOPPED


def _tool_phase(event, now: bool) -> bool:
    """True from a model call's end (``TurnComplete``) until the next call's
    first tool call (``ToolUseBlock``): the runner is answering the calls."""
    if isinstance(event, TurnComplete):
        return True
    return False if isinstance(event, ToolUseBlock) else now


def _unanswered_tool_call(parts: list) -> bool:
    answered = {p.get("tool_use_id") for p in parts if p.get("type") == "tool_result"}
    return any(p.get("type") == "tool_use" and p.get("id") not in answered for p in parts)


def _close_turn(loop, agen, token) -> None:
    """Close the agent session, then the loop, then end the turn's token.
    aclose() drives GeneratorExit down the chain (every layer closes what it
    iterates, stopall-a item 10) to the provider stream's own close; whether
    each bridge cancels the upstream request is job stopall-c.

    Any of the three may be None (a raise before it was made). The loop's
    close and the turn's end run on EVERY exit, a BaseException included; a
    CancelledError out of a closing generator is part of the close, so the
    reply is still saved."""
    try:
        if loop is not None:
            steps = ([agen.aclose] if agen is not None else []) + [loop.shutdown_asyncgens]
            for step in steps:
                try:
                    loop.run_until_complete(step())
                except (Exception, asyncio.CancelledError):
                    pass
    finally:
        if loop is not None:
            loop.close()
        if token is not None:
            turn_cancel.end(token)


def _trace_handoff(event, frame: str) -> None:
    """PII scrub (Cluster 8 V2): a HandoffEvent frame is traced with its
    structured metadata only -- the SSE body can carry the person's text,
    tool-call payloads or pasted secrets, so it never reaches WARNING-level
    ops channels. Byte length is enough for correlation."""
    if type(event).__name__ == "HandoffEvent":
        _log.debug(
            "[HANDOFF_TRACE sse] emitting HandoffEvent frame "
            "frame_type=HandoffEvent byte_length=%d",
            len(frame),
        )


def _entry_and_tool_ceiling(resume: "dict | None") -> "tuple[str, int]":
    """The reply's entry id and the turn's tool ceiling (feature_flags.
    agentic_max_ticks; stream_limits). A Continue (keypool-c1d) writes on its
    claimed entry, and the tool steps that reply already took count toward
    the ceiling (keypool-c1f fold 8): ``tool_steps_left``, the one calculation."""
    if not resume:
        return f"msg_{uuid.uuid4().hex[:12]}", read_tool_ceiling(state.relay_dir)
    return resume["id"], tool_steps_left(resume.get("content") or [])


def _close_parts(acc: StreamParts, *, shown: bool) -> None:
    """Flush the last block only when a frame reached the page or the loop
    ended normally (``shown``) -- content never acknowledged is not saved
    (Critical Pre-Condition (3)). keypool-c1d: a Continue that wrote or showed
    nothing new goes back to paused, card and all (``end_continue``)."""
    if shown:
        acc.finish()
    acc.end_continue(shown=shown)


def _final_parts(parts: list, ended_early: bool, error=None) -> list:
    """Interrupt-path-fix: the interrupt OUTCOME (a tab close or an explicit
    Stop, ``ended_early``) drives the indicator, never the presence of text;
    a reply that ended on the keys-paused card is finished (keypool-c1c).
    Task 3 first -- pair any dangling tool_use so history stays well-formed --
    then Task 2, the [interrupted] indicator as the trailing part. A reply that
    ended on a TurnError (*error*) answers each call it left with what happened
    (``error_answer``) first -- an error alone adds no marker (stopall-d-fix)."""
    if error is not None:
        parts = _pair_dangling_tool_use(parts, error_answer(error))
    if ended_early and reply_stop_reason(parts) is None:
        return _apply_interrupt_marker(_pair_dangling_tool_use(parts))
    return parts


def _persist_error(chat_path: "Path | None", agent_name: str, agent_id: str, failure,
                   what: str, resume: "dict | None" = None) -> None:
    """Sprint 12.7 Failure-Persistence: save a failure (a yielded TurnError or
    a raised exception) as a role='error' chat entry, so the page's
    post-error rebuild re-mounts the .eh-error-card from JSON across reloads
    and restarts. The chat-history loader filters role='error' out of model
    context (LA verbatim 2026-05-22: "user visual ONLY"). The entry is
    APPENDED, never overwriting a partial reply (its tool_use parts stay
    wired for revert). A failure to save is logged, never raised. A failed
    Continue (``resume``, keypool-c1f-fix minor 9) replaces the reply's
    earlier Continue notice, so one reply keeps one notice."""
    if chat_path is None:
        return
    try:
        _persist_error_entry(chat_path=chat_path, sender=agent_name, target=agent_id,
                             error_payload=_classify_error_payload(failure),
                             replaces_after=(resume or {}).get("id") or "")
    except Exception:
        _log.error("Failed to persist role='error' entry for %s", what, exc_info=True)


# ===================================================================
# Top-level stream handler
# ===================================================================

def handle_stream(handler, data: dict) -> bool:
    """Stream-mode handler. However the stream ends, the chat's one-answer
    hold is released and every page told (engine_rebuild_turn). A Continue
    takes that hold itself, or is refused while the chat is answering."""
    data, refused = take_continue_hold(handler, data)
    if refused:
        return True
    with turn_scope(handler, data):
        return _stream(handler, data)


def _stream(handler, data: dict) -> bool:
    """Parse, claim a Continue's paused reply, then stream and persist.

    keypool-c1d: the claim is the locked check-and-mark (a second Continue,
    on another device too, is refused with 409 -- the parser's read-only
    check answers the same, one table: ``refusal_status``, keypool-c1f fold
    4); the Continue's question is
    the one that reply answers (plan check fold 8). However the request
    ends, a claim its final save did not settle goes back to paused."""
    config, api_key, err = parse_stream_request(data)
    if err is not None:
        send_json_response(handler, err, status=refusal_status(err))   # c1f fold 4: one table
        return True
    if not data.get("continue_of"):
        return _stream_parsed(handler, data, config, api_key, None)
    chat_path = Path(state.chats_dir) / data.get("chat", "default.json") if state.chats_dir else None
    claim, refusal = claim_continue(chat_path, data.get("continue_of"), data.get("agent_id", ""),
                                    config.key_pool)
    if refusal is not None:
        send_json_response(handler, refusal, status=refusal_status(refusal))
        return True
    try:
        return _stream_parsed(handler, dict(data, message=claim["question"]), config, api_key,
                              claim["entry"])
    finally:
        release_continue(chat_path, claim["entry"]["id"])


def _stream_parsed(handler, data: dict, config, api_key, resume: "dict | None") -> bool:
    """Compile, stream SSE events, persist (``resume``: a Continue's entry)."""

    # Attach handoff-dispatch context so agent_loop can evaluate [!slug]
    # directives in-process and emit a `handoff` SSE frame on the same
    # stream.  Replaces the cross-engine bridge that previously drove
    # handoffs through the Stable-engine relay trigger endpoint.
    source_slug, session, agent_manager = _resolve_handoff_context(
        data, _resolve_agent_config(data)
    )
    # The send's key rides the TurnContext into every bridge; a pooled send is
    # bound to its pool's current key and project (stream_turn_binding).
    config = bind_turn_key(replace(config, source_slug=source_slug, session=session,
                                   agent_manager=agent_manager), api_key)

    # -- Build dispatcher context for live tool execution (Sprint 3L-delta)
    _get_root = state.get_active_project_root
    working_dir = _get_root() if callable(_get_root) else (
        state.active_project_root or os.getcwd()
    )

    session_perm_config = SessionPermConfig(
        working_dir=working_dir,
        yolo_mode=_resolve_yolo(data),   # payload first, as parse_stream_request
        user_turn_text=data.get("message") or "",
    )
    # C2 Slice E2b go-live: seed the live mode broker AND thread the canonical mode into the
    # execution-side registry so AXIS-1 availability gates by the user's selected mode. With the
    # frontend force-stamp removed, yolo_mode now defaults False (unless the operator set the
    # config escape-hatch), so apply_yolo takes the mode-aware approval path (AXIS-2).
    seeded_mode = _seed_session_mode(data)
    permission_engine = PermissionEngine(session_perm_config)
    registry = build_session_registry(
        session_perm_config,
        output_schema=None,
        is_noninteractive=False,
        mode=seeded_mode,
    )
    # Resolve session_id before wiring the task runner so the per-session
    # registry can be obtained by the same key the tools will use at execution
    # time.  The expression mirrors what ToolContext binds below; extracting it
    # here avoids calling _resolve_session_id twice.
    _session_id = config.session_id or _resolve_session_id(data)
    # T1-c: auto-grant the paths the user pointed at in THIS turn (spec sec.6.2)
    # as session-scope grants. User-authored reach -- visible to the do-time gate,
    # the active-grants indicator (T1-e), and any follow-up turn's engine.
    permission_engine.seed_pointed_grants(_session_id)
    # toolsfirst S3: the agent-task runner and the chat's todo reminder (task_runners).
    task_runners.wire_session(_session_id, data.get("chat", "default.json"), state.chats_dir)
    storage = ToolResultStorage(
        storage_root=Path(state.relay_dir or "./relay") / "tool_results",
    )
    # Slice A (delegated web search): when the ACTIVE model is web-INCAPABLE and a
    # valid GLOBAL delegate is configured, thread the delegate agent's model +
    # credential into the tool context. WebSearchTool.execute consults these only
    # on its no-native-handler branch; a capable model ignores them AND skips the
    # resolve (incapable-only short-circuit, ADR-029).
    # F1 CAPABILITY FIX (2026-06-13, supersedes interim crash-guard a6e9e43): web
    # search is NOT relay-gated -- the delegate is a GLOBAL setting (ADR-026), so it
    # must resolve via the GLOBAL agent manager, NOT the handoff-context one
    # (``agent_manager`` here, which is None on relay-off / no-slug). _resolve_web_
    # search_delegate_ctx owns that global lookup (with a safe fallback to the handoff
    # manager only if the global accessor is unwired, and never raises). The [!slug]
    # handoff threading (config.agent_manager, bound above) is deliberately untouched.
    _delegate, _active_capable = _resolve_web_search_delegate(
        agent_manager,                      # handoff-context manager (fallback only)
        data.get("agent_id", ""),
        config.model_config.model_id,
    )
    _delegate_model, _delegate_key = delegate_ctx_fields(_delegate, _active_capable)
    tool_ctx = ToolContext(
        session_id=_session_id,
        agent_id=data.get("agent_id", ""),
        working_dir=working_dir,
        staging_area=StagingArea(working_dir),
        enabled_features=_load_feature_flags(),
        api_key=config.api_key,  # the bound key: the pool's current one on a pooled send
        model=config.model_config.model_id,  # roster API model name; distinct from agent_id slug
        web_search_delegate_model=_delegate_model,
        web_search_delegate_api_key=_delegate_key,
        result_storage=storage,  # read-back handle for result_fetch (same store the dispatcher offloads into)
        **vertex_tool_fields(config, _delegate, _active_capable),  # argonglobal: project paired with each key
        makeup_agent_id=config.compilation_config.makeup_agent_id,  # aimakeup C1: the prompt's owner
    )
    dispatcher_fn = pooled_dispatcher(functools.partial(
        dispatch_tool_use,
        registry=registry,
        permission_engine=permission_engine,
        storage=storage,
    ), config.key_pool)

    _chat_filename, _chat_path, _agent_id_str, _agent_name = _chat_target(data)
    content_parts: list[dict] = []
    stream_entry_id: str = ""
    ended_early = False
    try:
        open_sse_stream(handler, config.mention_notes)  # headers, then mention notes
        content_parts, stream_entry_id, gone, stopped = run_sse_loop(
            handler, config, tool_ctx, dispatcher_fn,
            chat_path=_chat_path,
            agent_name=_agent_name,
            agent_id=_agent_id_str,
            registry=registry,
            storage=storage,
            resume=resume,
            action_id=data.get("action_id") or "",
        )
        ended_early = gone or stopped
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as exc:
        _log.warning("Client disconnected during rebuild stream: %s", exc)
    except Exception as exc:
        _log.exception("Unhandled error in rebuild stream")
        write_sse_error(handler, str(exc))
        _persist_error(_chat_path, _agent_name, _agent_id_str, exc, "a stream error", resume)
    entry = save_reply(_chat_path, stream_entry_id, _agent_name, _agent_id_str, content_parts,
                       ended_early)
    _write_terminal_frames(handler, entry and {"turn_id": entry["turn_id"], "chat": _chat_filename,
                                               "msg_id": stream_entry_id})
    return True


def _chat_target(data: dict) -> "tuple[str, Path | None, str, str]":
    """The chat file name, its path (None when no chats folder is set: the
    loop then skips per-flush upserts), the agent id and its display name."""
    chat_filename = data.get("chat", "default.json")
    chat_path = Path(state.chats_dir) / chat_filename if state.chats_dir else None
    agent_id = data.get("agent_id", "")
    return chat_filename, chat_path, agent_id, (_resolve_agent_config(data) or {}).get("name", agent_id)


def _write_terminal_frames(handler, persist_meta: "dict | None") -> None:
    """The turn-saved frame (when the final save landed) and the stream end.
    The final save (stream_parts.save_reply) seals the entry the incremental
    upserts wrote -- completed, or interrupted on an explicit Stop or a client
    disconnect; finished on the keys-paused card (keypool-c1c); never
    re-appended after a concurrent revert (allow_create=False)."""
    try:
        if persist_meta:
            handler.wfile.write(format_sse_turn_saved(persist_meta).encode("utf-8"))
            handler.wfile.flush()
        handler.wfile.write(format_sse_stream_end().encode("utf-8"))
        handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as exc:
        _log.warning("Client disconnected before terminal SSE frames: %s", exc)
