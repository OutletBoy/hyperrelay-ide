"""
Provider Adapters for HyperRelay LLM Bridge
============================================
Each provider module exports a single ``call_async(request, ctx)`` coroutine
that performs an async streaming LLM call via httpx.

Providers import shared infrastructure (stream registry, streaming classes,
models) from ``llm_bridge`` — NOT the other way around.  This avoids
circular imports.

Usage from LLMBridge::

    from server.engine.providers import gemini, anthropic, xai, openai_provider
    from server.engine.providers.context import ProviderCallContext

    ctx = self._build_provider_context()
    response = await gemini.call_async(request, ctx)
"""

from server.engine.providers.context import ProviderCallContext

__all__ = [
    "ProviderCallContext",
]
