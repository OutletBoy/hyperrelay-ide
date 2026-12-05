"""
Rebuild Tokenizers -- Google (Gemini) Provider
===============================================
cl100k_base fallback tokenizer for Google Gemini models.

Google provides a countTokens REST endpoint for accurate token counting:
  POST https://generativelanguage.googleapis.com/v1beta/models/{model}:countTokens
  (Source: https://ai.google.dev/gemini-api/docs/tokens  Retrieved: 2026-04-29)

Google does not publish a standalone offline tokenizer package.  The
countTokens API endpoint is the authoritative path for accurate counts.
Integration with that endpoint belongs to a future slice; F3's responsibility
is establishing the offline fallback surface so that callers have a working
path in all deployment configurations.

cl100k_base is the offline fallback used here.  The documented approximation
is that Gemini uses approximately 4 characters per token for typical prose,
which aligns closely with cl100k_base's characteristic rate.  The discrepancy
is acceptable for token budget estimation purposes -- the API path will
override this approximation once integrated.

TODO: When the countTokens API integration lands (future slice), this module
can be updated to delegate to that API path for accurate counts and retain
cl100k_base only as the offline fallback when the API is unreachable.
"""

from __future__ import annotations

from server.engine_rebuild.tokenizers._base import CL100kEncoder


class GoogleFallbackEncoder(CL100kEncoder):
    """cl100k_base fallback encoder for Google Gemini models.

    Acts as the offline approximation until the countTokens API integration
    is implemented in a future slice.  See module docstring for rationale.
    """
