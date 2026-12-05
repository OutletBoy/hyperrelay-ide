"""Round-trip and validation tests for the provider-agnostic web search
result envelope (Wave 3e Task 1).

The envelope (`WebSearchResult`) and its source records (`WebSearchSource`)
are stable JSON-serializable dataclasses. Every native provider that
performs a web search normalizes its raw response into this shape so the
frontend deserializes a single contract regardless of which provider ran
the query.

These tests exercise four behavioral surfaces:

* Round-trip equality: `from_json(to_json(x)) == x` across the
  representative shapes a real provider response can take.
* Optional-field handling: every Optional field cleanly survives `None`.
* Order preservation: source list ordering is insertion-order, never
  reshuffled (relevance ranking is the provider's responsibility, and
  the envelope must not destroy it).
* Error contract: malformed JSON or missing required keys raise a typed
  `WebSearchResultParseError` whose message includes the offending
  payload truncated to <=200 chars.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchResultParseError,
    WebSearchSource,
)


# ---------------------------------------------------------------------------
# Builders for representative test fixtures
# ---------------------------------------------------------------------------


def _basic_source() -> WebSearchSource:
    return WebSearchSource(
        url="https://example.com/post-a",
        title="Example Post A",
        snippet="A short excerpt the provider considered most relevant.",
        favicon_url="https://example.com/favicon.ico",
        published_iso="2026-04-15T12:00:00Z",
    )


def _minimal_source() -> WebSearchSource:
    return WebSearchSource(
        url="https://example.org/minimal",
        title="Minimal Source",
        snippet="Just the required bits.",
    )


def _result_with_everything() -> WebSearchResult:
    return WebSearchResult(
        query="best practices for retrieval augmented generation",
        answer="A short synthesized answer drawn from the cited sources.",
        sources=[_basic_source(), _minimal_source()],
        provider="gemini",
        model_id="gemini-3-flash",
    )


# ---------------------------------------------------------------------------
# Round-trip behavior
# ---------------------------------------------------------------------------


def test_round_trip_with_answer_and_multiple_sources():
    original = _result_with_everything()
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original


def test_round_trip_when_answer_is_none():
    original = WebSearchResult(
        query="some query",
        answer=None,
        sources=[_basic_source()],
        provider="openai",
        model_id="gpt-5-search",
    )
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original
    assert decoded.answer is None


def test_round_trip_with_empty_sources_list():
    original = WebSearchResult(
        query="q with no hits",
        answer=None,
        sources=[],
        provider="anthropic",
        model_id=None,
    )
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original
    assert decoded.sources == []


def test_round_trip_when_all_envelope_optionals_are_none():
    original = WebSearchResult(
        query="bare envelope",
        answer=None,
        sources=[_minimal_source()],
        provider="anthropic",
        model_id=None,
    )
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original


def test_source_with_only_required_fields_round_trips():
    original = WebSearchResult(
        query="minimal source query",
        answer="syn",
        sources=[_minimal_source()],
        provider="gemini",
        model_id="gemini-3-flash",
    )
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original
    assert decoded.sources[0].favicon_url is None
    assert decoded.sources[0].published_iso is None


def test_source_with_all_optional_fields_round_trips():
    full_source = _basic_source()
    original = WebSearchResult(
        query="fully populated",
        answer="ans",
        sources=[full_source],
        provider="openai",
        model_id="gpt-5-search",
    )
    decoded = WebSearchResult.from_json(original.to_json())
    assert decoded == original
    assert decoded.sources[0].favicon_url == "https://example.com/favicon.ico"
    assert decoded.sources[0].published_iso == "2026-04-15T12:00:00Z"


def test_source_list_ordering_preserved_across_round_trip():
    s1 = WebSearchSource(url="https://a.example", title="A", snippet="a")
    s2 = WebSearchSource(url="https://b.example", title="B", snippet="b")
    s3 = WebSearchSource(url="https://c.example", title="C", snippet="c")
    s4 = WebSearchSource(url="https://d.example", title="D", snippet="d")
    original = WebSearchResult(
        query="ordering check",
        answer=None,
        sources=[s3, s1, s4, s2],  # deliberately not alphabetical
        provider="gemini",
        model_id="gemini-3-flash",
    )
    decoded = WebSearchResult.from_json(original.to_json())
    decoded_urls = [src.url for src in decoded.sources]
    assert decoded_urls == [
        "https://c.example",
        "https://a.example",
        "https://d.example",
        "https://b.example",
    ]


def test_unicode_round_trips_losslessly():
    src = WebSearchSource(
        url="https://example.com/zh",
        title="智能检索的最佳实践",  # CJK
        snippet="émigré café naïveté -- ✨\U0001f680",
        favicon_url=None,
        published_iso=None,
    )
    original = WebSearchResult(
        query="你好\U0001f44b emoji + accents: éèê",
        answer="答案 -- with multibyte content \U0001f9e0",
        sources=[src],
        provider="gemini",
        model_id="gemini-3-flash",
    )
    serialized = original.to_json()
    # ensure_ascii=False means the bytes contain the literal unicode
    # rather than \uXXXX escape sequences -- assert the literal char survives
    assert "你好" in serialized
    decoded = WebSearchResult.from_json(serialized)
    assert decoded == original


def test_round_trip_equality_is_symmetric():
    # Two independently constructed but field-identical results compare equal,
    # and the equality survives a round-trip through JSON.
    a = _result_with_everything()
    b = _result_with_everything()
    assert a == b
    assert WebSearchResult.from_json(a.to_json()) == b


# ---------------------------------------------------------------------------
# Frozen dataclass guarantees
# ---------------------------------------------------------------------------


def test_result_dataclass_is_frozen():
    result = _result_with_everything()
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.query = "mutated"  # type: ignore[misc]


def test_source_dataclass_is_frozen():
    src = _basic_source()
    with pytest.raises(dataclasses.FrozenInstanceError):
        src.url = "https://attacker.example"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Field-ordering contract
# ---------------------------------------------------------------------------


def test_to_json_envelope_field_order():
    payload = _result_with_everything().to_json()
    decoded_with_order = json.loads(payload)
    assert list(decoded_with_order.keys()) == [
        "query",
        "answer",
        "sources",
        "provider",
        "model_id",
    ]


def test_to_json_source_field_order():
    payload = _result_with_everything().to_json()
    decoded_with_order = json.loads(payload)
    first_source_keys = list(decoded_with_order["sources"][0].keys())
    assert first_source_keys == [
        "url",
        "title",
        "snippet",
        "favicon_url",
        "published_iso",
    ]


# ---------------------------------------------------------------------------
# Error contract
# ---------------------------------------------------------------------------


def test_from_json_raises_on_malformed_json():
    with pytest.raises(WebSearchResultParseError) as excinfo:
        WebSearchResult.from_json("{ not valid json :: :: ")
    msg = str(excinfo.value)
    # The offending payload should appear in the error message, truncated
    assert "{ not valid json" in msg


def test_from_json_truncates_payload_in_error_to_200_chars():
    huge = "{" + ("x" * 5000)
    with pytest.raises(WebSearchResultParseError) as excinfo:
        WebSearchResult.from_json(huge)
    msg = str(excinfo.value)
    # Find the longest contiguous run of payload 'x' characters embedded in
    # the error message. The truncation budget is _ERROR_PAYLOAD_LIMIT (200);
    # the embedded payload must not exceed that.
    longest_x_run = 0
    current = 0
    for ch in msg:
        if ch == "x":
            current += 1
            if current > longest_x_run:
                longest_x_run = current
        else:
            current = 0
    assert longest_x_run <= 200, (
        f"error message embedded {longest_x_run} consecutive payload chars; "
        "expected truncation at <=200"
    )


def test_from_json_raises_on_missing_required_envelope_field():
    # Drop the required "query" field
    raw = json.dumps(
        {
            "answer": None,
            "sources": [],
            "provider": "gemini",
            "model_id": None,
        }
    )
    with pytest.raises(WebSearchResultParseError) as excinfo:
        WebSearchResult.from_json(raw)
    msg = str(excinfo.value)
    assert "query" in msg.lower()


def test_from_json_raises_on_missing_required_source_field():
    # Source missing the required "url" field
    raw = json.dumps(
        {
            "query": "q",
            "answer": None,
            "sources": [{"title": "t", "snippet": "s"}],
            "provider": "gemini",
            "model_id": None,
        }
    )
    with pytest.raises(WebSearchResultParseError) as excinfo:
        WebSearchResult.from_json(raw)
    msg = str(excinfo.value)
    assert "url" in msg.lower()


def test_from_json_raises_on_non_object_root():
    with pytest.raises(WebSearchResultParseError):
        WebSearchResult.from_json("[1, 2, 3]")


def test_from_json_raises_when_sources_not_a_list():
    raw = json.dumps(
        {
            "query": "q",
            "answer": None,
            "sources": "not a list",
            "provider": "gemini",
            "model_id": None,
        }
    )
    with pytest.raises(WebSearchResultParseError):
        WebSearchResult.from_json(raw)


# ---------------------------------------------------------------------------
# Model-visible projection (to_model_json)
#
# `to_json` is the FULL, lossless serializer used for storage/round-trip and
# the frontend rich card. The agent loop, however, feeds the result body
# straight back to the model on the next turn, where the full per-source
# enrichment (favicon_url + published_iso) across 15-20 sources blows the
# dispatcher's inline size budget and gets the whole body externalized to a
# placeholder -- starving the model of the results it just fetched.
#
# `to_model_json` is the compact projection that stays inline: it drops the
# per-source enrichment fields, caps the source list to the top _CAP rows
# (provider relevance order is preserved, so the head is the most relevant),
# and truncates each snippet to _SNIPPET_LIMIT chars. The output is STILL a
# valid WebSearchResult envelope (query/answer/sources/provider/model_id) so
# the frontend card's `canRender` gate continues to recognize it and the
# absent favicon/published fields degrade gracefully in the card.
# ---------------------------------------------------------------------------

# Behavioral contract values (mirrored in web_search_result.py). Asserted
# here at the contract level rather than imported, so a RED run on a missing
# method localizes to these tests instead of erroring the whole module's
# collection.
_MODEL_SOURCE_CAP = 10
_MODEL_SNIPPET_LIMIT = 200
# The dispatcher's default offload trigger (tool_dispatcher.dispatch_tool_use
# large_result_threshold default). The model projection must land UNDER this
# so a normal-sized search result is never externalized.
_INLINE_BUDGET = 10_000


def _enriched_source(index: int) -> WebSearchSource:
    return WebSearchSource(
        url=f"https://example.com/result-{index}",
        title=f"Result number {index}",
        snippet=f"Excerpt for result {index}. " + ("padding text " * 30),
        favicon_url=f"https://example.com/favicon-{index}.ico",
        published_iso="2026-05-01T00:00:00Z",
    )


def _oversized_result(source_count: int = 20) -> WebSearchResult:
    return WebSearchResult(
        query="a representative real-world web search query",
        answer="A synthesized answer paragraph. " + ("grounded sentence. " * 80),
        sources=[_enriched_source(i) for i in range(source_count)],
        provider="gemini",
        model_id="gemini-3-flash",
    )


def test_to_model_json_drops_per_source_enrichment():
    payload = _oversized_result(source_count=3).to_model_json()
    decoded = json.loads(payload)
    for src in decoded["sources"]:
        assert "favicon_url" not in src, "favicon_url must not reach the model surface"
        assert "published_iso" not in src, "published_iso must not reach the model surface"
        # url + title survive (the model needs citable handles)
        assert isinstance(src["url"], str) and src["url"]
        assert isinstance(src["title"], str) and src["title"]


def test_to_model_json_caps_source_count():
    payload = _oversized_result(source_count=25).to_model_json()
    decoded = json.loads(payload)
    assert len(decoded["sources"]) == _MODEL_SOURCE_CAP


def test_to_model_json_preserves_top_source_order():
    payload = _oversized_result(source_count=25).to_model_json()
    decoded = json.loads(payload)
    kept_urls = [s["url"] for s in decoded["sources"]]
    expected = [f"https://example.com/result-{i}" for i in range(_MODEL_SOURCE_CAP)]
    assert kept_urls == expected


def test_to_model_json_preserves_envelope_scalars():
    original = _oversized_result(source_count=2)
    decoded = json.loads(original.to_model_json())
    assert decoded["query"] == original.query
    assert decoded["answer"] == original.answer
    assert decoded["provider"] == original.provider
    assert decoded["model_id"] == original.model_id


def test_to_model_json_truncates_long_snippets():
    long_snippet = "z" * 800
    result = WebSearchResult(
        query="q",
        answer=None,
        sources=[WebSearchSource(url="https://e.test", title="T", snippet=long_snippet)],
        provider="gemini",
        model_id=None,
    )
    decoded = json.loads(result.to_model_json())
    assert len(decoded["sources"][0]["snippet"]) <= _MODEL_SNIPPET_LIMIT


def test_to_model_json_keeps_short_snippets_intact():
    short = "A short excerpt."
    result = WebSearchResult(
        query="q",
        answer=None,
        sources=[WebSearchSource(url="https://e.test", title="T", snippet=short)],
        provider="gemini",
        model_id=None,
    )
    decoded = json.loads(result.to_model_json())
    assert decoded["sources"][0]["snippet"] == short


def test_to_model_json_output_is_a_valid_envelope_shape():
    # The frontend rich card's canRender gate requires a JSON object carrying
    # query (str), sources (list), provider (str). The model projection must
    # satisfy that contract so the card still renders.
    decoded = json.loads(_oversized_result(source_count=4).to_model_json())
    assert isinstance(decoded, dict)
    assert isinstance(decoded["query"], str)
    assert isinstance(decoded["sources"], list)
    assert isinstance(decoded["provider"], str)


def test_to_model_json_output_is_reparseable_by_from_json():
    # The compact projection retains the required source fields (url/title/
    # snippet) so it remains a well-formed envelope that from_json accepts.
    payload = _oversized_result(source_count=4).to_model_json()
    reparsed = WebSearchResult.from_json(payload)
    assert reparsed.provider == "gemini"
    # 4 sources is under the cap, so all four survive onto the model surface.
    assert len(reparsed.sources) == 4
    assert reparsed.sources[0].favicon_url is None
    assert reparsed.sources[0].published_iso is None


def test_to_model_json_fits_inline_when_full_envelope_would_offload():
    big = _oversized_result(source_count=20)
    # Pre-condition: the FULL serialization is large enough to trip offload.
    assert len(big.to_json()) > _INLINE_BUDGET
    # The model projection must stay under the inline budget.
    assert len(big.to_model_json()) < _INLINE_BUDGET


def test_to_json_stays_full_and_lossless_after_projection_added():
    # Guard: adding to_model_json must NOT have trimmed to_json. The full
    # serializer still carries favicon_url + published_iso and round-trips.
    original = _oversized_result(source_count=2)
    full = json.loads(original.to_json())
    assert "favicon_url" in full["sources"][0]
    assert "published_iso" in full["sources"][0]
    assert WebSearchResult.from_json(original.to_json()) == original
