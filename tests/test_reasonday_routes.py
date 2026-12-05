"""reasonday-a -- the provider's reasoning knob, stated once per route.

Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-a-route-reasoning-facts.md
(parent: 2026-11-17-reasonday-every-model-gets-its-reasoning-level-the-day-it-ships.md,
rules A1, A2, A6).

A model with no row of its own (a new NAME: Gemini 4 Hydrogen and Carbon
beside the one Argon row, a claude- or gpt- name nobody has written down)
used to resolve to the floor -- no thinking, no effort -- so no reasoning
field was sent, the IDE's picker showed no level and the loop refused the
run. The reasoning knob is a fact about the PROVIDER's API, so it lives in
route_facts.json, copied from that provider's newest manifest row, and
reaches every such model through the resolver's ROUTE layer. A model with a
row resolves exactly as before; the person (USER) and the provider's listing
(LIVE) still win.

Everything here goes through the engine's real entry points (the request
parser, each bridge's own body builder, resolve(), the IDE's capability
descriptor). Fake keys only; no network, no model call.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_RELAY = ROOT / "tools" / "cc-relay"
# The loop folder has its own `tests` package; bind ours first, or a later
# `from tests.test_x import ...` in another file finds the loop's (lesson 322).
import tests  # noqa: E402,F401
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

from lib import effort_wire as effortlib  # noqa: E402

from server.engine_rebuild import (  # noqa: E402
    anthropic_stream, google_stream, responses_stream, vertex_stream)
from server.engine_rebuild.agent_capabilities import preview_capabilities  # noqa: E402
from server.engine_rebuild.capabilities import resolve, resolver  # noqa: E402
from server.engine_rebuild.capabilities.family import match_family  # noqa: E402
from server.engine_rebuild.capabilities.manifest import load_manifest  # noqa: E402
from server.engine_rebuild.capabilities.profile import Layer  # noqa: E402
from server.engine_rebuild.gemini_thinking_level import (  # noqa: E402
    BUDGET_CONTROL, LEVEL_CONTROL, thinking_control)
from server.engine_rebuild.model_router import (  # noqa: E402
    Provider, detect_provider, get_model_config)
from server.routes.stream_request_parser import parse_stream_request  # noqa: E402

VERTEX_GEMINI = "publishers/google/models/"
VERTEX_CLAUDE = "publishers/anthropic/models/"
ROUTE_FACTS = ROOT / "server/engine_rebuild/capabilities/route_facts.json"
MANIFEST = json.loads((ROOT / "server/engine_rebuild/capabilities/manifest_data.json")
                      .read_text(encoding="utf-8"))["entries"]

# The newest manifest row per knob route -- the row A1's values are copied from.
NEWEST = {
    "anthropic": "claude-opus-5-5",
    "vertex:anthropic": "claude-opus-5-5",
    "google": "gemini-4-argon",
    "vertex:google": "gemini-4-argon",
    "openai": "gpt-5.5",
}
REASONING = ("thinking_supported", "effort_supported", "thinking_adaptive",
             "thinking_levels", "thinking_level_default", "effort_tiers")
ROUTE_ONLY = frozenset({"tool_calling", "native_search"})
ASKS = ("low", "medium", "high")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """An empty live cache and learned file in a temporary folder, and none of
    the operator's thinking / effort overrides."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
                 "HYPERRELAY_MAX_THINKING_TOKENS", "HYPERRELAY_DISABLE_THINKING"):
        monkeypatch.delenv(name, raising=False)


# -- helpers: the engine's own parse and builders -------------------------------

def _ctx(provider, model, ask):
    req = {"message": "hi", "provider": provider, "model": model, "api_key": "k-test"}
    if ask:
        req["effort_level"] = ask
    config, _key, err = parse_stream_request(req)
    assert not err, err
    return effortlib.probe_context(config)


def _anthropic_word(model, ask):
    return effortlib._read_anthropic(
        anthropic_stream._build_request_params(_ctx("anthropic", model, ask)))


def _studio_word(model, ask):
    return effortlib._read_google(
        google_stream._build_request_params(_ctx("google", model, ask)))


def _vertex_body(model, ask):
    return json.loads(vertex_stream.serialize_request_body(_ctx("vertex", model, ask)))


def _vertex_word(model, ask):
    return effortlib._read_vertex(_vertex_body(VERTEX_GEMINI + model, ask))


def _responses_word(model, ask):
    return effortlib._read_responses(
        responses_stream._build_responses_payload(_ctx("openai", model, ask)))


def _reasoning(profile):
    return {axis: getattr(profile, axis) for axis in REASONING}


def _without_reasoning_route_facts(monkeypatch):
    """The route table as it was before reasonday-a: tools and search only."""
    real = resolver.load_route_facts()
    stripped = {route: {a: v for a, v in facts.items() if a in ROUTE_ONLY}
                for route, facts in real.items()}
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: stripped)


def _write_live(tmp_path, model, axes):
    relay = tmp_path / "relay"
    relay.mkdir(parents=True, exist_ok=True)
    (relay / "capability_cache.json").write_text(
        json.dumps({"models": {model: {"axes": axes}}}), encoding="utf-8")
    return str(relay)


# ===========================================================================
# A1 -- the route facts carry each provider's knob, copied from its newest row
# ===========================================================================

@pytest.mark.parametrize("route,row", sorted(NEWEST.items()))
def test_each_knob_route_copies_its_newest_row(route, row):
    facts = resolver.load_route_facts()[route]
    axes = MANIFEST[row]["axes"]
    stated = {a: v for a, v in facts.items() if a in REASONING}
    assert stated, route
    for axis, value in stated.items():
        if axis in axes:
            assert value == (tuple(axes[axis]) if isinstance(axes[axis], list)
                             else axes[axis]), (route, axis)
    for axis in REASONING:          # every knob axis the row states is copied
        if axis in axes:
            assert axis in stated, (route, axis)


def test_routes_with_no_single_knob_state_none_and_say_why():
    doc = json.loads(ROUTE_FACTS.read_text(encoding="utf-8"))
    no_knob = doc["no_reasoning_knob"]
    for route in ("ollama", "lmstudio", "openai_compat", "bedrock", "unknown",
                  "xai", "deepseek"):
        assert isinstance(no_knob.get(route), str) and len(no_knob[route]) > 20, route
        assert not set(resolver.load_route_facts()[route]) & set(REASONING), route


# ===========================================================================
# A2 -- an invented model on each knob route is sent the asked level
# ===========================================================================

@pytest.mark.parametrize("ask", ASKS)
def test_an_invented_model_on_each_knob_route_gets_the_reasoning_field(ask):
    # Claude (direct): output_config.effort carries the word.
    assert _anthropic_word("claude-zephyr-9", ask) == ask
    assert _anthropic_word("claude-zephyr-9", ask) == _anthropic_word(NEWEST["anthropic"], ask)
    # Gemini on Vertex: generationConfig.thinkingConfig.thinkingLevel.
    assert _vertex_word("gemini-9-neverseen", ask) == ask
    # Gemini on AI Studio (the SDK's thinking_level): a level word, never a
    # budget -- the asked word, low included since reasonday-d4.
    word = _studio_word("gemini-9-neverseen", ask)
    assert word == ask == _studio_word(NEWEST["google"], ask), word
    # OpenAI Responses: reasoning.effort.
    assert _responses_word("gpt-9-neverseen", ask) == ask


def test_ai_studio_carries_low_when_low_is_asked():
    """Was a strict xfail (AI Studio has no LOW budget, so the budget round trip
    kept the spec's word); reasonday-d4 sends a declared level as its own word
    on AI Studio too (google_stream, as vertex_stream), which flipped it."""
    assert _studio_word(NEWEST["google"], "low") == "low"
    assert _studio_word("gemini-9-neverseen", "low") == "low"


def test_claude_on_vertex_resolves_and_builds_as_the_newest_row():
    """Vertex serves Claude ids through the Gemini-shaped wire today (no
    output_config); the invented id resolves the same knob as the newest
    Claude row and its body is built the same way."""
    zephyr = resolve(VERTEX_CLAUDE + "claude-zephyr-9", {"provider": "vertex"})
    row = resolve(VERTEX_CLAUDE + NEWEST["vertex:anthropic"], {"provider": "vertex"})
    assert _reasoning(zephyr) == _reasoning(row)
    assert zephyr.provenance["thinking_supported"] is Layer.ROUTE
    for ask in ASKS:
        a = _vertex_body(VERTEX_CLAUDE + "claude-zephyr-9", ask)
        b = _vertex_body(VERTEX_CLAUDE + NEWEST["vertex:anthropic"], ask)
        assert a.get("generationConfig", {}).get("thinkingConfig") == \
            b.get("generationConfig", {}).get("thinkingConfig"), ask
        assert ("output_config" in a) == ("output_config" in b), ask


@pytest.mark.parametrize("ask", ASKS)
def test_openai_chat_completions_carries_the_level(ask):
    """reasonday-c (A4): the chat-completions body reads the profile, not the
    name, so an invented OpenAI id on the openai route carries the level."""
    from server.engine_rebuild import openai_stream
    body = openai_stream._build_payload(_ctx("openai", "gpt-9-neverseen", ask))
    assert effortlib._read_chat(body) == ask


@pytest.mark.parametrize("model", ["gemini-5-neverseen", "gemini-5-flash-neverseen"])
def test_an_unrowed_gemini_gets_gemini_levels(model):
    """carbonrow (2026-11-18): Hydrogen and Carbon have their own rows now, so an
    invented Gemini id stands for the model with no row that the route decides."""
    argon = MANIFEST["gemini-4-argon"]["axes"]
    for mid in (model, VERTEX_GEMINI + model):
        p = resolve(mid, {"provider": "vertex" if mid != model else "google"})
        assert p.thinking_supported is True and p.effort_supported is True, mid
        assert p.thinking_levels == tuple(argon["thinking_levels"]), mid
        assert p.thinking_level_default == argon["thinking_level_default"], mid
        assert p.provenance["thinking_levels"] is Layer.ROUTE, mid
        assert thinking_control(get_model_config(mid)) == LEVEL_CONTROL, mid
    for ask in ASKS:
        assert _vertex_word(model, ask) == ask, ask
        assert _studio_word(model, ask) in ("low", "medium", "high"), ask
    for ask in ("medium", "high"):
        assert _studio_word(model, ask) == ask, ask


@pytest.mark.parametrize("model", ["GEMINI-5-NEVERSEEN", " gemini-5-neverseen ",
                                   VERTEX_GEMINI + "gemini-5-flash-neverseen"])
def test_spelling_and_prefix_reach_the_same_route(model):
    p = resolve(model, {})
    assert p.thinking_levels == ("low", "medium", "high"), model


def test_routes_with_no_knob_send_nothing_new():
    """xAI and DeepSeek state no route knob: an invented id there is still the
    floor for reasoning (its own row, when it gets one, decides)."""
    for mid in ("grok-9-neverseen", "deepseek-neverseen"):
        p = resolve(mid, {})
        assert p.thinking_supported is False and p.effort_tiers == (), mid
        assert p.provenance["thinking_supported"] is Layer.FLOOR, mid
    for mid in ("gemini-9-neverseen", "claude-zephyr-9", "gpt-9-neverseen"):
        for local in ("ollama", "lmstudio", "openai_compat"):
            p = resolve(mid, {"provider": local, "model": mid})
            assert p.thinking_supported is False, (mid, local)
            assert Layer.ROUTE not in p.provenance.values(), (mid, local)


def test_a_malformed_id_is_the_floor_not_a_crash():
    for mid in (None, 7, ["gemini-4-hydrogen"], ""):
        p = resolve(mid, {})
        assert p.thinking_supported is False


# ===========================================================================
# A2 -- nothing changes for a model with a row; ASSUMED still outranks ROUTE
# ===========================================================================

def _offered_on(key):
    """Every id spelling the row can be offered under: its own route, and the
    Vertex spelling for a Google or Claude row."""
    out = [(key, {})]
    detected = detect_provider(key)
    if detected is Provider.GOOGLE:
        out.append((VERTEX_GEMINI + key, {"provider": "vertex"}))
    if detected is Provider.ANTHROPIC:
        out.append((VERTEX_CLAUDE + key, {"provider": "vertex"}))
    return out


def test_a_model_with_a_row_resolves_exactly_as_before(monkeypatch):
    manifest = load_manifest()
    cases = []
    for key in sorted(manifest.entries):
        for mid, record in _offered_on(key):
            cases.append((mid, record))
        # a variant / successor the row is ASSUMED for (newmodels N1)
        for extra in (key + "-preview-0901", key + "-x"):
            fam = match_family(manifest, extra)
            if fam.assumed_key and not fam.same_model:
                cases.append((extra, {}))
    now = {mid: resolve(mid, record) for mid, record in cases
           if match_family(manifest, mid.split("/")[-1]).same_model
           or match_family(manifest, mid.split("/")[-1]).assumed_key}
    assert len(now) > len(manifest.entries) // 2
    _without_reasoning_route_facts(monkeypatch)
    for mid, record in cases:
        if mid in now:
            assert resolve(mid, record) == now[mid], mid


def test_a_budget_era_variant_keeps_its_budget():
    """ASSUMED outranks ROUTE as one knob: a Gemini 2.5 variant is never handed
    the route's level list (a level sent to a budget model is a 400)."""
    p = resolve("gemini-2.5-flash-preview-0901", {})
    assert p.provenance["thinking_supported"] is Layer.ASSUMED
    assert p.thinking_levels == ()
    assert thinking_control(get_model_config("gemini-2.5-flash-preview-0901")) == BUDGET_CONTROL


# ===========================================================================
# A2 -- the person and the provider's listing still win
# ===========================================================================

def test_the_person_and_the_listing_still_win(tmp_path):
    mid = "gemini-5-neverseen"
    # USER narrows: thinking off -> no route knob at all.
    p = resolve(mid, {"provider": "google", "model": mid,
                      "capability_overrides": {"thinking_supported": False}})
    assert p.thinking_supported is False and p.provenance["thinking_supported"] is Layer.USER
    assert p.thinking_levels == () and p.effort_supported is False
    # USER narrows the level list: the person's list wins over the route's.
    p = resolve(mid, {"provider": "google", "model": mid,
                      "capability_overrides": {"thinking_levels": ["low"]}})
    assert p.thinking_levels == ("low",) and p.provenance["thinking_levels"] is Layer.USER
    # LIVE says the model does not think: the listing beats the route.
    relay = _write_live(tmp_path, mid, {"thinking_supported": False})
    p = resolve(mid, {"provider": "google", "model": mid}, relay_dir=relay)
    assert p.thinking_supported is False and p.provenance["thinking_supported"] is Layer.LIVE
    assert p.thinking_levels == () and p.effort_supported is False
    # LIVE says it thinks but names no knob: the route supplies the knob.
    relay = _write_live(tmp_path, mid, {"thinking_supported": True})
    p = resolve(mid, {"provider": "google", "model": mid}, relay_dir=relay)
    assert p.provenance["thinking_supported"] is Layer.LIVE
    assert p.thinking_levels == ("low", "medium", "high")
    assert p.provenance["thinking_levels"] is Layer.ROUTE


# ===========================================================================
# A6 -- the guard: every route states its knob, or says why it has none
# ===========================================================================

def test_every_route_states_its_reasoning_knob():
    doc = json.loads(ROUTE_FACTS.read_text(encoding="utf-8"))
    assert resolver.reasoning_knob_gaps(doc) == []
    # A route added later without either fails the check.
    added = copy.deepcopy(doc)
    added["routes"]["martian"] = {"tool_calling": True}
    assert resolver.reasoning_knob_gaps(added) == ["martian"]
    # ... and so does an empty reason, a half-stated knob, or both at once.
    blank = copy.deepcopy(doc)
    blank["no_reasoning_knob"]["bedrock"] = " "
    assert resolver.reasoning_knob_gaps(blank) == ["bedrock"]
    half = copy.deepcopy(doc)
    del half["routes"]["google"]["thinking_level_default"]
    assert resolver.reasoning_knob_gaps(half) == ["google"]
    half = copy.deepcopy(doc)
    del half["routes"]["anthropic"]["effort_supported"]
    assert resolver.reasoning_knob_gaps(half) == ["anthropic"]
    both = copy.deepcopy(doc)
    both["no_reasoning_knob"]["anthropic"] = "a reason that contradicts the row"
    assert resolver.reasoning_knob_gaps(both) == ["anthropic"]
    stale = copy.deepcopy(doc)
    stale["no_reasoning_knob"]["martian"] = "a route that is not in the table"
    assert resolver.reasoning_knob_gaps(stale) == ["martian"]
    assert resolver.reasoning_knob_gaps({}) == []
    assert resolver.reasoning_knob_gaps({"routes": "x"}) == []


def test_every_provider_route_is_in_the_table():
    """A provider added to the router without a route row fails here first."""
    routes = json.loads(ROUTE_FACTS.read_text(encoding="utf-8"))["routes"]
    for member in Provider:
        if member is Provider.VERTEX:
            assert {"vertex:google", "vertex:anthropic"} <= set(routes)
        else:
            assert member.value in routes, member


def test_malformed_reasoning_facts_are_dropped(tmp_path, monkeypatch):
    path = tmp_path / "rf.json"
    path.write_text(json.dumps({"routes": {
        "google": {"thinking_supported": 1, "thinking_levels": "high",
                   "thinking_level_default": "ultra", "effort_tiers": [],
                   "effort_supported": True},
        "openai": {"thinking_levels": ["low", 3], "effort_tiers": ["low", "high"],
                   "max_output_tokens": 999_999},
        "vertex:google": {"thinking_levels": ["low", "high"],
                          "thinking_level_default": "high"},
    }}), encoding="utf-8")
    table = resolver.load_route_facts(path)
    assert table["google"] == {"effort_supported": True}
    assert table["openai"] == {"effort_tiers": ("low", "high")}
    assert table["vertex:google"] == {"thinking_levels": ("low", "high"),
                                      "thinking_level_default": "high"}


def test_the_model_list_shows_levels_for_a_new_model():
    claude = preview_capabilities("anthropic", "claude-zephyr-9")
    assert claude["supports_extended_thinking"] and claude["supports_reasoning_effort"]
    vclaude = preview_capabilities("vertex", VERTEX_CLAUDE + "claude-zephyr-9")
    assert vclaude["supports_extended_thinking"] and vclaude["supports_reasoning_effort"]
    for provider, mid in (("google", "gemini-9-neverseen"),
                          ("vertex", VERTEX_GEMINI + "gemini-9-neverseen"),
                          ("google", "gemini-5-flash-neverseen"),
                          ("vertex", VERTEX_GEMINI + "gemini-5-flash-neverseen")):
        d = preview_capabilities(provider, mid)
        assert d["supports_thinking_config"], mid
        assert d["thinking_levels"] == ["low", "medium", "high"], mid
        assert d["thinking_level_default"] == "medium", mid
        assert d["provenance"]["thinking_levels"] == "route", mid
    gpt = preview_capabilities("openai", "gpt-9-neverseen")
    assert gpt["supports_reasoning_effort"]

def test_a_learned_denial_narrows_a_route_decided_axis():
    """reasonday-a review nit 3: a refusal learned for a model whose reasoning
    the ROUTE decided narrows that axis (LEARNED), and nothing else; a model
    with its own row is not narrowed (its row decides the axis)."""
    from server.engine_rebuild.capabilities import learned
    before = resolve("claude-zephyr-9", {})
    assert before.effort_supported is True
    assert before.provenance["effort_supported"] is Layer.ROUTE
    assert learned.record_denial("anthropic", "claude-zephyr-9", {"effort_supported": False})
    after = resolve("claude-zephyr-9", {})
    assert after.effort_supported is False
    assert after.provenance["effort_supported"] is Layer.LEARNED
    assert after.thinking_supported is True     # only the refused axis narrows
    assert learned.record_denial("anthropic", NEWEST["anthropic"], {"effort_supported": False})
    assert resolve(NEWEST["anthropic"], {}).effort_supported is True
