"""prioritylane-b -- Priority headers on reviewer + grounding, loop lane/cost, test fence, and probe region field.

Plan: docs/PLANS/rebuild-engine/2026-11-19-prioritylane-b-the-lane-everywhere-and-in-the-loops-count.md
No network calls, no model calls, no browser windows.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
RELAY_DIR = REPO / "tools" / "cc-relay"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(RELAY_DIR) not in sys.path:
    sys.path.insert(0, str(RELAY_DIR))

from server.engine_rebuild import (  # noqa: E402
    cache_telemetry as ct,
    vertex_priority as vp,
    vertex_url,
    vertex_usage as vu,
)
from server.engine_rebuild.confinement import a3_client  # noqa: E402
from server.engine_rebuild.model_router import Provider  # noqa: E402
from server.engine_rebuild.providers import gemini_grounding as gg  # noqa: E402
from server.engine_rebuild.tool_base import ToolContext  # noqa: E402
from server.routes import agent_probe  # noqa: E402
from lib import api_cache_watch as cw, api_cost as costlib  # noqa: E402

ARGON = "gemini-4-argon"
NEON = "gemini-4-neon"
FAKE_KEY = "AQ.Ab8RN6" + "f" * 40


@pytest.fixture(autouse=True)
def _clean_telemetry_and_served():
    ct.reset_cache_telemetry()
    with vu._DIGEST_LOCK:
        vu._SERVED.clear()
    yield
    ct.reset_cache_telemetry()
    with vu._DIGEST_LOCK:
        vu._SERVED.clear()


def _write_loop_settings(values: dict | None = None, *, raw: str | None = None) -> Path:
    assert os.environ.get("CC_RELAY_STATE_HOME"), "refusing to write outside isolated CC_RELAY_STATE_HOME"
    path = vp.store_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    elif values is not None:
        path.write_text(
            json.dumps({"values": {k: {"value": v} for k, v in values.items()}}),
            encoding="utf-8",
        )
    elif path.exists():
        path.unlink()
    return path


def _fake_a3_reviewer(model: str = ARGON) -> a3_client.ResolvedReviewer:
    return a3_client.ResolvedReviewer(
        agent_id="rev-1",
        model=model,
        api_key=FAKE_KEY,
        provider=Provider.VERTEX,
        base_url="https://aiplatform.googleapis.com/v1",
        display_name="Reviewer",
        vertex_project="proj-test-1",
    )


def _capture_a3_headers(monkeypatch, reviewer: a3_client.ResolvedReviewer) -> dict:
    captured: dict = {}

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"candidates": [{"content": {"parts": [
                {"text": '{"verdict":"allow","reason":"ok","confidence":0.9}'}
            ]}}]}

    class _FakeAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def post(self, url, *, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = dict(headers or {})
            return _FakeResp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _FakeAsyncClient())
    out = asyncio.run(a3_client._call_vertex(reviewer, "sys", "payload"))
    assert "allow" in out
    return captured["headers"]


def _capture_grounding_headers(monkeypatch, *, model: str, vertex_route: bool) -> dict:
    captured: dict = {}

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "answer"}]}}]}

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, *, headers=None, json=None, **_k):
            captured["url"] = url
            captured["headers"] = dict(headers or {})
            return _FakeResp()

    monkeypatch.setattr(gg, "_http_client_factory", lambda: _FakeClient())
    ctx = ToolContext(
        session_id=f"sess-{model}",
        working_dir=".",
        agent_id=model,
        model=model,
        api_key=FAKE_KEY,
        vertex_route=vertex_route,
        vertex_project="proj-test-1" if vertex_route else "",
    )
    res = gg.gemini_grounding_handler("latest python", ctx)
    assert res.answer == "answer"
    return captured["headers"]


# ---------------------------------------------------------------------------
# B1 -- Priority headers on a3_client (reviewer) and gemini_grounding
# ---------------------------------------------------------------------------

def test_the_reviewer_sends_the_priority_headers(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: True})
    rev_headers = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    for k, v in vp.PRIORITY_HEADERS.items():
        assert rev_headers.get(k) == v

    grd_headers = _capture_grounding_headers(monkeypatch, model=ARGON, vertex_route=True)
    for k, v in vp.PRIORITY_HEADERS.items():
        assert grd_headers.get(k) == v


def test_the_reviewer_follows_the_row(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: True})
    rev_headers = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(NEON))
    for k in vp.PRIORITY_HEADERS:
        assert k not in rev_headers

    grd_headers = _capture_grounding_headers(monkeypatch, model=NEON, vertex_route=True)
    for k in vp.PRIORITY_HEADERS:
        assert k not in grd_headers


def test_a_torn_axis_sends_no_header_on_the_reviewer(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: True})
    from server.engine_rebuild.capabilities.profile import Layer
    fake_profile = SimpleNamespace(
        vertex_priority="yes",  # non-bool axis
        provenance={"vertex_priority": Layer.MANIFEST},
    )
    monkeypatch.setattr(vp, "_profile", lambda _m: fake_profile)
    rev_headers = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    for k in vp.PRIORITY_HEADERS:
        assert k not in rev_headers


def test_the_setting_off_sends_no_header_on_the_reviewer(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: False})
    rev_headers = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    for k in vp.PRIORITY_HEADERS:
        assert k not in rev_headers

    grd_headers = _capture_grounding_headers(monkeypatch, model=ARGON, vertex_route=True)
    for k in vp.PRIORITY_HEADERS:
        assert k not in grd_headers


def test_the_reviewer_reads_the_setting_per_call(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: True})
    h1 = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    assert "X-Vertex-AI-LLM-Shared-Request-Type" in h1

    _write_loop_settings({vp.PRIORITY_SETTING: False})
    h2 = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    assert "X-Vertex-AI-LLM-Shared-Request-Type" not in h2


def test_a_broken_helper_never_stops_the_reviewer(monkeypatch):
    def _boom(_ctx):
        raise RuntimeError("helper exploded")

    monkeypatch.setattr(vp, "request_headers", _boom)
    rev_headers = _capture_a3_headers(monkeypatch, _fake_a3_reviewer(ARGON))
    assert rev_headers["x-goog-api-key"] == FAKE_KEY
    for k in vp.PRIORITY_HEADERS:
        assert k not in rev_headers

    grd_headers = _capture_grounding_headers(monkeypatch, model=ARGON, vertex_route=True)
    assert grd_headers["x-goog-api-key"] == FAKE_KEY
    for k in vp.PRIORITY_HEADERS:
        assert k not in grd_headers


def test_ai_studio_grounding_gets_no_header(monkeypatch):
    _write_loop_settings({vp.PRIORITY_SETTING: True})
    grd_headers = _capture_grounding_headers(monkeypatch, model=ARGON, vertex_route=False)
    for k in vp.PRIORITY_HEADERS:
        assert k not in grd_headers


# ---------------------------------------------------------------------------
# B2 -- The loop's per-call line names the lane
# ---------------------------------------------------------------------------

def _watch_ctx(provider="vertex", model=ARGON, session_id="s-w1"):
    return SimpleNamespace(
        model_config=SimpleNamespace(provider=provider, model_id=model),
        session_id=session_id,
        vertex_project="proj-1" if provider == "vertex" else "",
    )


def _record_vertex_lane(session_id: str, lane):
    ct.record_cache_usage(
        provider="vertex", model=ARGON, session_id=session_id, agent_id="a", mode="code",
        markers_emitted=0, cache_written_tokens=0, cache_read_tokens=500,
        uncached_input_tokens=500, source_fields=("cachedContentTokenCount",), lane=lane,
    )


def test_the_loop_line_names_the_lane(capsys):
    watch = cw.CacheWatch()
    ctx = _watch_ctx(session_id="s-lane-1")
    _record_vertex_lane("s-lane-1", "priority")
    cw.after_call(watch, ctx, {"input": 1000, "output": 100, "cache_read": 500, "uncached": 500, "cache_write": 0})
    err = capsys.readouterr().err
    assert "cache-watch:" in err
    assert "lane=priority" in err


def test_a_call_with_no_lane_prints_no_lane(capsys):
    watch = cw.CacheWatch()
    ctx = _watch_ctx(session_id="s-nolane")
    cw.after_call(watch, ctx, {"input": 1000, "output": 100})
    err = capsys.readouterr().err
    assert "cache-watch:" in err
    assert "lane=" not in err

    # Non-Vertex call prints no lane even if a Vertex lane exists for the same session.
    vu.note_lane(SimpleNamespace(session_id="s-claude"), True)
    ctx_c = _watch_ctx(provider="anthropic", model="claude-opus-5", session_id="s-claude")
    cw.after_call(cw.CacheWatch(), ctx_c, {"input": 1000, "output": 100})
    err_c = capsys.readouterr().err
    assert "lane=" not in err_c


def test_a_torn_lane_prints_unknown(capsys):
    watch = cw.CacheWatch()
    ctx = _watch_ctx(session_id="s-torn")
    # Inject a torn record with non-string lane directly into the buffer.
    rec = ct.CacheTelemetryRecord(
        provider="vertex", model=ARGON, cache_written_tokens=0,
        cache_read_tokens=500, uncached_input_tokens=500, source_fields=("x",),
        agent_id="a", mode="code", window_key="s-torn",
        followed_agent_switch=False, followed_mode_switch=False,
        floor_suspect=False, markers_emitted=0, lane=123,  # type: ignore[arg-type]
    )
    ct._RECORDS.append(rec)
    cw.after_call(watch, ctx, {"input": 1000, "output": 100, "cache_read": 500, "uncached": 500, "cache_write": 0})
    assert "lane=unknown" in capsys.readouterr().err


def test_a_long_lane_is_capped_on_the_line(capsys):
    watch = cw.CacheWatch()
    ctx = _watch_ctx(session_id="s-long")
    long_val = "CUSTOM_GOOGLE_LANE_" + ("X" * 100)
    _record_vertex_lane("s-long", long_val)
    cw.after_call(watch, ctx, {"input": 1000, "output": 100})
    err = capsys.readouterr().err
    assert ("lane=" + long_val[:64]) in err
    assert long_val[:65] not in err


def test_the_loop_line_reads_one_lane_per_call(capsys):
    watch = cw.CacheWatch()
    ctx = _watch_ctx(session_id="s-once")
    _record_vertex_lane("s-once", "priority")
    cw.after_call(watch, ctx, {"input": 1000, "output": 100})
    assert "lane=priority" in capsys.readouterr().err

    # Second call with no new lane record and no served entry must not replay "priority".
    cw.after_call(watch, ctx, {"input": 1200, "output": 100})
    assert "lane=" not in capsys.readouterr().err


def test_two_runs_keep_their_own_lanes(capsys):
    w1, w2 = cw.CacheWatch(), cw.CacheWatch()
    c1 = _watch_ctx(session_id="s-run-1")
    c2 = _watch_ctx(session_id="s-run-2")
    _record_vertex_lane("s-run-1", "priority")
    _record_vertex_lane("s-run-2", "standard")

    cw.after_call(w1, c1, {"input": 1000, "output": 100})
    e1 = capsys.readouterr().err
    cw.after_call(w2, c2, {"input": 1000, "output": 100})
    e2 = capsys.readouterr().err

    assert "lane=priority" in e1 and "lane=standard" not in e1
    assert "lane=standard" in e2 and "lane=priority" not in e2


def test_a_cut_run_still_prints_its_lane(capsys):
    # Stream saw priority then ON_DEMAND, then cut before CacheTokensUsed reached agent_loop.
    ctx = _watch_ctx(session_id="s-cut")
    vu.note_lane(ctx, True)
    vu._note_traffic(ctx, {"trafficType": "ON_DEMAND_PRIORITY"})
    vu._note_traffic(ctx, {"trafficType": "ON_DEMAND"})
    cw.after_call(cw.CacheWatch(), ctx, {"input": 800, "output": 50})
    assert "lane=standard (downgraded)" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# B3 -- Loop priority pricing in lib/api_cost_priority.py
# ---------------------------------------------------------------------------

def _counts():
    return {"input": 1_000_000, "output": 100_000, "cache_write": 0, "cache_read": 0}


def test_an_unchecked_priority_call_is_named_not_guessed():
    from lib import api_cost_priority as acp
    std = costlib.price(_counts(), ARGON)
    res = acp.price_for_lane(_counts(), ARGON, lane="priority")
    assert res.usd == pytest.approx(std)
    assert res.unchecked is True
    assert "priority, price not checked" in res.note
    assert "priority, price not checked" in res.line_suffix


def test_a_rate_with_no_multiplier_is_unchecked(monkeypatch):
    from lib import api_cost_priority as acp
    monkeypatch.setitem(costlib.PRIORITY_RATES, ARGON, {"src": "cited", "mult": None})
    std = costlib.price(_counts(), ARGON)
    res = acp.price_for_lane(_counts(), ARGON, lane="priority")
    assert res.usd == pytest.approx(std)
    assert res.unchecked is True
    assert "priority, price not checked" in res.note


def test_the_total_counts_unchecked_priority_calls():
    from lib import api_cost_priority as acp
    calls = [
        {"model": ARGON, "counts": _counts(), "lane": "priority"},
        {"model": ARGON, "counts": _counts(), "lane": "priority"},
        {"model": ARGON, "counts": _counts(), "lane": "standard"},
        {"model": ARGON, "counts": _counts(), "lane": "priority"},
    ]
    summary = acp.summarize_calls(calls)
    assert summary["unchecked_priority_calls"] == 3
    assert "3" in summary["total_note"]
    assert "price not checked" in summary["total_note"]
    assert any("priority, price not checked" in r["line"] for r in summary["rows"])
    assert any("3" in line and "price not checked" in line for line in summary["lines"])


def test_a_cited_priority_multiplier_is_applied(monkeypatch):
    from lib import api_cost_priority as acp
    monkeypatch.setitem(costlib.PRIORITY_RATES, ARGON, {"src": "cited", "mult": 2.0})
    std = costlib.price(_counts(), ARGON)
    res = acp.price_for_lane(_counts(), ARGON, lane="priority")
    assert res.usd == pytest.approx(std * 2.0)
    assert res.unchecked is False
    assert res.note == ""
    assert res.line_suffix == ""


def test_a_downgraded_call_is_priced_standard():
    from lib import api_cost_priority as acp
    std = costlib.price(_counts(), ARGON)
    res = acp.price_for_lane(_counts(), ARGON, lane="standard (downgraded)")
    assert res.usd == pytest.approx(std)
    assert res.unchecked is False
    assert res.note == ""
    assert "not checked" not in res.line_suffix


# ---------------------------------------------------------------------------
# B4 -- Test fence in tests/conftest.py isolates CC_RELAY_STATE_HOME
# ---------------------------------------------------------------------------

def test_tests_never_read_the_persons_settings(tmp_path):
    env_home = os.environ.get("CC_RELAY_STATE_HOME", "")
    assert env_home, "CC_RELAY_STATE_HOME must be isolated by tests/conftest.py"
    assert Path(env_home).resolve().is_relative_to(tmp_path.resolve())
    assert vp.store_file().resolve().is_relative_to(tmp_path.resolve())


def test_a_torn_person_file_never_reaches_a_test(tmp_path, monkeypatch):
    fake_local = tmp_path / "fake_person_localappdata"
    torn = fake_local / "cc-relay" / REPO.name.lower() / vp.STORE_NAME
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_text("{corrupt json", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    # Fence's CC_RELAY_STATE_HOME still wins; reading defaults succeeds cleanly.
    assert vp.setting(vp.LOCATION_SETTING) == vp.LOCATION_FROM_ROW
    assert vp.store_file().resolve() != torn.resolve()


def test_the_global_pins_hold_with_us_saved(tmp_path, monkeypatch):
    fake_local = tmp_path / "fake_person_localappdata"
    person_store = fake_local / "cc-relay" / REPO.name.lower() / vp.STORE_NAME
    person_store.parent.mkdir(parents=True, exist_ok=True)
    person_store.write_text(
        json.dumps({"values": {vp.LOCATION_SETTING: {"value": "us"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    url = vertex_url.model_url(ARGON, project="my-proj-1")
    assert "/locations/global/" in url


_SEEN_STATE_HOMES: list[str] = []


@pytest.mark.parametrize("slot", [1, 2])
def test_each_test_gets_its_own_state_home(slot):
    home = os.environ.get("CC_RELAY_STATE_HOME", "")
    assert home
    if slot == 1:
        _write_loop_settings({vp.LOCATION_SETTING: "us"})
        assert vp.setting(vp.LOCATION_SETTING) == "us"
    else:
        assert vp.setting(vp.LOCATION_SETTING) == vp.LOCATION_FROM_ROW
    assert home not in _SEEN_STATE_HOMES
    _SEEN_STATE_HOMES.append(home)


# ---------------------------------------------------------------------------
# B6 -- Probe returns vertex_chosen_location; roster-vertex-project.js reads it
# ---------------------------------------------------------------------------

def _probe_no_project(monkeypatch, model_id: str) -> dict:
    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, _url, **_k):
            return SimpleNamespace(status_code=403)

        async def post(self, _url, **_k):
            return SimpleNamespace(status_code=403)

    monkeypatch.setattr(agent_probe.httpx, "AsyncClient", lambda *a, **k: _FakeClient())
    return asyncio.run(agent_probe.probe_endpoints("k-fake", model_id, project=""))


def _js_words(probe_result: dict, again: str = "Add") -> dict:
    mod_url = (REPO / "js" / "components" / "settings" / "roster-vertex-project.js").resolve().as_uri()
    script = (
        "const mod = await import(process.argv[1]);\n"
        "console.log(JSON.stringify(mod.words(JSON.parse(process.argv[2]), '', process.argv[3])));\n"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, mod_url, json.dumps(probe_result), again],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout.strip())


def test_the_region_line_reads_the_field(monkeypatch):
    _write_loop_settings({vp.LOCATION_SETTING: "us"})
    probe = _probe_no_project(monkeypatch, ARGON)
    assert probe["vertex_project_needed"] is True
    assert probe["vertex_chosen_location"] == "us"
    assert probe["vertex_location"] == "global"

    # Prove JS reads vertex_chosen_location, NOT vertex_note text.
    mutated = dict(probe, vertex_note="unrelated note with Google's eu region inside")
    w = _js_words(mutated, "Add")
    assert w["kind"] == "needs"
    assert "runs only in Google's us region" in w["text"]


def test_an_old_probe_reply_falls_back_to_the_row():
    old_reply = {
        "vertex_project_needed": True,
        "model_display": "Gemini 4 Argon",
        "vertex_location": "global",
        "vertex_note": "Gemini 4 Argon runs in Google's us region.",
    }
    w = _js_words(old_reply, "Save")
    assert "runs only in Google's global region" in w["text"]

    bare_reply = {"vertex_project_needed": True, "model_display": "Gemini 4 Argon"}
    w2 = _js_words(bare_reply, "Save")
    assert "runs only in Google's global region" in w2["text"]


@pytest.mark.parametrize("bad_field", [123, {"r": "us"}, ["us"], None, ""])
def test_a_torn_region_field_is_ignored(bad_field):
    reply = {
        "vertex_project_needed": True,
        "model_display": "Gemini 4 Argon",
        "vertex_chosen_location": bad_field,
        "vertex_location": "global",
    }
    w = _js_words(reply, "Add")
    assert "runs only in Google's global region" in w["text"]


def test_the_probe_sends_only_measured_regions(monkeypatch):
    _write_loop_settings({vp.LOCATION_SETTING: "mars"})
    p_argon = _probe_no_project(monkeypatch, ARGON)
    assert p_argon["vertex_chosen_location"] == "global"

    _write_loop_settings({vp.LOCATION_SETTING: "us"})
    p_neon = _probe_no_project(monkeypatch, NEON)
    assert p_neon["vertex_chosen_location"] == "global"


def test_the_region_line_follows_the_reply():
    r_us = {"vertex_project_needed": True, "model_display": "Gemini 4 Argon",
            "vertex_chosen_location": "us", "vertex_location": "global"}
    r_eu = {"vertex_project_needed": True, "model_display": "Gemini 4 Argon",
            "vertex_chosen_location": "eu", "vertex_location": "global"}
    assert "runs only in Google's us region" in _js_words(r_us)["text"]
    assert "runs only in Google's eu region" in _js_words(r_eu)["text"]
