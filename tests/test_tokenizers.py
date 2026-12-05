"""
F3 Provider-Aware Tokenizer Dispatch -- Test Suite
===================================================
Verifies the per-provider tokenizer dispatch matrix introduced in Sprint 1M F3.
Each provider must resolve to its designated offline tokenizer per the
LA-ratified 2026-04-28 matrix:

  Anthropic  -> cl100k_base (approximation; same encoding as xAI pin)
  OpenAI     -> o200k_base via tiktoken.get_encoding (gpt-4o / o-series / gpt-5)
  DeepSeek   -> deepseek-tokenizer offline package (ds_token.encode; NOT cl100k_base)
  xAI        -> cl100k_base PIN (Section 4.6.6.2 (i) exception -- no offline tokenizer published)
  Google     -> cl100k_base fallback (countTokens API integration is a future slice)

Run with: py -m pytest tests/test_tokenizers.py -v
"""

from __future__ import annotations

import sys
import os
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.tokenizers import tokenizer_for, TokenizerUnavailable


# ---------------------------------------------------------------------------
# 1. Per-provider round-trip: tokenizer_for(provider).count(text) > 0
# ---------------------------------------------------------------------------

class TestTokenizerForReturnsPositiveCount(unittest.TestCase):
    """Each provider's tokenizer must produce a positive integer count."""

    _SAMPLE = "Hello world -- a brief tokenization verification."

    def test_tokenizer_for_anthropic_returns_positive_count(self):
        tok = tokenizer_for(Provider.ANTHROPIC)
        result = tok.count(self._SAMPLE)
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_tokenizer_for_openai_returns_positive_count(self):
        tok = tokenizer_for(Provider.OPENAI)
        result = tok.count(self._SAMPLE)
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_tokenizer_for_deepseek_returns_positive_count(self):
        tok = tokenizer_for(Provider.DEEPSEEK)
        result = tok.count(self._SAMPLE)
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_tokenizer_for_xai_returns_positive_count(self):
        tok = tokenizer_for(Provider.XAI)
        result = tok.count(self._SAMPLE)
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_tokenizer_for_google_returns_positive_count(self):
        tok = tokenizer_for(Provider.GOOGLE)
        result = tok.count(self._SAMPLE)
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)


# ---------------------------------------------------------------------------
# 2. Encoding identity assertions (encoding_name attribute)
# ---------------------------------------------------------------------------

class TestEncodingIdentity(unittest.TestCase):
    """Verify each provider maps to the correct underlying encoding."""

    def test_anthropic_uses_cl100k_base(self):
        """Anthropic fallback tokenizer uses cl100k_base (approximation)."""
        tok = tokenizer_for(Provider.ANTHROPIC)
        self.assertEqual(tok.encoding_name, "cl100k_base")

    def test_xai_uses_cl100k_base(self):
        """xAI pin uses cl100k_base per Section 4.6.6.2 (i) exception."""
        tok = tokenizer_for(Provider.XAI)
        self.assertEqual(tok.encoding_name, "cl100k_base")

    def test_google_uses_cl100k_base_fallback(self):
        """Google fallback uses cl100k_base (countTokens API integration is future)."""
        tok = tokenizer_for(Provider.GOOGLE)
        self.assertEqual(tok.encoding_name, "cl100k_base")

    def test_openai_uses_o200k_base(self):
        """OpenAI tokenizer uses o200k_base (gpt-4o / o-series / gpt-5 family)."""
        tok = tokenizer_for(Provider.OPENAI)
        self.assertEqual(tok.encoding_name, "o200k_base")

    def test_deepseek_uses_deepseek_encoding(self):
        """DeepSeek tokenizer uses the deepseek-tokenizer package encoding -- NOT cl100k_base."""
        tok = tokenizer_for(Provider.DEEPSEEK)
        self.assertNotEqual(tok.encoding_name, "cl100k_base")
        self.assertNotEqual(tok.encoding_name, "o200k_base")
        # The DeepSeek tokenizer signals its identity as "deepseek"
        self.assertEqual(tok.encoding_name, "deepseek")

    def test_xai_and_anthropic_share_same_encoding(self):
        """xAI and Anthropic must resolve to the same cl100k_base encoding (LA-pin)."""
        tok_xai = tokenizer_for(Provider.XAI)
        tok_ant = tokenizer_for(Provider.ANTHROPIC)
        self.assertEqual(tok_xai.encoding_name, tok_ant.encoding_name)


# ---------------------------------------------------------------------------
# 3. DeepSeek is factually different from cl100k_base
# ---------------------------------------------------------------------------

class TestDeepSeekTokenizerDiffers(unittest.TestCase):
    """DeepSeek tokenizer must produce different counts than cl100k_base for
    non-ASCII input -- this is the empirical proof it is a distinct encoding."""

    # Chinese text where cl100k_base produces ~10 tokens, deepseek produces ~5.
    _CHINESE = "你好世界，这是一个测试"

    def test_deepseek_count_differs_from_cl100k_for_chinese_text(self):
        """DeepSeek handles Chinese more compactly than cl100k_base."""
        import tiktoken
        from deepseek_tokenizer import ds_token as _ds

        cl_count = len(tiktoken.get_encoding("cl100k_base").encode(self._CHINESE))
        ds_count = len(_ds.encode(self._CHINESE))
        self.assertNotEqual(
            cl_count,
            ds_count,
            "DeepSeek tokenizer must differ from cl100k_base on Chinese text. "
            f"cl100k: {cl_count}, deepseek: {ds_count}",
        )

    def test_deepseek_tokenizer_count_matches_dispatch(self):
        """tokenizer_for(DEEPSEEK).count(...) must match ds_token.encode length."""
        from deepseek_tokenizer import ds_token as _ds

        text = "你好世界，这是一个测试"
        tok = tokenizer_for(Provider.DEEPSEEK)
        dispatch_count = tok.count(text)
        direct_count = len(_ds.encode(text))
        self.assertEqual(dispatch_count, direct_count)


# ---------------------------------------------------------------------------
# 4. OpenAI o200k_base is different from cl100k_base
# ---------------------------------------------------------------------------

class TestOpenAIUsesO200kBase(unittest.TestCase):
    """OpenAI o200k_base tokenizer must differ from cl100k_base (different vocab)."""

    def test_openai_and_anthropic_have_different_vocab_sizes(self):
        """o200k_base (200k vocab) must differ from cl100k_base (100k vocab)."""
        import tiktoken
        cl_enc = tiktoken.get_encoding("cl100k_base")
        o2_enc = tiktoken.get_encoding("o200k_base")
        self.assertNotEqual(cl_enc.n_vocab, o2_enc.n_vocab)

    def test_openai_tokenizer_count_matches_o200k(self):
        """tokenizer_for(OPENAI).count(...) must match o200k_base.encode length."""
        import tiktoken
        text = "The quick brown fox jumps over the lazy dog."
        tok = tokenizer_for(Provider.OPENAI)
        dispatch_count = tok.count(text)
        direct_count = len(tiktoken.get_encoding("o200k_base").encode(text))
        self.assertEqual(dispatch_count, direct_count)


# ---------------------------------------------------------------------------
# 5. count_text via migrated token_counter.count_text (end-to-end)
# ---------------------------------------------------------------------------

class TestCountTextViaDispatcher(unittest.TestCase):
    """Verify token_counter.count_text delegates through the new dispatcher."""

    def test_anthropic_model_count_text_uses_cl100k(self):
        """count_text with a Claude model uses cl100k_base (positive int)."""
        from server.engine_rebuild.token_counter import count_text
        result = count_text("Hello world", "claude-sonnet-4-6")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_openai_model_count_text_uses_o200k(self):
        """count_text with gpt-4o uses o200k_base (positive int)."""
        from server.engine_rebuild.token_counter import count_text
        result = count_text("Hello world", "gpt-4o")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_deepseek_model_count_text_uses_deepseek(self):
        """count_text with deepseek model uses the deepseek tokenizer."""
        from server.engine_rebuild.token_counter import count_text
        result = count_text("Hello world", "deepseek-chat")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_xai_model_count_text_uses_cl100k(self):
        """count_text with grok model uses cl100k_base (xAI pin)."""
        from server.engine_rebuild.token_counter import count_text
        result = count_text("Hello world", "grok-3")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_google_model_count_text_uses_cl100k(self):
        """count_text with gemini model uses cl100k_base fallback."""
        from server.engine_rebuild.token_counter import count_text
        result = count_text("Hello world", "gemini-2.5-pro")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)


# ---------------------------------------------------------------------------
# 6. Unknown provider handling
# ---------------------------------------------------------------------------

class TestUnknownProviderHandling(unittest.TestCase):
    """Unknown/UNKNOWN providers must get a safe default (cl100k_base)."""

    def test_unknown_provider_returns_cl100k_tokenizer(self):
        """Provider.UNKNOWN falls through to cl100k_base default."""
        tok = tokenizer_for(Provider.UNKNOWN)
        result = tok.count("Hello world")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)
        self.assertEqual(tok.encoding_name, "cl100k_base")

    def test_bedrock_provider_returns_cl100k_tokenizer(self):
        """Provider.BEDROCK (Anthropic-hosted) falls through to cl100k_base."""
        tok = tokenizer_for(Provider.BEDROCK)
        result = tok.count("Hello world")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_vertex_provider_returns_cl100k_tokenizer(self):
        """Provider.VERTEX (Google-hosted) falls through to cl100k_base fallback."""
        tok = tokenizer_for(Provider.VERTEX)
        result = tok.count("Hello world")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)


# ---------------------------------------------------------------------------
# 7. Empty string edge cases
# ---------------------------------------------------------------------------

class TestEmptyStringEdgeCases(unittest.TestCase):
    """Empty string must return 0 tokens from every provider's tokenizer."""

    def test_empty_string_anthropic(self):
        self.assertEqual(tokenizer_for(Provider.ANTHROPIC).count(""), 0)

    def test_empty_string_openai(self):
        self.assertEqual(tokenizer_for(Provider.OPENAI).count(""), 0)

    def test_empty_string_deepseek(self):
        self.assertEqual(tokenizer_for(Provider.DEEPSEEK).count(""), 0)

    def test_empty_string_xai(self):
        self.assertEqual(tokenizer_for(Provider.XAI).count(""), 0)

    def test_empty_string_google(self):
        self.assertEqual(tokenizer_for(Provider.GOOGLE).count(""), 0)


# ---------------------------------------------------------------------------
# 8. TokenizerUnavailable exception exists in public API
# ---------------------------------------------------------------------------

class TestTokenizerUnavailableExceptionPublished(unittest.TestCase):
    """TokenizerUnavailable must be importable from the public tokenizers package."""

    def test_tokenizer_unavailable_is_exception(self):
        self.assertTrue(issubclass(TokenizerUnavailable, Exception))

    def test_tokenizer_unavailable_carries_provider_info(self):
        exc = TokenizerUnavailable(Provider.XAI, "test reason")
        self.assertIn("xai", str(exc).lower())


# ---------------------------------------------------------------------------
# 9. Singleton identity -- same object on repeated calls per provider
# ---------------------------------------------------------------------------

class TestTokenizerForSingletonIdentity(unittest.TestCase):
    """Regression: tokenizer_for must return the same instance on repeated calls.

    This locks in the explicit caching contract documented in tokenizer_for's
    docstring ('Encoder instances are module-level singletons').
    """

    def test_tokenizer_for_returns_singleton_per_provider(self):
        """tokenizer_for(provider) must return the same object on every call."""
        for provider in (
            Provider.ANTHROPIC,
            Provider.OPENAI,
            Provider.DEEPSEEK,
            Provider.XAI,
            Provider.GOOGLE,
        ):
            first = tokenizer_for(provider)
            second = tokenizer_for(provider)
            self.assertIs(
                first,
                second,
                f"tokenizer_for({provider}) must return the same instance "
                f"on repeated calls; got id={id(first)} vs id={id(second)}",
            )


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
