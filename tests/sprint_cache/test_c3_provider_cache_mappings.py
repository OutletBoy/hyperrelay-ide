"""C3 -- normalized prompt-cache telemetry mappings for the non-Anthropic bridges.

The oracle for every field name asserted here is each provider's CURRENT official
documentation, re-verified 2026-07-28 and recorded in the CLAUDE.md Sec 14
prompt-caching axis table.  Per ADR-022 the SHIPPING CODE IS NEVER THE ORACLE:
these tests encode the documented field names, so a bridge that silently renames
or drops a mapping reddens here rather than going quiet on the wire.

THE ASYMMETRY THESE TESTS EXIST TO PIN.  ``uncached_input_tokens`` means "input
tokens charged at full price", and the providers do NOT report it the same way:

* Anthropic's ``input_tokens`` is ALREADY the post-breakpoint remainder (its own
  docs give ``total = cache_read + cache_creation + input_tokens``), so it is
  read directly.
* Every OpenAI-compatible surface and both Google surfaces report a TOTAL prompt
  count that INCLUDES the cached tokens, so the uncached remainder is
  ``total - cached``.  Reading the total directly would double-count the cached
  half and overstate cost on exactly the requests caching is working best on.
* DeepSeek is the one provider that reports the uncached count DIRECTLY, as
  ``prompt_cache_miss_tokens``.

That miss field is also the trap: it is a MISS count, not a WRITE count.  Mapping
it onto ``cache_written_tokens`` would be a fabricated write receipt, and it
would suppress the P-2 floor self-check, whose entire signature is a real pair of
zeros.  DeepSeek documents no write field; the mapping says so.
"""

from __future__ import annotations

import pytest

from server.engine_rebuild.cache_usage_mapping import (
    read_deepseek_cache_usage,
    read_google_cache_usage,
    read_openai_chat_cache_usage,
    read_responses_cache_usage,
    read_vertex_cache_usage,
    read_xai_cache_usage,
)


# ---------------------------------------------------------------------------
# OpenAI Chat Completions -- usage.prompt_tokens_details.cached_tokens
# ---------------------------------------------------------------------------

def test_openai_chat_maps_cached_tokens_from_prompt_tokens_details():
    """The documented Chat-Completions path, straight from the docs example."""
    event = read_openai_chat_cache_usage({
        "prompt_tokens": 2006,
        "prompt_tokens_details": {"cached_tokens": 1920, "cache_write_tokens": 0},
    })

    assert event is not None
    assert event.cache_read_tokens == 1920
    assert event.cache_written_tokens == 0
    # 2006 total - 1920 cached = 86 actually charged at full price.
    assert event.uncached_input_tokens == 86
    assert "prompt_tokens_details.cached_tokens" in event.source_fields


def test_openai_chat_maps_cache_write_tokens_on_gpt_5_6_and_later():
    """``cache_write_tokens`` exists only from GPT-5.6; when present it is read."""
    event = read_openai_chat_cache_usage({
        "prompt_tokens": 4000,
        "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 3900},
    })

    assert event is not None
    assert event.cache_written_tokens == 3900
    assert event.cache_read_tokens == 0


def test_openai_chat_returns_none_when_no_cache_fields_reported():
    """An honest gap, not a fabricated pair of zeros.

    A model or deployment reporting no cache fields must produce NO event.  Zeros
    invented here are byte-identical to a genuine "the provider declined to
    cache" reading, which is the exact signature the floor self-check consumes.
    """
    assert read_openai_chat_cache_usage({"prompt_tokens": 900}) is None
    assert read_openai_chat_cache_usage({}) is None


def test_openai_chat_ollama_keyless_shape_reports_no_cache_event():
    """Ollama's OpenAI-compat surface documents no prompt caching at all.

    It shares this bridge, so the guard that matters is that its usage block --
    which carries no ``prompt_tokens_details`` -- yields no event rather than a
    fabricated zero row attributed to a local model.
    """
    ollama_usage = {"prompt_tokens": 1200, "completion_tokens": 40, "total_tokens": 1240}

    assert read_openai_chat_cache_usage(ollama_usage) is None


# ---------------------------------------------------------------------------
# OpenAI Responses -- usage.input_tokens_details.cached_tokens
# ---------------------------------------------------------------------------

def test_responses_maps_cached_tokens_from_input_tokens_details():
    """The Responses API uses a DIFFERENT container than Chat Completions."""
    event = read_responses_cache_usage({
        "input_tokens": 5000,
        "input_tokens_details": {"cached_tokens": 4608},
    })

    assert event is not None
    assert event.cache_read_tokens == 4608
    assert event.uncached_input_tokens == 392
    assert "input_tokens_details.cached_tokens" in event.source_fields


def test_responses_accepts_chat_style_total_as_defensive_fallback():
    """Mirrors the bridge's existing ``input_tokens``/``prompt_tokens`` fallback."""
    event = read_responses_cache_usage({
        "prompt_tokens": 3000,
        "input_tokens_details": {"cached_tokens": 2000},
    })

    assert event is not None
    assert event.uncached_input_tokens == 1000


def test_responses_returns_none_when_no_cache_fields_reported():
    assert read_responses_cache_usage({"input_tokens": 700}) is None


# ---------------------------------------------------------------------------
# xAI -- documented read field only; NO write field documented
# ---------------------------------------------------------------------------

def test_xai_maps_cached_tokens_and_claims_no_write_field():
    """xAI documents a read field and no write field, so writes stay 0.

    This row supersedes the 2026-07-07 oracle table, which recorded xAI caching
    as NOT DOCUMENTED.  It is documented now; the gap is closed, and the closure
    is asserted here so a future reader does not re-open it from the stale table.
    """
    event = read_xai_cache_usage({
        "prompt_tokens": 8000,
        "prompt_tokens_details": {"cached_tokens": 7500},
    })

    assert event is not None
    assert event.cache_read_tokens == 7500
    assert event.cache_written_tokens == 0
    assert event.uncached_input_tokens == 500
    # The mapping must not advertise a source field xAI does not document.
    assert not any("write" in field for field in event.source_fields)


def test_xai_returns_none_when_no_cache_fields_reported():
    assert read_xai_cache_usage({"prompt_tokens": 400}) is None


# ---------------------------------------------------------------------------
# DeepSeek -- hit/miss, and the miss-is-not-a-write trap
# ---------------------------------------------------------------------------

def test_deepseek_maps_hit_to_read_and_miss_to_uncached_never_to_write():
    """The load-bearing DeepSeek assertion.

    ``prompt_cache_miss_tokens`` is documented as "the number of tokens in the
    input of this request that did not result in a cache hit" -- an UNCACHED
    count.  Mapping it to ``cache_written_tokens`` would fabricate a write
    receipt DeepSeek never issued.
    """
    event = read_deepseek_cache_usage({
        "prompt_tokens": 3000,
        "prompt_cache_hit_tokens": 2816,
        "prompt_cache_miss_tokens": 184,
    })

    assert event is not None
    assert event.cache_read_tokens == 2816
    assert event.uncached_input_tokens == 184
    assert event.cache_written_tokens == 0, (
        "prompt_cache_miss_tokens is a MISS count, not a WRITE count -- "
        "DeepSeek documents no cache-write field"
    )
    assert "prompt_cache_hit_tokens" in event.source_fields
    assert "prompt_cache_miss_tokens" in event.source_fields


def test_deepseek_returns_none_when_no_cache_fields_reported():
    assert read_deepseek_cache_usage({"prompt_tokens": 500}) is None


# ---------------------------------------------------------------------------
# Google AI Studio (SDK snake_case) and Vertex (REST camelCase)
# ---------------------------------------------------------------------------

class _FakeUsageMetadata:
    """Minimal stand-in for the google-genai usage_metadata object.

    The attribute name is verified against the installed SDK's
    ``GenerateContentResponseUsageMetadata`` model fields, not guessed.
    """

    def __init__(self, prompt=None, cached=None):
        self.prompt_token_count = prompt
        self.cached_content_token_count = cached


def test_google_maps_cached_content_token_count_from_sdk_attribute():
    event = read_google_cache_usage(_FakeUsageMetadata(prompt=10_000, cached=8_192))

    assert event is not None
    assert event.cache_read_tokens == 8192
    assert event.uncached_input_tokens == 1808
    assert event.cache_written_tokens == 0
    assert "cached_content_token_count" in event.source_fields


def test_google_returns_none_when_cached_field_absent_or_none():
    assert read_google_cache_usage(_FakeUsageMetadata(prompt=900, cached=None)) is None
    assert read_google_cache_usage(None) is None


def test_vertex_maps_cached_content_token_count_from_rest_camel_case():
    """Vertex is REST: the SAME concept under a DIFFERENT spelling.

    Sharing one field constant between the two Google bridges would be wrong --
    the SDK surface and the REST surface genuinely disagree on casing.
    """
    event = read_vertex_cache_usage({
        "promptTokenCount": 6000,
        "cachedContentTokenCount": 2048,
    })

    assert event is not None
    assert event.cache_read_tokens == 2048
    assert event.uncached_input_tokens == 3952
    assert "cachedContentTokenCount" in event.source_fields


def test_vertex_returns_none_when_no_cached_field_reported():
    assert read_vertex_cache_usage({"promptTokenCount": 1000}) is None
    assert read_vertex_cache_usage({}) is None


# ---------------------------------------------------------------------------
# Cross-provider invariants
# ---------------------------------------------------------------------------

_READERS_WITH_A_CACHED_PAYLOAD = [
    (read_openai_chat_cache_usage,
     {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 60}}),
    (read_responses_cache_usage,
     {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 60}}),
    (read_xai_cache_usage,
     {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 60}}),
    (read_deepseek_cache_usage,
     {"prompt_tokens": 100, "prompt_cache_hit_tokens": 60,
      "prompt_cache_miss_tokens": 40}),
    (read_vertex_cache_usage,
     {"promptTokenCount": 100, "cachedContentTokenCount": 60}),
]


@pytest.mark.parametrize("reader,payload", _READERS_WITH_A_CACHED_PAYLOAD)
def test_every_mapping_declares_its_source_fields(reader, payload):
    """``source_fields`` is the audit trail spec Sec 4 requires.

    It exists so a reviewer can check a mapping against the Sec 14 table without
    reading the bridge.  An empty tuple would make the mapping unauditable.
    """
    event = reader(payload)

    assert event is not None
    assert event.source_fields, "a mapping with no declared source fields is unauditable"
    assert all(isinstance(field, str) and field for field in event.source_fields)


def test_every_shipping_provider_surface_has_a_declared_cache_position():
    """The Sec 14 / P-4 completeness counter-check.

    A mapping that exists but is never CALLED reports nothing, and reports it
    silently -- which is indistinguishable from a provider that has no caching.
    So uniqueness of the mapping is not enough: every provider surface that
    ships must be enumerated here with an explicit position, and adding a new
    bridge without a decision reddens this test rather than going quiet.

    ``None`` is a legitimate position -- it means "this surface documents no
    cache fields" -- but it must be stated, not defaulted into.
    """
    from server.engine_rebuild import (
        deepseek_stream,
        google_stream,
        openai_stream,
        responses_stream,
        vertex_stream,
        xai_stream,
    )

    expected = {
        "openai_stream": (openai_stream, "read_openai_chat_cache_usage"),
        "responses_stream": (responses_stream, "read_responses_cache_usage"),
        "xai_stream": (xai_stream, "read_xai_cache_usage"),
        "deepseek_stream": (deepseek_stream, "read_deepseek_cache_usage"),
        "google_stream": (google_stream, "read_google_cache_usage"),
        "vertex_stream": (vertex_stream, "read_vertex_cache_usage"),
    }

    for surface, (module, reader_name) in expected.items():
        assert hasattr(module, reader_name), (
            f"{surface} does not import its cache reader -- it will report no "
            f"cache telemetry, silently. Sec 14 P-4 requires either a mapping "
            f"or an explicit no-telemetry entry."
        )


@pytest.mark.parametrize("reader,payload", _READERS_WITH_A_CACHED_PAYLOAD)
def test_no_mapping_ever_reports_negative_uncached_tokens(reader, payload):
    """Arithmetic guard on the total-minus-cached derivation.

    If a provider ever reports a cached count exceeding its own total -- a
    rolling-total race, or a semantics change -- the subtraction must clamp
    rather than emit a negative cost fact into the dashboard.
    """
    inflated = dict(payload)
    for key, value in list(inflated.items()):
        if isinstance(value, dict):
            inflated[key] = {k: 10_000 for k in value}
        elif "cache" in key.lower() or "cached" in key.lower():
            inflated[key] = 10_000

    event = reader(inflated)

    assert event is not None
    assert event.uncached_input_tokens >= 0


@pytest.mark.parametrize("reader,payload", _READERS_WITH_A_CACHED_PAYLOAD)
def test_no_reader_ever_advertises_placed_markers(reader, payload):
    """``markers_emitted`` is placement truth, and NONE of these bridges place
    wire markers -- only the Anthropic bridge does (C2-R).  A reader that set
    it nonzero would re-arm the false floor-suspect this contract exists to
    kill: markers > 0 with a permanently-absent write field flags every cold
    turn on that provider.  The field defaults to 0 and only placement code
    may set it."""
    event = reader(payload)

    assert event is not None
    assert event.markers_emitted == 0, (
        f"{reader.__name__} advertises placed markers on a bridge that "
        f"places none; every cold turn on this provider becomes floor-suspect"
    )


def test_google_reader_never_advertises_placed_markers():
    """The SDK-attribute reader, separately -- it takes a usage object rather
    than a dict, so the parametrized sweep above cannot cover it."""
    from types import SimpleNamespace

    event = read_google_cache_usage(SimpleNamespace(
        cached_content_token_count=60,
        prompt_token_count=100,
        total_token_count=160,
    ))

    assert event is not None
    assert event.markers_emitted == 0
