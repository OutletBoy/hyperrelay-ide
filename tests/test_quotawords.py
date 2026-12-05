"""modeldefaults-c1 (D9) -- Google quota words, waits, and per-key pacing.

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
      (Revision 2026-11-23 19:43, Q1-Q3 and its 25-case Inputs table).

Every test builds its own fake errors and clocks: no real key, no network.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from google.genai import errors as genai_errors

from server.engine_rebuild import (
    api_client,
    gemini_client_errors as gce,
    google_stream,
    quota_pace,
    turn_cancel,
)
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import ModelNotice, TextDelta, TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext

HYDROGEN = "gemini-4-hydrogen"
CLAUDE = "claude-sonnet-4-6"
GPT = "gpt-5.2"
FAKE_KEY = "AIza" + "SyFAKE_QUOTAWORDS_KEY_0123456789"


@pytest.fixture(autouse=True)
def _clean_pacer():
    quota_pace.reset_default_pacer()
    yield
    quota_pace.reset_default_pacer()


# ---------------------------------------------------------------------------
# Helpers: recorded-shape Google 429 bodies, contexts, clocks
# ---------------------------------------------------------------------------

def _quota_body(
    *,
    quota_value: str | None = "5",
    quota_id: str = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
    quota_metric: str = "generativelanguage.googleapis.com/generate_content_free_tier_requests",
    model: str = HYDROGEN,
    retry_delay: str | None = "13s",
    message: str | None = None,
) -> str:
    violation: dict = {}
    if quota_metric:
        violation["quotaMetric"] = quota_metric
    if quota_id:
        violation["quotaId"] = quota_id
    if quota_value is not None:
        violation["quotaValue"] = quota_value
    if model:
        violation["quotaDimensions"] = {"location": "global", "model": model}
    details: list[dict] = []
    if violation:
        details.append({
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [violation],
        })
    if retry_delay is not None:
        details.append({
            "@type": "type.googleapis.com/google.rpc.RetryInfo",
            "retryDelay": retry_delay,
        })
    msg = message if message is not None else (
        "You exceeded your current quota, please check your plan and billing details."
    )
    return json.dumps({
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": msg,
            "details": details,
        }
    })


def _day_quota_body(
    *,
    quota_value: str | None = "20",
    quota_id: str = "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
    model: str = HYDROGEN,
    retry_delay: str | None = "38911s",
) -> str:
    return _quota_body(
        quota_value=quota_value,
        quota_id=quota_id,
        model=model,
        retry_delay=retry_delay,
    )


def _sdk_429(raw_body: str) -> genai_errors.ClientError:
    return genai_errors.ClientError(
        429, {"message": raw_body, "status": "Too Many Requests"}, None
    )


def _ctx(
    model_id: str = HYDROGEN,
    *,
    api_key: str = FAKE_KEY,
    session_id: str = "qw-session",
) -> TurnContext:
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=("sys",),
        enabled_tools=(),
        model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=session_id,
        api_key=api_key,
    )


def _collect(agen) -> list:
    async def _run():
        return [ev async for ev in agen]
    return asyncio.run(_run())


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


def _expected_local_midnight(wall_ts: float) -> str:
    pacific = ZoneInfo("America/Los_Angeles")
    dt = datetime.fromtimestamp(wall_ts, tz=pacific)
    nxt = dt.date() + timedelta(days=1)
    midnight = datetime(nxt.year, nxt.month, nxt.day, 0, 0, 0, tzinfo=pacific)
    return time.strftime("%H:%M", time.localtime(midnight.timestamp()))


# ===========================================================================
# Q1 -- Google 429 body wording (SDK and REST share one function)
# ===========================================================================

def test_qw_no_body_busy():
    for empty in (b"", "", None):
        http_err = gce.google_http_error(429, empty, project="p1", location="global")
        assert "Google is busy and turned this request away" in http_err.message
        assert "not a limit you used up" in http_err.message

    sdk_exc = genai_errors.ClientError(429, {"message": "", "status": "Too Many Requests"}, None)
    sdk_msg = gce.google_client_error_message(sdk_exc, HYDROGEN)
    assert "Google is busy and turned this request away" in sdk_msg
    assert "not a limit you used up" in sdk_msg


def test_qw_torn_body():
    for torn in (b"not json", b'{"error": {"message": "cut', b"[" * 5000, b"\xff\xfe", 42):
        http_err = gce.google_http_error(429, torn, project="p1", location="global")
        assert "Google is busy and turned this request away" in http_err.message

    sdk_exc = genai_errors.ClientError(
        429, {"message": "{truncated-not-json", "status": "Too Many Requests"}, None
    )
    sdk_msg = gce.google_client_error_message(sdk_exc, HYDROGEN)
    assert "Google is busy and turned this request away" in sdk_msg
    assert "truncated-not-json" not in sdk_msg


def test_qw_huge_body_capped():
    huge_quota = json.dumps({
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "Quota exceeded for metric big_metric " + ("x" * 300_000),
        }
    })
    http_err = gce.google_http_error(429, huge_quota, project="p1", location="global")
    assert "is over a quota" in http_err.message
    assert len(http_err.message) < 500

    sdk_msg = gce.google_client_error_message(_sdk_429(huge_quota), HYDROGEN)
    assert "is over a quota" in sdk_msg
    assert len(sdk_msg) < 500
    assert "xxxxx" not in sdk_msg


def test_qw_quota_without_number():
    body = _quota_body(
        quota_value=None,
        quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
        retry_delay=None,
        message="You exceeded your current quota.",
    )
    http_err = gce.google_http_error(429, body, project="p1", location="global", model="Gemini 4 Hydrogen")
    assert "is over a quota" in http_err.message
    assert "Google's free tier allows" not in http_err.message

    sdk_msg = gce.google_client_error_message(_sdk_429(body), HYDROGEN)
    assert "is over a quota" in sdk_msg
    assert "Google's free tier allows" not in sdk_msg


def test_qw_minute_words():
    body = _quota_body(quota_value="5", retry_delay="13s", model=HYDROGEN)
    expected = (
        "Google's free tier allows 5 requests a minute for Gemini 4 Hydrogen; "
        "trying again in 13 s."
    )
    sdk_msg = gce.google_client_error_message(_sdk_429(body), HYDROGEN)
    http_err = gce.google_http_error(429, body, model="Gemini 4 Hydrogen")
    assert sdk_msg == expected
    assert http_err.message == expected


def test_qw_day_words():
    now_ts = time.time()
    local_back = _expected_local_midnight(now_ts)
    body = _day_quota_body(quota_value="20", model=HYDROGEN)
    expected = (
        "Google's free tier allows 20 requests a day for Gemini 4 Hydrogen, "
        f"and today's are used. They come back at {local_back} (midnight Pacific time)."
    )
    sdk_msg = gce.google_client_error_message(_sdk_429(body), HYDROGEN)
    http_err = gce.google_http_error(429, body, model="Gemini 4 Hydrogen")
    assert sdk_msg == expected
    assert http_err.message == expected


def test_qw_paid_plan_words():
    body_min = _quota_body(
        quota_value="60",
        quota_id="GenerateRequestsPerMinutePerProjectPerModel-Tier1",
        quota_metric="generativelanguage.googleapis.com/generate_content_requests",
        model=HYDROGEN,
        retry_delay="13s",
    )
    sdk_min = gce.google_client_error_message(_sdk_429(body_min), HYDROGEN)
    http_min = gce.google_http_error(429, body_min, model="Gemini 4 Hydrogen").message
    expected_min = (
        "This key's plan allows 60 requests a minute for Gemini 4 Hydrogen; "
        "trying again in 13 s."
    )
    assert sdk_min == expected_min
    assert http_min == expected_min
    assert "free tier" not in sdk_min.lower()

    body_day = _day_quota_body(
        quota_value="1000",
        quota_id="GenerateRequestsPerDayPerProjectPerModel-Tier1",
        model=HYDROGEN,
    )
    sdk_day = gce.google_client_error_message(_sdk_429(body_day), HYDROGEN)
    assert sdk_day.startswith(
        "This key's plan allows 1000 requests a day for Gemini 4 Hydrogen, and today's are used."
    )
    assert "free tier" not in sdk_day.lower()


def test_qw_sdk_never_raw(monkeypatch):
    raw = _quota_body(
        quota_value="5",
        retry_delay="13s",
        model=HYDROGEN,
        message="RAW_GOOGLE_SENTINEL_DO_NOT_SHOW key=" + FAKE_KEY,
    )
    exc = _sdk_429(raw)

    class _Models:
        async def generate_content_stream(self, **_k):
            raise exc

    class _Client:
        def __init__(self, **_k):
            self.aio = type("A", (), {"models": _Models()})()

    monkeypatch.setattr(google_stream.genai, "Client", _Client)
    with pytest.raises(TurnError) as caught:
        _collect(google_stream.stream_google(_ctx(HYDROGEN)))

    msg = caught.value.message
    assert "RAW_GOOGLE_SENTINEL_DO_NOT_SHOW" not in msg
    assert FAKE_KEY not in msg
    assert "generativelanguage.googleapis.com" not in msg
    assert "{" not in msg
    assert msg == (
        "Google's free tier allows 5 requests a minute for Gemini 4 Hydrogen; "
        "trying again in 13 s."
    )


# ===========================================================================
# Q2 -- The wait rule in api_client._retry_on_transient
# ===========================================================================

def _google_quota_err(body: str, retry_after_s=None, retriable: bool = True) -> TurnError:
    return TurnError(
        code="client_error",
        message="raw fallback",
        retriable=retriable,
        upstream_body=body,
        status=429,
        retry_after_s=retry_after_s,
    )


def test_qw_no_wait_final(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="5", retry_delay=None)
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        raise _google_quota_err(body, retry_after_s=None)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert sleeps == []
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "Google's free tier allows 5 requests a minute for Gemini 4 Hydrogen" in errors[0].message
    assert "trying again in" not in errors[0].message


def test_qw_bad_wait_none(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    for bad in ("soon", "13x", float("nan"), float("inf"), -5.0, True):
        quota_pace.reset_default_pacer()
        body = _quota_body(quota_value="5", retry_delay="not-a-number")
        calls = 0

        async def fn(_ctx):
            nonlocal calls
            calls += 1
            raise _google_quota_err(body, retry_after_s=bad)
            if False:
                yield None

        events = _collect(api_client._retry_on_transient(fn, _ctx()))
        assert calls == 1, bad
        assert sleeps == [], bad
        errors = [e for e in events if isinstance(e, TurnError)]
        assert len(errors) == 1 and errors[0].retriable is False, bad


def test_qw_long_wait_final(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="5", retry_delay="61s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        raise _google_quota_err(body, retry_after_s=61.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert sleeps == []
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "trying again in" not in errors[0].message


def test_qw_day_never_resent(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    # Even if Google somehow sent a short retry_after_s on a per-day quota, NEVER re-send.
    body = _day_quota_body(quota_value="20", retry_delay="10s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        raise _google_quota_err(body, retry_after_s=10.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert sleeps == []
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "20 requests a day for Gemini 4 Hydrogen, and today's are used." in errors[0].message
    assert "(midnight Pacific time)." in errors[0].message


def test_qw_one_resend_only(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="5", retry_delay="13s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        raise _google_quota_err(body, retry_after_s=13.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 2
    assert sleeps == [13.0]
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "trying again in" not in errors[0].message


def test_qw_wait_words(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="5", retry_delay="13s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _google_quota_err(body, retry_after_s=13.0)
        yield TextDelta(text="hello")

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 2
    assert sleeps == [13.0]
    notices = [e for e in events if isinstance(e, ModelNotice)]
    assert len(notices) == 1
    assert notices[0].text == (
        "Google's free tier allows 5 requests a minute for Gemini 4 Hydrogen; "
        "trying again in 13 s."
    )
    assert any(isinstance(e, TextDelta) and e.text == "hello" for e in events)


def test_qw_two_chats_each_wait(monkeypatch):
    waits_by_session: dict[str, list[float]] = {}

    async def fake_sleep(s, sess):
        waits_by_session.setdefault(sess, []).append(s)
        await asyncio.sleep(0)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    calls: dict[str, int] = {"chat-a": 0, "chat-b": 0}

    def _make_fn(sess: str, delay_s: float):
        body = _quota_body(quota_value="5", retry_delay=f"{int(delay_s)}s")

        async def fn(_ctx):
            calls[sess] += 1
            if calls[sess] == 1:
                raise _google_quota_err(body, retry_after_s=delay_s)
            yield TextDelta(text=f"ok-{sess}")

        return fn

    async def run_both():
        async def one(sess, delay):
            return [
                e async for e in api_client._retry_on_transient(
                    _make_fn(sess, delay), _ctx(session_id=sess)
                )
            ]
        return await asyncio.gather(one("chat-a", 11.0), one("chat-b", 29.0))

    ev_a, ev_b = asyncio.run(run_both())
    assert waits_by_session == {"chat-a": [11.0], "chat-b": [29.0]}
    assert calls == {"chat-a": 2, "chat-b": 2}
    assert any(isinstance(e, TextDelta) and e.text == "ok-chat-a" for e in ev_a)
    assert any(isinstance(e, TextDelta) and e.text == "ok-chat-b" for e in ev_b)


def test_qw_stop_during_wait():
    body = _quota_body(quota_value="5", retry_delay="30s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        raise _google_quota_err(body, retry_after_s=30.0)
        if False:
            yield None

    async def run():
        token = turn_cancel.begin("chat-stop-qw")
        try:
            async def trigger_stop():
                await asyncio.sleep(0.05)
                turn_cancel.cancel_chat("chat-stop-qw")

            stopper = asyncio.create_task(trigger_stop())
            events = [
                e async for e in api_client._retry_on_transient(
                    fn, _ctx(session_id="chat-stop-qw")
                )
            ]
            await stopper
            return events
        finally:
            turn_cancel.end(token)

    events = asyncio.run(run())
    assert calls == 1
    assert any(isinstance(e, ModelNotice) and "trying again in 30 s." in e.text for e in events)
    assert not any(isinstance(e, TurnError) for e in events)


def test_qw_other_provider_untouched(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.5)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)

    for model_id in (CLAUDE, GPT):
        sleeps.clear()
        calls = 0

        async def fn(_ctx):
            nonlocal calls
            calls += 1
            if calls < 3:
                raise TurnError(
                    code="rate_limited",
                    message="Provider own rate limit words.",
                    retriable=True,
                    upstream_body='{"error": {"message": "quota exceeded per day"}}',
                    status=429,
                    retry_after_s=None,
                )
            yield TextDelta(text="answered")

        events = _collect(api_client._retry_on_transient(fn, _ctx(model_id)))
        assert calls == 3, model_id
        assert sleeps == [0.5, 1.0], model_id
        assert not any(isinstance(e, ModelNotice) for e in events), model_id
        assert any(isinstance(e, TextDelta) and e.text == "answered" for e in events), model_id

    # Final error on another provider keeps its own bridge's words untouched.
    sleeps.clear()

    async def always_429(_ctx):
        raise TurnError(
            code="rate_limited",
            message="Anthropic own 429 sentence.",
            retriable=True,
            upstream_body='{"error": {"message": "quota exceeded per day"}}',
            status=429,
        )
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(always_429, _ctx(CLAUDE)))
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].message == "Anthropic own 429 sentence."


# ===========================================================================
# Q3 -- Per-(key, model) in-memory pacer (server/engine_rebuild/quota_pace.py)
# ===========================================================================

def test_qw_unrefused_key_not_paced(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    calls = 0

    async def ok_fn(_ctx):
        nonlocal calls
        calls += 1
        yield TextDelta(text="ok")

    for _ in range(12):
        events = _collect(api_client._retry_on_transient(ok_fn, _ctx(api_key="never-refused-key")))
        assert any(isinstance(e, TextDelta) for e in events)
    assert calls == 12
    assert sleeps == []


def test_qw_zero_cap(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)
    pacer.learn_minute_cap(FAKE_KEY, HYDROGEN, 0, model_display="Gemini 4 Hydrogen")

    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        yield TextDelta(text="should not run")

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 0
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "limit: 0" in errors[0].message or "allows no requests" in errors[0].message


def test_qw_monotonic_window():
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    pacer.learn_minute_cap(FAKE_KEY, HYDROGEN, 2, model_display="Gemini 4 Hydrogen")

    assert pacer.claim_slot(FAKE_KEY, HYDROGEN).action == "send"
    mono.advance(5.0)
    assert pacer.claim_slot(FAKE_KEY, HYDROGEN).action == "send"

    # Wall clock steps BACK 1 hour; monotonic advances 47 s (total 52 s since first send).
    wall.advance(-3600.0)
    mono.advance(47.0)
    decision = pacer.claim_slot(FAKE_KEY, HYDROGEN)
    assert decision.action == "wait"
    assert decision.wait_s == pytest.approx(8.0)

    # 8 more monotonic seconds -> oldest send (1000.0) leaves the 60 s window.
    mono.advance(8.0)
    assert pacer.claim_slot(FAKE_KEY, HYDROGEN).action == "send"


def test_qw_restart_forgets(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer1 = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer1)
    pacer1.learn_minute_cap(FAKE_KEY, HYDROGEN, 1, model_display="Gemini 4 Hydrogen")
    assert pacer1.claim_slot(FAKE_KEY, HYDROGEN).action == "send"
    assert pacer1.claim_slot(FAKE_KEY, HYDROGEN).action == "wait"

    # Simulated server restart: brand-new in-memory pacer knows nothing until next refusal.
    pacer2 = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer2)
    assert pacer2.claim_slot(FAKE_KEY, HYDROGEN).action == "send"
    assert pacer2.claim_slot(FAKE_KEY, HYDROGEN).action == "send"

    # Next refusal teaches it again through _retry_on_transient.
    body = _quota_body(quota_value="1", retry_delay=None)

    async def refused(_ctx):
        raise _google_quota_err(body, retry_after_s=None)
        if False:
            yield None

    _collect(api_client._retry_on_transient(refused, _ctx()))
    assert pacer2.claim_slot(FAKE_KEY, HYDROGEN).action == "send"
    assert pacer2.claim_slot(FAKE_KEY, HYDROGEN).action == "wait"


def test_qw_two_chats_share_cap(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)
    pacer.learn_minute_cap(FAKE_KEY, HYDROGEN, 2, model_display="Gemini 4 Hydrogen")

    send_times: list[float] = []
    waits: list[float] = []

    async def fake_sleep(s, _sess):
        waits.append(s)
        mono.advance(s)
        await asyncio.sleep(0)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)

    async def ok_fn(_ctx):
        send_times.append(mono())
        await asyncio.sleep(0)
        yield TextDelta(text="ok")

    # Fill the cap (2 sends at t=1000 and t=1005).
    _collect(api_client._retry_on_transient(ok_fn, _ctx(session_id="c0")))
    mono.advance(5.0)
    _collect(api_client._retry_on_transient(ok_fn, _ctx(session_id="c1")))
    mono.advance(5.0)  # now t=1010; slots free at t=1060 and t=1065

    async def run_two():
        async def one(sess):
            return [e async for e in api_client._retry_on_transient(ok_fn, _ctx(session_id=sess))]
        return await asyncio.gather(one("c2"), one("c3"))

    asyncio.run(run_two())
    assert len(send_times) == 4
    assert waits  # at least one chat waited
    # In any 60-second window, never more than 2 sends (cap is never passed).
    for start in send_times:
        in_window = [t for t in send_times if start <= t < start + 60.0]
        assert len(in_window) <= 2, f"cap 2 passed: {send_times}"


def test_qw_day_resets(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)

    day_body = _day_quota_body(quota_value="20", model=HYDROGEN)
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _google_quota_err(day_body, retry_after_s=None)
        yield TextDelta(text="back")

    # Refusal teaches per-day exhaustion.
    ev1 = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert any(isinstance(e, TurnError) and "today's are used" in e.message for e in ev1)

    # Same day: blocked immediately, NO provider call.
    ev2 = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert any(isinstance(e, TurnError) and "today's are used" in e.message for e in ev2)

    # Past midnight Pacific: sends resume!
    wall.t = gce.next_pacific_midnight(wall.t) + 1.0
    ev3 = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 2
    assert any(isinstance(e, TextDelta) and e.text == "back" for e in ev3)


def test_qw_pacing_words(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)
    pacer.learn_minute_cap(FAKE_KEY, HYDROGEN, 5, model_display="Gemini 4 Hydrogen")

    for _ in range(5):
        assert pacer.claim_slot(FAKE_KEY, HYDROGEN).action == "send"
    mono.advance(52.0)  # 8 s left before oldest leaves 60 s window

    waits: list[float] = []

    async def fake_sleep(s, _sess):
        waits.append(s)
        mono.advance(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)

    async def ok_fn(_ctx):
        yield TextDelta(text="sent")

    events = _collect(api_client._retry_on_transient(ok_fn, _ctx()))
    assert waits == [pytest.approx(8.0)]
    notices = [e for e in events if isinstance(e, ModelNotice)]
    assert len(notices) == 1
    assert notices[0].text == (
        "Pacing to Google's 5 requests a minute for Gemini 4 Hydrogen; sending in 8 s."
    )
    assert any(isinstance(e, TextDelta) and e.text == "sent" for e in events)


def test_qw_key_never_written(monkeypatch, caplog, tmp_path):
    secret = "AIza" + "SySUPER_SECRET_PACER_KEY_9876543210"
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)
    monkeypatch.chdir(tmp_path)

    async def fake_sleep(s, _sess):
        mono.advance(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="1", retry_delay="5s", model=HYDROGEN)
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _google_quota_err(body, retry_after_s=5.0)
        yield TextDelta(text="ok")

    with caplog.at_level(logging.DEBUG):
        events1 = _collect(api_client._retry_on_transient(fn, _ctx(api_key=secret)))
        events2 = _collect(api_client._retry_on_transient(fn, _ctx(api_key=secret)))

    # Never in pacer memory/repr, never in logs, never in events, no files written.
    assert secret not in repr(pacer)
    assert secret not in repr(vars(pacer))
    assert secret not in caplog.text
    for ev in events1 + events2:
        assert secret not in repr(ev)
    assert list(tmp_path.iterdir()) == []


# ===========================================================================
# Negative controls per guard operand (status, kind, wait boundary, provider)
# ===========================================================================

def test_qw_negative_non_429_not_quota_handled(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.5)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TurnError(
                "server_error", "503 unavailable", retriable=True,
                upstream_body=_day_quota_body(quota_value="20"), status=503,
            )
        yield TextDelta(text="recovered")

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 3
    assert sleeps == [0.5, 1.0]
    assert any(isinstance(e, TextDelta) and e.text == "recovered" for e in events)


def test_qw_negative_busy_429_keeps_backoff_retry(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.5)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    bare_busy = json.dumps({
        "error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                  "message": "Resource exhausted. Please try again later."}
    })
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TurnError(
                "client_error", "Google is busy", retriable=True,
                upstream_body=bare_busy, status=429, retry_after_s=None,
            )
        yield TextDelta(text="ok")

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 3
    assert sleeps == [0.5, 1.0]
    assert not any(isinstance(e, ModelNotice) for e in events)
    assert any(isinstance(e, TextDelta) and e.text == "ok" for e in events)


def test_qw_wait_60s_boundary_retries_once(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _quota_body(quota_value="5", retry_delay="60s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _google_quota_err(body, retry_after_s=60.0)
        yield TextDelta(text="exact-60")

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 2
    assert sleeps == [60.0]
    assert any(isinstance(e, TextDelta) and e.text == "exact-60" for e in events)


def test_qw_negative_other_provider_not_paced(monkeypatch):
    mono = _FakeClock(1000.0)
    wall = _FakeClock(1_700_000_000.0)
    pacer = quota_pace.QuotaPacer(mono_clock=mono, wall_clock=wall)
    monkeypatch.setattr(quota_pace, "_DEFAULT_PACER", pacer)
    pacer.learn_day_exhausted(FAKE_KEY, CLAUDE, wall.t + 3600.0, "blocked")

    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        yield TextDelta(text="anthropic-ok")

    events = _collect(api_client._retry_on_transient(fn, _ctx(CLAUDE, api_key=FAKE_KEY)))
    assert calls == 1
    assert any(isinstance(e, TextDelta) and e.text == "anthropic-ok" for e in events)


def test_qw_zero_limit_past_300_chars_stays_zero():
    # Live Google free-key refusals place "limit: 0" after ~358 chars of intro text.
    body = _quota_body(
        quota_value=None,
        quota_id="GenerateRequestsPerDayPerProjectPerModel-FreeTier",
        model=HYDROGEN,
        retry_delay="38911s",
        message=("x" * 360) + " limit: 0, model: gemini-4-hydrogen",
    )
    assert gce.classify_429_body(body).kind == "zero"


def test_qw_last_attempt_quota_is_final_not_a_dead_wait(monkeypatch):
    """A per-minute quota on the LAST attempt is final at once: no "trying
    again" notice, no wait, because no send would follow (lander nit fold)."""
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    busy_body = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                      "message": "Resource exhausted. Please try again later."}})
    quota = _quota_body(quota_value="5", retry_delay="13s")
    calls = 0

    async def fn(_ctx):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise _google_quota_err(busy_body)
        raise _google_quota_err(quota, retry_after_s=13.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 3
    assert 13.0 not in sleeps
    assert not any(isinstance(e, ModelNotice) and "trying again in" in e.text for e in events)
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert "trying again in" not in errors[0].message
