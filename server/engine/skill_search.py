"""
Feature H: Semantic Vector Search

Generates embeddings via the user's configured LLM provider and stores them
locally for vector similarity search against installed skills.

Architecture:
    User query → Generate embedding → Compare against stored skill embeddings
    → Top-N results by cosine similarity → Filter by exact token match → Return

Key design decisions:
- Embeddings generated locally via user's LLM API (OpenAI, Gemini, etc.)
- Stored in .pinpals/skills/.embeddings/ as JSON files
- Regenerated when a skill is installed or updated
- Fallback: If no API key or embedding fails, fall back to substring search
- No external dependency on Convex or any hosted vector DB

Invariants:
- H-INV-1: Embedding failures fall back to substring search (never error).
- H-INV-2: No API calls without user's configured API key.
- H-INV-3: Embedding cache invalidated when skill content changes.
"""

import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

EMBEDDINGS_DIR_NAME = ".embeddings"
DEFAULT_TOP_K = 10
DEFAULT_EMBEDDING_DIM = 256


# ════════════════════════════════════════════════════════════════
# COSINE SIMILARITY (pure math, no dependencies)
# ════════════════════════════════════════════════════════════════

def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two vectors.

    Returns a value between -1.0 and 1.0. Identical vectors → 1.0.
    Zero-magnitude vectors → 0.0.

    Args:
        a: First vector.
        b: Second vector (must be same dimension as a).

    Returns:
        Cosine similarity score.
    """
    if len(a) != len(b) or len(a) == 0:
        return 0.0

    dot = sum(x * y for x, y in zip(a, b))
    mag_a = math.sqrt(sum(x * x for x in a))
    mag_b = math.sqrt(sum(x * x for x in b))

    if mag_a == 0.0 or mag_b == 0.0:
        return 0.0

    return dot / (mag_a * mag_b)


# ════════════════════════════════════════════════════════════════
# EMBEDDING CACHE (file-based, per-skill)
# ════════════════════════════════════════════════════════════════

def _embeddings_dir(skills_dir: Path) -> Path:
    """Return the embeddings cache directory."""
    return skills_dir / EMBEDDINGS_DIR_NAME


def _embedding_cache_path(skills_dir: Path, skill_id: str) -> Path:
    """Return the cache file path for a skill's embedding."""
    return _embeddings_dir(skills_dir) / f"{skill_id}.json"


def _content_hash(text: str) -> str:
    """Compute a hash of text content for cache invalidation."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_cached_embedding(
    skills_dir: Path,
    skill_id: str,
    content_hash: str,
) -> Optional[List[float]]:
    """Load a cached embedding if it exists and content hash matches.

    H-INV-3: Cache invalidated when skill content changes.

    Returns:
        Embedding vector or None if cache miss/stale.
    """
    cache_path = _embedding_cache_path(skills_dir, skill_id)
    if not cache_path.is_file():
        return None

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if data.get("content_hash") != content_hash:
            return None  # Stale — content changed

        embedding = data.get("embedding")
        if isinstance(embedding, list) and len(embedding) > 0:
            return embedding
    except Exception:
        pass

    return None


def save_cached_embedding(
    skills_dir: Path,
    skill_id: str,
    content_hash: str,
    embedding: List[float],
) -> None:
    """Save an embedding to the cache.

    Never raises — cache write failure is non-critical.
    """
    try:
        cache_dir = _embeddings_dir(skills_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)

        cache_path = _embedding_cache_path(skills_dir, skill_id)
        data = {
            "skill_id": skill_id,
            "content_hash": content_hash,
            "embedding": embedding,
            "timestamp": time.time(),
        }
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def invalidate_embedding_cache(skills_dir: Path, skill_id: str) -> None:
    """Remove cached embedding for a skill.

    H-INV-3: Called when skill content is updated.
    """
    cache_path = _embedding_cache_path(skills_dir, skill_id)
    try:
        if cache_path.is_file():
            cache_path.unlink()
    except Exception:
        pass


# ════════════════════════════════════════════════════════════════
# SUBSTRING SEARCH (fallback)
# ════════════════════════════════════════════════════════════════

def search_skills_substring(
    query: str,
    skills: List[Any],
    top_k: int = DEFAULT_TOP_K,
) -> List[Tuple[Any, float]]:
    """Fallback substring search.

    Scores skills by how many query tokens appear in name + description.
    Returns list of (skill, score) tuples sorted by score descending.
    """
    if not query or not query.strip():
        return []

    query_lower = query.lower()
    tokens = query_lower.split()

    results: List[Tuple[Any, float]] = []

    for skill in skills:
        name = (getattr(skill, 'name', '') or '').lower()
        desc = (getattr(skill, 'description', '') or '').lower()
        tags = getattr(skill, 'tags', []) or []
        tags_str = ' '.join(str(t).lower() for t in tags)
        searchable = f"{name} {desc} {tags_str}"

        # Score: fraction of query tokens found
        matches = sum(1 for t in tokens if t in searchable)
        if matches > 0:
            score = matches / len(tokens)
            # Boost exact name match
            if query_lower in name:
                score += 0.5
            results.append((skill, min(score, 1.0)))

    results.sort(key=lambda x: x[1], reverse=True)
    return results[:top_k]


# ════════════════════════════════════════════════════════════════
# SEMANTIC SEARCH (with embedding function injection)
# ════════════════════════════════════════════════════════════════

async def search_skills_semantic(
    query: str,
    skills: List[Any],
    embed_fn: Optional[Callable] = None,
    skills_dir: Optional[Path] = None,
    top_k: int = DEFAULT_TOP_K,
) -> List[Tuple[Any, float]]:
    """Vector search with exact token reranking.

    H-INV-1: Embedding failures fall back to substring search.
    H-INV-2: No API calls without embed_fn (requires configured API key).

    Args:
        query: User search query.
        skills: List of skill objects with name, description, instructions.
        embed_fn: Async callable that takes text → List[float]. None = substring fallback.
        skills_dir: Path to skills dir for embedding cache. None = no caching.
        top_k: Maximum number of results.

    Returns:
        List of (skill, similarity_score) tuples sorted by score descending.
    """
    if not query or not query.strip():
        return []

    if not skills:
        return []

    # H-INV-2: No embed_fn → fallback
    if embed_fn is None:
        return search_skills_substring(query, skills, top_k)

    try:
        # Generate query embedding
        query_embedding = await embed_fn(query)
        if not query_embedding or not isinstance(query_embedding, list):
            return search_skills_substring(query, skills, top_k)

        # Generate or load skill embeddings
        results: List[Tuple[Any, float]] = []

        for skill in skills:
            skill_id = getattr(skill, 'id', '')
            name = getattr(skill, 'name', '') or ''
            desc = getattr(skill, 'description', '') or ''
            text = f"{name}: {desc}"
            c_hash = _content_hash(text)

            # Try cache first
            skill_embedding = None
            if skills_dir:
                skill_embedding = load_cached_embedding(skills_dir, skill_id, c_hash)

            if skill_embedding is None:
                try:
                    skill_embedding = await embed_fn(text)
                    if skills_dir and skill_embedding:
                        save_cached_embedding(skills_dir, skill_id, c_hash, skill_embedding)
                except Exception:
                    continue  # Skip this skill

            if skill_embedding:
                score = cosine_similarity(query_embedding, skill_embedding)
                results.append((skill, score))

        # Sort by similarity
        results.sort(key=lambda x: x[1], reverse=True)

        # Exact token reranking boost
        query_tokens = set(query.lower().split())
        for i, (skill, score) in enumerate(results):
            name = (getattr(skill, 'name', '') or '').lower()
            desc = (getattr(skill, 'description', '') or '').lower()
            searchable = f"{name} {desc}"
            token_matches = sum(1 for t in query_tokens if t in searchable)
            if token_matches > 0:
                boost = 0.1 * (token_matches / len(query_tokens))
                results[i] = (skill, min(score + boost, 1.0))

        results.sort(key=lambda x: x[1], reverse=True)
        return results[:top_k]

    except Exception:
        # H-INV-1: Fallback on any error
        return search_skills_substring(query, skills, top_k)
