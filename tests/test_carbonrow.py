"""carbonrow -- Gemini 4 Carbon, Gemini 4 Hydrogen and Gemini 4 Neon get their rows.

Plan: docs/PLANS/rebuild-engine/2026-11-18-carbonrow-gemini-4-carbon-and-hydrogen-get-their-rows.md
("The facts" for Carbon and Hydrogen; "Revision 2026-11-18 17:20", R1 to R4,
for Neon). Facts are Google's own model pages, read by SUPERVISOR on
2026-11-18 (Carbon and Hydrogen 01:05, Neon 17:18):
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-carbon
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-hydrogen
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-neon

What is proven here, each through the engine's real entry points (the request
parser, both bridges' body builders, the capability resolver, the cache-floor
resolver, the Agent screen's capability route):

  R1 each row carries every axis its page states and nothing it does not;
     the cache floor is 4,096 with no fall-through warning; global location;
  R2 Hydrogen and Neon (the first Gemini rows that list xhigh) get XHIGH on
     AI Studio and on Vertex; a row without it never does;
  R3 with no level asked and no operator budget, the level sent is the row's
     declared default (Hydrogen and Neon HIGH), and every EXISTING Gemini
     row's no-ask level is what it was (NO_ASK_BEFORE, captured from the
     code before this change);
  the Agent screen offers each row's own levels and default.

No real provider is called anywhere in this file; keys are fake.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_RELAY = ROOT / "tools" / "cc-relay"
# The loop folder has its own `tests` package; bind ours first (lesson 322).
import tests  # noqa: E402,F401
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

from lib import effort_wire as effortlib  # noqa: E402

from server.engine_rebuild import cache_policy, google_stream, vertex_stream  # noqa: E402
from server.engine_rebuild.capabilities import resolve  # noqa: E402
from server.engine_rebuild.capabilities.family import match_family  # noqa: E402
from server.engine_rebuild.capabilities.manifest import load_manifest  # noqa: E402
from server.engine_rebuild.capabilities.profile import Layer  # noqa: E402
from server.engine_rebuild.model_router import get_model_config  # noqa: E402
from server.routes import engine_rebuild_agent_capabilities as caproute  # noqa: E402
from server.routes.stream_request_parser import parse_stream_request  # noqa: E402
from test_agent_capabilities import _CapturingHandler  # noqa: E402

CARBON, HYDROGEN, NEON = "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-neon"
ARGON = "gemini-4-argon"
NEW_ROWS = (CARBON, HYDROGEN, NEON)
XHIGH_ROWS = (HYDROGEN, NEON)
VERTEX = "publishers/google/models/"
_MANIFEST = json.loads(
    (ROOT / "server/engine_rebuild/capabilities/manifest_data.json").read_text(
        encoding="utf-8"))["entries"]

PAGE = "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-"

# Each axis, from the plan's fact lines. Neon's page states no inputs and no
# temperature rule, so vision and temperature_supported are NOT on its row
# (the safe floor), and the note says so.
_COMMON = {
    "context_window": 1_048_576, "max_output_tokens": 65_536,
    "cache_min_tokens": 4_096, "cache_prefix_growth_min_tokens": 2_050,
    "thinking_supported": True,
    "thinking_budget_control": False, "thinking_adaptive": False,
    "effort_supported": True, "tool_calling": True, "native_search": "offer",
    "vertex_location": "global",
}
# vertexpriority: Carbon and Hydrogen are listed for Priority PayGo and on
# the us / eu multi-regions (Google's priority-paygo and locations pages,
# read 2026-11-18); Neon is not.
_PRIORITY = {"vertex_priority": True, "vertex_regions": ["us", "eu"]}
FACTS = {
    CARBON: {**_COMMON, "vision": True, "temperature_supported": False, **_PRIORITY,
             "thinking_levels": ["low", "medium", "high"],
             "thinking_level_default": "medium"},
    HYDROGEN: {**_COMMON, "vision": True, "temperature_supported": False,
               "thinking_levels": ["low", "medium", "high", "xhigh"],
               "thinking_level_default": "high", **_PRIORITY},
    NEON: {**_COMMON,
           "thinking_levels": ["low", "medium", "high", "xhigh"],
           "thinking_level_default": "high"},
}
DISPLAY = {CARBON: "Gemini 4 Carbon", HYDROGEN: "Gemini 4 Hydrogen",
           NEON: "Gemini 4 Neon"}

# R3: every existing Gemini row's no-ask level, (AI Studio, Vertex), captured
# from the code BEFORE this change (C:/tmp/carbonrow-work/noask_levels.py,
# 2026-11-18). None = no thinking config; budget=N = a budget, not a level.
NO_ASK_BEFORE = {
    "gemini": (None, None),
    "gemini-": (None, None),
    "gemini-1.5-pro": (None, None),
    "gemini-2.0-flash": (None, None),
    "gemini-2.5-flash": ("budget=8191", "budget=8191"),
    "gemini-2.5-flash-lite": ("budget=8191", "budget=8191"),
    "gemini-2.5-pro": ("budget=8191", "budget=8191"),
    "gemini-3-flash": ("MEDIUM", "MEDIUM"),
    "gemini-3-flash-preview": ("MEDIUM", "MEDIUM"),
    "gemini-3-pro": ("HIGH", "MEDIUM"),
    "gemini-3-pro-preview": ("HIGH", "MEDIUM"),
    "gemini-3.1-pro": ("MEDIUM", "MEDIUM"),
    "gemini-3.1-pro-preview": ("MEDIUM", "MEDIUM"),
    "gemini-3.5-flash": ("HIGH", "MEDIUM"),
    "gemini-3.5-flash-lite": ("MEDIUM", "MEDIUM"),
    "gemini-4-argon": ("HIGH", "MEDIUM"),
}
# The new rows' no-ask level after this change (Carbon as Argon).
NO_ASK_NEW = {CARBON: ("HIGH", "MEDIUM"), HYDROGEN: ("HIGH", "HIGH"),
              NEON: ("HIGH", "HIGH")}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """The manifest's profile: an empty live cache and none of the operator's
    thinking / effort overrides."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
                 "HYPERRELAY_MAX_THINKING_TOKENS",
                 "HYPERRELAY_DISABLE_THINKING"):
        monkeypatch.delenv(name, raising=False)


# -- helpers: the engine's own parse and builders -------------------------------

def _ctx(provider, model, ask):
    req = {"message": "hi", "provider": provider, "model": model,
           "api_key": "k-test"}
    if ask:
        req["effort_level"] = ask
    config, _key, err = parse_stream_request(req)
    assert not err, err
    return effortlib.probe_context(config)


def _studio(model, ask=""):
    """AI Studio's thinking knob: the level word, 'budget=N', or None."""
    cfg = google_stream._build_request_params(
        _ctx("google", model, ask))["config"].thinking_config
    if cfg is None:
        return None
    if cfg.thinking_level is not None:
        return str(getattr(cfg.thinking_level, "value", cfg.thinking_level))
    return "budget=%s" % cfg.thinking_budget


def _vertex(model, ask=""):
    """Vertex's thinking knob: the level word, 'budget=N', or None."""
    body = json.loads(vertex_stream.serialize_request_body(
        _ctx("vertex", VERTEX + model, ask)))
    cfg = body["generationConfig"].get("thinkingConfig")
    if cfg is None:
        return None
    return cfg.get("thinkingLevel", "budget=%s" % cfg.get("thinkingBudget"))


def _route(path, query):
    handler = _CapturingHandler()
    handler.path = path
    assert caproute.handle_get(handler, path, query) is True
    assert handler.status == 200, handler.get_body()
    return handler.get_body()


# ===========================================================================
# R1 -- the three rows
# ===========================================================================

@pytest.mark.parametrize("model", NEW_ROWS)
def test_each_axis_matches_its_cited_fact(model):
    row = _MANIFEST[model]
    assert row["display_name"] == DISPLAY[model]
    assert row["axes"] == FACTS[model]


@pytest.mark.parametrize("model", NEW_ROWS)
def test_the_note_cites_its_page_and_the_read_date(model):
    note = _MANIFEST[model]["note"]
    assert PAGE + model.rsplit("-", 1)[1] in note
    assert "2026-11-18" in note
    assert "carbonrow" in note


def test_neons_note_names_the_axes_its_page_leaves_out():
    note = _MANIFEST[NEON]["note"]
    assert "vision" in note and "temperature" in note


@pytest.mark.parametrize("model", NEW_ROWS)
def test_no_knowledge_cutoff_is_invented(model):
    # No page states one (as Argon): the key is left out.
    assert "knowledge_cutoff" not in _MANIFEST[model]


@pytest.mark.parametrize("model", NEW_ROWS)
@pytest.mark.parametrize("provider,prefix", [("google", ""), ("vertex", VERTEX)])
def test_the_row_resolves_through_the_capability_layer(model, provider, prefix):
    mid = prefix + model
    p = resolve(mid, {"provider": provider, "model": mid})
    fact = FACTS[model]
    assert tuple(p.thinking_levels) == tuple(fact["thinking_levels"])
    assert p.thinking_level_default == fact["thinking_level_default"]
    assert p.provenance["thinking_levels"] is Layer.MANIFEST
    assert p.thinking_budget_control is False
    assert p.max_output_tokens == 65_536 and p.context_window == 1_048_576
    assert p.cache_min_tokens == 4_096
    assert p.vertex_location == "global"
    assert p.native_search is True
    cfg = get_model_config(mid)
    assert cfg.supports_thinking and cfg.output_cap() == 65_536
    assert cfg.vertex_location == "global"


@pytest.mark.parametrize("model", NEW_ROWS)
def test_the_cache_floor_is_4096_without_the_fall_through_warning(model, caplog):
    with caplog.at_level(logging.WARNING):
        for mid in (model, VERTEX + model):
            assert cache_policy.resolve_cache_min_tokens(mid) == 4_096, mid
    assert "no documented cache floor" not in caplog.text


@pytest.mark.parametrize("model", NEW_ROWS)
def test_a_dated_snapshot_is_the_same_model(model):
    assert match_family(load_manifest(), model + "-20261118").same_model
    p = resolve(model + "-20261118", {"provider": "google"})
    assert tuple(p.thinking_levels) == tuple(FACTS[model]["thinking_levels"])


@pytest.mark.parametrize("variant,line", [
    ("gemini-4-neon-cyber", NEON), ("gemini-4-carbon-cyber", CARBON),
    (VERTEX + "gemini-4-neon-cyber", NEON)])
def test_an_unrowed_variant_keeps_the_floor(variant, line):
    """An allowlist-only variant has no row of its own (as Argon's cyber
    variant). Its LIMITS never come from a row it has not got: what it takes
    from its line is ASSUMED (the newmodels N1 rule Argon's cyber variant
    follows, tests/test_argonrow_gemini_4_argon.py), never MANIFEST, and it
    resolves without a crash on both routes."""
    bare = variant.rsplit("/", 1)[-1]
    assert bare not in _MANIFEST
    provider = "vertex" if variant.startswith(VERTEX) else "google"
    p = resolve(variant, {"provider": provider, "model": variant})
    assert Layer.MANIFEST not in p.provenance.values(), p.provenance
    assert p.provenance["thinking_supported"] is Layer.ASSUMED
    assert tuple(p.thinking_levels) == tuple(FACTS[line]["thinking_levels"])
    assert get_model_config(variant).supports_thinking is True


# ===========================================================================
# R2 -- XHIGH reaches the wire on both bridges
# ===========================================================================

@pytest.mark.parametrize("model", XHIGH_ROWS)
def test_xhigh_reaches_both_bridges(model):
    assert _studio(model, "xhigh") == "XHIGH"
    assert _vertex(model, "xhigh") == "XHIGH"


@pytest.mark.parametrize("model", XHIGH_ROWS)
@pytest.mark.parametrize("ask,word", [("low", "LOW"), ("medium", "MEDIUM"),
                                      ("high", "HIGH"), ("max", "XHIGH")])
def test_every_declared_level_reaches_both_bridges_as_its_word(model, ask, word):
    # max is above the row's top level: the nearest level below, XHIGH.
    assert _studio(model, ask) == word, ask
    assert _vertex(model, ask) == word, ask


@pytest.mark.parametrize("model", (ARGON, CARBON))
def test_a_word_the_row_lacks_clamps_down(model):
    """xhigh on a row without it is never sent as XHIGH: the parser drops it
    (reasonday-d4) and the request runs exactly as with no level asked; max
    goes out as the row's top, HIGH."""
    assert _studio(model, "xhigh") == _studio(model, "") != "XHIGH"
    assert _vertex(model, "xhigh") == _vertex(model, "") != "XHIGH"
    assert _studio(model, "max") == _vertex(model, "max") == "HIGH"


@pytest.mark.parametrize("model", (ARGON, CARBON, NEON))
def test_the_operator_level_override_is_clamped_on_both_bridges(monkeypatch, model):
    # HYPERRELAY_EFFORT_LEVEL=minimal on a row without MINIMAL (a 400) goes
    # out as the row's lowest level, LOW, on AI Studio as on Vertex; =max
    # goes out as the row's top.
    monkeypatch.setenv("HYPERRELAY_EFFORT_LEVEL", "minimal")
    assert _studio(model, "high") == _vertex(model, "high") == "LOW"
    monkeypatch.setenv("HYPERRELAY_EFFORT_LEVEL", "max")
    top = FACTS.get(model, {"thinking_levels": ["high"]})["thinking_levels"][-1]
    assert _studio(model, "high") == _vertex(model, "high") == top.upper()


@pytest.mark.parametrize("model", XHIGH_ROWS)
def test_minimal_on_a_row_without_it_is_never_sent(model):
    # Neon and Hydrogen take no MINIMAL (a 400): the parser drops it, as for
    # Argon, and the request runs as with no level asked.
    assert _studio(model, "minimal") == _studio(model, "") != "MINIMAL"
    assert _vertex(model, "minimal") == _vertex(model, "") != "MINIMAL"


# ===========================================================================
# R3 -- the no-ask level reads the row's declared default
# ===========================================================================

@pytest.mark.parametrize("model", XHIGH_ROWS)
def test_no_ask_sends_the_rows_default(model):
    assert _vertex(model, "") == "HIGH"
    assert _studio(model, "") == "HIGH"


def test_every_gemini_rows_no_ask_level_is_unchanged():
    gemini = sorted(k for k in _MANIFEST if k.startswith("gemini"))
    assert set(gemini) == set(NO_ASK_BEFORE) | set(NEW_ROWS), gemini
    got = {m: (_studio(m), _vertex(m)) for m in gemini}
    assert got == {**NO_ASK_BEFORE, **NO_ASK_NEW}


@pytest.mark.parametrize("budget,word", [("3000", "LOW"), ("9000", "MEDIUM"),
                                         ("60000", "HIGH")])
def test_an_operator_budget_still_maps(monkeypatch, budget, word):
    # An operator budget is a real choice: its threshold level, as today,
    # never the row's default and never a level above the thresholds' HIGH.
    monkeypatch.setenv("HYPERRELAY_MAX_THINKING_TOKENS", budget)
    for model in XHIGH_ROWS:
        assert _vertex(model, "") == word, (model, budget)


def test_the_thinking_switch_still_wins(monkeypatch):
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    for model in NEW_ROWS:
        for ask in ("", "xhigh", "high"):
            assert _vertex(model, ask) is None, (model, ask)


# ===========================================================================
# The Agent screen
# ===========================================================================

@pytest.mark.parametrize("model", XHIGH_ROWS)
@pytest.mark.parametrize("provider,prefix", [("google", ""), ("vertex", VERTEX)])
def test_a_saved_level_on_the_agent_runs_on_the_wire(monkeypatch, model, provider, prefix):
    # The person's saved word (the roster panel) and the panel's marked
    # default, through the real parser and the bridge's own builder.
    from test_reasonday_d4_levels import _offer, _wire
    pm = (provider, prefix + model)
    assert _offer(pm)["levels"] == FACTS[model]["thinking_levels"]
    assert _offer(pm)["default"] == "high"
    assert _wire(monkeypatch, pm, {"thinking_level": "xhigh"}) == "xhigh"
    assert _wire(monkeypatch, pm, {"reasoning_effort": "low"}) == "low"
    assert _wire(monkeypatch, pm, {}) == "high"


@pytest.mark.parametrize("model", NEW_ROWS)
@pytest.mark.parametrize("provider,prefix", [("google", ""), ("vertex", VERTEX)])
def test_the_agent_screen_route_offers_the_rows_levels(model, provider, prefix):
    body = _route("/api/engine-rebuild/agent-capabilities/preview",
                  {"provider": provider, "model": prefix + model})
    assert body["thinking_levels"] == FACTS[model]["thinking_levels"]
    assert body["thinking_level_default"] == FACTS[model]["thinking_level_default"]
    assert body["max_output_tokens"] == 65_536
