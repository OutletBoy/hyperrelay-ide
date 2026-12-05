"""Rebuild Engine -- Responses-API native web-search helpers.

The request-side native-tool list (``_native_search_tools``) and the response-side
citation/search-event projection (``_web_search_query`` / ``_web_search_event`` /
``_collect_url_citations`` / ``_project_citation_sources``) extracted from
``responses_stream`` (S2.5-b Slice 2, §9 anti-monolith pre-flight). One module = the
native-search concern, request + response.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from server.engine_rebuild.model_router import Provider, model_web_search_capable
from server.engine_rebuild.stream_events import (
    Citations,
    StreamEvent,
    WebSearchEnd,
    WebSearchStart,
)


def _native_search_tools(model_id: str, provider: Provider) -> list[dict[str, Any]]:
    """Return the provider-native server-side search tool entries for this model.

    xAI capable models (grok-4/grok-code) get BOTH ``web_search`` and
    ``x_search`` (Stable xai.py:223-227 proven hybrid; Q4-verified option
    names 2026-06-04). OpenAI capable models (gpt-5.x/gpt-4.1) get
    ``web_search`` only (x_search is xAI-specific; Slice 2). Non-capable models
    and all other providers return an empty list.
    """
    if provider is Provider.XAI and model_web_search_capable(model_id, provider):
        return [{"type": "web_search"}, {"type": "x_search"}]
    if provider is Provider.OPENAI and model_web_search_capable(model_id, provider):
        # OpenAI Responses native web search: web_search ONLY (x_search is xAI-specific).
        # sec.14/Q4 (Task 3): confirmed type string is "web_search" (not "web_search_preview")
        # for gpt-5.x/4.1 against current OpenAI docs + Stable web_search_config.py:286.
        return [{"type": "web_search"}]
    return []


def _web_search_query(item: dict[str, Any]) -> str:
    """Extract the search term from a web_search_call item (defensive chain).

    The term may live at the top level (``query``), nested under the action
    object (``action.query`` -- current Responses shape), or under the Stable
    backstop's fallback keys (``search_query`` / ``input``). Returns the empty
    string when the provider does not surface it (the card shows a generic
    placeholder, per web-search.js)."""
    direct = item.get("query")
    if isinstance(direct, str) and direct:
        return direct
    action = item.get("action")
    if isinstance(action, dict):
        aq = action.get("query")
        if isinstance(aq, str) and aq:
            return aq
    for key in ("search_query", "input"):
        v = item.get(key)
        if isinstance(v, str) and v:
            return v
    return ""


def _web_search_event(item: dict[str, Any]) -> list[StreamEvent]:
    """Map a web_search_call item to a search-lifecycle event by status.

    status ``completed`` -> WebSearchEnd; ``searching`` / ``in_progress`` /
    absent -> WebSearchStart. Called from BOTH output_item.added (search opens,
    in_progress -> Start) and output_item.done (search closes, completed ->
    End), so the status field -- not the SSE event name -- drives the mapping."""
    query = _web_search_query(item)
    if item.get("status") == "completed":
        return [WebSearchEnd(query=query)]
    return [WebSearchStart(query=query)]


def _collect_url_citations(
    content_parts: Any, citation_acc: list[dict[str, Any]],
) -> None:
    """Append every url_citation annotation found on output_text parts to *acc*.

    Mirrors the Stable extraction shape (openai_provider.py:652-660): iterate
    output_text / text content parts and harvest annotations whose type is
    ``url_citation``. Dedup + indexing happen later in
    _project_citation_sources, so raw annotation dicts are accumulated here."""
    if not isinstance(content_parts, list):
        return
    for cp in content_parts:
        if not isinstance(cp, dict) or cp.get("type") not in ("output_text", "text"):
            continue
        for ann in cp.get("annotations", []) or ():
            if isinstance(ann, dict) and ann.get("type") == "url_citation":
                citation_acc.append(ann)


def _project_citation_sources(
    annotations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Dedup url_citation annotations by URL, then assign a 1-based index.

    First occurrence of a URL wins (its title is kept), preserving the
    provider's relevance order; later duplicates are dropped. Mirrors
    anthropic_native_search._project_sources:303-329 and the Stable
    normalize_openai_citations dedupe. Handles BOTH the Responses shape
    (top-level url/title) and the Chat-Completions shape (nested under a
    ``url_citation`` key). Output rows are the EXACT shape web-search.js reads:
    ``{"url", "title", "index"}``."""
    seen: set[str] = set()
    sources: list[dict[str, Any]] = []
    for ann in annotations:
        if not isinstance(ann, dict):
            continue
        data = ann.get("url_citation", ann)
        if not isinstance(data, dict):
            continue
        url = str(data.get("url", "")).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        # `title` is the only title-bearing field on the Sec 14/Q4-verified
        # url_citation shape (url/title/start_index/end_index). xAI populates it
        # with a bare number ("1".."6") rather than a page title -- a divergence
        # from OpenAI on the same Responses API. When the title is empty or
        # purely numeric, fall back to the URL hostname (www. stripped) so the
        # Sources footer reads "(1) example.com", not "(1) 1". OpenAI's genuine
        # titles are non-numeric and pass through untouched.
        resolved = str(data.get("title", "")).strip()
        if (not resolved) or resolved.isdigit():
            host = urlparse(url).hostname or ""
            if host.startswith("www."):
                host = host[4:]
            resolved = host or url  # never empty (url already non-blank); never raises
        sources.append({"url": url, "title": resolved, "index": len(sources) + 1})
    return sources
