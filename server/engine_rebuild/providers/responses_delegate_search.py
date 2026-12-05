"""responses_delegate_search.py -- One-shot Responses-API delegated web search.

The xAI/OpenAI counterpart to the Anthropic/Gemini dispatched handlers: given a
delegate-bound ToolContext (the DELEGATE's model + key), run a single
non-streaming Responses call carrying ONLY the native server-side search tool,
and project the result onto WebSearchResult. Reuses the sealed Slice-2 native-
search helpers verbatim (no new search machinery); mirrors gemini_grounding_handler.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from server.engine_rebuild.timeout_config import resolve_timeout

from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.responses_stream import _resolve_base_url, _user_content_parts
from server.engine_rebuild.responses_stream_search import (
    _collect_url_citations,
    _native_search_tools,
    _project_citation_sources,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import stoppable_http
from server.engine_rebuild.tools.web_search import WebSearchProviderError
from server.engine_rebuild.tools.web_search_result import WebSearchResult, WebSearchSource

_log = logging.getLogger(__name__)

# Granular transport timeout (mirrors gemini_grounding._http_client_factory, the
# e6ce5e5 lesson: a one-shot search+synthesis can exceed a 30s blanket -> read=60).
_CONNECT_TIMEOUT = 10.0
_WRITE_TIMEOUT = 10.0
_POOL_TIMEOUT = 10.0


def _http_client_factory() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(
            connect=_CONNECT_TIMEOUT, read=resolve_timeout("web_search_read"),
            write=_WRITE_TIMEOUT, pool=_POOL_TIMEOUT,
        )
    )


def responses_delegate_search(query: str, delegate_ctx: ToolContext) -> WebSearchResult:
    """Run a one-shot Responses web search as the delegate (model + key in ctx)."""
    model = (delegate_ctx.model or "").strip()
    api_key = (delegate_ctx.api_key or "").strip()
    provider = detect_provider(model)  # XAI / OPENAI (no Vertex prefix to bare)

    tools = _native_search_tools(model, provider)
    if not tools:
        # Structurally unreachable for a delegate that passed the resolve gate
        # (spec section 3.4), but fail honestly rather than POST a toolless
        # request (section 14: an honest gap beats an ungrounded answer
        # presented as a search).
        raise WebSearchProviderError(
            f"Delegate model {model!r} exposes no native Responses search tool."
        )

    base_url = _resolve_base_url(provider)
    endpoint = f"{base_url}/responses"
    payload: dict[str, Any] = {
        "model": model,
        "input": [{"type": "message", "role": "user", "content": _user_content_parts(query)}],
        "tools": tools,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    with _http_client_factory() as client:
        # stopkill-b: the person's Stop ends the search at once
        resp = stoppable_http.post(client, getattr(delegate_ctx, "cancel", None), endpoint,
                                   stopped=WebSearchProviderError, json=payload, headers=headers)

    if resp.status_code >= 400:
        body_snippet = (resp.text or "")[:400]
        _log.warning(
            "Responses delegate HTTP %d upstream error body: %s",
            resp.status_code, body_snippet,
        )
        raise WebSearchProviderError(
            f"Delegate search via {model!r} failed: HTTP {resp.status_code}."
        )

    return _parse_responses_search(resp.json(), query, provider, model)


def _parse_responses_search(
    body: Any, query: str, provider: Provider, model: str,
) -> WebSearchResult:
    """Project the non-streaming Responses body onto WebSearchResult.

    answer  = concatenated output_text part text from the message item(s).
    sources = url_citation annotations -> dedup/index (reused) -> WebSearchSource
              with snippet="" (the Responses annotation shape carries no snippet;
              honest empty per section 14, not fabricated -- spec section 3.6).
    """
    output = body.get("output", []) if isinstance(body, dict) else []
    answer_chunks: list[str] = []
    citation_acc: list[dict[str, Any]] = []
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        content = item.get("content", [])
        _collect_url_citations(content, citation_acc)  # reused (filters to output_text/text)
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") in ("output_text", "text"):
                    text = part.get("text")
                    if isinstance(text, str) and text:
                        answer_chunks.append(text)

    answer = "".join(answer_chunks) or None
    indexed = _project_citation_sources(citation_acc)  # reused: [{url,title,index}]
    sources = [
        WebSearchSource(url=row["url"], title=row["title"], snippet="")
        for row in indexed
    ]
    return WebSearchResult(
        query=query, answer=answer, sources=sources,
        provider=provider.value, model_id=model,
    )
