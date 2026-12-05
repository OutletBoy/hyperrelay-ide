"""prioritylane-a -- the Vertex lane shows on the IDE's screen, and region words follow vertex.location.

Plan: docs/PLANS/rebuild-engine/2026-11-19-prioritylane-a-the-lane-shows-on-the-ides-screen.md
No network calls, no model calls, no browser windows. JS modules are exercised
through Node against a minimal DOM harness that also forbids innerHTML writes.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild import (
    agent_loop as al,
    cache_telemetry as ct,
    vertex_priority as vp,
    vertex_usage as vu,
)
from server.engine_rebuild.agent_loop import AgentLoopConfig
from server.engine_rebuild.assembler import PromptCompilationConfig
from server.engine_rebuild.model_router import ModelConfig, Provider, get_model_config
from server.engine_rebuild.stream_events import CacheTokensUsed, TurnComplete, TurnResult
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.token_budget import TokenBudget
from server.engine_rebuild.usage_gate import UsageGate
from server.engine_rebuild.workload import WorkloadKind
from server.routes import agent_probe, stream_send_target
from server.services.cache_telemetry_summary import summarize_cache_records

REPO = Path(__file__).resolve().parents[1]
ARGON = "gemini-4-argon"
NEON = "gemini-4-neon"


@pytest.fixture(autouse=True)
def _clean_state():
    ct.reset_cache_telemetry()
    with vu._DIGEST_LOCK:
        vu._SERVED.clear()
    yield
    ct.reset_cache_telemetry()
    with vu._DIGEST_LOCK:
        vu._SERVED.clear()


def _loop_config(*, provider="vertex", model=ARGON, session_id="s-1",
                 agent_id="agent-v", mode="code"):
    prov_enum = Provider.VERTEX if provider == "vertex" else Provider.ANTHROPIC
    return AgentLoopConfig(
        compilation_config=PromptCompilationConfig(
            agent_name="test-agent",
            agent_id=agent_id,
            provider=provider,
            model=model,
            project_root=".",
            relay_dir="relay",
            enabled_tools=(),
            session_context={"is_interactive": True},
            interaction_mode=mode,
        ),
        model_config=ModelConfig(
            model_id=model,
            provider=prov_enum,
            max_output_tokens=4096,
            supports_thinking=True,
            supports_vision=True,
            supports_effort=True,
            context_window=200_000,
        ),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "hi"},),
        enabled_tools=(),
        token_budget=TokenBudget(target_tokens=1_000_000, current_output=0),
        session_id=session_id,
        max_turns=1,
    )


async def _run_vertex_chunks(config, chunks, *, asked=None, cut=False):
    """Run one real agent_loop turn whose stream feeds Vertex usageMetadata chunks."""
    gate = UsageGate()

    async def _fake_stream_turn(ctx, _stream_fn):
        if asked is not None:
            vu.note_lane(ctx, asked)
        for chunk in chunks:
            async for ev in vu.extract_usage(chunk, gate, ctx):
                yield ev
        if not cut:
            yield TurnComplete(result=TurnResult(
                response_text="ok", thinking_text="", tool_calls=(),
                input_tokens=10, output_tokens=5, stop_reason="end_turn",
                workload_kind=WorkloadKind.INTERACTIVE,
            ))

    seen = []
    with patch.object(al, "stream_turn", _fake_stream_turn):
        async for ev in al.run_agent_loop(config, stream_fn=MagicMock()):
            seen.append(ev)
    return seen


def _usage_chunk(traffic=None, *, prompt=100, cached=20):
    meta = {}
    if traffic is not None:
        meta["trafficType"] = traffic
    if prompt is not None:
        meta["promptTokenCount"] = prompt
    if cached is not None:
        meta["cachedContentTokenCount"] = cached
    return {"usageMetadata": meta}


def _render_cost_surface(summary_payload: dict) -> dict:
    """Drive js/components/settings/settings-cost-surface.js in Node with a strict DOM mock."""
    mod_url = (REPO / "js" / "components" / "settings" / "settings-cost-surface.js").resolve().as_uri()
    script = (
        "const modUrl = process.argv[1];\n"
        "const payload = JSON.parse(process.argv[2]);\n"
        "let innerHtmlWrites = 0;\n"
        "function makeNode(tag) {\n"
        "  const node = {\n"
        "    tagName: String(tag).toUpperCase(),\n"
        "    className: '',\n"
        "    attrs: {},\n"
        "    style: {},\n"
        "    children: [],\n"
        "    _text: '',\n"
        "    get textContent() {\n"
        "      if (this.children.length) return this.children.map(c => c.textContent).join(' ');\n"
        "      return this._text;\n"
        "    },\n"
        "    set textContent(v) { this.children = []; this._text = v == null ? '' : String(v); },\n"
        "    set innerHTML(_v) { innerHtmlWrites += 1; throw new Error('innerHTML forbidden'); },\n"
        "    setAttribute(k, v) { this.attrs[k] = String(v); },\n"
        "    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },\n"
        "    appendChild(c) { this.children.push(c); return c; },\n"
        "    removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },\n"
        "    addEventListener() {},\n"
        "  };\n"
        "  return node;\n"
        "}\n"
        "global.document = { createElement: makeNode };\n"
        "global.window = {\n"
        "  fetch: async () => ({ ok: true, status: 200, json: async () => ({ ok: true, ...payload }) })\n"
        "};\n"
        "const mod = await import(modUrl);\n"
        "const host = makeNode('div');\n"
        "await mod.render(host);\n"
        "const laneNodes = [];\n"
        "const priceNodes = [];\n"
        "(function walk(n) {\n"
        "  if (n.getAttribute('data-cost-lane') === '1' || n.getAttribute('data-cost-lane-model')) laneNodes.push(n.textContent);\n"
        "  if (n.getAttribute('data-cost-lane-price') === '1') priceNodes.push(n.textContent);\n"
        "  (n.children || []).forEach(walk);\n"
        "})(host);\n"
        "console.log(JSON.stringify({\n"
        "  text: host.textContent,\n"
        "  laneNodes,\n"
        "  priceNodes,\n"
        "  innerHtmlWrites,\n"
        "}));\n"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, mod_url, json.dumps(summary_payload)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout.strip())


def _render_project_words(probe_result: dict, again: str = "Add") -> dict:
    """Call words() in js/components/settings/roster-vertex-project.js via Node."""
    mod_url = (REPO / "js" / "components" / "settings" / "roster-vertex-project.js").resolve().as_uri()
    script = (
        "const mod = await import(process.argv[1]);\n"
        "const res = JSON.parse(process.argv[2]);\n"
        "const again = process.argv[3];\n"
        "const out = mod.words(res, '', again);\n"
        "console.log(JSON.stringify(out));\n"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, mod_url, json.dumps(probe_result), again],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout.strip())


def _write_settings(tmp_path: Path, monkeypatch, values: dict | None = None, raw: str | None = None):
    store = tmp_path / "settings.personal.json"
    monkeypatch.setattr(vp, "store_file", lambda: store)
    if raw is not None:
        store.write_text(raw, encoding="utf-8")
    elif values is not None:
        store.write_text(
            json.dumps({"values": {k: {"value": v} for k, v in values.items()}}),
            encoding="utf-8",
        )
    return store


def _probe_no_project(monkeypatch, model_id: str) -> dict:
    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, _url, **_k):
            return types.SimpleNamespace(status_code=403)

        async def post(self, _url, **_k):
            return types.SimpleNamespace(status_code=403)

    monkeypatch.setattr(agent_probe.httpx, "AsyncClient", lambda *a, **k: _FakeClient())
    return asyncio.run(agent_probe.probe_endpoints("k-fake", model_id, project=""))


# ---------------------------------------------------------------------------
# A1 + A2 + A3 -- Done-test, Inputs table, Edge cases
# ---------------------------------------------------------------------------

def test_the_cost_screen_names_the_lane():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-prio")
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk("ON_DEMAND_PRIORITY")], asked=True))

    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == "priority"

    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {"priority": 1}
    assert summary["by_provider"]["vertex"]["by_model"][ARGON]["lanes"] == {"priority": 1}

    ui = _render_cost_surface(summary)
    assert ui["innerHtmlWrites"] == 0
    assert "Served on Google's priority lane: 1 call." in ui["text"]
    assert "Priority calls cost more per token than standard; the exact price is not checked yet." in ui["text"]

    # Plan A3 exact sentence: 12 priority, 1 standard, 2 downgraded -> standard: 3 (2 asked for priority...)
    ct.reset_cache_telemetry()
    for _ in range(12):
        ct.record_cache_usage(
            provider="vertex", model=ARGON, session_id="s-mix", agent_id="a", mode="code",
            markers_emitted=0, cache_written_tokens=0, cache_read_tokens=10,
            uncached_input_tokens=10, source_fields=("cachedContentTokenCount",), lane="priority",
        )
    ct.record_cache_usage(
        provider="vertex", model=ARGON, session_id="s-mix", agent_id="a", mode="code",
        markers_emitted=0, cache_written_tokens=0, cache_read_tokens=10,
        uncached_input_tokens=10, source_fields=("cachedContentTokenCount",), lane="standard",
    )
    for _ in range(2):
        ct.record_cache_usage(
            provider="vertex", model=ARGON, session_id="s-mix", agent_id="a", mode="code",
            markers_emitted=0, cache_written_tokens=0, cache_read_tokens=10,
            uncached_input_tokens=10, source_fields=("cachedContentTokenCount",),
            lane="standard (downgraded)",
        )
    ui_mix = _render_cost_surface(summarize_cache_records())
    assert (
        "Served on Google's priority lane: 12 calls; standard: 3 "
        "(2 asked for priority and were moved to standard)."
    ) in ui_mix["text"]
    assert "Priority calls cost more per token than standard; the exact price is not checked yet." in ui_mix["text"]


def test_a_call_with_no_lane_record_shows_no_lane():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-empty-lane")
    # Stream yields CacheTokensUsed directly with no note_lane / trafficType recorded.
    async def _fake_stream_turn(_ctx, _sf):
        yield CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=5, uncached_input_tokens=5,
            source_fields=("cachedContentTokenCount",),
        )
        yield TurnComplete(result=TurnResult(
            response_text="ok", thinking_text="", tool_calls=(),
            input_tokens=5, output_tokens=5, stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    with patch.object(al, "stream_turn", _fake_stream_turn):
        async def _go():
            return [e async for e in al.run_agent_loop(cfg, stream_fn=MagicMock())]
        asyncio.run(_go())

    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == ""
    summary = summarize_cache_records()
    assert "lanes" not in summary["by_provider"]["vertex"]
    ui = _render_cost_surface(summary)
    assert ui["laneNodes"] == []
    assert "Served on" not in ui["text"]


def test_an_odd_traffic_value_reads_unknown_on_screen():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-odd")
    # Non-string trafficType (int 123): _note_traffic ignores it, take_served yields "unknown".
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk(123)], asked=True))
    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == "unknown"
    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {"unknown": 1}
    ui = _render_cost_surface(summary)
    assert "unknown" in ui["text"]


def test_lane_counts_add_up_over_many_calls():
    for i in range(60):
        lane = ("priority", "standard", "standard (downgraded)")[i % 3]
        ct.record_cache_usage(
            provider="vertex", model=ARGON, session_id="s-many", agent_id="a", mode="code",
            markers_emitted=0, cache_written_tokens=0, cache_read_tokens=10,
            uncached_input_tokens=10, source_fields=("cachedContentTokenCount",), lane=lane,
        )
    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {
        "priority": 20,
        "standard": 20,
        "standard (downgraded)": 20,
    }
    assert summary["by_provider"]["vertex"]["by_model"][ARGON]["lanes"] == {
        "priority": 20,
        "standard": 20,
        "standard (downgraded)": 20,
    }
    # Store remains bounded at MAX_RETAINED_RECORDS.
    for _ in range(ct.MAX_RETAINED_RECORDS + 25):
        ct.record_cache_usage(
            provider="vertex", model=ARGON, session_id="s-many", agent_id="a", mode="code",
            markers_emitted=0, cache_written_tokens=0, cache_read_tokens=1,
            uncached_input_tokens=1, source_fields=("x",), lane="priority",
        )
    assert len(ct.recent_cache_records()) == ct.MAX_RETAINED_RECORDS


def test_a_new_lane_value_is_shown_as_given():
    long_val = "FUTURE_GOOGLE_LANE_" + ("Z" * 100)
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-future")
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk(long_val)], asked=False))

    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == long_val[:64]
    assert len(recs[0].lane) == 64

    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {long_val[:64]: 1}
    ui = _render_cost_surface(summary)
    assert long_val[:64] in ui["text"]


def test_a_lane_is_counted_once():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-once")
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk("ON_DEMAND_PRIORITY")], asked=True))
    assert vu.take_served("s-once") is None  # already consumed by agent_loop

    # Second call with no note_lane / no trafficType must NOT replay call 1's priority lane.
    async def _second(_ctx, _sf):
        yield CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=5, uncached_input_tokens=5,
            source_fields=("cachedContentTokenCount",),
        )
        yield TurnComplete(result=TurnResult(
            response_text="ok", thinking_text="", tool_calls=(),
            input_tokens=5, output_tokens=5, stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    with patch.object(al, "stream_turn", _second):
        async def _go():
            return [e async for e in al.run_agent_loop(cfg, stream_fn=MagicMock())]
        asyncio.run(_go())

    recs = ct.recent_cache_records()
    assert [r.lane for r in recs] == ["priority", ""]
    assert summarize_cache_records()["by_provider"]["vertex"]["lanes"] == {"priority": 1}


def test_two_sessions_keep_their_own_lanes():
    c1 = _loop_config(provider="vertex", model=ARGON, session_id="s-one")
    c2 = _loop_config(provider="vertex", model=ARGON, session_id="s-two")

    # Interleave note_lane before each loop consumes its own session's lane.
    vu.note_lane(types.SimpleNamespace(session_id="s-one"), True)
    vu.note_lane(types.SimpleNamespace(session_id="s-two"), False)
    asyncio.run(_run_vertex_chunks(c1, [_usage_chunk("ON_DEMAND_PRIORITY")]))
    asyncio.run(_run_vertex_chunks(c2, [_usage_chunk("ON_DEMAND")]))

    recs = ct.recent_cache_records()
    by_win = {r.window_key: r.lane for r in recs}
    assert by_win == {"s-one": "priority", "s-two": "standard"}


def test_a_cut_stream_still_counts_its_lane():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-cut")
    # Chunk 1 saw priority; chunk 2 downgraded to standard and carried usage; then stream cut.
    chunks = [
        {"usageMetadata": {"trafficType": "ON_DEMAND_PRIORITY"}},
        _usage_chunk("ON_DEMAND", prompt=80, cached=0),
    ]
    asyncio.run(_run_vertex_chunks(cfg, chunks, asked=True, cut=True))
    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == "standard (downgraded)"


def test_old_records_still_load():
    # Dataclass constructed without lane kwarg defaults to "".
    rec = ct.CacheTelemetryRecord(
        provider="vertex", model=ARGON, cache_written_tokens=0,
        cache_read_tokens=10, uncached_input_tokens=10, source_fields=("x",),
        agent_id="a", mode="code", window_key="w",
        followed_agent_switch=False, followed_mode_switch=False,
        floor_suspect=False, markers_emitted=0,
    )
    assert rec.lane == ""

    # Legacy record object lacking the lane attribute altogether.
    legacy = types.SimpleNamespace(
        provider="vertex", model=ARGON, cache_written_tokens=0,
        cache_read_tokens=10, uncached_input_tokens=10, source_fields=("x",),
        agent_id="a", mode="code", window_key="w",
        followed_agent_switch=False, followed_mode_switch=False,
        floor_suspect=False, markers_emitted=0,
    )
    summary = summarize_cache_records([rec, legacy])
    assert summary["record_count"] == 2
    assert "lanes" not in summary["by_provider"]["vertex"]


def test_a_torn_lane_field_reads_unknown():
    torn = types.SimpleNamespace(
        provider="vertex", model=ARGON, cache_written_tokens=0,
        cache_read_tokens=10, uncached_input_tokens=10, source_fields=("x",),
        agent_id="a", mode="code", window_key="w",
        followed_agent_switch=False, followed_mode_switch=False,
        floor_suspect=False, markers_emitted=0, lane={"bad": 123},
    )
    summary = summarize_cache_records([torn])
    assert summary["by_provider"]["vertex"]["lanes"] == {"unknown": 1}


def test_no_records_no_lane_line():
    summary = summarize_cache_records([])
    assert summary["record_count"] == 0
    assert summary["by_provider"] == {}
    ui = _render_cost_surface(summary)
    assert ui["laneNodes"] == []
    assert ui["priceNodes"] == []
    assert "Served on" not in ui["text"]


def test_a_claude_call_has_no_lane():
    # Even if a Vertex served entry existed for the same session id, a Claude call ignores it.
    vu.note_lane(types.SimpleNamespace(session_id="s-claude"), True)
    cfg = _loop_config(provider="anthropic", model="claude-opus-5", session_id="s-claude")

    async def _fake_claude(_ctx, _sf):
        yield CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=100, uncached_input_tokens=20,
            source_fields=("cache_read_input_tokens",), markers_emitted=2,
        )
        yield TurnComplete(result=TurnResult(
            response_text="ok", thinking_text="", tool_calls=(),
            input_tokens=120, output_tokens=10, stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    with patch.object(al, "stream_turn", _fake_claude):
        async def _go():
            return [e async for e in al.run_agent_loop(cfg, stream_fn=MagicMock())]
        asyncio.run(_go())

    recs = ct.recent_cache_records()
    assert len(recs) == 1
    assert recs[0].lane == ""
    # Stale Vertex entry was not touched by the non-Vertex call.
    assert vu.take_served("s-claude") is not None
    summary = summarize_cache_records()
    assert "lanes" not in summary["by_provider"]["anthropic"]
    ui = _render_cost_surface(summary)
    assert "Served on" not in ui["text"]


def test_a_downgrade_is_named():
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-down")
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk("ON_DEMAND")], asked=True))
    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {"standard (downgraded)": 1}
    ui = _render_cost_surface(summary)
    assert "moved to standard" in ui["text"]
    assert ui["priceNodes"] == []


def test_the_setting_off_shows_no_downgrade_words(tmp_path, monkeypatch):
    _write_settings(tmp_path, monkeypatch, {vp.PRIORITY_SETTING: False})
    cfg = _loop_config(provider="vertex", model=ARGON, session_id="s-off")
    ctx_stub = types.SimpleNamespace(session_id="s-off", model_config=cfg.model_config)
    headers = vp.request_headers(ctx_stub)
    assert headers == {}
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk("ON_DEMAND")]))
    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {"standard": 1}
    ui = _render_cost_surface(summary)
    assert "standard" in ui["text"].lower()
    assert "moved" not in ui["text"].lower()
    assert "priority" not in ui["text"].lower()


def test_neon_never_shows_priority(tmp_path, monkeypatch):
    _write_settings(tmp_path, monkeypatch, {vp.PRIORITY_SETTING: True})
    cfg = _loop_config(provider="vertex", model=NEON, session_id="s-neon")
    ctx_stub = types.SimpleNamespace(session_id="s-neon", model_config=cfg.model_config)
    assert vp.request_headers(ctx_stub) == {}
    asyncio.run(_run_vertex_chunks(cfg, [_usage_chunk("ON_DEMAND")]))
    summary = summarize_cache_records()
    assert summary["by_provider"]["vertex"]["lanes"] == {"standard": 1}
    ui = _render_cost_surface(summary)
    assert "priority" not in ui["text"].lower()


# ---------------------------------------------------------------------------
# A4 -- Region words follow vertex.location
# ---------------------------------------------------------------------------

def _legacy_google_model_config(model_id: str) -> ModelConfig:
    base = get_model_config(model_id)
    return ModelConfig(
        model_id=base.model_id,
        provider=Provider.GOOGLE,
        max_output_tokens=base.max_output_tokens,
        supports_thinking=base.supports_thinking,
        supports_vision=base.supports_vision,
        supports_effort=base.supports_effort,
        context_window=base.context_window,
        vertex_location=base.vertex_location,
    )


def test_the_project_line_follows_the_setting(tmp_path, monkeypatch):
    _write_settings(tmp_path, monkeypatch, {vp.LOCATION_SETTING: "us"})

    # Site 1: stream_send_target.settle_vertex_project
    _proj, err = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(ARGON),
    )
    assert err is not None and err["error"] == "vertex_agent_needed"
    assert "Google's us region" in err["message"]

    # Site 2: agent_probe -> roster-vertex-project.js words()
    probe = _probe_no_project(monkeypatch, ARGON)
    assert probe["vertex_project_needed"] is True
    w = _render_project_words(probe, "Add")
    assert w["kind"] == "needs"
    assert "runs only in Google's us region" in w["text"]

    # Re-read per render: changing setting back to "model" returns to "global".
    _write_settings(tmp_path, monkeypatch, {vp.LOCATION_SETTING: "model"})
    _proj2, err2 = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(ARGON),
    )
    assert "Google's global region" in err2["message"]
    w2 = _render_project_words(_probe_no_project(monkeypatch, ARGON), "Add")
    assert "runs only in Google's global region" in w2["text"]


def test_the_project_line_names_the_rows_region(tmp_path, monkeypatch):
    _write_settings(tmp_path, monkeypatch)  # no file -> unset
    _proj, err = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(ARGON),
    )
    assert "Google's global region" in err["message"]
    w = _render_project_words(_probe_no_project(monkeypatch, ARGON), "Add")
    assert "runs only in Google's global region" in w["text"]


def test_an_unreadable_region_names_the_rows_region(tmp_path, monkeypatch):
    _write_settings(tmp_path, monkeypatch, raw="{not valid json")
    _proj, err = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(ARGON),
    )
    assert "Google's global region" in err["message"]
    w = _render_project_words(_probe_no_project(monkeypatch, ARGON), "Add")
    assert "runs only in Google's global region" in w["text"]


def test_an_unmeasured_region_names_the_rows_region(tmp_path, monkeypatch):
    # Setting "us" on Neon (whose row lists no extra regions) or invalid "mars" on Argon -> global.
    _write_settings(tmp_path, monkeypatch, {vp.LOCATION_SETTING: "us"})
    _proj, err = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(NEON),
    )
    assert "Google's global region" in err["message"]
    w_neon = _render_project_words(_probe_no_project(monkeypatch, NEON), "Add")
    assert "runs only in Google's global region" in w_neon["text"]

    _write_settings(tmp_path, monkeypatch, {vp.LOCATION_SETTING: "mars"})
    _proj2, err2 = stream_send_target.settle_vertex_project(
        {}, {}, "https://aiplatform.googleapis.com/v1", _legacy_google_model_config(ARGON),
    )
    assert "Google's global region" in err2["message"]
    w_argon = _render_project_words(_probe_no_project(monkeypatch, ARGON), "Add")
    assert "runs only in Google's global region" in w_argon["text"]
