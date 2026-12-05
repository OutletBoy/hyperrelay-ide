"""C3 -- the cost dashboard's revival as the READ side of the C2 telemetry record.

The 2026-07-07 audit found this dashboard WRITER-LESS: it read a
``cost_telemetry.jsonl`` nothing produced, so it rendered an empty page forever
and no one could tell that from "caching is not working". C2 landed the record;
C3 gives it a reader.

SCOPE, HELD DELIBERATELY NARROW: this aggregates ONLY what
``CacheTelemetryRecord`` already carries. No new metric is invented here -- a
dashboard that computes a number the record cannot justify is how a measurement
surface starts lying, and the whole point of this chain is measured-not-assumed.

The switch-rate split is the one thing that looks like a new metric and is not:
spec acceptance (i) requires the hit ratio be readable split by agent-switch and
mode-switch presence, and both flags are fields ON the record. Without that
split the ratio is noise -- a mode-hopping session and a single-agent session
have completely different honest ceilings.
"""

from __future__ import annotations

import pytest

from server.engine_rebuild.cache_telemetry import (
    record_cache_usage,
    reset_cache_telemetry,
)
from server.services.cache_telemetry_summary import summarize_cache_records


@pytest.fixture(autouse=True)
def _clean_telemetry():
    """Without this, one test's records decide the next test's totals."""
    reset_cache_telemetry()
    yield
    reset_cache_telemetry()


def _record(**overrides):
    payload = {
        "provider": "anthropic",
        "model": "claude-opus-5",
        "session_id": "win-1",
        "agent_id": "agent-a",
        "mode": "code",
        "markers_emitted": 3,
        "cache_written_tokens": 0,
        "cache_read_tokens": 0,
        "uncached_input_tokens": 0,
        "source_fields": ("cache_creation_input_tokens", "cache_read_input_tokens"),
    }
    payload.update(overrides)
    return record_cache_usage(**payload)


def test_empty_record_stream_summarizes_to_explicit_zeros_not_an_error():
    """An empty dashboard must be legible as "nothing measured yet"."""
    summary = summarize_cache_records([])

    assert summary["record_count"] == 0
    assert summary["totals"]["cache_read_tokens"] == 0
    assert summary["totals"]["cache_written_tokens"] == 0
    assert summary["totals"]["hit_ratio"] == 0.0
    assert summary["by_provider"] == {}


def test_totals_sum_exactly_the_fields_the_record_carries():
    _record(cache_written_tokens=1000, cache_read_tokens=0, uncached_input_tokens=50)
    _record(cache_written_tokens=0, cache_read_tokens=900, uncached_input_tokens=40)

    summary = summarize_cache_records()

    assert summary["record_count"] == 2
    assert summary["totals"]["cache_written_tokens"] == 1000
    assert summary["totals"]["cache_read_tokens"] == 900
    assert summary["totals"]["uncached_input_tokens"] == 90


def test_hit_ratio_is_reads_over_total_input_accounted():
    """reads / (reads + writes + uncached) -- every input token is in one bucket."""
    _record(cache_written_tokens=0, cache_read_tokens=750, uncached_input_tokens=250)

    summary = summarize_cache_records()

    assert summary["totals"]["hit_ratio"] == pytest.approx(0.75)


def test_per_provider_breakdown_keeps_providers_separate():
    _record(provider="anthropic", cache_read_tokens=500, uncached_input_tokens=100)
    _record(provider="deepseek", model="deepseek-v4-pro", markers_emitted=0,
            cache_read_tokens=200, uncached_input_tokens=800)

    summary = summarize_cache_records()

    assert set(summary["by_provider"]) == {"anthropic", "deepseek"}
    assert summary["by_provider"]["anthropic"]["cache_read_tokens"] == 500
    assert summary["by_provider"]["deepseek"]["cache_read_tokens"] == 200


def test_hit_ratio_is_split_by_switch_presence_per_acceptance_i():
    """Spec acceptance (i). The split is what makes the ratio interpretable.

    A turn following an agent or mode switch is a STRUCTURALLY uncacheable turn
    (the Team Protocol re-renders history per agent; a mode change swaps the tool
    array). Averaging those in with steady-state turns understates the cache and
    invites "fixing" something that is working correctly.
    """
    # Steady-state turns on one agent/mode: warm reads.
    _record(cache_read_tokens=900, uncached_input_tokens=100)
    _record(cache_read_tokens=900, uncached_input_tokens=100)
    # A mode switch on the same window: a full re-write, zero reads.
    _record(mode="plan", cache_written_tokens=1000, uncached_input_tokens=0)

    summary = summarize_cache_records()

    steady = summary["by_switch"]["steady_state"]
    switched = summary["by_switch"]["followed_switch"]

    assert steady["record_count"] == 2
    assert switched["record_count"] == 1
    assert steady["hit_ratio"] > switched["hit_ratio"]
    assert switched["cache_read_tokens"] == 0


def test_floor_suspect_records_are_surfaced_never_silent():
    """P-2's verdict must reach the dashboard, or the self-check is decorative."""
    # markers emitted, nothing written, nothing read == the documented signature
    # of a provider silently declining to cache.
    _record(markers_emitted=2, cache_written_tokens=0, cache_read_tokens=0,
            uncached_input_tokens=300)

    summary = summarize_cache_records()

    assert summary["floor_suspect_count"] == 1
    assert "claude-opus-5" in summary["floor_suspect_models"]


def test_a_healthy_switch_does_not_register_as_floor_suspect():
    """Spec acceptance (k), read through the dashboard.

    An invalidation is a WRITE, so it fails the ``written == 0`` half of the
    signature. If a mode toggle showed up here as a floor suspect, the one
    warning carrying the future-proofing story would fire during healthy
    operation -- and a warning like that is one you train yourself to ignore.
    """
    _record(cache_read_tokens=900, uncached_input_tokens=100)
    _record(mode="plan", cache_written_tokens=1200, uncached_input_tokens=0)
    _record(agent_id="agent-b", cache_written_tokens=1500, uncached_input_tokens=0)

    summary = summarize_cache_records()

    assert summary["floor_suspect_count"] == 0
    assert summary["by_switch"]["followed_switch"]["record_count"] == 2


def test_summary_reads_the_live_record_buffer_when_given_no_argument():
    """The wiring proof: the dashboard sees what the engine actually recorded.

    A summarizer that only ever aggregates a list handed to it by a test is not
    connected to anything.
    """
    _record(cache_read_tokens=640, uncached_input_tokens=60)

    summary = summarize_cache_records()

    assert summary["record_count"] == 1
    assert summary["totals"]["cache_read_tokens"] == 640


def test_source_fields_are_reported_per_provider_for_auditability():
    """The Sec 14 audit trail survives all the way to the read side.

    A reviewer looking at the dashboard can see WHICH provider field produced a
    number without opening a bridge -- which is the whole reason the record
    carries ``source_fields`` at all.
    """
    _record(provider="xai", model="grok-4.5", markers_emitted=0,
            cache_read_tokens=7500, uncached_input_tokens=500,
            source_fields=("prompt_tokens_details.cached_tokens",))

    summary = summarize_cache_records()

    assert summary["by_provider"]["xai"]["source_fields"] == [
        "prompt_tokens_details.cached_tokens",
    ]
