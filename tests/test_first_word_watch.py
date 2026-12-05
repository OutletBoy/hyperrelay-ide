"""slowwait -- a reply that has not started yet is shown as waiting, and Stop ends the wait.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-slowwait-a-slow-start-is-shown-and-stop-works.md

The watch (server/engine_rebuild/first_word_watch.py) sits around each attempt
of the one send every provider passes through (api_client._retry_on_transient,
which the key pool runs per key). These tests drive it directly with a fake
clock, then through the real entry (stream_turn -> stream_api_call -> the
Google arm, the bridge replaced by a fake that never touches the network),
and through the real pump (run_sse_loop) for Stop.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild import api_client, first_word_watch as fww, google_stream
from server.engine_rebuild import key_pool_stream as kps, stop_broker
from server.engine_rebuild.key_pool_errors import NOT_KEY_SPECIFIC, classify
from server.engine_rebuild.key_pool_state import KeyPoolState
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import (
    AttemptDropped,
    CacheTokensUsed,
    InputTokensUsed,
    KeyRotated,
    OutputTokensUsed,
    ProviderWaiting,
    TextDelta,
    ThinkingDelta,
    TurnComplete,
    TurnError,
)
from server.engine_rebuild.turn_handler import StreamRestarted, stream_turn
from test_keypool_stream import _ctx, _k, _pool, _rate

SESSION = "kp-session"


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    stop_broker.clear_stop("")
    yield
    stop_broker.clear_stop(SESSION)
    stop_broker.clear_stop("")


# -- fakes -----------------------------------------------------------------------

class StepClock:
    """A monotonic stand-in: every read moves time on by ``step`` seconds and
    runs the hooks whose time has come (``at(t, fn)``)."""

    def __init__(self, step=2.0, start=500.0):
        self.now, self.step, self.start = start - step, step, start
        self.hooks: list = []

    def at(self, seconds, fn):
        self.hooks.append([self.start + seconds, fn])

    def __call__(self):
        self.now += self.step
        for hook in list(self.hooks):
            if self.now >= hook[0]:
                self.hooks.remove(hook)
                hook[1]()
        return self.now


class SlowBridge:
    """A provider bridge that says nothing until ``gate`` opens (or forever),
    then yields ``events``. Records whether it was closed, and how."""

    def __init__(self, events=(), raise_first=None):
        self.events = list(events)
        self.raise_first = raise_first
        self.calls = 0
        self.closed = 0
        self.gate: asyncio.Event | None = None
        self.never = False

    def open(self):
        if self.gate is not None:
            self.gate.set()

    async def __call__(self, context):
        self.calls += 1
        self.gate = asyncio.Event()
        try:
            if self.raise_first is not None:
                raise self.raise_first
            if self.never:
                await asyncio.sleep(3600)
            await self.gate.wait()
            for event in self.events:
                yield event
        finally:
            self.closed += 1


def _context(provider=Provider.GOOGLE, session=SESSION):
    return SimpleNamespace(session_id=session, model_config=SimpleNamespace(provider=provider))


def _watch(bridge, context=None, clock=None, **kw):
    kw.setdefault("tick", 0.001)
    kw.setdefault("notice_after", 10.0)
    kw.setdefault("ceiling", 600.0)
    return fww.watch(bridge, context or _context(), clock=clock or StepClock(), **kw)


def _run(agen):
    async def go():
        return [e async for e in agen]
    return asyncio.run(go())


def _waits(events):
    return [e for e in events if isinstance(e, ProviderWaiting)]


# -- item 1: the watch ------------------------------------------------------------

def test_a_first_word_at_9_s_never_shows_a_notice():
    bridge = SlowBridge([TextDelta(text="hi"), TextDelta(text=" there")])
    clock = StepClock(step=1.0)
    clock.at(9, bridge.open)
    out = _run(_watch(bridge, clock=clock))
    assert out == [TextDelta(text="hi"), TextDelta(text=" there")]
    assert bridge.closed == 1


def test_a_first_word_at_30_s_shows_notices_then_the_content_untouched():
    after = [TextDelta(text="a"), ThinkingDelta(thinking="b"), TextDelta(text="c")]
    bridge = SlowBridge(after)
    clock = StepClock()
    clock.at(30, bridge.open)
    out = _run(_watch(bridge, clock=clock))
    waits = _waits(out)
    assert waits, "a 30 s start shows the waiting line"
    assert waits[0].waited_s >= 10.0, "nothing is shown before 10 s"
    assert all(w.provider_label == "Google" for w in waits)
    assert [w.waited_s for w in waits] == sorted(w.waited_s for w in waits)
    assert out[len(waits):] == after, "every event after the first word passes as it came"


def test_the_notice_is_sent_again_each_tick_while_the_wait_goes_on():
    bridge = SlowBridge([TextDelta(text="x")])
    clock = StepClock(step=2.0)
    clock.at(20, bridge.open)
    waits = _waits(_run(_watch(bridge, clock=clock)))
    assert [w.waited_s for w in waits] == [10.0, 12.0, 14.0, 16.0, 18.0, 20.0]


def test_a_thinking_only_start_counts_as_the_first_word():
    bridge = SlowBridge([ThinkingDelta(thinking="hm")])
    clock = StepClock()
    clock.at(4, bridge.open)
    assert _run(_watch(bridge, clock=clock)) == [ThinkingDelta(thinking="hm")]


def test_a_provider_that_fails_at_once_is_unchanged_and_shows_no_notice():
    err = TurnError(code="bad_request", message="400", retriable=False, status=400)
    bridge = SlowBridge(raise_first=err)

    async def go():
        got = []
        with pytest.raises(TurnError) as caught:
            async for e in _watch(bridge):
                got.append(e)
        return got, caught.value
    got, raised = asyncio.run(go())
    assert got == [] and raised is err


def test_a_provider_that_ends_with_nothing_ends_cleanly():
    bridge = SlowBridge([])
    clock = StepClock()
    clock.at(4, bridge.open)
    assert _run(_watch(bridge, clock=clock)) == []


def test_stop_during_the_wait_closes_the_provider_within_one_tick_and_is_no_error():
    bridge = SlowBridge([TextDelta(text="never")])
    clock = StepClock()
    clock.at(14, lambda: stop_broker.set_stop(SESSION))
    seen_closed = []

    async def go():
        out = []
        async for e in _watch(bridge, clock=clock):
            out.append(e)
            seen_closed.append(bridge.closed)
        return out
    out = asyncio.run(go())
    assert not any(isinstance(e, TurnError) for e in out), "a Stop is never an error"
    assert not any(isinstance(e, TextDelta) for e in out)
    assert bridge.closed == 1
    # the event that wakes the pump comes after the provider was closed
    assert seen_closed[-1] == 1 and isinstance(out[-1], ProviderWaiting)
    # the tick that saw the Stop is the last: no notice sent after it
    assert out[-1].waited_s <= 16.0


def test_stop_before_any_notice_also_ends_the_wait():
    bridge = SlowBridge([TextDelta(text="never")])
    clock = StepClock()
    clock.at(4, lambda: stop_broker.set_stop(SESSION))
    out = _run(_watch(bridge, clock=clock))
    assert bridge.closed == 1
    assert len(out) == 1 and isinstance(out[0], ProviderWaiting), "one event, so the pump hears the Stop"


def test_a_session_with_no_id_never_reads_a_stop():
    bridge = SlowBridge([TextDelta(text="ok")])
    clock = StepClock()
    stop_broker.set_stop("")
    clock.at(6, bridge.open)
    assert _run(_watch(bridge, _context(session=""), clock=clock)) == [TextDelta(text="ok")]


def test_the_ceiling_ends_the_attempt_with_one_clear_error_and_closes_the_provider():
    bridge = SlowBridge([TextDelta(text="never")])
    clock = StepClock(step=60.0)

    async def go():
        got = []
        with pytest.raises(TurnError) as caught:
            async for e in _watch(bridge, clock=clock):
                got.append(e)
        return got, caught.value
    got, err = asyncio.run(go())
    assert err.code == "provider_no_start" and err.retriable is False
    assert err.message == ("Google did not start answering in 10 minutes. "
                           "Try again, or pick a faster model.")
    assert bridge.closed == 1
    assert all(w.waited_s < 600.0 for w in _waits(got))


def test_the_ceiling_is_never_a_key_failure_for_any_provider():
    err = fww.no_start_error("Google")
    for provider in Provider:
        verdict = classify(err, provider)
        assert verdict.kind == NOT_KEY_SPECIFIC and not verdict.key_specific, provider
        assert not verdict.transient, provider


def test_the_page_closing_mid_wait_closes_the_provider():
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True

    async def go():
        agen = _watch(bridge, clock=StepClock())
        first = await agen.__anext__()
        await agen.aclose()
        return first
    assert isinstance(asyncio.run(go()), ProviderWaiting)
    assert bridge.closed == 1


def test_the_provider_is_closed_when_the_reply_is_cut_after_the_first_word():
    bridge = SlowBridge([TextDelta(text="a"), TextDelta(text="b")])
    clock = StepClock()
    clock.at(2, bridge.open)

    async def go():
        agen = _watch(bridge, clock=clock)
        first = await agen.__anext__()
        await agen.aclose()
        return first
    assert asyncio.run(go()) == TextDelta(text="a")
    assert bridge.closed == 1


def test_a_clock_set_back_never_shows_less_time_or_a_negative_wait():
    bridge = SlowBridge([TextDelta(text="x")])
    reads = iter([100.0, 112.0, 90.0, 80.0, 116.0, 118.0])

    def clock():
        value = next(reads)
        if value == 118.0:
            bridge.open()
        return value
    waits = _waits(_run(_watch(bridge, clock=clock)))
    assert [w.waited_s for w in waits] == [12.0, 12.0, 12.0, 16.0, 18.0]


def test_the_watch_times_with_a_monotonic_clock_by_default():
    assert fww._clock is time.monotonic


def test_the_label_is_the_plain_provider_name_or_the_model():
    assert fww.provider_label(_context(Provider.GOOGLE)) == "Google"
    assert fww.provider_label(_context(Provider.ANTHROPIC)) == "Anthropic"
    assert fww.provider_label(_context("xai")) == "xAI"
    for unknown in (Provider.UNKNOWN, "no-such-provider", None):
        assert fww.provider_label(_context(unknown)) == "the model"
    assert fww.provider_label(object()) == "the model"
    assert fww.no_start_error("the model").message.startswith("The model did not start")
    assert fww.no_start_error("xAI").message.startswith("xAI did not start")
    assert fww.no_start_error("an OpenAI-compatible service").message.startswith(
        "An OpenAI-compatible service did not start")


def test_every_provider_has_a_label_and_every_word_is_ascii():
    for provider in Provider:
        label = fww.provider_label(_context(provider))
        assert label and label.isascii()
        event = fww.waiting(label, 12.0)
        assert event.message.isascii() and label.lower() in event.message.lower()
        assert fww.no_start_error(label).message.isascii()


# -- item 3: the event on the wire -----------------------------------------------

def test_the_event_is_a_wire_frame_and_passes_through_the_turn_unsaved():
    event = fww.waiting("Google", 40.0)
    frame = format_sse_event(event)
    assert frame.startswith("event: provider_waiting\n")
    data = json.loads(frame.split("data: ", 1)[1])
    assert data == {"provider_label": "Google", "waited_s": 40.0, "message": event.message}

    async def bridge(_ctx):
        yield event
        yield TextDelta(text="hi")
    out = _run(stream_turn(_ctx(None), bridge))
    assert event in out
    result = next(e for e in out if isinstance(e, TurnComplete)).result
    assert result.response_text == "hi", "the notice is never part of the reply"


# -- through the real entry --------------------------------------------------------

def _fast(monkeypatch, tick=0.001, notice=10.0, ceiling=600.0, clock=None):
    monkeypatch.setattr(fww, "WAIT_TICK_S", tick)
    monkeypatch.setattr(fww, "NOTICE_AFTER_S", notice)
    monkeypatch.setattr(fww, "FIRST_WORD_CEILING_S", ceiling)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    if clock is not None:
        monkeypatch.setattr(fww, "_clock", clock)


class ScriptedSlow:
    """Each call answers from the next script: ("raise", err) | ("slow", seconds, events)
    | ("never",). ``clock`` opens the gate when the call's time has come."""

    def __init__(self, clock, *scripts):
        self.clock, self.scripts, self.calls, self.closed = clock, list(scripts), [], 0

    async def __call__(self, context):
        script = self.scripts.pop(0) if len(self.scripts) > 1 else self.scripts[0]
        self.calls.append(getattr(context, "api_key", ""))
        gate = asyncio.Event()
        try:
            if script[0] == "raise":
                raise script[1]
            if script[0] == "never":
                await asyncio.sleep(3600)
            self.clock.at(self.clock.now - self.clock.start + script[1], gate.set)
            await gate.wait()
            for event in script[2]:
                yield event
        finally:
            self.closed += 1


def _turn(monkeypatch, context, bridge):
    monkeypatch.setattr(google_stream, "stream_google", bridge)
    return _run(stream_turn(context, api_client.stream_api_call))


def test_a_same_key_retry_restarts_the_count(monkeypatch):
    clock = StepClock()
    _fast(monkeypatch, clock=clock)
    passing = TurnError(code="server_error", message="503", retriable=True, status=503)
    first = {"done": False}

    async def bridge(context):
        if not first["done"]:
            first["done"] = True
            gate = asyncio.Event()
            clock.at(clock.now - clock.start + 14, gate.set)
            await gate.wait()
            raise passing
        gate = asyncio.Event()
        clock.at(clock.now - clock.start + 14, gate.set)
        await gate.wait()
        yield TextDelta(text="ok")
    out = _run(api_client._retry_on_transient(bridge, _context()))
    restart = next(i for i, e in enumerate(out) if isinstance(e, StreamRestarted))
    before, after = _waits(out[:restart]), _waits(out[restart:])
    assert before and after
    assert after[0].waited_s < before[-1].waited_s + 2.0 and after[0].waited_s == 10.0
    assert out[-1] == TextDelta(text="ok")


def test_the_ceiling_is_not_retried_on_the_same_key(monkeypatch):
    clock = StepClock(step=60.0)
    _fast(monkeypatch, clock=clock)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    out = _run(api_client._retry_on_transient(bridge, _context()))
    assert bridge.calls == 1
    assert [e.code for e in out if isinstance(e, TurnError)] == ["provider_no_start"]
    assert not any(isinstance(e, StreamRestarted) for e in out)


def test_single_key_slow_start_through_the_real_entry(monkeypatch):
    clock = StepClock()
    _fast(monkeypatch, clock=clock)
    bridge = ScriptedSlow(clock, ("slow", 30, [TextDelta(text="hello")]))
    out = _turn(monkeypatch, _ctx(None), bridge)
    waits = _waits(out)
    assert waits and waits[0].provider_label == "Google"
    result = next(e for e in out if isinstance(e, TurnComplete)).result
    assert result.response_text == "hello"
    assert not any(isinstance(e, AttemptDropped) for e in out)


def _spy_state(handle):
    seen = []
    state = handle.state
    for name in ("record_success", "record_failure"):
        real = getattr(state, name)

        def spy(*a, _n=name, _r=real, **k):
            seen.append(_n)
            return _r(*a, **k)
        setattr(state, name, spy)
    return seen


def test_the_ceiling_in_a_pool_is_one_error_no_rotation_no_key_marked(tmp_path, monkeypatch):
    clock = StepClock(step=60.0)
    _fast(monkeypatch, clock=clock)
    handle = kps.KeyPoolHandle(_pool(3), KeyPoolState(str(tmp_path)))
    seen = _spy_state(handle)
    bridge = ScriptedSlow(clock, ("never",))
    out = _turn(monkeypatch, _ctx(handle), bridge)
    errors = [e for e in out if isinstance(e, TurnError)]
    assert [e.code for e in errors] == ["provider_no_start"]
    assert not any(isinstance(e, KeyRotated) for e in out)
    assert bridge.calls == [_k(1)], "one key, one send: the hold is the model's, not the key's"
    assert seen == [], "no key is marked failed (nor counted as a success)"


def test_a_pools_next_key_gets_a_fresh_watch(tmp_path, monkeypatch):
    clock = StepClock()
    _fast(monkeypatch, clock=clock)
    monkeypatch.setattr(kps, "_sleep", lambda s: asyncio.sleep(0))
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path)))
    bridge = ScriptedSlow(clock, ("raise", _rate()), ("slow", 14, [TextDelta(text="key two")]))
    out = _turn(monkeypatch, _ctx(handle), bridge)
    assert bridge.calls == [_k(1), _k(2)]
    rotated = next(i for i, e in enumerate(out) if isinstance(e, KeyRotated))
    waits = _waits(out[rotated:])
    assert waits and waits[0].waited_s == 10.0
    assert next(e for e in out if isinstance(e, TurnComplete)).result.response_text == "key two"


# -- Stop through the real pump ----------------------------------------------------

def _pump(monkeypatch, context, bridge, stop_after=0.3):
    from server.routes import engine_rebuild_stream as route
    monkeypatch.setattr(google_stream, "stream_google", bridge)

    async def session(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    timer = threading.Timer(stop_after, stop_broker.set_stop, args=(SESSION,))
    began = time.monotonic()
    timer.start()
    try:
        with patch.object(route, "run_agent_session", side_effect=session):
            parts, _id, _gone, stopped = route.run_sse_loop(
                handler=handler, config=MagicMock(), tool_ctx=tool_ctx, dispatcher_fn=MagicMock())
    finally:
        timer.cancel()
    return parts, stopped, frames, time.monotonic() - began


def test_stop_during_a_silent_wait_reaches_the_pump_and_closes_the_provider(monkeypatch):
    _fast(monkeypatch, tick=0.05, notice=0.1)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    parts, stopped, frames, took = _pump(monkeypatch, _ctx(None), bridge)
    assert stopped is True
    assert took < 2.0, "Stop is heard within a tick, not when the provider starts"
    assert bridge.closed == 1, "the provider call is closed"
    assert any(f.startswith("event: provider_waiting") for f in frames)
    assert not any(f.startswith("event: turn_error") for f in frames), "no error card"
    assert "provider_waiting" not in json.dumps(parts) and "Waiting for" not in json.dumps(parts)


def test_stop_before_the_first_notice_still_reaches_the_pump(monkeypatch):
    _fast(monkeypatch, tick=0.05, notice=60.0)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    _parts, stopped, frames, took = _pump(monkeypatch, _ctx(None), bridge)
    assert stopped is True and took < 2.0 and bridge.closed == 1
    assert not any(f.startswith("event: turn_error") for f in frames)


def test_stop_during_a_pool_keys_wait_leaves_the_pool_untouched(tmp_path, monkeypatch):
    _fast(monkeypatch, tick=0.05, notice=0.1)
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path)))
    seen = _spy_state(handle)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    _parts, stopped, frames, took = _pump(monkeypatch, _ctx(handle), bridge)
    assert stopped is True and took < 2.0 and bridge.closed == 1
    assert seen == [], "a Stop is not a key failure (nor a success)"
    assert not any(f.startswith("event: key_rotated") or f.startswith("event: pool_paused")
                   for f in frames)
    assert not any(f.startswith("event: turn_error") for f in frames)


# == fix round 1 (plan "Fix round 1"; SUPERVISOR 2026-10-29) ==========================

def _bounded(agen, limit=5.0):
    """Collect *agen*, failing (TimeoutError) instead of hanging when it never ends."""
    async def go():
        return [e async for e in agen]
    return asyncio.run(asyncio.wait_for(go(), limit))


def _usage():
    return [InputTokensUsed(tokens=1200),
            CacheTokensUsed(cache_written_tokens=0, cache_read_tokens=900,
                            uncached_input_tokens=300, source_fields=("cache_read_input_tokens",))]


class UsageFirstBridge(SlowBridge):
    """Anthropic-shaped: the usage at message_start comes before the model writes
    anything (anthropic_stream sends it first), then silence until the gate."""

    def __init__(self, events=(), usage=None, hold=None):
        super().__init__(events)
        self.usage = list(_usage() if usage is None else usage)
        self.hold = hold

    async def __call__(self, context):
        self.calls += 1
        self.gate = asyncio.Event()
        try:
            for event in self.usage:
                yield event
            if self.hold is not None:
                await asyncio.sleep(self.hold)
            elif self.never:
                await asyncio.sleep(3600)
            else:
                await self.gate.wait()
            for event in self.events:
                yield event
        finally:
            self.closed += 1


def _not_waits(events):
    return [e for e in events if not isinstance(e, ProviderWaiting)]


# -- ruling 1: usage first is not a start -------------------------------------------

def test_usage_first_is_not_a_start_stop_is_heard_and_the_usage_still_arrives_in_order():
    bridge = UsageFirstBridge([TextDelta(text="never")])
    bridge.never = True
    clock = StepClock()
    clock.at(14, lambda: stop_broker.set_stop(SESSION))
    out = _bounded(_watch(bridge, clock=clock))
    assert bridge.closed == 1, "Stop closed the provider within one tick"
    assert _not_waits(out) == bridge.usage, "the usage arrives, in the order it was sent"
    assert isinstance(out[-1], ProviderWaiting), "the last event wakes the pump"
    assert out[-1].waited_s <= 16.0


def test_usage_is_held_and_sent_just_before_the_first_word():
    bridge = UsageFirstBridge([TextDelta(text="hi"), TextDelta(text="!")])
    clock = StepClock()
    clock.at(30, bridge.open)
    out = _bounded(_watch(bridge, clock=clock))
    waits = _waits(out)
    assert waits and waits[0].waited_s == 10.0, "the wait is shown though usage came first"
    assert out[len(waits):] == bridge.usage + [TextDelta(text="hi"), TextDelta(text="!")]


def test_usage_then_a_quick_first_word_shows_no_notice():
    bridge = UsageFirstBridge([ThinkingDelta(thinking="hm")])
    clock = StepClock()
    clock.at(4, bridge.open)
    assert _bounded(_watch(bridge, clock=clock)) == bridge.usage + [ThinkingDelta(thinking="hm")]


def test_a_stream_of_only_usage_ends_with_its_usage():
    bridge = UsageFirstBridge([])
    clock = StepClock()
    clock.at(4, bridge.open)
    assert _bounded(_watch(bridge, clock=clock)) == bridge.usage


def test_usage_then_a_provider_error_delivers_the_usage_then_raises():
    err = TurnError(code="server_error", message="500", retriable=True, status=500)

    async def bridge(_context):
        for event in _usage():
            yield event
        raise err

    async def go():
        got = []
        with pytest.raises(TurnError) as caught:
            async for e in _watch(bridge):
                got.append(e)
        return got, caught.value
    got, raised = asyncio.run(asyncio.wait_for(go(), 5.0))
    assert got == _usage() and raised is err


def test_usage_then_the_ceiling_delivers_the_usage_then_the_no_start_error():
    bridge = UsageFirstBridge([TextDelta(text="never")])
    bridge.never = True
    clock = StepClock(step=60.0)

    async def go():
        got = []
        with pytest.raises(TurnError) as caught:
            async for e in _watch(bridge, clock=clock):
                got.append(e)
        return got, caught.value
    got, err = asyncio.run(asyncio.wait_for(go(), 5.0))
    assert err.code == "provider_no_start" and bridge.closed == 1
    assert _not_waits(got) == bridge.usage


def test_the_held_events_are_exactly_the_token_accounting_events():
    """ADR-072 enforcer: the set is checked against stream_events, so a new usage
    event must join it or this goes red."""
    from server.engine_rebuild import stream_events
    usage = {obj for name, obj in vars(stream_events).items()
             if isinstance(obj, type) and name.endswith("TokensUsed")}
    assert usage == {InputTokensUsed, OutputTokensUsed, CacheTokensUsed}
    assert set(fww.USAGE_EVENTS) == usage


def test_stop_after_usage_first_reaches_the_pump_within_a_tick(monkeypatch):
    _fast(monkeypatch, tick=0.05, notice=0.1)
    bridge = UsageFirstBridge([TextDelta(text="late")], usage=[InputTokensUsed(tokens=50)], hold=3.0)
    _parts, stopped, frames, took = _pump(monkeypatch, _ctx(None), bridge)
    assert stopped is True and bridge.closed == 1
    assert took < 2.0, "Stop is heard within a tick though usage came first"
    assert not any(f.startswith("event: turn_error") for f in frames)


# -- ruling 2: the watch is always closed -------------------------------------------

def _close_mid_wait(monkeypatch, context, bridge):
    """Pull the turn to its first waiting notice, close it from outside (the page
    went away) and report, before the loop turns again, what is left."""
    monkeypatch.setattr(google_stream, "stream_google", bridge)

    async def go():
        agen = stream_turn(context, api_client.stream_api_call)
        first = await agen.__anext__()
        await agen.aclose()
        left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        return first, bridge.closed, left
    return asyncio.run(go())


def test_closing_the_turn_mid_wait_closes_the_provider_and_leaves_no_task(monkeypatch):
    _fast(monkeypatch, tick=0.01, notice=0.0)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    first, closed, left = _close_mid_wait(monkeypatch, _ctx(None), bridge)
    assert isinstance(first, ProviderWaiting)
    assert closed == 1, "the provider call is closed by the close itself"
    assert left == [], "no pending pull is left behind"


def test_closing_a_pooled_turn_mid_wait_closes_the_provider_and_leaves_no_task(tmp_path, monkeypatch):
    _fast(monkeypatch, tick=0.01, notice=0.0)
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path)))
    seen = _spy_state(handle)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    first, closed, left = _close_mid_wait(monkeypatch, _ctx(handle), bridge)
    assert isinstance(first, ProviderWaiting)
    assert closed == 1 and left == []
    assert seen == [], "a closed turn is neither a key failure nor a success"


def test_a_private_loop_closed_mid_wait_leaves_no_unawaited_close(monkeypatch):
    """The pump's own shape: a private loop, the turn closed, then the loop closed.
    Nothing is left for a finalizer that will never run."""
    import gc
    import warnings
    _fast(monkeypatch, tick=0.01, notice=0.0)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    monkeypatch.setattr(google_stream, "stream_google", bridge)
    loop = asyncio.new_event_loop()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            agen = stream_turn(_ctx(None), api_client.stream_api_call)
            first = loop.run_until_complete(agen.__anext__())
            loop.run_until_complete(agen.aclose())
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
        finally:
            loop.close()
        del agen
        gc.collect()
    assert isinstance(first, ProviderWaiting)
    assert bridge.closed == 1 and pending == []
    assert not [w for w in caught if "never awaited" in str(w.message)], [str(w.message) for w in caught]


# -- ruling 3: a Stop is never a key success ----------------------------------------

def test_a_stopped_pooled_send_pulled_on_records_no_success(tmp_path, monkeypatch):
    clock = StepClock()
    _fast(monkeypatch, clock=clock)
    clock.at(14, lambda: stop_broker.set_stop(SESSION))
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path)))
    seen = _spy_state(handle)
    bridge = SlowBridge([TextDelta(text="never")])
    bridge.never = True
    out = _bounded(kps.stream_pooled(bridge, _ctx(handle), handle,
                                     retry=api_client._retry_on_transient))
    assert bridge.closed == 1 and isinstance(out[-1], ProviderWaiting)
    assert seen == [], "a Stop is not the key's success"


def test_negative_a_pooled_send_that_finishes_still_records_its_success(tmp_path, monkeypatch):
    clock = StepClock()
    _fast(monkeypatch, clock=clock)
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path)))
    seen = _spy_state(handle)
    bridge = SlowBridge([TextDelta(text="done")])
    clock.at(4, bridge.open)
    out = _bounded(kps.stream_pooled(bridge, _ctx(handle), handle,
                                     retry=api_client._retry_on_transient))
    assert TextDelta(text="done") in out
    assert seen == ["record_success"]


# -- ruling 6: the provider names live in the engine --------------------------------

def test_the_provider_names_live_in_the_engine_and_the_route_re_exports_them():
    from server.engine_rebuild import provider_names
    from server.routes import stream_refusal
    assert stream_refusal.PROVIDER_NAMES is provider_names.PROVIDER_NAMES
    assert set(provider_names.PROVIDER_NAMES) == {p.value for p in Provider}


def test_the_watch_never_imports_the_routes():
    """Tier B tripwire: the engine must not import routes (fix round 1, ruling 6)."""
    source = open(fww.__file__, encoding="utf-8").read()
    assert "server.routes" not in source


class FirstWordThenSilence:
    """A bridge that says its first word and then nothing, ever. Records its close."""

    def __init__(self):
        self.closed = 0

    async def __call__(self, context):
        try:
            yield TextDelta(text="first")
            await asyncio.sleep(3600)
        finally:
            self.closed += 1


@pytest.mark.parametrize("pooled", [False, True], ids=["single-key", "pool"])
def test_closing_the_turn_mid_reply_closes_the_provider_at_once(tmp_path, monkeypatch, pooled):
    """Past the first word the watch steps aside; a close still reaches the bridge
    through every layer (the pool's per-key attempt included), not a finalizer."""
    _fast(monkeypatch, tick=0.01)
    handle = kps.KeyPoolHandle(_pool(2), KeyPoolState(str(tmp_path))) if pooled else None
    bridge = FirstWordThenSilence()
    monkeypatch.setattr(google_stream, "stream_google", bridge)

    async def go():
        agen = stream_turn(_ctx(handle), api_client.stream_api_call)
        async for event in agen:
            if isinstance(event, TextDelta):
                break
        await agen.aclose()
        left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        return bridge.closed, left
    closed, left = asyncio.run(go())
    assert closed == 1 and left == []


@pytest.mark.parametrize("provider, code", [(Provider.BEDROCK, "provider_not_implemented"),
                                            (Provider.UNKNOWN, "unknown_provider")])
def test_the_fork_still_ends_a_provider_it_cannot_send_to_with_one_error(provider, code):
    """The fork now picks a bridge first (``_pick_bridge``); a provider with no
    bridge still gets exactly one non-retriable error, and no send is made."""
    import dataclasses
    ctx = _ctx(None)
    ctx = dataclasses.replace(ctx, model_config=dataclasses.replace(ctx.model_config, provider=provider))
    out = _run(api_client.stream_api_call(ctx))
    assert [(e.code, e.retriable) for e in out] == [(code, False)]
