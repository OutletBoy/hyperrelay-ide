"""vertexpriority -- a project with little Vertex spend still gets served.

Google's Priority lane (docs.cloud.google.com/vertex-ai/generative-ai/docs/
priority-paygo, read 2026-11-18) serves a call from its own organization
baseline, with no usage tier, when the Standard lane throttles a low-tier
project first. P1: the manifest row says which models Google lists for it;
P2: the Vertex bridge sends the two headers when the row lists the model and
the setting is on; P3: the response's ``trafficType`` says which lane served
it; P4: the setting; P5: the price row; P7: the us / eu multi-regions and the
region setting, read per call by the IDE and the loop's headless seats alike.

Plan: docs/PLANS/rebuild-engine/2026-11-18-vertexpriority-a-low-tier-project-still-gets-served.md
Every key and project here is FAKE; no call leaves the process.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.engine_rebuild import vertex_priority, vertex_url, vertex_usage
from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.floor import floor_layer
from server.engine_rebuild.capabilities.manifest import load_manifest
from server.engine_rebuild.capabilities.profile import AXIS_CLASSES, AxisClass
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.stream_events import TextDelta, TurnError
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.usage_gate import UsageGate

REPO = Path(__file__).resolve().parents[1]
_RELAY = REPO / "tools" / "cc-relay"
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

from lib import api_cost as costlib  # noqa: E402
from lib import config as configlib  # noqa: E402
from lib import settings_store as storelib  # noqa: E402
from lib import state_home as statelib  # noqa: E402

ARGON, CARBON, HYDROGEN, NEON = ("gemini-4-argon", "gemini-4-carbon",
                                 "gemini-4-hydrogen", "gemini-4-neon")
LISTED = (ARGON, CARBON, HYDROGEN)
NEVERSEEN = "gemini-9-neverseen"
PROJECT = "my-proj-1"
PRIORITY = {"X-Vertex-AI-LLM-Shared-Request-Type": "priority",
            "X-Vertex-AI-LLM-Request-Type": "shared"}
US_URL = ("https://aiplatform.us.rep.googleapis.com/v1/projects/my-proj-1/"
          "locations/us/publishers/google/models/{m}")
EU_URL = ("https://aiplatform.eu.rep.googleapis.com/v1/projects/my-proj-1/"
          "locations/eu/publishers/google/models/{m}")
GLOBAL_URL = ("https://aiplatform.googleapis.com/v1/projects/my-proj-1/"
              "locations/global/publishers/google/models/{m}")


# ---------------------------------------------------------------------------
# fences: never the person's real settings file
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    """Every test reads a settings file of its own (absent until written)."""
    path = tmp_path / "settings.personal.json"
    monkeypatch.setattr(vertex_priority, "store_file", lambda: path)
    return path


def _save(path, **values):
    """Write the loop's settings file the way settings_write keeps it."""
    path.write_text(json.dumps({"version": 1, "values": {
        name.replace("__", "."): {"value": value, "by": "person"}
        for name, value in values.items()}}), encoding="utf-8")


def _ctx(model=ARGON, provider=Provider.VERTEX, session="s-1", project=PROJECT):
    cfg = dataclasses.replace(get_model_config(model), provider=provider)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=(), enabled_tools=(), model_config=cfg,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None, api_key="fake-key", session_id=session,
        vertex_project=project)


class _Resp:
    def __init__(self, status, lines=(), body=b""):
        self.status_code, self._lines, self._body = status, list(lines), body
        self.headers = {}

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _StreamCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *_a):
        return False


class _Client:
    """The fake transport: records every call's url and headers."""

    def __init__(self, seen, lines):
        self._seen, self._lines = seen, lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    def stream(self, method, url, headers=None, **_kwargs):
        self._seen.append({"url": url, "headers": dict(headers or {})})
        return _StreamCtx(_Resp(200, self._lines))


def _chunk(traffic=None, final=False, text="hello"):
    usage = {} if traffic is None else {"trafficType": traffic}
    cand = {"content": {"parts": [{"text": text}]}}
    if final:
        usage.update(promptTokenCount=10, candidatesTokenCount=2)
        cand["finishReason"] = "STOP"
    return "data: " + json.dumps({"candidates": [cand], "usageMetadata": usage})


def _send(monkeypatch, ctx, lines=None):
    from server.engine_rebuild import vertex_stream
    seen: list = []
    lines = lines if lines is not None else [_chunk("ON_DEMAND_PRIORITY", final=True)]
    monkeypatch.setattr(vertex_stream.httpx, "AsyncClient",
                        lambda *a, **k: _Client(seen, lines))

    async def drain():
        return [e async for e in vertex_stream.stream_vertex(ctx)]
    events = asyncio.run(drain())
    return seen, events


def _wire_headers(seen):
    return {k: v for k, v in seen[0]["headers"].items()
            if k.lower().startswith("x-vertex-ai")}


# ===========================================================================
# P1 -- the row says it
# ===========================================================================

def test_the_axes_are_registered_widenable_with_safe_floors():
    assert AXIS_CLASSES["vertex_priority"] is AxisClass.WIDENABLE
    assert AXIS_CLASSES["vertex_regions"] is AxisClass.WIDENABLE
    assert floor_layer()["vertex_priority"] is False
    assert floor_layer()["vertex_regions"] == ()


def test_the_rows_google_lists_carry_priority_and_neon_does_not():
    entries = load_manifest().entries
    for model in LISTED:
        axes = entries[model]["axes"]
        assert axes["vertex_priority"] is True, model
        assert axes["vertex_regions"] == ["us", "eu"], model
        assert "priority-paygo" in entries[model]["note"], model
    assert "vertex_priority" not in entries[NEON]["axes"]
    assert "vertex_regions" not in entries[NEON]["axes"]


def test_every_row_value_is_a_bool_and_a_measured_region():
    for key, entry in load_manifest().entries.items():
        axes = entry.get("axes", {})
        if "vertex_priority" in axes:
            assert type(axes["vertex_priority"]) is bool, key
        for where in axes.get("vertex_regions", []):
            assert where in vertex_url.MEASURED_LOCATIONS, (key, where)


@pytest.mark.parametrize("model", [m for m in LISTED] + ["publishers/google/models/" + ARGON])
def test_a_listed_model_reads_priority_from_its_own_row(model):
    assert vertex_priority.priority_listed(model) is True


def test_an_unknown_model_gets_no_priority_header(monkeypatch):
    assert vertex_priority.priority_listed(NEVERSEEN) is False
    assert vertex_priority.priority_listed("") is False
    assert vertex_priority.priority_listed(None) is False
    seen, _e = _send(monkeypatch, _ctx(NEVERSEEN))
    assert _wire_headers(seen) == {}


def test_a_model_assumed_from_a_listed_row_is_not_listed():
    """A new Argon snapshot Google has not listed: never a priority header
    by assumption (only the model's OWN row counts)."""
    profile = resolve("gemini-4.5-argon", {"provider": "vertex", "model": "gemini-4.5-argon"})
    if profile.vertex_priority is True:
        assert profile.provenance["vertex_priority"].value != "manifest"
    assert vertex_priority.priority_listed("gemini-4.5-argon") is False


def test_a_non_bool_priority_axis_is_refused(monkeypatch):
    """A row that says "yes" or 1 is not True: no header (strict bool)."""
    for bad in ("yes", 1, "true", ["us"]):
        fake = SimpleNamespace(vertex_priority=bad, provenance={
            "vertex_priority": vertex_priority.Layer.MANIFEST})
        monkeypatch.setattr(vertex_priority, "_profile", lambda _m, f=fake: f)
        assert vertex_priority.priority_listed(ARGON) is False, bad


def test_a_saved_agent_override_never_lists_a_model(monkeypatch):
    """The record-less view: an agent record cannot buy the Priority lane."""
    calls = []
    real = vertex_priority.resolve

    def spy(model_id, record, **kw):
        calls.append(record)
        return real(model_id, record, **kw)
    monkeypatch.setattr(vertex_priority, "resolve", spy)
    assert vertex_priority.priority_listed(NEVERSEEN) is False
    assert calls and all(set(r) == {"provider", "model"} for r in calls)


# ===========================================================================
# P2 -- the headers
# ===========================================================================

@pytest.mark.parametrize("model", LISTED)
def test_a_priority_row_sends_both_headers(monkeypatch, model):
    seen, events = _send(monkeypatch, _ctx(model))
    assert _wire_headers(seen) == PRIORITY
    assert any(isinstance(e, TextDelta) for e in events)


def test_a_row_without_the_axis_sends_no_priority_header(monkeypatch):
    seen, _e = _send(monkeypatch, _ctx(NEON))
    assert _wire_headers(seen) == {}
    # today's request, byte for byte: the same three headers as before
    assert set(seen[0]["headers"]) == {"x-goog-api-key", "content-type", "accept"}


def test_the_setting_off_sends_todays_request(monkeypatch, _store):
    _save(_store, vertex__priority_paygo=False)
    seen, _e = _send(monkeypatch, _ctx(ARGON))
    assert set(seen[0]["headers"]) == {"x-goog-api-key", "content-type", "accept"}


def test_ai_studio_never_gets_the_header():
    """A Vertex header: the AI Studio route never asks, and its bridge never
    names the module."""
    assert vertex_priority.request_headers(_ctx(ARGON, provider=Provider.GOOGLE)) == {}
    source = (REPO / "server/engine_rebuild/google_stream.py").read_text(encoding="utf-8")
    assert "vertex_priority" not in source and "X-Vertex-AI" not in source


def test_only_the_vertex_bridge_sends_the_headers():
    users = sorted(p.relative_to(REPO).as_posix()
                   for p in (REPO / "server").rglob("*.py")
                   if "request_headers(" in p.read_text(encoding="utf-8", errors="replace")
                   and p.name != "vertex_priority.py")
    assert users == [
        "server/engine_rebuild/confinement/a3_client.py",
        "server/engine_rebuild/providers/gemini_grounding.py",
        "server/engine_rebuild/vertex_stream.py",
    ]


def test_a_broken_resolve_sends_no_header(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("manifest gone")
    monkeypatch.setattr(vertex_priority, "resolve", boom)
    assert vertex_priority.request_headers(_ctx(ARGON)) == {}


# ===========================================================================
# P4 -- the setting
# ===========================================================================

def test_the_setting_default_is_on():
    rows = {r["name"]: r for r in storelib.load_registry()}
    row = rows[vertex_priority.PRIORITY_SETTING]
    assert row["default"] is True and row["type"] == "bool" and row["control"] == "switch"
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is True


def test_the_code_defaults_match_the_registry():
    rows = {r["name"]: r for r in storelib.load_registry()}
    for name, value in vertex_priority.DEFAULTS.items():
        assert rows[name]["default"] == value, name
        assert "server/engine_rebuild/vertex_priority.py" in rows[name]["read_by"], name
    assert rows[vertex_priority.LOCATION_SETTING]["allowed"]["choices"] == \
        list(vertex_priority.LOCATION_CHOICES)


@pytest.mark.parametrize("torn", ["{not json", '{"values": []}', '[]',
                                  '{"values": {"vertex.priority_paygo": "off"}}',
                                  '{"values": {"vertex.priority_paygo": {"value": "maybe"}}}'])
def test_an_unreadable_setting_uses_the_default(_store, torn):
    _store.write_text(torn, encoding="utf-8")
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is True


def test_an_unreadable_registry_uses_the_code_default(monkeypatch, tmp_path):
    bad = tmp_path / "registry.json"
    bad.write_text("{torn", encoding="utf-8")
    monkeypatch.setattr(vertex_priority, "REGISTRY_PATH", bad)
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is True
    assert vertex_priority.setting(vertex_priority.LOCATION_SETTING) == "model"


def test_an_expired_saved_value_uses_the_default(_store):
    _store.write_text(json.dumps({"values": {"vertex.priority_paygo": {
        "value": False, "until": "2020-01-01T00:00:00+00:00"}}}), encoding="utf-8")
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is True
    _store.write_text(json.dumps({"values": {"vertex.priority_paygo": {
        "value": False, "until": "2999-01-01T00:00:00+00:00"}}}), encoding="utf-8")
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is False
    _store.write_text(json.dumps({"values": {"vertex.priority_paygo": {
        "value": False, "until": "next tuesday"}}}), encoding="utf-8")
    assert vertex_priority.setting(vertex_priority.PRIORITY_SETTING) is True


def test_the_setting_is_read_per_call(monkeypatch, _store):
    seen1, _e = _send(monkeypatch, _ctx(ARGON))
    _save(_store, vertex__priority_paygo=False)     # a second window turns it off
    seen2, _e = _send(monkeypatch, _ctx(ARGON))
    _save(_store, vertex__priority_paygo=True)      # and the last write wins
    seen3, _e = _send(monkeypatch, _ctx(ARGON))
    assert [_wire_headers(s) for s in (seen1, seen2, seen3)] == [PRIORITY, {}, PRIORITY]


def test_the_dashboard_names_the_higher_price(tmp_path):
    page = storelib.page_section(SimpleNamespace(runtime_dir=tmp_path, settings={}))
    row = next(r for r in page["rows"] if r["name"] == vertex_priority.PRIORITY_SETTING)
    assert row["words"] == "on" and row["control"] == "switch"
    assert "costs more per token than Standard" in row["meaning"]
    assert "Provisioned Throughput" in row["meaning"]
    assert vertex_priority.priority_words(True) == \
        "Priority lane: on (costs more per token than Standard)"
    assert vertex_priority.priority_words(False) == "Priority lane: off (Standard lane only)"


def test_the_store_path_is_the_loops_own(monkeypatch, tmp_path):
    """Parity with the loop's own rules (lib/config.py, lib/state_home.py,
    lib/settings_store.py): the IDE reads the same file the relay writes."""
    monkeypatch.undo()
    assert vertex_priority.STATE_HOME_ENV == statelib.STATE_HOME_ENV
    assert vertex_priority.STORE_NAME == storelib.STORE_NAME
    assert vertex_priority.REGISTRY_PATH.resolve() == storelib.REGISTRY_PATH.resolve()
    monkeypatch.setenv(statelib.STATE_HOME_ENV, str(tmp_path))
    expected = configlib.default_runtime_dir(REPO) / storelib.STORE_NAME
    assert vertex_priority.store_file() == expected


# ===========================================================================
# P3 -- which lane served it
# ===========================================================================

def _turn(chunks, asked=True, session="s-p3"):
    ctx = SimpleNamespace(session_id=session)
    vertex_usage.note_lane(ctx, asked)
    gate = UsageGate()

    async def run():
        for parsed in chunks:
            async for _e in vertex_usage.extract_usage(parsed, gate, ctx):
                pass
    asyncio.run(run())
    return vertex_usage.take_served(session)


def _usage(traffic):
    return {"usageMetadata": {"trafficType": traffic}} if traffic else {"usageMetadata": {}}


def test_a_priority_call_reads_priority():
    assert _turn([_usage("ON_DEMAND_PRIORITY")])["served"] == "priority"


def test_a_downgrade_reads_standard_downgraded():
    served = _turn([_usage("ON_DEMAND")], asked=True)
    assert served["served"] == "standard (downgraded)"
    assert served["traffic"] == "ON_DEMAND"
    assert _turn([_usage("ON_DEMAND")], asked=False)["served"] == "standard"


def test_a_stream_without_traffic_type_reads_unknown():
    assert _turn([_usage(None), {}])["served"] == "unknown"


def test_an_unknown_traffic_type_is_shown_as_given():
    assert _turn([_usage("PROVISIONED_THROUGHPUT")])["served"] == "PROVISIONED_THROUGHPUT"
    weird = _turn([_usage("X" * 500 + "\n\x00")])["served"]
    assert len(weird) <= 64 and "\n" not in weird and "\x00" not in weird


def test_traffic_type_is_emitted_once_per_turn(caplog):
    caplog.set_level(logging.INFO, logger=vertex_usage.__name__)
    _turn([_usage("ON_DEMAND_PRIORITY")] * 7)
    lines = [r for r in caplog.records if "served on" in r.getMessage()]
    assert len(lines) == 1 and "priority" in lines[0].getMessage()


def test_a_cut_stream_keeps_the_last_traffic_type():
    assert _turn([_usage("ON_DEMAND_PRIORITY"), _usage("ON_DEMAND")])["served"] == \
        "standard (downgraded)"


def test_a_served_record_is_taken_once():
    _turn([_usage("ON_DEMAND_PRIORITY")], session="s-once")
    vertex_usage.note_lane(SimpleNamespace(session_id="s-once"), True)
    assert vertex_usage.take_served("s-once")["served"] == "unknown"
    assert vertex_usage.take_served("s-once") is None


def test_the_bridge_records_the_lane_per_call(monkeypatch):
    lines = [_chunk("ON_DEMAND"), _chunk("ON_DEMAND", final=True)]
    _send(monkeypatch, _ctx(ARGON, session="s-bridge"), lines)
    assert vertex_usage.take_served("s-bridge")["served"] == "standard (downgraded)"
    _send(monkeypatch, _ctx(NEON, session="s-bridge"), lines)
    assert vertex_usage.take_served("s-bridge")["served"] == "standard"


def test_the_served_store_is_bounded():
    for i in range(vertex_usage.DIGEST_KEEP + 10):
        vertex_usage.note_lane(SimpleNamespace(session_id=f"b-{i}"), False)
    assert len(vertex_usage._SERVED) <= vertex_usage.DIGEST_KEEP


# ===========================================================================
# P5 -- the price
# ===========================================================================

def test_an_unchecked_priority_price_is_named_not_guessed():
    for model in LISTED:
        row = costlib.PRIORITY_RATES[model]
        assert row["src"] == "unchecked" and row["mult"] is None
        assert "priority-paygo" in row["cite"]
        rate = costlib.priority_rate_for(model)
        standard = costlib.rate_for(model)
        assert {k: rate[k] for k in standard} == standard   # never a guessed number
        assert rate["note"] == costlib.PRIORITY_UNCHECKED_NOTE == "priority price unchecked"
    counts = {"input": 1_000_000, "cache_write": 0, "cache_read": 0, "output": 0}
    usd, note = costlib.price_priority(counts, ARGON)
    assert usd == costlib.price(counts, ARGON) and note == "priority price unchecked"
    assert costlib.priority_rate_for("no-such-model") is None


def test_a_cited_priority_multiplier_is_applied(monkeypatch):
    monkeypatch.setitem(costlib.PRIORITY_RATES, ARGON,
                        {"mult": 1.8, "src": "cited", "cite": "test"})
    rate, standard = costlib.priority_rate_for(ARGON), costlib.rate_for(ARGON)
    assert rate["in"] == pytest.approx(standard["in"] * 1.8)
    assert rate["out"] == pytest.approx(standard["out"] * 1.8)
    assert rate["note"] == ""


# ===========================================================================
# P7 -- the region
# ===========================================================================

def test_us_and_eu_are_measured_with_their_hosts():
    assert vertex_url.MEASURED_LOCATIONS == frozenset(
        {"global", "us-central1-default", "us", "eu"})
    assert vertex_url.model_url(ARGON, project=PROJECT, location="us") == US_URL.format(m=ARGON)
    assert vertex_url.model_url(ARGON, project=PROJECT, location="eu") == EU_URL.format(m=ARGON)
    assert vertex_url.route_of(US_URL.format(m=ARGON)) == (PROJECT, "us")
    for host in ("https://aiplatform.us.rep.googleapis.com/v1",
                 "https://AIPLATFORM.EU.REP.GOOGLEAPIS.COM"):
        assert vertex_url.is_vertex_address(host)
    assert not vertex_url.is_vertex_address("https://aiplatform.xx.rep.googleapis.com")


def test_a_us_location_still_needs_a_project():
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.model_url(ARGON, location="us")
    assert caught.value.code == "vertex_project_needed"


@pytest.mark.parametrize("where", ["us-east7", "us-central1", "europe-west2", "US", "eu/x"])
def test_an_unmeasured_location_is_refused_before_a_call(monkeypatch, where):
    with pytest.raises(vertex_url.VertexRouteError) as caught:
        vertex_url.model_url(ARGON, project=PROJECT, location=where)
    assert caught.value.code == "vertex_location_unsupported"
    ctx = _ctx(ARGON)
    ctx = dataclasses.replace(ctx, model_config=dataclasses.replace(
        ctx.model_config, vertex_location=where))
    with pytest.raises(TurnError) as err:
        _send(monkeypatch, ctx)
    assert err.value.code == "vertex_location_unsupported"


def test_a_saved_unmeasured_location_uses_the_row(_store):
    _save(_store, vertex__location="us-east7")
    assert vertex_priority.setting(vertex_priority.LOCATION_SETTING) == "model"
    assert vertex_url.model_url(ARGON, project=PROJECT) == GLOBAL_URL.format(m=ARGON)


def test_an_unset_location_uses_the_row():
    assert vertex_priority.setting(vertex_priority.LOCATION_SETTING) == "model"
    for model in LISTED + (NEON, NEVERSEEN):
        assert vertex_url.model_url(model, project=PROJECT) == GLOBAL_URL.format(m=model)


def test_an_unreadable_location_uses_the_default(_store):
    _store.write_text('{"values": {"vertex.location": {"value": 7}}}', encoding="utf-8")
    assert vertex_priority.setting(vertex_priority.LOCATION_SETTING) == "model"
    _store.write_text("\x00\x01", encoding="utf-8")
    assert vertex_url.model_url(ARGON, project=PROJECT) == GLOBAL_URL.format(m=ARGON)


@pytest.mark.parametrize("choice,url", [("us", US_URL), ("eu", EU_URL), ("global", GLOBAL_URL)])
def test_the_location_setting_moves_a_listed_model(_store, choice, url):
    _save(_store, vertex__location=choice)
    for model in LISTED:
        assert vertex_url.model_url(model, project=PROJECT) == url.format(m=model)
        assert vertex_url.model_url(model, project=PROJECT, location="global") == \
            url.format(m=model)


def test_the_location_setting_never_moves_a_default_region_row_or_a_projectless_call(_store):
    _save(_store, vertex__location="us")
    today = "https://aiplatform.googleapis.com/v1/publishers/google/models/{m}"
    assert vertex_url.model_url(ARGON, project=PROJECT, location="us-central1-default") == \
        today.format(m=ARGON)
    assert vertex_url.model_url(NEVERSEEN) == today.format(m=NEVERSEEN)


def test_a_model_not_served_in_the_region_names_global(_store, caplog):
    """Neon is not on Google's us or eu lists: it stays on global (never a
    404 from a region that does not serve it), and the log says why."""
    caplog.set_level(logging.INFO, logger=vertex_priority.__name__)
    _save(_store, vertex__location="us")
    assert vertex_url.model_url(NEON, project=PROJECT) == GLOBAL_URL.format(m=NEON)
    assert vertex_url.model_url(NEVERSEEN, project=PROJECT) == GLOBAL_URL.format(m=NEVERSEEN)
    words = vertex_priority.not_served_words("Gemini 4 Neon", "us")
    assert words == ("Gemini 4 Neon is not served in Google's us region, so it was "
                     "sent to Google's global region.")
    assert any(words in r.getMessage() for r in caplog.records)


def test_the_location_is_read_per_call(monkeypatch, _store):
    urls = []
    for choice in ("us", "eu", "model"):
        _save(_store, vertex__location=choice)
        seen, _e = _send(monkeypatch, _ctx(ARGON))
        urls.append(seen[0]["url"])
    assert urls == [US_URL.format(m=ARGON) + ":streamGenerateContent",
                    EU_URL.format(m=ARGON) + ":streamGenerateContent",
                    GLOBAL_URL.format(m=ARGON) + ":streamGenerateContent"]


def test_the_ide_and_a_headless_seat_build_the_same_url(monkeypatch, _store):
    """One bridge: the IDE's chat send (the route's parser) and the loop's
    headless seat (the same parser via headless_seat.build) reach
    vertex_stream, and every other caller uses the same builder."""
    import server.routes.stream_request_parser as parser_mod
    from server.engine_rebuild.agent_loop import _build_turn_context
    from server.routes.stream_turn_binding import bind_turn_key
    _save(_store, vertex__location="us")
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda _d: {
        "provider": "vertex", "model": ARGON, "api_key": "rec-key",
        "vertex_project": PROJECT})
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda _m, *_a: False)
    config, key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err is None
    ide_ctx = _build_turn_context(bind_turn_key(config, key), ())
    ide_seen, _e = _send(monkeypatch, ide_ctx)
    seat_seen, _e = _send(monkeypatch, _ctx(ARGON, session="seat"))
    assert ide_seen[0]["url"] == seat_seen[0]["url"] == \
        US_URL.format(m=ARGON) + ":streamGenerateContent"
    assert _wire_headers(ide_seen) == _wire_headers(seat_seen) == PRIORITY
    seat = (REPO / "tools/cc-relay/headless_seat.py").read_text(encoding="utf-8")
    assert "parse_stream_request" in seat


def test_the_dashboard_names_the_location():
    rows = {r["name"]: r for r in storelib.load_registry()}
    row = rows[vertex_priority.LOCATION_SETTING]
    assert row["type"] == "word" and row["default"] == "model"
    assert "relay.py settings set vertex.location" in row["internal"]
    assert vertex_priority.location_words("us") == \
        "Vertex region: us (one region pool; keeps the cache in one place)"
    assert vertex_priority.location_words("model") == \
        "Vertex region: each model's own (global today)"
    assert vertex_priority.location_words("global") == \
        "Vertex region: global (Google picks a region with room per call)"
