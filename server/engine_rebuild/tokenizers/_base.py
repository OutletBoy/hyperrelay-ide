"""
Rebuild Tokenizers -- Shared Protocol and cl100k_base Helper
=============================================================
Defines the TokenEncoder Protocol that all per-provider tokenizer objects
must satisfy, and provides the CL100kEncoder concrete class used by
Anthropic, xAI, and Google fallback paths (all three resolve to cl100k_base).
"""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional tiktoken import -- same guard used in token_counter.py
# ---------------------------------------------------------------------------

try:
    import tiktoken as _tiktoken
    _TIKTOKEN_AVAILABLE: bool = True
except ImportError:
    _tiktoken = None  # type: ignore[assignment]
    _TIKTOKEN_AVAILABLE: bool = False


# ---------------------------------------------------------------------------
# TokenEncoder Protocol
# ---------------------------------------------------------------------------

@runtime_checkable
class TokenEncoder(Protocol):
    """Minimal interface every per-provider tokenizer object must satisfy.

    Design rationale: a Protocol (rather than an ABC) lets providers supply
    their own classes without inheriting from a shared base, which is both
    simpler and more testable.  The structural check is enforced by
    isinstance(obj, TokenEncoder) at dispatch boundaries.

    Attributes
    ----------
    encoding_name : str
        Human-readable label for the underlying encoding (e.g. ``"cl100k_base"``,
        ``"o200k_base"``, ``"deepseek"``).  Used in tests and guide documentation.
        Not intended to be a machine-actionable key -- the class *is* the key.
    """

    encoding_name: str

    def count(self, text: str) -> int:
        """Return the token count for *text*.  Must return 0 for empty input."""
        ...


# ---------------------------------------------------------------------------
# TokenizerUnavailable -- typed exception for dispatch failures
# ---------------------------------------------------------------------------

class TokenizerUnavailable(Exception):
    """Raised when a tokenizer cannot be instantiated for a given provider.

    Attributes
    ----------
    provider : Any
        The Provider enum value for which tokenizer construction failed.
    reason : str
        Brief explanation of the failure (e.g. missing dependency).
    """

    def __init__(self, provider: object, reason: str = "") -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(
            f"Tokenizer unavailable for provider {provider!r}"
            + (f": {reason}" if reason else "")
        )


# ---------------------------------------------------------------------------
# CL100kEncoder -- shared cl100k_base implementation
# ---------------------------------------------------------------------------

class CL100kEncoder:
    """Token encoder backed by tiktoken's cl100k_base encoding.

    Used by Anthropic (approximation fallback), xAI (Section 4.6.6.2 (i) pin),
    Google (fallback until countTokens integration lands), and any unknown
    provider that falls through the dispatch registry.

    The encoder is lazily instantiated on first ``count()`` call and then
    held for the object's lifetime.  Thread safety is ensured because tiktoken
    encoder objects are immutable after construction.
    """

    encoding_name: str = "cl100k_base"

    def __init__(self) -> None:
        self._encoder: object | None = None

    def _ensure_encoder(self) -> object | None:
        if self._encoder is not None:
            return self._encoder
        if not _TIKTOKEN_AVAILABLE:
            return None
        try:
            self._encoder = _tiktoken.get_encoding("cl100k_base")  # type: ignore[union-attr]
        except Exception as exc:
            _log.warning(
                "CL100kEncoder: failed to load cl100k_base encoding: %s",
                exc,
                exc_info=True,
            )
            self._encoder = None
        return self._encoder

    def count(self, text: str) -> int:
        """Return the cl100k_base token count for *text*.

        Falls back to a character-ratio heuristic (4 bytes per token) when
        tiktoken is unavailable.
        """
        if not text:
            return 0
        enc = self._ensure_encoder()
        if enc is not None:
            return len(enc.encode(text))  # type: ignore[union-attr]
        # Heuristic fallback: 4 bytes per token is the industry standard for
        # prose-like content (JSON-heavy content benefits from the filetype-aware
        # path in token_counter.count_text -- that path is preserved there).
        return max(1, len(text) // 4)
