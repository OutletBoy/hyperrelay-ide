"""keypool-a1: the pool's per-key state -- one key until its limit, then the
next at once; laps forever; three failing laps puts a key on the hour wait;
only every key on the hour wait pauses the pool.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-rotation-in-the-engine.md
(decisions 4, 5 and 10, fold 10; brief points 21, 33-35 (a), 37-40). State is
written to a temporary relay folder; the clock is a fake.
"""
from __future__ import annotations

import json
import math
import threading

import pytest

from server.engine_rebuild import key_pool_state as kst
from server.engine_rebuild.key_pool_errors import (
    CANNOT_REACH_MODEL, CREDIT, NOT_KEY_SPECIFIC, QUOTA, RATE, REFUSED,
)
from server.engine_rebuild.key_pool_state import HOUR_S, KeyPoolState, Paused, Ready, Waiting

POOL = "pool_a"
K = ["k_one", "k_two", "k_three"]
T0 = 1_800_000_000.0


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def state(tmp_path, clock):
    return KeyPoolState(str(tmp_path), clock=clock)


def _fail(state, key, kind=RATE, retry_after=None, model=""):
    state.record_failure(POOL, key, kind, retry_after_s=retry_after, model=model)


def _pick(state, keys=K, model=""):
    return state.pick(POOL, keys, model=model)


# ----------------------------------------------- one key until its limit

def test_a_fresh_pool_starts_on_the_first_key(state):
    assert _pick(state) == Ready("k_one")


def test_the_same_key_is_kept_while_it_works(state):
    for _ in range(5):
        got = _pick(state)
        state.record_success(POOL, got.member_id)
    assert _pick(state) == Ready("k_one")


def test_a_limit_moves_to_the_next_key_at_once(state):
    _pick(state)
    _fail(state, "k_one")
    assert _pick(state) == Ready("k_two")


def test_the_next_key_stays_current_after_it_works(state, clock):
    _pick(state)
    _fail(state, "k_one")
    state.record_success(POOL, _pick(state).member_id)
    clock.now += 3 * 60          # k_one's rest is long over
    assert _pick(state) == Ready("k_two")   # sticky: no flip back to k_one


@pytest.mark.parametrize("kind", [RATE, QUOTA, CREDIT, REFUSED])
def test_every_key_specific_kind_rotates(state, kind):
    _fail(state, "k_one", kind)
    assert _pick(state) == Ready("k_two")


def test_negative_a_not_key_specific_error_changes_nothing(state):
    _pick(state)
    _fail(state, "k_one", NOT_KEY_SPECIFIC)
    assert _pick(state) == Ready("k_one")


def test_the_lap_wraps_to_the_first_key(state, clock):
    _fail(state, "k_one")
    _fail(state, "k_two")
    assert _pick(state) == Ready("k_three")
    _fail(state, "k_three")
    clock.now += kst.LAP_FLOOR_S[0]       # every key's rest is over at once
    assert _pick(state) == Ready("k_one")  # after k_three comes k_one, not k_three again


# ------------------------------------------------------- waits and laps

def test_never_two_requests_to_one_key_inside_its_wait(state, clock):
    _fail(state, "k_one", retry_after=30)
    clock.now += 29
    assert _pick(state, ["k_one"]).__class__ is Waiting


def test_retry_after_is_honoured_then_the_key_is_tried(state, clock):
    _fail(state, "k_one", retry_after=30)
    clock.now += 30
    assert _pick(state, ["k_one"]) == Ready("k_one")


def test_without_retry_after_the_lap_floor_spaces_the_tries(state, clock):
    _fail(state, "k_one")
    clock.now += kst.LAP_FLOOR_S[0] - 1
    assert isinstance(_pick(state, ["k_one"]), Waiting)
    clock.now += 1
    assert _pick(state, ["k_one"]) == Ready("k_one")


def test_a_short_retry_after_never_undercuts_the_floor(state, clock):
    _fail(state, "k_one", retry_after=1)
    clock.now += 2
    assert isinstance(_pick(state, ["k_one"]), Waiting)


def test_waiting_names_when_the_next_try_is(state, clock):
    _fail(state, "k_one", retry_after=40)
    _fail(state, "k_two", retry_after=25)
    got = _pick(state, ["k_one", "k_two"])
    assert isinstance(got, Waiting) and got.next_try_at == T0 + 25
    assert got.next_try_s(T0 + 5) == 20


def test_a_key_back_mid_wait_rejoins_the_lap(state, clock):
    _fail(state, "k_one", retry_after=100)
    _fail(state, "k_two", retry_after=20)
    assert isinstance(_pick(state, K[:2]), Waiting)
    clock.now += 20
    assert _pick(state, K[:2]) == Ready("k_two")


# ----------------------------------- three laps, then the hour wait (37)

def _three_laps(state, clock, key="k_one", kind=RATE):
    for i in range(kst.LAPS_TO_HOUR):
        _fail(state, key, kind)
        if i < kst.LAPS_TO_HOUR - 1:
            clock.now += kst.LAP_FLOOR_S[i]


def test_three_failing_laps_put_the_key_on_the_hour_wait(state, clock):
    _three_laps(state, clock)
    got = _pick(state, ["k_one"])
    assert isinstance(got, Paused) and got.first_back_at == clock.now + HOUR_S


def test_negative_two_failing_laps_do_not(state, clock):
    _fail(state, "k_one")
    clock.now += kst.LAP_FLOOR_S[0]
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"]), Waiting)


def test_a_good_answer_resets_the_count(state, clock):
    _fail(state, "k_one")
    clock.now += kst.LAP_FLOOR_S[0]
    _fail(state, "k_one")
    clock.now += kst.LAP_FLOOR_S[1]
    state.record_success(POOL, "k_one")
    _fail(state, "k_one")              # a fresh first failure, not the third
    assert isinstance(_pick(state, ["k_one"]), Waiting)


def test_mixed_key_specific_errors_still_count_toward_the_hour(state, clock):
    """A key alternating rate and quota answers must still reach the hour
    wait, or a reply could lap forever (plan decision 10)."""
    for i, kind in enumerate((RATE, QUOTA, RATE)):
        _fail(state, "k_one", kind)
        if i < 2:
            clock.now += kst.LAP_FLOOR_S[i]
    assert isinstance(_pick(state, ["k_one"]), Paused)


def test_the_hour_up_gives_one_try(state, clock):
    _three_laps(state, clock)
    clock.now += HOUR_S
    assert _pick(state, ["k_one"]) == Ready("k_one")


def test_a_failed_try_after_the_hour_goes_straight_back_on_it(state, clock):
    _three_laps(state, clock)
    clock.now += HOUR_S
    _pick(state, ["k_one"])
    _fail(state, "k_one")
    got = _pick(state, ["k_one"])
    assert isinstance(got, Paused) and got.first_back_at == clock.now + HOUR_S


def test_a_good_try_after_the_hour_puts_it_back_in_the_lap(state, clock):
    _three_laps(state, clock)
    clock.now += HOUR_S
    state.record_success(POOL, "k_one")
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"]), Waiting)


def test_a_retry_after_of_an_hour_or_more_is_the_hour_wait(state, clock):
    _fail(state, "k_one", QUOTA, retry_after=5 * HOUR_S)
    got = _pick(state, ["k_one"])
    assert isinstance(got, Paused) and got.first_back_at == T0 + 5 * HOUR_S


# --------------------------------------- the pool pauses only when ALL do

def test_the_lap_carries_on_while_any_key_is_not_on_the_hour_wait(state, clock):
    _three_laps(state, clock, "k_one", CREDIT)
    _three_laps(state, clock, "k_two", REFUSED)
    _fail(state, "k_three", RATE, retry_after=10)
    got = _pick(state)
    assert isinstance(got, Waiting)


def test_every_key_on_the_hour_wait_pauses_with_reasons_and_first_back(state, clock):
    _three_laps(state, clock, "k_one", CREDIT)
    t1 = clock.now
    _three_laps(state, clock, "k_two", REFUSED)
    _three_laps(state, clock, "k_three", RATE)
    got = _pick(state)
    assert isinstance(got, Paused)
    assert [(r.member_id, r.kind) for r in got.reasons] == [
        ("k_one", CREDIT), ("k_two", REFUSED), ("k_three", RATE)]
    assert got.first_back_at == t1 + HOUR_S


def test_paused_message_is_plain_words(state, clock):
    _three_laps(state, clock, "k_one", CREDIT)
    _three_laps(state, clock, "k_two", CREDIT)
    _three_laps(state, clock, "k_three", RATE)
    msg = kst.paused_message("Work Google", _pick(state), lambda t: "20:14")
    assert msg == ("All 3 keys in Work Google are paused: 2 out of credit, 1 rate-limited. "
                   "The first one is tried again at 20:14.")


def test_paused_message_for_one_key(state, clock):
    _three_laps(state, clock, "k_one", REFUSED)
    msg = kst.paused_message("Solo", _pick(state, ["k_one"]), lambda t: "09:05")
    assert msg == "The only key in Solo is paused: it was refused. It is tried again at 09:05."


def test_paused_message_for_two_keys_and_a_model_skip(state):
    _fail(state, "k_one", CANNOT_REACH_MODEL, model="m-pro")
    state.record_failure(POOL, "k_two", CREDIT, retry_after_s=2 * HOUR_S)
    msg = kst.paused_message("Pair", state.pick(POOL, K[:2], model="m-pro"), lambda t: "10:00")
    assert msg == ("Both keys in Pair are paused: 1 cannot use this model, 1 out of credit. "
                   "The first one is tried again at 10:00.")


def test_paused_message_with_no_keys_says_add_one(state):
    msg = kst.paused_message("Empty", state.pick(POOL, []))
    assert msg == "Empty has no keys to use. Add a key to Empty in Settings."


def test_paused_message_default_clock_never_crashes(state, clock):
    _three_laps(state, clock, "k_one", REFUSED)
    assert "tried again at" in kst.paused_message("Solo", _pick(state, ["k_one"]))


def test_a_pool_of_one_key_pauses_only_on_its_hour_wait(state, clock):
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"]), Waiting)
    clock.now += kst.LAP_FLOOR_S[0]
    _fail(state, "k_one")
    clock.now += kst.LAP_FLOOR_S[1]
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"]), Paused)


def test_an_empty_member_list_is_paused_with_no_reasons(state):
    got = state.pick(POOL, [])
    assert isinstance(got, Paused) and got.reasons == () and got.first_back_at is None


# --------------------------------------- a key that cannot reach the model

def test_cannot_reach_model_skips_the_key_for_that_model_only(state):
    _fail(state, "k_one", CANNOT_REACH_MODEL, model="gemini-4-argon")
    assert _pick(state, model="gemini-4-argon") == Ready("k_two")
    assert state.pick(POOL, ["k_one"], model="gemini-2.5-flash") == Ready("k_one")


def test_every_key_unable_to_reach_the_model_pauses_for_it(state):
    for key in K:
        _fail(state, key, CANNOT_REACH_MODEL, model="m-pro")
    got = _pick(state, model="m-pro")
    assert isinstance(got, Paused) and {r.kind for r in got.reasons} == {CANNOT_REACH_MODEL}


def test_cannot_reach_model_does_not_count_toward_the_hour(state, clock):
    _fail(state, "k_one", CANNOT_REACH_MODEL, model="m-pro")
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"], model="m-lite"), Waiting)


def test_a_good_answer_on_the_model_lifts_its_skip(state, clock):
    _fail(state, "k_one", CANNOT_REACH_MODEL, model="m-pro")
    state.record_success(POOL, "k_one", model="m-pro")
    clock.now += 1
    _fail(state, "k_two", RATE)
    assert _pick(state, ["k_one", "k_two"], model="m-pro") == Ready("k_one")


# --------------------------------------------- two chats share one pool

def test_two_handles_share_one_pools_state(tmp_path, clock):
    a = kst.state_for(str(tmp_path), clock=clock)
    b = kst.state_for(str(tmp_path), clock=clock)
    assert a is b


def test_two_chats_failing_one_key_in_the_same_lap_count_once(state, clock):
    """Chat A and chat B both had a request in flight on k_one when it hit
    its limit: that is one lap, one count."""
    started = clock.now
    clock.now += 1
    state.record_failure(POOL, "k_one", RATE, started_at=started)
    clock.now += 1
    state.record_failure(POOL, "k_one", RATE, started_at=started)
    clock.now += kst.LAP_FLOOR_S[0]
    _fail(state, "k_one")
    assert isinstance(_pick(state, ["k_one"]), Waiting)   # 2 counts, not 3


def test_negative_a_failure_from_a_later_request_does_count(state, clock):
    state.record_failure(POOL, "k_one", RATE, started_at=clock.now)
    clock.now += kst.LAP_FLOOR_S[0]
    state.record_failure(POOL, "k_one", RATE, started_at=clock.now)
    clock.now += kst.LAP_FLOOR_S[1]
    state.record_failure(POOL, "k_one", RATE, started_at=clock.now)
    assert isinstance(_pick(state, ["k_one"]), Paused)


def test_the_current_key_is_per_pool_not_per_chat(state):
    _fail(state, "k_one")
    assert state.pick(POOL, K) == Ready("k_two")
    assert state.pick(POOL, K) == Ready("k_two")       # a second chat lands on the same key
    assert state.pick("pool_b", K) == Ready("k_one")   # another pool is its own


def test_concurrent_failures_never_lose_a_count(tmp_path, clock):
    st = KeyPoolState(str(tmp_path), clock=clock)
    keys = ["k_%d" % i for i in range(40)]
    threads = [threading.Thread(target=st.record_failure, args=(POOL, k, RATE)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    fresh = KeyPoolState(str(tmp_path), clock=clock)
    assert isinstance(fresh.pick(POOL, keys), Waiting)


# ------------------------------------------ the clock, restarts and files

def test_a_sleep_past_a_wait_rechecks_on_wake(state, clock):
    _three_laps(state, clock)
    clock.now += 10 * HOUR_S          # the PC slept through the hour
    assert _pick(state, ["k_one"]) == Ready("k_one")


def test_a_clock_set_backwards_never_stretches_a_wait(state, clock):
    _fail(state, "k_one", retry_after=30)
    clock.now -= 5 * HOUR_S           # the clock jumped back
    got = _pick(state, ["k_one"])
    assert isinstance(got, Waiting) and got.next_try_at <= clock.now + 30


def test_a_clock_set_backwards_never_stretches_the_hour_wait(state, clock):
    """keypool-c minor 10: pick()'s back_at for a key on the hour wait (and a
    model skip) restarts from now when the clock is set back -- never the jump."""
    _three_laps(state, clock, "k_one")
    state.record_failure(POOL, "k_two", CANNOT_REACH_MODEL, model="m-x")
    _three_laps(state, clock, "k_two")
    clock.now -= 5 * HOUR_S                                          # the clock jumped back
    got = _pick(state, ["k_one", "k_two"], model="m-x")
    assert isinstance(got, Paused)
    assert all(r.back_at <= clock.now + HOUR_S for r in got.reasons), got.reasons
    assert got.first_back_at <= clock.now + HOUR_S
    clock.now += HOUR_S                                              # one hour after the jump
    assert isinstance(_pick(state, ["k_one"]), Ready)


def test_state_survives_a_restart(tmp_path, clock):
    KeyPoolState(str(tmp_path), clock=clock).record_failure(POOL, "k_one", RATE, retry_after_s=60)
    again = KeyPoolState(str(tmp_path), clock=clock)
    assert again.pick(POOL, K) == Ready("k_two")


def test_another_process_writing_the_file_is_seen(tmp_path, clock):
    mine = KeyPoolState(str(tmp_path), clock=clock)
    assert mine.pick(POOL, K) == Ready("k_one")
    KeyPoolState(str(tmp_path), clock=clock).record_failure(POOL, "k_one", RATE, retry_after_s=60)
    assert mine.pick(POOL, K) == Ready("k_two")


def test_the_file_is_its_own_never_the_roster(tmp_path, state):
    _fail(state, "k_one")
    assert (tmp_path / kst.STATE_FILE).exists()
    assert not (tmp_path / "roster.json").exists()


def test_the_file_holds_no_key_value(tmp_path, state):
    _fail(state, "k_one")
    text = (tmp_path / kst.STATE_FILE).read_text(encoding="utf-8")
    assert "api_key" not in text and "AQ." not in text


@pytest.mark.parametrize("junk", ["{not json", "[]", '{"pools": 5}',
                                  '{"pools": {"pool_a": {"keys": {"k_one": {"not_before": "x"}}}}}',
                                  '{"pools": {"pool_a": {"keys": {"k_one": {"not_before": 1e999}}}}}'])
def test_a_broken_state_file_never_crashes_and_starts_clean(tmp_path, clock, junk):
    (tmp_path / kst.STATE_FILE).write_text(junk, encoding="utf-8")
    st = KeyPoolState(str(tmp_path), clock=clock)
    assert st.pick(POOL, K) == Ready("k_one")
    _fail(st, "k_one")
    data = json.loads((tmp_path / kst.STATE_FILE).read_text(encoding="utf-8"))
    assert POOL in data["pools"]


def test_a_failed_write_keeps_the_state_in_memory(tmp_path, clock, monkeypatch):
    st = KeyPoolState(str(tmp_path), clock=clock)

    def boom(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(kst.os, "replace", boom)
    _fail(st, "k_one", retry_after=60)
    assert st.pick(POOL, K) == Ready("k_two")


def test_a_missing_relay_folder_is_made(tmp_path, clock):
    st = KeyPoolState(str(tmp_path / "relay" / "deeper"), clock=clock)
    _fail(st, "k_one")
    assert (tmp_path / "relay" / "deeper" / kst.STATE_FILE).exists()


def test_a_removed_member_is_dropped_and_an_added_one_starts_fresh(tmp_path, state):
    _fail(state, "k_one")
    assert state.pick(POOL, ["k_two", "k_new"]) == Ready("k_two")
    kept = json.loads((tmp_path / kst.STATE_FILE).read_text(encoding="utf-8"))["pools"][POOL]["keys"]
    assert "k_one" not in kept
    assert state.pick(POOL, ["k_new"]) == Ready("k_new")


def test_a_reordered_list_is_followed(state):
    assert _pick(state) == Ready("k_one")
    _fail(state, "k_one")
    assert state.pick(POOL, ["k_three", "k_one", "k_two"]) == Ready("k_two")


@pytest.mark.parametrize("bad", [math.nan, math.inf, -5, "soon", None])
def test_odd_retry_after_values_fall_back_to_the_floor(state, clock, bad):
    _fail(state, "k_one", retry_after=bad)
    got = _pick(state, ["k_one"])
    assert isinstance(got, Waiting) and got.next_try_at == T0 + kst.LAP_FLOOR_S[0]


def test_snapshot_reports_each_keys_state_for_the_settings_page(state, clock):
    _fail(state, "k_one", CREDIT, retry_after=60)
    snap = state.snapshot(POOL, K)
    assert snap["k_one"]["kind"] == CREDIT and snap["k_one"]["streak"] == 1
    assert snap["k_one"]["ready_at"] == T0 + 60
    assert snap["k_two"] == {"kind": "", "streak": 0, "ready_at": None, "hour_wait": False}


def _file_bytes(tmp_path):
    path = tmp_path / kst.STATE_FILE
    return path.read_bytes() if path.exists() else None


def test_snapshot_after_a_clock_set_back_shows_the_rebased_time(tmp_path, state, clock):
    """keypool-c1e fold 1-3: the page shows the same rebased time pick() uses,
    never the stale one -- and reading it never writes the state file."""
    _three_laps(state, clock, "k_one")                  # the hour wait
    _fail(state, "k_two", retry_after=30)
    before = _file_bytes(tmp_path)
    clock.now -= 5 * HOUR_S                             # the clock jumped back
    snap = state.snapshot(POOL, ["k_one", "k_two"])
    assert snap["k_one"]["ready_at"] == clock.now + HOUR_S and snap["k_one"]["hour_wait"]
    assert snap["k_two"]["ready_at"] == clock.now + 30
    assert _file_bytes(tmp_path) == before              # read-only
    got = _pick(state, ["k_one", "k_two"])
    assert isinstance(got, Waiting) and got.next_try_at == snap["k_two"]["ready_at"]


def test_snapshot_without_a_clock_jump_shows_the_time_unchanged(state, clock):
    _fail(state, "k_one", retry_after=60)
    clock.now += 20                                     # time runs on, no jump
    assert state.snapshot(POOL, ["k_one"])["k_one"]["ready_at"] == T0 + 60


def test_snapshot_after_a_clock_set_forward_never_shows_ready_early(state, clock):
    _fail(state, "k_one", retry_after=60)
    clock.now += 30                                     # forward, inside the rest
    assert state.snapshot(POOL, ["k_one"])["k_one"]["ready_at"] == T0 + 60
    clock.now += 31                                     # past the rest: ready
    assert state.snapshot(POOL, ["k_one"])["k_one"]["ready_at"] is None


def test_an_older_entry_with_no_set_at_still_waits(tmp_path, clock):
    """keypool-c1e fold 4: an entry written before set_at existed keeps its
    not_before after a clock set back -- it still waits, never a crash."""
    (tmp_path / kst.STATE_FILE).write_text(json.dumps({"version": 1, "pools": {POOL: {
        "current": "k_one", "current_failed": True,
        "keys": {"k_one": {"kind": RATE, "streak": 1, "not_before": T0 + 60}}}}}), encoding="utf-8")
    st = KeyPoolState(str(tmp_path), clock=clock)
    clock.now -= 5 * HOUR_S
    assert st.snapshot(POOL, ["k_one"])["k_one"]["ready_at"] == T0 + 60
    got = st.pick(POOL, ["k_one"])
    assert isinstance(got, Waiting) and got.next_try_at == T0 + 60


def test_action_pool_paused_is_exported_from_the_package():
    import server.engine_rebuild as er
    from server.engine_rebuild.completion_detector import ACTION_POOL_PAUSED
    assert er.ACTION_POOL_PAUSED == ACTION_POOL_PAUSED == "pool_paused"
    assert "ACTION_POOL_PAUSED" in er.__all__


def test_the_clock_words_helper_is_public():
    assert not hasattr(kst, "_" + "local_hhmm")         # split: the grep stays clean
    assert kst.local_hhmm(float("inf")) == "a later time"
    assert "local_hhmm" in kst.__all__


# ------------------------------------------- the plan's done-test, rules half

def _provider_error(status, message, retry_after=None):
    from server.engine_rebuild.stream_events import TurnError
    body = json.dumps({"type": "error", "error": {"type": "x", "message": message}})
    return TurnError("api_error", message, status == 429, upstream_body=body, status=status,
                     retry_after_s=retry_after)


def _send(st, clock, answers, sent, windows, keys=("k1", "k2", "k3")):
    """One reply through the pool with a fake provider: the classifier sorts
    each answer, the state picks the key. Returns the text or the pause."""
    from server.engine_rebuild.key_pool_errors import classify
    for _ in range(200):
        got = st.pick(POOL, list(keys))
        if isinstance(got, Waiting):
            clock.now = got.next_try_at
            continue
        if not isinstance(got, Ready):
            return got
        assert clock.now >= windows.get(got.member_id, 0.0), "a request inside the key's wait"
        sent.append((got.member_id, clock.now))
        answer = answers[got.member_id]
        if isinstance(answer, str):
            st.record_success(POOL, got.member_id)
            return answer
        verdict = classify(answer, "anthropic")
        assert verdict.key_specific
        st.record_failure(POOL, got.member_id, verdict.kind, retry_after_s=verdict.retry_after_s,
                          started_at=got.started_at)
        windows[got.member_id] = st.snapshot(POOL, [got.member_id])[got.member_id]["ready_at"] or 0.0
        clock.now += 1
    raise AssertionError("the reply never ended")


def test_done_test_rules_level_429_then_credit_then_text(tmp_path, clock):
    st = KeyPoolState(str(tmp_path), clock=clock)
    answers = {"k1": _provider_error(429, "rate limit reached", retry_after=20),
               "k2": _provider_error(400, "Your credit balance is too low to access the API."),
               "k3": "key three's text"}
    sent, windows = [], {}
    assert _send(st, clock, answers, sent, windows) == "key three's text"
    assert [k for k, _t in sent] == ["k1", "k2", "k3"]
    data = json.loads((tmp_path / kst.STATE_FILE).read_text(encoding="utf-8"))["pools"][POOL]
    assert (data["keys"]["k1"]["kind"], data["keys"]["k1"]["streak"]) == (RATE, 1)
    assert (data["keys"]["k2"]["kind"], data["keys"]["k2"]["streak"]) == (CREDIT, 1)
    assert data["keys"]["k3"]["streak"] == 0 and data["current"] == "k3"


def test_done_test_rules_level_every_key_failing_three_laps_pauses_once(tmp_path, clock):
    st = KeyPoolState(str(tmp_path), clock=clock)
    answers = {"k1": _provider_error(429, "rate limit reached", retry_after=20),
               "k2": _provider_error(400, "Your credit balance is too low to access the API."),
               "k3": _provider_error(401, "invalid x-api-key")}
    sent, windows = [], {}
    got = _send(st, clock, answers, sent, windows)
    assert isinstance(got, Paused)
    assert [(r.member_id, r.kind) for r in got.reasons] == [("k1", RATE), ("k2", CREDIT), ("k3", REFUSED)]
    # three laps: each key tried three times (k1 later in each lap -- its
    # Retry-After of 20 s outlasts the 15 s floor of the others)
    assert sorted(k for k, _t in sent) == ["k1"] * 3 + ["k2"] * 3 + ["k3"] * 3


def test_the_engine_rules_never_reach_into_the_loops_rotation():
    """Brief point 21: the loop's Vertex wait (tools/cc-relay/lib/key_rotation.py,
    pinned by tools/cc-relay/tests/argonglobal_l.py) and this rule set stay apart."""
    import inspect
    from server.engine_rebuild import key_pool_errors
    for mod in (kst, key_pool_errors):
        src = inspect.getsource(mod)
        assert "import key_rotation" not in src and "from lib" not in src
        assert "api_run_guard import" not in src and "cc-relay" not in src.split('"""')[2]
