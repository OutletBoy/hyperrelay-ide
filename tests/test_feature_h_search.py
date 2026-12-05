"""
Feature H: Semantic Vector Search — Tests

Tests for:
- H-T01: Embedding generation produces correct-dimension vector
- H-T02: Cosine similarity returns 1.0 for identical vectors
- H-T03: Search returns relevant results for semantic query
- H-T04: Missing API key → fallback to substring
- H-T05: Embedding cache stored and loaded correctly
- H-T06: Cache invalidated on skill update
- H-T07: Empty query → empty results
- H-T08: Top-K limit respected
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_search import (
    cosine_similarity,
    search_skills_substring,
    search_skills_semantic,
    load_cached_embedding,
    save_cached_embedding,
    invalidate_embedding_cache,
    _content_hash,
    DEFAULT_TOP_K,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _make_skill(skill_id="test", name="Test", description="A test skill", tags=None):
    s = MagicMock()
    s.id = skill_id
    s.name = name
    s.description = description
    s.tags = tags or []
    return s


def _fake_embed_fn(dimension=8):
    """Create a fake embedding function that returns deterministic vectors."""
    async def embed(text):
        # Deterministic: hash text to produce a vector, cycling if needed
        import hashlib
        h = hashlib.sha256(text.encode()).hexdigest()
        # Extend hash by repeating to cover any dimension
        while len(h) < dimension * 2:
            h += hashlib.sha256((h + text).encode()).hexdigest()
        return [int(h[i:i+2], 16) / 255.0 for i in range(0, dimension * 2, 2)]
    return embed


# ════════════════════════════════════════════════════════════════
# H-T01: EMBEDDING GENERATION PRODUCES CORRECT-DIMENSION VECTOR
# ════════════════════════════════════════════════════════════════

class TestEmbeddingGeneration(unittest.TestCase):
    """H-T01: Embedding generation produces correct-dimension vector."""

    def test_fake_embed_fn_produces_correct_dimension(self):
        embed_fn = _fake_embed_fn(dimension=16)
        result = _run_async(embed_fn("test query"))
        self.assertEqual(len(result), 16)
        self.assertTrue(all(isinstance(v, float) for v in result))

    def test_different_dimensions(self):
        for dim in [8, 64, 256]:
            embed_fn = _fake_embed_fn(dimension=dim)
            result = _run_async(embed_fn("hello"))
            self.assertEqual(len(result), dim)


# ════════════════════════════════════════════════════════════════
# H-T02: COSINE SIMILARITY RETURNS 1.0 FOR IDENTICAL VECTORS
# ════════════════════════════════════════════════════════════════

class TestCosineSimilarity(unittest.TestCase):
    """H-T02: Cosine similarity returns 1.0 for identical vectors."""

    def test_identical_vectors(self):
        v = [1.0, 2.0, 3.0, 4.0]
        self.assertAlmostEqual(cosine_similarity(v, v), 1.0, places=6)

    def test_orthogonal_vectors(self):
        a = [1.0, 0.0]
        b = [0.0, 1.0]
        self.assertAlmostEqual(cosine_similarity(a, b), 0.0, places=6)

    def test_opposite_vectors(self):
        a = [1.0, 2.0]
        b = [-1.0, -2.0]
        self.assertAlmostEqual(cosine_similarity(a, b), -1.0, places=6)

    def test_zero_vector(self):
        a = [0.0, 0.0]
        b = [1.0, 2.0]
        self.assertEqual(cosine_similarity(a, b), 0.0)

    def test_empty_vectors(self):
        self.assertEqual(cosine_similarity([], []), 0.0)

    def test_different_lengths(self):
        self.assertEqual(cosine_similarity([1.0], [1.0, 2.0]), 0.0)


# ════════════════════════════════════════════════════════════════
# H-T03: SEARCH RETURNS RELEVANT RESULTS
# ════════════════════════════════════════════════════════════════

class TestSemanticSearchResults(unittest.TestCase):
    """H-T03: Search returns relevant results for semantic query."""

    def test_semantic_search_returns_results(self):
        skills = [
            _make_skill("github", "GitHub", "GitHub CLI integration"),
            _make_skill("docker", "Docker", "Container management"),
            _make_skill("weather", "Weather", "Weather forecasts"),
        ]
        embed_fn = _fake_embed_fn(dimension=8)

        results = _run_async(search_skills_semantic("github", skills, embed_fn=embed_fn))
        self.assertGreater(len(results), 0)
        # Results are (skill, score) tuples
        self.assertEqual(len(results[0]), 2)

    def test_substring_search_returns_relevant(self):
        skills = [
            _make_skill("github", "GitHub", "GitHub CLI integration"),
            _make_skill("docker", "Docker", "Container management"),
            _make_skill("weather", "Weather", "Weather forecasts"),
        ]
        results = search_skills_substring("github", skills)
        self.assertGreater(len(results), 0)
        self.assertEqual(results[0][0].id, "github")


# ════════════════════════════════════════════════════════════════
# H-T04: MISSING API KEY → FALLBACK TO SUBSTRING
# ════════════════════════════════════════════════════════════════

class TestFallbackToSubstring(unittest.TestCase):
    """H-T04: Missing API key / embed_fn → fallback to substring search."""

    def test_no_embed_fn_uses_substring(self):
        """H-INV-1 + H-INV-2: No embed_fn → substring fallback."""
        skills = [
            _make_skill("github", "GitHub", "GitHub CLI"),
            _make_skill("docker", "Docker", "Docker ops"),
        ]
        results = _run_async(search_skills_semantic("github", skills, embed_fn=None))
        self.assertGreater(len(results), 0)
        self.assertEqual(results[0][0].id, "github")

    def test_embed_fn_failure_uses_substring(self):
        """H-INV-1: Embedding failure → substring fallback."""
        async def bad_embed(text):
            raise RuntimeError("API key expired")

        skills = [
            _make_skill("github", "GitHub", "GitHub CLI"),
        ]
        results = _run_async(search_skills_semantic("github", skills, embed_fn=bad_embed))
        self.assertGreater(len(results), 0)

    def test_embed_fn_returns_none_uses_substring(self):
        """Embed fn returns None → substring fallback."""
        async def null_embed(text):
            return None

        skills = [_make_skill("github", "GitHub", "GitHub CLI")]
        results = _run_async(search_skills_semantic("github", skills, embed_fn=null_embed))
        self.assertGreater(len(results), 0)


# ════════════════════════════════════════════════════════════════
# H-T05: EMBEDDING CACHE STORED AND LOADED CORRECTLY
# ════════════════════════════════════════════════════════════════

class TestEmbeddingCache(unittest.TestCase):
    """H-T05: Embedding cache stored and loaded correctly."""

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            skills_dir = Path(tmpdir)
            embedding = [0.1, 0.2, 0.3, 0.4]
            c_hash = _content_hash("test content")

            save_cached_embedding(skills_dir, "test-skill", c_hash, embedding)
            loaded = load_cached_embedding(skills_dir, "test-skill", c_hash)

            self.assertIsNotNone(loaded)
            self.assertEqual(loaded, embedding)

    def test_cache_miss_returns_none(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            loaded = load_cached_embedding(Path(tmpdir), "nonexistent", "abc")
            self.assertIsNone(loaded)

    def test_stale_cache_returns_none(self):
        """Changed content hash → cache miss."""
        with tempfile.TemporaryDirectory() as tmpdir:
            skills_dir = Path(tmpdir)
            embedding = [0.1, 0.2]
            save_cached_embedding(skills_dir, "skill-x", "hash1", embedding)

            # Load with different hash → None
            loaded = load_cached_embedding(skills_dir, "skill-x", "hash2")
            self.assertIsNone(loaded)


# ════════════════════════════════════════════════════════════════
# H-T06: CACHE INVALIDATED ON SKILL UPDATE
# ════════════════════════════════════════════════════════════════

class TestCacheInvalidation(unittest.TestCase):
    """H-T06: Cache invalidated when skill content changes."""

    def test_invalidate_removes_cache_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            skills_dir = Path(tmpdir)
            save_cached_embedding(skills_dir, "skill-y", "hash", [1.0, 2.0])

            # Verify it exists
            self.assertIsNotNone(load_cached_embedding(skills_dir, "skill-y", "hash"))

            # Invalidate
            invalidate_embedding_cache(skills_dir, "skill-y")

            # Now it's gone
            self.assertIsNone(load_cached_embedding(skills_dir, "skill-y", "hash"))

    def test_invalidate_nonexistent_no_error(self):
        """Invalidating non-existent cache → no error."""
        with tempfile.TemporaryDirectory() as tmpdir:
            invalidate_embedding_cache(Path(tmpdir), "nonexistent")  # Should not raise


# ════════════════════════════════════════════════════════════════
# H-T07: EMPTY QUERY → EMPTY RESULTS
# ════════════════════════════════════════════════════════════════

class TestEmptyQuery(unittest.TestCase):
    """H-T07: Empty query → empty results."""

    def test_empty_string(self):
        results = _run_async(search_skills_semantic("", [_make_skill()]))
        self.assertEqual(results, [])

    def test_whitespace_only(self):
        results = _run_async(search_skills_semantic("   ", [_make_skill()]))
        self.assertEqual(results, [])

    def test_empty_skills_list(self):
        results = _run_async(search_skills_semantic("github", []))
        self.assertEqual(results, [])

    def test_substring_empty_query(self):
        results = search_skills_substring("", [_make_skill()])
        self.assertEqual(results, [])


# ════════════════════════════════════════════════════════════════
# H-T08: TOP-K LIMIT RESPECTED
# ════════════════════════════════════════════════════════════════

class TestTopKLimit(unittest.TestCase):
    """H-T08: Top-K limit respected."""

    def test_top_k_limits_results(self):
        skills = [_make_skill(f"s{i}", f"Skill {i}", "does things") for i in range(20)]
        results = search_skills_substring("skill things", skills, top_k=5)
        self.assertLessEqual(len(results), 5)

    def test_semantic_top_k(self):
        skills = [_make_skill(f"s{i}", f"Skill {i}", "does stuff") for i in range(20)]
        embed_fn = _fake_embed_fn(dimension=8)
        results = _run_async(search_skills_semantic("skill", skills, embed_fn=embed_fn, top_k=3))
        self.assertLessEqual(len(results), 3)

    def test_fewer_results_than_top_k(self):
        skills = [_make_skill("only", "Only One", "the only skill")]
        results = search_skills_substring("only", skills, top_k=10)
        self.assertEqual(len(results), 1)


if __name__ == '__main__':
    unittest.main()
