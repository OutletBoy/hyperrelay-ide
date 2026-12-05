"""keypool-a1: one provider id in both vocabularies, AIza keys probe both
Google surfaces, and a probe limited to a pool's provider.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-rotation-in-the-engine.md
(decisions 8 and 9, fold 9). Fixture keys only; every probe is a fake.
"""
from __future__ import annotations

import asyncio

import pytest

from server.engine_rebuild.capabilities import detection
from server.engine_rebuild.capabilities.detection import (
    DETECTION_TABLE, classify_key_prefix, detector_provider, probe_for_provider,
    store_provider,
)

AIZA = "AIzaSyFIXTURE" + "x" * 26
SK = "sk-FIXTUREabc123def456ghi789"
SK_ANT = "sk-ant-FIXTUREabc123def456"
AQ = "AQ.FIXTURE" + "y" * 43


# --------------------------------------------------------------- normaliser

def test_store_id_of_the_ai_studio_row_is_google():
    assert store_provider("google_ai_studio") == "google"


def test_detector_id_of_the_store_google_is_ai_studio():
    assert detector_provider("google") == "google_ai_studio"


@pytest.mark.parametrize("row", DETECTION_TABLE, ids=lambda r: r.provider)
def test_every_detector_row_round_trips(row):
    assert detector_provider(store_provider(row.provider)) == row.provider


def test_store_ids_are_the_saved_key_store_ids():
    """Every store id the normaliser emits is one the saved-key store knows
    (api_key_store.PROVIDER_LABELS) -- the two tables never drift apart."""
    from server.api_key_store import PROVIDER_LABELS
    for row in DETECTION_TABLE:
        assert store_provider(row.provider) in PROVIDER_LABELS


def test_negative_an_unknown_provider_passes_through_unchanged():
    assert store_provider("groq") == "groq"
    assert detector_provider("groq") == "groq"


def test_normaliser_is_case_and_space_tolerant():
    assert detector_provider("  Google ") == "google_ai_studio"
    assert store_provider("GOOGLE_AI_STUDIO") == "google"


def test_normaliser_never_crashes_on_junk():
    assert store_provider(None) == ""
    assert detector_provider(42) == ""


def test_adapter_lookup_uses_the_normaliser():
    """agent_key_detect's google -> google_ai_studio line is the normaliser
    now (fold 9): a store 'google' record refreshes through AI Studio, and a
    store id with no adapter still resolves to nothing."""
    from server.routes.agent_key_detect import _adapter_key_for_record
    assert _adapter_key_for_record({"provider": "google", "model": "gemini-2.5-flash"}) \
        == "google_ai_studio"
    assert _adapter_key_for_record({"provider": "google_ai_studio", "model": "gemini-2.5-flash"}) \
        == "google_ai_studio"
    assert _adapter_key_for_record({"provider": "groq", "model": "x"}) == ""


# The table _adapter_key_for_record held before keypool-a1, copied from
# agent_key_detect.py at 71591b58b: the fold changes how it is written, never
# an answer (fix round 1: Check key and the Add-a-model list run through it).
_ADAPTER_BEFORE_A1 = {
    "anthropic": "anthropic", "google": "google_ai_studio", "google_ai_studio": "google_ai_studio",
    "vertex": "vertex", "openai": "openai", "deepseek": "deepseek", "xai": "xai",
    "ollama": "ollama", "lmstudio": "lmstudio", "openai_compat": "openai_compat",
}


@pytest.mark.parametrize("provider", sorted(_ADAPTER_BEFORE_A1) + ["groq", "azure", "", "Anthropic "])
def test_adapter_answers_are_the_same_as_before_the_fold(provider):
    from server.routes.agent_key_detect import _adapter_key_for_record
    expected = _ADAPTER_BEFORE_A1.get(provider.strip().lower(), "")
    assert _adapter_key_for_record({"provider": provider, "model": "some-model"}) == expected


# ----------------------------------------------- AIza probes both surfaces

def test_aiza_prefix_names_both_google_surfaces():
    assert classify_key_prefix(AIZA) == ["google_ai_studio", "vertex"]


def test_negative_a_specific_prefix_outside_google_stays_single():
    assert classify_key_prefix(SK_ANT) == ["anthropic"]


def test_aiza_key_that_answers_vertex_only_detects_as_vertex(monkeypatch):
    async def fake(row, key):
        return 200 if row.provider == "vertex" else 403
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(detection.detect_provider_for_key(AIZA))
    assert result.provider == "vertex"


def test_aiza_key_that_answers_ai_studio_only_detects_as_ai_studio(monkeypatch):
    async def fake(row, key):
        return 200 if row.provider == "google_ai_studio" else 403
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(detection.detect_provider_for_key(AIZA))
    assert result.provider == "google_ai_studio"


# --------------------------------------------- the provider-limited probe

def _recording(status_by_provider):
    seen = []

    async def fake(row, key):
        seen.append(row.provider)
        return status_by_provider.get(row.provider, 404)
    return seen, fake


def test_pool_probe_sends_the_key_to_the_pools_provider_only(monkeypatch):
    seen, fake = _recording({"openai": 200, "deepseek": 200})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(SK, "openai"))
    assert result.ok and result.provider == "openai" and result.status == 200
    assert seen == ["openai"]


def test_pool_probe_accepts_the_store_vocabulary(monkeypatch):
    seen, fake = _recording({"google_ai_studio": 200})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(AQ, "google"))
    assert result.ok and seen == ["google_ai_studio"]


def test_pool_probe_of_an_aiza_key_into_a_vertex_pool_probes_vertex(monkeypatch):
    seen, fake = _recording({"vertex": 200})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(AIZA, "vertex"))
    assert result.ok and seen == ["vertex"]


def test_negative_another_providers_prefix_is_refused_without_any_call(monkeypatch):
    seen, fake = _recording({})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(SK_ANT, "google"))
    assert not result.ok and seen == []
    assert result.looks_like == ("anthropic",)


def test_negative_a_failed_probe_is_not_ok(monkeypatch):
    seen, fake = _recording({"google_ai_studio": 403})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(AQ, "google"))
    assert not result.ok and result.status == 403 and result.looks_like == ()


def test_unknown_provider_probe_makes_no_call_and_never_crashes(monkeypatch):
    seen, fake = _recording({})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider(SK, "groq"))
    assert not result.ok and not result.known and seen == []


def test_empty_key_probe_makes_no_call(monkeypatch):
    seen, fake = _recording({})
    monkeypatch.setattr(detection, "_probe_one", fake)
    result = asyncio.run(probe_for_provider("   ", "openai"))
    assert not result.ok and seen == []
