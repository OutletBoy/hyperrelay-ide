"""
Rebuild Tokenizers -- Provider-Aware Dispatch
==============================================
Public entry point for the per-provider tokenizer registry.

Usage
-----
    from server.engine_rebuild.tokenizers import tokenizer_for
    from server.engine_rebuild.model_router import Provider

    tok = tokenizer_for(Provider.OPENAI)
    n   = tok.count("Hello world")

Public exports
--------------
  tokenizer_for(provider) -> TokenEncoder
      Return the TokenEncoder instance for the given Provider enum value.
      Always returns a usable encoder -- unknown providers fall through to
      the cl100k_base default rather than raising.

  TokenEncoder  (Protocol)
      Structural interface all provider encoders satisfy:
        .encoding_name : str  -- human-readable label
        .count(text)   -> int -- token count; 0 for empty input

  TokenizerUnavailable  (Exception)
      Raised when a tokenizer instance cannot be constructed.
      Carries .provider and .reason attributes for diagnostics.

Dispatch mechanics
------------------
The registry is a dict[Provider, type[TokenEncoder]] mapping each Provider
enum member to its designated encoder class.  ``tokenizer_for`` performs a
single O(1) dict lookup.  Encoder instances are singletons held in a
module-level cache -- instantiation is lazy (happens on first call per
provider) and the cache persists for the process lifetime.

Unknown and hosted-proxy providers (BEDROCK, VERTEX, UNKNOWN) fall through
to the cl100k_base default via the registry's ``_DEFAULT_ENCODER_CLASS``.
"""

from __future__ import annotations

import threading
from typing import ClassVar

from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.tokenizers._base import (
    CL100kEncoder,
    TokenEncoder,
    TokenizerUnavailable,
)
from server.engine_rebuild.tokenizers.anthropic import AnthropicApproximationEncoder
from server.engine_rebuild.tokenizers.openai import OpenAIExactEncoder
from server.engine_rebuild.tokenizers.deepseek import DeepSeekOfflineEncoder
from server.engine_rebuild.tokenizers.xai import XAIApproximationEncoder
from server.engine_rebuild.tokenizers.google import GoogleFallbackEncoder

__all__ = [
    "tokenizer_for",
    "TokenEncoder",
    "TokenizerUnavailable",
]

# ---------------------------------------------------------------------------
# Registry -- maps Provider -> encoder class
# ---------------------------------------------------------------------------
# Design: dict[Provider, type] dispatch chosen over if/elif chains (§4.5.3)
# and over match statements (less portable across Python 3.9/3.10 installs).
# Dict lookup is O(1), trivially extensible, and structurally distinct from
# the string-comparison if-chain it replaces in _resolve_encoding_name.

_ENCODER_REGISTRY: dict[Provider, type[TokenEncoder]] = {
    Provider.ANTHROPIC: AnthropicApproximationEncoder,
    Provider.OPENAI:    OpenAIExactEncoder,
    Provider.DEEPSEEK:  DeepSeekOfflineEncoder,
    Provider.XAI:       XAIApproximationEncoder,
    Provider.GOOGLE:    GoogleFallbackEncoder,
    # Hosted-proxy providers share their parent's encoding:
    # BEDROCK = Anthropic-on-AWS -> cl100k_base approximation
    # VERTEX  = Google-on-GCP   -> cl100k_base fallback
    Provider.BEDROCK:  AnthropicApproximationEncoder,
    Provider.VERTEX:   GoogleFallbackEncoder,
    # UNKNOWN: use the universal default
    Provider.UNKNOWN:  CL100kEncoder,
}

_DEFAULT_ENCODER_CLASS: type[TokenEncoder] = CL100kEncoder

# Instance cache -- created on first call, reused for process lifetime.
_instance_cache: dict[Provider, TokenEncoder] = {}
_cache_lock: threading.Lock = threading.Lock()


def tokenizer_for(provider: Provider) -> TokenEncoder:
    """Return the per-provider offline TokenEncoder for *provider*.

    Thread-safe.  Encoder instances are module-level singletons; the same
    object is returned on every call for a given provider.

    Parameters
    ----------
    provider:
        A ``Provider`` enum value from ``server.engine_rebuild.model_router``.

    Returns
    -------
    TokenEncoder
        A fully initialised encoder satisfying the TokenEncoder Protocol.
        Never raises -- unknown providers return the cl100k_base default.
    """
    with _cache_lock:
        if provider in _instance_cache:
            return _instance_cache[provider]

    # Determine the encoder class outside the lock (construction may be slow
    # for DeepSeek on first call when the package is warming up).
    encoder_class = _ENCODER_REGISTRY.get(provider, _DEFAULT_ENCODER_CLASS)
    instance = encoder_class()

    with _cache_lock:
        # Double-check -- another thread may have beaten us.
        if provider not in _instance_cache:
            _instance_cache[provider] = instance
        return _instance_cache[provider]
