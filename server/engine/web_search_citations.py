"""
Web Search Citation Normalizer for HyperRelay
===============================================
Pure-function module that converts provider-specific grounding/citation
metadata into a normalized format for frontend rendering.

Each provider returns citations in a different structure:
  - Google Gemini: groundingMetadata (chunks, supports, segments)
  - Anthropic Claude: encrypted_content citations with page_url/title
  - xAI Grok: inline URL references in web_search results
  - OpenAI: url_citation annotations in search model responses

This module normalizes all of them into a single NormalizedCitation schema
that the frontend can render uniformly.

This module has ZERO I/O. All functions are pure and deterministic.

Author: HyperRelay Architect
Phase: T1.4 — Native Web Search
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ════════════════════════════════════════════════════════════════════════════
# Normalized Citation Schema
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class CitationSource:
    """A single web source referenced by the model's response."""
    index: int          # 1-based index for display: [1], [2], etc.
    url: str            # Full URL of the source
    title: str          # Page title (may be empty)
    snippet: str        # Text snippet from the source (may be empty)


@dataclass(frozen=True)
class CitationSegment:
    """A segment of the model's response text that is grounded by sources."""
    text: str                       # The grounded text segment
    start_index: int                # Character offset in the full response
    end_index: int                  # Character end offset
    source_indices: List[int]       # 1-based indices into sources list
    confidence_scores: List[float]  # Per-source confidence (0.0–1.0)


@dataclass(frozen=True)
class NormalizedCitations:
    """Provider-agnostic citation data for a single LLM response."""
    provider: str                           # "google", "anthropic", "openai", "xai"
    sources: List[CitationSource]           # Deduplicated list of web sources
    segments: List[CitationSegment]         # Text segments with source mapping
    search_queries: List[str]               # Queries the model used to search
    raw_metadata: Optional[Dict[str, Any]]  # Original provider metadata (for debugging)


# ════════════════════════════════════════════════════════════════════════════
# Google Gemini: groundingMetadata Normalizer
# ════════════════════════════════════════════════════════════════════════════

def normalize_gemini_grounding(metadata: Dict[str, Any]) -> Optional[NormalizedCitations]:
    """
    Convert Gemini groundingMetadata into NormalizedCitations.

    Gemini returns:
      - groundingChunks[].web.uri / .title
      - groundingSupports[].segment.text/.startIndex/.endIndex
      - groundingSupports[].groundingChunkIndices[] (0-based into groundingChunks)
      - groundingSupports[].confidenceScores[]
      - webSearchQueries[]

    Args:
        metadata: The 'groundingMetadata' dict from a Gemini response candidate.

    Returns:
        NormalizedCitations, or None if metadata is empty/invalid.
    """
    if not metadata or not isinstance(metadata, dict):
        return None

    # ── Sources from groundingChunks ──
    grounding_chunks = metadata.get("groundingChunks", [])
    if not grounding_chunks:
        return None

    sources: List[CitationSource] = []
    for i, chunk in enumerate(grounding_chunks):
        web = chunk.get("web", {})
        if not web:
            continue
        url = str(web.get("uri", "")).strip()
        title = str(web.get("title", "")).strip()
        if url:
            sources.append(CitationSource(
                index=i + 1,  # 1-based for display
                url=url,
                title=title,
                snippet="",  # Gemini grounding doesn't provide snippets
            ))

    if not sources:
        return None

    # ── Segments from groundingSupports ──
    segments: List[CitationSegment] = []
    grounding_supports = metadata.get("groundingSupports", [])
    for support in grounding_supports:
        if not isinstance(support, dict):
            continue

        segment_data = support.get("segment", {})
        if not isinstance(segment_data, dict):
            continue

        text = str(segment_data.get("text", "")).strip()
        start_idx = segment_data.get("startIndex", 0)
        end_idx = segment_data.get("endIndex", 0)

        # Convert 0-based chunk indices to 1-based source indices
        chunk_indices = support.get("groundingChunkIndices", [])
        source_indices = [idx + 1 for idx in chunk_indices if isinstance(idx, int)]

        confidence = support.get("confidenceScores", [])
        confidence_scores = [
            float(s) for s in confidence
            if isinstance(s, (int, float))
        ]

        if text and source_indices:
            segments.append(CitationSegment(
                text=text,
                start_index=int(start_idx) if isinstance(start_idx, int) else 0,
                end_index=int(end_idx) if isinstance(end_idx, int) else 0,
                source_indices=source_indices,
                confidence_scores=confidence_scores,
            ))

    # ── Search queries ──
    search_queries = [
        str(q).strip()
        for q in metadata.get("webSearchQueries", [])
        if str(q).strip()
    ]

    return NormalizedCitations(
        provider="google",
        sources=sources,
        segments=segments,
        search_queries=search_queries,
        raw_metadata=metadata,
    )


# ════════════════════════════════════════════════════════════════════════════
# OpenAI: url_citation Annotation Normalizer
# ════════════════════════════════════════════════════════════════════════════

def normalize_openai_citations(
    annotations: List[Dict[str, Any]],
    search_queries: Optional[List[str]] = None,
    raw_metadata: Optional[Dict[str, Any]] = None,
) -> Optional[NormalizedCitations]:
    """
    Convert OpenAI url_citation annotations into NormalizedCitations.

    OpenAI Responses API returns annotations on output_text content:
      - annotations[].type == "url_citation"
      - annotations[].url / .title / .start_index / .end_index

    Chat Completions search models return annotations on message:
      - annotations[].type == "url_citation"
      - annotations[].url_citation.url / .title / .start_index / .end_index

    This function handles both formats.

    Args:
        annotations: List of annotation dicts from the OpenAI response.
        search_queries: Optional list of search queries (from web_search_call events).
        raw_metadata: Optional raw metadata dict for debugging.

    Returns:
        NormalizedCitations, or None if no valid citations found.
    """
    if not annotations or not isinstance(annotations, list):
        return None

    # Deduplicate sources by URL (same URL may appear in multiple annotations)
    url_to_index: Dict[str, int] = {}
    sources: List[CitationSource] = []
    segments: List[CitationSegment] = []

    for ann in annotations:
        if not isinstance(ann, dict):
            continue

        ann_type = ann.get("type", "")
        if ann_type != "url_citation":
            continue

        # Handle both Responses API format and Chat Completions format
        # Responses API: url, title, start_index, end_index at top level
        # Chat Completions: nested under url_citation key
        citation_data = ann.get("url_citation", ann)
        if isinstance(citation_data, dict):
            url = str(citation_data.get("url", "")).strip()
            title = str(citation_data.get("title", "")).strip()
            start_idx = citation_data.get("start_index", 0)
            end_idx = citation_data.get("end_index", 0)
        else:
            continue

        if not url:
            continue

        # Get or create source index (1-based)
        if url not in url_to_index:
            source_idx = len(sources) + 1
            url_to_index[url] = source_idx
            sources.append(CitationSource(
                index=source_idx,
                url=url,
                title=title,
                snippet="",  # OpenAI doesn't provide snippets in annotations
            ))

        source_idx = url_to_index[url]

        # Create segment for this annotation
        segments.append(CitationSegment(
            text="",  # OpenAI annotations reference by character offset, not text
            start_index=int(start_idx) if isinstance(start_idx, (int, float)) else 0,
            end_index=int(end_idx) if isinstance(end_idx, (int, float)) else 0,
            source_indices=[source_idx],
            confidence_scores=[1.0],  # OpenAI doesn't provide confidence scores
        ))

    if not sources:
        return None

    return NormalizedCitations(
        provider="openai",
        sources=sources,
        segments=segments,
        search_queries=search_queries or [],
        raw_metadata=raw_metadata,
    )


# ════════════════════════════════════════════════════════════════════════════
# Serialization Helper
# ════════════════════════════════════════════════════════════════════════════

def citations_to_dict(citations: Optional[NormalizedCitations]) -> Optional[Dict[str, Any]]:
    """
    Serialize NormalizedCitations to a plain dict for SSE event emission.

    Args:
        citations: NormalizedCitations instance, or None.

    Returns:
        JSON-serializable dict, or None if input is None.
    """
    if citations is None:
        return None

    return {
        "provider": citations.provider,
        "sources": [
            {
                "index": s.index,
                "url": s.url,
                "title": s.title,
                "snippet": s.snippet,
            }
            for s in citations.sources
        ],
        "segments": [
            {
                "text": seg.text,
                "start_index": seg.start_index,
                "end_index": seg.end_index,
                "source_indices": seg.source_indices,
                "confidence_scores": seg.confidence_scores,
            }
            for seg in citations.segments
        ],
        "search_queries": citations.search_queries,
    }
