"""keypool-a2 -- a reply sent through a key pool, in the stream path.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-
rotation-in-the-engine.md (decisions 2, 6, 7, 10; folds 1-6; the Done-test).
Every provider answer here is a fake bridge raising the TurnError a real bridge
raises (status, body, wait); no network, no real key. The pool's state lives in
a temporary relay folder with a fake clock, and the wait's sleep moves that
clock, so laps that take minutes run in milliseconds.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild import api_client, google_stream, key_pool_stream as kps, stop_broker
from server.engine_rebuild.key_pool_errors import CANNOT_REACH_MODEL, CREDIT, RATE, classify
from server.engine_rebuild.key_pool_state import HOUR_S, KeyPoolState, Paused
from server.key_pool_store import PoolMember, PoolRefusal, ResolvedPool
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import (
    AttemptDropped,
    InputTokensUsed,
    KeyRotated,
    KeyWaiting,
    ModelNotice,
    ModelRefusal,
    PoolPaused,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnComplete,
    TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind

ROOT = Path(__file__).resolve().parents[1]
GEMINI = "gemini-2.5-flash"
CLAUDE = "claude-sonnet-4-6"

# -- recorded-shape provider errors ---------------------------------------------

GOOGLE_RATE = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                    "message": "Resource has been exhausted (e.g. check quota)."}})
GOOGLE_PREPAY = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                      "message": "Your prepayment credits depleted. Add credits to continue."}})
BAD_REQUEST = json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                    "message": "Request contains an invalid argument."}})
NOT_FOUND = json.dumps({"error": {"code": 404, "status": "NOT_FOUND",
                                  "message": "models/gemini-9 is not found for API version v1beta."}})
SERVER_DOWN = json.dumps({"error": {"code": 503, "status": "UNAVAILABLE", "message": "The model is overloaded."}})


def _rate(retry_after=None):
    return TurnError("client_error", "429 Too Many Requests", retriable=True,
                     upstream_body=GOOGLE_RATE, status=429, retry_after_s=retry_after)


def _credit():
    return TurnError("client_error", "429 prepayment", retriable=True,
                     upstream_body=GOOGLE_PREPAY, status=429)


def _bad_request():
    return TurnError("client_error", "400 invalid argument", retriable=False,
                     upstream_body=BAD_REQUEST, status=400)


def _not_found():
    return TurnError("client_error", "404 not found", retriable=False,
                     upstream_body=NOT_FOUND, status=404)


def _server_down():
    return TurnError("server_error", "503 overloaded", retriable=True,
                     upstream_body=SERVER_DOWN, status=503)


def _free_tier_zero():
    """argonrow's live refusal (2026-10-25): google_stream marks it final."""
    rec = json.loads((ROOT / "docs/superpowers/handbacks/"
                      "2026-10-25-argonrow-free-key-refusal.json").read_text(encoding="utf-8"))
    raw = rec["provider_error"]["details"]["message"]
    return TurnError("client_error", "429 free tier", retriable=False, upstream_body=raw, status=429)


def test_the_recorded_bodies_mean_what_these_tests_say():
    assert classify(_rate(), "google").kind == RATE
    assert classify(_credit(), "google").kind == CREDIT
    assert classify(_free_tier_zero(), "google").kind == CANNOT_REACH_MODEL
    for err in (_bad_request(), _not_found(), _server_down()):
        assert not classify(err, "google").key_specific
    assert classify(_server_down(), "google").transient


# -- the pool, its clock and a scripted provider --------------------------------

class Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


def _pool(n=3, provider="google", projects=False, name="Work"):
    members = tuple(PoolMember("m%d" % i, "Key %d" % i, "fixture-key-%d" % i,
                               "proj-%d" % i if projects else "") for i in range(1, n + 1))
    return ResolvedPool("pool_w", name, provider, members)


def _handle(tmp_path, clock, n=3, provider="google", projects=False, reload=None, state=None):
    state = state or KeyPoolState(str(tmp_path), clock=clock)
    return kps.KeyPoolHandle(_pool(n, provider, projects), state, reload=reload)


def _ctx(handle=None, model=GEMINI, api_key="", session="kp-session"):
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(model),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=session,
        api_key=api_key or (handle.current().api_key if handle else "single-fixture-key"),
        key_pool=handle,
    )


class Provider:
    """A fake bridge: each key answers from its own script, one step a call.
    A step is an exception to raise, a list of events to yield, or a list
    ending in an exception (events, then the error)."""

    def __init__(self, clock=None, **scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.calls: list[tuple[str, str, float]] = []
        self.clock = clock or Clock()

    async def __call__(self, context):
        key = context.api_key
        self.calls.append((key, context.vertex_project, self.clock()))
        script = self.scripts.get(key) or [[TextDelta(text="(no script)")]]
        step = script.pop(0) if len(script) > 1 else script[0]
        steps = step if isinstance(step, list) else [step]
        for item in steps:
            if isinstance(item, BaseException):
                raise item
            yield item

    def keys(self):
        return [c[0] for c in self.calls]


def _fake_sleep(clock, log=None, on_tick=None):
    async def _sleep(seconds):
        if log is not None:
            log.append(seconds)
        clock.now += seconds
        if on_tick is not None:
            on_tick(clock.now)
    return _sleep


def _k(i):
    return "fixture-key-%d" % i


def _collect(agen):
    async def _run():
        return [e async for e in agen]
    return asyncio.run(_run())


def _turn(context, monkeypatch, provider, sleep=None):
    """One turn through the real entry: stream_turn -> stream_api_call ->
    the Google arm, with the bridge replaced by the scripted provider."""
    monkeypatch.setattr(google_stream, "stream_google", provider)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    if sleep is not None:
        monkeypatch.setattr(kps, "_sleep", sleep)
    return _collect(stream_turn(context, api_client.stream_api_call))


def _result(events):
    return next(e for e in events if isinstance(e, TurnComplete)).result


def _of(events, kind):
    return [e for e in events if isinstance(e, kind)]


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop("kp-session")
    yield
    stop_broker.clear_stop("kp-session")


# -- the Done-test ---------------------------------------------------------------

def test_done_test_429_then_credit_then_text_is_key_threes_reply(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [_rate()], _k(2): [_credit()],
                                  _k(3): [[TextDelta(text="from key three")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))

    assert _result(events).response_text == "from key three"
    assert provider.keys() == [_k(1), _k(2), _k(3)]          # each key once
    snap = handle.state.snapshot("pool_w", ["m1", "m2", "m3"])
    assert (snap["m1"]["kind"], snap["m1"]["streak"]) == (RATE, 1)
    assert (snap["m2"]["kind"], snap["m2"]["streak"]) == (CREDIT, 1)
    assert snap["m3"]["streak"] == 0 and snap["m3"]["ready_at"] is None
    rotated = _of(events, KeyRotated)
    assert [(r.from_key, r.to_key, r.reason) for r in rotated] == [
        ("Key 1", "Key 2", RATE), ("Key 2", "Key 3", CREDIT)]
    assert not _of(events, StreamRestarted)                   # consumed, never forwarded
    # keypool-c1a: each new send is told to the page; nothing had been shown
    assert [(d.attempt, d.shown) for d in _of(events, AttemptDropped)] == [(2, False), (3, False)]
    assert not _of(events, TurnError)
    state_file = json.loads((tmp_path / "key_pool_state.json").read_text(encoding="utf-8"))
    assert state_file["pools"]["pool_w"]["current"] == "m3"
    assert "fixture-key" not in json.dumps(state_file)       # no key value on disk


def test_done_test_every_key_failing_three_laps_pauses_once(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(i): [_rate()] for i in (1, 2, 3)})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))

    paused = _of(events, PoolPaused)
    assert len(paused) == 1
    assert [r["key"] for r in paused[0].reasons] == ["Key 1", "Key 2", "Key 3"]
    # keypool-c2b item 1: each row carries the member id Continue sends as continue_key
    assert [r["id"] for r in paused[0].reasons] == ["m1", "m2", "m3"]
    assert all(r["kind"] == RATE for r in paused[0].reasons)
    assert paused[0].first_back_at is not None
    assert "All 3 keys in Work are paused" in paused[0].message
    assert len(provider.calls) == 9                            # three laps, no more
    # keypool-c1c (lesson 123, on purpose): the reply ends FINISHED, never an
    # error; completion_detector's own branch keeps it from auto-continuing.
    assert _result(events).stop_reason == "pool_paused"
    _assert_never_inside_a_wait(provider)


def _assert_never_inside_a_wait(provider):
    """Consecutive requests on one key are spaced by at least the lap floor."""
    by_key: dict = {}
    for key, _project, at in provider.calls:
        by_key.setdefault(key, []).append(at)
    for times in by_key.values():
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert gaps == sorted(gaps) and all(g >= 15.0 for g in gaps), gaps


def test_the_loops_own_vertex_wait_rule_is_untouched():
    """Point 21: the engine's pool never reaches into the loop's rules."""
    src = (ROOT / "server/engine_rebuild/key_pool_stream.py").read_text(encoding="utf-8")
    assert "key_rotation" not in src and "api_run_guard" not in src


# -- rotation rules in the stream ------------------------------------------------

def test_a_pool_of_one_key_waits_for_its_retry_after_and_never_rotates(tmp_path, monkeypatch):
    clock = Clock()
    start = clock.now
    handle = _handle(tmp_path, clock, n=1)
    provider = Provider(clock, **{_k(1): [_rate(retry_after=30), [TextDelta(text="back")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))

    assert _result(events).response_text == "back"
    assert provider.calls[1][2] - start >= 30.0               # Retry-After honoured
    assert not _of(events, KeyRotated)
    snap = handle.state.snapshot("pool_w", ["m1"])["m1"]
    assert (snap["kind"], snap["streak"]) == ("", 0)           # the good answer reset the count
    waits = _of(events, KeyWaiting)
    assert waits and all(w.next_try_s <= 30.0 for w in waits)
    assert "Work" in waits[0].message and "fixture-key" not in waits[0].message


def test_negative_without_retry_after_the_lap_floor_still_spaces_the_tries(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)
    provider = Provider(clock, **{_k(1): [_rate(), [TextDelta(text="ok")]]})
    _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.calls[1][2] - provider.calls[0][2] >= 15.0


def test_a_state_that_forgets_a_failure_still_never_hammers_the_key(tmp_path, monkeypatch):
    """Fail closed: even if the state lost the failure (a bug, another
    process's write winning), this reply never re-sends inside a lap floor."""
    clock = Clock()
    start = clock.now
    handle = _handle(tmp_path, clock, n=1)
    monkeypatch.setattr(handle.state, "record_failure", lambda *a, **k: None)

    def stop_later(now):
        if now - start > 40:
            stop_broker.set_stop("kp-session")

    provider = Provider(clock, **{_k(1): [_rate()]})
    _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock, on_tick=stop_later))
    assert 2 <= len(provider.calls) <= 3
    times = [c[2] for c in provider.calls]
    assert all(b - a >= 15.0 for a, b in zip(times, times[1:]))


def test_a_clock_set_back_restarts_this_replys_rest_from_now_never_the_jump(tmp_path, monkeypatch):
    """keypool-a2 CQ nit 2: the reply's own rest (fail closed) is wall-clock;
    a clock set back an hour holds the key one rest period, not the hour."""
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)
    monkeypatch.setattr(handle.state, "record_failure", lambda *a, **k: None)  # only the reply's rest holds
    back = {}

    def set_back_once(now):
        if not back:
            clock.now -= HOUR_S
            back["at"] = clock.now

    provider = Provider(clock, **{_k(1): [_rate(), [TextDelta(text="back")]]})
    events = _turn(_ctx(handle), monkeypatch, provider,
                   _fake_sleep(clock, on_tick=set_back_once))
    assert _result(events).response_text == "back"
    waited = provider.calls[1][2] - back["at"]
    assert kps.LAP_FLOOR_S[0] <= waited <= kps.LAP_FLOOR_S[0] + kps.WAIT_TICK_S, waited


def test_the_wait_ticks_at_most_a_second_apart(tmp_path, monkeypatch):
    clock = Clock()
    slept: list = []
    handle = _handle(tmp_path, clock, n=1)
    provider = Provider(clock, **{_k(1): [_rate(retry_after=5), [TextDelta(text="ok")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock, slept))
    assert slept and max(slept) <= 1.0
    assert len(_of(events, KeyWaiting)) >= 5


def test_a_good_answer_makes_the_key_sticky_for_the_next_chat_on_the_pool(tmp_path, monkeypatch):
    """Decision 4: the current key is per POOL. Two chats share one state."""
    clock = Clock()
    state = KeyPoolState(str(tmp_path), clock=clock)
    first = _handle(tmp_path, clock, state=state)
    provider = Provider(clock, **{_k(1): [_rate()], _k(2): [[TextDelta(text="two")]]})
    _turn(_ctx(first, session="chat-a"), monkeypatch, provider, _fake_sleep(clock))

    second = _handle(tmp_path, clock, state=state)          # another chat, same pool
    assert second.current().id == "m2"
    _turn(_ctx(second, session="chat-b"), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1), _k(2), _k(2)]           # key 1 is never tried again


def test_a_key_back_mid_wait_rejoins_at_once(tmp_path, monkeypatch):
    clock = Clock()
    state = KeyPoolState(str(tmp_path), clock=clock)
    handle = _handle(tmp_path, clock, n=2, state=state)
    start = clock.now
    state.record_failure("pool_w", "m2", RATE, retry_after_s=600)

    def other_chat_succeeds(now):
        if now - start >= 3 and not other_chat_succeeds.done:
            other_chat_succeeds.done = True
            state.record_success("pool_w", "m2", GEMINI)   # another chat got through on key 2
    other_chat_succeeds.done = False

    provider = Provider(clock, **{_k(1): [_rate(retry_after=600)], _k(2): [[TextDelta(text="two")]]})
    events = _turn(_ctx(handle), monkeypatch, provider,
                   _fake_sleep(clock, on_tick=other_chat_succeeds))
    assert _result(events).response_text == "two"
    assert provider.calls[-1][2] - start < 10                 # not the 600 s wait


def test_a_clock_jump_during_the_wait_rechecks_at_once(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)
    jumped = {}

    def jump(now):
        if not jumped:
            jumped["at"] = now
            clock.now += 7200                                  # the machine slept two hours

    provider = Provider(clock, **{_k(1): [_rate(retry_after=900), [TextDelta(text="awake")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock, on_tick=jump))
    assert _result(events).response_text == "awake"
    assert len(_of(events, KeyWaiting)) == 1                   # one tick, then the key was ready


# -- what never rotates -----------------------------------------------------------

@pytest.mark.parametrize("make", [_bad_request, _not_found], ids=["400", "404"])
def test_a_non_key_error_ends_at_once_and_never_rotates(tmp_path, monkeypatch, make):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [make()], _k(2): [[TextDelta(text="never")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1)]
    assert len(_of(events, TurnError)) == 1 and not _of(events, KeyRotated)
    assert handle.state.snapshot("pool_w", ["m1"])["m1"]["streak"] == 0


def _region_429():
    """A 429 every key would get (the provider does not serve the region):
    marked retriable by the bridge, but neither the key's nor passing."""
    return TurnError("client_error", "429 region", retriable=True, status=429,
                     upstream_body='{"error": {"message": "User location is not supported."}}')


def test_an_every_key_error_marked_retriable_ends_at_once_in_a_pool(tmp_path, monkeypatch):
    assert not classify(_region_429(), "google").key_specific
    assert not classify(_region_429(), "google").transient
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [_region_429(), [TextDelta(text="never")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1)]                          # no same-key retry, no rotation
    assert len(_of(events, TurnError)) == 1


def test_negative_the_same_error_on_a_single_key_keeps_todays_retry(monkeypatch):
    provider = Provider(**{"single-fixture-key": [_region_429(), [TextDelta(text="ok")]]})
    events = _turn(_ctx(None), monkeypatch, provider)
    assert provider.keys() == ["single-fixture-key"] * 2
    assert _result(events).response_text == "ok"


def test_each_new_key_is_announced_to_the_turn_with_stream_restarted(tmp_path, monkeypatch):
    """Fold 4: exactly as the retry does today, before every new send."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [_rate()], _k(2): [_credit()],
                                  _k(3): [[TextDelta(text="three")]]})
    monkeypatch.setattr(google_stream, "stream_google", provider)
    monkeypatch.setattr(kps, "_sleep", _fake_sleep(clock))
    raw = _collect(api_client.stream_api_call(_ctx(handle)))
    assert [e.attempt for e in raw if isinstance(e, StreamRestarted)] == [2, 3]


def test_a_server_error_keeps_todays_same_key_retry_in_a_pool(tmp_path, monkeypatch):
    """Decision (a): a 5xx is the provider's, not the key's -- same key, today's retry."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [_server_down(), [TextDelta(text="one again")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1), _k(1)]
    assert _result(events).response_text == "one again"
    assert not _of(events, KeyRotated)


def test_a_refusal_never_rotates(tmp_path, monkeypatch):
    from server.engine_rebuild.refusal import make_refusal
    clock = Clock()
    handle = _handle(tmp_path, clock)
    refusal = make_refusal("google", None, None, "SAFETY")
    provider = Provider(clock, **{_k(1): [[refusal, _rate()]], _k(2): [[TextDelta(text="never")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1)]
    assert _of(events, ModelRefusal) and not _of(events, KeyRotated)
    assert _result(events).stop_reason == "refusal"


# keypool-c1b changed this pin on purpose (lesson 123): a key limit after
# output no longer ends the reply with an error. What the reply KEPT decides
# (plan check folds 4, 6, 10): text is carried on by the next key, a finished
# tool call ends the model call as tool_use, and only reasoning starts again.
# Nothing is shown twice in any of the three.
@pytest.mark.parametrize("shown,keys,text,stop", [
    (TextDelta(text="half a repl"), [_k(1), _k(2)], "half a reply", "end_turn"),
    (ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"}), [_k(1)], "", "tool_use"),
    (ThinkingDelta(thinking="let me think"), [_k(1), _k(2)], "y", "end_turn"),
], ids=["text", "tool_call", "thinking"])
def test_a_key_limit_after_output_carries_on_ends_as_tool_use_or_starts_again(
        tmp_path, monkeypatch, shown, keys, text, stop):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [[shown, _rate()]], _k(2): [[TextDelta(text="y")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == keys
    assert not _of(events, TurnError)
    assert _result(events).response_text == text
    assert _result(events).stop_reason == stop
    assert "".join(e.text for e in _of(events, TextDelta)) == text   # nothing shown twice
    # The key's own limit still counts, so the NEXT reply starts on key 2.
    assert handle.state.snapshot("pool_w", ["m1"])["m1"]["kind"] == RATE


def test_negative_usage_before_the_error_is_not_output_so_the_pool_rotates(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [[InputTokensUsed(tokens=10), _rate()]],
                                  _k(2): [[TextDelta(text="two")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1), _k(2)]
    assert _result(events).response_text == "two"


def test_a_notice_shown_before_a_rotation_is_shown_once(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    note = ModelNotice(text="Your reasoning setting was left off for this model.")
    provider = Provider(clock, **{_k(1): [[note, _rate()]], _k(2): [[note, TextDelta(text="two")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert len(_of(events, ModelNotice)) == 1
    assert _result(events).response_text == "two"


def test_negative_a_different_notice_after_a_rotation_is_still_shown(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [[ModelNotice(text="one"), _rate()]],
                                  _k(2): [[ModelNotice(text="two"), TextDelta(text="ok")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert [n.text for n in _of(events, ModelNotice)] == ["one", "two"]


# -- fold 7: Google's free tier, pooled vs single ----------------------------------

def test_a_free_tier_key_that_cannot_reach_the_model_rotates_in_a_pool(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(1): [_free_tier_zero()], _k(2): [[TextDelta(text="paid key")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.keys() == [_k(1), _k(2)]
    assert _result(events).response_text == "paid key"
    assert _of(events, KeyRotated)[0].reason == CANNOT_REACH_MODEL


def test_negative_a_single_key_free_tier_refusal_stays_final(monkeypatch):
    provider = Provider(**{"single-fixture-key": [_free_tier_zero(), [TextDelta(text="never")]]})
    events = _turn(_ctx(None), monkeypatch, provider)
    assert provider.keys() == ["single-fixture-key"]
    assert len(_of(events, TurnError)) == 1


# -- decision 2: a single-key send is exactly today's ------------------------------

def test_negative_a_single_key_429_still_takes_todays_same_key_retry(monkeypatch):
    busy_body = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                      "message": "Resource exhausted. Please try again later."}})
    busy = TurnError("client_error", "429 Too Many Requests", retriable=True,
                     upstream_body=busy_body, status=429)
    provider = Provider(**{"single-fixture-key": [busy, busy, [TextDelta(text="third time")]]})
    events = _turn(_ctx(None), monkeypatch, provider)
    assert provider.keys() == ["single-fixture-key"] * 3
    assert _result(events).response_text == "third time"
    for kind in (KeyRotated, KeyWaiting, PoolPaused):
        assert not _of(events, kind)                           # no new event, ever


def test_negative_a_single_key_send_never_builds_the_pool_wrapper(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the pool wrapper ran for a single-key send")
    monkeypatch.setattr(kps, "stream_pooled", boom)
    provider = Provider(**{"single-fixture-key": [[TextDelta(text="hi")]]})
    events = _turn(_ctx(None), monkeypatch, provider)
    assert _result(events).response_text == "hi"


# -- decision 7: a Vertex member's project goes with its key -----------------------

def test_a_vertex_members_project_travels_with_its_key(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock, provider="vertex", projects=True)
    provider = Provider(clock, **{_k(1): [_rate()], _k(2): [[TextDelta(text="two")]]})
    _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert [(c[0], c[1]) for c in provider.calls] == [(_k(1), "proj-1"), (_k(2), "proj-2")]


# -- fold 5: one accessor for every side call --------------------------------------

def test_side_calls_read_the_rotated_key_and_project(tmp_path, monkeypatch):
    from server.engine_rebuild.tool_base import ToolContext
    clock = Clock()
    handle = _handle(tmp_path, clock, provider="vertex", projects=True)
    tool_ctx = ToolContext(session_id="kp-session", agent_id="a", working_dir=str(tmp_path),
                           api_key=_k(1), vertex_project="proj-1")
    provider = Provider(clock, **{_k(1): [_rate()], _k(2): [[TextDelta(text="two")]]})
    _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    bound = handle.bind(tool_ctx)
    assert (bound.api_key, bound.vertex_project) == (_k(2), "proj-2")
    assert (handle.current().id, handle.current().name) == ("m2", "Key 2")


# -- unknown provider: the safe floor, never a crash --------------------------------

def _pooled(handle, provider, context, clock):
    return _collect(kps.stream_pooled(provider, context, handle,
                                      retry=api_client._retry_on_transient,
                                      sleep=_fake_sleep(clock)))


def test_an_unknown_provider_pool_rotates_on_a_429(tmp_path, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    clock = Clock()
    handle = _handle(tmp_path, clock, provider="mystery-ai")
    plain_429 = TurnError("http_error", "429", retriable=True, status=429)
    provider = Provider(clock, **{_k(1): [plain_429], _k(2): [[TextDelta(text="two")]]})
    events = _pooled(handle, provider, _ctx(handle), clock)
    assert provider.keys() == [_k(1), _k(2)]
    assert _of(events, KeyRotated)


def test_negative_an_unknown_provider_pool_never_rotates_on_a_403(tmp_path, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    clock = Clock()
    handle = _handle(tmp_path, clock, provider="mystery-ai")
    provider = Provider(clock, **{_k(1): [TurnError("http_error", "403", status=403)],
                                  _k(2): [[TextDelta(text="never")]]})
    events = _pooled(handle, provider, _ctx(handle), clock)
    assert provider.keys() == [_k(1)] and len(_of(events, TurnError)) == 1


# -- the pool edited while a reply waits -------------------------------------------

def test_a_key_added_while_waiting_is_used_at_once(tmp_path, monkeypatch):
    clock = Clock()
    start = clock.now
    bigger = ResolvedPool("pool_w", "Work", "google", _pool(1).members + (
        PoolMember("m9", "New key", "fixture-key-9", ""),))
    reloads = {"n": 0}

    def reload():
        reloads["n"] += 1
        return bigger if clock.now - start >= 2 else _pool(1)

    handle = _handle(tmp_path, clock, n=1, reload=reload)
    provider = Provider(clock, **{_k(1): [_rate(retry_after=600)], "fixture-key-9": [[TextDelta(text="new")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert _result(events).response_text == "new"
    assert provider.calls[-1][2] - start < 10 and reloads["n"] >= 2


def test_a_pool_emptied_while_waiting_ends_with_add_a_key(tmp_path, monkeypatch):
    clock = Clock()
    gone = PoolRefusal("pool_w", "Work has no keys yet. Add a key to Work in Settings.")
    handle = _handle(tmp_path, clock, n=1, reload=lambda: gone)
    provider = Provider(clock, **{_k(1): [_rate(retry_after=600)]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    errors = _of(events, TurnError)
    assert len(errors) == 1 and "Add a key to Work" in errors[0].message
    assert provider.keys() == [_k(1)]


# -- decision 6: Stop works during a wait -------------------------------------------

def test_stop_during_the_wait_ends_the_pool_without_another_request(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)

    def press_stop(now):
        stop_broker.set_stop("kp-session")

    provider = Provider(clock, **{_k(1): [_rate(retry_after=600), [TextDelta(text="never")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock, on_tick=press_stop))
    assert provider.keys() == [_k(1)]
    assert len(_of(events, KeyWaiting)) == 1


def test_stop_during_the_wait_reaches_the_pump_within_about_a_second(tmp_path, monkeypatch):
    """Through the real pump (run_sse_loop): the waiter yields a frame each
    second, so the pump sees Stop between frames; real time, real sleep."""
    from server.routes import engine_rebuild_stream as route
    monkeypatch.setattr(google_stream, "stream_google",
                        Provider(**{_k(1): [_rate(retry_after=600)]}))
    state = KeyPoolState(str(tmp_path))
    handle = kps.KeyPoolHandle(_pool(1), state)
    context = _ctx(handle)

    async def session(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    tool_ctx = MagicMock()
    tool_ctx.session_id = "kp-session"
    timer = threading.Timer(0.3, stop_broker.set_stop, args=("kp-session",))
    began = time.monotonic()
    timer.start()
    try:
        with patch.object(route, "run_agent_session", side_effect=session):
            _parts, _id, _gone, stopped = route.run_sse_loop(
                handler=handler, config=MagicMock(), tool_ctx=tool_ctx, dispatcher_fn=MagicMock())
    finally:
        timer.cancel()
    assert stopped is True
    assert time.monotonic() - began < 2.5
    assert any("event: key_waiting" in f for f in frames)


# -- the events: reach the route, carry names never keys ------------------------------

def test_each_new_event_passes_through_the_turn_and_is_a_wire_frame():
    events_in = [
        KeyRotated(pool_id="p", pool_name="Work", from_key="Key 1", to_key="Key 2", reason=RATE,
                   message="Key 1 hit its rate limit. Going on with Key 2."),
        KeyWaiting(pool_id="p", pool_name="Work", next_try_s=12.0, message="waiting"),
        PoolPaused(pool_id="p", pool_name="Work", message="All 3 keys in Work are paused.",
                   reasons=({"key": "Key 1", "kind": RATE, "back_at": 1.0},), first_back_at=1.0),
    ]

    async def fake_stream(_ctx):
        for e in events_in:
            yield e

    out = _collect(stream_turn(_ctx(None), fake_stream))
    for e in events_in:
        assert e in out
    assert _result(out).stop_reason == "pool_paused"           # keypool-c1c: ends finished
    names = [format_sse_event(e).split("\n", 1)[0] for e in events_in]
    assert names == ["event: key_rotated", "event: key_waiting", "event: pool_paused"]


def test_rotated_and_paused_also_reach_the_page_through_the_real_pump(tmp_path, monkeypatch):
    """keypool-a2 CQ nit 3: KeyRotated and PoolPaused go through run_sse_loop
    as frames, and none of the three EVENTS is saved into the reply; keypool-c1c
    (lesson 123, on purpose): the pause saves its card as the reply's part."""
    from server.routes import engine_rebuild_stream as route
    clock = Clock()
    handle = _handle(tmp_path, clock, n=2)
    monkeypatch.setattr(google_stream, "stream_google",
                        Provider(clock, **{_k(i): [_rate()] for i in (1, 2)}))
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(kps, "_sleep", _fake_sleep(clock))
    context = _ctx(handle)

    async def session(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    tool_ctx = MagicMock()
    tool_ctx.session_id = "kp-session"
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "hi"}]),
                    encoding="utf-8")
    with patch.object(route, "run_agent_session", side_effect=session):
        parts, _id, _gone, stopped = route.run_sse_loop(
            handler=handler, config=MagicMock(), tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
            chat_path=chat)
    names = [f.split("\n", 1)[0] for f in frames]
    for name in ("event: key_rotated", "event: key_waiting", "event: pool_paused"):
        assert name in names, name
    assert names.index("event: key_rotated") < names.index("event: pool_paused")
    assert stopped is False and [p["type"] for p in parts] == ["key_pool_paused"]
    assert "key_rotated" not in chat.read_text(encoding="utf-8")
    assert "key_waiting" not in chat.read_text(encoding="utf-8")
    assert "fixture-key" not in "".join(frames)


def test_a_continued_reply_reaches_the_page_through_the_real_pump_and_saves_one_reply(
        tmp_path, monkeypatch):
    """keypool-c1b: key_rotated then stream_continued as frames; the event is
    never saved, no frame carries a key, and the reply is saved whole."""
    from server.routes import engine_rebuild_stream as route
    clock = Clock()
    handle = _handle(tmp_path, clock, n=2)
    monkeypatch.setattr(google_stream, "stream_google", Provider(clock, **{
        _k(1): [[TextDelta(text="Hello wor"), _rate()]], _k(2): [[TextDelta(text="world.")]]}))
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(kps, "_sleep", _fake_sleep(clock))
    context = _ctx(handle)

    async def session(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    tool_ctx = MagicMock()
    tool_ctx.session_id = "kp-session"
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "hi"}]),
                    encoding="utf-8")
    with patch.object(route, "run_agent_session", side_effect=session):
        parts, _id, _gone, stopped = route.run_sse_loop(
            handler=handler, config=MagicMock(), tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
            chat_path=chat)
    names = [f.split("\n", 1)[0] for f in frames]
    assert names.index("event: key_rotated") < names.index("event: stream_continued")
    assert "event: attempt_dropped" not in names
    assert [p["text"] for p in parts if p["type"] == "text"] == ["Hello world."]
    assert "stream_continued" not in chat.read_text(encoding="utf-8")
    assert "fixture-key" not in "".join(frames)


def test_negative_rotation_and_waiting_alone_do_not_end_the_reply_as_an_error():
    async def fake_stream(_ctx):
        yield KeyWaiting(pool_id="p", pool_name="Work", next_try_s=1.0, message="w")
        yield TextDelta(text="fine")

    out = _collect(stream_turn(_ctx(None), fake_stream))
    assert _result(out).stop_reason == "end_turn"


def test_no_frame_of_a_pooled_reply_carries_a_key(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(clock, **{_k(i): [_rate()] for i in (1, 2, 3)})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    wire = "".join(format_sse_event(e) for e in events
                   if isinstance(e, (KeyRotated, KeyWaiting, PoolPaused)))
    assert wire and "fixture-key" not in wire
    assert "fixture-key" not in repr(handle)        # the handle in a log line names no key


def test_every_key_specific_kind_has_rotation_words():
    """ADR-072: the words map is held to the classifier's closed kind set."""
    from server.engine_rebuild.key_pool_errors import KINDS, NOT_KEY_SPECIFIC
    assert set(kps._LIMIT_WORDS) == set(KINDS) - {NOT_KEY_SPECIFIC}


def test_a_paused_pool_names_the_first_back_time(tmp_path, monkeypatch):
    clock = Clock()
    state = KeyPoolState(str(tmp_path), clock=clock)
    for mid in ("m1", "m2"):
        for _lap in range(3):
            state.record_failure("pool_w", mid, CREDIT)
            clock.now += 50
    handle = _handle(tmp_path, clock, n=2, state=state)
    provider = Provider(clock, **{_k(1): [[TextDelta(text="never")]]})
    events = _turn(_ctx(handle), monkeypatch, provider, _fake_sleep(clock))
    assert provider.calls == []                                # no request inside the hour
    paused = _of(events, PoolPaused)[0]
    pick = state.pick("pool_w", ["m1", "m2"], GEMINI)
    assert isinstance(pick, Paused) and paused.first_back_at == pick.first_back_at
    assert paused.first_back_at - clock.now <= HOUR_S
    assert "Both keys in Work are paused: 2 out of credit." in paused.message
