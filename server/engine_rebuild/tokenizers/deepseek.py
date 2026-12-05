"""
Rebuild Tokenizers -- DeepSeek Provider
=========================================
Offline tokenizer for DeepSeek models using the deepseek-tokenizer package.

DeepSeek publishes an offline tokenizer as a standalone Python package:
  pip install deepseek-tokenizer

The package exposes a module-level singleton ``ds_token`` with an
``encode(text)`` method that returns a list of integer token IDs.
This is a SentencePiece-based tokenizer with a custom vocabulary distinct
from cl100k_base -- DeepSeek-V3's tokenizer_config.json confirms LlamaTokenizerFast
with a specialized multilingual vocabulary.  Chinese text in particular is
tokenized far more compactly (~50% fewer tokens) by the DeepSeek tokenizer
than by cl100k_base.

Authoritative references:
  - PyPI package: https://pypi.org/project/deepseek-tokenizer/
    Retrieved: 2026-04-29
  - GitHub: https://github.com/AndersonBY/deepseek-tokenizer
    Retrieved: 2026-04-29
  - HuggingFace tokenizer config confirming LlamaTokenizerFast + custom vocab:
    https://huggingface.co/deepseek-ai/DeepSeek-V3/blob/main/tokenizer_config.json
    Retrieved: 2026-04-29

If the package is unavailable (ImportError), falls back to cl100k_base and
logs a warning.  This degraded path exists only so the engine remains
functional in environments where deepseek-tokenizer hasn't been installed;
the discrepancy is logged explicitly so operators can install the correct
dependency.
"""

from __future__ import annotations

import logging

_log = logging.getLogger(__name__)

try:
    from deepseek_tokenizer import ds_token as _ds_token
    _DEEPSEEK_AVAILABLE: bool = True
except ImportError:
    _ds_token = None  # type: ignore[assignment]
    _DEEPSEEK_AVAILABLE: bool = False

from server.engine_rebuild.tokenizers._base import CL100kEncoder

_DEEPSEEK_ENCODING_LABEL: str = "deepseek"


class DeepSeekOfflineEncoder:
    """deepseek-tokenizer offline encoder for DeepSeek models.

    The underlying ``ds_token`` singleton is thread-safe (no mutable state
    held on this class beyond the optional fallback reference).

    If deepseek-tokenizer is not installed, emits a one-time warning and
    degrades to cl100k_base.  The degraded path is intentionally visible --
    it is always preferable to log the mismatch than to silently produce
    inaccurate counts.
    """

    encoding_name: str = _DEEPSEEK_ENCODING_LABEL

    def __init__(self) -> None:
        self._fallback: CL100kEncoder | None = None
        if not _DEEPSEEK_AVAILABLE:
            _log.warning(
                "DeepSeekOfflineEncoder: deepseek-tokenizer package not installed "
                "(pip install deepseek-tokenizer). Falling back to cl100k_base "
                "approximation -- token counts will be less accurate for "
                "DeepSeek models, particularly for non-ASCII content."
            )
            self._fallback = CL100kEncoder()

    def count(self, text: str) -> int:
        """Return the DeepSeek token count for *text*."""
        if not text:
            return 0
        if self._fallback is not None:
            return self._fallback.count(text)
        try:
            return len(_ds_token.encode(text))  # type: ignore[union-attr]
        except Exception as exc:
            _log.warning(
                "DeepSeekOfflineEncoder: ds_token.encode failed for text of "
                "length %d: %s -- returning heuristic estimate.",
                len(text),
                exc,
                exc_info=True,
            )
            return max(1, len(text) // 4)
