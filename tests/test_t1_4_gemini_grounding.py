"""
T1.4 Milestone 2 — Gemini Grounding & Citation Tests
======================================================
Comprehensive test suite for:
  - web_search_citations.py: normalize_gemini_grounding(), citations_to_dict()
  - Dataclass immutability and schema validation
  - Edge cases (empty, malformed, partial metadata)
  - Serialization round-trip fidelity

Author: HyperRelay Architect
Phase: T1.4 — Native Web Search, Milestone 2
"""

import unittest
from typing import Any, Dict, List, Optional

from server.engine.web_search_citations import (
    CitationSegment,
    CitationSource,
    NormalizedCitations,
    citations_to_dict,
    normalize_gemini_grounding,
)


# ════════════════════════════════════════════════════════════════════════════
# Test Fixtures — Realistic Gemini groundingMetadata payloads
# ════════════════════════════════════════════════════════════════════════════

def _make_grounding_metadata(
    chunks: Optional[List[Dict]] = None,
    supports: Optional[List[Dict]] = None,
    queries: Optional[List[str]] = None,
    search_entry_point: Optional[Dict] = None,
) -> Dict[str, Any]:
    """Build a realistic Gemini groundingMetadata dict."""
    md: Dict[str, Any] = {}
    if chunks is not None:
        md["groundingChunks"] = chunks
    if supports is not None:
        md["groundingSupports"] = supports
    if queries is not None:
        md["webSearchQueries"] = queries
    if search_entry_point is not None:
        md["searchEntryPoint"] = search_entry_point
    return md


def _make_chunk(uri: str, title: str = "") -> Dict:
    return {"web": {"uri": uri, "title": title}}


def _make_support(
    text: str,
    start: int,
    end: int,
    chunk_indices: List[int],
    scores: Optional[List[float]] = None,
) -> Dict:
    support: Dict[str, Any] = {
        "segment": {
            "startIndex": start,
            "endIndex": end,
            "text": text,
        },
        "groundingChunkIndices": chunk_indices,
    }
    if scores is not None:
        support["confidenceScores"] = scores
    return support


# Full realistic metadata with 3 sources and 2 segments
FULL_METADATA = _make_grounding_metadata(
    chunks=[
        _make_chunk("https://example.com/article1", "Breaking News"),
        _make_chunk("https://docs.python.org/3/", "Python Docs"),
        _make_chunk("https://github.com/hyperrelay", "HyperRelay Repo"),
    ],
    supports=[
        _make_support(
            "Python 3.12 introduced new features",
            start=0, end=35,
            chunk_indices=[0, 1],
            scores=[0.95, 0.87],
        ),
        _make_support(
            "HyperRelay is an open-source IDE",
            start=36, end=68,
            chunk_indices=[2],
            scores=[0.92],
        ),
    ],
    queries=["Python 3.12 features", "HyperRelay IDE"],
    search_entry_point={"renderedContent": "<div>search widget</div>"},
)

# Minimal metadata — only one chunk, no supports
MINIMAL_METADATA = _make_grounding_metadata(
    chunks=[_make_chunk("https://example.com/only", "Only Source")],
)

# Metadata with no chunks at all (should return None)
NO_CHUNKS_METADATA = _make_grounding_metadata(
    supports=[_make_support("orphan text", 0, 11, [0], [0.5])],
    queries=["test query"],
)


# ════════════════════════════════════════════════════════════════════════════
# Test Class: normalize_gemini_grounding — Core Normalization
# ════════════════════════════════════════════════════════════════════════════

class TestNormalizeGeminiGrounding(unittest.TestCase):
    """Tests for the core Gemini grounding metadata normalizer."""

    # ── Happy Path ──

    def test_full_metadata_sources_count(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertIsNotNone(result)
        self.assertEqual(len(result.sources), 3)

    def test_full_metadata_sources_indices_are_1_based(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        indices = [s.index for s in result.sources]
        self.assertEqual(indices, [1, 2, 3])

    def test_full_metadata_source_urls(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        urls = [s.url for s in result.sources]
        self.assertIn("https://example.com/article1", urls)
        self.assertIn("https://docs.python.org/3/", urls)
        self.assertIn("https://github.com/hyperrelay", urls)

    def test_full_metadata_source_titles(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        titles = [s.title for s in result.sources]
        self.assertEqual(titles[0], "Breaking News")
        self.assertEqual(titles[1], "Python Docs")
        self.assertEqual(titles[2], "HyperRelay Repo")

    def test_full_metadata_segments_count(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(len(result.segments), 2)

    def test_full_metadata_segment_text(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(result.segments[0].text, "Python 3.12 introduced new features")
        self.assertEqual(result.segments[1].text, "HyperRelay is an open-source IDE")

    def test_full_metadata_segment_offsets(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        seg0 = result.segments[0]
        self.assertEqual(seg0.start_index, 0)
        self.assertEqual(seg0.end_index, 35)
        seg1 = result.segments[1]
        self.assertEqual(seg1.start_index, 36)
        self.assertEqual(seg1.end_index, 68)

    def test_full_metadata_segment_source_indices_are_1_based(self):
        """Chunk indices are 0-based in Gemini; should be converted to 1-based."""
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(result.segments[0].source_indices, [1, 2])
        self.assertEqual(result.segments[1].source_indices, [3])

    def test_full_metadata_segment_confidence_scores(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(result.segments[0].confidence_scores, [0.95, 0.87])
        self.assertEqual(result.segments[1].confidence_scores, [0.92])

    def test_full_metadata_search_queries(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(result.search_queries, ["Python 3.12 features", "HyperRelay IDE"])

    def test_full_metadata_provider(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertEqual(result.provider, "google")

    def test_full_metadata_raw_metadata_preserved(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        self.assertIs(result.raw_metadata, FULL_METADATA)

    def test_minimal_metadata_one_source(self):
        result = normalize_gemini_grounding(MINIMAL_METADATA)
        self.assertIsNotNone(result)
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(result.sources[0].url, "https://example.com/only")
        self.assertEqual(result.sources[0].index, 1)

    def test_minimal_metadata_no_segments(self):
        result = normalize_gemini_grounding(MINIMAL_METADATA)
        self.assertEqual(len(result.segments), 0)

    def test_minimal_metadata_no_queries(self):
        result = normalize_gemini_grounding(MINIMAL_METADATA)
        self.assertEqual(result.search_queries, [])

    # ── Null / Invalid Input ──

    def test_none_returns_none(self):
        self.assertIsNone(normalize_gemini_grounding(None))

    def test_empty_dict_returns_none(self):
        self.assertIsNone(normalize_gemini_grounding({}))

    def test_non_dict_returns_none(self):
        self.assertIsNone(normalize_gemini_grounding("not a dict"))
        self.assertIsNone(normalize_gemini_grounding(42))
        self.assertIsNone(normalize_gemini_grounding([]))

    def test_no_chunks_returns_none(self):
        self.assertIsNone(normalize_gemini_grounding(NO_CHUNKS_METADATA))

    def test_empty_chunks_list_returns_none(self):
        md = _make_grounding_metadata(chunks=[])
        self.assertIsNone(normalize_gemini_grounding(md))


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Edge Cases — Malformed & Partial Data
# ════════════════════════════════════════════════════════════════════════════

class TestNormalizeEdgeCases(unittest.TestCase):
    """Edge cases for graceful degradation with partial/malformed metadata."""

    def test_chunk_missing_web_key_skipped(self):
        md = _make_grounding_metadata(chunks=[
            {"notWeb": {"uri": "bad"}},
            _make_chunk("https://good.com", "Good"),
        ])
        result = normalize_gemini_grounding(md)
        self.assertIsNotNone(result)
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(result.sources[0].url, "https://good.com")

    def test_chunk_empty_uri_skipped(self):
        md = _make_grounding_metadata(chunks=[
            {"web": {"uri": "", "title": "No URL"}},
            _make_chunk("https://valid.com", "Valid"),
        ])
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(result.sources[0].url, "https://valid.com")

    def test_chunk_whitespace_uri_skipped(self):
        md = _make_grounding_metadata(chunks=[
            {"web": {"uri": "   ", "title": "Whitespace"}},
        ])
        self.assertIsNone(normalize_gemini_grounding(md))

    def test_all_chunks_invalid_returns_none(self):
        md = _make_grounding_metadata(chunks=[
            {"web": {}},
            {"notWeb": True},
        ])
        self.assertIsNone(normalize_gemini_grounding(md))

    def test_support_missing_segment_key_skipped(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {"groundingChunkIndices": [0], "confidenceScores": [0.5]},
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 0)

    def test_support_non_dict_segment_skipped(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {"segment": "not a dict", "groundingChunkIndices": [0]},
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 0)

    def test_support_empty_text_skipped(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                _make_support("", 0, 0, [0], [0.5]),
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 0)

    def test_support_no_chunk_indices_skipped(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                _make_support("text here", 0, 9, [], [0.5]),
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 0)

    def test_support_missing_confidence_still_included(self):
        """Confidence scores are optional; segment should still be included."""
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "grounded text", "startIndex": 0, "endIndex": 13},
                    "groundingChunkIndices": [0],
                    # no confidenceScores
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.segments[0].confidence_scores, [])

    def test_support_non_dict_in_supports_list_skipped(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=["not a dict", 42, None],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 0)

    def test_chunk_index_non_int_filtered(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "test", "startIndex": 0, "endIndex": 4},
                    "groundingChunkIndices": [0, "bad", None],
                    "confidenceScores": [0.9],
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].source_indices, [1])

    def test_confidence_score_non_numeric_filtered(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "test", "startIndex": 0, "endIndex": 4},
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.8, "bad", None, 0.6],
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].confidence_scores, [0.8, 0.6])

    def test_whitespace_queries_filtered(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            queries=["real query", "", "   ", "another"],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.search_queries, ["real query", "another"])

    def test_search_entry_point_ignored(self):
        """searchEntryPoint is for Google's search widget; we don't normalize it."""
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            search_entry_point={"renderedContent": "<div>widget</div>"},
        )
        result = normalize_gemini_grounding(md)
        self.assertIsNotNone(result)
        # raw_metadata should contain it for debugging
        self.assertIn("searchEntryPoint", result.raw_metadata)

    def test_source_snippet_always_empty_for_gemini(self):
        """Gemini grounding doesn't provide snippets; always empty string."""
        result = normalize_gemini_grounding(FULL_METADATA)
        for source in result.sources:
            self.assertEqual(source.snippet, "")

    def test_missing_start_index_defaults_to_zero(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "no offsets", "endIndex": 10},
                    "groundingChunkIndices": [0],
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].start_index, 0)

    def test_missing_end_index_defaults_to_zero(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "no end", "startIndex": 5},
                    "groundingChunkIndices": [0],
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].end_index, 0)


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Dataclass Immutability
# ════════════════════════════════════════════════════════════════════════════

class TestDataclassImmutability(unittest.TestCase):
    """Verify frozen dataclasses cannot be mutated."""

    def test_citation_source_frozen(self):
        s = CitationSource(index=1, url="https://a.com", title="A", snippet="")
        with self.assertRaises(AttributeError):
            s.url = "https://b.com"

    def test_citation_segment_frozen(self):
        seg = CitationSegment(
            text="test", start_index=0, end_index=4,
            source_indices=[1], confidence_scores=[0.9],
        )
        with self.assertRaises(AttributeError):
            seg.text = "changed"

    def test_normalized_citations_frozen(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        with self.assertRaises(AttributeError):
            result.provider = "anthropic"

    def test_normalized_citations_frozen_sources(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        with self.assertRaises(AttributeError):
            result.sources = []


# ════════════════════════════════════════════════════════════════════════════
# Test Class: citations_to_dict — Serialization
# ════════════════════════════════════════════════════════════════════════════

class TestCitationsToDict(unittest.TestCase):
    """Tests for the JSON serialization helper."""

    def test_none_input_returns_none(self):
        self.assertIsNone(citations_to_dict(None))

    def test_full_metadata_serializes(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertIsNotNone(d)
        self.assertIsInstance(d, dict)

    def test_serialized_provider(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertEqual(d["provider"], "google")

    def test_serialized_sources_count(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertEqual(len(d["sources"]), 3)

    def test_serialized_source_structure(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        s = d["sources"][0]
        self.assertIn("index", s)
        self.assertIn("url", s)
        self.assertIn("title", s)
        self.assertIn("snippet", s)

    def test_serialized_source_values(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        s = d["sources"][0]
        self.assertEqual(s["index"], 1)
        self.assertEqual(s["url"], "https://example.com/article1")
        self.assertEqual(s["title"], "Breaking News")
        self.assertEqual(s["snippet"], "")

    def test_serialized_segments_count(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertEqual(len(d["segments"]), 2)

    def test_serialized_segment_structure(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        seg = d["segments"][0]
        self.assertIn("text", seg)
        self.assertIn("start_index", seg)
        self.assertIn("end_index", seg)
        self.assertIn("source_indices", seg)
        self.assertIn("confidence_scores", seg)

    def test_serialized_segment_values(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        seg = d["segments"][0]
        self.assertEqual(seg["text"], "Python 3.12 introduced new features")
        self.assertEqual(seg["start_index"], 0)
        self.assertEqual(seg["end_index"], 35)
        self.assertEqual(seg["source_indices"], [1, 2])
        self.assertEqual(seg["confidence_scores"], [0.95, 0.87])

    def test_serialized_search_queries(self):
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertEqual(d["search_queries"], ["Python 3.12 features", "HyperRelay IDE"])

    def test_serialized_no_raw_metadata(self):
        """raw_metadata should NOT be in the serialized output (debug only)."""
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        self.assertNotIn("raw_metadata", d)

    def test_minimal_metadata_serializes(self):
        result = normalize_gemini_grounding(MINIMAL_METADATA)
        d = citations_to_dict(result)
        self.assertEqual(len(d["sources"]), 1)
        self.assertEqual(len(d["segments"]), 0)
        self.assertEqual(d["search_queries"], [])

    def test_serialized_is_json_compatible(self):
        """Verify the dict is JSON-serializable."""
        import json
        result = normalize_gemini_grounding(FULL_METADATA)
        d = citations_to_dict(result)
        json_str = json.dumps(d)
        self.assertIsInstance(json_str, str)
        # Round-trip
        parsed = json.loads(json_str)
        self.assertEqual(parsed, d)


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Index Mapping Correctness
# ════════════════════════════════════════════════════════════════════════════

class TestIndexMapping(unittest.TestCase):
    """Verify 0-based Gemini indices are correctly mapped to 1-based."""

    def test_single_chunk_index_zero_maps_to_one(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[_make_support("text", 0, 4, [0], [0.9])],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].source_indices, [1])

    def test_multiple_chunk_indices_mapped(self):
        md = _make_grounding_metadata(
            chunks=[
                _make_chunk("https://a.com", "A"),
                _make_chunk("https://b.com", "B"),
                _make_chunk("https://c.com", "C"),
            ],
            supports=[_make_support("text", 0, 4, [0, 2], [0.9, 0.8])],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].source_indices, [1, 3])

    def test_source_index_matches_source_position(self):
        """Source at position N in the list should have index N+1."""
        md = _make_grounding_metadata(
            chunks=[
                _make_chunk("https://first.com", "First"),
                _make_chunk("https://second.com", "Second"),
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.sources[0].index, 1)
        self.assertEqual(result.sources[0].url, "https://first.com")
        self.assertEqual(result.sources[1].index, 2)
        self.assertEqual(result.sources[1].url, "https://second.com")


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Large / Stress Payloads
# ════════════════════════════════════════════════════════════════════════════

class TestLargePayloads(unittest.TestCase):
    """Stress tests with many sources and segments."""

    def test_twenty_sources(self):
        chunks = [_make_chunk(f"https://source{i}.com", f"Source {i}") for i in range(20)]
        md = _make_grounding_metadata(chunks=chunks)
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.sources), 20)
        self.assertEqual(result.sources[19].index, 20)

    def test_many_segments_with_cross_references(self):
        chunks = [_make_chunk(f"https://s{i}.com", f"S{i}") for i in range(5)]
        supports = [
            _make_support(f"segment {i}", i * 10, (i + 1) * 10, [i % 5], [0.9])
            for i in range(50)
        ]
        md = _make_grounding_metadata(chunks=chunks, supports=supports)
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.segments), 50)

    def test_many_queries(self):
        queries = [f"query {i}" for i in range(10)]
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            queries=queries,
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.search_queries), 10)


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Type Coercion & Robustness
# ════════════════════════════════════════════════════════════════════════════

class TestTypeCoercion(unittest.TestCase):
    """Verify the normalizer handles non-standard types gracefully."""

    def test_integer_confidence_coerced_to_float(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": "test", "startIndex": 0, "endIndex": 4},
                    "groundingChunkIndices": [0],
                    "confidenceScores": [1, 0],  # ints, not floats
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].confidence_scores, [1.0, 0.0])
        self.assertIsInstance(result.segments[0].confidence_scores[0], float)

    def test_uri_with_whitespace_stripped(self):
        md = _make_grounding_metadata(
            chunks=[{"web": {"uri": "  https://a.com  ", "title": " A "}}],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.sources[0].url, "https://a.com")
        self.assertEqual(result.sources[0].title, "A")

    def test_title_coerced_from_non_string(self):
        """If title is somehow not a string, str() should handle it."""
        md = _make_grounding_metadata(
            chunks=[{"web": {"uri": "https://a.com", "title": 42}}],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.sources[0].title, "42")

    def test_segment_text_coerced_from_non_string(self):
        md = _make_grounding_metadata(
            chunks=[_make_chunk("https://a.com", "A")],
            supports=[
                {
                    "segment": {"text": 123, "startIndex": 0, "endIndex": 3},
                    "groundingChunkIndices": [0],
                },
            ],
        )
        result = normalize_gemini_grounding(md)
        self.assertEqual(result.segments[0].text, "123")


# ════════════════════════════════════════════════════════════════════════════
# Test Class: Real-World Gemini Response Simulation
# ════════════════════════════════════════════════════════════════════════════

class TestRealWorldSimulation(unittest.TestCase):
    """Simulate a realistic Gemini response with groundingMetadata."""

    def test_realistic_weather_query(self):
        """Simulate: 'What's the weather in San Francisco?'"""
        md = {
            "groundingChunks": [
                {"web": {"uri": "https://weather.com/sf", "title": "SF Weather"}},
                {"web": {"uri": "https://accuweather.com/sf", "title": "AccuWeather SF"}},
            ],
            "groundingSupports": [
                {
                    "segment": {
                        "startIndex": 0,
                        "endIndex": 45,
                        "text": "The current temperature in San Francisco is 62°F",
                    },
                    "groundingChunkIndices": [0, 1],
                    "confidenceScores": [0.98, 0.91],
                },
            ],
            "webSearchQueries": ["weather san francisco current"],
            "searchEntryPoint": {
                "renderedContent": "<style>.search{}</style><div class='search'>Weather</div>",
            },
        }
        result = normalize_gemini_grounding(md)
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "google")
        self.assertEqual(len(result.sources), 2)
        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.search_queries, ["weather san francisco current"])

        # Serialize and verify
        d = citations_to_dict(result)
        self.assertEqual(d["sources"][0]["url"], "https://weather.com/sf")
        self.assertEqual(d["segments"][0]["confidence_scores"], [0.98, 0.91])

    def test_realistic_no_grounding_needed(self):
        """When Gemini answers from knowledge, groundingMetadata may be absent."""
        self.assertIsNone(normalize_gemini_grounding(None))
        self.assertIsNone(normalize_gemini_grounding({}))

    def test_realistic_single_source_high_confidence(self):
        """Single authoritative source with high confidence."""
        md = {
            "groundingChunks": [
                {"web": {"uri": "https://docs.python.org/3/whatsnew/3.12.html", "title": "What's New in Python 3.12"}},
            ],
            "groundingSupports": [
                {
                    "segment": {
                        "startIndex": 0,
                        "endIndex": 200,
                        "text": "Python 3.12 was released on October 2, 2023. Key features include improved error messages...",
                    },
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.99],
                },
                {
                    "segment": {
                        "startIndex": 201,
                        "endIndex": 350,
                        "text": "The new type parameter syntax (PEP 695) allows defining generic classes...",
                    },
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.97],
                },
            ],
            "webSearchQueries": ["python 3.12 release features"],
        }
        result = normalize_gemini_grounding(md)
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(len(result.segments), 2)
        # Both segments reference the same source
        self.assertEqual(result.segments[0].source_indices, [1])
        self.assertEqual(result.segments[1].source_indices, [1])


if __name__ == "__main__":
    unittest.main()
