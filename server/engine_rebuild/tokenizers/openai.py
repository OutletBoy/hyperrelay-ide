"""
Rebuild Tokenizers -- OpenAI Provider
======================================
Exact tokenizer for OpenAI models using tiktoken's o200k_base encoding.

OpenAI GPT-4o, o1, o3, o4-mini, and GPT-5.x models all use the o200k_base
encoding per the tiktoken model registry.

Authoritative reference: tiktoken model-to-encoding map
  https://github.com/openai/tiktoken/blob/main/tiktoken/model.py
  Retrieved: 2026-04-29

Model families covered by o200k_base (as of 2026-04-29):
  - gpt-4o (and variants)
  - o1, o3, o4-mini
  - gpt-5, gpt-4.1

Older gpt-4, gpt-3.5-turbo variants use cl100k_base; however, HyperRelay's
route_request defaults always resolve to the latest model families, so
o200k_base is the correct current-generation encoding for this provider.
"""

from __future__ import annotations

import logging

_log = logging.getLogger(__name__)

try:
    import tiktoken as _tiktoken
    _TIKTOKEN_AVAILABLE: bool = True
except ImportError:
    _tiktoken = None  # type: ignore[assignment]
    _TIKTOKEN_AVAILABLE: bool = False

# Fallback import for when o200k_base construction fails.
from server.engine_rebuild.tokenizers._base import CL100kEncoder

_OPENAI_ENCODING: str = "o200k_base"


class OpenAIExactEncoder:
    """tiktoken o200k_base encoder for OpenAI current-generation models.

    The encoder is lazily instantiated on first ``count()`` call.  If
    tiktoken is unavailable or o200k_base cannot be loaded, falls back to
    the cl100k_base approximation and logs a warning.
    """

    encoding_name: str = _OPENAI_ENCODING

    def __init__(self) -> None:
        self._encoder: object | None = None
        self._fallback: CL100kEncoder | None = None
        self._fallback_active: bool = False

    def _ensure_encoder(self) -> object | None:
        if self._encoder is not None or self._fallback_active:
            return self._encoder
        if not _TIKTOKEN_AVAILABLE:
            _log.warning(
                "OpenAIExactEncoder: tiktoken unavailable -- falling back to "
                "cl100k_base approximation for OpenAI token counts."
            )
            self._fallback = CL100kEncoder()
            self._fallback_active = True
            return None
        try:
            self._encoder = _tiktoken.get_encoding(_OPENAI_ENCODING)  # type: ignore[union-attr]
        except Exception as exc:
            _log.warning(
                "OpenAIExactEncoder: failed to load %s encoding: %s -- "
                "falling back to cl100k_base approximation.",
                _OPENAI_ENCODING,
                exc,
                exc_info=True,
            )
            self._fallback = CL100kEncoder()
            self._fallback_active = True
        return self._encoder

    def count(self, text: str) -> int:
        """Return the o200k_base token count for *text*."""
        if not text:
            return 0
        enc = self._ensure_encoder()
        if enc is not None:
            return len(enc.encode(text))  # type: ignore[union-attr]
        assert self._fallback is not None, (
            "Invariant: _ensure_encoder() always sets _fallback on failure"
        )
        return self._fallback.count(text)
