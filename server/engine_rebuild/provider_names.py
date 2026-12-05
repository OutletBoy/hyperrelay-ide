"""provider_names.py -- the plain name of each provider, as the person reads it.

One home for the words, in the engine so engine modules (first_word_watch)
never import routes; ``server.routes.stream_refusal`` re-exports it for the
retry notice. Test-pinned against ``Provider``: every provider has a name.
"""
from __future__ import annotations

PROVIDER_NAMES: dict[str, str] = {
    "anthropic": "Anthropic", "google": "Google", "vertex": "Google Cloud Vertex AI",
    "openai": "OpenAI", "xai": "xAI", "deepseek": "DeepSeek",
    "bedrock": "Amazon Bedrock", "ollama": "Ollama", "lmstudio": "LM Studio",
    "openai_compat": "an OpenAI-compatible service",
    "unknown": "an unnamed provider",
}

__all__ = ["PROVIDER_NAMES"]
