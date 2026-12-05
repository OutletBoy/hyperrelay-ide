"""modelsense (opus55bridge D7) -- a new model just works.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md
section "D7 -- a new model just works"; dispatch
docs/superpowers/dispatch-queue/2026-09-23-modelsense-implement.md (+ addenda 1, 2).

Endpoint shapes below are TRANSCRIBED from each provider's own reference page,
read 2026-09-26 (never read back out of the adapters, ADR-022):
  * Anthropic GET /v1/models -- https://platform.claude.com/docs/en/api/models-list
    (``max_input_tokens``, ``max_tokens``, ``capabilities.thinking.types.adaptive|enabled``,
    ``capabilities.effort.<level>.supported``, ``capabilities.image_input``).
  * Anthropic errors -- https://platform.claude.com/docs/en/api/errors
    (``{"type": "error", "error": {"type", "message"}, "request_id"}``).
  * OpenAI errors -- https://developers.openai.com/api/docs/guides/error-codes
    ("an ``invalid_request_error`` with ``error.param`` set to ``service_tier``").
  * xAI GET /v1/models + /v1/language-models --
    https://docs.x.ai/developers/rest-api-reference/inference/models
    ("``context_length`` (integer | null) -- The maximum context length
    supported by the model, in tokens."; "``reasoning_effort`` (array<string>,
    required) -- The values the model accepts for ``reasoning_effort`` or
    ``reasoning.effort``."; ``search_price`` is "Price of the search", present
    on EVERY language model).
  * OpenAI GET /v1/models and DeepSeek GET /models report ids only.

No network: every provider answer is a recorded shape.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import anthropic
import httpx
import pytest

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.adapters import anthropic as anthropic_adapter
from server.engine_rebuild.capabilities.adapters import bare as bare_adapter
from server.engine_rebuild.capabilities.adapters import xai as xai_adapter
from server.engine_rebuild.capabilities.cache_writer import write_models
from server.engine_rebuild.capabilities.family import match_family
from server.engine_rebuild.capabilities.manifest import Manifest, load_manifest
from server.engine_rebuild.capabilities.profile import Layer

NO_LIVE_CACHE = "./__modelsense_no_such_relay_dir__"


def _resolve(model_id: str, relay_dir: str = NO_LIVE_CACHE):
    from server.engine_rebuild.model_router import detect_provider
    record = {"provider": detect_provider(model_id).value, "model": model_id}
    return resolve(model_id, record, relay_dir=relay_dir)


@pytest.fixture
def no_route_knob(monkeypatch):
    """The route table without the providers' reasoning knob (reasonday-a,
    route_facts.json). For the tests whose subject is a model NOTHING states a
    reasoning knob for -- today a no-knob route (xAI, DeepSeek, a local
    server) -- kept on their familiar ids: what the floor sends, and the
    notice when an asked level does not reach the request."""
    from server.engine_rebuild.capabilities import resolver
    stripped = {route: {a: v for a, v in facts.items()
                        if a not in resolver.REASONING_AXES}
                for route, facts in resolver.load_route_facts().items()}
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: stripped)


def _family_key(model_id: str, manifest: Manifest | None = None) -> str:
    return match_family(manifest or load_manifest(), model_id).matched_key


# ===========================================================================
# 1. An id that continues no known line runs at the SAFE FLOOR, apart from its
#    route's own tools-and-search facts (newmodels N2, which replaces the
#    modelsense-floor ruling of 2026-09-26). A newer release or a variant of a
#    known line is ASSUMED from the row it continues (newmodels N1; its own
#    tests are in tests/test_newmodels.py). Family matching still NAMES the
#    nearest known row for grouping and the one-line announcement. Values the
#    provider's own listing reports for THAT id (the live layer) still win.
# ===========================================================================

def _floor_value(axis: str):
    """What the floor gives *axis*: floor_layer's value, else the profile's
    own default (the axes the floor leaves out resolve to the dataclass
    default: False, (), "")."""
    from server.engine_rebuild.capabilities.floor import floor_layer
    from server.engine_rebuild.capabilities.profile import CapabilityProfile
    floor = floor_layer()
    if axis in floor:
        return floor[axis]
    return CapabilityProfile.__dataclass_fields__[axis].default


_ROUTE_ONLY_AXES = frozenset({"tool_calling", "native_search", "thinking_supported",
                              "effort_supported", "thinking_adaptive", "thinking_levels",
                              "thinking_level_default", "effort_tiers"})


def _assert_floor(p, *, except_live: frozenset = frozenset()) -> None:
    """Every capability axis is the floor's value, decided by the floor --
    except the route's facts (newmodels N2: tools and search; reasonday-a: the
    provider's reasoning knob), the only axes a ROUTE layer may decide;
    nothing is ever ASSUMED from another row."""
    from server.engine_rebuild.capabilities.profile import AXIS_CLASSES
    for axis in AXIS_CLASSES:
        if axis in except_live:
            continue
        if p.provenance.get(axis) is Layer.ROUTE:
            assert axis in _ROUTE_ONLY_AXES, (p.model_id, axis)
            continue
        assert getattr(p, axis) == _floor_value(axis), (p.model_id, axis)
        assert p.provenance.get(axis, Layer.FLOOR) is Layer.FLOOR, (p.model_id, axis)


# (provider, unknown id that continues no known line, an exact known
# neighbour, record provider) -- a new name or an older / in-between release
_BY_PROVIDER = [
    ("anthropic", "claude-newfamily-1", "claude-sonnet-5", "anthropic"),
    ("anthropic", "claude-opus-4-9", "claude-opus-5-5", "anthropic"),
    ("google", "gemini-9-ultra", "gemini-3.5-flash", "google"),
    ("vertex", "publishers/google/models/gemini-9-ultra",
     "publishers/google/models/gemini-3.5-flash", "vertex"),
    ("openai", "gpt-5.3", "gpt-5.2", "openai"),
    ("deepseek", "deepseek-v9", "deepseek-reasoner", "deepseek"),
    ("xai", "grok-newline-1", "grok-4", "xai"),
    # a local model whose name happens to start like a cloud family
    ("local", "gpt-oss:20b", None, "ollama"),
]

# (provider, newer release of a known line, the row it is assumed from,
# record provider) -- newmodels N1: these are no longer the floor
_ASSUMED_BY_PROVIDER = [
    ("anthropic", "claude-opus-6", "claude-opus-5-5", "anthropic"),
    # argonrow: gemini-4-argon is the nearest row by name, but the 4 line has
    # no versioned pro row, so gemini-4-pro continues the newest pro row
    ("google", "gemini-4-pro", "gemini-3.1-pro", "google"),
    ("openai", "gpt-6", "gpt-5.5", "openai"),
    ("openai", "gpt-5.9", "gpt-5.5", "openai"),
    ("xai", "grok-9", "grok-4.5", "xai"),
    ("xai", "grok-4-2-fast-reasoning", "grok-4-1-fast-reasoning", "xai"),
]


def _resolve_as(model_id, provider: str, relay_dir: str = NO_LIVE_CACHE):
    return resolve(model_id, {"provider": provider, "model": model_id},
                   relay_dir=relay_dir)


@pytest.mark.parametrize("prov,unknown,known,record_provider", _BY_PROVIDER)
def test_an_unknown_sibling_gets_the_floor_on_every_axis(prov, unknown, known,
                                                         record_provider):
    bare = unknown.split("/")[-1]
    # the family path is really taken: a nearest row IS found ...
    assert _family_key(bare) != "", "the test would pass vacuously"
    # ... and supplies nothing
    _assert_floor(_resolve_as(unknown, record_provider))


@pytest.mark.parametrize("prov,newer,row,record_provider", _ASSUMED_BY_PROVIDER)
def test_a_newer_release_of_a_known_line_is_assumed_from_it(prov, newer, row,
                                                            record_provider):
    m = match_family(load_manifest(), newer)
    assert m.assumed_key == row and not m.same_model, newer
    p = _resolve_as(newer, record_provider)
    q = _resolve_as(row, record_provider)
    for axis in ("context_window", "thinking_supported", "tool_calling"):
        assert getattr(p, axis) == getattr(q, axis), (newer, axis)
    assert p.provenance["context_window"] is Layer.ASSUMED, newer


@pytest.mark.parametrize("prov,unknown,known,record_provider",
                         [r for r in _BY_PROVIDER + _ASSUMED_BY_PROVIDER if r[2]])
def test_negative_the_exact_known_id_keeps_its_real_row(prov, unknown, known,
                                                        record_provider):
    bare = known.split("/")[-1]
    row = match_family(load_manifest(), bare)
    assert row.exact, known
    p = _resolve_as(known, record_provider)
    for axis, value in row.axes.items():
        if value in ("offer", "deny"):
            continue                         # authoritative: gated, not copied
        want = tuple(value) if isinstance(value, list) else value
        assert getattr(p, axis) == want, (known, axis)
        assert p.provenance[axis] is Layer.MANIFEST, (known, axis)


def test_claude_opus_6_through_the_router_view_is_assumed_and_a_new_name_is_the_floor():
    from server.engine_rebuild.model_router import get_model_config
    known = get_model_config("claude-opus-5-5")
    cfg = get_model_config("claude-opus-6")            # newmodels N1: assumed
    assert cfg.context_window == known.context_window
    assert cfg.supports_thinking is True and known.supports_thinking is True
    new = get_model_config("claude-newfamily-1")       # continues no line
    assert new.context_window == _floor_value("context_window")
    assert new.supports_thinking is True                # the route's knob (reasonday-a)
    assert new.thinking_progress_updates is False       # per model: never the route's


def test_the_nearest_row_is_still_named_for_grouping():
    # the family rule itself is unchanged: it names the nearest known row
    assert _family_key("claude-opus-6") == "claude-opus-5-5"
    # argonrow: the new gemini-4-argon row is now the nearest to gemini-4-pro
    # (the 4 line); the borrow-nothing test above still holds for it.
    assert _family_key("gemini-4-pro") == "gemini-4-argon"
    assert _family_key("gpt-6") == "gpt-5.5"
    assert _family_key("claude-sonnet-6") == "claude-sonnet-5-5"   # the 5-5 row (pre-existing)
    assert _family_key("claude-fable-6") == "claude-fable-5-2"     # the 5-2 row (pre-existing)
    assert _family_key("claude-opus-4-9") == "claude-opus-4-8"
    p = _resolve("claude-opus-6")
    assert p.capability_family == "anthropic" and p.routing_provider == "anthropic"


@pytest.mark.parametrize("model_id,parent", [
    ("gpt-5-turbo", "gpt-5"),                                 # variant of a parent
    ("grok-4-0709", "grok-4"),                                # dated snapshot
    ("claude-opus-5-5-20260601", "claude-opus-5-5"),          # dated snapshot
    ("claude-3-7-sonnet-20250219", "claude-3-"),              # range stem rule
    ("gemini-3-pro-preview-0514", "gemini-3-pro-preview"),   # MMDD stamp
    ("gemini-3-pro-exp", "gemini-3-pro"),                     # variant
])
def test_a_variant_or_snapshot_keeps_its_parent_row(model_id, parent):
    assert _family_key(model_id) == parent


# ---- edge cases -------------------------------------------------------------

@pytest.mark.parametrize("model_id,row", [
    ("claude-opus-5-5-20260601", "claude-opus-5-5"),   # Anthropic date stamp
    ("grok-4-0709", "grok-4"),                          # xAI MMDD stamp
    ("gpt-4o-2024-08-06", "gpt-4o"),                   # OpenAI YYYY-MM-DD stamp
    ("gemini-3-pro-preview-0514", "gemini-3-pro-preview"),  # Google MMDD stamp
    ("CLAUDE-OPUS-5-5-20260601", "claude-opus-5-5"),   # mixed case
])
def test_a_dated_snapshot_is_the_same_model_and_keeps_its_row(model_id, row):
    from server.engine_rebuild.capabilities.profile import AXIS_CLASSES
    m = match_family(load_manifest(), model_id)
    assert m.matched_key == row and m.same_model and not m.exact
    p = _resolve(model_id)
    q = _resolve(row)
    for axis in AXIS_CLASSES:
        assert getattr(p, axis) == getattr(q, axis), (model_id, axis)
    assert p.provenance["context_window"] is Layer.MANIFEST


@pytest.mark.parametrize("model_id", [
    "claude-opus-5-5-v2",           # a version suffix is a different model
    "gpt-5-turbo",                   # a named variant is a different model
    "gemini-3-pro-exp",              # a labelled build of a row is a different model
    "gemini-3.5-flash-preview",      # a preview of a row is a different model
    "claude-3-7-sonnet-20250219",    # under a versioned range stem
])
def test_a_suffix_that_is_not_a_date_is_assumed_from_its_parent(model_id):
    # newmodels N1: a different model, so never the SAME row (no snapshot),
    # but a variant of a versioned parent takes the parent as ASSUMED
    m = match_family(load_manifest(), model_id)
    assert m.matched_key and not m.same_model, model_id
    assert m.assumed_key == m.matched_key, model_id
    p = _resolve(model_id)
    assert Layer.ASSUMED in set(p.provenance.values()), model_id
    assert Layer.MANIFEST not in set(p.provenance.values()), model_id


@pytest.mark.parametrize("model_id", [
    "gemini-2.5-flash-001",          # a build number: an in-between release
    "claude-foo",                    # under the catch-all stem
    "o4-foo",                        # under an unversioned family stem
])
def test_a_suffix_that_is_not_a_date_gets_the_floor(model_id):
    m = match_family(load_manifest(), model_id)
    assert m.matched_key and not m.same_model, model_id
    assert m.assumed_key == "", model_id
    _assert_floor(_resolve(model_id))


@pytest.mark.parametrize("model_id,row", [
    ("CLAUDE-OPUS-5-5", "claude-opus-5-5"),
    ("Claude-Opus-5.5", "claude-opus-5-5"),
    ("  claude-opus-5-5  ", "claude-opus-5-5"),
    ("publishers/google/models/GEMINI-3.5-FLASH", "gemini-3.5-flash"),
])
def test_spelling_and_case_of_a_known_id_keep_its_row(model_id, row):
    p = _resolve(model_id)
    assert p.context_window == _resolve(row).context_window
    assert p.provenance["context_window"] is Layer.MANIFEST


@pytest.mark.parametrize("model_id", [
    "", "   ", "-", "---", ".", "publishers/google/models/",
    "publishers/google/models/-", "claude-opus-é-6", None, 42, ["x"],
])
def test_an_empty_or_malformed_id_gets_the_floor_and_never_raises(model_id):
    _assert_floor(_resolve_as(model_id, "anthropic"))


def test_empty_and_huge_ids_never_raise():
    assert _family_key("") == ""
    huge = "claude-opus-" + "x" * 20_000 + "-7"
    assert _family_key(huge) in {"claude-opus-5-5", ""}
    _assert_floor(_resolve(huge))


def test_unknown_provider_shares_nothing_and_gets_the_floor():
    assert _family_key("mystery-model-x") == ""
    _assert_floor(_resolve("mystery-model-x"))


def test_a_live_listing_that_appears_later_replaces_the_floor(tmp_path):
    relay = str(tmp_path)
    _assert_floor(_resolve("claude-newfamily-1", relay))      # nothing listed yet
    _cache(tmp_path, anthropic_adapter.map_models(
        {"data": [_anthropic_entry("claude-newfamily-1")]}))
    p = _resolve("claude-newfamily-1", relay)                 # same process, no restart
    assert p.context_window == 2_000_000
    assert p.thinking_supported is True and p.thinking_adaptive is True
    assert p.effort_tiers == ("low", "medium", "high")
    live = frozenset(a for a, layer in p.provenance.items() if layer is Layer.LIVE)
    assert {"context_window", "thinking_supported", "effort_tiers"} <= live
    # what the listing did not state stays at the floor -- never the sibling's
    _assert_floor(p, except_live=live)
    assert p.thinking_progress_updates is False and p.cache_min_tokens == 1_024


def test_a_model_removed_from_the_manifest_is_assumed_from_its_line(monkeypatch):
    from server.engine_rebuild.capabilities import resolver
    full = load_manifest()
    assert match_family(full, "claude-opus-5-5").exact
    trimmed = Manifest(version=full.version, entries={
        k: v for k, v in full.entries.items() if k != "claude-opus-5-5"})
    monkeypatch.setattr(resolver, "_cached_manifest", lambda: trimmed)
    resolver.reset_prefix_inheritance_warned()
    m = match_family(trimmed, "claude-opus-5-5")
    assert m.matched_key == "claude-opus-5"
    # newmodels N1: without its row it is the newest release of the opus line
    assert m.assumed_key == "claude-opus-5"
    p = _resolve("claude-opus-5-5")
    assert p.provenance["context_window"] is Layer.ASSUMED
    assert Layer.MANIFEST not in set(p.provenance.values())
    assert p.display_name == ""                  # the view echoes the id


def test_an_unknown_model_is_announced_once_naming_its_nearest_row(caplog):
    import logging
    from server.engine_rebuild.capabilities import resolver
    resolver.reset_prefix_inheritance_warned()
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            _resolve("claude-opus-6")              # assumed (newmodels N4)
            _resolve("claude-opus-4-9")            # an older release: the floor
    said = [r.getMessage() for r in caplog.records]
    six = [m for m in said if "'claude-opus-6'" in m]
    assert len(six) == 1 and "assumed from 'claude-opus-5-5'" in six[0], six
    old = [m for m in said if "'claude-opus-4-9'" in m]
    assert len(old) == 1 and "safe floor" in old[0], old
    assert "claude-opus-4-8" in old[0]


def test_negative_exact_and_snapshot_ids_are_not_announced(caplog):
    import logging
    from server.engine_rebuild.capabilities import resolver
    resolver.reset_prefix_inheritance_warned()
    with caplog.at_level(logging.WARNING):
        _resolve("claude-opus-5-5")
        _resolve("claude-opus-5-5-20260601")
        _resolve("mystery-model-x")          # nothing near it: nothing to name
    assert not [r for r in caplog.records if "safe floor" in r.getMessage()]


def test_the_user_can_still_widen_a_floor_axis_for_their_own_agent():
    # the user is never stuck: their own declaration (L1) beats the floor
    p = resolve("claude-opus-6", {"provider": "anthropic", "capability_overrides": {
        "tool_calling": True, "context_window": 500_000}}, relay_dir=NO_LIVE_CACHE)
    assert p.tool_calling is True and p.provenance["tool_calling"] is Layer.USER
    assert p.context_window == 500_000


def _synthetic(*keys: str, cutoffs: dict[str, str] | None = None) -> Manifest:
    cutoffs = cutoffs or {}
    entries = {}
    for k in keys:
        entry = {"axes": {"context_window": 1000 + len(entries)}}
        if k in cutoffs:
            entry["knowledge_cutoff"] = cutoffs[k]
        entries[k] = entry
    return Manifest(version=1, entries=entries)


def test_the_family_is_derived_from_the_manifest_rows_not_a_list():
    m = _synthetic("acme-", "acme-1", "acme-2")
    assert _family_key("acme-3", m) == "acme-2"
    m2 = _synthetic("acme-", "acme-1", "acme-2", "acme-2-5")
    assert _family_key("acme-3", m2) == "acme-2-5"


def test_an_older_unknown_release_never_takes_a_later_members_features():
    m = _synthetic("acme-", "acme-3", "acme-5")
    assert _family_key("acme-4", m) == "acme-3"      # nearest at or below
    assert _family_key("acme-2", m) == "acme-"       # nothing below: the stem
    assert _family_key("grok-2") == "grok"            # real rows: not grok-4's search


def test_a_new_name_in_a_family_takes_its_newest_member():
    m = _synthetic("acme-", "acme-pro-3", "acme-pro-5")
    assert _family_key("acme-lite-1", m) == "acme-pro-5"


def test_members_with_the_same_name_words_are_preferred():
    m = _synthetic("acme-1-fast", "acme-1-fast-think")
    assert _family_key("acme-2-fast-think", m) == "acme-1-fast-think"
    assert _family_key("grok-4-2-fast-reasoning") == "grok-4-1-fast-reasoning"


def test_snapshot_dates_are_not_version_numbers():
    m = _synthetic("acme-2-20990101", "acme-3")
    assert _family_key("acme-4", m) == "acme-3"


def test_a_family_stem_ranks_below_every_real_member():
    m = _synthetic("acme-", "acme-1")
    assert _family_key("acme-2", m) == "acme-1"


def test_ties_break_on_knowledge_cutoff_then_the_shorter_id():
    m = _synthetic("acme-4-a", "acme-4-b", cutoffs={"acme-4-b": "March 2030"})
    assert _family_key("acme-5", m) == "acme-4-b"
    m2 = _synthetic("acme-4-fast", "acme-4-fast-reasoning")
    assert _family_key("acme-5", m2) == "acme-4-fast"


# ===========================================================================
# 2. The provider's own list is preferred over the manifest where it reports
# ===========================================================================

def _anthropic_entry(model_id: str, **over) -> dict:
    """One /v1/models entry in the documented shape (every documented key)."""
    entry = {
        "id": model_id,
        "type": "model",
        "display_name": "Claude Opus 7",
        "created_at": "2027-01-01T00:00:00Z",
        "max_input_tokens": 2_000_000,
        "max_tokens": 256_000,
        "capabilities": {
            "batch": {"supported": True},
            "citations": {"supported": True},
            "code_execution": {"supported": True},
            "context_management": {"supported": True},
            "effort": {
                "supported": True,
                "low": {"supported": True},
                "medium": {"supported": True},
                "high": {"supported": True},
                "xhigh": {"supported": False},
                "max": {"supported": False},
            },
            "image_input": {"supported": True},
            "pdf_input": {"supported": True},
            "structured_outputs": {"supported": True},
            "thinking": {
                "supported": True,
                "types": {"adaptive": {"supported": True},
                          "enabled": {"supported": True}},
            },
        },
    }
    entry.update(over)
    return entry


def _cache(tmp_path: Path, models) -> str:
    write_models(models, relay_dir=str(tmp_path), fetched_at="2026-09-26T00:00:00Z")
    return str(tmp_path)


def test_anthropic_list_fills_an_id_the_manifest_never_saw(tmp_path):
    models = anthropic_adapter.map_models({"data": [_anthropic_entry("claude-opus-7")]})
    relay = _cache(tmp_path, models)
    p = _resolve("claude-opus-7", relay)
    assert p.context_window == 2_000_000
    assert p.max_output_tokens == 256_000
    assert p.effort_supported is True
    assert p.effort_tiers == ("low", "medium", "high")
    assert p.thinking_supported is True and p.thinking_adaptive is True
    for axis in ("context_window", "max_output_tokens", "effort_tiers", "thinking_adaptive"):
        assert p.provenance[axis] is Layer.LIVE, axis


def test_disagreement_never_raises_a_limit_above_what_the_vendor_says(tmp_path):
    models = anthropic_adapter.map_models({"data": [
        _anthropic_entry("claude-opus-5-5", max_input_tokens=500_000, max_tokens=64_000)]})
    relay = _cache(tmp_path, models)
    p = _resolve("claude-opus-5-5", relay)
    assert p.context_window == 500_000       # manifest says 1M; the vendor wins
    assert p.max_output_tokens == 64_000


def test_a_vendor_no_beats_a_manifest_yes(tmp_path):
    # claude-opus-5-5's own row says yes to all three (renamed in attempt 2:
    # an unknown id no longer inherits a yes, so the old exemplar proved nothing)
    row = _resolve("claude-opus-5-5")
    assert row.thinking_supported and row.vision and row.effort_supported
    entry = _anthropic_entry("claude-opus-5-5")
    entry["capabilities"]["thinking"] = {"supported": False, "types": {}}
    entry["capabilities"]["image_input"] = {"supported": False}
    entry["capabilities"]["effort"] = {"supported": False}
    relay = _cache(tmp_path, anthropic_adapter.map_models({"data": [entry]}))
    p = _resolve("claude-opus-5-5", relay)
    assert p.thinking_supported is False     # the vendor's own no
    assert p.vision is False
    assert p.effort_supported is False


def test_placeholder_zeros_never_override_the_manifest():
    # the vendor's own example answer carries 0 / 0
    [m] = anthropic_adapter.map_models({"data": [
        _anthropic_entry("claude-opus-5", max_input_tokens=0, max_tokens=0)]})
    assert "context_window" not in m.axes and "max_output_tokens" not in m.axes


def test_no_axis_is_invented_from_an_undocumented_field():
    [m] = anthropic_adapter.map_models({"data": [_anthropic_entry("claude-opus-7")]})
    # types.enabled is not a budget-control field; tools/search are not reported
    for axis in ("thinking_budget_control", "tool_calling", "native_search",
                 "search_via_responses_api", "thinking_progress_updates"):
        assert axis not in m.axes, axis


@pytest.mark.parametrize("mapper", [bare_adapter.map_models])
def test_id_only_providers_report_no_axes(mapper):
    raw = {"data": [
        {"id": "gpt-newline-1", "object": "model", "created": 1, "owned_by": "openai"},
        {"id": "deepseek-v5", "object": "model", "owned_by": "deepseek",
         "context_window": 999},   # a stray, undocumented field
    ]}
    assert [m.axes for m in mapper(raw)] == [{}, {}]


def test_id_only_provider_listing_leaves_an_unknown_id_at_the_floor(tmp_path):
    # the listing says only "gpt-newline-1 exists": no fact about it, so the floor
    relay = _cache(tmp_path, bare_adapter.map_models(
        {"data": [{"id": "gpt-newline-1", "object": "model", "owned_by": "openai"}]}))
    _assert_floor(_resolve("gpt-newline-1", relay))


# ---- xAI -----------------------------------------------------------------

_XAI_LANGUAGE = {"models": [
    {"id": "grok-420-reasoning", "fingerprint": "fp_1", "created": 1, "object": "model",
     "owned_by": "xai", "version": "1.0", "input_modalities": ["text"],
     "output_modalities": ["text"], "prompt_text_token_price": 1,
     "cached_prompt_text_token_price": 1, "prompt_image_token_price": 0,
     "completion_text_token_price": 1, "search_price": 0,
     "prompt_text_token_price_long_context": 0,
     "cached_prompt_text_token_price_long_context": 0,
     "completion_text_token_price_long_context": 0, "long_context_threshold": 0,
     "aliases": [],
     "capabilities": {"reasoning_effort": ["low", "medium", "high", "xhigh"],
                      "default_reasoning_effort": "high"}},
    {"id": "latest", "fingerprint": "fp_2", "created": 1, "object": "model",
     "owned_by": "xai", "version": "1.0", "input_modalities": ["text", "image"],
     "output_modalities": ["text"], "prompt_text_token_price": 1,
     "cached_prompt_text_token_price": 1, "prompt_image_token_price": 1,
     "completion_text_token_price": 1, "search_price": 0,
     "prompt_text_token_price_long_context": 0,
     "cached_prompt_text_token_price_long_context": 0,
     "completion_text_token_price_long_context": 0, "long_context_threshold": 0,
     "aliases": ["grok-4.3-latest"]},
]}

_XAI_MODELS = {"object": "list", "data": [
    {"id": "latest", "aliases": [], "context_length": 131_072, "created": 1,
     "object": "model", "owned_by": "xai"},
    {"id": "grok-420-reasoning", "aliases": [], "context_length": 256_000,
     "created": 1, "object": "model", "owned_by": "xai",
     "capabilities": {"reasoning_effort": ["low", "medium", "high", "xhigh"],
                      "default_reasoning_effort": "high"}},
    {"id": "grok-imagine-image", "aliases": [], "context_length": 1024,
     "created": 1, "object": "model", "owned_by": "xai"},
]}


def _xai_by_id():
    return {m.model_id: m for m in xai_adapter.map_models(_XAI_LANGUAGE, _XAI_MODELS)}


def test_xai_context_length_and_reasoning_levels_are_mapped():
    m = _xai_by_id()["grok-420-reasoning"]
    assert m.axes["context_window"] == 256_000
    assert m.axes["effort_tiers"] == ["low", "medium", "high", "xhigh"]


def test_xai_search_price_is_a_price_not_a_search_flag():
    for m in _xai_by_id().values():
        assert "native_search" not in m.axes
        assert "search_via_responses_api" not in m.axes


def test_xai_undocumented_axes_stay_omitted():
    m = _xai_by_id()["grok-420-reasoning"]
    for axis in ("max_output_tokens", "tool_calling", "thinking_supported",
                 "effort_supported", "thinking_level_default"):
        assert axis not in m.axes, axis


def test_xai_vision_and_aliases_come_from_the_language_list():
    by_id = _xai_by_id()
    assert by_id["latest"].axes.get("vision") is True
    assert by_id["latest"].aliases == ("grok-4.3-latest",)
    assert "grok-imagine-image" not in by_id   # image generation, not a chat model


def test_xai_without_the_models_list_keeps_what_the_language_list_says():
    by_id = {m.model_id: m for m in xai_adapter.map_models(_XAI_LANGUAGE)}
    assert "context_window" not in by_id["grok-420-reasoning"].axes
    assert by_id["grok-420-reasoning"].axes["effort_tiers"] == ["low", "medium", "high", "xhigh"]


def test_xai_null_context_length_adds_nothing():
    models = {"data": [{"id": "latest", "context_length": None}]}
    by_id = {m.model_id: m for m in xai_adapter.map_models(_XAI_LANGUAGE, models)}
    assert "context_window" not in by_id["latest"].axes


# ===========================================================================
# 3. The live list never drops the model the person picked
# ===========================================================================

def _listing(provider, records, adapters):
    from server.engine_rebuild.capabilities.roster_listing import list_live_models
    return asyncio.run(list_live_models(provider, records, adapters=adapters))


def _fake_adapter(models):
    async def discover(_key, _base=""):
        return list(models)
    return discover


def _failing_adapter():
    async def discover(_key, _base=""):
        raise httpx.ConnectError("down")
    return discover


def test_a_picked_model_missing_from_the_live_list_stays_marked():
    from server.engine_rebuild.capabilities.adapters import DiscoveredModel
    records = [{"provider": "anthropic", "model": "claude-opus-4-1", "api_key": "k"}]
    out = _listing("anthropic", records,
                   {"anthropic": _fake_adapter([DiscoveredModel("claude-opus-5-5")])})
    by_id = {m["model_id"]: m for m in out["models"]}
    assert "claude-opus-4-1" in by_id
    assert by_id["claude-opus-4-1"]["sources"] == ["not in Anthropic's list today"]
    assert by_id["claude-opus-5-5"]["sources"] == ["from Anthropic"]


def test_negative_no_mark_when_the_provider_could_not_be_asked():
    records = [{"provider": "anthropic", "model": "claude-opus-4-1", "api_key": "k"}]
    out = _listing("anthropic", records, {"anthropic": _failing_adapter()})
    assert out["models"] == []


def test_a_picked_xai_alias_counts_as_listed():
    from server.engine_rebuild.capabilities.adapters import DiscoveredModel
    records = [{"provider": "xai", "model": "grok-4.3-latest", "api_key": "k"}]
    out = _listing("xai", records, {"xai": _fake_adapter(
        [DiscoveredModel("latest", aliases=("grok-4.3-latest",))])})
    assert [m["model_id"] for m in out["models"]] == ["latest"]


def test_a_model_we_do_not_know_is_offered_with_only_its_documented_axes(tmp_path):
    models = anthropic_adapter.map_models({"data": [_anthropic_entry("claude-zeta-1")]})
    out = _listing("anthropic", [{"provider": "anthropic", "model": "", "api_key": "k"}],
                   {"anthropic": _fake_adapter(models)})
    assert [m["model_id"] for m in out["models"]] == ["claude-zeta-1"]
    documented = {"context_window", "max_output_tokens", "thinking_supported",
                  "thinking_adaptive", "effort_supported", "effort_tiers", "vision",
                  "pdf_input", "structured_outputs"}
    assert set(models[0].axes) <= documented


# ===========================================================================
# 4. Self-healing: a 400 that names a field is retried once without it
# ===========================================================================

@pytest.fixture(autouse=True)
def _fresh_state():
    from server.engine_rebuild import cache_header_latch
    from server.engine_rebuild import request_self_heal
    request_self_heal.reset_self_heal_memory()
    cache_header_latch.reset_header_latch()
    yield
    request_self_heal.reset_self_heal_memory()
    cache_header_latch.reset_header_latch()


def _anthropic_400(message: str) -> anthropic.BadRequestError:
    body = {"type": "error",
            "error": {"type": "invalid_request_error", "message": message},
            "request_id": "req_test"}
    response = httpx.Response(
        400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"),
        json=body)
    return anthropic.BadRequestError(message, response=response, body=body)


class _FakeStream:
    def __init__(self, exc):
        self._exc = exc

    async def __aenter__(self):
        if self._exc is not None:
            raise self._exc
        return self

    async def __aexit__(self, *_a):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _FakeAnthropic:
    """Records every request's params; answers with the queued errors, then OK."""

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls: list[dict] = []
        self.messages = self

    def stream(self, **params):
        self.calls.append(copy.deepcopy(params))
        return _FakeStream(self.errors.pop(0) if self.errors else None)


def _claude_ctx(model_id: str = "claude-opus-5-5"):
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel.HIGH,
        session_id="modelsense-test",
        api_key="stub-key",
    )


def _run_anthropic(monkeypatch, errors, ctx=None):
    from server.engine_rebuild import anthropic_stream
    fake = _FakeAnthropic(errors)
    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic",
                        lambda **_kw: fake)
    events, raised = [], None

    async def run():
        async for ev in anthropic_stream.stream_anthropic(ctx or _claude_ctx()):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 -- the test inspects it
        raised = exc
    return fake, events, raised


def _notices(events):
    from server.engine_rebuild.stream_events import ModelNotice
    return [e for e in events if isinstance(e, ModelNotice)]


def test_anthropic_named_field_is_dropped_retried_once_and_remembered(monkeypatch):
    fake, events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    assert raised is None
    assert len(fake.calls) == 2
    assert "output_config" in fake.calls[0]
    assert "output_config" not in fake.calls[1]
    [notice] = _notices(events)
    assert "an output setting" in notice.text and "HyperRelay" in notice.text
    assert "output_config" not in notice.text        # plain words (attempt 4, fix 6)
    assert notice.text.isascii() and "\n" not in notice.text

    # remembered: the next request for this model leaves it off up front
    fake2, events2, raised2 = _run_anthropic(monkeypatch, [])
    assert raised2 is None
    assert len(fake2.calls) == 1 and "output_config" not in fake2.calls[0]
    assert _notices(events2) == []


def test_negative_a_400_naming_no_field_is_not_retried(monkeypatch):
    from server.engine_rebuild.stream_events import TurnError
    fake, events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("adaptive thinking is not supported on this model")])
    assert isinstance(raised, TurnError) and raised.code == "bad_request"
    assert len(fake.calls) == 1
    assert _notices(events) == []


def test_negative_retried_exactly_once(monkeypatch):
    from server.engine_rebuild.stream_events import TurnError
    fake, _events, raised = _run_anthropic(monkeypatch, [
        _anthropic_400("output_config: Extra inputs are not permitted"),
        _anthropic_400("thinking.display: Extra inputs are not permitted"),
    ])
    assert isinstance(raised, TurnError)
    assert len(fake.calls) == 2


def test_negative_a_field_carrying_the_conversation_is_never_dropped(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400(
        "messages.1.content.0: thinking blocks cannot be modified")])
    assert raised is not None and len(fake.calls) == 1


def test_a_nested_field_named_bare_is_found_and_only_it_dropped(monkeypatch):
    fake, _events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400("block_binding: Extra inputs are not permitted")])
    assert raised is None
    assert "block_binding" in fake.calls[0]["thinking"]
    assert "block_binding" not in fake.calls[1]["thinking"]
    assert fake.calls[1]["thinking"]["type"] == "adaptive"


def test_a_named_value_of_a_type_field_drops_the_object_it_types(monkeypatch):
    fake, _events, raised = _run_anthropic(monkeypatch, [_anthropic_400(
        '"thinking.type.adaptive" is not supported for this model. Use '
        '"output_config.effort" instead.')])
    assert raised is None
    assert "thinking" in fake.calls[0] and "thinking" not in fake.calls[1]
    assert "output_config" in fake.calls[1]


def test_a_named_beta_header_is_left_off(monkeypatch):
    header = "thinking-display-updates-2026-08-18"
    fake, events, raised = _run_anthropic(monkeypatch, [_anthropic_400(
        f"Unexpected value(s) `{header}` for the `anthropic-beta` header.")])
    assert raised is None
    assert header in fake.calls[0]["extra_headers"]["anthropic-beta"]
    assert header not in json.dumps(fake.calls[1].get("extra_headers", {}))
    assert len(_notices(events)) == 1


def test_a_new_choice_the_remembered_drop_removes_is_told_to_the_user(monkeypatch):
    # modelsense-floor, plan "Astra review amendment": a field the USER chose
    # (effort here) is never removed without telling them -- a later request
    # carrying a DIFFERENT value than the one they were told about says so.
    import dataclasses
    from server.engine_rebuild.effort_system import EffortLevel
    _run_anthropic(monkeypatch, [_anthropic_400(
        "output_config: Extra inputs are not permitted")])        # told once
    same, events_same, _r = _run_anthropic(monkeypatch, [])
    assert "output_config" not in same.calls[0]
    assert _notices(events_same) == [], "the same value was already told"
    medium = dataclasses.replace(_claude_ctx(), effort_level=EffortLevel.MEDIUM)
    fake, events, raised = _run_anthropic(monkeypatch, [], ctx=medium)
    assert raised is None and len(fake.calls) == 1
    assert "output_config" not in fake.calls[0]
    [notice] = _notices(events)
    assert "an output setting" in notice.text and "earlier" in notice.text
    assert notice.text.isascii() and "\n" not in notice.text
    # told once per new value, not on every message
    _f, events_again, _r = _run_anthropic(monkeypatch, [], ctx=medium)
    assert _notices(events_again) == []


def test_negative_a_remembered_drop_with_nothing_to_remove_says_nothing(monkeypatch):
    import dataclasses
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    _run_anthropic(monkeypatch, [_anthropic_400(
        "thinking: Extra inputs are not permitted")])
    off = dataclasses.replace(_claude_ctx(),
                              thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED))
    fake, events, _r = _run_anthropic(monkeypatch, [], ctx=off)
    assert "thinking" not in fake.calls[0]
    assert _notices(events) == []


def test_memory_is_per_model(monkeypatch):
    _run_anthropic(monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    fake, _e, _r = _run_anthropic(monkeypatch, [], ctx=_claude_ctx("claude-fable-5-1"))
    assert "output_config" in fake.calls[0]


# ---- OpenAI (Responses) --------------------------------------------------

class _Resp:
    def __init__(self, status, body: bytes, lines=()):
        self.status_code = status
        self._body = body
        self._lines = list(lines)

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _RespCM:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *_a):
        return False


def _fake_httpx(answers, calls):
    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        def stream(self, _method, _url, json=None, headers=None):
            calls.append(copy.deepcopy(json))
            return _RespCM(answers.pop(0))
    return _Client


_OK_SSE = [
    'data: {"type": "response.output_text.delta", "delta": "ok"}',
    'data: {"type": "response.completed", "response": {"usage": {"input_tokens": 1, "output_tokens": 1}}}',
    "data: [DONE]",
]


def _openai_400(param):
    return json.dumps({"error": {
        "message": f"Unknown parameter: '{param}'." if param else "Bad request.",
        "type": "invalid_request_error", "param": param,
        "code": "unknown_parameter" if param else None}}).encode()


def _responses_ctx(model_id="gpt-5.2"):
    import dataclasses
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    cfg = get_model_config(model_id)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=dataclasses.replace(cfg),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        api_key="stub-key",
    )


def _run_responses(monkeypatch, answers, ctx=None):
    from server.engine_rebuild import responses_stream
    calls: list[dict] = []
    monkeypatch.setattr(responses_stream.httpx, "AsyncClient", _fake_httpx(answers, calls))
    events, raised = [], None

    async def run():
        async for ev in responses_stream.stream_responses(ctx or _responses_ctx()):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001
        raised = exc
    return calls, events, raised


def test_openai_error_param_is_dropped_retried_once_and_remembered(monkeypatch):
    calls, events, raised = _run_responses(monkeypatch, [
        _Resp(400, _openai_400("max_output_tokens")), _Resp(200, b"", _OK_SSE)])
    assert raised is None
    assert "max_output_tokens" in calls[0] and "max_output_tokens" not in calls[1]
    assert len(_notices(events)) == 1
    calls2, _e2, _r2 = _run_responses(monkeypatch, [_Resp(200, b"", _OK_SSE)])
    assert len(calls2) == 1 and "max_output_tokens" not in calls2[0]


def test_negative_openai_400_without_a_param_is_not_retried(monkeypatch):
    calls, events, raised = _run_responses(monkeypatch, [_Resp(400, _openai_400(None))])
    assert raised is not None and len(calls) == 1
    assert _notices(events) == []


def test_negative_xai_on_the_responses_wire_is_not_guessed_at(monkeypatch):
    calls, _events, raised = _run_responses(
        monkeypatch, [_Resp(400, _openai_400("max_output_tokens"))],
        ctx=_responses_ctx("grok-4"))
    assert raised is not None and len(calls) == 1


# ===========================================================================
# 5. The notice reaches the person: one event, one plain line
# ===========================================================================

def test_the_notice_is_a_registered_wire_event():
    from server.engine_rebuild.sse_format import format_sse_event
    from server.engine_rebuild.stream_events import ModelNotice
    frame = format_sse_event(ModelNotice(text="A plain line."))
    assert frame.startswith("event: model_notice")
    data = [ln for ln in frame.splitlines() if ln.startswith("data: ")][0]
    assert json.loads(data[len("data: "):]) == {"text": "A plain line."}


def test_turn_handler_forwards_the_notice():
    from server.engine_rebuild.stream_events import ModelNotice, TextDelta
    from server.engine_rebuild.turn_handler import stream_turn

    async def fake_stream(_ctx):
        yield ModelNotice(text="n")
        yield TextDelta(text="t")

    async def run():
        return [ev async for ev in stream_turn(_claude_ctx(), fake_stream)]
    events = asyncio.run(run())
    assert any(isinstance(e, ModelNotice) for e in events)


def test_the_page_shows_the_notice_as_a_toast():
    client = Path("js/services/rebuild_stream_client.js").read_text(encoding="utf-8")
    ctrl = Path("js/features/streaming/stream-controller.js").read_text(encoding="utf-8")
    assert "case 'model_notice':" in client and "onModelNotice" in client
    assert "onModelNotice" in ctrl and "showToast" in ctrl


# ===========================================================================
# 6. Addendum 1/2(5): the interleaved-thinking header gates on thinking_adaptive
# ===========================================================================

INTERLEAVED = "interleaved-thinking-2025-05-14"


def _headers_for(model_id: str) -> str:
    from server.engine_rebuild.anthropic_stream import _build_request_params
    params = _build_request_params(_claude_ctx(model_id))
    return (params.get("extra_headers") or {}).get("anthropic-beta", "")


@pytest.mark.parametrize("model_id", ["claude-opus-5-5", "claude-fable-5-1", "claude-opus-5"])
def test_adaptive_models_get_no_interleaved_header(model_id):
    from server.engine_rebuild.model_router import get_model_config
    assert get_model_config(model_id).thinking_adaptive is True
    assert INTERLEAVED not in _headers_for(model_id)


def test_adaptive_gate_reads_the_axis_not_the_id():
    from server.engine_rebuild.api_headers import HeaderContext, assemble_beta_headers
    new = HeaderContext(model="claude-newfamily-1", provider="anthropic",
                        has_thinking=True, thinking_adaptive=True)
    assert INTERLEAVED not in assemble_beta_headers(new)


@pytest.mark.parametrize("model_id", ["claude-opus-4", "claude-sonnet-4"])
def test_negative_enabled_only_models_still_get_the_header(model_id):
    from server.engine_rebuild.api_headers import HeaderContext, assemble_beta_headers
    from server.engine_rebuild.model_router import get_model_config
    cfg = get_model_config(model_id)
    assert cfg.thinking_adaptive is False
    ctx = HeaderContext(model=model_id, provider="anthropic", has_thinking=True,
                        thinking_adaptive=cfg.thinking_adaptive)
    assert INTERLEAVED in assemble_beta_headers(ctx)


# ===========================================================================
# 7. modelsense-floor: the bytes on the wire for an unknown model carry no
#    field it never declared -- every provider, with the person asking for
#    HIGH effort -- while the known neighbour keeps its fields (the control).
#    reasonday-a: on a route that states the provider's reasoning knob, an
#    unknown model is sent THAT knob (tests/test_reasonday_routes.py); these
#    tests hold the floor's wire with the knob removed (``no_route_knob``),
#    which is what a no-knob route sends.
# ===========================================================================

def _wire_ctx(model_id: str, provider: str):
    import dataclasses
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import Provider, get_model_config
    from server.engine_rebuild.thinking_config import resolve_thinking_config
    from server.engine_rebuild.turn_handler import TurnContext
    cfg = get_model_config(model_id)
    if provider == "ollama":                 # what the parser does for a local class
        cfg = dataclasses.replace(cfg, provider=Provider.OLLAMA)
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=cfg,
        thinking_spec=resolve_thinking_config(model_id, provider),
        effort_level=EffortLevel.HIGH,
        session_id="modelsense-floor",
        api_key="stub-key",
    )


def test_wire_anthropic_unknown_sends_no_thinking_effort_or_beta(no_route_knob):
    from server.engine_rebuild.anthropic_stream import _build_request_params
    new = _build_request_params(_wire_ctx("claude-newfamily-1", "anthropic"))
    for key in ("thinking", "output_config", "extra_headers"):
        assert key not in new, key
    # required on this wire: an unknown limit gets the reasoning floor, never
    # the 4096 safe floor (attempt 2, addendum item 4)
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    assert new["max_tokens"] == REASONING_OUTPUT_FLOOR
    known = _build_request_params(_wire_ctx("claude-opus-5-5", "anthropic"))
    assert "thinking" in known and known["output_config"]["effort"] == "high"
    assert "anthropic-beta" in known["extra_headers"]


def test_wire_google_unknown_sends_no_thinking_config(no_route_knob):
    from server.engine_rebuild.google_stream import _build_request_params
    new = _build_request_params(_wire_ctx("gemini-9-ultra", "google"))
    assert getattr(new["config"], "thinking_config", None) is None
    known = _build_request_params(_wire_ctx("gemini-3.5-flash", "google"))
    assert getattr(known["config"], "thinking_config", None) is not None


def test_wire_vertex_unknown_sends_no_thinking_config(no_route_knob):
    from server.engine_rebuild.vertex_stream import serialize_request_body
    new = json.loads(serialize_request_body(
        _wire_ctx("publishers/google/models/gemini-9-ultra", "vertex")))
    assert "thinkingConfig" not in new["generationConfig"]
    known = json.loads(serialize_request_body(
        _wire_ctx("publishers/google/models/gemini-3.5-flash", "vertex")))
    assert "thinkingConfig" in known["generationConfig"]


def test_wire_openai_responses_unknown_sends_no_reasoning(no_route_knob):
    from server.engine_rebuild.responses_stream import _build_responses_payload
    new = _build_responses_payload(_wire_ctx("gpt-5.3", "openai"))
    assert "reasoning" not in new
    assert "max_output_tokens" not in new      # unknown limit: provider default
    known = _build_responses_payload(_wire_ctx("gpt-5.2", "openai"))
    assert known["reasoning"]["effort"] == "high"


def test_wire_openai_chat_unknown_sends_no_reasoning_effort(no_route_knob):
    from server.engine_rebuild.openai_stream import _build_payload
    new = _build_payload(_wire_ctx("gpt-5.3", "openai"))
    assert "reasoning_effort" not in new
    known = _build_payload(_wire_ctx("gpt-5.2", "openai"))
    assert known["reasoning_effort"] == "high"


def test_wire_xai_unknown_sends_no_reasoning_effort():
    from server.engine_rebuild.xai_stream import _build_payload
    new = _build_payload(_wire_ctx("grok-newline-9", "xai"))
    assert "reasoning_effort" not in new
    assert "max_tokens" not in new             # unknown limit: provider default
    # a row that lists levels gets one (attempt 3, item 5: grok-3-mini's row
    # lists none, so the stand-in is a row with listed levels)
    import dataclasses
    listed = _wire_ctx("grok-newline-9", "xai")
    listed = dataclasses.replace(listed, model_config=_xai_cfg("grok-newline-9", tiers=("low", "high")))
    assert _build_payload(listed)["reasoning_effort"] == "high"


def test_wire_deepseek_unknown_sends_no_output_cap_and_a_known_one_its_own():
    from server.engine_rebuild.deepseek_stream import _build_payload
    new = _build_payload(_wire_ctx("deepseek-v9", "deepseek"))
    assert "max_tokens" not in new             # unknown limit: provider default
    known = _build_payload(_wire_ctx("deepseek-chat", "deepseek"))
    assert known["max_tokens"] == match_family(
        load_manifest(), "deepseek-chat").axes["max_output_tokens"]


def test_wire_local_model_named_like_a_cloud_family_sends_no_reasoning():
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.openai_stream import _build_payload
    new = _build_payload(_wire_ctx("gpt-oss:20b", "ollama"))
    assert "reasoning_effort" not in new
    cap = new.get("max_completion_tokens", new.get("max_tokens"))
    assert cap == REASONING_OUTPUT_FLOOR       # a local server needs a number


# ===========================================================================
# 8. modelsense-floor attempt 2 (dispatch addendum 1): the review fixes.
# ===========================================================================

# ---- 8.1 Anthropic effort is gated by the resolved profile, never the name --

# Ids that HIT the old name prefixes (claude-opus-4 / claude-sonnet-4) but have
# no row of their own: before the fix they were sent output_config.effort.
# With the route's knob removed (``no_route_knob``) the name alone sends
# nothing; with it, they get the PROVIDER's knob (reasonday-a), not the name's.
_OLD_PREFIX_UNKNOWN = ["claude-opus-4-1", "claude-sonnet-4-9", "claude-opus-4-99"]


@pytest.mark.parametrize("model_id", _OLD_PREFIX_UNKNOWN)
def test_wire_anthropic_unknown_on_an_old_effort_prefix_sends_no_effort(model_id, no_route_knob):
    from server.engine_rebuild.anthropic_stream import _build_request_params
    from server.engine_rebuild.effort_system import EffortLevel, get_effort_config
    from server.engine_rebuild.model_router import get_model_config
    assert not match_family(load_manifest(), model_id).same_model
    new = _build_request_params(_wire_ctx(model_id, "anthropic"))
    assert "output_config" not in new and "thinking" not in new, model_id
    assert get_effort_config(EffortLevel.HIGH, model_id, get_model_config(model_id)) == {}
    assert get_effort_config(EffortLevel.HIGH, model_id) == {}


@pytest.mark.parametrize("model_id", ["claude-opus-4-6", "claude-sonnet-4-6",
                                      "claude-opus-4-5-20251101", "claude-opus-5-5"])
def test_negative_a_known_effort_model_still_gets_output_config(model_id):
    from server.engine_rebuild.anthropic_stream import _build_request_params
    known = _build_request_params(_wire_ctx(model_id, "anthropic"))
    assert known["output_config"] == {"effort": "high"}, model_id


# ---- 8.2 the cache floor comes from resolve(), not the longest prefix ------

@pytest.mark.parametrize("model_id,neighbour", [
    # newmodels N1: claude-opus-5-5-v2 is now ASSUMED from claude-opus-5-5;
    # an older release (prefix-near the newest row) still gets the floor
    ("claude-opus-4-9", "claude-opus-5-5"),
    ("claude-haiku-4-5-v2", "claude-haiku-4-5"),   # longest prefix said 4096
])
def test_cache_floor_of_an_unknown_model_is_the_floor_not_the_neighbours(model_id, neighbour):
    from server.engine_rebuild.cache_policy import resolve_cache_min_tokens
    assert resolve_cache_min_tokens(neighbour) != _floor_value("cache_min_tokens")
    assert resolve_cache_min_tokens(model_id) == _floor_value("cache_min_tokens")


@pytest.mark.parametrize("model_id,value", [
    ("claude-opus-5-5", 512), ("claude-opus-5-5-20260601", 512),
    ("claude-haiku-4-5", 4096), ("CLAUDE-OPUS-5-5", 512),
])
def test_negative_a_known_model_and_its_snapshot_keep_their_cache_floor(model_id, value):
    from server.engine_rebuild.cache_policy import resolve_cache_min_tokens
    assert resolve_cache_min_tokens(model_id) == value


def test_the_cache_floor_ignores_a_users_declaration(monkeypatch):
    # the documented property of resolve_cache_min_tokens survives the rewrite:
    # the floor is a physical constant of the provider, not a user preference,
    # so the record resolve() sees carries no capability_overrides
    from server.engine_rebuild import cache_policy
    from server.engine_rebuild.capabilities import resolver
    seen = []
    real = resolver.resolve

    def spy(model_id, record, **kw):
        seen.append(record)
        return real(model_id, record, **kw)
    monkeypatch.setattr(resolver, "resolve", spy)
    assert cache_policy.resolve_cache_min_tokens("claude-opus-5-5") == 512
    assert seen and all(not (r or {}).get("capability_overrides") for r in seen)


# ---- 8.3 no step back for a model the IDE offers ----------------------------

# An offered id with no findable vendor source stays at the floor, with the
# reason. Empty since attempt 3: grok-3-mini-beta / grok-3-mini-fast are not
# on docs.x.ai's model list (read 2026-09-27), so the picker no longer offers
# them (_RETIRED_FROM_THE_PICKER).
_OFFERED_AT_THE_FLOOR: dict[str, str] = {}
_RETIRED_FROM_THE_PICKER = {
    "grok-3-mini-beta": "not on docs.x.ai/docs/models, read 2026-09-27",
    "grok-3-mini-fast": "not on docs.x.ai/docs/models, read 2026-09-27",
    "gemini-2.0-flash-exp": "gemini-2.0-flash shut down 2026-06-01 (ai.google.dev/gemini-api/docs/deprecations)",
    # platform.claude.com/docs/en/about-claude/model-deprecations, read 2026-09-27
    "claude-sonnet-4-20250514": "retired 2026-06-15 (Anthropic model deprecations page)",
    "claude-opus-4-1": "retired 2026-08-05 (Anthropic model deprecations page)",
    "claude-opus-4-1-20250805": "retired 2026-08-05 (Anthropic model deprecations page)",
    # attempt 4 (addendum 3, fix 7)
    "gemini-3-pro-preview": "shut down 2026-03-09 (ai.google.dev/gemini-api/docs/deprecations)",
    "grok-3-mini": "no grok-3 model on docs.x.ai/docs/models, read 2026-09-27",
}
# Ids the dispatch names as offered (the live model lists put them in the picker).
_NAMED_OFFERED = ["gpt-5-mini", "gpt-4.1-mini", "gpt-5.5", "grok-4.5",
                  "grok-code-fast-1"]


def _offered_ids() -> list[str]:
    import re
    from server.engine_rebuild.agent_capabilities import known_models
    roster = Path("js/services/agent-roster.js").read_text(encoding="utf-8")
    presets = roster[roster.index("const AI_PRESETS"):roster.index("window.AI_PRESETS")]
    ids = re.findall(r"provider: '(?!claude_code)[a-z]+', model: '([^']+)'", presets)
    cc = Path("js/components/claude-code-controls.js").read_text(encoding="utf-8")
    ids += re.findall(r"value: '(claude-[^']+)'", cc)
    for prov in ("anthropic", "google", "vertex", "openai", "deepseek", "xai"):
        ids += [m["model_id"] for m in known_models(prov, relay_dir=NO_LIVE_CACHE)]
    ids += _NAMED_OFFERED
    # the models a brand-new install writes (attempt 3, addendum 2 BLOCKING 1)
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ids += [m for m in _first_run_models(Path(tmp)).values() if "/" not in m]
    assert len(ids) > 30, "the census would pass vacuously"
    return list(dict.fromkeys(ids))


def test_every_model_the_ide_offers_has_its_own_row_or_a_listed_reason():
    missing = []
    for model_id in _offered_ids():
        bare = model_id.split("/")[-1]
        if match_family(load_manifest(), bare).same_model:
            assert bare not in _OFFERED_AT_THE_FLOOR, f"{bare} has a row now: unlist it"
        elif bare not in _OFFERED_AT_THE_FLOOR:
            missing.append(bare)
    assert not missing, f"offered with no row of their own and no listed reason: {missing}"


@pytest.mark.parametrize("model_id", ["gpt-5-mini", "gpt-4.1-mini", "gpt-5.5",
                                      "grok-4.5", "grok-code-fast-1"])
def test_each_new_offered_row_is_exact_and_cites_its_source(model_id):
    m = match_family(load_manifest(), model_id)
    assert m.exact, model_id
    note = load_manifest().entries[m.matched_key].get("note", "")
    assert "https://" in note and "2026-09-27" in note, model_id


@pytest.mark.parametrize("model_id,axes", [
    # platform.openai.com/docs/models/gpt-5.5, read 2026-09-27
    ("gpt-5.5", {"context_window": 1_050_000, "max_output_tokens": 128_000,
                 "tool_calling": True, "vision": True, "structured_outputs": True,
                 "thinking_supported": True,
                 "effort_tiers": ("none", "low", "medium", "high", "xhigh")}),
    # docs.x.ai model list, read 2026-09-27
    ("grok-4.5", {"context_window": 500_000, "tool_calling": True, "vision": True,
                  "structured_outputs": True, "thinking_supported": True,
                  "effort_tiers": ("low", "medium", "high", "xhigh")}),
    ("gpt-5-mini", {"context_window": 400_000, "max_output_tokens": 128_000,
                    "tool_calling": True, "vision": True, "thinking_supported": True}),
    ("gpt-4.1-mini", {"context_window": 1_047_576, "max_output_tokens": 32_768,
                      "tool_calling": True, "vision": True}),
    ("grok-code-fast-1", {"context_window": 256_000, "tool_calling": True,
                          "vision": True, "structured_outputs": True}),
])
def test_the_new_rows_carry_the_vendors_values(model_id, axes):
    p = _resolve(model_id)
    for axis, want in axes.items():
        assert getattr(p, axis) == want, (model_id, axis)
        assert p.provenance[axis] is Layer.MANIFEST, (model_id, axis)


@pytest.mark.parametrize("model_id,search", [
    # Before attempt 2 these ids matched a neighbour's row (grok-4 / gpt-4.1 /
    # gpt-5) and offered web search; their own rows must not take it away.
    ("grok-4.5", True), ("grok-code-fast-1", True), ("gpt-4.1-mini", True),
    ("gpt-5.5", True), ("gpt-5-mini", True),
    # Negative control: a gpt-5 id the repo's search record excludes stays off.
    ("gpt-5-search-api", False),
])
def test_no_offered_model_loses_web_search_it_had(model_id, search):
    from server.engine_rebuild.agent_capabilities import model_supports_web_search
    from server.engine_rebuild.model_router import detect_provider
    assert _resolve(model_id).native_search is search, model_id
    record = {"provider": detect_provider(model_id).value, "model": model_id}
    assert model_supports_web_search(model_id, record) is search, model_id


def _xai_route_payloads(monkeypatch, ctx):
    """Send *ctx* through the real dispatch; return [(bridge, payload)] for the
    xAI bridge that actually ran, the payload built by that bridge's builder."""
    from server.engine_rebuild import api_client, responses_stream, xai_stream
    from server.engine_rebuild.stream_events import TextDelta
    ran = []

    def recorder(name, builder):
        async def fake(context):
            ran.append((name, builder(context)))
            yield TextDelta(text="ok")
        return fake
    monkeypatch.setattr(responses_stream, "stream_responses",
                        recorder("responses", responses_stream._build_responses_payload))
    monkeypatch.setattr(xai_stream, "stream_xai", recorder("xai", xai_stream._build_payload))

    async def run():
        return [ev async for ev in api_client.stream_api_call(ctx)]
    asyncio.run(run())
    return ran


def test_an_offered_model_is_never_sent_a_reasoning_field_its_row_lacks(monkeypatch):
    # grok-code-fast-1: the vendor lists no reasoning-effort options for it, so
    # no reasoning field goes on the wire even when HIGH is asked. Its row offers
    # web search, so the dispatch sends it on the RESPONSES route (attempt 3,
    # item 11: the old test read the chat-completions payload it never takes).
    ran = _xai_route_payloads(monkeypatch, _picked(_wire_ctx("grok-code-fast-1", "xai")))
    assert [name for name, _p in ran] == ["responses"]
    payload = ran[0][1]
    assert "reasoning" not in payload and "reasoning_effort" not in payload, payload.keys()


def test_negative_a_model_without_search_takes_the_chat_route(monkeypatch):
    # The route assertion above is not vacuous: grok-3 has no search, so it
    # takes the chat-completions bridge, and its row lists no level either.
    ran = _xai_route_payloads(monkeypatch, _picked(_wire_ctx("grok-3", "xai")))
    assert [name for name, _p in ran] == ["xai"]
    assert "reasoning_effort" not in ran[0][1]


# ---- 8.4 the floor never starves a model of answer room ---------------------

def _cap_of(payload: dict, *keys: str):
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def _unknown_cap_ok(cap) -> bool:
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    return cap is None or cap >= REASONING_OUTPUT_FLOOR


def test_an_unknown_output_limit_is_marked_unknown_and_a_known_one_known():
    from server.engine_rebuild.model_router import get_model_config
    assert get_model_config("claude-newfamily-1").max_output_known is False
    assert get_model_config("grok-4.5").max_output_known is False   # vendor gives none
    assert get_model_config("claude-opus-5-5").max_output_known is True
    assert get_model_config("gpt-5.5").max_output_known is True


@pytest.mark.parametrize("model_id", ["claude-newfamily-1", "claude-opus-4-1"])
def test_wire_anthropic_unknown_limit_is_never_a_small_cap(model_id):
    from server.engine_rebuild.anthropic_stream import _build_request_params
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    # the Messages API requires max_tokens, so an unknown limit gets the floor
    got = _build_request_params(_wire_ctx(model_id, "anthropic"))["max_tokens"]
    assert got == REASONING_OUTPUT_FLOOR


def test_wire_every_other_bridge_omits_an_unknown_limit_or_floors_it():
    from server.engine_rebuild.deepseek_stream import _build_payload as ds
    from server.engine_rebuild.google_stream import _build_request_params as gg
    from server.engine_rebuild.openai_stream import _build_payload as oa
    from server.engine_rebuild.responses_stream import _build_responses_payload as rs
    from server.engine_rebuild.vertex_stream import serialize_request_body as vx
    from server.engine_rebuild.xai_stream import _build_payload as xa
    vertex = json.loads(vx(_wire_ctx("publishers/google/models/gemini-9-ultra", "vertex")))
    caps = {
        "responses gpt-5.3": _cap_of(rs(_wire_ctx("gpt-5.3", "openai")), "max_output_tokens"),
        "chat gpt-5.3": _cap_of(oa(_wire_ctx("gpt-5.3", "openai")),
                                "max_completion_tokens", "max_tokens"),
        "xai grok-4.5": _cap_of(xa(_wire_ctx("grok-4.5", "xai")), "max_tokens"),
        "xai grok-newline-9": _cap_of(xa(_wire_ctx("grok-newline-9", "xai")), "max_tokens"),
        "deepseek-v9": _cap_of(ds(_wire_ctx("deepseek-v9", "deepseek")), "max_tokens"),
        "google": getattr(gg(_wire_ctx("gemini-9-ultra", "google"))["config"],
                          "max_output_tokens", None),
        "vertex": vertex["generationConfig"].get("maxOutputTokens"),
    }
    bad = {k: v for k, v in caps.items() if not _unknown_cap_ok(v)}
    assert not bad, bad


def test_wire_a_local_model_with_an_unknown_limit_gets_the_reasoning_floor():
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.openai_stream import _build_payload
    new = _build_payload(_wire_ctx("gpt-oss:20b", "ollama"))
    assert _cap_of(new, "max_completion_tokens", "max_tokens") == REASONING_OUTPUT_FLOOR


def test_negative_a_known_limit_is_sent_verbatim():
    from server.engine_rebuild.responses_stream import _build_responses_payload
    from server.engine_rebuild.xai_stream import _build_payload
    assert _build_responses_payload(_wire_ctx("gpt-5.5", "openai"))["max_output_tokens"] == 128_000
    assert _build_responses_payload(_wire_ctx("gpt-5.2", "openai"))["max_output_tokens"] == 16_384
    assert _build_payload(_wire_ctx("grok-4", "xai"))["max_tokens"] == 8_192


def test_a_persons_own_longest_reply_is_sent_for_an_unknown_limit():
    import dataclasses
    from server.engine_rebuild.model_router import request_output_cap
    ctx = _wire_ctx("gpt-5.3", "openai")
    assert request_output_cap(ctx.model_config) is None
    chosen = dataclasses.replace(ctx.model_config, max_output_tokens=20_000,
                                 max_output_known=True)
    assert request_output_cap(chosen) == 20_000


# ---- 8.5 a level the person chose that the request does not carry is shown --
# (attempt 3, addendum 2 item 4: decided by the WIRE, plain wording)

@pytest.mark.parametrize("raw,params,want", [
    ("", {"reasoning_effort": "high"}, "high"),       # saved on the agent
    ("Medium", None, "medium"),                        # sent with the message
    ("low", {"reasoning_effort": "high"}, "low"),      # the message wins
    ("", {"reasoning_effort": "none"}, ""),            # nothing picked
    ("", {"reasoning_effort": "regular"}, ""),         # the roster off word
    ("", None, ""),
])
def test_picked_level_reads_the_message_then_the_saved_knob(raw, params, want):
    from server.engine_rebuild.reasoning_notice import picked_level
    assert picked_level(raw, params) == want


def test_the_notice_words_name_no_setting_and_no_pick():
    from server.engine_rebuild.reasoning_notice import changed_text, unsent_text
    for text in (unsent_text(), changed_text("xhigh", "high")):
        assert text.isascii() and "\n" not in text
        for word in ("picked", "capability_overrides", "HYPERRELAY_", "effort_tiers", "_"):
            assert word not in text, (word, text)


def _run_dispatch(monkeypatch, ctx, times=1):
    """*times* model calls through the dispatch; each bridge builds its real
    request and taps it (section 10's _stub_bridges), the network is stubbed."""
    _stub_bridges(monkeypatch)
    return [_dispatch(ctx) for _ in range(times)]


def _wire_of(ctx):
    """What the bridge api_client picks for *ctx* would send, read the way the
    notice reads it: that bridge's own builder, then wire_reasoning."""
    from server.engine_rebuild import api_client, reasoning_notice as rn
    from server.engine_rebuild.model_router import Provider, model_web_search_capable
    p = ctx.model_config.provider
    if p in api_client._LOCAL_COMPAT_PROVIDERS:
        from server.engine_rebuild.openai_stream import _build_payload
        return rn.wire_reasoning(rn.WIRE_CHAT, _build_payload(ctx))
    if p is Provider.ANTHROPIC:
        from server.engine_rebuild.anthropic_stream import _build_request_params
        return rn.wire_reasoning(rn.WIRE_ANTHROPIC, _build_request_params(ctx))
    if p is Provider.GOOGLE:
        from server.engine_rebuild.google_stream import _build_request_params
        return rn.wire_reasoning(rn.WIRE_GOOGLE, _build_request_params(ctx))
    if p is Provider.VERTEX:
        from server.engine_rebuild.vertex_stream import serialize_request_body
        return rn.wire_reasoning(rn.WIRE_VERTEX, serialize_request_body(ctx))
    if p is Provider.DEEPSEEK:
        from server.engine_rebuild.deepseek_stream import _build_payload
        return rn.wire_reasoning(rn.WIRE_CHAT, _build_payload(ctx))
    if p is Provider.XAI and not model_web_search_capable(ctx.model_config.model_id, p):
        from server.engine_rebuild.xai_stream import _build_payload
        return rn.wire_reasoning(rn.WIRE_CHAT, _build_payload(ctx))
    from server.engine_rebuild.responses_stream import _build_responses_payload
    return rn.wire_reasoning(rn.WIRE_RESPONSES, _build_responses_payload(ctx))


@pytest.fixture
def _fresh_notices():
    from server.engine_rebuild.reasoning_notice import reset_reasoning_notice_memory
    reset_reasoning_notice_memory()
    yield
    reset_reasoning_notice_memory()


def _picked(ctx, word="high", key="req-1", chat=None):
    import dataclasses
    ctx = dataclasses.replace(ctx, model_config=dataclasses.replace(
        ctx.model_config, effort_picked=word, notice_key=key))
    return ctx if chat is None else dataclasses.replace(ctx, session_id=chat)


def test_the_dispatch_shows_the_unsent_level_once_per_chat(monkeypatch, _fresh_notices):
    import dataclasses
    from server.engine_rebuild.reasoning_notice import unsent_text
    ctx = _picked(_wire_ctx("fake-local-model", "ollama"))
    first, second = _run_dispatch(monkeypatch, ctx, times=2)
    assert [n.text for n in _notices(first)] == [unsent_text()]
    assert _notices(second) == []                         # told once per chat
    other = dataclasses.replace(ctx, session_id="another-chat")
    assert [n.text for n in _notices(_run_dispatch(monkeypatch, other)[0])] == [unsent_text()]


def test_a_request_with_no_chat_id_is_told_once_per_message_not_per_tool_step(
        monkeypatch, _fresh_notices):
    ctx = _picked(_wire_ctx("fake-local-model", "ollama"), chat="")
    steps = _run_dispatch(monkeypatch, ctx, times=3)     # one message, three model calls
    assert [len(_notices(s)) for s in steps] == [1, 0, 0]
    again = _picked(_wire_ctx("fake-local-model", "ollama"), key="req-2", chat="")
    assert len(_notices(_run_dispatch(monkeypatch, again)[0])) == 1   # the next message


@pytest.mark.parametrize("model_id,provider", [
    ("gpt-5.3", "openai"),               # no row: the Responses path sends no level
    ("grok-4.5", "xai"),                 # the Responses route sends xAI no level
    ("deepseek-reasoner", "deepseek"),   # reasons, but takes no level
    ("claude-newfamily-9", "anthropic"),      # no row: the safe floor
    ("gemini-9-ultra", "google"),
    ("publishers/google/models/gemini-9-ultra", "vertex"),
])
def test_the_wire_decides_a_level_that_does_not_reach_the_request(
        monkeypatch, _fresh_notices, model_id, provider, no_route_knob):
    from server.engine_rebuild.reasoning_notice import unsent_text
    ctx = _picked(_wire_ctx(model_id, provider))
    assert _wire_of(ctx) == (False, ""), model_id
    assert [n.text for n in _notices(_run_dispatch(monkeypatch, ctx)[0])] == [unsent_text()]


@pytest.mark.parametrize("model_id,provider", [
    ("claude-opus-5-5", "anthropic"), ("gpt-5.5", "openai"), ("grok-9-listed", "xai"),
])
def test_negative_a_level_the_request_carries_shows_nothing(
        monkeypatch, _fresh_notices, model_id, provider):
    import dataclasses
    ctx = _wire_ctx(model_id, provider)
    if provider == "xai":      # an xAI row that lists levels, on the chat route
        ctx = dataclasses.replace(ctx, model_config=_xai_cfg(model_id, tiers=("low", "high")))
    ctx = _picked(ctx)
    sent, _word = _wire_of(ctx)
    assert sent, model_id
    assert _notices(_run_dispatch(monkeypatch, ctx)[0]) == []


def test_negative_nothing_chosen_shows_nothing_even_when_nothing_is_sent(
        monkeypatch, _fresh_notices):
    events = _run_dispatch(monkeypatch, _wire_ctx("claude-newfamily-9", "anthropic"))[0]
    assert _notices(events) == []


def test_a_level_that_reaches_the_request_as_another_level_is_said(monkeypatch, _fresh_notices):
    from server.engine_rebuild.reasoning_notice import changed_text
    ctx = _picked(_wire_ctx("claude-sonnet-4-6", "anthropic"), word="xhigh")
    sent, word = _wire_of(ctx)
    assert sent and word and word != "xhigh", (sent, word)
    assert [n.text for n in _notices(_run_dispatch(monkeypatch, ctx)[0])] == [
        changed_text("xhigh", word)]


def test_a_notice_that_cannot_be_computed_never_breaks_the_send(monkeypatch, _fresh_notices):
    from server.engine_rebuild import reasoning_notice

    def boom(*_a):
        raise RuntimeError("the request could not be read")
    monkeypatch.setattr(reasoning_notice, "wire_reasoning", boom)
    events = _run_dispatch(monkeypatch, _picked(_wire_ctx("claude-newfamily-9", "anthropic")))[0]
    assert _notices(events) == [] and any(getattr(e, "text", "") == "ok" for e in events)


def _parse(monkeypatch, provider, model, parameters, body=None):
    """Through the REAL request parser, as a send from the page does."""
    import server.routes.stream_request_parser as parser_mod
    record = {"provider": provider, "model": model, "api_key": "sk-test",
              "parameters": parameters or {}}
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    config, _key, err = parser_mod.parse_stream_request({"message": "hi", **(body or {})})
    assert err is None, err
    return config.model_config


def test_the_parser_records_the_persons_level_and_a_request_key(monkeypatch):
    cfg = _parse(monkeypatch, "anthropic", "claude-newfamily-1", {"reasoning_effort": "high"})
    assert cfg.effort_picked == "high" and cfg.notice_key
    again = _parse(monkeypatch, "anthropic", "claude-newfamily-1", {"reasoning_effort": "high"})
    assert again.notice_key != cfg.notice_key          # each message is its own key
    body = _parse(monkeypatch, "deepseek", "deepseek-v9", {}, {"effort_level": "medium"})
    assert body.effort_picked == "medium"


def test_negative_the_parser_records_nothing_when_nothing_is_chosen(monkeypatch):
    cfg = _parse(monkeypatch, "anthropic", "claude-newfamily-1", {})
    assert cfg.effort_picked == "" and cfg.notice_key == ""
    off = _parse(monkeypatch, "anthropic", "claude-newfamily-1", {"reasoning_effort": "regular"})
    assert off.effort_picked == ""


def test_the_parser_honours_a_longest_reply_above_the_floor_for_an_unknown_limit(monkeypatch):
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR, request_output_cap
    custom = {"max_tokens_mode": "custom", "max_tokens": 20_000}
    cfg = _parse(monkeypatch, "openai", "gpt-5.3", custom)
    assert cfg.max_output_known and request_output_cap(cfg) == 20_000
    huge = _parse(monkeypatch, "openai", "gpt-5.3", {"max_tokens_mode": "custom", "max_tokens": 10**7})
    assert request_output_cap(huge) == REASONING_OUTPUT_FLOOR
    # negative: nothing chosen keeps the limit unknown, so no cap is sent
    assert request_output_cap(_parse(monkeypatch, "openai", "gpt-5.3", {})) is None
    # negative: a known limit still clamps a choice to the model's own limit
    assert _parse(monkeypatch, "openai", "gpt-5.2", {"max_tokens_mode": "custom",
                                                    "max_tokens": 10**7}).max_output_tokens == 16_384


# ---- 8.6 the minors -----------------------------------------------------------

def test_no_floor_announcement_when_the_live_listing_supplies_the_settings(tmp_path, caplog):
    import logging
    from server.engine_rebuild.capabilities import resolver
    resolver.reset_prefix_inheritance_warned()
    relay = _cache(tmp_path, anthropic_adapter.map_models(
        {"data": [_anthropic_entry("claude-newfamily-1")]}))
    with caplog.at_level(logging.WARNING):
        _resolve("claude-newfamily-1", relay)
    assert not [r for r in caplog.records if "safe floor" in r.getMessage()]


def test_the_warn_once_reset_waits_for_the_lock():
    """Attempt 4 (fix 8): the reset clears the warn-once table under the same
    lock the eviction holds, so a reset never runs mid-eviction."""
    import threading
    from server.engine_rebuild.capabilities import resolver
    done = threading.Event()
    worker = threading.Thread(
        target=lambda: (resolver.reset_prefix_inheritance_warned(), done.set()), daemon=True)
    with resolver._WARNED_LOCK:
        worker.start()
        assert not done.wait(0.5), "the reset ran while another thread held the lock"
    assert done.wait(5.0), "the reset never ran once the lock was free"
    worker.join(5.0)
    assert resolver._first_warning("claude-opus-9-reset-probe") is True
    resolver.reset_prefix_inheritance_warned()


def test_the_live_lookup_ignores_case_like_the_manifest(tmp_path):
    relay = _cache(tmp_path, anthropic_adapter.map_models(
        {"data": [_anthropic_entry("claude-newfamily-1")]}))
    for spelled in ("CLAUDE-NEWFAMILY-1", "Claude-Newfamily-1", " claude-newfamily-1 "):
        p = _resolve(spelled, relay)
        assert p.context_window == 2_000_000, spelled
        assert p.provenance["context_window"] is Layer.LIVE, spelled


def test_a_live_id_listed_twice_in_different_case_is_not_guessed(tmp_path):
    relay = _cache(tmp_path, anthropic_adapter.map_models({"data": [
        _anthropic_entry("claude-newfamily-1"),
        _anthropic_entry("Claude-Newfamily-1", max_input_tokens=1_000_000)]}))
    ambiguous = _resolve("CLAUDE-NEWFAMILY-1", relay)
    assert ambiguous.provenance["context_window"] is not Layer.LIVE
    exact = _resolve("Claude-Newfamily-1", relay)            # the exact id still wins
    assert exact.context_window == 1_000_000
    assert exact.provenance["context_window"] is Layer.LIVE


@pytest.mark.parametrize("model_id", ["claude-opus-4-9", "claude-newfamily-1", "gpt-5.3"])
def test_an_unknown_model_gets_no_neighbours_knowledge_cutoff(model_id):
    from server.engine_rebuild.catalog import get_knowledge_cutoff
    assert _resolve(model_id).knowledge_cutoff == ""
    assert get_knowledge_cutoff(model_id) is None


@pytest.mark.parametrize("model_id", ["claude-opus-4", "claude-opus-4-5-20251101",
                                      "gpt-5-2025-08-07"])
def test_negative_a_known_model_and_its_snapshot_keep_their_cutoff(model_id):
    row = match_family(load_manifest(), model_id).matched_key
    want = load_manifest().entries[row].get("knowledge_cutoff", "")
    assert want, "the test would pass vacuously"
    assert _resolve(model_id).knowledge_cutoff == want


def test_match_family_is_memoised_per_manifest(monkeypatch):
    from server.engine_rebuild.capabilities import family
    manifest = Manifest(version=1, entries=dict(load_manifest().entries))
    calls = []
    real = family._rows
    monkeypatch.setattr(family, "_rows", lambda m: calls.append(1) or real(m))
    first = match_family(manifest, "claude-newfamily-1")
    again = match_family(manifest, "claude-newfamily-1")
    assert first == again and len(calls) == 1
    again.axes["mutated"] = True                     # a caller's edit stays theirs
    assert "mutated" not in match_family(manifest, "claude-newfamily-1").axes
    other = Manifest(version=1, entries=dict(manifest.entries))
    match_family(other, "claude-newfamily-1")
    assert len(calls) == 2                           # a new manifest is a new memo


# ===========================================================================
# 9. modelsense-floor attempt 3 (dispatch addendum 2): the review fixes.
# ===========================================================================

# ---- 9.B1 the first-run default model is never left at the floor -------------

def _first_run_models(tmp_path) -> dict:
    """What a brand-new install writes: {where: model id}, read back from
    the files ``initialize_user_data`` really writes (never re-typed here)."""
    from server.user_data import initialize_user_data
    initialize_user_data(str(tmp_path))
    relay = tmp_path / "relay"
    roster = json.loads((relay / "roster.json").read_text(encoding="utf-8"))
    config = json.loads((relay / "config.json").read_text(encoding="utf-8"))
    out = {f"roster:{a['id']}": a["model"] for a in roster["agents"]}
    out["roster:active"] = next(a["model"] for a in roster["agents"]
                                if a["id"] == roster["active_agent_id"])
    for prov, body in config.get("providers", {}).items():
        if body.get("model"):
            out[f"config:{prov}"] = body["model"]
    return out


def test_the_first_run_default_models_each_have_their_own_row(tmp_path):
    models = _first_run_models(tmp_path)
    assert "roster:active" in models and len(models) >= 4, models
    at_floor = {where: m for where, m in models.items()
                if "/" not in m and not match_family(load_manifest(), m).same_model}
    assert not at_floor, f"a first-run default runs at the safe floor: {at_floor}"


def test_the_first_run_active_model_is_a_current_google_model_with_tools(tmp_path):
    # Google shut gemini-2.0-flash (and every -exp build of it) down on
    # 2026-06-01 (ai.google.dev/gemini-api/docs/deprecations, read 2026-09-27)
    active = _first_run_models(tmp_path)["roster:active"]
    assert "2.0" not in active, active
    p = _resolve(active)
    assert p.tool_calling and p.vision, active
    assert p.provenance["tool_calling"] is Layer.MANIFEST


def test_an_existing_roster_is_never_rewritten_by_first_run(tmp_path):
    from server.user_data import initialize_user_data
    relay = tmp_path / "relay"
    relay.mkdir()
    saved = {"agents": [{"id": "mine", "provider": "google",
                         "model": "gemini-2.0-flash-exp"}], "active_agent_id": "mine"}
    (relay / "roster.json").write_text(json.dumps(saved), encoding="utf-8")
    initialize_user_data(str(tmp_path))
    assert json.loads((relay / "roster.json").read_text(encoding="utf-8")) == saved


@pytest.mark.parametrize("model_id", sorted(_RETIRED_FROM_THE_PICKER))
def test_a_retired_model_is_offered_nowhere(model_id):
    import tempfile
    roster = Path("js/services/agent-roster.js").read_text(encoding="utf-8")
    assert f"'{model_id}'" not in roster, model_id
    with tempfile.TemporaryDirectory() as tmp:
        assert model_id not in _first_run_models(Path(tmp)).values(), model_id
    assert model_id not in _offered_ids(), model_id


def test_every_retired_row_is_marked_and_every_marked_row_is_retired():
    """Attempt 4 (fix 7): a retired model that still has a manifest row (so an
    agent already saved on it keeps its capabilities) carries "retired" with its
    source, and nothing else carries it -- the two lists cannot drift."""
    from server.engine_rebuild.capabilities.manifest import load_manifest
    entries = load_manifest().entries
    marked = {k for k, e in entries.items() if e.get("retired")}
    with_rows = {m for m in _RETIRED_FROM_THE_PICKER if m in entries}
    assert with_rows == {"gemini-3-pro-preview", "grok-3-mini"}
    assert marked == with_rows
    import re
    for key in marked:                   # names the vendor page it was read from, and when
        why = entries[key]["retired"]
        assert re.search(r"[a-z0-9-]+\.[a-z]{2,}/[a-z]", why) and "read 20" in why, (key, why)


@pytest.mark.parametrize("model_id,provider", [("gemini-3-pro-preview", "google"),
                                               ("grok-3-mini", "xai")])
def test_a_retired_row_still_serves_an_agent_already_saved_on_it(model_id, provider):
    from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest
    from server.engine_rebuild.model_router import get_model_config
    hit = match_manifest(load_manifest(), model_id)
    assert hit.matched_key == model_id, hit
    assert get_model_config(model_id).max_output_tokens > 0


def test_negative_a_retired_id_the_provider_still_lists_live_is_offered(tmp_path):
    """The live list is the provider's own word: if xAI's list names grok-3-mini
    again, the manual-add list offers it again."""
    from server.engine_rebuild.agent_capabilities import known_models
    assert "grok-3-mini" not in {m["model_id"] for m in known_models("xai", relay_dir=NO_LIVE_CACHE)}
    # the live cache file as tests/sprint_epic_b/test_b5_ii_c_known_models.py writes it
    (tmp_path / "capability_cache.json").write_text(json.dumps(
        {"models": {"grok-3-mini": {"axes": {}, "display_name": "Grok 3 Mini",
                                    "fetched_at": "t"}}}), encoding="utf-8")
    assert "grok-3-mini" in {m["model_id"] for m in known_models("xai", relay_dir=str(tmp_path))}


# ---- 9.B2 the Longest reply setting says what the wire really does ----------

def test_roster_defaults_says_whether_the_reply_limit_is_known():
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.roster_defaults import roster_defaults_for
    unknown = roster_defaults_for("openai", "gpt-9-mystery")["longest_reply"]
    assert unknown["model_max_known"] is False
    # the Custom box bound for an unknown limit: never the 4,096 placeholder
    assert unknown["model_max"] == REASONING_OUTPUT_FLOOR
    assert unknown["unknown_cap"] is None          # the cap is left out
    claude = roster_defaults_for("anthropic", "claude-newfamily-9")["longest_reply"]
    assert claude["model_max_known"] is False
    assert claude["unknown_cap"] == REASONING_OUTPUT_FLOOR   # the wire needs a number


def test_negative_a_known_limit_is_served_as_before():
    from server.engine_rebuild.roster_defaults import roster_defaults_for
    lr = roster_defaults_for("anthropic", "claude-opus-5-5")["longest_reply"]
    assert lr == {"wired": True, "model_max": 128000, "floor": 256,
                  "model_max_known": True, "unknown_cap": None}


@pytest.mark.parametrize("provider,model_id", [
    ("anthropic", "claude-newfamily-9"), ("openai", "gpt-9-mystery"), ("xai", "grok-newline-9"),
    ("deepseek", "deepseek-v9"), ("google", "gemini-9-ultra"), ("ollama", "gpt-oss:20b"),
])
def test_the_served_unknown_cap_is_the_cap_the_bridge_sends(provider, model_id):
    # the enforcer (ADR-072): the words the setting shows come from the same
    # rule the bridges apply, checked against each bridge's own request body
    from server.engine_rebuild.roster_defaults import roster_defaults_for
    ctx = _wire_ctx(model_id, provider)
    if provider == "anthropic":
        from server.engine_rebuild.anthropic_stream import _build_request_params
        sent = _build_request_params(ctx).get("max_tokens")
    elif provider == "google":
        from server.engine_rebuild.google_stream import _build_request_params as gg
        sent = getattr(gg(ctx)["config"], "max_output_tokens", None)
    elif provider == "xai":
        from server.engine_rebuild.xai_stream import _build_payload
        sent = _build_payload(ctx).get("max_tokens")
    elif provider == "deepseek":
        from server.engine_rebuild.deepseek_stream import _build_payload
        sent = _build_payload(ctx).get("max_tokens")
    else:
        from server.engine_rebuild.openai_stream import _build_payload
        sent = _cap_of(_build_payload(ctx), "max_completion_tokens", "max_tokens")
    assert roster_defaults_for(provider, model_id)["longest_reply"]["unknown_cap"] == sent


# ---- 9.3b Anthropic max_tokens too large: lowered ONCE to the named limit ------
# The message shape is the one Anthropic's API returns in the field (it is not
# quoted on the errors page, read 2026-09-27): the field path leads, then
# "<sent> > <limit>". The reader acts only on a limit BELOW what was sent.

def _too_large(sent: int, limit: int, model: str = "claude-newfamily-9"):
    return _anthropic_400(f"max_tokens: {sent} > {limit}, which is the maximum "
                          f"allowed number of output tokens for {model}")


def test_an_unknown_claude_too_large_cap_is_lowered_once_retried_and_remembered(monkeypatch):
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    ctx = _wire_ctx("claude-newfamily-9", "anthropic")
    fake, events, raised = _run_anthropic(
        monkeypatch, [_too_large(REASONING_OUTPUT_FLOOR, 16000)], ctx)
    assert raised is None
    assert [c["max_tokens"] for c in fake.calls] == [REASONING_OUTPUT_FLOOR, 16000]
    assert _notices(events) == []          # nothing the person chose was changed
    # remembered: the next request for this model starts at the named limit
    fake2, _e2, raised2 = _run_anthropic(monkeypatch, [], _wire_ctx("claude-newfamily-9", "anthropic"))
    assert raised2 is None and [c["max_tokens"] for c in fake2.calls] == [16000]


def test_negative_a_second_too_large_answer_is_not_retried_again(monkeypatch):
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.stream_events import TurnError
    fake, _events, raised = _run_anthropic(monkeypatch, [
        _too_large(REASONING_OUTPUT_FLOOR, 16000), _too_large(16000, 8000),
    ], _wire_ctx("claude-newfamily-9", "anthropic"))
    assert isinstance(raised, TurnError) and raised.code == "bad_request"
    assert len(fake.calls) == 2                      # no loop


def test_negative_a_known_limit_model_is_never_lowered(monkeypatch):
    from server.engine_rebuild.stream_events import TurnError
    fake, _events, raised = _run_anthropic(
        monkeypatch, [_too_large(128000, 64000, "claude-opus-5-5")])
    assert isinstance(raised, TurnError)
    assert len(fake.calls) == 1 and fake.calls[0]["max_tokens"] == 128000


@pytest.mark.parametrize("message", [
    "max_tokens: 32768 > 65536, which is the maximum allowed",   # upward: never
    "max_tokens: must be a positive integer",                     # no number
    "max_tokens: 32768 > 0, which is the maximum allowed",        # nonsense limit
    "temperature: 32768 > 16000",                                  # another field
])
def test_negative_only_a_named_lower_limit_is_acted_on(monkeypatch, message):
    from server.engine_rebuild.stream_events import TurnError
    fake, _events, raised = _run_anthropic(
        monkeypatch, [_anthropic_400(message)], _wire_ctx("claude-newfamily-9", "anthropic"))
    if message.startswith("temperature"):
        # the ordinary self-heal may act on another named field; max_tokens is untouched
        assert all(c["max_tokens"] == fake.calls[0]["max_tokens"] for c in fake.calls)
        return
    assert isinstance(raised, TurnError) and len(fake.calls) == 1


def test_a_remembered_limit_never_raises_a_smaller_cap(monkeypatch):
    import dataclasses
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    _run_anthropic(monkeypatch, [_too_large(REASONING_OUTPUT_FLOOR, 16000)],
                   _wire_ctx("claude-newfamily-9", "anthropic"))
    small = _wire_ctx("claude-newfamily-9", "anthropic")
    small = dataclasses.replace(small, model_config=dataclasses.replace(
        small.model_config, max_output_tokens=1000, max_output_known=True))
    fake, _e, raised = _run_anthropic(monkeypatch, [], small)
    assert raised is None and [c["max_tokens"] for c in fake.calls] == [1000]


# ---- 9.4 the self-heal notice is told once PER CHAT, like the level notice -----

def test_a_remembered_drop_is_told_once_in_each_chat(monkeypatch):
    import dataclasses
    fake, events, _r = _run_anthropic(
        monkeypatch, [_anthropic_400("output_config: Extra inputs are not permitted")])
    assert len(_notices(events)) == 1                       # learned in this chat
    same = _run_anthropic(monkeypatch, [])[1]
    assert _notices(same) == []                             # same chat: not again
    other_ctx = dataclasses.replace(_claude_ctx(), session_id="another-chat")
    other = _run_anthropic(monkeypatch, [], other_ctx)
    assert len(other[0].calls) == 1 and "output_config" not in other[0].calls[0]
    assert len(_notices(other[1])) == 1                     # a new chat is told once
    assert _notices(_run_anthropic(monkeypatch, [], other_ctx)[1]) == []


# ---- 9.5 item 5: xAI reasoning levels come from the profile, never a name list ----

def _xai_cfg(model_id="grok-9-mystery", tiers=(), thinking=True):
    import dataclasses
    from server.engine_rebuild.model_router import Provider, get_model_config
    return dataclasses.replace(get_model_config(model_id), provider=Provider.XAI,
                               supports_thinking=thinking, effort_tiers=tuple(tiers))


def _xai_level(cfg, level):
    from server.engine_rebuild.effort_system import resolve_effort_for_provider
    return resolve_effort_for_provider(level, cfg)


def test_xai_levels_are_the_tiers_the_profile_lists():
    from server.engine_rebuild.effort_system import EffortLevel
    cfg = _xai_cfg(tiers=("low", "high"))
    assert _xai_level(cfg, EffortLevel.LOW) == {"reasoning_effort": "low"}
    assert _xai_level(cfg, EffortLevel.MEDIUM) == {"reasoning_effort": "low"}   # nearest below
    assert _xai_level(cfg, EffortLevel.HIGH) == {"reasoning_effort": "high"}
    assert _xai_level(cfg, EffortLevel.MINIMAL) == {}                            # nothing below


def test_grok_4_5_takes_xhigh_because_its_row_lists_it():
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    cfg = get_model_config("grok-4.5")
    assert "xhigh" in cfg.effort_tiers
    assert _xai_level(cfg, EffortLevel.XHIGH) == {"reasoning_effort": "xhigh"}


def test_an_xai_model_whose_row_lists_no_tiers_is_sent_no_level():
    # The safe floor: no listed level, no reasoning field (it cannot 400 on one).
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    for level in (EffortLevel.LOW, EffortLevel.HIGH, EffortLevel.MAX):
        assert _xai_level(_xai_cfg(), level) == {}
        assert _xai_level(get_model_config("grok-3"), level) == {}


def test_negative_a_grok_name_alone_buys_no_level():
    # A model NAMED like grok-4.5 but whose profile lists no tiers gets none;
    # one named like grok-4 but listing tiers gets them. The name decides nothing.
    from server.engine_rebuild.effort_system import EffortLevel
    assert _xai_level(_xai_cfg("grok-4.5-custom", tiers=()), EffortLevel.HIGH) == {}
    assert _xai_level(_xai_cfg("grok-4-custom", tiers=("medium",)),
                      EffortLevel.HIGH) == {"reasoning_effort": "medium"}


def test_effort_system_carries_no_grok_name_list():
    import re
    src = (Path(__file__).resolve().parents[1]
           / "server" / "engine_rebuild" / "effort_system.py").read_text(encoding="utf-8")
    assert not re.search(r"""["']grok-\d""", src), "a grok model name decides a level"
    assert "_GROK_4_5_ENUM_BY_LEVEL" not in src


# ---- 9.6 item 6: every bounded memo / warn-once table is safe under threads ----

class _SlowDict(dict):
    """A dict whose pop pauses first, so two threads evicting at once both pick
    the same oldest key -- the race a real server hits rarely, made every time."""

    def pop(self, key, *default):
        import time
        time.sleep(0.002)
        return super().pop(key, *default)


def _hammer(fn, threads=12, calls=20):
    import threading
    errors, start = [], threading.Barrier(threads)

    def run(t):
        start.wait()
        for i in range(calls):
            try:
                fn(t, i)
            except Exception as exc:          # noqa: BLE001 -- collected, asserted empty
                errors.append(repr(exc))
    pool = [threading.Thread(target=run, args=(t,)) for t in range(threads)]
    for th in pool:
        th.start()
    for th in pool:
        th.join(60)
    return errors


def test_bounded_tables_are_safe_under_threads_at_capacity(monkeypatch):
    from server.engine_rebuild import reasoning_notice, request_self_heal
    from server.engine_rebuild.capabilities import family, resolver

    # 1. the family memo (per-manifest id table), full at 2
    manifest = load_manifest()
    known = _SlowDict({"a": None, "b": None})
    monkeypatch.setattr(family, "_MEMO", {id(manifest): (manifest, known)})
    monkeypatch.setattr(family, "_MEMO_IDS_MAX", 2)
    errors = _hammer(lambda t, i: match_family(manifest, f"claude-opus-9-{t}-{i}"))
    assert errors == [] and len(known) <= 2, errors[:3]

    # 1b. the family memo's manifest slots, full at 1
    slots = _SlowDict()
    monkeypatch.setattr(family, "_MEMO", slots)
    monkeypatch.setattr(family, "_MEMO_MANIFESTS_MAX", 1)
    manifests = [load_manifest() for _ in range(3)]
    errors = _hammer(lambda t, i: match_family(manifests[(t + i) % 3], "gpt-9-mystery"))
    assert errors == [] and len(slots) <= 1, errors[:3]

    # 2. the resolver's warn-once table, full at 2
    warned = _SlowDict({"x": None, "y": None})
    monkeypatch.setattr(resolver, "_PREFIX_INHERIT_WARNED", warned)
    monkeypatch.setattr(resolver, "_PREFIX_INHERIT_WARNED_MAX", 2)
    errors = _hammer(lambda t, i: _resolve(f"claude-opus-9-{t}-{i}"))
    assert errors == [] and len(warned) <= 2, errors[:3]

    # 3. the reasoning notice's told-once table, full at 2
    told = _SlowDict({("c", "m", "t"): None, ("d", "m", "t"): None})
    monkeypatch.setattr(reasoning_notice, "_NOTICE_TOLD", told)
    monkeypatch.setattr(reasoning_notice, "_NOTICE_TOLD_MAX", 2)
    monkeypatch.setattr(reasoning_notice, "wire_reasoning", lambda *a: (False, ""))
    import dataclasses

    def notice(t, i):
        ctx = _picked(_wire_ctx("claude-newfamily-9", "anthropic"), chat=f"chat-{t}-{i}")
        tap = reasoning_notice.arm_reasoning_notice(ctx)
        reasoning_notice.tap_wire(dataclasses.replace(ctx, wire_tap=tap), "anthropic", {})
        assert reasoning_notice.take_reasoning_notice(tap)
    errors = _hammer(notice)
    assert errors == [] and len(told) <= 2, errors[:3]

    # 4. the self-heal tables, full at 2
    monkeypatch.setattr(request_self_heal, "_MEMORY_MAX", 2)
    for name in ("_MEMORY", "_TOLD", "_CAP_MEMORY"):
        monkeypatch.setattr(request_self_heal, name, _SlowDict())
    drop = ("field", ("output_config",))

    def heal(t, i):
        request_self_heal._remember("anthropic", f"m-{t}-{i}", drop, "x", chat=f"c{t}{i}")
        request_self_heal._learn_cap("anthropic", f"m-{t}-{i}", 1000)
        request_self_heal._news("anthropic", f"m-{t}-{i}", {"output_config": 1}, chat="z")
    errors = _hammer(heal)
    assert errors == [], errors[:3]
    for name in ("_MEMORY", "_TOLD", "_CAP_MEMORY"):
        assert len(getattr(request_self_heal, name)) <= 2, name


# ---- 9.7 item 7: a malformed live "axes" value is the floor, never a crash ----

def _raw_cache(tmp_path: Path, models: dict) -> str:
    import json
    (tmp_path / "capability_cache.json").write_text(
        json.dumps({"models": models}), encoding="utf-8")
    return str(tmp_path)


@pytest.mark.parametrize("axes", [["context_window", 5], "big", 7, None, True])
def test_a_malformed_live_axes_value_falls_back_to_the_floor(tmp_path, axes):
    from server.engine_rebuild.capabilities.live_cache import live_layer
    relay = _raw_cache(tmp_path, {"gpt-9-mystery": {"axes": axes, "display_name": "M"}})
    assert live_layer("gpt-9-mystery", relay_dir=relay) == {}
    p = _resolve("gpt-9-mystery", relay)                  # never raises out of resolve()
    assert p.max_output_tokens == _resolve("gpt-9-mystery").max_output_tokens
    assert all(layer is not Layer.LIVE for layer in p.provenance.values())


def test_negative_a_well_formed_live_axes_value_is_still_used(tmp_path):
    relay = _raw_cache(tmp_path, {"gpt-9-mystery": {"axes": {"context_window": 777_000}}})
    p = _resolve("gpt-9-mystery", relay)
    assert p.context_window == 777_000 and p.provenance["context_window"] is Layer.LIVE


# ---- 9.8 item 8: the live lookup folds "." and "-" as the manifest does ----

@pytest.mark.parametrize("listed, asked", [("gpt-5-5", "gpt-5.5"), ("gpt-5.5", "gpt-5-5"),
                                           ("gpt-5-5", "GPT-5.5")])
def test_the_live_lookup_folds_dots_and_dashes(tmp_path, listed, asked):
    from server.engine_rebuild.capabilities.live_cache import live_display_name, live_layer
    relay = _raw_cache(tmp_path, {listed: {"axes": {"context_window": 555_000},
                                           "display_name": "GPT-5.5"}})
    assert live_layer(asked, relay_dir=relay) == {"context_window": 555_000}
    assert live_display_name(asked, relay_dir=relay) == "GPT-5.5"


def test_two_listed_spellings_of_one_id_are_ambiguous_unless_exact(tmp_path):
    from server.engine_rebuild.capabilities.live_cache import live_layer
    relay = _raw_cache(tmp_path, {"gpt-5.5": {"axes": {"context_window": 1}},
                                  "gpt-5-5": {"axes": {"context_window": 2}}})
    assert live_layer("gpt-5.5", relay_dir=relay) == {"context_window": 1}   # exact wins
    assert live_layer("gpt-5-5", relay_dir=relay) == {"context_window": 2}
    assert live_layer("GPT-5.5", relay_dir=relay) == {}                      # which? neither


# ---- 9.9 item 9: one reasoning output floor, in model_router ----

def test_openai_stream_keeps_no_second_output_floor():
    from server.engine_rebuild import openai_stream
    src = Path(openai_stream.__file__).read_text(encoding="utf-8")
    assert not hasattr(openai_stream, "_REASONING_OUTPUT_FLOOR")
    assert "32_768" not in src and "32768" not in src


def test_a_local_model_with_a_known_limit_is_sent_that_limit():
    # The one rule (request_output_cap): a known limit goes verbatim; the
    # reasoning floor is only for a limit nobody published.
    import dataclasses
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.openai_stream import _build_payload
    ctx = _wire_ctx("qwen3:0.6b", "ollama")
    known = dataclasses.replace(ctx, model_config=dataclasses.replace(
        ctx.model_config, max_output_tokens=8192, max_output_known=True, supports_thinking=True))
    assert _build_payload(known)["max_tokens"] == 8192
    unknown = dataclasses.replace(ctx, model_config=dataclasses.replace(
        ctx.model_config, max_output_known=False, supports_thinking=True))
    assert _build_payload(unknown)["max_tokens"] == REASONING_OUTPUT_FLOOR


# ---- 9.10 item 10: Gemini 3 output limits from Google's own model pages ----
# ai.google.dev/gemini-api/docs/models/gemini-3-pro-preview and .../gemini-3.5-flash,
# read 2026-09-27: "Output token limit 65,536".

@pytest.mark.parametrize("model_id", ["gemini-3-pro", "gemini-3-pro-preview", "gemini-3.5-flash"])
def test_gemini_3_output_limit_is_the_vendors(model_id):
    p = _resolve(model_id)
    assert p.max_output_tokens == 65_536
    assert p.provenance["max_output_tokens"] is Layer.MANIFEST


# ---- 9.11 item 5 (found by item 11's route test): the xAI chat bridge's own
#      thinking-budget path reads the row too, never a "grok-3" name rule ----

def _xai_spec_ctx(cfg, budget):
    import dataclasses
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    ctx = _wire_ctx("grok-3", "xai")
    return dataclasses.replace(ctx, model_config=cfg, effort_level=None,
                               thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED,
                                                          budget_tokens=budget))


def test_the_xai_chat_thinking_budget_path_reads_the_row():
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.xai_stream import _build_payload
    # grok-3's row lists no level: nothing, whatever the budget
    for budget in (2_000, 20_000, None):
        assert "reasoning_effort" not in _build_payload(
            _xai_spec_ctx(get_model_config("grok-3"), budget))
    # a row that lists levels: a small budget asks "low", a large one "high"
    cfg = _xai_cfg("grok-9-mystery", tiers=("low", "high"))
    assert _build_payload(_xai_spec_ctx(cfg, 2_000))["reasoning_effort"] == "low"
    assert _build_payload(_xai_spec_ctx(cfg, 20_000))["reasoning_effort"] == "high"


def test_xai_stream_carries_no_grok_name_rule():
    import re
    src = (Path(__file__).resolve().parents[1]
           / "server" / "engine_rebuild" / "xai_stream.py").read_text(encoding="utf-8")
    assert not re.search(r"""startswith\(\s*["']grok""", src)


# ---- 9.12 item 12: the "no level" words are the agent manager's own (ADR-072) ----

def _agent_manager_effort_words() -> tuple[set[str], set[str]]:
    """(every word the agent manager's parameter checker accepts or falls back
    to for a saved reasoning_effort, the fallback words), read from its source."""
    import ast
    src = (Path(__file__).resolve().parents[1] / "server" / "agent_manager.py").read_text(
        encoding="utf-8")
    words, fallbacks = set(), set()
    for node in ast.walk(ast.parse(src)):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Constant)
                and node.test.left.value == "reasoning_effort"):
            continue
        for inner in ast.walk(node):
            if isinstance(inner, ast.Set):
                words |= {e.value for e in inner.elts if isinstance(e, ast.Constant)}
            if isinstance(inner, ast.IfExp) and isinstance(inner.orelse, ast.Constant):
                fallbacks.add(inner.orelse.value)
    return words | fallbacks, fallbacks


def test_not_a_pick_matches_the_agent_managers_off_words():
    from server.engine_rebuild.effort_system import EFFORT_LABELS
    from server.engine_rebuild.reasoning_notice import _NOT_A_PICK
    words, fallbacks = _agent_manager_effort_words()
    assert {"none", "regular"} <= words and fallbacks, (words, fallbacks)   # the parse found them
    levels = set(EFFORT_LABELS) | {"minimal"}
    off_words = words - levels
    assert _NOT_A_PICK == off_words | {""}, (sorted(_NOT_A_PICK), sorted(off_words))


# ---- 9.13 item 13: the touched bridges stay under the hard ceiling, and one
#      past the soft limit says what comes out next ----

@pytest.mark.parametrize("rel", [
    "server/engine_rebuild/google_stream.py", "server/engine_rebuild/openai_stream.py",
    "server/engine_rebuild/responses_stream.py", "server/routes/stream_request_parser.py",
])
def test_a_touched_file_past_the_soft_limit_carries_its_extract_note(rel):
    src = (Path(__file__).resolve().parents[1] / rel).read_text(encoding="utf-8")
    lines = len(src.splitlines())
    assert lines < 1000, f"{rel}: {lines} lines, past the sec-9 hard ceiling"
    if lines > 700:
        assert "TODO: EXTRACT" in src, f"{rel}: {lines} lines and no extract note"


# ===========================================================================
# 10. modelsense-floor attempt 4 (dispatch addendum 3): the notice check has
#     NO side effects. It reads the reasoning field of the request the bridge
#     really sends; it never builds a request of its own.
# ===========================================================================

# (module, stream function, builder, wire route) -- the route api_client takes.
_BRIDGES = (
    ("openai_stream", "stream_openai", "_build_payload", "chat"),
    ("responses_stream", "stream_responses", "_build_responses_payload", "responses"),
    ("anthropic_stream", "stream_anthropic", "_build_request_params", "anthropic"),
    ("xai_stream", "stream_xai", "_build_payload", "chat"),
    ("deepseek_stream", "stream_deepseek", "_build_payload", "chat"),
    ("google_stream", "stream_google", "_build_request_params", "google"),
    ("vertex_stream", "stream_vertex", "serialize_request_body", "vertex"),
)


def _stub_bridges(monkeypatch, built=None):
    """Each bridge's first two steps, for real: its own builder, then the wire
    tap every bridge calls on what it built. The network is never reached.
    (test_every_bridge_taps_what_its_builder_built pins the real bridges.)"""
    import importlib
    from server.engine_rebuild import reasoning_notice
    from server.engine_rebuild.stream_events import TextDelta

    def stub(mod, builder, route):
        async def bridge(ctx):
            params = getattr(mod, builder)(ctx)
            if built is not None:
                built.append(mod.__name__)
            tap = getattr(reasoning_notice, "tap_wire", None)
            if tap is not None:
                tap(ctx, route, params)
            yield TextDelta(text="ok")
        return bridge
    for name, fn, builder, route in _BRIDGES:
        mod = importlib.import_module(f"server.engine_rebuild.{name}")
        monkeypatch.setattr(mod, fn, stub(mod, builder, route))


def _dispatch(ctx):
    from server.engine_rebuild import api_client

    async def run():
        return [ev async for ev in api_client.stream_api_call(ctx)]
    return asyncio.run(run())


def _anthropic_turn(monkeypatch, ctx, sent):
    """One turn through the dispatch and the REAL Anthropic bridge (its real
    builder, cache markers and all); only the network attempt is replaced."""
    from server.engine_rebuild import anthropic_stream
    from server.engine_rebuild.stream_events import TextDelta

    def fake_heal(**kw):
        sent.append(copy.deepcopy(kw["params"]))

        async def gen():
            yield TextDelta(text="ok")
        return gen()
    monkeypatch.setattr(anthropic_stream, "run_with_self_heal", fake_heal)
    return _dispatch(ctx)


def _chat_turns(model_id="claude-newfamily-9"):
    import dataclasses
    base = dataclasses.replace(_wire_ctx(model_id, "anthropic"),
                               cache_breakpoints=(0,), session_id="anchor-chat")
    hi = {"role": "user", "content": [{"type": "text", "text": "hi"}]}
    ok = {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}
    more = {"role": "user", "content": [{"type": "text", "text": "more"}]}
    return (dataclasses.replace(base, messages=(hi,)),
            dataclasses.replace(base, messages=(hi, ok, more)))


@pytest.fixture
def _fresh_anchors():
    from server.engine_rebuild.anthropic_cache_markers import reset_cache_anchor_state
    reset_cache_anchor_state()
    yield
    reset_cache_anchor_state()


@pytest.mark.parametrize("pick", ["high", None])
def test_a_saved_level_never_costs_the_anthropic_anchor_marker(
        monkeypatch, _fresh_notices, _fresh_anchors, pick):
    """BLOCKING (addendum 3): the old check built the request itself, which
    recorded this request's tail as the anchor, so the real build found no
    anchor and sent one marker fewer. pick=None is the control."""
    from server.engine_rebuild.anthropic_cache_markers import count_cache_markers
    first, second = _chat_turns()
    if pick:
        first = _picked(first, pick, chat="anchor-chat")
        second = _picked(second, pick, key="req-2", chat="anchor-chat")
    sent = []
    _anthropic_turn(monkeypatch, first, sent)
    _anthropic_turn(monkeypatch, second, sent)
    assert len(sent) == 2
    assert count_cache_markers(sent[0]) == 2          # system + tail
    assert count_cache_markers(sent[1]) == 3, sent[1]["messages"]   # + the anchor
    assert "cache_control" in sent[1]["messages"][0]["content"][-1]   # the anchor


def test_the_notice_check_calls_no_builder_and_a_told_chat_pays_nothing(
        monkeypatch, _fresh_notices, _fresh_anchors, no_route_knob):
    """The bridge builds once per model call; the notice adds no build -- not
    on the step that tells, and not on a later step of a told chat."""
    from server.engine_rebuild import anthropic_stream
    from server.engine_rebuild.reasoning_notice import unsent_text
    calls = []
    real = anthropic_stream._build_request_params_counted

    def counted(ctx):
        calls.append(ctx.model_config.model_id)
        return real(ctx)
    monkeypatch.setattr(anthropic_stream, "_build_request_params_counted", counted)
    first, second = _chat_turns()
    first = _picked(first, chat="anchor-chat")
    second = _picked(second, key="req-2", chat="anchor-chat")
    sent = []
    step1 = _anthropic_turn(monkeypatch, first, sent)
    assert [n.text for n in _notices(step1)] == [unsent_text()] and len(calls) == 1
    step2 = _anthropic_turn(monkeypatch, second, sent)
    assert _notices(step2) == [] and len(calls) == 2      # the bridge's own build only


def test_a_told_chat_is_known_before_any_wire_is_read(monkeypatch, _fresh_notices, no_route_knob):
    """The told-once key is consulted FIRST: a told chat's context carries no
    tap at all, so the bridge's tap is a no-op on every later step."""
    from server.engine_rebuild import reasoning_notice
    ctx = _picked(_wire_ctx("claude-newfamily-9", "anthropic"), chat="told-chat")
    _stub_bridges(monkeypatch)
    assert _notices(_dispatch(ctx))
    reads = []
    monkeypatch.setattr(reasoning_notice, "wire_reasoning",
                        lambda *a: reads.append(a) or (False, ""))
    assert reasoning_notice.arm_reasoning_notice(ctx) is None
    assert _notices(_dispatch(ctx)) == [] and reads == []


def _fingerprint(value, depth=0):
    """Plain data by value; any other object by identity (a table that stores a
    NEW object has changed, one that keeps the same object has not)."""
    import collections
    if isinstance(value, (str, int, float, bool, bytes, type(None))):
        return value
    if depth > 8:
        return ("deep", type(value).__name__, id(value))
    if isinstance(value, dict):
        return ("dict",) + tuple((_fingerprint(k, depth + 1), _fingerprint(v, depth + 1))
                                 for k, v in list(value.items()))
    if isinstance(value, (list, tuple, collections.deque)):
        return (type(value).__name__,) + tuple(_fingerprint(v, depth + 1) for v in list(value))
    if isinstance(value, (set, frozenset)):
        return ("set", frozenset(_fingerprint(v, depth + 1) for v in list(value)))
    return ("obj", type(value).__name__, id(value))


def _module_state():
    """Every module-level dict / set / list / deque of the rebuild engine's
    loaded modules (the notice's own told table excepted), fingerprinted."""
    import collections
    import sys
    skip = {"server.engine_rebuild.reasoning_notice"}
    state = {}
    for name, mod in sorted(sys.modules.items()):
        if not name.startswith("server.engine_rebuild") or name in skip or mod is None:
            continue
        for attr, value in sorted(vars(mod).items()):
            if attr.startswith("__") or not isinstance(
                    value, (dict, set, list, collections.deque)):
                continue
            state[(name, attr)] = _fingerprint(value)
    return state


def _changed(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def _built_request(ctx):
    """(route, params) the bridge api_client picks for *ctx* builds."""
    from server.engine_rebuild import api_client, reasoning_notice as rn
    from server.engine_rebuild.model_router import Provider, model_web_search_capable
    p = ctx.model_config.provider
    if p in api_client._LOCAL_COMPAT_PROVIDERS:
        from server.engine_rebuild.openai_stream import _build_payload
        return rn.WIRE_CHAT, _build_payload(ctx)
    if p is Provider.ANTHROPIC:
        from server.engine_rebuild.anthropic_stream import _build_request_params
        return rn.WIRE_ANTHROPIC, _build_request_params(ctx)
    if p is Provider.GOOGLE:
        from server.engine_rebuild.google_stream import _build_request_params
        return rn.WIRE_GOOGLE, _build_request_params(ctx)
    if p is Provider.VERTEX:
        from server.engine_rebuild.vertex_stream import serialize_request_body
        return rn.WIRE_VERTEX, serialize_request_body(ctx)
    if p is Provider.DEEPSEEK:
        from server.engine_rebuild.deepseek_stream import _build_payload
        return rn.WIRE_CHAT, _build_payload(ctx)
    if p is Provider.XAI and not model_web_search_capable(ctx.model_config.model_id, p):
        from server.engine_rebuild.xai_stream import _build_payload
        return rn.WIRE_CHAT, _build_payload(ctx)
    from server.engine_rebuild.responses_stream import _build_responses_payload
    return rn.WIRE_RESPONSES, _build_responses_payload(ctx)


@pytest.mark.parametrize("model_id,provider", [
    ("claude-newfamily-9", "anthropic"), ("claude-opus-5-5", "anthropic"),
    ("gpt-5.5", "openai"), ("gpt-5.3", "openai"),
    ("grok-4.5", "xai"), ("grok-3", "xai"),
    ("deepseek-reasoner", "deepseek"),
    ("gemini-3.5-flash", "google"), ("gemini-9-ultra", "google"),
    ("publishers/google/models/gemini-3.5-flash", "vertex"),
    ("fake-local-model", "ollama"),
])
def test_the_notice_check_leaves_every_bridge_state_unchanged(
        _fresh_notices, _fresh_anchors, model_id, provider):
    """The generic guard, every bridge: the whole notice check -- arm, the
    bridge's tap on the request it really built, take -- leaves every
    module-level table of the engine (bridges, cache markers, beta latches,
    warn-once latches, resolver memos) exactly as it found it."""
    import dataclasses
    from server.engine_rebuild import reasoning_notice as rn
    first, second = _chat_turns()
    ctx = dataclasses.replace(_wire_ctx(model_id, provider), messages=second.messages,
                              cache_breakpoints=(0,), session_id="state-chat")
    _built_request(dataclasses.replace(ctx, messages=first.messages))   # an earlier turn
    ctx = _picked(ctx, chat="state-chat")
    route, params = _built_request(ctx)          # the bridge's own build
    before = _module_state()
    tap = rn.arm_reasoning_notice(ctx)
    assert tap is not None
    rn.tap_wire(dataclasses.replace(ctx, wire_tap=tap), route, params)
    rn.take_reasoning_notice(tap)
    assert tap.read                              # the check really ran
    assert _changed(before, _module_state()) == []


def test_negative_the_guard_sees_a_build_inside_the_check(_fresh_anchors):
    """The control: the OLD check (a second Anthropic build) inside the same
    window moves the cache anchor, and the guard's snapshot sees it."""
    import dataclasses
    from server.engine_rebuild.anthropic_stream import _build_request_params
    first, second = _chat_turns()
    _build_request_params(first)
    before = _module_state()
    _build_request_params(dataclasses.replace(second))
    assert ("server.engine_rebuild.anthropic_cache_markers", "_ANCHOR_STATE") in _changed(
        before, _module_state())


_ROUTE_NAMES = {"chat": "WIRE_CHAT", "responses": "WIRE_RESPONSES", "anthropic": "WIRE_ANTHROPIC",
                "google": "WIRE_GOOGLE", "vertex": "WIRE_VERTEX"}


@pytest.mark.parametrize("name,fn,builder,route", _BRIDGES)
def test_every_bridge_taps_what_its_builder_built(name, fn, builder, route):
    """The pin behind _stub_bridges: in each REAL bridge, the statement right
    after the builder call hands exactly that request to tap_wire, on the
    route api_client sends it by -- so the notice reads what is sent."""
    import ast
    src = (Path(__file__).resolve().parents[1] / "server" / "engine_rebuild"
           / f"{name}.py").read_text(encoding="utf-8")
    # A bridge that retries sends each attempt through its *_once function:
    # stream_vertex since newmodels N3, stream_google since reasonday-b (run_gemini)
    fn = {"vertex_stream": "_stream_vertex_once",
          "google_stream": "_stream_google_once"}.get(name, fn)
    func = next(n for n in ast.walk(ast.parse(src))
                if isinstance(n, ast.AsyncFunctionDef) and n.name == fn)
    builder = "_build_request_params_counted" if name == "anthropic_stream" else builder
    # the builder call may sit in a block (google_stream builds inside the
    # try that closes its connection, stopkill): every statement list counts
    found = [(block, i) for node in ast.walk(func) for field in ("body", "orelse", "finalbody")
             for block in [getattr(node, field, None)] if isinstance(block, list)
             for i, st in enumerate(block) if isinstance(st, ast.Assign)
             and isinstance(st.value, ast.Call) and getattr(st.value.func, "id", "") == builder]
    assert len(found) == 1, f"{name}.{fn}: one {builder}() call expected"
    body, at0 = found[0]
    at = [at0]
    target = body[at[0]].targets[0]
    var = (target.elts[0] if isinstance(target, ast.Tuple) else target).id
    tap = body[at[0] + 1]
    # aimakeup-d: the one statement allowed between them writes the person's
    # temperature / top-p into that same request (sampling.apply_sampling)
    if isinstance(tap, ast.Expr) and getattr(tap.value.func, "id", "") == "apply_sampling":
        assert [ast.unparse(a) for a in tap.value.args] == [
            "context", _ROUTE_NAMES[route], var], name
        tap = body[at[0] + 2]
    assert isinstance(tap, ast.Expr) and getattr(tap.value.func, "id", "") == "tap_wire", name
    args = [ast.unparse(a) for a in tap.value.args]
    assert args == ["context", _ROUTE_NAMES[route], var], (name, args)


# ---- 10.S1 a lowered cap keeps the thinking budget below it (addendum 3, fix 1) ----

def _heal(params, errors, *, cap_chosen=False, chat="heal-chat", model="claude-newfamily-9"):
    """run_with_self_heal for Anthropic with a scripted attempt: each queued
    error is raised as the bridge raises it, then the attempt answers."""
    from server.engine_rebuild import request_self_heal as rsh
    from server.engine_rebuild.stream_events import TextDelta, TurnError
    calls, queue = [], list(errors)

    async def attempt(p):
        calls.append(copy.deepcopy(p))
        if queue:
            cause = queue.pop(0)
            err = TurnError(code="bad_request", message=str(cause), retriable=False)
            raise err from cause
        yield TextDelta(text="ok")

    async def run():
        return [e async for e in rsh.run_with_self_heal(
            provider="anthropic", model=model, params=params, attempt=attempt,
            named_field=rsh.anthropic_named_field, cap_limit=rsh.anthropic_cap_limit,
            chat=chat, cap_chosen=cap_chosen)]
    return calls, asyncio.run(run())


def _valid_budget(params):
    t = params.get("thinking")
    if not isinstance(t, dict) or t.get("type") != "enabled":
        return True
    return 1024 <= t["budget_tokens"] < params["max_tokens"]


def test_a_lowered_cap_clamps_the_thinking_budget_on_the_retry_and_later():
    params = {"model": "claude-newfamily-9", "max_tokens": 32768, "messages": [],
              "thinking": {"type": "enabled", "budget_tokens": 16000}}
    calls, _events = _heal(params, [_too_large(32768, 8000)])
    assert [c["max_tokens"] for c in calls] == [32768, 8000]
    assert calls[1]["thinking"]["budget_tokens"] == 7999 and _valid_budget(calls[1])
    later, _e = _heal(copy.deepcopy(params), [])            # apply_remembered
    assert later[0]["max_tokens"] == 8000 and _valid_budget(later[0]), later[0]
    assert params["thinking"]["budget_tokens"] == 16000     # the caller's dict untouched


def test_a_lowered_cap_with_no_room_for_thinking_drops_it():
    params = {"model": "claude-newfamily-9", "max_tokens": 32768, "messages": [],
              "thinking": {"type": "enabled", "budget_tokens": 16000,
                           "block_binding": {"prefix_mismatch_behavior": "drop_block"}}}
    calls, _e = _heal(params, [_too_large(32768, 1000)])
    assert calls[1]["max_tokens"] == 1000 and "thinking" not in calls[1]
    later, _e = _heal(copy.deepcopy(params), [])
    assert later[0]["max_tokens"] == 1000 and "thinking" not in later[0]


@pytest.mark.parametrize("thinking", [{"type": "adaptive"}, {"type": "enabled", "budget_tokens": 2000}])
def test_negative_a_budget_that_already_fits_is_left_alone(thinking):
    params = {"model": "claude-newfamily-9", "max_tokens": 32768, "messages": [],
              "thinking": dict(thinking)}
    calls, _e = _heal(params, [_too_large(32768, 8000)])
    assert calls[1]["thinking"] == thinking


# ---- 10.S2 a learned limit that lowers the person's own number is told (fix 2) ----

def _custom_ctx(number, chat="modelsense-floor"):
    import dataclasses
    from server.engine_rebuild.roster_defaults import apply_longest_reply
    ctx = _wire_ctx("claude-newfamily-9", "anthropic")
    cfg = apply_longest_reply({"max_tokens_mode": "custom", "max_tokens": number},
                              ctx.model_config)
    return dataclasses.replace(ctx, model_config=cfg, session_id=chat)


def test_a_learned_limit_lowering_the_persons_number_is_told_once_per_chat(monkeypatch):
    from server.engine_rebuild.request_self_heal import cap_notice_text
    text = cap_notice_text("anthropic", 16000)
    assert text == "Claude accepts at most 16,000 tokens for this model, so HyperRelay asked for that."
    fake, events, raised = _run_anthropic(monkeypatch, [_too_large(20000, 16000)], _custom_ctx(20000))
    assert raised is None and [c["max_tokens"] for c in fake.calls] == [20000, 16000]
    assert [n.text for n in _notices(events)] == [text]
    fake, events, _r = _run_anthropic(monkeypatch, [], _custom_ctx(20000))    # same chat
    assert [c["max_tokens"] for c in fake.calls] == [16000] and _notices(events) == []
    fake, events, _r = _run_anthropic(monkeypatch, [], _custom_ctx(20000, chat="other"))
    assert [c["max_tokens"] for c in fake.calls] == [16000]
    assert [n.text for n in _notices(events)] == [text]                      # a new chat is told


def test_negative_a_number_the_person_did_not_choose_is_lowered_quietly(monkeypatch):
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    fake, events, raised = _run_anthropic(
        monkeypatch, [_too_large(REASONING_OUTPUT_FLOOR, 16000)], _wire_ctx("claude-newfamily-9", "anthropic"))
    assert raised is None and _notices(events) == []


def test_negative_a_number_under_the_learned_limit_is_not_told(monkeypatch):
    _run_anthropic(monkeypatch, [_too_large(20000, 16000)], _custom_ctx(20000))
    fake, events, _r = _run_anthropic(monkeypatch, [], _custom_ctx(9000, chat="third"))
    assert [c["max_tokens"] for c in fake.calls] == [9000] and _notices(events) == []


# ---- 10.S3 Longest reply shows the learned limit (fix 3) ----

def test_the_served_longest_reply_uses_a_learned_limit(monkeypatch):
    from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR
    from server.engine_rebuild.roster_defaults import roster_defaults_for
    before = roster_defaults_for("anthropic", "claude-newfamily-9")["longest_reply"]
    assert before["model_max_known"] is False and before["model_max"] == REASONING_OUTPUT_FLOOR
    fake, _e, _r = _run_anthropic(monkeypatch, [_too_large(REASONING_OUTPUT_FLOOR, 16000)],
                                  _wire_ctx("claude-newfamily-9", "anthropic"))
    after = roster_defaults_for("anthropic", "claude-newfamily-9")["longest_reply"]
    assert after["model_max"] == 16000 and after["model_max_known"] is True
    assert after["learned_limit"] == 16000 and after["unknown_cap"] is None
    # what is served is what the wire carries next
    fake, _e, _r = _run_anthropic(monkeypatch, [], _wire_ctx("claude-newfamily-9", "anthropic"))
    assert [c["max_tokens"] for c in fake.calls] == [after["model_max"]]
    # the negative: another model, and a model whose limit is a fact, are untouched
    assert roster_defaults_for("anthropic", "claude-newfamily-8")["longest_reply"]["model_max_known"] is False
    known = roster_defaults_for("anthropic", "claude-opus-5-5")["longest_reply"]
    assert known["model_max_known"] is True and "learned_limit" not in known


# ---- 10.S6 the self-heal notice speaks plain words (fix 6) ----

@pytest.mark.parametrize("name,words", [
    ("output_config.effort", "reasoning level"),
    ("output_config", "output setting"),
    ("thinking", "thinking"),
    ("thinking.type.adaptive", "thinking"),
    ("service_tier", "speed setting"),
    ("temperature", "temperature"),
    ("some_future_field", None),
    ("interleaved-thinking-2025-05-14", None),
])
def test_the_self_heal_notice_names_no_field(name, words):
    import re
    from server.engine_rebuild.request_self_heal import (
        _label, notice_text, remembered_notice_text)
    for text in (notice_text(_label(name)), remembered_notice_text(_label(name))):
        assert text.isascii() and "\n" not in text and "HyperRelay" in text
        assert "_" not in text and not re.search(r"\w\.\w", text), text
        for part in name.replace("-", ".").split("."):
            if len(part) > 3 and part not in ("thinking",) and part != (words or ""):
                assert part not in text, (part, text)
        if words:
            assert words in text, text
