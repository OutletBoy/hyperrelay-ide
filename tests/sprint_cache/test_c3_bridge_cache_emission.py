"""C3 -- the WIRING proof: each bridge actually EMITS the cache receipt.

Separate from ``test_c3_provider_cache_mappings`` on purpose.  That file proves
the MAPPINGS are correct; a mapping can be perfectly correct and never called,
and the failure mode of an uncalled mapping is silence -- indistinguishable from
a provider that has no caching at all.  These tests drive each bridge's real
usage-extraction entry point and assert the event comes out the other side.

They also pin the one-shot gate.  Every one of these APIs may re-send usage on
multiple chunks as a rolling total; ungated, the cache numbers would be counted
once per carrier chunk.  That is worse than the equivalent bug on the plain token
counters, because these numbers feed the cost dashboard and the floor
self-check -- an inflated read count reads as caching working better than it is.
"""

from __future__ import annotations

import pytest

from server.engine_rebuild.stream_events import CacheTokensUsed
from server.engine_rebuild.usage_gate import UsageGate


def _cache_events(events):
    return [event for event in events if isinstance(event, CacheTokensUsed)]


# ---------------------------------------------------------------------------
# OpenAI Chat Completions
# ---------------------------------------------------------------------------

def test_openai_bridge_emits_cache_event_from_usage_block():
    from server.engine_rebuild.openai_stream import _harvest_usage

    events = _harvest_usage(
        {
            "prompt_tokens": 2006,
            "completion_tokens": 300,
            "prompt_tokens_details": {"cached_tokens": 1920},
        },
        UsageGate(),
    )

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 1920


def test_openai_bridge_gates_cache_event_to_one_per_turn():
    """A rolling-total re-send must not double-count the cache numbers."""
    from server.engine_rebuild.openai_stream import _harvest_usage

    gate = UsageGate()
    block = {
        "prompt_tokens": 2006,
        "prompt_tokens_details": {"cached_tokens": 1920},
    }

    first = _cache_events(_harvest_usage(block, gate))
    second = _cache_events(_harvest_usage(block, gate))

    assert len(first) == 1
    assert second == [], "cache receipt re-emitted on a second usage chunk"


def test_openai_bridge_emits_no_cache_event_for_ollama_shaped_usage():
    """Ollama shares this bridge and documents no prompt caching.

    Its usage block carries no details container, so the honest outcome is no
    event -- not a zero row attributed to a local model, which would be
    byte-identical to a genuine declined-to-cache reading.
    """
    from server.engine_rebuild.openai_stream import _harvest_usage

    events = _harvest_usage(
        {"prompt_tokens": 1200, "completion_tokens": 40, "total_tokens": 1240},
        UsageGate(),
    )

    assert _cache_events(events) == []


# ---------------------------------------------------------------------------
# OpenAI Responses
# ---------------------------------------------------------------------------

def test_responses_bridge_emits_cache_event_from_input_tokens_details():
    from server.engine_rebuild.responses_stream import _UsageEmitter, _extract_usage

    events = _extract_usage(
        {
            "input_tokens": 5000,
            "output_tokens": 120,
            "input_tokens_details": {"cached_tokens": 4608},
        },
        _UsageEmitter(),
    )

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 4608
    assert cache[0].uncached_input_tokens == 392


def test_responses_bridge_gates_cache_event_to_one_per_turn():
    from server.engine_rebuild.responses_stream import _UsageEmitter, _extract_usage

    emitter = _UsageEmitter()
    block = {"input_tokens": 5000, "input_tokens_details": {"cached_tokens": 4608}}

    assert len(_cache_events(_extract_usage(block, emitter))) == 1
    assert _cache_events(_extract_usage(block, emitter)) == []


# ---------------------------------------------------------------------------
# xAI
# ---------------------------------------------------------------------------

def test_xai_bridge_emits_cache_event_closing_the_2026_07_07_gap():
    """xAI reported NO cache metric before C3, by design of the stale oracle."""
    from server.engine_rebuild.xai_stream import _UsageEmitter, _extract_usage

    events = _extract_usage(
        {
            "prompt_tokens": 8000,
            "completion_tokens": 200,
            "prompt_tokens_details": {"cached_tokens": 7500},
        },
        _UsageEmitter(),
    )

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 7500
    assert cache[0].cache_written_tokens == 0


def test_xai_bridge_gates_cache_event_to_one_per_turn():
    from server.engine_rebuild.xai_stream import _UsageEmitter, _extract_usage

    emitter = _UsageEmitter()
    block = {"prompt_tokens": 8000, "prompt_tokens_details": {"cached_tokens": 7500}}

    assert len(_cache_events(_extract_usage(block, emitter))) == 1
    assert _cache_events(_extract_usage(block, emitter)) == []


# ---------------------------------------------------------------------------
# DeepSeek
# ---------------------------------------------------------------------------

def test_deepseek_bridge_emits_cache_event_and_never_a_phantom_write():
    from server.engine_rebuild.deepseek_stream import _UsageEmitter, _harvest_usage

    events = _harvest_usage(
        {
            "prompt_tokens": 3000,
            "completion_tokens": 90,
            "prompt_cache_hit_tokens": 2816,
            "prompt_cache_miss_tokens": 184,
        },
        _UsageEmitter(),
    )

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 2816
    assert cache[0].uncached_input_tokens == 184
    assert cache[0].cache_written_tokens == 0


def test_deepseek_bridge_gates_cache_event_to_one_per_turn():
    from server.engine_rebuild.deepseek_stream import _UsageEmitter, _harvest_usage

    emitter = _UsageEmitter()
    block = {
        "prompt_tokens": 3000,
        "prompt_cache_hit_tokens": 2816,
        "prompt_cache_miss_tokens": 184,
    }

    assert len(_cache_events(_harvest_usage(block, emitter))) == 1
    assert _cache_events(_harvest_usage(block, emitter)) == []


# ---------------------------------------------------------------------------
# Google AI Studio
# ---------------------------------------------------------------------------

class _FakeChunk:
    def __init__(self, meta):
        self.usage_metadata = meta


class _FakeMeta:
    def __init__(self, prompt, cached, candidates=None):
        self.prompt_token_count = prompt
        self.cached_content_token_count = cached
        self.candidates_token_count = candidates


def test_google_bridge_emits_cache_event_from_usage_metadata():
    from server.engine_rebuild.google_stream import _extract_usage

    events = _extract_usage(
        _FakeChunk(_FakeMeta(prompt=10_000, cached=8_192, candidates=50)),
        UsageGate(),
    )

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 8192
    assert cache[0].uncached_input_tokens == 1808


def test_google_bridge_gates_cache_event_across_rolling_chunks():
    """Gemini re-sends usage_metadata on multiple chunks as a rolling total."""
    from server.engine_rebuild.google_stream import _extract_usage

    gate = UsageGate()
    chunk = _FakeChunk(_FakeMeta(prompt=10_000, cached=8_192, candidates=50))

    assert len(_cache_events(_extract_usage(chunk, gate))) == 1
    assert _cache_events(_extract_usage(chunk, gate)) == []


def test_google_bridge_emits_no_cache_event_when_model_reports_none():
    from server.engine_rebuild.google_stream import _extract_usage

    events = _extract_usage(
        _FakeChunk(_FakeMeta(prompt=900, cached=None, candidates=10)),
        UsageGate(),
    )

    assert _cache_events(events) == []


# ---------------------------------------------------------------------------
# Vertex
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_vertex_bridge_emits_cache_event_from_rest_usage_metadata():
    from server.engine_rebuild.vertex_stream import _extract_usage

    events = [
        event
        async for event in _extract_usage(
            {
                "usageMetadata": {
                    "promptTokenCount": 6000,
                    "candidatesTokenCount": 80,
                    "cachedContentTokenCount": 2048,
                },
            },
            UsageGate(),
        )
    ]

    cache = _cache_events(events)
    assert len(cache) == 1
    assert cache[0].cache_read_tokens == 2048
    assert cache[0].uncached_input_tokens == 3952


@pytest.mark.asyncio
async def test_vertex_bridge_gates_cache_event_across_rolling_chunks():
    """Vertex attaches usageMetadata to EVERY SSE chunk -- the gate is load-bearing."""
    from server.engine_rebuild.vertex_stream import _extract_usage

    gate = UsageGate()
    parsed = {
        "usageMetadata": {
            "promptTokenCount": 6000,
            "cachedContentTokenCount": 2048,
        },
    }

    first = [event async for event in _extract_usage(parsed, gate)]
    second = [event async for event in _extract_usage(parsed, gate)]

    assert len(_cache_events(first)) == 1
    assert _cache_events(second) == []


# ===========================================================================
# Anti-monolith tripwires for the two bridges this slice grew (CQ finding,
# 2026-07-28)
# ===========================================================================
# CONSISTENCY, not novelty: `dynamic_registry.py` (737) and
# `anthropic_stream.py` (625) already carry hard-ceiling tripwires, both added
# THIS sprint after the same reasoning. `responses_stream.py` and
# `google_stream.py` were already past the Sec 9 ~700 soft limit BEFORE this
# slice and C3 added to both -- the identical situation -- and got no guard.
# The unguarded pair included the LARGEST of the four files.
#
# HARD CEILING ONLY, matching the ruling recorded on the sibling tripwires:
# the soft limit is a plan-to-refactor signal, not a test failure, and a soft
# assert here would fail today on files whose size predates this slice.

import pathlib


def _line_count(module_name: str) -> int:
    src = pathlib.Path("server/engine_rebuild") / module_name
    return len(src.read_text(encoding="utf-8").splitlines())


def test_responses_stream_line_count_tripwire():
    """Largest of the four sibling bridges and the only one that was
    unguarded. The agreed split when this fires: the request-parameter
    assembly moves out, the event normalizer stays -- the same cut
    `anthropic_stream` took under C2-T."""
    count = _line_count("responses_stream.py")
    assert count < 1000, (
        f"responses_stream.py is {count} lines -- past the Sec 9 hard "
        f"ceiling. Extract the request-parameter assembly BEFORE adding "
        f"more logic; do not raise this limit."
    )


def test_google_stream_line_count_tripwire():
    """Same guard, same reason, same agreed split."""
    count = _line_count("google_stream.py")
    assert count < 1000, (
        f"google_stream.py is {count} lines -- past the Sec 9 hard ceiling. "
        f"Extract the request-parameter assembly BEFORE adding more logic; "
        f"do not raise this limit."
    )
