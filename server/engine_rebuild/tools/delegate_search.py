"""delegate_search.py -- Route a delegated web search to the delegate's provider.

Given a delegate-bound ToolContext (ctx' carrying the DELEGATE's model + key),
dispatch to whichever search surface that provider exposes:

* Anthropic / Gemini -> REUSE the sealed native dispatched handlers in
  web_search._PROVIDER_HANDLERS verbatim (they already accept (query, ctx) and
  read ctx.model + ctx.api_key). Zero new provider code.
* xAI / OpenAI -> route to responses_delegate_search (Slice B): a one-shot,
  non-streaming Responses call carrying only the native server-side search tool.
  Their native search rides the main stream, not a dispatched _PROVIDER_HANDLERS
  entry, so they need their own one-shot handler rather than a registry lookup.

The caller (WebSearchTool.execute, B2) builds ctx' and owns the incapable-branch
gating; this module is the provider router only. Since websearch (2026-11-14)
the caller also reaches ``responses_delegate_search`` (through this module's
name, so one seam serves both) with the seat's OWN ctx when an OpenAI / xAI seat
runs the dispatched tool instead of its in-stream search.
"""
from __future__ import annotations

from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.providers.responses_delegate_search import (
    responses_delegate_search,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.web_search import (
    _PROVIDER_HANDLERS,
    WebSearchProviderError,
    _bare_model_id,
    _PROVIDER_TO_REGISTRY,
    _UNKNOWN_PROVIDER,
)
from server.engine_rebuild.tools.web_search_result import WebSearchResult

# Providers whose native search rides the main stream (Responses API) rather
# than a dispatched _PROVIDER_HANDLERS entry. Slice A raises cleanly for these
# (their delegate path is Slice B); Slice B routes them to responses_delegate_search.
_RESPONSES_PROVIDERS = frozenset({Provider.XAI, Provider.OPENAI})


def delegate_search(query: str, delegate_ctx: ToolContext) -> WebSearchResult:
    """Run a web search as the delegate identified by delegate_ctx (model+key)."""
    model = (delegate_ctx.model or "").strip()
    # _bare_model_id ONLY for the registry-key lookup (Vertex Gemini -> "gemini");
    # delegate_ctx.model stays VERBATIM so gemini_grounding_handler derives its own
    # dev-API/Vertex route from the original id (LA ctx' Vertex note).
    provider = detect_provider(_bare_model_id(model))

    registry_key = _PROVIDER_TO_REGISTRY.get(provider, _UNKNOWN_PROVIDER)
    handler = _PROVIDER_HANDLERS.get(registry_key)
    if handler is not None:
        return handler(query, delegate_ctx)  # REUSE: anthropic / gemini (ctx' verbatim)

    if provider in _RESPONSES_PROVIDERS:
        # Slice B: xAI/OpenAI delegate -> one-shot Responses native search.
        return responses_delegate_search(query, delegate_ctx)

    raise WebSearchProviderError(
        f"Configured delegate model {model!r} has no web-search surface."
    )
