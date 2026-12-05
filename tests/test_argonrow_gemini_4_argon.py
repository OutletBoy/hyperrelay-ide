"""argonrow -- Gemini 4 Argon in the IDE.

Plan: docs/PLANS/rebuild-engine/2026-10-25-argonrow-gemini-4-argon-in-the-ide.md
(its "Plan check folds" section wins over the sections above it).

Facts are Google's own pages, read 2026-10-25:
  https://ai.google.dev/gemini-api/docs/models/gemini-4-argon
  https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-argon
  https://ai.google.dev/gemini-api/docs/pricing

What is proven here, each through the engine's real entry points (the request
parser, the two bridges' body builders, the Vertex serializer, the loop's
level check, the grounding handler, the price table, the IDE preset list):

  * the manifest row carries every axis Google states, and nothing it does
    not (no knowledge cutoff: neither page states one);
  * the Gemini bridges decide LEVEL vs BUDGET from the resolved axes, never
    from the model id -- Argon never gets a thinking budget or MINIMAL, and
    every existing Gemini row's body is byte-for-byte what it was (GOLDEN,
    captured from the code before this change; the rows reasonday-d4
    changed on purpose are named above it);
  * no temperature / top_p / top_k reaches Google on either path;
  * the request refused at 13:46 (gemini-4-argon, vertex, effort high) passes
    the run guard's level check, with no model call;
  * Google Search grounding follows the native_search axis;
  * the price row, its 2026-12-01 change (cache read included), the ceiling;
  * the IDE offers Argon beside 3.1 Pro, the first-run default is unchanged,
    the allowlist-only variant is offered nowhere;
  * a free-tier key Google refuses for Argon reaches the person as plain
    words and is not retried (shape captured live, fold 7, redacted beside
    the handback).

No real provider is called anywhere in this file.
"""
from __future__ import annotations

import asyncio
import calendar
import collections
import dataclasses
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_RELAY = ROOT / "tools" / "cc-relay"
# The loop folder has its own `tests` package; bind ours first, or a later
# `from tests.test_x import ...` in another file finds the loop's (lesson 322).
import tests  # noqa: E402,F401
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

import headless_seat  # noqa: E402
from lib import api_cost as costlib  # noqa: E402
from lib import api_run_guard as guardlib  # noqa: E402
from lib import effort_wire as effortlib  # noqa: E402

from server.engine_rebuild import google_stream, vertex_stream  # noqa: E402
from server.engine_rebuild.capabilities import resolve  # noqa: E402
from server.engine_rebuild.capabilities.family import match_family  # noqa: E402
from server.engine_rebuild.capabilities.manifest import load_manifest  # noqa: E402
from server.engine_rebuild.capabilities.profile import Layer  # noqa: E402
from server.engine_rebuild.gemini_thinking_level import (  # noqa: E402
    BUDGET_CONTROL, LEVEL_CONTROL, level_word, thinking_control)
from server.engine_rebuild.model_router import get_model_config  # noqa: E402
from server.engine_rebuild.stream_events import TurnError  # noqa: E402
from server.engine_rebuild.thinking_config import (  # noqa: E402
    ThinkingMode, ThinkingSpec)
from server.routes.stream_request_parser import parse_stream_request  # noqa: E402

ARGON = "gemini-4-argon"
ARGON_VERTEX = "publishers/google/models/" + ARGON
CYBER = "gemini-4-argon-cyber-permissive"
_MANIFEST = json.loads(
    (ROOT / "server/engine_rebuild/capabilities/manifest_data.json").read_text(
        encoding="utf-8"))["entries"]
ASKS = ["", "minimal", "low", "medium", "high", "xhigh", "max"]
WORDS = {"LOW", "MEDIUM", "HIGH"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """The manifest's profile, whatever tree runs this: an empty live cache
    and none of the operator's thinking / effort overrides."""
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


def _studio_cfg(ctx):
    return google_stream._build_request_params(ctx)["config"]


def _studio(model, ask):
    """AI Studio thinking config as {include, level, budget}, or None."""
    cfg = _studio_cfg(_ctx("google", model, ask)).thinking_config
    if cfg is None:
        return None
    level = cfg.thinking_level
    level = None if level is None else str(getattr(level, "value", level))
    return {"include": cfg.include_thoughts, "level": level,
            "budget": cfg.thinking_budget}


def _vertex_body(model, ask):
    return json.loads(vertex_stream.serialize_request_body(
        _ctx("vertex", "publishers/google/models/" + model, ask)))


def _vertex(model, ask):
    return _vertex_body(model, ask)["generationConfig"].get("thinkingConfig")


def _utc(*parts):
    return calendar.timegm(tuple(parts) + (0,) * (6 - len(parts)))


def _per_million(model, at):
    out = {}
    for side, counts in (("in", {"input": 1_000_000}),
                         ("out", {"output": 1_000_000}),
                         ("cr", {"cache_read": 1_000_000})):
        c = collections.Counter({"input": 0, "output": 0, "cache_write": 0,
                                 "cache_read": 0})
        c.update(counts)
        out[side] = round(costlib.price(c, model, at=at), 6)
    return out["in"], out["out"], out["cr"]


# ===========================================================================
# 1. The manifest row
# ===========================================================================

def test_the_argon_row_carries_every_axis_google_states():
    row = _MANIFEST[ARGON]
    axes = row["axes"]
    assert row["display_name"] == "Gemini 4 Argon"
    assert axes["thinking_supported"] is True
    assert axes["thinking_levels"] == ["low", "medium", "high"]
    assert axes["thinking_level_default"] == "medium"
    assert axes["thinking_budget_control"] is False
    assert axes["thinking_adaptive"] is False
    assert axes["effort_supported"] is True
    assert axes["temperature_supported"] is False
    assert axes["context_window"] == 1_048_576
    assert axes["max_output_tokens"] == 65_536
    assert axes["cache_min_tokens"] == 4_096
    assert axes["tool_calling"] is True and axes["vision"] is True
    assert axes["native_search"] == _MANIFEST["gemini-3.5-flash"]["axes"][
        "native_search"]


def test_the_note_cites_both_pages_and_the_read_date():
    note = _MANIFEST[ARGON]["note"]
    assert "ai.google.dev/gemini-api/docs/models/gemini-4-argon" in note
    assert ("docs.cloud.google.com/gemini-enterprise-agent-platform/models/"
            "gemini/4-argon") in note
    assert "2026-10-25" in note


def test_no_knowledge_cutoff_is_invented():
    # Neither page states one (plan fold 10: leave the key out).
    assert "knowledge_cutoff" not in _MANIFEST[ARGON]


@pytest.mark.parametrize("model,provider", [(ARGON, "google"),
                                            (ARGON_VERTEX, "vertex")])
def test_the_row_resolves_through_the_capability_layer(model, provider):
    p = resolve(model, {"provider": provider, "model": model})
    assert p.thinking_supported is True
    assert tuple(p.thinking_levels) == ("low", "medium", "high")
    assert p.thinking_budget_control is False
    assert p.temperature_supported is False
    assert p.max_output_tokens == 65_536
    assert p.context_window == 1_048_576
    assert p.native_search is True
    cfg = get_model_config(model)
    assert cfg.supports_thinking and cfg.output_cap() == 65_536


# newmodels N1 (replaces the modelsense-floor pin here): a newer release or a
# variant of a known line is ASSUMED from the row it continues -- the pro and
# flash lines keep their own rows; only the argon line continues Argon.
@pytest.mark.parametrize("newer,row", [
    ("gemini-4-pro", "gemini-3.1-pro"), ("gemini-4-flash", "gemini-3.5-flash"),
    ("gemini-4.5-argon", ARGON), ("gemini-5-argon", ARGON),
    (CYBER, ARGON), ("publishers/google/models/" + CYBER, ARGON)])
def test_a_newer_gemini_id_is_assumed_from_the_row_it_continues(newer, row):
    p = resolve(newer, {"provider": "google", "model": newer})
    q = resolve(row, {"provider": "google", "model": row})
    assert p.thinking_supported is q.thinking_supported is True
    assert tuple(p.thinking_levels) == tuple(q.thinking_levels)
    assert p.native_search == q.native_search
    assert p.provenance["thinking_supported"] is Layer.ASSUMED
    cfg, known = get_model_config(newer), get_model_config(row)
    assert cfg.supports_thinking and cfg.thinking_levels == known.thinking_levels


@pytest.mark.parametrize("unknown", ["gemini-4-newname", "gemini-3-argon",
                                     "publishers/google/models/gemini-3-argon"])
def test_an_unknown_gemini_id_that_continues_no_line_gets_the_route_knob(unknown):
    # a new name, or an older release of the argon line: nothing from Argon's
    # ROW -- its thinking is the Google route's knob (reasonday-a), its limits
    # the floor
    p = resolve(unknown, {"provider": "google", "model": unknown})
    assert Layer.ASSUMED not in p.provenance.values()
    assert p.provenance["thinking_supported"] is Layer.ROUTE
    assert p.provenance["thinking_levels"] is Layer.ROUTE
    assert p.provenance["context_window"] is Layer.FLOOR
    # search is the route's own fact (newmodels N2), never a row's
    assert p.provenance["native_search"] in (Layer.ROUTE, Layer.FLOOR)
    cfg = get_model_config(unknown)
    assert cfg.supports_thinking is True and cfg.thinking_levels == p.thinking_levels


def test_a_borrowed_nearest_row_lends_nothing(monkeypatch):
    # The family rule names Argon as gemini-4-pro's nearest row (fold 5) ...
    near = match_family(load_manifest(), "gemini-4-newname")
    assert near.matched_key == ARGON and not near.same_model
    assert near.assumed_key == ""                    # continues no line
    # ... and nothing reaches the wire from it: with the Google route's
    # reasoning knob (reasonday-a) removed, no thinking field at all.
    from server.engine_rebuild.capabilities import resolver
    stripped = {r: {a: v for a, v in f.items() if a not in resolver.REASONING_AXES}
                for r, f in resolver.load_route_facts().items()}
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: stripped)
    assert _studio("gemini-4-newname", "high") is None
    assert _vertex("gemini-4-newname", "high") is None
    # newmodels N1: gemini-4-pro is named near Argon but continues the pro
    # line, so its wire is 3.1 Pro's, never Argon's
    assert match_family(load_manifest(), "gemini-4-pro").assumed_key == "gemini-3.1-pro"
    assert _studio("gemini-4-pro", "high") == _studio("gemini-3.1-pro", "high")
    assert _vertex("gemini-4-pro", "high") == _vertex("gemini-3.1-pro", "high")


def test_a_dated_snapshot_of_argon_is_argon():
    assert match_family(load_manifest(), ARGON + "-20261013").same_model
    p = resolve(ARGON + "-20261013", {"provider": "google"})
    assert tuple(p.thinking_levels) == ("low", "medium", "high")


def test_the_allowlist_only_variant_has_no_row():
    assert CYBER not in _MANIFEST


# ===========================================================================
# 2. The wire: level from the axes, never a budget or MINIMAL for Argon
# ===========================================================================

@pytest.mark.parametrize("ask", ASKS)
def test_argon_on_ai_studio_gets_a_level_word_never_a_budget(ask):
    cfg = _studio(ARGON, ask)
    assert cfg["budget"] is None, ask
    assert cfg["level"] in WORDS, (ask, cfg)
    assert cfg["include"] is True


@pytest.mark.parametrize("ask", ASKS)
def test_argon_on_vertex_gets_a_level_word_never_a_budget(ask):
    raw = vertex_stream.serialize_request_body(
        _ctx("vertex", ARGON_VERTEX, ask)).decode("utf-8")
    assert "thinkingBudget" not in raw and "MINIMAL" not in raw, ask
    cfg = json.loads(raw)["generationConfig"]["thinkingConfig"]
    assert cfg["thinkingLevel"] in WORDS, (ask, cfg)


@pytest.mark.parametrize("ask,word", [("medium", "MEDIUM"), ("high", "HIGH"),
                                      ("max", "HIGH"), ("low", "LOW"),
                                      ("", "MEDIUM")])
def test_the_asked_level_reaches_vertex_as_its_word(ask, word):
    assert _vertex(ARGON, ask)["thinkingLevel"] == word


@pytest.mark.parametrize("model,ask,word", [
    (ARGON, "medium", "MEDIUM"), (ARGON, "high", "HIGH"), (ARGON, "low", "LOW"),
    ("gemini-3.5-flash", "minimal", "MINIMAL"), ("gemini-3.5-flash", "low", "LOW"),
    ("gemini-3.5-flash", "medium", "MEDIUM")])
def test_the_asked_level_reaches_ai_studio_as_its_word(model, ask, word):
    # reasonday-d4 K1: the SDK's own upper-case value, never the lowercase
    # saved word (the installed SDK warns on 'medium' and keeps it as is)
    cfg = _studio(model, ask)
    assert (cfg["level"], cfg["budget"]) == (word, None)


@pytest.mark.parametrize("ask", ASKS)
def test_argon_maps_the_ladder_exactly_as_gemini_3_5_flash(ask):
    # The existing row with the same output limit and a declared medium: the
    # ladder (low / medium / high / xhigh / max, and none) maps the same way.
    # MINIMAL is the one word 3.5 Flash declares and Argon does not
    # (reasonday-d4): the parser keeps it for 3.5 Flash, which sends MINIMAL,
    # and drops it for Argon, which runs exactly as with no level asked.
    if ask == "minimal":
        assert _studio(ARGON, ask) == _studio(ARGON, ""), ask
        assert _vertex(ARGON, ask) == _vertex(ARGON, ""), ask
        assert _studio("gemini-3.5-flash", ask)["level"] == "MINIMAL"
        assert _vertex("gemini-3.5-flash", ask)["thinkingLevel"] == "MINIMAL"
        return
    assert _studio(ARGON, ask) == _studio("gemini-3.5-flash", ask), ask
    assert _vertex(ARGON, ask) == _vertex("gemini-3.5-flash", ask), ask


@pytest.mark.parametrize("ask", ASKS)
def test_no_sampling_parameter_reaches_google_for_argon(ask):
    cfg = _studio_cfg(_ctx("google", ARGON, ask))
    assert cfg.temperature is None and cfg.top_p is None and cfg.top_k is None
    gen = _vertex_body(ARGON, ask)["generationConfig"]
    assert not {"temperature", "topP", "topK"} & set(gen), gen


def test_the_output_limit_on_both_wires_is_googles_65536():
    assert _studio_cfg(_ctx("google", ARGON, "high")).max_output_tokens == 65_536
    assert _vertex_body(ARGON, "high")["generationConfig"][
        "maxOutputTokens"] == 65_536


# -- every existing Gemini row keeps today's body ------------------------------

# Captured from the code BEFORE this change (name-based branch), through the
# same parser and builders: (AI Studio {include, level, budget}, Vertex
# thinkingConfig). Fold 1: "Gemini 2.x and 3.x rows keep sending exactly what
# they send today". Changed ON PURPOSE by reasonday-d4 (fix 2, K3), row by
# row, never re-recorded: a declared level now goes out as its own word --
# AI Studio 'low' on every 3.x row (was MEDIUM or HIGH, the budget round
# trip) and 'minimal' on the rows that declare it (3-flash, 3-flash-preview,
# 3.5-flash: was MEDIUM or HIGH on AI Studio, MEDIUM on Vertex, when the
# parser kept no minimal). The 2.x budget rows and 2.0 Flash are unchanged.
GOLDEN = {
    ('gemini-3.5-flash', ''): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.5-flash', 'minimal'): ({'include': True, 'level': 'MINIMAL', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MINIMAL'}),
    ('gemini-3.5-flash', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3.5-flash', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.5-flash', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3.5-flash', 'xhigh'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.5-flash', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-flash', ''): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash', 'minimal'): ({'include': True, 'level': 'MINIMAL', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MINIMAL'}),
    ('gemini-3-flash', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3-flash', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-flash', 'xhigh'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-flash-preview', ''): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash-preview', 'minimal'): ({'include': True, 'level': 'MINIMAL', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MINIMAL'}),
    ('gemini-3-flash-preview', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3-flash-preview', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash-preview', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-flash-preview', 'xhigh'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-flash-preview', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3.1-pro', ''): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro', 'minimal'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3.1-pro', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3.1-pro', 'xhigh'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3.1-pro-preview', ''): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro-preview', 'minimal'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro-preview', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3.1-pro-preview', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro-preview', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3.1-pro-preview', 'xhigh'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3.1-pro-preview', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-pro', ''): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-pro', 'minimal'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-pro', 'low'): ({'include': True, 'level': 'LOW', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'LOW'}),
    ('gemini-3-pro', 'medium'): ({'include': True, 'level': 'MEDIUM', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-pro', 'high'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-3-pro', 'xhigh'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'MEDIUM'}),
    ('gemini-3-pro', 'max'): ({'include': True, 'level': 'HIGH', 'budget': None}, {'includeThoughts': True, 'thinkingLevel': 'HIGH'}),
    ('gemini-2.5-pro', ''): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-pro', 'minimal'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-pro', 'low'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 1024}),
    ('gemini-2.5-pro', 'medium'): ({'include': True, 'level': None, 'budget': 8000}, {'includeThoughts': True, 'thinkingBudget': 8000}),
    ('gemini-2.5-pro', 'high'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.5-pro', 'xhigh'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-pro', 'max'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.5-flash', ''): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash', 'minimal'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash', 'low'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 1024}),
    ('gemini-2.5-flash', 'medium'): ({'include': True, 'level': None, 'budget': 8000}, {'includeThoughts': True, 'thinkingBudget': 8000}),
    ('gemini-2.5-flash', 'high'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.5-flash', 'xhigh'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash', 'max'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.5-flash-lite', ''): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash-lite', 'minimal'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash-lite', 'low'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 1024}),
    ('gemini-2.5-flash-lite', 'medium'): ({'include': True, 'level': None, 'budget': 8000}, {'includeThoughts': True, 'thinkingBudget': 8000}),
    ('gemini-2.5-flash-lite', 'high'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.5-flash-lite', 'xhigh'): ({'include': True, 'level': None, 'budget': 8191}, {'includeThoughts': True, 'thinkingBudget': 8191}),
    ('gemini-2.5-flash-lite', 'max'): ({'include': True, 'level': None, 'budget': 16000}, {'includeThoughts': True, 'thinkingBudget': 16000}),
    ('gemini-2.0-flash', ''): (None, None),
    ('gemini-2.0-flash', 'minimal'): (None, None),
    ('gemini-2.0-flash', 'low'): (None, None),
    ('gemini-2.0-flash', 'medium'): (None, None),
    ('gemini-2.0-flash', 'high'): (None, None),
    ('gemini-2.0-flash', 'xhigh'): (None, None),
    ('gemini-2.0-flash', 'max'): (None, None),
}


@pytest.mark.parametrize("model,ask", sorted(GOLDEN))
def test_every_existing_gemini_row_keeps_todays_ai_studio_body(model, ask):
    assert _studio(model, ask) == GOLDEN[(model, ask)][0]


@pytest.mark.parametrize("model,ask", sorted(GOLDEN))
def test_every_existing_gemini_row_keeps_todays_vertex_body(model, ask):
    assert _vertex(model, ask) == GOLDEN[(model, ask)][1]


# -- the decision reads the axes, never the name --------------------------------

def _named(model_id, **axes):
    """The real resolved config of 3.5 Flash, renamed and re-axed: the
    bridges may only see the axes."""
    base = get_model_config("gemini-3.5-flash")
    return dataclasses.replace(base, model_id=model_id, **axes)


def _enabled(cfg, ask=None, budget=10_000):
    base = _ctx("google", "gemini-3.5-flash", "")
    return dataclasses.replace(
        base, model_config=cfg, effort_level=ask,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED,
                                   budget_tokens=budget))


def test_thinking_control_reads_levels_first_then_budget_control():
    assert thinking_control(get_model_config(ARGON)) == LEVEL_CONTROL
    # a level row WITH budget control still takes levels (3.1 Pro today)
    assert thinking_control(get_model_config("gemini-3.1-pro")) == LEVEL_CONTROL
    assert thinking_control(get_model_config("gemini-2.5-flash")) == BUDGET_CONTROL
    assert thinking_control(get_model_config("gemini-2.5-pro")) == BUDGET_CONTROL
    # neither declared: no knob is known
    assert thinking_control(_named("x", thinking_levels=(),
                                   thinking_budget_control=False)) is None
    # a new name: the Google route's level knob (reasonday-a)
    assert thinking_control(get_model_config("gemini-4-newname")) == LEVEL_CONTROL


def test_negative_a_gemini_3_name_without_levels_gets_no_level():
    # Was: any id holding "gemini-3" got a level. Now the profile decides.
    cfg = _named("gemini-3.9-flash", thinking_levels=(),
                 thinking_budget_control=False)
    studio = google_stream._build_request_params(
        _enabled(cfg))["config"].thinking_config
    assert studio.thinking_level is None and studio.thinking_budget is None
    assert studio.include_thoughts is True
    assert vertex_stream._build_thinking_config_rest(
        _enabled(cfg)) == {"includeThoughts": True}


def test_negative_a_gemini_2_name_with_levels_gets_a_level():
    # Was: any id without "gemini-3" got a budget -- the 400 Argon would hit.
    cfg = _named("gemini-2.9-flash", thinking_levels=("low", "medium", "high"),
                 thinking_budget_control=False)
    studio = google_stream._build_request_params(
        _enabled(cfg, ask=None))["config"].thinking_config
    assert studio.thinking_budget is None and studio.thinking_level is not None
    rest = vertex_stream._build_thinking_config_rest(_enabled(cfg))
    assert "thinkingBudget" not in rest and rest["thinkingLevel"] == "MEDIUM"


def test_negative_a_budget_control_row_without_levels_gets_a_budget():
    cfg = _named("gemini-4-argon-like", thinking_levels=(),
                 thinking_budget_control=True)
    studio = google_stream._build_request_params(
        _enabled(cfg, budget=7_500))["config"].thinking_config
    assert studio.thinking_budget == 7_500 and studio.thinking_level is None
    assert vertex_stream._build_thinking_config_rest(
        _enabled(cfg, budget=7_500)) == {"includeThoughts": True,
                                         "thinkingBudget": 7_500}


@pytest.mark.parametrize("ask", [None, "low", "medium", "high", "max"])
def test_no_knob_is_guessed_when_the_profile_declares_none(ask):
    # A model the provider's list reports as thinking, with no control
    # known: an asked level sets nothing (never a budget a level-only model
    # would 400 on), the provider's own default thinks.
    from server.engine_rebuild.effort_system import EffortLevel
    cfg = _named("gemini-7-live", thinking_levels=(),
                 thinking_budget_control=False)
    level = EffortLevel(ask) if ask else None
    studio = google_stream._build_request_params(
        _enabled(cfg, ask=level))["config"].thinking_config
    assert (studio.thinking_level, studio.thinking_budget) == (None, None)
    assert vertex_stream._build_thinking_config_rest(
        _enabled(cfg, ask=level)) == {"includeThoughts": True}


def test_a_level_never_goes_out_unless_the_profile_declares_it():
    narrow = _named("gemini-x", thinking_levels=("medium", "high"),
                    thinking_budget_control=False)
    assert level_word(narrow, "LOW") == "MEDIUM"      # none below: lowest
    assert level_word(narrow, "HIGH") == "HIGH"
    assert level_word(narrow, "MINIMAL") == "MEDIUM"
    low_only = _named("gemini-y", thinking_levels=("low", "medium"),
                      thinking_budget_control=False)
    assert level_word(low_only, "HIGH") == "MEDIUM"   # nearest below
    argon = get_model_config(ARGON)
    assert level_word(argon, "MINIMAL") == "LOW"
    # the AI Studio budget-to-level path clamps too
    from server.engine_rebuild.effort_system import EffortLevel
    studio = google_stream._build_request_params(
        _enabled(narrow, ask=EffortLevel.MEDIUM, budget=1_000))[
        "config"].thinking_config
    assert str(getattr(studio.thinking_level, "value",
                       studio.thinking_level)) == "MEDIUM"
    # reasonday-d4 K2: an asked level the profile lacks reaches either bridge
    # as the nearest declared level -- Argon's MINIMAL goes out as LOW, never
    # MINIMAL and never the spec's HIGH (the budget round trip)
    for ask, word in ((EffortLevel.MINIMAL, "LOW"), (EffortLevel.LOW, "LOW")):
        studio = google_stream._build_request_params(
            _enabled(argon, ask=ask))["config"].thinking_config
        assert (str(getattr(studio.thinking_level, "value",
                            studio.thinking_level)), studio.thinking_budget) == (
            word, None), ask
        assert vertex_stream._build_thinking_config_rest(_enabled(
            get_model_config(ARGON_VERTEX), ask=ask))["thinkingLevel"] == word, ask
    studio = google_stream._build_request_params(
        _enabled(narrow, ask=EffortLevel.LOW))["config"].thinking_config
    assert str(getattr(studio.thinking_level, "value",
                       studio.thinking_level)) == "MEDIUM"   # none below: lowest
    ctx = _enabled(narrow, budget=1_000)
    assert vertex_stream._build_thinking_config_rest(
        dataclasses.replace(ctx, model_config=dataclasses.replace(
            narrow, thinking_levels=("high",))))["thinkingLevel"] == "HIGH"


def test_the_disable_switch_still_sends_nothing_for_argon(monkeypatch):
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    for ask in ASKS:
        assert _vertex(ARGON, ask) is None, ask


# ===========================================================================
# 2b. The loop's level check: the 13:46 request now passes, no model call
# ===========================================================================

def _parsed(model, effort, provider="vertex"):
    req = headless_seat.engine_request(
        "GEMINI-1", "task.md", "hi", provider, "k-test", model, effort=effort)
    config, _key, err = parse_stream_request(req)
    assert not err, err
    return effortlib.probe_context(config)


@pytest.mark.parametrize("model", [ARGON, ARGON_VERTEX])
def test_the_refused_1346_request_now_passes_the_level_check(model):
    # gemini-4-argon, vertex, effort high: refused at 13:46 (no row, the
    # floor, no level on the wire). No model is called: the check builds the
    # body with the engine's own serializer and reads it back.
    assert effortlib.wire_refusal(_parsed(model, "high"), "high",
                                  env={}) is None


@pytest.mark.parametrize("word", ["low", "medium", "high"])
def test_every_declared_level_passes_on_vertex(word):
    assert effortlib.wire_refusal(_parsed(ARGON_VERTEX, word), word,
                                  env={}) is None


@pytest.mark.parametrize("word", ["medium", "high"])
def test_medium_and_high_pass_on_ai_studio(word):
    assert effortlib.wire_refusal(_parsed(ARGON, word, "google"), word,
                                  env={}) is None


@pytest.mark.parametrize("model", [ARGON, "gemini-3.5-flash"])
def test_low_on_ai_studio_goes_out_as_low_exactly_as_for_3_5_flash(model):
    # Was test_low_on_ai_studio_is_refused_exactly_as_for_3_5_flash: with no
    # declared-word path on AI Studio an asked "low" fell to the spec's full
    # budget and went out as HIGH, so the guard refused the run. reasonday-d4
    # gave AI Studio the declared-word path (fix 2, K3: flipped on purpose):
    # low goes out as LOW and the guard lets it through.
    assert _studio(model, "low")["level"] == "LOW"
    assert effortlib.wire_refusal(_parsed(model, "low", "google"), "low",
                                  env={}) is None
    # negative: a word the model does not take is still refused, never sent
    why = effortlib.wire_refusal(_parsed(model, "xhigh", "google"), "xhigh",
                                 env={})
    assert why is not None and "xhigh" in why, why


@pytest.mark.parametrize("word", ["xhigh", "max"])
def test_a_clamped_level_is_refused_on_purpose(word):
    # Fold 9: Argon's top level is HIGH; the loop refuses a run whose ask
    # would be silently lowered. The IDE's own clamp is unchanged.
    assert effortlib.wire_refusal(_parsed(ARGON_VERTEX, word), word,
                                  env={}) is not None


def test_the_check_makes_no_model_call(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("a model call was made")
    monkeypatch.setattr(vertex_stream.httpx, "AsyncClient", boom)
    monkeypatch.setattr(google_stream.genai, "Client", boom)
    assert effortlib.wire_refusal(_parsed(ARGON_VERTEX, "high"), "high",
                                  env={}) is None


# ===========================================================================
# 3. Google Search grounding follows the axis
# ===========================================================================

def test_grounding_is_decided_by_the_native_search_axis():
    from server.engine_rebuild.providers import gemini_grounding as gg
    assert gg._supports_grounding(ARGON) is True
    assert gg._supports_grounding(ARGON_VERTEX) is True
    # newmodels: an assumed id grounds as its row does, and a row-less Gemini
    # id takes the Google route's own search fact (route_facts.json)
    for model in ("gemini-3.5-flash", "gemini-3.1-pro-preview",
                  "gemini-2.5-flash", "gemini-2.0-flash", "gemini-4-pro", CYBER,
                  "gemini-1.0-pro"):
        assert gg._supports_grounding(model) is True, model
    for model in ("claude-opus-5-5", "", "claude-newfamily-1"):
        assert gg._supports_grounding(model) is False, model


def test_negative_grounding_follows_the_axis_not_the_prefix(monkeypatch):
    # A Gemini-3 id whose resolved profile says no search is refused: the
    # prefix list ("gemini-3") would have let it through.
    from server.engine_rebuild.providers import gemini_grounding as gg
    real = gg._resolve_profile

    def no_search(model_id):
        return dataclasses.replace(real(model_id), native_search=False)
    monkeypatch.setattr(gg, "_resolve_profile", no_search)
    assert gg._supports_grounding("gemini-3.5-flash") is False


def test_argons_search_runs_through_the_handler(monkeypatch):
    from server.engine_rebuild.providers import gemini_grounding as gg
    seen = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "ok"}]},
                                    "groundingMetadata": {}}]}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def post(self, url, headers=None, json=None):
            seen["url"], seen["json"] = url, json
            return _Resp()

    monkeypatch.setattr(gg, "_http_client_factory", lambda: _Client())
    for model in (ARGON, ARGON_VERTEX):
        # argonglobal: on Vertex Argon is served only in the global region,
        # which needs the project paired with the key.
        ctx = type("Ctx", (), {"model": model, "agent_id": "a",
                               "api_key": "k-test",
                               "vertex_project": "my-proj-1"})()
        monkeypatch.setattr(gg, "_resolve_api_key", lambda _c: "k-test")
        result = gg.gemini_grounding_handler("q", ctx)
        assert ARGON in seen["url"], model
        tools = seen["json"]["tools"]
        assert {"google_search": {}} in tools or {"googleSearch": {}} in tools
        assert result.answer == "ok"


# ===========================================================================
# 4. Price row
# ===========================================================================

def test_argon_is_priced_from_the_page_until_the_change():
    for model in (ARGON, ARGON_VERTEX):
        assert _per_million(model, _utc(2026, 10, 25, 12)) == (2.0, 10.0, 0.10)
        assert _per_million(model, _utc(2026, 11, 30, 23, 59, 59)) == (
            2.0, 10.0, 0.10)


def test_the_2026_12_01_change_is_data_and_includes_the_cache_read():
    for model in (ARGON, ARGON_VERTEX):
        assert _per_million(model, _utc(2026, 12, 1)) == (4.0, 20.0, 0.20)
        assert _per_million(model, _utc(2027, 6, 1)) == (4.0, 20.0, 0.20)
    assert costlib.RATES[ARGON]["from"]["2026-12-01"] == {
        "in": 4.0, "out": 20.0, "cr": 0.20}


def test_the_change_starts_at_utc_midnight_not_local_midnight():
    # 2026-11-30 18:00 in UTC-6 is 2026-12-01 00:00 UTC: the new price.
    assert _per_million(ARGON, _utc(2026, 12, 1, 0, 0, 0))[0] == 4.0
    assert _per_million(ARGON, _utc(2026, 11, 30, 23, 59, 59))[0] == 2.0


def test_a_dated_row_without_its_own_cache_read_keeps_the_multiplier():
    # 3.6 Flash's 2027 change carries no cr: the read is 10% of the new in.
    assert _per_million("gemini-3.6-flash", _utc(2027, 3, 1))[2] == round(
        1.50 * costlib.CACHE_READ_MULT, 6)
    # and a row with a base cr and no dated change keeps its own column
    assert costlib.rate_for("claude-opus-5-5")["cr"] == 0.20


def test_argons_citation_is_dated_and_names_the_page():
    cite = costlib.RATES[ARGON]["cite"]
    assert "ai.google.dev/gemini-api/docs/pricing" in cite
    assert "2026-10-25" in cite
    assert costlib.RATES[ARGON]["src"] == "cited"


def test_the_derived_gemini_ceiling_rises_to_argons_december_price():
    # Worst-case hold for an unknown Gemini, settled to real use after the
    # call (plan fold 12): it rises from $1.50 / $9.00 to $4.00 / $20.00.
    assert (costlib.RATES["gemini"]["in"], costlib.RATES["gemini"]["out"]) == (
        4.0, 20.0)
    assert _per_million("gemini-9-ultra", _utc(2026, 10, 25))[:2] == (4.0, 20.0)


# ===========================================================================
# 5. The IDE picker
# ===========================================================================

def _presets():
    roster = (ROOT / "js/services/agent-roster.js").read_text(encoding="utf-8")
    block = roster[roster.index("const AI_PRESETS"):
                   roster.index("window.AI_PRESETS")]
    rows = re.findall(r"\{ id: '([^']+)', name: '([^']+)', provider: '([^']+)',"
                      r" model: '([^']+)', base_url: '([^']+)'", block)
    return block, [dict(zip(("id", "name", "provider", "model", "base_url"), r))
                   for r in rows]


def test_the_picker_offers_argon_beside_3_1_pro_with_the_same_wiring():
    _block, rows = _presets()
    by_model = {r["model"]: r for r in rows}
    argon = by_model[ARGON]
    pro = by_model["gemini-3.1-pro-preview"]
    assert argon["name"] == "Google Gemini 4 Argon"
    assert argon["provider"] == pro["provider"] == "google"
    assert argon["base_url"] == pro["base_url"]
    # a bare id, like every Gemini preset: the Vertex probe prepends the
    # publishers/google/models/ path when the key is a Vertex key.
    assert "/" not in argon["model"]
    order = [r["model"] for r in rows]
    assert abs(order.index(ARGON) - order.index("gemini-3.1-pro-preview")) == 1


def test_the_allowlist_only_variant_is_offered_nowhere():
    block, _rows = _presets()
    assert "cyber-permissive" not in block
    from server.engine_rebuild.agent_capabilities import known_models
    for prov in ("google", "vertex"):
        assert not [m for m in known_models(prov)
                    if "cyber-permissive" in m["model_id"]], prov


def test_the_first_run_default_stays_gemini_3_5_flash(tmp_path):
    from server.user_data import initialize_user_data
    initialize_user_data(str(tmp_path))
    roster = json.loads((tmp_path / "relay" / "roster.json").read_text(
        encoding="utf-8"))
    active = next(a for a in roster["agents"]
                  if a["id"] == roster["active_agent_id"])
    assert active["model"].endswith("gemini-3.5-flash")
    assert all(ARGON not in a["model"] for a in roster["agents"])


# -- a free-tier key Google refuses for Argon ----------------------------------

# The live refusal (fold 7, 2026-10-25, one call, free key, redacted copy at
# docs/superpowers/handbacks/2026-10-25-argonrow-free-key-refusal.json): HTTP
# 429 RESOURCE_EXHAUSTED whose quota violations are every *free_tier* metric
# at "limit: 0" for model gemini-4-argon, with a RetryInfo of ~11 hours.
_FREE_TIER_BODY = (
    '{\n  "error": {\n    "code": 429,\n    "message": "You exceeded your '
    'current quota, please check your plan and billing details. For more '
    'information on this error, head to: https://ai.google.dev/gemini-api/'
    'docs/rate-limits. To monitor your current usage, head to: https://ai.dev/'
    'rate-limit. \\n* Quota exceeded for metric: generativelanguage.'
    'googleapis.com/generate_content_free_tier_input_token_count, limit: 0, '
    'model: gemini-4-argon\\n* Quota exceeded for metric: generativelanguage.'
    'googleapis.com/generate_content_free_tier_requests, limit: 0, model: '
    'gemini-4-argon",\n    "status": "RESOURCE_EXHAUSTED"\n  }\n}\n')


def _live_shaped(body=_FREE_TIER_BODY, code=429):
    from google.genai import errors as genai_errors
    # The SDK builds the live error from the HTTP response as exactly this.
    return genai_errors.ClientError(
        code, {"message": body, "status": "Too Many Requests"}, None)


def test_the_live_free_key_refusal_reads_as_plain_words():
    msg = google_stream._google_client_error_message(_live_shaped())
    low = msg.lower()
    assert "free tier" in low and "paid" in low and "key" in low
    assert "billing" in low
    assert "{" not in msg and "generativelanguage" not in msg
    assert "429" not in msg and "quota" not in low


def test_the_live_free_key_refusal_is_never_retried(monkeypatch):
    exc = _live_shaped()

    class _Models:
        async def generate_content_stream(self, **_k):
            raise exc

    class _Client:
        def __init__(self, **_k):
            self.aio = type("A", (), {"models": _Models()})()

    monkeypatch.setattr(google_stream.genai, "Client", _Client)
    ctx = dataclasses.replace(_ctx("google", ARGON, "high"), api_key="k-test")

    async def run():
        async for _ev in google_stream.stream_google(ctx):
            pass
    with pytest.raises(TurnError) as raised:
        asyncio.run(run())
    assert raised.value.retriable is False
    assert "free tier" in raised.value.message.lower()


def test_an_old_saved_agent_on_argon_with_a_free_key_gets_the_same_words():
    # A saved agent record (provider google, bare id) parses to the same
    # context and the same bridge; the card the IDE renders carries the words.
    from server.routes.engine_rebuild_stream import _classify_error_payload
    msg = google_stream._google_client_error_message(_live_shaped())
    payload = _classify_error_payload(TurnError("client_error", msg, False))
    assert payload["retryable"] is False
    assert payload["severity"] == "persistent"
    assert payload["code"] == "CLIENT_ERROR"
    assert "free tier" in payload["message"].lower()


def test_negative_an_ordinary_free_tier_rate_limit_keeps_its_wording():
    # The free_tier operand alone: a real per-minute limit (not zero).
    body = _FREE_TIER_BODY.replace("limit: 0", "limit: 15")
    exc = _live_shaped(body)
    assert "paid" not in google_stream._google_client_error_message(exc).lower()
    assert google_stream._free_tier_refused(exc) is False


def test_negative_a_zero_limit_on_a_paid_tier_is_not_called_a_free_key():
    # The limit-zero operand alone: a paid project with no quota for a model.
    body = _FREE_TIER_BODY.replace("free_tier", "paid_tier")
    exc = _live_shaped(body)
    assert google_stream._free_tier_refused(exc) is False
    assert "free tier" not in google_stream._google_client_error_message(
        exc).lower()


def test_negative_the_status_operand_a_non_429_is_not_a_free_key_refusal():
    assert google_stream._free_tier_refused(_live_shaped(code=400)) is False


def test_a_zero_limit_is_not_read_inside_a_bigger_number():
    for other in ("limit: 05", "limit: 0.5", "limit: 00"):
        body = _FREE_TIER_BODY.replace("limit: 0", other)
        assert google_stream._free_tier_refused(_live_shaped(body)) is False, other


def test_the_prepaid_wallet_message_is_unchanged():
    body = _FREE_TIER_BODY.replace("You exceeded", "Prepayment credits depleted. You exceeded")
    msg = google_stream._google_client_error_message(_live_shaped(body))
    assert "prepaid credits depleted" in msg.lower()


def test_the_loop_stops_on_the_free_key_refusal_and_does_not_call_it_a_bad_key():
    msg = google_stream._google_client_error_message(_live_shaped())
    assert guardlib.never_retried(msg.lower())
    state = guardlib.confinelib.RunState()
    guardlib._classify_error(state, "client_error", msg)
    assert state.stop_reason
    assert "free tier" in state.stop_reason
    assert "expired, revoked or wrong" not in state.stop_reason


def test_the_guard_reads_the_bridge_phrase_word_for_word():
    from server.engine_rebuild.gemini_client_errors import FREE_TIER_PHRASE
    assert FREE_TIER_PHRASE.lower() in guardlib.FREE_TIER_OFF_WORDS
    assert FREE_TIER_PHRASE in google_stream._google_client_error_message(
        _live_shaped())


def test_the_headless_seat_does_not_rotate_keys_on_the_free_key_refusal():
    msg = google_stream._google_client_error_message(_live_shaped())
    assert headless_seat._is_rate_limit(msg) is False
    # negative: an ordinary 429 still rotates
    assert headless_seat._is_rate_limit("429 RESOURCE_EXHAUSTED quota") is True
