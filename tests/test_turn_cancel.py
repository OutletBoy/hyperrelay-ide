"""stopall-a: Stop cancels the TURN, wherever the turn is waiting.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
(items 1, 2, 4, 5, 7, 8, 10 and the plan check folds). Every test drives the
real module, route, pump (``run_sse_loop``) or runner over fakes: no network,
no key. A test that could hang on a regression runs its pump in a watchdog
thread and fails at its time limit instead.
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import io
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from server.engine_rebuild import (
    api_client, first_word_watch, key_pool_stream as kps, question_broker, stop_broker,
    turn_cancel,
)
from server.engine_rebuild.stream_events import (
    ProviderWaiting, TextDelta, ToolResultBlock, ToolUseBlock, TurnError,
)

PREFIX = "tc-"

#: How long a heard Stop may take, counted from the press. It proves "no hang"
#: only: every wait these tests stop lasts 10 s or more when Stop is not heard,
#: and a machine running other suites can take seconds to schedule the wake.
HEARD_S = 5.0


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    for token in list(turn_cancel._by_id.values()):
        if token.chat_id.startswith(PREFIX):
            turn_cancel.end(token)
    for chat in [c for c in turn_cancel._pending if c.startswith(PREFIX)]:
        turn_cancel.clear_pending(chat)
    for action in [a for a, f in turn_cancel._stopped_sends.items() if not f or f.startswith(PREFIX)]:
        turn_cancel.drop_pending(action)


class _Later(threading.Timer):
    """``fn(*args)`` after *seconds* on its own thread, as a person's press.
    ``at`` is when it truly ran: a busy machine fires a timer late, so a time
    bound is counted from ``at`` (``since``), never from when it was set."""

    def __init__(self, seconds, fn, args):
        super().__init__(seconds, self._fire, args=(fn, args))
        self.daemon = True
        self.at = None

    def _fire(self, fn, args):
        self.at = time.monotonic()
        fn(*args)

    def since(self) -> float:
        assert self.at is not None, "Stop was pressed"
        return time.monotonic() - self.at


def _later(seconds, fn, *args):
    timer = _Later(seconds, fn, args)
    timer.start()
    return timer


def _in_thread(fn, limit):
    """Run fn() in a daemon thread; (finished, result, seconds)."""
    box: dict = {}
    context = contextvars.copy_context()      # as the caller's thread: turn_scope's collector

    def run():
        box["result"] = context.run(fn)

    began = time.monotonic()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(limit)
    return not worker.is_alive(), box.get("result"), time.monotonic() - began


# =============================================================================
# 1. The registry: one token per turn
# =============================================================================

def test_each_turn_gets_a_fresh_token_and_stop_cancels_every_live_turn_of_that_chat_only():
    reply, hop = turn_cancel.begin("tc-chat"), turn_cancel.begin("tc-chat")
    other = turn_cancel.begin("tc-other")
    assert reply.turn_id != hop.turn_id
    assert sorted(turn_cancel.cancel_chat("tc-chat")) == sorted([reply.turn_id, hop.turn_id])
    assert reply.cancelled and hop.cancelled
    assert not other.cancelled, "never cancels another chat"


def test_one_turn_ending_never_clears_another_turns_stop():
    reply, hop = turn_cancel.begin("tc-two"), turn_cancel.begin("tc-two")
    turn_cancel.cancel_chat("tc-two")
    turn_cancel.end(reply)
    assert hop.cancelled and stop_broker.is_stopped("tc-two")
    assert turn_cancel.live_turns("tc-two") == [hop.turn_id]


def test_stop_twice_or_after_the_turn_ended_cancels_nothing_and_says_so():
    token = turn_cancel.begin("tc-twice")
    assert turn_cancel.cancel_chat("tc-twice") == [token.turn_id]
    assert turn_cancel.cancel_chat("tc-twice") == [], "a second Stop cancels nothing"
    turn_cancel.end(token)
    assert turn_cancel.cancel_chat("tc-twice") == [], "nothing running"
    turn_cancel.end(token)                                   # ending twice: harmless


def test_a_late_stop_never_ends_the_next_turn():
    old = turn_cancel.begin("tc-late")
    turn_cancel.end(old)
    stop_broker.set_stop("tc-late")                          # the late Stop: no turn running
    assert stop_broker.is_stopped("tc-late"), "the shim keeps the old meaning without a turn"
    new = turn_cancel.begin("tc-late")
    assert not new.cancelled and not stop_broker.is_stopped("tc-late"), (
        "a new turn never inherits an old Stop")
    turn_cancel.end(new)
    assert not stop_broker.is_stopped("tc-late"), "the new turn spent the pending Stop"


def test_cancel_turn_cancels_only_that_turn():
    a, b = turn_cancel.begin("tc-one"), turn_cancel.begin("tc-one")
    assert turn_cancel.cancel_turn(a.turn_id) is True
    assert a.cancelled and not b.cancelled
    assert turn_cancel.cancel_turn(a.turn_id) is False
    assert turn_cancel.cancel_turn("turn_unknown") is False


def test_the_code_of_a_turn_reads_its_own_token_not_the_chats_newest():
    older = turn_cancel.begin("tc-ctx")                     # this context's turn
    newer = contextvars.copy_context().run(turn_cancel.begin, "tc-ctx")
    turn_cancel.cancel_turn(older.turn_id)
    assert stop_broker.is_stopped("tc-ctx") is True, "the turn this code runs in"
    assert contextvars.Context().run(stop_broker.is_stopped, "tc-ctx") is False, (
        "code outside any turn reads the chat's newest live turn")
    assert turn_cancel.current("tc-ctx") is older and not newer.cancelled


def test_a_cancel_from_another_thread_wakes_an_async_waiter_at_once():
    token = turn_cancel.begin("tc-wake")

    async def wait():
        waiter = token.waiter()
        press = _later(0.1, token.cancel)
        await asyncio.wait_for(waiter, 30)
        return press.since()

    assert asyncio.run(wait()) < HEARD_S
    assert token._waiters == [], "a woken waiter is forgotten"


def test_a_waiter_taken_after_the_cancel_is_already_done():
    token = turn_cancel.begin("tc-done")
    token.cancel()

    async def take():
        return token.waiter().done()

    assert asyncio.run(take()) is True


def test_shim_pending_flag_and_clear_stop_never_uncancels_a_live_turn():
    stop_broker.set_stop("tc-shim")
    assert stop_broker.is_stopped("tc-shim")
    stop_broker.clear_stop("tc-shim")
    assert not stop_broker.is_stopped("tc-shim")
    token = turn_cancel.begin("tc-shim")
    assert stop_broker.set_stop("tc-shim") == [token.turn_id]
    stop_broker.clear_stop("tc-shim")
    assert token.cancelled and stop_broker.is_stopped("tc-shim")


def test_the_registry_is_memory_only_a_stop_with_nothing_registered_finds_nothing():
    assert turn_cancel.cancel_chat("tc-after-restart") == []
    assert turn_cancel.live_turns("tc-after-restart") == []


# =============================================================================
# 7, 8. The /stop route
# =============================================================================

class _Handler:
    def __init__(self, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *args, **kwargs):
        pass

    def end_headers(self):
        pass

    def answer(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _stop(body):
    from server.routes import engine_rebuild
    handler = _Handler(body)
    assert engine_rebuild._post_stop(handler) is True
    return handler


def test_the_stop_route_answers_the_turn_ids_it_cancelled():
    a, b = turn_cancel.begin("tc-route"), turn_cancel.begin("tc-route")
    handler = _stop({"session_id": "tc-route"})
    assert handler.status == 200
    assert handler.answer()["stopped"] is True
    assert sorted(handler.answer()["turns"]) == sorted([a.turn_id, b.turn_id])
    assert a.cancelled and b.cancelled
    again = _stop({"session_id": "tc-route"})
    assert again.answer() == {"stopped": True, "turns": []}, "Stop twice: nothing cancelled"


def test_the_stop_route_with_no_stream_id_stops_the_chat_by_its_chat_name():
    """Plan item 8: the phone or a reloaded page sends the chat, never a stream id."""
    from server.routes.stream_request_parser import _resolve_session_id
    body = {"chat": "tc-phone.json", "agent_id": "claude"}
    token = turn_cancel.begin(_resolve_session_id(body))
    try:
        handler = _stop(body)
        assert handler.answer()["turns"] == [token.turn_id] and token.cancelled
    finally:
        turn_cancel.end(token)


def test_the_stop_route_for_an_unknown_chat_says_nothing_is_running():
    handler = _stop({"session_id": "tc-nobody-here"})
    assert handler.status == 200 and handler.answer() == {"stopped": True, "turns": []}


@pytest.mark.parametrize("body", [{}, {"session_id": ""}, {"chat": ""}, {"chat": 5},
                                  {"session_id": ["x"]}, [], "tc-x"])
def test_the_stop_route_with_no_chat_is_a_400_and_cancels_nothing(body):
    bystander = turn_cancel.begin("tc-bystander")
    handler = _stop(body)
    assert handler.status == 400
    assert not bystander.cancelled


def test_the_stop_route_with_a_broken_body_is_a_400_never_a_crash():
    handler = _stop(b"{not json")
    assert handler.status == 400


# =============================================================================
# 4. Questions and approvals
# =============================================================================

def _ask(session, *, timeout=question_broker._UNSET, stop_by=None, at=0.1):
    """Open a question in a turn of *session*, Stop it with *stop_by* after
    *at* seconds; (answer, seconds from the press to the answer)."""
    token = turn_cancel.begin(session)
    question_broker.resolve_timeout("question")   # its first call loads its module (~1 s)

    async def run():
        question_broker.register_question(session)
        press = _later(at, stop_by or turn_cancel.cancel_chat, session)
        if timeout is question_broker._UNSET:
            answer = await question_broker.wait_for_answer(session)
        else:
            answer = await question_broker.wait_for_answer(session, timeout=timeout)
        return answer, press.since()

    try:
        return asyncio.run(asyncio.wait_for(run(), 30))
    finally:
        turn_cancel.end(token)


def test_stop_closes_an_open_question_at_once_with_the_default_time_limit():
    answer, took = _ask("tc-q1")
    assert answer == {"cancelled": True, "reason": "stopped"} and took < HEARD_S


def test_stop_closes_an_open_question_at_once_with_no_time_limit():
    answer, took = _ask("tc-q2", timeout=None)
    assert answer["reason"] == "stopped" and took < HEARD_S


def test_the_stop_route_closes_the_open_question():
    answer, took = _ask("tc-q3", timeout=None,
                        stop_by=lambda s: _stop({"session_id": s}))
    assert answer["reason"] == "stopped" and took < HEARD_S
    assert "tc-q3" not in question_broker._pending


def test_a_question_answered_before_stop_keeps_its_answer_and_its_timeout_still_works():
    token = turn_cancel.begin("tc-q4")

    async def answered():
        question_broker.register_question("tc-q4")
        _later(0.05, question_broker.resolve_answer, "tc-q4", {"answers": {"Q": "A"}})
        return await question_broker.wait_for_answer("tc-q4", timeout=30)

    async def timed_out():
        question_broker.register_question("tc-q4")
        return await question_broker.wait_for_answer("tc-q4", timeout=0.05)

    assert asyncio.run(answered()) == {"answers": {"Q": "A"}}
    assert asyncio.run(timed_out()) == {"cancelled": True, "reason": "timeout"}
    assert not token.cancelled


def test_a_question_stopped_reads_as_interrupted_never_continue_without_input():
    block = ToolResultBlock(tool_use_id="toolu_q", content=json.dumps(
        {"kind": "user_question", "questions": [{"question": "Which?"}]}))
    token = turn_cancel.begin("tc-q5")

    async def run():
        event = question_broker.open_question("tc-q5", block)
        _later(0.05, turn_cancel.cancel_chat, "tc-q5")
        return event, await question_broker.answer_block("tc-q5", block)

    event, result = asyncio.run(asyncio.wait_for(run(), 30))
    assert event.questions == [{"question": "Which?"}]
    assert result.is_error is True and result.content == turn_cancel.QUESTION_STOPPED
    assert "Continue without" not in result.content
    assert token.cancelled
    timeout_text = question_broker.answer_text({"cancelled": True, "reason": "timeout"})
    assert "Continue without the requested input" in timeout_text, "the timeout keeps its words"


def test_the_stop_route_resolves_the_open_approval_as_cancel():
    from server.engine_rebuild import approval_broker as ab

    async def run():
        fut = ab.register_approval("tc-ap")
        _stop({"session_id": "tc-ap"})
        await asyncio.sleep(0)
        return fut.result()

    assert asyncio.run(run())["action"] == "cancel"


# =============================================================================
# 2. Every wait point hears the token
# =============================================================================

def test_the_turn_sleep_ends_at_once_on_stop_and_runs_out_without_one():
    token = turn_cancel.begin("tc-sleep")

    async def nap(seconds):
        began = time.monotonic()
        stopped = await turn_cancel.sleep(seconds, "tc-sleep")
        return stopped, time.monotonic() - began

    assert asyncio.run(nap(0.05))[0] is False
    press = _later(0.1, token.cancel)
    stopped, _took = asyncio.run(nap(60))
    assert stopped is True and press.since() < HEARD_S


def _ctx(session):
    return SimpleNamespace(session_id=session, model_config=SimpleNamespace(provider="google"),
                           key_pool=None)


def test_stop_during_a_retry_pause_ends_it_at_once_and_sends_no_further_attempt(monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 30.0)
    calls, presses = [], []
    token = turn_cancel.begin("tc-retry")

    async def failing(_ctx_):
        calls.append(time.monotonic())
        if not presses:                     # Stop while the pause after this attempt runs
            presses.append(_later(0.1, token.cancel))
        raise TurnError("server_error", "503 overloaded", retriable=True)
        yield  # pragma: no cover -- an async generator

    async def run():
        return [e async for e in api_client._retry_on_transient(failing, _ctx("tc-retry"))]

    events = asyncio.run(asyncio.wait_for(run(), 20))
    assert presses[0].since() < HEARD_S
    assert len(calls) == 1, "no attempt after Stop"
    assert not [e for e in events if isinstance(e, TurnError)], "a Stop is not an error"


def test_stop_during_the_first_word_wait_is_heard_at_once_not_at_the_next_tick():
    closed, presses = [], []
    token = turn_cancel.begin("tc-first")

    async def silent(_ctx_):
        presses.append(_later(0.1, token.cancel))      # Stop while the provider is silent
        try:
            await asyncio.sleep(60)
            yield TextDelta(text="never")
        finally:
            closed.append(True)

    async def run():
        watch = first_word_watch.watch(silent, _ctx("tc-first"), tick=30.0, notice_after=60.0)
        return [e async for e in watch]

    events = asyncio.run(asyncio.wait_for(run(), 20))
    assert presses[0].since() < HEARD_S
    assert [type(e) for e in events] == [ProviderWaiting] and closed == [True]


def test_stop_during_a_key_pool_rest_is_heard_at_once(tmp_path, monkeypatch):
    from server.engine_rebuild import google_stream
    from server.engine_rebuild.key_pool_state import KeyPoolState
    from test_keypool_stream import Provider, _ctx as pool_ctx, _k, _pool, _rate
    monkeypatch.setattr(kps, "WAIT_TICK_S", 30.0)
    provider = Provider(**{_k(1): [_rate(retry_after=600)]})
    monkeypatch.setattr(google_stream, "stream_google", provider)
    handle = kps.KeyPoolHandle(_pool(1), KeyPoolState(str(tmp_path)))
    context = pool_ctx(handle, session="tc-pool")
    token = turn_cancel.begin("tc-pool")

    presses: list = []

    async def run():
        events = []
        async for event in api_client.stream_api_call(context):
            events.append(event)
            if type(event).__name__ == "KeyWaiting" and not presses:   # the rest is shown
                presses.append(_later(0.1, token.cancel))
        return events

    events = asyncio.run(asyncio.wait_for(run(), 40))
    assert presses and presses[0].since() < HEARD_S
    assert provider.keys() == [_k(1)], "no request after Stop"
    assert any(type(e).__name__ == "KeyWaiting" for e in events)


# =============================================================================
# The pump (run_sse_loop) and the runner
# =============================================================================

MODEL = "claude-opus-5-5"


def _chat(tmp_path: Path, name: str = "chat.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "the ask"}]),
                    encoding="utf-8")
    return path


def _runner_config(tmp_path, session):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.workload import WorkloadKind
    cc = PromptCompilationConfig(
        agent_name="Claude", agent_id="claude-agent", provider="anthropic", model=MODEL,
        project_root=str(tmp_path), relay_dir=str(tmp_path), enabled_tools=(), session_context={},
    )
    return AgentLoopConfig(
        compilation_config=cc, model_config=get_model_config(MODEL),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        effort_level=EffortLevel.HIGH, workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "the ask"},),
        enabled_tools=(), session_id=session, api_key="fixture-key",
    )


def _usage():
    from server.engine_rebuild.stream_events import InputTokensUsed, OutputTokensUsed
    return [InputTokensUsed(tokens=10), OutputTokensUsed(tokens=3)]


def _real_pump(tmp_path, monkeypatch, session, calls, dispatch, *, limit=30.0,
               on_frame=None, action_id="", chat_name="chat.json", stop_on=None,
               stop_in_setup=False, staging=False):
    """The real pump over the real runner, agent loop and turn handler; the
    model is ``calls`` (a list per model call; an item that is a float waits
    that long first; ``UNTIL_STOPPED`` waits for the person's Stop). Returns
    (finished, (parts, stopped, frames), seconds, sent). ``limit`` only bounds a
    hang: every wait these tests cut lasts 60 s when Stop is not heard.

    ``stop_on``: the person presses Stop 0.1 s after the first frame holding
    that text is shown -- bound to what the page sees, never to a clock that
    a cold first turn (seconds of setup in a fresh process) can outrun; the
    seconds are then counted from the press.
    ``stop_in_setup``: Stop is pressed as the turn's prompt setup begins --
    before any frame of the reply -- and the setup then holds on (synchronous
    work, a cold server) until the pump has finished, so a pump that waited
    for the setup never finishes; the seconds are counted from the press
    (stopall-a-fix2 item 2).
    ``staging``: the tools get a REAL ``StagingArea`` on *tmp_path*."""
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.engine_rebuild.tool_base import ToolContext
    from server.routes.engine_rebuild_stream import run_sse_loop
    sent: list = []

    async def fake_stream(ctx):
        sent.append(copy.deepcopy(ctx.messages))
        script = calls[len(sent) - 1] if len(sent) <= len(calls) else [TextDelta(text="done")]
        for item in [*script, *_usage()]:
            if item is UNTIL_STOPPED:
                await _until_stopped(session)
                continue
            if isinstance(item, float):
                await asyncio.sleep(item)
                continue
            yield item

    monkeypatch.setattr(agent_runner, "run_agent_loop",
                        lambda cfg: real_loop(cfg, stream_fn=fake_stream))
    handler = MagicMock()
    frames: list[str] = []
    pressed: list = []

    def press():
        pressed.append(time.monotonic())
        stop_broker.set_stop(session)

    def write(raw):
        frames.append(raw.decode("utf-8"))
        if on_frame is not None:
            on_frame(frames[-1])
        if stop_on is not None and stop_on in frames[-1] and not pressed:
            pressed.append(None)
            _later(0.1, press)

    handler.wfile.write = write
    from server.engine_rebuild.staging import StagingArea
    tool_ctx = ToolContext(session_id=session, agent_id="claude-agent",
                           working_dir=str(tmp_path),
                           staging_area=StagingArea(tmp_path) if staging else None)
    chat = _chat(tmp_path, chat_name)
    setup_held = threading.Event()
    if stop_in_setup:
        from server.engine_rebuild import agent_loop
        real_assemble = agent_loop.assemble

        def assemble_with_a_press(cfg):
            if not pressed:
                pressed.extend([None, time.monotonic()])
                threading.Thread(target=stop_broker.set_stop, args=(session,), daemon=True).start()
                setup_held.wait(60)                     # the rest of a cold setup
            return real_assemble(cfg)

        monkeypatch.setattr(agent_loop, "assemble", assemble_with_a_press)

    def go():
        parts, _id, _gone, stopped = run_sse_loop(
            handler, _runner_config(tmp_path, session), tool_ctx, dispatch,
            chat_path=chat, agent_name="Claude", agent_id="claude-agent", action_id=action_id)
        return parts, stopped, frames

    finished, result, took = _in_thread(go, limit)
    setup_held.set()
    if stop_on is not None or stop_in_setup:
        assert len(pressed) == 2, "Stop was pressed"
        took = time.monotonic() - pressed[1] if finished else took
    return finished, result, took, sent


#: A model-call item: the provider waits here until the person's Stop.
UNTIL_STOPPED = object()


async def _until_stopped(session):
    end = time.monotonic() + 30
    while not stop_broker.is_stopped(session):
        assert time.monotonic() < end, "Stop was never pressed"
        await asyncio.sleep(0.01)


def _stop_while_it_runs(session):
    """The person presses Stop while this tool runs (from its own thread, as the
    route does), and the tool goes on until the press has landed -- bound to
    the tool having started, never to a clock."""
    pressed = threading.Event()

    def press():
        stop_broker.set_stop(session)
        pressed.set()

    threading.Thread(target=press, daemon=True).start()
    assert pressed.wait(30), "the press never landed"


def _tu(tool_id, name="bash"):
    return ToolUseBlock(tool_use_id=tool_id, name=name, input={"command": "echo hi"})


def _ran_dispatch(ran, *, stop_while_running=False):
    """*stop_while_running*: the first call is a tool running in a thread when
    the person presses Stop (``_stop_while_it_runs``)."""
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def dispatch(tu, ctx, *, approved_ids=None):
        if stop_while_running and not ran:
            await asyncio.to_thread(_stop_while_it_runs, ctx.session_id)
        ran.append(tu.tool_use_id)
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="ran %s" % tu.tool_use_id),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    return dispatch


def _results(parts):
    return {p["tool_use_id"]: p["content"] for p in parts if p["type"] == "tool_result"}


def test_stop_during_the_event_pull_of_a_quiet_provider_ends_the_reply_promptly(
        tmp_path, monkeypatch):
    finished, result, took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-pull", [[TextDelta(text="Half a "), 60.0, TextDelta(text="never")]],
        _ran_dispatch([]), stop_on="Half a")
    assert finished and took < HEARD_S, "the pump heard Stop in the middle of a pull"
    parts, stopped, _frames = result
    assert stopped is True
    assert parts[0]["text"].startswith("Half a") and parts[0]["text"].endswith("[interrupted]")
    assert "never" not in json.dumps(parts)


def test_stop_while_a_tool_runs_keeps_its_result_and_never_calls_the_model_again(
        tmp_path, monkeypatch):
    ran: list = []
    finished, result, took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-tool", [[TextDelta(text="Running it. "), _tu("toolu_1")]],
        _ran_dispatch(ran, stop_while_running=True))
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_1"]
    assert _results(parts) == {"toolu_1": "ran toolu_1"}, "the result of a tool that ran is kept"
    assert len(sent) == 1, "the model is never called again"


def test_stop_while_a_tool_runs_answers_the_rest_of_the_batch_not_run(tmp_path, monkeypatch):
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-batch",
        [[_tu("toolu_1"), _tu("toolu_2"), _tu("toolu_3")]],
        _ran_dispatch(ran, stop_while_running=True))
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_1"], "no tool starts after Stop"
    results = _results(parts)
    assert results["toolu_1"] == "ran toolu_1"
    assert results["toolu_2"] == results["toolu_3"] == turn_cancel.NOT_RUN
    assert len(sent) == 1


def test_a_tool_that_finishes_as_stop_lands_keeps_its_result_and_the_model_is_not_called(
        tmp_path, monkeypatch):
    """Stop pressed from inside the tool, just before it returns."""
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def dispatch(tu, _ctx, *, approved_ids=None):
        stop_broker.set_stop("tc-instant")
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="done in time"),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-instant", [[_tu("toolu_1")]], dispatch)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and _results(parts) == {"toolu_1": "done in time"}
    assert len(sent) == 1


def _asking_dispatch(*, approval=False):
    """A dispatcher whose call waits for the person: an approval card (the
    call held, nothing run) or an ask_user_question card."""
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def dispatch(tu, _ctx, *, approved_ids=None):
        if approval:
            return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="needs approval",
                                    is_error=True),
                    DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=True,
                                     content_size=1, error_reason="permission_ask_user"))
        payload = json.dumps({"kind": "user_question", "questions": [{"question": "Which?"}]})
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content=payload),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    return dispatch


@pytest.mark.parametrize("approval", [True, False], ids=["approval", "question"])
def test_stop_through_the_route_while_a_card_waits_ends_the_reply_promptly(
        tmp_path, monkeypatch, approval):
    session = "tc-card-%s" % approval
    question_broker.resolve_timeout("question")
    tool = "bash" if approval else "ask_user_question"
    shown = "event: approval_request" if approval else "event: user_question"
    pressed: list = []

    def press_stop_once_the_card_is_open(frame):
        if frame.startswith(shown) and not pressed:
            pressed.append(_later(0.1, lambda: _stop({"session_id": session})))

    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, session, [[_tu("toolu_1", tool)]], _asking_dispatch(approval=approval),
        on_frame=press_stop_once_the_card_is_open)
    assert finished and pressed, "the card was open when Stop came"
    assert pressed[0].since() < HEARD_S, "a card never holds a Stop for its time limit"
    parts, stopped, frames = result
    assert stopped is True and len(sent) == 1
    result_text = _results(parts)["toolu_1"]
    assert "Continue without" not in result_text and "needs approval" not in result_text


def test_a_reply_with_no_stop_runs_its_tools_and_finishes(tmp_path, monkeypatch):
    """The nearest neighbour of every Stop test: nothing is cut without one."""
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-normal", [[_tu("toolu_1")], [TextDelta(text="All done.")]],
        _ran_dispatch(ran))
    assert finished
    parts, stopped, _frames = result
    assert stopped is False and ran == ["toolu_1"] and len(sent) == 2
    assert parts[-1] == {"type": "text", "text": "All done."}


def test_stop_then_a_new_send_in_the_same_chat_runs_to_completion(tmp_path, monkeypatch):
    finished, result, _took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-again", [[TextDelta(text="first "), 60.0]],
        _ran_dispatch([]), stop_on="first ")
    assert finished and result[1] is True
    stop_broker.set_stop("tc-again")                        # a late Stop for the first reply
    (tmp_path / "chat.json").unlink()
    finished, result, _took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-again", [[TextDelta(text="second reply")]], _ran_dispatch([]))
    assert finished
    parts, stopped, _frames = result
    assert stopped is False and parts == [{"type": "text", "text": "second reply"}]


def test_the_pump_ends_its_turn_and_a_stop_afterwards_finds_nothing(tmp_path, monkeypatch):
    finished, _result, _took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-ended", [[TextDelta(text="hi")]], _ran_dispatch([]))
    assert finished and turn_cancel.live_turns("tc-ended") == []
    assert turn_cancel.cancel_chat("tc-ended") == []


# -- item 10: every layer closes what it iterates ------------------------------

def _closing_session(tmp_path, monkeypatch, session):
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.engine_rebuild.tool_base import ToolContext
    closed: list = []
    waiting = threading.Event()

    async def bridge(_ctx):
        try:
            yield TextDelta(text="Hello")
            waiting.set()
            await asyncio.sleep(60)
            yield TextDelta(text="never")
        finally:
            closed.append(True)

    monkeypatch.setattr(agent_runner, "run_agent_loop", lambda cfg: real_loop(cfg, stream_fn=bridge))
    tool_ctx = ToolContext(session_id=session, agent_id="claude-agent",
                           working_dir=str(tmp_path), staging_area=None)
    return closed, agent_runner.run_agent_session(_runner_config(tmp_path, session), tool_ctx,
                                                  _ran_dispatch([])), waiting


def test_closing_the_session_at_an_event_closes_the_provider_at_once_and_leaves_no_task(
        tmp_path, monkeypatch):
    """Item 10: the page goes away while the provider is open -- the pump's
    aclose() reaches the bridge through every layer, not a finalizer task."""
    closed, session, _waiting = _closing_session(tmp_path, monkeypatch, "tc-close")

    async def run():
        first = await session.__anext__()
        await session.aclose()
        closed_at_once = list(closed)
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        return first, closed_at_once, others

    first, closed_at_once, others = asyncio.run(run())
    assert isinstance(first, TextDelta)
    assert closed_at_once == [True], "the provider call is closed by the close itself"
    assert others == [], "no finalizer task is left pending"


def test_a_pull_cut_mid_wait_closes_the_provider_and_leaves_no_task(tmp_path, monkeypatch):
    closed, session, waiting = _closing_session(tmp_path, monkeypatch, "tc-cut")

    async def run():
        await session.__anext__()
        pull = asyncio.ensure_future(session.__anext__())
        end = time.monotonic() + 30
        while not waiting.is_set():                 # until the bridge is waiting
            assert time.monotonic() < end and not pull.done(), "the bridge never waited"
            await asyncio.sleep(0.01)
        pull.cancel()
        with pytest.raises(BaseException):
            await pull
        await session.aclose()
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    assert asyncio.run(run()) == [] and closed == [True]


# =============================================================================
# 5, 7. The follow-up and every device learning the turn was stopped
# =============================================================================

@pytest.fixture
def chatenv(tmp_path, monkeypatch):
    from server import chatsync_steer_followup
    from server.chatsync import ChatEventLog, TurnGate
    from server.chatsync_steer import SteerInbox
    from server.routes.shared_state import state
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    SteerInbox.reset_instance()
    monkeypatch.setattr(state, "chats_dir", str(tmp_path), raising=False)
    ChatEventLog.get_instance(persist_dir=str(tmp_path))
    SteerInbox.get_instance(persist_dir=str(tmp_path))
    yield tmp_path
    chatsync_steer_followup.cancel_all()
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    SteerInbox.reset_instance()


def _owned_stream(monkeypatch, chat, action_id, *, stop):
    """handle_stream for a send that owns the hold, its body a turn that is
    stopped (or not) -- what run_sse_loop does with its token."""
    import server.routes.engine_rebuild_stream as route
    from server.chatsync import TurnGate
    from server.routes.stream_request_parser import _resolve_session_id
    ok, _held = TurnGate.get_instance().try_begin(chat, action_id=action_id, device_name="Phone")
    assert ok
    data = {"chat": chat, "action_id": action_id, "agent_id": "x"}

    def body(handler, data_):
        token = turn_cancel.begin(_resolve_session_id(data_), chat)
        if stop:
            turn_cancel.cancel_chat(token.chat_id)
        turn_cancel.end(token)
        return True

    monkeypatch.setattr(route, "_stream", body)
    route.handle_stream(_Handler({}), data)
    return data


def _turn_ended(chat):
    from server.chatsync import ChatEventLog
    return [e["payload"] for e in ChatEventLog.get_instance().events_after(chat, 0)
            if e["type"] == "turn_ended"]


def test_a_stopped_answer_sends_no_follow_up_and_every_page_hears_stopped(chatenv, monkeypatch):
    from server import chatsync_steer, chatsync_steer_followup
    follow_ups, looks = [], []
    monkeypatch.setattr(chatsync_steer_followup, "after_turn",
                        lambda *a, **k: follow_ups.append(a))
    monkeypatch.setattr(chatsync_steer_followup, "_schedule", lambda *a: looks.append(a))
    _owned_stream(monkeypatch, "tc-s1.json", "a1", stop=True)
    assert follow_ups == [], "no follow-up after Stop"
    assert _turn_ended("tc-s1.json")[-1]["reason"] == "stopped"
    inbox = chatsync_steer._inbox()
    chatsync_steer_followup.after_lease(inbox, "tc-s1.json")
    assert looks == [], "a lease running out does not send them either"


def test_a_stopped_chats_scheduled_look_sends_nothing(chatenv):
    from server import chatsync_steer, chatsync_steer_followup
    inbox = chatsync_steer._inbox()
    chatsync_steer_followup._last[(id(inbox), "tc-s2.json")] = {"agent_id": "x"}
    chatsync_steer_followup.mark_stopped(inbox, "tc-s2.json")
    assert chatsync_steer_followup._claim_if_nobody_did(
        inbox, "tc-s2.json", inbox.claims_made("tc-s2.json"), {"agent_id": "x"}) is None


def test_the_next_send_spends_the_stop_mark_and_its_follow_up_runs(chatenv, monkeypatch):
    from server import chatsync_steer_followup
    follow_ups = []
    monkeypatch.setattr(chatsync_steer_followup, "after_turn",
                        lambda *a, **k: follow_ups.append(a))
    _owned_stream(monkeypatch, "tc-s3.json", "a1", stop=True)
    assert follow_ups == []
    _owned_stream(monkeypatch, "tc-s3.json", "a2", stop=False)
    assert len(follow_ups) == 1, "a normal end watches its waiting words again"
    assert _turn_ended("tc-s3.json")[-1]["reason"] == "stream_end"
    assert not chatsync_steer_followup._stopped


def test_a_send_while_the_stopped_turn_unwinds_is_refused_then_accepted(chatenv, monkeypatch):
    """Fold 7: the hold is never let go early; a send during the unwind is
    busy, and accepted once the stopped turn ends."""
    import server.routes.engine_rebuild_stream as route
    from server.chatsync import TurnGate
    from server.routes.stream_request_parser import _resolve_session_id
    gate = TurnGate.get_instance()
    assert gate.try_begin("tc-s4.json", action_id="a1", device_name="Phone")[0]
    seen = {}

    def body(handler, data_):
        token = turn_cancel.begin(_resolve_session_id(data_), "tc-s4.json")
        turn_cancel.cancel_chat(token.chat_id)
        seen["during"] = gate.try_begin("tc-s4.json", action_id="b1", device_name="Desk")[0]
        turn_cancel.end(token)
        return True

    monkeypatch.setattr(route, "_stream", body)
    route.handle_stream(_Handler({}), {"chat": "tc-s4.json", "action_id": "a1", "agent_id": "x"})
    assert seen["during"] is False, "busy while the stopped turn unwinds"
    assert gate.try_begin("tc-s4.json", action_id="b1", device_name="Desk")[0] is True


# =============================================================================
# Fix round 1 (stopall-a-fix): a Stop is bound to its turn's identity and is
# heard at every moment of the turn's path
# =============================================================================

# -- item 1: a Stop before the turn registers is kept for THAT turn ------------

def test_a_stop_kept_for_a_hold_starts_that_turn_cancelled_and_never_another():
    turn_cancel.mark_pending("tc-p1", "act-1", "tc-p1.json")
    other = turn_cancel.begin("tc-p1", "tc-p1.json", "act-other")
    assert not other.cancelled, "an older Stop for another send never hits this one"
    assert not turn_cancel.pending("tc-p1"), "and it is dropped"
    turn_cancel.end(other)
    turn_cancel.mark_pending("tc-p1", "act-1", "tc-p1.json")
    mine = turn_cancel.begin("tc-p1", "tc-p1.json", "act-1")
    assert mine.cancelled, "the turn the Stop was kept for starts cancelled"
    assert not turn_cancel.pending("tc-p1")


def test_a_shim_flag_with_no_hold_never_cancels_a_turn():
    for action in ("", "act-2"):
        stop_broker.set_stop("tc-p2")                     # a Stop with no hold, no turn
        token = turn_cancel.begin("tc-p2", "tc-p2.json", action)
        assert not token.cancelled, "an empty kept id matches no turn, not even an empty one"
        turn_cancel.end(token)


def test_a_kept_stop_reaches_the_turn_under_its_agents_session_by_chat_and_send():
    """Unminted chat: the Stop resolved ``<chat>__default``, the turn runs as
    ``<chat>__<agent>`` -- the chat file and the send id still meet."""
    turn_cancel.mark_pending("tc-p3__default", "act-3", "tc-p3.json")
    stranger = turn_cancel.begin("tc-p3__claude", "tc-other.json", "act-3")
    assert not stranger.cancelled, "another chat with the same send id: untouched"
    token = turn_cancel.begin("tc-p3__claude", "tc-p3.json", "act-3")
    assert token.cancelled and not turn_cancel.pending("tc-p3__default")


def test_the_stop_route_on_a_held_chat_with_no_turn_answers_pending(chatenv):
    from server.chatsync import TurnGate
    assert TurnGate.get_instance().try_begin("tc-p4.json", action_id="act-4", device_name="P")[0]
    handler = _stop({"chat": "tc-p4.json", "agent_id": "x"})
    assert handler.answer() == {"stopped": True, "turns": [], "pending": True}
    assert turn_cancel.begin("tc-p4__x", "tc-p4.json", "act-4").cancelled


def _held_stream(chatenv, monkeypatch, chat, action_id, calls, *, before=None):
    """handle_stream for a send that owns *chat*'s hold, its body the REAL pump
    over a fake provider. *before* runs after the hold is taken and before the
    stream (a Stop in the gap). Returns (finished, result, seconds, sent)."""
    import server.routes.engine_rebuild_stream as route
    from server.chatsync import TurnGate
    from server.routes.stream_request_parser import _resolve_session_id
    assert TurnGate.get_instance().try_begin(chat, action_id=action_id, device_name="Phone")[0]
    data = {"chat": chat, "action_id": action_id, "agent_id": "x"}
    if before is not None:
        before(data)
    box: dict = {}

    def body(handler, data_):
        box["out"] = _real_pump(chatenv, monkeypatch, _resolve_session_id(data_), calls,
                                _ran_dispatch([]), action_id=data_.get("action_id") or "",
                                chat_name=chat)
        return True

    monkeypatch.setattr(route, "_stream", body)
    route.handle_stream(_Handler({}), data)
    return box["out"]


def test_a_stop_between_the_send_and_the_stream_ends_that_answer_before_any_model_call(
        chatenv, monkeypatch):
    from server import chatsync_steer_followup
    from server.chatsync import TurnGate
    follow_ups = []
    monkeypatch.setattr(chatsync_steer_followup, "after_turn",
                        lambda *a, **k: follow_ups.append(a))
    answers = []
    finished, result, _took, sent = _held_stream(
        chatenv, monkeypatch, "tc-gap.json", "act-gap", [[TextDelta(text="never")]],
        before=lambda d: answers.append(_stop({"chat": d["chat"], "agent_id": "x"}).answer()))
    assert answers == [{"stopped": True, "turns": [], "pending": True}]
    assert finished and result[1] is True, "the turn started cancelled"
    assert sent == [], "no provider call is made"
    assert "never" not in json.dumps(result[0])
    assert TurnGate.get_instance().current("tc-gap.json") is None
    assert _turn_ended("tc-gap.json")[-1]["reason"] == "stopped"
    assert follow_ups == [], "the follow-up is suppressed"


def test_an_older_stop_for_the_last_send_never_ends_the_next_one(chatenv, monkeypatch):
    from server.chatsync import TurnGate
    gate = TurnGate.get_instance()
    assert gate.try_begin("tc-old.json", action_id="act-old", device_name="Phone")[0]
    _stop({"chat": "tc-old.json", "agent_id": "x"})        # kept for act-old
    gate.end_if("tc-old.json", "act-old")                     # that send never streamed
    finished, result, _took, sent = _held_stream(
        chatenv, monkeypatch, "tc-old.json", "act-new", [[TextDelta(text="the new answer")]])
    assert finished and result[1] is False and len(sent) == 1
    assert result[0] == [{"type": "text", "text": "the new answer"}]


def test_a_released_hold_drops_the_stop_kept_for_it(chatenv, monkeypatch):
    import server.routes.engine_rebuild_stream as route
    from server.chatsync import TurnGate
    assert TurnGate.get_instance().try_begin("tc-drop.json", action_id="act-d", device_name="P")[0]
    _stop({"chat": "tc-drop.json", "agent_id": "x"})
    assert turn_cancel.pending("tc-drop__x")
    monkeypatch.setattr(route, "_stream", lambda handler, data_: True)   # refused, no turn
    route.handle_stream(_Handler({}), {"chat": "tc-drop.json", "action_id": "act-d",
                                       "agent_id": "x"})
    assert not turn_cancel.pending("tc-drop__x"), "nothing is kept for a send that is over"


# -- item 2: Stop can name its turn ---------------------------------------------

def test_a_stop_naming_its_send_cancels_only_that_turn():
    first = turn_cancel.begin("tc-n1", "tc-n1.json", "act-a")
    second = turn_cancel.begin("tc-n1", "tc-n1.json", "act-b")
    handler = _stop({"session_id": "tc-n1", "chat": "tc-n1.json", "action_id": "act-a"})
    assert handler.answer() == {"stopped": True, "turns": [first.turn_id]}
    assert first.cancelled and not second.cancelled


def test_a_stop_naming_a_send_that_is_over_cancels_nothing_and_leaves_the_new_card(monkeypatch):
    """Abort-then-send: the page's Stop for the old answer lands after the new
    one began -- it names the old send, so the new answer and its card live."""
    from server.engine_rebuild import approval_broker
    closed = []
    monkeypatch.setattr(question_broker, "cancel_question",
                        lambda s, reason="cancelled": closed.append(s) or True)
    monkeypatch.setattr(approval_broker, "cancel_approval",
                        lambda s, reason="cancelled": closed.append(s) or True)
    new = turn_cancel.begin("tc-n2", "tc-n2.json", "act-new")
    handler = _stop({"session_id": "tc-n2", "chat": "tc-n2.json", "action_id": "act-old"})
    assert handler.answer() == {"stopped": True, "turns": []}
    assert not new.cancelled and closed == []
    assert not turn_cancel.pending("tc-n2")


def test_a_stop_naming_no_send_cancels_every_live_turn_of_the_chat():
    a = turn_cancel.begin("tc-n3", "tc-n3.json", "act-a")
    b = turn_cancel.begin("tc-n3", "tc-n3.json", "")
    handler = _stop({"session_id": "tc-n3", "chat": "tc-n3.json"})
    assert sorted(handler.answer()["turns"]) == sorted([a.turn_id, b.turn_id])


@pytest.mark.parametrize("action", [5, ["act"], {"a": 1}])
def test_a_stop_with_a_send_id_that_is_not_text_is_a_400(action):
    token = turn_cancel.begin("tc-n4", "tc-n4.json", "act")
    handler = _stop({"session_id": "tc-n4", "action_id": action})
    assert handler.status == 400 and not token.cancelled


# -- item 3: unminted chats ------------------------------------------------------

def test_a_stop_naming_only_the_chat_reaches_its_turn_under_an_agent_session():
    from server.routes.stream_request_parser import _resolve_session_id
    mine = turn_cancel.begin(_resolve_session_id({"chat": "tc-u1.json", "agent_id": "claude"}),
                             "tc-u1.json")
    other = turn_cancel.begin(_resolve_session_id({"chat": "tc-u2.json", "agent_id": "claude"}),
                              "tc-u2.json")
    handler = _stop({"chat": "tc-u1.json"})
    assert handler.answer()["turns"] == [mine.turn_id]
    assert mine.cancelled and not other.cancelled, "a different chat's turn is untouched"


def test_a_stop_naming_only_the_chat_closes_the_question_of_the_agent_session():
    session = "tc-u3__claude"
    token = turn_cancel.begin(session, "tc-u3.json")

    async def run():
        question_broker.register_question(session)
        presses.append(_later(0.1, lambda: _stop({"chat": "tc-u3.json"})))
        return await question_broker.wait_for_answer(session, timeout=30)

    presses: list = []
    answer = asyncio.run(run())
    assert presses[0].since() < HEARD_S and token.cancelled
    assert answer == {"cancelled": True, "reason": turn_cancel.STOP_REASON}


# -- item 4: every exit ends the turn --------------------------------------------

def test_a_raise_while_the_session_is_created_leaves_no_turn_registered(tmp_path, monkeypatch):
    import server.routes.engine_rebuild_stream as route
    from server.engine_rebuild.tool_base import ToolContext

    def broken(*_a, **_k):
        raise RuntimeError("the session could not be made")

    monkeypatch.setattr(route, "run_agent_session", broken)
    tool_ctx = ToolContext(session_id="tc-x1", agent_id="claude-agent",
                           working_dir=str(tmp_path), staging_area=None)
    with pytest.raises(RuntimeError):
        route.run_sse_loop(MagicMock(), _runner_config(tmp_path, "tc-x1"), tool_ctx,
                           _ran_dispatch([]), chat_path=_chat(tmp_path))
    assert turn_cancel.live_turns("tc-x1") == []


def test_a_cancelled_error_out_of_the_close_still_ends_the_turn_and_saves(tmp_path, monkeypatch):
    import server.routes.engine_rebuild_stream as route
    from server.engine_rebuild.tool_base import ToolContext

    class Session:
        def __init__(self):
            self.sent = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.sent:
                raise StopAsyncIteration
            self.sent = True
            return TextDelta(text="hello")

        async def aclose(self):
            raise asyncio.CancelledError()

    monkeypatch.setattr(route, "run_agent_session", lambda *a, **k: Session())
    tool_ctx = ToolContext(session_id="tc-x2", agent_id="claude-agent",
                           working_dir=str(tmp_path), staging_area=None)
    parts, _id, _gone, stopped = route.run_sse_loop(
        MagicMock(), _runner_config(tmp_path, "tc-x2"), tool_ctx, _ran_dispatch([]),
        chat_path=_chat(tmp_path))
    assert turn_cancel.live_turns("tc-x2") == []
    assert parts == [{"type": "text", "text": "hello"}] and stopped is False


# -- item 5: no event after the cut reaches the page or the save -----------------

def test_a_word_that_arrives_inside_the_grace_after_stop_is_not_saved(tmp_path, monkeypatch):
    finished, result, took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-grace",
        [[TextDelta(text="Half "), UNTIL_STOPPED, TextDelta(text="late"), 60.0]],
        _ran_dispatch([]), stop_on="Half ")
    assert finished and took < HEARD_S
    parts, stopped, frames = result
    assert stopped is True
    assert "late" not in json.dumps(parts), "a word pulled after the cut is not saved"
    assert not any("late" in f for f in frames), "nor shown"


# -- item 6: the consult before a tool hears Stop --------------------------------

def _probe_tool(ran):
    """A write tool with no path (ASK_USER before yolo): the A3 band."""
    from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult

    class Probe(BaseTool):
        @property
        def name(self):
            return "a3_stop_probe"

        def description(self):
            return "stop-during-consult probe"

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):
            ran.append("executed")
            return ToolResult(content="probe ran")

    return Probe()


def _consult_dispatch(monkeypatch, tmp_path, *, consult_s, ran, consults):
    import functools
    import server.engine_rebuild.tool_dispatcher as td
    from server.engine_rebuild.confinement import a3_overseer
    import dataclasses
    from server.engine_rebuild.permission_engine import (
        PermissionEngine, PermissionTier, SessionPermConfig)

    async def slow_review(eset, pre, fin, **kw):
        consults.append("began")
        try:
            await asyncio.sleep(consult_s)
        except asyncio.CancelledError:
            consults.append("cancelled")              # the billed call is ended
            raise
        # The consult's verdict decides: it lets this call run (no card).
        allowed = dataclasses.replace(fin, tier=PermissionTier.SAFE_AUTO)
        return a3_overseer.A3ReviewResult(decision=allowed, a3_verdict="allow", a3_reason="ok",
                                          consulted=True)

    monkeypatch.setattr(td, "_audit_record", lambda *a, **k: None)
    monkeypatch.setattr(a3_overseer, "review", slow_review)
    engine = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    return functools.partial(td.dispatch_tool_use, registry={"a3_stop_probe": _probe_tool(ran)},
                             permission_engine=engine)


def test_stop_during_a_slow_consult_before_a_tool_ends_it_and_the_tool_never_runs(
        tmp_path, monkeypatch):
    ran, consults = [], []
    dispatch = _consult_dispatch(monkeypatch, tmp_path, consult_s=30.0, ran=ran, consults=consults)
    finished, result, took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-consult", [[_tu("toolu_1", "a3_stop_probe")]], dispatch,
        stop_on="a3_stop_probe")
    assert finished and took < HEARD_S, "the consult heard Stop; the hold is let go"
    parts, stopped, _frames = result
    assert stopped is True and ran == [], "the tool never runs"
    assert _results(parts) == {"toolu_1": turn_cancel.NOT_RUN}
    assert consults == ["began", "cancelled"] and len(sent) == 1


def test_with_no_stop_the_consults_verdict_is_used_and_the_tool_runs(tmp_path, monkeypatch):
    ran, consults = [], []
    dispatch = _consult_dispatch(monkeypatch, tmp_path, consult_s=0.05, ran=ran, consults=consults)
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-consult-ok",
        [[_tu("toolu_1", "a3_stop_probe")], [TextDelta(text="Done.")]], dispatch)
    assert finished
    parts, stopped, _frames = result
    assert stopped is False and ran == ["executed"] and consults == ["began"]
    assert _results(parts)["toolu_1"] == "probe ran" and len(sent) == 2


def test_the_consult_race_outside_a_guarded_tool_call_is_a_plain_await():
    """Code that calls the dispatcher with no tool guard around it is never
    interrupted by a raise, even inside a stopped turn."""
    token = turn_cancel.begin("tc-plain")
    token.cancel()

    async def consult():
        return "verdict"

    assert asyncio.run(turn_cancel.unless_stopped(consult())) == "verdict"


# -- item 7: a wait whose entry a Stop removed answers "stopped" -----------------

def test_stop_between_opening_a_question_and_waiting_answers_stopped_never_continue():
    session = "tc-q7"
    token = turn_cancel.begin(session)
    block = ToolResultBlock(tool_use_id="toolu_q", content=json.dumps(
        {"kind": "user_question", "questions": [{"question": "Which?"}]}), is_error=False)

    async def run():
        question_broker.open_question(session, block)
        _stop({"session_id": session})                   # the card's entry is gone
        return await question_broker.answer_block(session, block)

    result = asyncio.run(run())
    assert token.cancelled
    assert result.content == turn_cancel.QUESTION_STOPPED and result.is_error is True


def test_with_no_stop_and_no_question_the_wait_is_unchanged():
    turn_cancel.begin("tc-q8")
    answer = asyncio.run(question_broker.wait_for_answer("tc-q8", timeout=1))
    assert answer == {"cancelled": True, "reason": "no pending question"}


def test_stop_before_the_approval_card_registers_answers_cancel_at_once():
    from server.engine_rebuild import approval_broker
    session = "tc-ap1"
    token = turn_cancel.begin(session)
    _stop({"session_id": session})                       # found no card yet

    async def run():
        approval_broker.register_approval(session)
        return await approval_broker.wait_or_keepalive(session, poll=30)

    began = time.monotonic()
    outcome, decision = asyncio.run(run())
    assert token.cancelled and time.monotonic() - began < HEARD_S
    assert outcome is approval_broker.WaitOutcome.RESOLVED
    assert decision == {"action": "cancel", "reason": turn_cancel.STOP_REASON}
    assert session not in approval_broker._pending


def test_with_no_stop_the_approval_wait_still_keeps_alive():
    from server.engine_rebuild import approval_broker
    turn_cancel.begin("tc-ap2")

    async def run():
        approval_broker.register_approval("tc-ap2")
        try:
            return await approval_broker.wait_or_keepalive("tc-ap2", poll=0.05)
        finally:
            approval_broker.cancel_approval("tc-ap2")

    assert asyncio.run(run()) == (approval_broker.WaitOutcome.KEEPALIVE, None)


# -- item 8: the 2 s promise over the real pump ----------------------------------

def test_stop_through_the_route_lets_the_hold_go_promptly_over_the_real_pump(
        chatenv, monkeypatch):
    from server.chatsync import TurnGate
    from server.engine_rebuild import agent_loop
    gate = TurnGate.get_instance()
    marks: dict = {}
    in_setup = threading.Event()
    real_assemble = agent_loop.assemble

    def assemble(cfg):
        in_setup.set()
        return real_assemble(cfg)

    monkeypatch.setattr(agent_loop, "assemble", assemble)

    def stop_then_watch():
        # fix2 item 2: pressed as the turn's setup begins -- before any frame
        # of the reply; on a cold server seconds of setup follow -- and timed
        # from that press.
        in_setup.wait(30)
        marks["stop"] = time.monotonic()
        marks["answer"] = _stop({"chat": "tc-e2e.json", "agent_id": "x"}).answer()
        while gate.current("tc-e2e.json") is not None and time.monotonic() - marks["stop"] < 30:
            time.sleep(0.01)
        marks["clear"] = time.monotonic()

    watcher = threading.Thread(target=stop_then_watch, daemon=True)
    watcher.start()
    finished, result, _took, _sent = _held_stream(
        chatenv, monkeypatch, "tc-e2e.json", "act-e2e",
        [[TextDelta(text="Thinking about it "), 60.0, TextDelta(text="never")]])
    watcher.join(35)
    assert finished and result[1] is True and len(marks["answer"]["turns"]) == 1
    assert marks["clear"] - marks["stop"] < HEARD_S, "the hold is let go soon after Stop"
    assert gate.current("tc-e2e.json") is None
    assert "never" not in json.dumps(result[0])


# =============================================================================
# Fix round 2 (stopall-a-fix2)
# =============================================================================

# -- item 1: no synchronous setup holds the pump's loop past the grace -----------

def test_stop_during_a_slow_synchronous_setup_is_heard_before_the_setup_ends(
        tmp_path, monkeypatch):
    """A cold first turn: the prompt's setup runs seconds of synchronous work
    (stand-in: it holds until the pump has finished). Stop pressed during it
    is heard from the press, and no model call is made."""
    finished, result, took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-cold", [[TextDelta(text="never")]], _ran_dispatch([]),
        stop_in_setup=True)
    assert finished and took < HEARD_S, "Stop is heard during the setup, timed from the press"
    parts, stopped, _frames = result
    assert stopped is True and sent == [], "no model call after Stop"
    assert "never" not in json.dumps(parts)


def test_stop_during_a_slow_first_bridge_import_is_heard_before_the_import_ends(monkeypatch):
    """A provider bridge's first import loads its SDK (over a second for
    Google, cold); picking the bridge runs off the turn's loop. The stand-in
    import holds until Stop has been heard, so a Stop that waited for it
    never comes back."""
    imported = threading.Event()

    def cold_pick(_ctx):
        imported.wait(60)
        return TurnError(code="unknown_provider", message="x", retriable=False)

    monkeypatch.setattr(api_client, "_pick_bridge", cold_pick)
    token = turn_cancel.begin("tc-import")

    async def run():
        agen = api_client._stream_provider(SimpleNamespace(session_id="tc-import"))
        press = _later(0.1, token.cancel)
        try:
            out = await asyncio.wait_for(turn_cancel.next_or_stop(agen, token), 30)
            took = press.since()
        finally:
            imported.set()
        await agen.aclose()
        return out, took

    out, took = asyncio.run(run())
    assert out is turn_cancel.STOPPED and took < HEARD_S, "heard while the import runs"


def test_with_no_stop_a_slow_setup_still_runs_the_reply(tmp_path, monkeypatch):
    from server.engine_rebuild import agent_loop
    real_assemble = agent_loop.assemble
    seen: list = []

    def slow_assemble(cfg):
        time.sleep(0.2)
        seen.append(cfg.agent_name)
        return real_assemble(cfg)

    monkeypatch.setattr(agent_loop, "assemble", slow_assemble)
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-cold-ok", [[TextDelta(text="Hello there")]], _ran_dispatch([]))
    assert finished and seen == ["Claude"] and len(sent) == 1
    parts, stopped, _frames = result
    assert stopped is False and parts[0]["text"] == "Hello there"


# -- item 3: what a stopped turn keeps is what is on disk ------------------------

def _staging_dispatch(ran, *, stop_while_running=False, press_after=None):
    """A file tool over the turn's REAL StagingArea (what file_edit /
    file_write / file_delete do): stage now, written at the batch's commit.
    *stop_while_running*: the person presses Stop while the first call runs.
    *press_after*: the person presses Stop after this call stages."""
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def dispatch(tu, ctx, *, approved_ids=None):
        if stop_while_running and not ran:
            await asyncio.to_thread(_stop_while_it_runs, ctx.session_id)
        name = "%s.txt" % tu.tool_use_id
        ctx.staging_area.stage_write(name, "edited by %s" % tu.tool_use_id)
        ran.append(tu.tool_use_id)
        if press_after == tu.tool_use_id:
            stop_broker.set_stop(ctx.session_id)
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="applied to %s" % name),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    return dispatch


def _on_disk(tmp_path, tool_id):
    path = tmp_path / ("%s.txt" % tool_id)
    return path.read_text(encoding="utf-8") if path.exists() else None


def test_stop_while_an_edit_runs_keeps_its_result_and_the_edit_is_on_disk(tmp_path, monkeypatch):
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk1", [[_tu("toolu_e1", "file_write")]],
        _staging_dispatch(ran, stop_while_running=True), staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_e1"] and len(sent) == 1
    assert _results(parts) == {"toolu_e1": "applied to toolu_e1.txt"}
    assert _on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1", "the kept edit is on disk"


def test_stop_before_a_second_edit_runs_leaves_that_file_untouched(tmp_path, monkeypatch):
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk2",
        [[_tu("toolu_e1", "file_write"), _tu("toolu_e2", "file_write")]],
        _staging_dispatch(ran, stop_while_running=True), staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_e1"]
    results = _results(parts)
    assert results["toolu_e1"] == "applied to toolu_e1.txt"
    assert results["toolu_e2"] == turn_cancel.NOT_RUN
    assert _on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1"
    assert _on_disk(tmp_path, "toolu_e2") is None, "a not-run edit leaves nothing on disk"


def test_stop_after_the_last_edits_result_is_shown_still_writes_it(tmp_path, monkeypatch):
    """Stop lands as the batch's last result reaches the page -- the pump ends
    without pulling again, so the commit must already be done."""
    def press_on_result(frame):
        if "applied to toolu_e1" in frame:
            stop_broker.set_stop("tc-disk3")

    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk3", [[_tu("toolu_e1", "file_write")]],
        _staging_dispatch(ran), on_frame=press_on_result, staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and len(sent) == 1
    assert _results(parts) == {"toolu_e1": "applied to toolu_e1.txt"}
    assert _on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1"


def test_stop_inside_the_last_edit_keeps_it_on_disk(tmp_path, monkeypatch):
    """Stop pressed from inside the last call, after it staged (the instant case)."""
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk4",
        [[_tu("toolu_e1", "file_write"), _tu("toolu_e2", "file_write")]],
        _staging_dispatch(ran, press_after="toolu_e2"), staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is True and ran == ["toolu_e1", "toolu_e2"] and len(sent) == 1
    assert _on_disk(tmp_path, "toolu_e1") == "edited by toolu_e1"
    assert _on_disk(tmp_path, "toolu_e2") == "edited by toolu_e2"


def test_with_no_stop_the_batch_commits_once_at_its_end(tmp_path, monkeypatch):
    from server.engine_rebuild.staging import StagingArea
    commits: list = []
    real_commit = StagingArea.commit

    def counted(self):
        commits.append(len(self))
        return real_commit(self)

    monkeypatch.setattr(StagingArea, "commit", counted)
    ran: list = []
    finished, result, _took, sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk5",
        [[_tu("toolu_e1", "file_write"), _tu("toolu_e2", "file_write")],
         [TextDelta(text="Both done.")]],
        _staging_dispatch(ran), staging=True)
    assert finished
    parts, stopped, _frames = result
    assert stopped is False and len(sent) == 2
    assert commits == [2], "one commit, of the whole batch"
    assert _on_disk(tmp_path, "toolu_e1") and _on_disk(tmp_path, "toolu_e2")


def _failing_commit(monkeypatch):
    from server.engine_rebuild.staging import StagingArea, StagingCommitError

    def boom(self):
        if not len(self):
            return []
        raise StagingCommitError(failed_path=self.working_dir / "x.txt",
                                 cause=OSError("disk full"), rolled_back=True)

    monkeypatch.setattr(StagingArea, "commit", boom)


def _saved_errors(tmp_path):
    saved = json.loads((tmp_path / "chat.json").read_text(encoding="utf-8"))
    entries = saved.get("messages", []) if isinstance(saved, dict) else saved
    return [e for e in entries if isinstance(e, dict) and e.get("role") == "error"]


def test_a_commit_failure_on_a_stopped_turn_is_saved_and_the_edit_not_claimed(
        tmp_path, monkeypatch):
    _failing_commit(monkeypatch)
    ran: list = []
    finished, result, _took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk6", [[_tu("toolu_e1", "file_write")]],
        _staging_dispatch(ran, press_after="toolu_e1"), staging=True)
    assert finished
    parts, stopped, frames = result
    assert stopped is True
    assert any("staging_commit_failed" in f for f in frames), frames
    assert len(_saved_errors(tmp_path)) == 1, "the failure is saved"
    assert _results(parts)["toolu_e1"] != "applied to toolu_e1.txt", "never claimed applied"
    assert _on_disk(tmp_path, "toolu_e1") is None


def test_a_commit_failure_as_stop_lands_on_the_last_result_is_still_saved(tmp_path, monkeypatch):
    """stopall-d (minor 3): the failed commit is the error IN PLACE of the
    batch's last result, so the person's Stop lands as that error reaches the
    page -- never after an "applied" result."""
    def press_on_error(frame):
        if "staging_commit_failed" in frame:
            stop_broker.set_stop("tc-disk7")

    _failing_commit(monkeypatch)
    finished, result, _took, _sent = _real_pump(
        tmp_path, monkeypatch, "tc-disk7", [[_tu("toolu_e1", "file_write")]],
        _staging_dispatch([]), on_frame=press_on_error, staging=True)
    assert finished
    parts, stopped, frames = result
    assert stopped is True
    assert any("staging_commit_failed" in f for f in frames)
    assert not any("applied to toolu_e1" in f for f in frames)
    assert _results(parts).get("toolu_e1") != "applied to toolu_e1.txt"
    assert len(_saved_errors(tmp_path)) == 1, "the failure is saved"
    assert len(_saved_errors(tmp_path)) == 1


# -- items 4, 5: what /stop keeps, and its answer to a bad action id ------------

def test_a_stop_that_cancelled_a_live_turn_keeps_nothing_pending():
    token = turn_cancel.begin("tc-live")
    assert _stop({"session_id": "tc-live"}).answer()["turns"] == [token.turn_id]
    assert "tc-live" not in turn_cancel._pending


def test_a_stop_naming_a_send_that_is_not_running_keeps_nothing():
    assert _stop({"session_id": "tc-gone", "action_id": "act-over"}).answer() == {
        "stopped": True, "turns": []}
    assert "tc-gone" not in turn_cancel._pending


def test_stops_for_chats_that_never_run_again_are_kept_bounded(monkeypatch):
    """A Stop that found nothing leaves the shim's flag (plan check fold 1);
    a chat that never runs again is forgotten oldest first, never kept
    until a restart."""
    monkeypatch.setattr(turn_cancel, "PENDING_LIMIT", 3)
    before = dict(turn_cancel._pending)
    turn_cancel._pending.clear()
    try:
        for n in range(5):
            _stop({"session_id": "tc-idle-%d" % n})
        assert list(turn_cancel._pending) == ["tc-idle-2", "tc-idle-3", "tc-idle-4"]
        assert stop_broker.is_stopped("tc-idle-4"), "the shim's flag still reads"
    finally:
        turn_cancel._pending.clear()
        turn_cancel._pending.update(before)


@pytest.mark.parametrize("bad", [5, ["a"], {"x": 1}, True])
def test_a_non_text_action_id_is_a_400_naming_action_id(bad):
    bystander = turn_cancel.begin("tc-aid")
    handler = _stop({"session_id": "tc-aid", "action_id": bad})
    assert handler.status == 400
    assert handler.answer()["error"] == "stop_bad_action_id"
    assert "action_id" in handler.answer()["message"]
    assert not bystander.cancelled


# =============================================================================
# stopall-e fix round 2, item 1: a Stop during the person's save frees the chat
# at once -- the hold its /api/send took is ended (every page hears turn_ended,
# stopped), a new send is accepted, and a late stream for the stopped send
# still starts cancelled. Plan:
# docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
# =============================================================================

def _take_send_hold(chat, action_id, device="Desk"):
    """/api/send's hold step (``send_turn_gate.begin_turn``): (accepted, handler)."""
    from server.routes import send_turn_gate
    from server.routes.shared_state import state
    handler = _Handler({})
    ok = send_turn_gate.begin_turn(handler, chat, {"action_id": action_id, "device_name": device},
                                   state.chats_dir)
    return ok, handler


def _late_stream(chatenv, monkeypatch, chat, action_id, calls):
    """The Rebuild stream for *action_id* arriving after its hold is gone: the
    real route and pump. Returns (finished, result, seconds, sent)."""
    import server.routes.engine_rebuild_stream as route
    from server.routes.stream_request_parser import _resolve_session_id
    box: dict = {}

    def body(handler, data_):
        box["out"] = _real_pump(chatenv, monkeypatch, _resolve_session_id(data_), calls,
                                _ran_dispatch([]), action_id=data_.get("action_id") or "",
                                chat_name=chat)
        return True

    monkeypatch.setattr(route, "_stream", body)
    route.handle_stream(_Handler({}), {"chat": chat, "action_id": action_id, "agent_id": "x"})
    return box["out"]


@pytest.mark.parametrize("named", [True, False], ids=["page-names-its-send", "phone-names-none"])
def test_fix2_a_stop_during_the_save_ends_the_hold_and_a_new_send_is_accepted_at_once(chatenv, named):
    from server.chatsync import TurnGate
    assert _take_send_hold("tc-f2a.json", "act-saving")[0]
    body = {"chat": "tc-f2a.json", "agent_id": "x"}
    if named:
        body["action_id"] = "act-saving"
    assert _stop(body).answer() == {"stopped": True, "turns": [], "pending": True}
    assert TurnGate.get_instance().current("tc-f2a.json") is None, "the stopped send's hold is gone"
    ended = _turn_ended("tc-f2a.json")
    assert [e["reason"] for e in ended] == ["stopped"], "every page hears it ended, stopped"
    ok, handler = _take_send_hold("tc-f2a.json", "act-next")
    assert ok and handler.status is None, "the next send is accepted at once: no 409, no steer"


def test_fix2_negative_with_no_stop_the_send_keeps_its_hold():
    from server.chatsync import TurnGate
    from server.chatsync import ChatEventLog
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    try:
        assert _take_send_hold("tc-f2b.json", "act-mine")[0]
        ok, handler = _take_send_hold("tc-f2b.json", "act-other", device="Phone")
        assert not ok and handler.status == 409, "a send while the first is held is busy"
        assert TurnGate.get_instance().current("tc-f2b.json")["action_id"] == "act-mine"
    finally:
        ChatEventLog.reset_instance()
        TurnGate.reset_instance()


def test_fix2_a_stop_naming_a_different_send_never_ends_the_current_hold(chatenv):
    from server.chatsync import TurnGate
    assert _take_send_hold("tc-f2c.json", "act-current")[0]
    _stop({"chat": "tc-f2c.json", "agent_id": "x", "action_id": "act-older"})
    assert TurnGate.get_instance().current("tc-f2c.json")["action_id"] == "act-current"
    assert _turn_ended("tc-f2c.json") == [], "nothing ended"
    assert not _take_send_hold("tc-f2c.json", "act-third")[0], "the chat is still answering"


def test_fix2_a_hold_a_stream_already_writes_to_is_never_ended_by_the_kept_stop(chatenv):
    """The Stable stream (no turn token) or a Rebuild stream before its turn
    registers: once frames flow, the stream itself releases the hold."""
    from server.chatsync import TurnGate, note_sse_frame
    assert _take_send_hold("tc-f2d.json", "act-streaming")[0]
    note_sse_frame("tc-f2d.json", 'event: text_delta\ndata: {"text": "hi"}\n\n')
    _stop({"chat": "tc-f2d.json", "agent_id": "x"})
    assert TurnGate.get_instance().current("tc-f2d.json")["action_id"] == "act-streaming"
    assert _turn_ended("tc-f2d.json") == []


def test_fix2_a_late_stream_for_the_stopped_send_starts_cancelled_and_ends(chatenv, monkeypatch):
    from server.chatsync import TurnGate
    assert _take_send_hold("tc-f2e.json", "act-late")[0]
    _stop({"chat": "tc-f2e.json", "agent_id": "x", "action_id": "act-late"})
    finished, result, _took, sent = _late_stream(chatenv, monkeypatch, "tc-f2e.json", "act-late",
                                                 [[TextDelta(text="never")]])
    assert finished and result[1] is True, "the late stream starts cancelled"
    assert sent == [], "no provider call is made"
    assert len(_turn_ended("tc-f2e.json")) == 1, "turn_ended is heard once, never twice"
    assert TurnGate.get_instance().current("tc-f2e.json") is None


def test_fix2_a_late_stream_is_cancelled_even_after_the_next_send_began_its_own(chatenv, monkeypatch):
    """The next send's turn registering must not spend the stopped send's Stop."""
    assert _take_send_hold("tc-f2f.json", "act-old")[0]
    _stop({"chat": "tc-f2f.json", "agent_id": "x", "action_id": "act-old"})
    assert _take_send_hold("tc-f2f.json", "act-new")[0]
    new = turn_cancel.begin("tc-f2f__x", "tc-f2f.json", "act-new")
    assert not new.cancelled, "the next send never inherits the old Stop"
    old = turn_cancel.begin("tc-f2f__x", "tc-f2f.json", "act-old")
    assert old.cancelled, "the stopped send's late turn starts cancelled"
    turn_cancel.end(old)
    turn_cancel.end(new)


def test_fix2_a_stop_that_reaches_the_server_before_the_save_refuses_that_send(chatenv):
    """The page names its send; the Stop lands before /api/send takes the
    hold: that send is refused (nothing saved, no hold), the next is accepted."""
    from server.chatsync import TurnGate
    _stop({"chat": "tc-f2g.json", "agent_id": "x", "action_id": "act-early"})
    ok, handler = _take_send_hold("tc-f2g.json", "act-early")
    assert not ok and handler.status == 409
    assert handler.answer()["error"] == "send_stopped"
    assert TurnGate.get_instance().current("tc-f2g.json") is None, "no hold is left behind"
    assert _take_send_hold("tc-f2g.json", "act-after")[0], "negative: another send is accepted"


def test_fix2_a_stop_racing_the_hold_still_frees_it(chatenv, monkeypatch):
    """The Stop read no hold, then /api/send took it before the Stop was
    kept: the Stop still ends that hold."""
    from server.chatsync import TurnGate
    real = turn_cancel._held_action

    def held_then_taken(chat_file):
        seen = real(chat_file)
        _take_send_hold("tc-f2h.json", "act-race")      # the send lands in the gap
        return seen

    monkeypatch.setattr(turn_cancel, "_held_action", held_then_taken)
    _stop({"chat": "tc-f2h.json", "agent_id": "x", "action_id": "act-race"})
    assert TurnGate.get_instance().current("tc-f2h.json") is None
    assert [e["reason"] for e in _turn_ended("tc-f2h.json")] == ["stopped"]


def test_fix2_a_stop_landing_between_the_check_and_the_hold_refuses_the_send(chatenv, monkeypatch):
    """/api/send found no Stop, the Stop ran in full, then the hold was taken:
    the send is still refused and its hold let go."""
    from server.chatsync import TurnGate
    gate = TurnGate.get_instance()
    real = gate.try_begin

    def stop_first(*a, **k):
        _stop({"chat": "tc-f2i.json", "agent_id": "x", "action_id": "act-gap2"})
        return real(*a, **k)

    monkeypatch.setattr(gate, "try_begin", stop_first)
    ok, handler = _take_send_hold("tc-f2i.json", "act-gap2")
    assert not ok and handler.answer()["error"] == "send_stopped"
    assert gate.current("tc-f2i.json") is None


def test_fix2_words_waiting_for_the_stopped_send_wait_for_the_person(chatenv, monkeypatch):
    """Another device's words queued while the send was being saved: after
    the Stop no follow-up sends them on its own (as after a stopped answer)."""
    from server import chatsync_steer, chatsync_steer_followup
    looks = []
    monkeypatch.setattr(chatsync_steer_followup, "_schedule", lambda *a: looks.append(a))
    assert _take_send_hold("tc-f2j.json", "act-j")[0]
    chatsync_steer.post("tc-f2j.json", "also this", steer_id="st-f2j-1", device_name="Phone")
    _stop({"chat": "tc-f2j.json", "agent_id": "x", "action_id": "act-j"})
    chatsync_steer_followup.after_lease(chatsync_steer._inbox(), "tc-f2j.json")
    assert looks == [], "a lease running out does not send them"
    assert [i["text"] for i in chatsync_steer.pending("tc-f2j.json")] == ["also this"], "nothing is lost"
    chatsync_steer_followup.after_lease(chatsync_steer._inbox(), "tc-f2j-other.json")
    assert len(looks) == 1, "negative: a chat nobody stopped still gets its look"


# =============================================================================
# stopall-e fix round 3, item 1: turn_started never follows turn_ended. A Stop
# landing between the hold being taken and its announcement ends the hold and
# broadcasts turn_ended; the announcement must not then arrive last and leave
# every other device "answering" until a reload. Plan:
# docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
# =============================================================================

def _turn_events(chat):
    """The chat's hold events, in log order (what every page folds)."""
    from server.chatsync import ChatEventLog
    return [e["type"] for e in ChatEventLog.get_instance().events_after(chat, 0)
            if e["type"] in ("turn_started", "turn_ended")]


@pytest.mark.parametrize("named", [True, False], ids=["page-names-its-send", "phone-names-none"])
def test_fix3_a_stop_inside_the_claim_check_leaves_turn_ended_last(chatenv, monkeypatch, named):
    """The Stop lands after the hold is taken and re-checked, before it is
    announced (inside refuse_dead_claim): the last word every page hears is
    turn_ended, the hold is gone and the send is refused, stopped."""
    from server.chatsync import TurnGate
    from server.routes import chatsync_steer_routes
    real = chatsync_steer_routes.refuse_dead_claim
    fired: list = []

    def stop_inside(handler, chat_file, action_id, data):
        if not fired:                     # the person presses Stop once, during the first send
            fired.append(action_id)
            body = {"chat": "tc-f3a.json", "agent_id": "x"}
            if named:
                body["action_id"] = "act-f3a"
            _stop(body)
        return real(handler, chat_file, action_id, data)

    monkeypatch.setattr(chatsync_steer_routes, "refuse_dead_claim", stop_inside)
    ok, handler = _take_send_hold("tc-f3a.json", "act-f3a")
    events = _turn_events("tc-f3a.json")
    assert events and events[-1] == "turn_ended", "every device is unlocked: %r" % events
    assert "turn_started" not in events, "a send ended before it was announced is never announced"
    assert TurnGate.get_instance().current("tc-f3a.json") is None
    assert not ok and handler.answer()["error"] == "send_stopped", "nothing is saved for it"
    assert _take_send_hold("tc-f3a.json", "act-f3a-next")[0], "the next send is accepted at once"


def test_fix3_negative_with_no_stop_turn_started_stands(chatenv):
    from server.chatsync import TurnGate
    ok, handler = _take_send_hold("tc-f3b.json", "act-f3b")
    assert ok and handler.status is None
    assert _turn_events("tc-f3b.json") == ["turn_started"], "every page hears it answering"
    assert TurnGate.get_instance().current("tc-f3b.json")["action_id"] == "act-f3b"


def test_fix3_a_stop_after_the_announcement_still_ends_last(chatenv):
    """The Stop lands just after turn_started: turn_ended follows it."""
    assert _take_send_hold("tc-f3d.json", "act-f3d")[0]
    _stop({"chat": "tc-f3d.json", "agent_id": "x", "action_id": "act-f3d"})
    assert _turn_events("tc-f3d.json") == ["turn_started", "turn_ended"]


def test_fix3_a_stop_between_a_continues_hold_and_its_announcement_leaves_turn_ended_last(
        chatenv, monkeypatch):
    """The same two-step race on the other hold-taker: a Continue takes the
    chat's hold under a new action id, then announces it. A Stop from a page
    that names no send (the phone) lands between the two: turn_ended is last."""
    from server.chatsync import TurnGate
    from server.routes.engine_rebuild_turn import take_continue_hold
    gate = TurnGate.get_instance()
    real = gate.try_begin

    def take_then_stop(*a, **k):
        answer = real(*a, **k)
        _stop({"chat": "tc-f3c.json", "agent_id": "x"})
        return answer

    monkeypatch.setattr(gate, "try_begin", take_then_stop)
    data, refused = take_continue_hold(_Handler({}), {"continue_of": "m1", "chat": "tc-f3c.json",
                                                      "device_name": "Phone"})
    assert not refused
    events = _turn_events("tc-f3c.json")
    assert events and events[-1] == "turn_ended", "every device is unlocked: %r" % events
    assert gate.current("tc-f3c.json") is None
    late = turn_cancel.begin("tc-f3c__x", "tc-f3c.json", data["action_id"])
    assert late.cancelled, "the stopped Continue's stream still starts cancelled"
    turn_cancel.end(late)


def test_fix3_negative_a_continue_with_no_stop_is_announced(chatenv):
    from server.chatsync import TurnGate
    from server.routes.engine_rebuild_turn import take_continue_hold
    data, refused = take_continue_hold(_Handler({}), {"continue_of": "m1", "chat": "tc-f3e.json",
                                                      "device_name": "Phone"})
    assert not refused
    assert _turn_events("tc-f3e.json") == ["turn_started"]
    assert TurnGate.get_instance().current("tc-f3e.json")["action_id"] == data["action_id"]


def test_fix3_a_send_with_no_action_id_is_still_announced_and_accepted(chatenv):
    """An older page sends no action_id: the hold is taken under none, and it
    is announced and kept as before (no Stop can name it)."""
    from server.chatsync import TurnGate
    ok, handler = _take_send_hold("tc-f3f.json", None)
    assert ok and handler.status is None
    assert _turn_events("tc-f3f.json") == ["turn_started"]
    assert TurnGate.get_instance().current("tc-f3f.json") is not None
