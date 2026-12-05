"""Epic B Slice B4-i -- detection + adapters tripwires.

Oracle = spec Sec 7 + the fetch-verified endpoint shapes (spec Sec 3),
re-verified against current official docs at build (2026-07-11) -- NEVER the
code under test (ADR-022). Zero live network: every probe/fetch is
monkeypatched or fixture-fed.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.capabilities.detection import (
    DETECTION_TABLE, classify_key_prefix, detect_provider_for_key,
)


def test_prefix_classification():
    assert classify_key_prefix("sk-ant-abc123def456ghi789") == ["anthropic"]
    # keypool-a1 (brief point 28): an AIza key may be a Google Cloud key too,
    # so it is probed on both Google surfaces (AI Studio first).
    assert classify_key_prefix("AIzaSyA" + "x" * 32) == ["google_ai_studio", "vertex"]
    assert classify_key_prefix("xai-abc123def456ghi789jkl") == ["xai"]
    # THE COLLISION: bare sk- is ambiguous between openai and deepseek
    assert set(classify_key_prefix("sk-abc123def456ghi789jkl")) == {"openai", "deepseek"}
    # Vertex express-mode key prefix ("AQ.") was UNCONFIRMABLE against current
    # official docs (docs show only a YOUR_API_KEY placeholder), so per plan
    # addendum R8 the vertex row ships probe-only (prefix="") -- an AQ.-shaped
    # key falls through to the unknown-shape branch and is resolved by stage-2
    # evidence, with vertex among the probed candidates.
    aq = classify_key_prefix("AQ.mockvertexkey123456")
    assert "vertex" in aq and len(aq) >= 5
    # unknown prefix -> every probe-able provider (evidence decides)
    assert len(classify_key_prefix("weird-key-shape")) >= 5


def test_detection_table_is_data_extensible():
    """A future provider = one adapter + one table row (spec Sec 7)."""
    for row in DETECTION_TABLE:
        assert row.provider and row.probe_url and row.probe_method in ("GET", "POST")


@pytest.mark.asyncio
async def test_detect_resolves_sk_collision_by_evidence(monkeypatch):
    """Stage 2: parallel zero-cost probes; whichever returns 200 wins.
    Mock the transport -- no live network in tests."""
    from server.engine_rebuild.capabilities import detection as det

    async def fake_probe(row, api_key):
        return 200 if row.provider == "deepseek" else 401

    monkeypatch.setattr(det, "_probe_one", fake_probe)
    result = await detect_provider_for_key("sk-ambiguous123456789")
    assert result.provider == "deepseek"
    assert result.confidence == "endpoint-validated"


@pytest.mark.asyncio
async def test_detect_all_fail_returns_honest_none(monkeypatch):
    from server.engine_rebuild.capabilities import detection as det

    async def fake_probe(row, api_key):
        return 401

    monkeypatch.setattr(det, "_probe_one", fake_probe)
    result = await detect_provider_for_key("sk-badkey123456789012")
    assert result.provider is None
    assert result.statuses  # per-provider status map for the diagnostic


@pytest.mark.asyncio
async def test_detect_dual_valid_prefers_vertex(monkeypatch):
    """Gemini dual-surface (AI-Studio + Vertex both 200) -> prefer vertex
    (agent_probe tiebreak precedent -- spec Sec 7)."""
    from server.engine_rebuild.capabilities import detection as det

    async def fake_probe(row, api_key):
        return 200 if row.provider in ("google_ai_studio", "vertex") else 401

    monkeypatch.setattr(det, "_probe_one", fake_probe)
    # AQ.-shaped key probes all candidates; both google surfaces answer
    result = await detect_provider_for_key("AQ.dualvalidkey123456")
    assert result.provider == "vertex"
    assert result.confidence == "endpoint-validated"


# ---------------------------------------------------------------------------
# Task 2 -- adapter mapping (fixture-driven, no live network). Fixtures are
# built from the spec Sec 3 shapes, re-verified against current official docs
# 2026-07-11 (Anthropic capability tree + Google limits/thinking confirmed).
# ---------------------------------------------------------------------------

ANTHROPIC_FIXTURE = {
    "data": [{
        "type": "model", "id": "claude-test-9",
        "display_name": "Claude Test 9",
        "max_input_tokens": 500000, "max_tokens": 32000,
        "capabilities": {
            "thinking": {"supported": True,
                          "types": {"adaptive": {"supported": True},
                                    "enabled": {"supported": True}}},
            "effort": {"low": {"supported": True}, "medium": {"supported": True},
                        "high": {"supported": True}, "xhigh": {"supported": True},
                        "max": {"supported": False}},
            "image_input": {"supported": True},
            "pdf_input": {"supported": True},
            "structured_outputs": {"supported": True},
        },
    }],
    "has_more": False,
}


def test_anthropic_adapter_maps_capability_tree():
    from server.engine_rebuild.capabilities.adapters.anthropic import map_models
    models = map_models(ANTHROPIC_FIXTURE)
    assert len(models) == 1
    m = models[0]
    assert m.model_id == "claude-test-9"
    assert m.display_name == "Claude Test 9"
    assert m.axes["context_window"] == 500000
    assert m.axes["max_output_tokens"] == 32000
    assert m.axes["thinking_supported"] is True
    assert m.axes["thinking_adaptive"] is True
    assert m.axes["effort_supported"] is True
    assert m.axes["effort_tiers"] == ["low", "medium", "high", "xhigh"]
    assert m.axes["vision"] is True
    assert m.axes["pdf_input"] is True
    assert m.axes["structured_outputs"] is True
    # NO search axis from Anthropic metadata (its tree does not report search;
    # search rides the L3 family entry -- spec Sec 6 honest degradation + R3)
    assert "native_search" not in m.axes
    assert "search_via_responses_api" not in m.axes
    assert "search_max_uses_supported" not in m.axes


def test_anthropic_adapter_rejects_garbage_numerics():
    bad = {"data": [{"type": "model", "id": "m", "max_input_tokens": -5,
                      "max_tokens": 0}], "has_more": False}
    from server.engine_rebuild.capabilities.adapters.anthropic import map_models
    m = map_models(bad)[0]
    assert "context_window" not in m.axes      # rejected per-field
    assert "max_output_tokens" not in m.axes


def test_anthropic_display_name_is_raw_passthrough_in_b4i():
    """R11-2: B4-i adapters carry display_name RAW (no sanitize/cap); the
    B4-ii cache writer is the SINGLE sanitization point. This tripwire locks
    that boundary -- if a sanitizer ever creeps into B4-i, this fails."""
    raw_name = "Claude\n<b>Evil</b> " + "x" * 200
    fixture = {"data": [{"type": "model", "id": "m", "display_name": raw_name,
                          "max_input_tokens": 1000, "max_tokens": 100}],
               "has_more": False}
    from server.engine_rebuild.capabilities.adapters.anthropic import map_models
    assert map_models(fixture)[0].display_name == raw_name


GOOGLE_FIXTURE = {
    "models": [
        {"name": "models/gemini-test-9", "displayName": "Gemini Test 9",
         "inputTokenLimit": 1000000, "outputTokenLimit": 8192,
         "maxTemperature": 2.0, "thinking": True,
         "supportedGenerationMethods": ["generateContent", "countTokens"]},
        {"name": "models/embed-1", "displayName": "Embed 1",
         "inputTokenLimit": 2048, "outputTokenLimit": 1,
         "supportedGenerationMethods": ["embedContent"]},
    ],
}


def test_google_adapter_maps_limits_and_thinking():
    from server.engine_rebuild.capabilities.adapters.google import map_models
    models = map_models(GOOGLE_FIXTURE)
    # embedder (no generateContent) is SKIPPED
    assert len(models) == 1
    m = models[0]
    assert m.model_id == "gemini-test-9"       # "models/" stripped
    assert m.display_name == "Gemini Test 9"
    assert m.axes["context_window"] == 1000000
    assert m.axes["max_output_tokens"] == 8192
    assert m.axes["temperature_max"] == 2.0    # float preserved, not truncated
    assert m.axes["thinking_supported"] is True
    # google reports a plain thinking boolean -- no adaptive sub-type, no vision
    # evidence, and a generateContent method is NOT tool-calling evidence
    assert "thinking_adaptive" not in m.axes
    assert "vision" not in m.axes
    assert "tool_calling" not in m.axes


def test_google_adapter_never_emits_search_axes():
    """R3 SAFETY (symmetric to the anthropic assert): google/anthropic feed
    _SEARCH_HANDLER_PROVIDERS, so a mistaken L2 search axis on a gemini model
    would pass handler_gate and misroute native search to /v1/responses. The
    google adapter MUST NEVER emit ANY of the three search axes."""
    from server.engine_rebuild.capabilities.adapters.google import map_models
    m = map_models(GOOGLE_FIXTURE)[0]
    assert "native_search" not in m.axes
    assert "search_via_responses_api" not in m.axes
    assert "search_max_uses_supported" not in m.axes


XAI_FIXTURE = {
    "models": [
        {"id": "grok-test-9", "input_modalities": ["text", "image"],
         "output_modalities": ["text"], "search_price": 25,
         "aliases": ["grok-latest"]},
        {"id": "grok-text-only", "input_modalities": ["text"],
         "output_modalities": ["text"]},
    ],
}


def test_xai_adapter_maps_modalities_and_search_price():
    from server.engine_rebuild.capabilities.adapters.xai import map_models
    models = map_models(XAI_FIXTURE)
    assert [m.model_id for m in models] == ["grok-test-9", "grok-text-only"]
    m0, m1 = models
    # image input modality -> vision
    assert m0.axes["vision"] is True
    # opus55bridge D7 (modelsense) supersedes the B4 reading: the xAI page
    # documents search_price as "Price of the search in USD cents per 100
    # million searches" -- a price every language model carries, not a
    # statement that the model searches (it would have switched search on
    # for grok-3, which cannot). Search axes now come from the manifest.
    assert "native_search" not in m0.axes
    assert "search_via_responses_api" not in m0.axes
    # aliases are carried beside the id; /v1/language-models has no window
    assert m0.aliases == ("grok-latest",)
    assert "context_window" not in m0.axes
    assert "vision" not in m1.axes
    assert "native_search" not in m1.axes


OPENAI_FIXTURE = {"data": [{"id": "gpt-test-9", "object": "model",
                            "owned_by": "openai"}]}
DEEPSEEK_FIXTURE = {"data": [{"id": "deepseek-test-9", "object": "model",
                              "owned_by": "deepseek"}]}


def test_bare_adapter_is_existence_only():
    from server.engine_rebuild.capabilities.adapters.bare import map_models
    for fixture, expect in ((OPENAI_FIXTURE, "gpt-test-9"),
                            (DEEPSEEK_FIXTURE, "deepseek-test-9")):
        models = map_models(fixture)
        assert [m.model_id for m in models] == [expect]   # ids verbatim
        assert models[0].axes == {}                        # existence-only
        assert models[0].display_name == ""


def test_adapter_registry_covers_all_six_cloud_providers():
    from server.engine_rebuild.capabilities.adapters import ADAPTERS
    # The six cloud provider adapters (B4) -- still the complete cloud set.
    assert {"anthropic", "google_ai_studio", "vertex",
            "xai", "openai", "deepseek"} <= set(ADAPTERS)
    # B6-a2 sanctioned tripwire evolution (ADR-029): the registry now ALSO carries
    # the three local runtime adapters. Exact-set guard preserved at the new size
    # so an UNEXPECTED adapter still fails the tripwire.
    assert set(ADAPTERS) == {"anthropic", "google_ai_studio", "vertex",
                             "xai", "openai", "deepseek",
                             "ollama", "lmstudio", "openai_compat"}
    for fn in ADAPTERS.values():
        assert callable(fn)


@pytest.mark.parametrize("adapter_mod,list_key", [
    ("anthropic", "data"), ("google", "models"),
    ("xai", "models"), ("bare", "data"),
])
def test_malformed_entries_skipped_never_crash(adapter_mod, list_key):
    """CQ B4-i finding-1 tripwire: a structurally malformed (non-dict) list
    entry is SKIPPED, never an uncaught AttributeError (spec Sec 10
    reject-per-field philosophy extended per-ENTRY). Valid siblings survive."""
    import importlib
    mod = importlib.import_module(
        f"server.engine_rebuild.capabilities.adapters.{adapter_mod}")
    valid = {"anthropic": {"type": "model", "id": "ok-model"},
             "google": {"name": "models/ok-model",
                        "supportedGenerationMethods": ["generateContent"]},
             "xai": {"id": "ok-model"},
             "bare": {"id": "ok-model"}}[adapter_mod]
    raw = {list_key: ["not-a-dict", 42, None, valid]}
    models = mod.map_models(raw)   # must not raise
    assert [m.model_id for m in models] == ["ok-model"]


def test_aq_prefix_is_never_mapped_to_any_provider():
    """FIELD-CONFIRMED AMBIGUOUS (LA observation 2026-07-12): newly-issued
    Google AI-STUDIO keys ALSO begin "AQ." -- Google moved both key classes to
    the format. Mapping AQ. to vertex (the once-banked "prefix tighten") would
    RESTRICT probes and hard-fail every new AI-Studio key (403 on the lone
    vertex probe -> DETECT_FAILED). An AQ.-shaped key must classify as
    unknown-shape -> probe ALL providers -> evidence decides."""
    from server.engine_rebuild.capabilities.detection import (
        DETECTION_TABLE, classify_key_prefix)

    assert not any(r.prefix.startswith("AQ") for r in DETECTION_TABLE), (
        "no DETECTION_TABLE row may ever claim the ambiguous 'AQ.' prefix")
    candidates = classify_key_prefix("AQ.some-new-format-google-key")
    assert set(candidates) == {r.provider for r in DETECTION_TABLE}, (
        "an AQ.-shaped key must fall to probe-all so evidence resolves it")
