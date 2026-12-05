"""modeldefaults-c2 (D8) -- models a key's plan cannot run (R1-R5).

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
      (Revision 2026-11-23 21:12, R1-R5 and its 49-case Inputs table).

Every test uses fake keys (built by concatenation for stagedlint), fake errors,
fake clocks, and a temporary relay folder under pytest's tmp_path. No real key,
no network, never touches relay/.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from server import api_key_store, key_pool_store
from server.agent_manager import AgentManager
from server.engine_rebuild import (
    api_client,
    gemini_client_errors as gce,
    key_plan_facts as kpf,
    key_pool_stream as kps,
    quota_pace,
    turn_cancel,
)
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.key_pool_state import KeyPoolState
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import TextDelta, TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.routes import (
    agent_key_detect,
    agent_key_pools,
    agent_keys,
    agents as agents_route,
    engine_rebuild_agent_capabilities as cap_route,
)
from server.routes.shared_state import state

ROOT = Path(__file__).resolve().parents[1]
ARGON = "gemini-4-argon"
HYDROGEN = "gemini-4-hydrogen"
NEON = "gemini-4-neon"
VERTEX_ARGON = "publishers/google/models/gemini-4-argon"
CLAUDE = "claude-sonnet-4-6"
KEY_A = "AIza" + "SyFAKE_KEYPLAN_ALPHA_000111222"
KEY_B = "AIza" + "SyFAKE_KEYPLAN_BRAVO_333444555"
KEY_C = "AIza" + "SyFAKE_KEYPLAN_CHARLIE_6667778"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    from server.routes import model_list
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay))
    monkeypatch.setattr(state, "relay_dir", str(relay), raising=False)
    monkeypatch.setattr(model_list, "after_roster_change", lambda *_a, **_k: None)
    quota_pace.reset_default_pacer()
    agent_key_pools._CACHE.clear()
    yield relay
    quota_pace.reset_default_pacer()
    agent_key_pools._CACHE.clear()


# ---------------------------------------------------------------------------
# Helpers: fake 429 bodies, contexts, HTTP handlers, roster manager
# ---------------------------------------------------------------------------

def _zero_body(
    *,
    free_tier: bool = True,
    model: str = ARGON,
    window: str = "day",
    message: str | None = None,
) -> str:
    tier_tag = "-FreeTier" if free_tier else "-Tier1"
    metric = (
        "generativelanguage.googleapis.com/generate_content_free_tier_requests"
        if free_tier
        else "generativelanguage.googleapis.com/generate_content_requests"
    )
    qid = (
        f"GenerateRequestsPerDayPerProjectPerModel{tier_tag}"
        if window == "day"
        else f"GenerateRequestsPerMinutePerProjectPerModel{tier_tag}"
    )
    msg = message if message is not None else (
        f"You exceeded your current quota. Quota exceeded for metric: {metric}, "
        f"limit: 0, model: {model}"
    )
    return json.dumps({
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": msg,
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaMetric": metric,
                            "quotaId": qid,
                            "quotaValue": "0",
                            "quotaDimensions": {"location": "global", "model": model},
                        }
                    ],
                },
                {
                    "@type": "type.googleapis.com/google.rpc.RetryInfo",
                    "retryDelay": "38911s",
                },
            ],
        }
    })


def _busy_body() -> str:
    return json.dumps({
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "Resource exhausted. Please try again later.",
        }
    })


def _ctx(
    model_id: str = ARGON,
    *,
    api_key: str = KEY_A,
    session_id: str = "kp-sess",
    vertex_project: str = "",
    key_pool=None,
) -> TurnContext:
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=("sys",),
        enabled_tools=(),
        model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=session_id,
        api_key=api_key,
        vertex_project=vertex_project,
        key_pool=key_pool,
    )


def _collect(agen) -> list:
    async def _run():
        return [ev async for ev in agen]
    return asyncio.run(_run())


class _FakeHandler:
    def __init__(self, body: dict | str | bytes = b"") -> None:
        if isinstance(body, dict):
            raw = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = body
        self.headers = {"Content-Length": str(len(raw)), "Content-Type": "application/json"}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status: int | None = None
        self.resp_headers: dict[str, str] = {}
        self.close_connection = False

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, key: str, value: str) -> None:
        self.resp_headers[key] = value

    def end_headers(self) -> None:
        pass

    def json_body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _make_manager(relay: Path, monkeypatch) -> AgentManager:
    am = AgentManager(str(relay))
    monkeypatch.setattr(state, "get_agent_manager", lambda _r=None: am, raising=False)
    return am


# ===========================================================================
# R2 -- Refusal learning, paid-tier zero bug, pool member, Stop, code
# ===========================================================================

def test_kp_no_body_learns_nothing(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("client_error", "429", retriable=True, upstream_body="", status=429)
        if False:
            yield None

    _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 3
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_torn_body_learns_nothing(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)

    async def fn(_c):
        raise TurnError("client_error", "429", retriable=True,
                        upstream_body="{not valid json", status=429)
        if False:
            yield None

    _collect(api_client._retry_on_transient(fn, _ctx()))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_huge_body_learns_nothing(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    # Past _MAX_JSON_PARSE (256 KB) with limit: 0 past _MAX_RAW_INSPECT (4096): not zero.
    huge = ('{"error": {"message": "' + ("a" * 260_000) + ' limit: 0"}}')

    async def fn(_c):
        raise TurnError("client_error", "429", retriable=True,
                        upstream_body=huge, status=429)
        if False:
            yield None

    _collect(api_client._retry_on_transient(fn, _ctx()))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_other_provider_never_learns(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("rate_limited", "anthropic 429", retriable=True,
                        upstream_body=_zero_body(), status=429)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx(CLAUDE, api_key=KEY_A)))
    assert calls == 3
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors[0].code == "rate_limited"
    assert kpf.fact_for("anthropic", KEY_A, CLAUDE, relay_dir=str(_isolated)) is None
    assert kpf.fact_for("google", KEY_A, CLAUDE, relay_dir=str(_isolated)) is None


def test_kp_learn_twice_one_fact(_isolated):
    body = _zero_body()

    async def fn(_c):
        raise TurnError("client_error", "free tier", retriable=False,
                        upstream_body=body, status=429)
        if False:
            yield None

    _collect(api_client._retry_on_transient(fn, _ctx()))
    _collect(api_client._retry_on_transient(fn, _ctx()))
    facts = kpf.facts_for("google", KEY_A, relay_dir=str(_isolated))
    assert list(facts.keys()) == [ARGON]


def test_kp_pool_member_only(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    clock = [1_700_000_000.0]
    pool_state = KeyPoolState(str(_isolated), clock=lambda: clock[0])
    m1 = key_pool_store.PoolMember("m1", "Free Key", KEY_A, "")
    m2 = key_pool_store.PoolMember("m2", "Paid Key", KEY_B, "")
    resolved = key_pool_store.ResolvedPool("pool_1", "Google Pool", "google", (m1, m2))
    handle = kps.KeyPoolHandle(resolved, pool_state)

    body = _zero_body(free_tier=True, model=ARGON)
    seen_keys: list[str] = []

    async def bridge(ctx):
        seen_keys.append(ctx.api_key)
        if ctx.api_key == KEY_A:
            raise TurnError("client_error", "free tier", retriable=False,
                            upstream_body=body, status=429)
        yield TextDelta(text="from-paid-member")

    events = _collect(
        kps.stream_pooled(bridge, _ctx(ARGON, api_key="", key_pool=handle), handle,
                          retry=api_client._retry_on_transient)
    )
    assert seen_keys == [KEY_A, KEY_B]
    assert any(isinstance(e, TextDelta) and e.text == "from-paid-member" for e in events)
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None
    assert kpf.fact_for("google", KEY_B, ARGON, relay_dir=str(_isolated)) is None


def test_kp_write_fails_refusal_stands(_isolated, monkeypatch, caplog):
    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    body = _zero_body(free_tier=True, model=ARGON)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("client_error", "This model " + gce.FREE_TIER_PHRASE,
                        retriable=True, upstream_body=body, status=429)
        if False:
            yield None

    with caplog.at_level(logging.WARNING):
        events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].retriable is False
    assert errors[0].code == "model_not_on_plan"
    assert gce.FREE_TIER_PHRASE in errors[0].message
    assert KEY_A not in caplog.text


def test_kp_zero_final_code(_isolated):
    body = _zero_body(free_tier=True, model=ARGON)
    free_msg = (
        "This model " + gce.FREE_TIER_PHRASE + ", and this Gemini API key is a free-tier key."
    )

    async def fn(_c):
        raise TurnError("client_error", free_msg, retriable=False,
                        upstream_body=body, status=429)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].code == "model_not_on_plan"
    assert errors[0].retriable is False
    assert errors[0].message == free_msg


def test_kp_paid_zero_not_resent(_isolated, monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _zero_body(free_tier=False, model=ARGON)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        # Paid-tier zero bug: bridge raised retriable=True.
        raise TurnError("client_error", "raw", retriable=True,
                        upstream_body=body, status=429, retry_after_s=5.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert sleeps == []
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].code == "model_not_on_plan"
    assert errors[0].retriable is False
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None


def test_kp_minute_zero_final(_isolated, monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(s, _sess):
        sleeps.append(s)
        return False

    monkeypatch.setattr(turn_cancel, "sleep", fake_sleep)
    body = _zero_body(free_tier=False, model=ARGON, window="minute")
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("client_error", "raw", retriable=True,
                        upstream_body=body, status=429, retry_after_s=10.0)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 1
    assert sleeps == []
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors[0].code == "model_not_on_plan"
    assert errors[0].retriable is False


def test_kp_zero_after_busy_final(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TurnError("client_error", "Google is busy", retriable=True,
                            upstream_body=_busy_body(), status=429)
        raise TurnError("client_error", "raw", retriable=True,
                        upstream_body=_zero_body(free_tier=False), status=429)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 2  # busy retried once, then zero was final at once (no 3rd send)
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert errors[0].code == "model_not_on_plan"
    assert errors[0].retriable is False


def test_kp_stop_learns_nothing(_isolated):
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("client_error", "Google is busy", retriable=True,
                        upstream_body=_busy_body(), status=429)
        if False:
            yield None

    async def run():
        token = turn_cancel.begin("kp-stop-sess")
        try:
            async def trigger_stop():
                await asyncio.sleep(0.05)
                turn_cancel.cancel_chat("kp-stop-sess")

            stopper = asyncio.create_task(trigger_stop())
            events = [
                e async for e in api_client._retry_on_transient(
                    fn, _ctx(session_id="kp-stop-sess")
                )
            ]
            await stopper
            return events
        finally:
            turn_cancel.end(token)

    asyncio.run(run())
    assert calls == 1
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_paid_zero_words(_isolated):
    body = _zero_body(free_tier=False, model=ARGON)

    async def fn(_c):
        raise TurnError("client_error", "raw", retriable=True,
                        upstream_body=body, status=429)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    errors = [e for e in events if isinstance(e, TurnError)]
    assert len(errors) == 1
    assert "Google allows no requests for Gemini 4 Argon" in errors[0].message
    assert "limit: 0" in errors[0].message
    assert "free tier" not in errors[0].message.lower()


# ===========================================================================
# R1 -- The facts file (persistence, corruption, expiry, clock step, atomic)
# ===========================================================================

def test_kp_missing_file_empty(_isolated):
    assert not (_isolated / kpf.FILENAME).exists()
    assert kpf.facts_for("google", KEY_A, relay_dir=str(_isolated)) == {}
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_corrupt_file_empty(_isolated):
    path = _isolated / kpf.FILENAME
    path.write_text("{corrupt-json-not-closed", encoding="utf-8")
    assert kpf.facts_for("google", KEY_A, relay_dir=str(_isolated)) == {}
    # Next learn rewrites clean JSON.
    assert kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated), now=1_700_000_000.0)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data.get("version") == 1
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated), now=1_700_000_010.0) is not None


def test_kp_expired_dropped_on_write(_isolated):
    t0 = 1_700_000_000.0
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0)
    after_midnight = gce.next_pacific_midnight(t0) + 10.0
    kpf.learn("google", KEY_A, NEON, relay_dir=str(_isolated), now=after_midnight)
    raw = json.loads((_isolated / kpf.FILENAME).read_text(encoding="utf-8"))
    stored_models = [m for b in raw["keys"].values() for m in b["models"].keys()]
    assert NEON in stored_models
    assert ARGON not in stored_models


def test_kp_expired_not_a_fact(_isolated):
    t0 = 1_700_000_000.0
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0)
    past = gce.next_pacific_midnight(t0) + 1.0
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated), now=past) is None


def test_kp_clock_back_keeps_expiry(_isolated):
    t0 = 1_700_000_000.0
    expected_exp = gce.next_pacific_midnight(t0)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0)
    # Clock steps back 6 hours: stored expiry instant stands unchanged.
    fact_back = kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0 - 21600.0)
    assert fact_back is not None
    assert fact_back["expires_at"] == expected_exp


def test_kp_atomic_write(_isolated):
    t0 = 1_700_000_000.0
    errors: list[Exception] = []

    def worker(model_id: str):
        try:
            for _ in range(10):
                kpf.learn("google", KEY_A, model_id, relay_dir=str(_isolated), now=t0)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(m,)) for m in (ARGON, NEON)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(30)
    assert not errors
    path = _isolated / kpf.FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0 + 1) is not None
    assert kpf.fact_for("google", KEY_A, NEON, relay_dir=str(_isolated), now=t0 + 1) is not None
    assert not list(_isolated.glob("*.tmp"))


def test_kp_crash_keeps_old_file(_isolated, monkeypatch):
    t0 = 1_700_000_000.0
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated), now=t0)
    path = _isolated / kpf.FILENAME
    before = path.read_text(encoding="utf-8")

    def crash_replace(_src, _dst):
        raise OSError("simulated crash mid-replace")

    monkeypatch.setattr(os, "replace", crash_replace)
    assert kpf.learn("google", KEY_A, NEON, relay_dir=str(_isolated), now=t0 + 1) is False
    assert path.read_text(encoding="utf-8") == before
    assert not list(_isolated.glob("*.tmp"))


# ===========================================================================
# R1 / R4 -- Key isolation, pooling, sharing, key never written
# ===========================================================================

def test_kp_pooled_seat_by_members(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    status, created = key_pool_store.create_pool(am, "Work Google", "google", KEY_A, "K1", "")
    assert status == 200
    pool_id = created["pool"]["id"]
    assert key_pool_store.add_member(am, pool_id, KEY_B, "K2", "")[0] == 200

    # Only K1 has the fact -> pooled seat NOT marked yet.
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    async def fake_discover(_key, _base=""):
        return [
            DiscoveredModel(ARGON, "Gemini 4 Argon", {}),
            DiscoveredModel(HYDROGEN, "Gemini 4 Hydrogen", {}),
        ]

    monkeypatch.setitem(agent_key_detect.ADAPTERS, "google_ai_studio", fake_discover)
    seat = {"id": "seat-pool", "provider": "google", "model": HYDROGEN,
            "api_key": "", "api_key_pool": pool_id}
    res1 = asyncio.run(agent_key_detect._refresh_agent(am, seat))
    argon1 = next(m for m in res1["models"] if m["model_id"] == ARGON)
    assert not argon1.get("not_on_plan")

    # Now BOTH members K1 and K2 have the fact -> pooled seat IS marked!
    kpf.learn("google", KEY_B, ARGON, relay_dir=str(_isolated))
    res2 = asyncio.run(agent_key_detect._refresh_agent(am, seat))
    argon2 = next(m for m in res2["models"] if m["model_id"] == ARGON)
    assert argon2.get("not_on_plan") is True


def test_kp_new_key_clean(_isolated):
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None
    assert kpf.fact_for("google", KEY_B, ARGON, relay_dir=str(_isolated)) is None


def test_kp_removed_key_no_match(_isolated):
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    assert kpf.all_keys_fact("google", [(KEY_B, "")], ARGON, relay_dir=str(_isolated)) is None
    assert kpf.all_keys_fact("google", [], ARGON, relay_dir=str(_isolated)) is None


def test_kp_one_key_two_seats(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    async def fake_discover(_key, _base=""):
        return [DiscoveredModel(ARGON, "Gemini 4 Argon", {})]

    monkeypatch.setitem(agent_key_detect.ADAPTERS, "google_ai_studio", fake_discover)
    seat1 = {"id": "seat-1", "provider": "google", "model": HYDROGEN, "api_key": KEY_A}
    seat2 = {"id": "seat-2", "provider": "google", "model": HYDROGEN, "api_key": KEY_A}
    r1 = asyncio.run(agent_key_detect._refresh_agent(am, seat1))
    r2 = asyncio.run(agent_key_detect._refresh_agent(am, seat2))
    assert r1["models"][0].get("not_on_plan") is True
    assert r2["models"][0].get("not_on_plan") is True


def test_kp_key_never_written(_isolated, caplog, monkeypatch):
    secret = "AIza" + "SyNEVER_WRITE_PLAN_KEY_99887766"
    body = _zero_body(free_tier=True, model=ARGON)

    async def fn(_c):
        raise TurnError("client_error", "This model " + gce.FREE_TIER_PHRASE,
                        retriable=False, upstream_body=body, status=429)
        if False:
            yield None

    with caplog.at_level(logging.DEBUG):
        events = _collect(api_client._retry_on_transient(fn, _ctx(ARGON, api_key=secret)))

    file_text = (_isolated / kpf.FILENAME).read_text(encoding="utf-8")
    assert secret not in file_text
    assert secret not in caplog.text
    for ev in events:
        assert secret not in repr(ev)

    # Also verify save refusal reply never contains raw key.
    am = _make_manager(_isolated, monkeypatch)
    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-secret-argon", "name": "Argon", "provider": "google", "model": ARGON, "api_key": secret,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 409
    assert secret not in h.wfile.getvalue().decode("utf-8")


# ===========================================================================
# R1 / R3 -- Model id normalization & sent-model attribution
# ===========================================================================

def test_kp_blank_model_no_fact(_isolated):
    assert kpf.learn("google", KEY_A, "", relay_dir=str(_isolated)) is False
    assert kpf.learn("google", KEY_A, "   ", relay_dir=str(_isolated)) is False
    assert kpf.fact_for("google", KEY_A, "", relay_dir=str(_isolated)) is None
    assert not (_isolated / kpf.FILENAME).exists()


def test_kp_unknown_model_no_mark(_isolated):
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    rows = [{"model_id": "gemini-9-brandnew", "display_name": "Gemini 9 Brandnew"}]
    marked = kpf.mark_model_rows(rows, "google", [(KEY_A, "")], relay_dir=str(_isolated))
    assert not marked[0].get("not_on_plan")


def test_kp_bare_id_matches(_isolated):
    kpf.learn("google", KEY_A, "models/GEMINI-4-ARGON", relay_dir=str(_isolated))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None
    assert kpf.fact_for("google", KEY_A, VERTEX_ARGON, relay_dir=str(_isolated)) is not None
    assert kpf.fact_for("google", KEY_A, "models/gemini-4-argon", relay_dir=str(_isolated)) is not None


def test_kp_learned_for_sent_model(_isolated):
    # Body names another model ("gemini-4-neon"), but we SENT "gemini-4-argon".
    body = _zero_body(free_tier=True, model=NEON)

    async def fn(_c):
        raise TurnError("client_error", "free tier", retriable=False,
                        upstream_body=body, status=429)
        if False:
            yield None

    _collect(api_client._retry_on_transient(fn, _ctx(ARGON, api_key=KEY_A)))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None
    assert kpf.fact_for("google", KEY_A, NEON, relay_dir=str(_isolated)) is None


# ===========================================================================
# R3 -- The three list routes (chat, Settings, pool) + UI node suite
# ===========================================================================

def test_kp_list_unmarked_without_fact(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)

    async def fake_discover(_key, _base=""):
        return [DiscoveredModel(ARGON, "Gemini 4 Argon", {})]

    monkeypatch.setitem(agent_key_detect.ADAPTERS, "google_ai_studio", fake_discover)
    seat = {"id": "seat-g", "provider": "google", "model": HYDROGEN, "api_key": KEY_A}
    res = asyncio.run(agent_key_detect._refresh_agent(am, seat))
    assert "not_on_plan" not in res["models"][0]


def test_kp_settings_all_keys_rule(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert api_key_store.add_key(am, "google", "Free Key", KEY_A)[0] == 200
    assert api_key_store.add_key(am, "google", "Paid Key", KEY_B)[0] == 200

    async def fake_live(provider, records, on_discovered=None):
        return {
            "provider": provider,
            "live": True,
            "sources": [{"label": "from AI Studio", "ok": True, "count": 2}],
            "models": [
                {"model_id": ARGON, "display_name": "Gemini 4 Argon", "sources": ["from AI Studio"]},
                {"model_id": HYDROGEN, "display_name": "Gemini 4 Hydrogen", "sources": ["from AI Studio"]},
            ],
        }

    monkeypatch.setattr(cap_route.roster_listing, "list_live_models", fake_live)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    # No key chosen: only KEY_A has fact, KEY_B does not -> unmarked!
    h1 = _FakeHandler({"provider": "google"})
    cap_route._post_live_models(h1)
    m1 = {m["model_id"]: m for m in h1.json_body()["models"]}
    assert not m1[ARGON].get("not_on_plan")

    # Chosen key = KEY_A -> marked!
    h_chosen = _FakeHandler({"provider": "google", "api_key_id": api_key_store.fingerprint(KEY_A)})
    cap_route._post_live_models(h_chosen)
    mc = {m["model_id"]: m for m in h_chosen.json_body()["models"]}
    assert mc[ARGON].get("not_on_plan") is True
    assert not mc[HYDROGEN].get("not_on_plan")

    # Now BOTH saved Google keys have the fact -> no key chosen IS marked!
    kpf.learn("google", KEY_B, ARGON, relay_dir=str(_isolated))
    h2 = _FakeHandler({"provider": "google"})
    cap_route._post_live_models(h2)
    m2 = {m["model_id"]: m for m in h2.json_body()["models"]}
    assert m2[ARGON].get("not_on_plan") is True
    assert not m2[HYDROGEN].get("not_on_plan")


def test_kp_pool_all_members_rule(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    status, created = key_pool_store.create_pool(am, "Pool G", "google", KEY_A, "K1", "")
    assert status == 200
    pool_id = created["pool"]["id"]
    assert key_pool_store.add_member(am, pool_id, KEY_B, "K2", "")[0] == 200

    async def fake_live(provider, records, on_discovered=None):
        return {
            "provider": provider,
            "live": True,
            "sources": [{"label": "from AI Studio", "ok": True, "count": 2}],
            "models": [
                {"model_id": ARGON, "display_name": "Gemini 4 Argon", "sources": ["from AI Studio"]},
                {"model_id": HYDROGEN, "display_name": "Gemini 4 Hydrogen", "sources": ["from AI Studio"]},
            ],
        }

    monkeypatch.setattr(agent_key_pools, "_live", fake_live)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    # Only member 1 has fact -> pool list unmarked.
    st1, p1 = agent_key_pools._models(am, {"pool_id": pool_id})
    assert st1 == 200
    m1 = {m["model_id"]: m for m in p1["models"]}
    assert not m1[ARGON].get("not_on_plan")

    # Both members have fact -> pool list marked (even while live cache is warm!).
    kpf.learn("google", KEY_B, ARGON, relay_dir=str(_isolated))
    st2, p2 = agent_key_pools._models(am, {"pool_id": pool_id})
    assert st2 == 200
    m2 = {m["model_id"]: m for m in p2["models"]}
    assert m2[ARGON].get("not_on_plan") is True
    assert not m2[HYDROGEN].get("not_on_plan")


def test_kp_list_read_fails_unmarked(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)

    def broken_read(*_a, **_k):
        raise OSError("cannot read facts")

    monkeypatch.setattr(kpf, "all_keys_fact", broken_read)

    async def fake_discover(_key, _base=""):
        return [DiscoveredModel(ARGON, "Gemini 4 Argon", {})]

    monkeypatch.setitem(agent_key_detect.ADAPTERS, "google_ai_studio", fake_discover)
    seat = {"id": "seat-g", "provider": "google", "model": HYDROGEN, "api_key": KEY_A}
    res = asyncio.run(agent_key_detect._refresh_agent(am, seat))
    assert len(res["models"]) == 1
    assert not res["models"][0].get("not_on_plan")


def test_kp_ui_suite_executes_under_node():
    """Executes tests/test_keyplan_ui.js (covers test_kp_list_mark_words,
    test_kp_page_torn_row_unmarked, test_kp_every_model_marked_shown, and
    test_kp_chat_cache_dropped)."""
    harness = ROOT / "tests" / "test_keyplan_ui.js"
    assert harness.exists()
    node = shutil.which("node")
    assert node, "node is not on PATH"
    done = subprocess.run(
        [node, "--test", str(harness)],
        capture_output=True, text=True, timeout=180, cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
    )
    tail = (done.stdout or "")[-3000:] + (done.stderr or "")[-1500:]
    assert done.returncode == 0, tail
    assert "# fail 0" in (done.stdout or ""), tail
    assert "# pass 4" in (done.stdout or ""), tail


# ===========================================================================
# R4 -- Save guard in server/routes/agents.py (409)
# ===========================================================================

def test_kp_save_without_fact(_isolated, monkeypatch):
    _make_manager(_isolated, monkeypatch)
    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-h", "name": "Hydrogen", "provider": "google", "model": HYDROGEN, "api_key": KEY_A,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 200


def test_kp_bad_body_today(_isolated, monkeypatch):
    _make_manager(_isolated, monkeypatch)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    # Missing required model / name on add -> today's 400, before the guard.
    h = _FakeHandler({"action": "add", "agent": {"provider": "google", "api_key": KEY_A}})
    agents_route._post_agents_manage(h)
    assert h.status == 400


def test_kp_rename_not_refused(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    ok, _ = am.add_agent({
        "id": "seat-argon", "name": "Argon Old", "provider": "google",
        "model": ARGON, "api_key": KEY_A,
    })
    assert ok
    # Fact learned after seat was already saved; renaming without changing model must succeed.
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    h = _FakeHandler({"action": "update", "agent_id": "seat-argon",
                      "agent": {"name": "Argon Renamed"}})
    agents_route._post_agents_manage(h)
    assert h.status == 200
    assert am.get_agent("seat-argon")["name"] == "Argon Renamed"

    # Sending the same model unchanged during a rename is also not refused.
    h2 = _FakeHandler({"action": "update", "agent_id": "seat-argon",
                       "agent": {"name": "Argon Renamed 2", "model": ARGON}})
    agents_route._post_agents_manage(h2)
    assert h2.status == 200


def test_kp_save_refused_409(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    ok, _ = am.add_agent({
        "id": "seat-g", "name": "My Gemini", "provider": "google",
        "model": HYDROGEN, "api_key": KEY_A,
    })
    assert ok
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    # Add with refused model -> 409.
    h_add = _FakeHandler({"action": "add", "agent": {
        "id": "seat-argon-new", "name": "Argon Seat", "provider": "google", "model": ARGON, "api_key": KEY_A,
    }})
    agents_route._post_agents_manage(h_add)
    assert h_add.status == 409

    # Update (or Save as default from a stale window) to refused model -> 409, old model kept.
    h_upd = _FakeHandler({"action": "update", "agent_id": "seat-g",
                          "agent": {"model": ARGON}})
    agents_route._post_agents_manage(h_upd)
    assert h_upd.status == 409
    assert am.get_agent("seat-g")["model"] == HYDROGEN


def test_kp_two_saves_both_judged(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert am.add_agent({
        "id": "seat-1", "name": "Seat 1", "provider": "google",
        "model": HYDROGEN, "api_key": KEY_A,
    })[0]
    assert am.add_agent({
        "id": "seat-2", "name": "Seat 2", "provider": "google",
        "model": HYDROGEN, "api_key": KEY_A,
    })[0]
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    statuses: list[int] = []

    def do_save(seat_id: str):
        h = _FakeHandler({"action": "update", "agent_id": seat_id, "agent": {"model": ARGON}})
        agents_route._post_agents_manage(h)
        statuses.append(h.status)

    t1 = threading.Thread(target=do_save, args=("seat-1",))
    t2 = threading.Thread(target=do_save, args=("seat-2",))
    t1.start()
    t2.start()
    t1.join(15)
    t2.join(15)
    assert statuses == [409, 409]


def test_kp_save_read_fails_saves(_isolated, monkeypatch):
    _make_manager(_isolated, monkeypatch)

    def broken(*_a, **_k):
        raise OSError("unreadable")

    monkeypatch.setattr(kpf, "all_keys_fact", broken)
    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-argon-fallback", "name": "Argon", "provider": "google", "model": ARGON, "api_key": KEY_A,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 200


def test_kp_save_words(_isolated, monkeypatch):
    _make_manager(_isolated, monkeypatch)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-argon-words", "name": "Argon", "provider": "google", "model": ARGON, "api_key": KEY_A,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 409
    assert h.json_body()["error"] == (
        "Gemini 4 Argon is not on this key's plan: Google allows it no requests "
        "on this key. Pick another model, or use a paid key and press Check key."
    )


# ===========================================================================
# R5 -- The way back (Check key forgets, good send clears, race, write fail)
# ===========================================================================

def test_kp_check_key_no_facts(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert api_key_store.add_key(am, "google", "Key A", KEY_A)[0] == 200
    key_id = api_key_store.fingerprint(KEY_A)

    async def fake_check(_record, _label):
        return {"ok": True, "kind": "ok", "detail": "", "reason": "Works."}

    monkeypatch.setattr(agent_keys, "check_record", fake_check)
    st, payload = agent_keys._check(am, key_id)
    assert st == 200 and payload["ok"] is True


def test_kp_good_send_clears(_isolated):
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None

    async def ok_fn(_c):
        yield TextDelta(text="it works now")

    events = _collect(api_client._retry_on_transient(ok_fn, _ctx(ARGON, api_key=KEY_A)))
    assert any(isinstance(e, TextDelta) and e.text == "it works now" for e in events)
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None


def test_kp_check_key_races_learn(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert api_key_store.add_key(am, "google", "Key A", KEY_A)[0] == 200
    key_id = api_key_store.fingerprint(KEY_A)

    async def fake_check(_record, _label):
        return {"ok": True, "kind": "ok", "detail": "", "reason": "Works."}

    monkeypatch.setattr(agent_keys, "check_record", fake_check)
    errs: list[Exception] = []

    def do_learn():
        try:
            for _ in range(8):
                kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    def do_check():
        try:
            for _ in range(8):
                st, _ = agent_keys._check(am, key_id)
                assert st == 200
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    t1 = threading.Thread(target=do_learn)
    t2 = threading.Thread(target=do_check)
    t1.start()
    t2.start()
    t1.join(30)
    t2.join(30)
    assert not errs
    # File is valid JSON (both writers atomic, never torn).
    path = _isolated / kpf.FILENAME
    if path.exists():
        assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)


def test_kp_forget_fails_check_answers(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert api_key_store.add_key(am, "google", "Key A", KEY_A)[0] == 200
    key_id = api_key_store.fingerprint(KEY_A)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    async def fake_check(_record, _label):
        return {"ok": True, "kind": "ok", "detail": "", "reason": "Works."}

    def boom(*_a, **_k):
        raise OSError("disk read-only")

    monkeypatch.setattr(agent_keys, "check_record", fake_check)
    monkeypatch.setattr(kpf, "forget_fingerprint", boom)
    st, payload = agent_keys._check(am, key_id)
    assert st == 200 and payload["ok"] is True


def test_kp_check_key_forgets(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    assert api_key_store.add_key(am, "google", "Key A", KEY_A)[0] == 200
    key_id = api_key_store.fingerprint(KEY_A)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None

    async def fake_check(_record, _label):
        return {"ok": True, "kind": "ok", "detail": "", "reason": "Works."}

    monkeypatch.setattr(agent_keys, "check_record", fake_check)
    st, payload = agent_keys._check(am, key_id)
    assert st == 200 and payload["ok"] is True
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None

    # Next list open shows the row unmarked.
    async def fake_discover(_key, _base=""):
        return [DiscoveredModel(ARGON, "Gemini 4 Argon", {})]

    monkeypatch.setitem(agent_key_detect.ADAPTERS, "google_ai_studio", fake_discover)
    seat = {"id": "seat-g", "provider": "google", "model": HYDROGEN, "api_key": KEY_A}
    res = asyncio.run(agent_key_detect._refresh_agent(am, seat))
    assert not res["models"][0].get("not_on_plan")


# ===========================================================================
# Negative controls per guard operand (hard rule 8)
# ===========================================================================

def test_kp_negative_non_429_zero_body_not_learned(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    calls = 0

    async def fn(_c):
        nonlocal calls
        calls += 1
        raise TurnError("server_error", "503", retriable=True,
                        upstream_body=_zero_body(), status=503)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert calls == 3
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None
    assert all(getattr(e, "code", "") != "model_not_on_plan" for e in events)


def test_kp_negative_prepay_not_learned(_isolated, monkeypatch):
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.setattr(api_client.random, "uniform", lambda _a, _b: 0.0)
    body = _zero_body(message="Prepay credits depleted; limit: 0")

    async def fn(_c):
        raise TurnError("client_error", "prepay", retriable=False,
                        upstream_body=body, status=429)
        if False:
            yield None

    events = _collect(api_client._retry_on_transient(fn, _ctx()))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is None
    errors = [e for e in events if isinstance(e, TurnError)]
    assert errors and errors[0].code == "client_error"


def test_kp_negative_refusal_and_empty_stream_keep_fact(_isolated):
    from server.engine_rebuild.stream_events import ModelRefusal
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    async def refusal_fn(_c):
        yield ModelRefusal(
            provider="google", category="safety", area="", explanation="",
            message="refused", vendor_signal="SAFETY",
        )

    _collect(api_client._retry_on_transient(refusal_fn, _ctx(ARGON, api_key=KEY_A)))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None

    async def empty_fn(_c):
        if False:
            yield None

    _collect(api_client._retry_on_transient(empty_fn, _ctx(ARGON, api_key=KEY_A)))
    assert kpf.fact_for("google", KEY_A, ARGON, relay_dir=str(_isolated)) is not None


def test_kp_negative_save_pool_partial_not_refused(_isolated, monkeypatch):
    am = _make_manager(_isolated, monkeypatch)
    status, created = key_pool_store.create_pool(am, "Partial Pool", "google", KEY_A, "K1", "")
    assert status == 200
    pool_id = created["pool"]["id"]
    assert key_pool_store.add_member(am, pool_id, KEY_B, "K2", "")[0] == 200
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))

    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-pool-argon", "name": "Pool Argon", "provider": "google",
        "model": ARGON, "api_key_pool": pool_id,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 200

    # Once EVERY member has the fact, updating another seat on that pool to ARGON is 409.
    kpf.learn("google", KEY_B, ARGON, relay_dir=str(_isolated))
    h2 = _FakeHandler({"action": "add", "agent": {
        "id": "seat-pool-argon-2", "name": "Pool Argon 2", "provider": "google",
        "model": ARGON, "api_key_pool": pool_id,
    }})
    agents_route._post_agents_manage(h2)
    assert h2.status == 409


def test_kp_negative_save_non_google_not_refused(_isolated, monkeypatch):
    _make_manager(_isolated, monkeypatch)
    kpf.learn("google", KEY_A, ARGON, relay_dir=str(_isolated))
    h = _FakeHandler({"action": "add", "agent": {
        "id": "seat-anth", "name": "Claude", "provider": "anthropic",
        "model": ARGON, "api_key": KEY_A,
    }})
    agents_route._post_agents_manage(h)
    assert h.status == 200
