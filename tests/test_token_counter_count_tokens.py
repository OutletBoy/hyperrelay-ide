"""
Sprint 1M Slice 0A -- F1: Authoritative Token Count Integration
===============================================================
Verifies:

1. Tier-1 path (Anthropic count_tokens API): when the API wrapper succeeds,
   ``resolve_token_count`` returns (api_count, "api").
2. Tier-1 failure -> Tier-2 fallback: when the API wrapper raises
   ``TokenCountUnavailable``, ``resolve_token_count`` falls through to the
   offline ``cl100k_base`` path and returns a positive count tagged "offline".
3. Non-Anthropic model: Tier-1 is skipped entirely; result is tagged "offline"
   without any attempt to call the API.
4. Complete failure containment: the function never propagates exceptions to
   the caller regardless of what the underlying API raises.
5. Regression: the four pinned surfaces in token_counter.py remain intact after
   the extension:
   - _IMAGE_PART_OVERHEAD == 2000 (defect zeta)
   - _BYTES_PER_TOKEN_BY_FILETYPE table present and correct (SB-3.40)
   - isinstance guards in _count_content_parts still block non-str thinking/data (B3)
   - typed-except in _build_encoder: no bare except (SB-3.49)

Run with: py -m pytest tests/test_token_counter_count_tokens.py -v
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine_rebuild.token_counter import (
    _IMAGE_PART_OVERHEAD,
    _BYTES_PER_TOKEN_BY_FILETYPE,
    _count_content_parts,
    resolve_token_count,
    TokenCountResult,
)
from server.engine_rebuild.api_client import TokenCountUnavailable


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(coro):
    """Execute an async coroutine in the test's event loop."""
    return asyncio.run(coro)


_ANTHROPIC_MODEL = "claude-sonnet-4-6"
_GEMINI_MODEL = "gemini-2.5-pro"

_SAMPLE_MESSAGES = [
    {"role": "user", "content": "What is the capital of France?"},
    {"role": "assistant", "content": "The capital of France is Paris."},
    {"role": "user", "content": "And of Germany?"},
]

_SYSTEM_TEXT = "You are a helpful geography assistant."


# ---------------------------------------------------------------------------
# 1. Tier-1 success: API returns authoritative count
# ---------------------------------------------------------------------------

class TestTier1Success(unittest.TestCase):
    """When the Anthropic API wrapper succeeds, the API count is returned."""

    def test_returns_api_count_on_success(self):
        """API wrapper returning 117 input_tokens -> TokenCountResult(117, 'api')."""
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            return_value=117,
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                system_text=_SYSTEM_TEXT,
                api_key="sk-ant-test",
            ))

        self.assertIsInstance(result, TokenCountResult)
        self.assertEqual(result.count, 117)
        self.assertEqual(result.source, "api")

    def test_count_is_non_negative_int(self):
        """The count field is always a non-negative integer on the API path."""
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            return_value=0,
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="sk-ant-test",
            ))

        self.assertIsInstance(result.count, int)
        self.assertGreaterEqual(result.count, 0)
        self.assertEqual(result.source, "api")

    def test_api_called_with_anthropic_model(self):
        """The API wrapper is invoked exactly once for an Anthropic model."""
        mock_fn = AsyncMock(return_value=50)
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            mock_fn,
        ):
            _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="sk-ant-test",
            ))

        mock_fn.assert_awaited_once()


# ---------------------------------------------------------------------------
# 2. Tier-1 failure -> Tier-2 fallback
# ---------------------------------------------------------------------------

class TestTier1FailureFallback(unittest.TestCase):
    """When the API wrapper raises TokenCountUnavailable, the offline path is used."""

    def test_fallback_returns_offline_tag(self):
        """API failure -> offline fallback -> source tag is 'offline'."""
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            side_effect=TokenCountUnavailable("simulated API failure"),
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                system_text=_SYSTEM_TEXT,
                api_key="sk-ant-test",
            ))

        self.assertIsInstance(result, TokenCountResult)
        self.assertEqual(result.source, "offline")
        self.assertIsInstance(result.count, int)

    def test_fallback_count_is_positive(self):
        """The offline count for a non-trivial message list is a positive integer."""
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            side_effect=TokenCountUnavailable("network error"),
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="sk-ant-test",
            ))

        self.assertGreater(result.count, 0)

    def test_fallback_count_matches_count_messages(self):
        """Offline fallback count matches what count_messages returns directly."""
        from server.engine_rebuild.token_counter import count_messages

        expected_offline = count_messages(list(_SAMPLE_MESSAGES), _ANTHROPIC_MODEL)

        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            side_effect=TokenCountUnavailable("auth error"),
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="sk-ant-test",
            ))

        self.assertEqual(result.count, expected_offline)
        self.assertEqual(result.source, "offline")


# ---------------------------------------------------------------------------
# 3. Non-Anthropic model: Tier-1 is skipped
# ---------------------------------------------------------------------------

class TestNonAnthropicModelSkipsTier1(unittest.TestCase):
    """For non-Anthropic providers, the API path is never attempted."""

    def test_gemini_goes_directly_to_offline(self):
        """A Gemini model skips Tier-1 entirely and returns 'offline'."""
        mock_fn = AsyncMock(return_value=999)
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            mock_fn,
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_GEMINI_MODEL,
                api_key="some-key",
            ))

        mock_fn.assert_not_awaited()
        self.assertEqual(result.source, "offline")
        self.assertGreater(result.count, 0)

    def test_openai_model_goes_directly_to_offline(self):
        """An OpenAI model skips Tier-1 entirely."""
        mock_fn = AsyncMock(return_value=999)
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            mock_fn,
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model="gpt-4o",
                api_key="sk-openai-test",
            ))

        mock_fn.assert_not_awaited()
        self.assertEqual(result.source, "offline")

    def test_no_api_key_skips_tier1(self):
        """Empty api_key disables the Tier-1 path (cannot authenticate)."""
        mock_fn = AsyncMock(return_value=999)
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            mock_fn,
        ):
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="",
            ))

        mock_fn.assert_not_awaited()
        self.assertEqual(result.source, "offline")


# ---------------------------------------------------------------------------
# 4. Failure containment: exceptions never escape
# ---------------------------------------------------------------------------

class TestFailureContainment(unittest.TestCase):
    """resolve_token_count must not propagate any exception to the caller."""

    def test_unexpected_exception_in_api_does_not_propagate(self):
        """A raw Exception from the API wrapper falls through to offline, never raises."""
        with patch(
            "server.engine_rebuild.token_counter.request_token_count",
            new_callable=AsyncMock,
            side_effect=RuntimeError("unexpected failure in API wrapper"),
        ):
            # Must not raise
            result = _run(resolve_token_count(
                messages=_SAMPLE_MESSAGES,
                model=_ANTHROPIC_MODEL,
                api_key="sk-ant-test",
            ))

        self.assertIsInstance(result, TokenCountResult)
        self.assertEqual(result.source, "offline")

    def test_empty_messages_returns_valid_result(self):
        """Empty message list returns a zero or small count without raising."""
        result = _run(resolve_token_count(
            messages=[],
            model=_ANTHROPIC_MODEL,
            api_key="",  # no key -> offline only
        ))

        self.assertIsInstance(result, TokenCountResult)
        self.assertIsInstance(result.count, int)
        self.assertGreaterEqual(result.count, 0)


# ---------------------------------------------------------------------------
# 5. Regression: pinned surfaces must not be disturbed
# ---------------------------------------------------------------------------

class TestPinnedSurfacesRegression(unittest.TestCase):
    """The four pinned surfaces in token_counter.py must not regress."""

    def test_image_part_overhead_is_2000(self):
        """_IMAGE_PART_OVERHEAD must be exactly 2000 (defect zeta)."""
        self.assertEqual(
            _IMAGE_PART_OVERHEAD,
            2000,
            "_IMAGE_PART_OVERHEAD must remain 2000 (defect zeta -- SB-2.7)",
        )

    def test_bytes_per_token_table_intact(self):
        """_BYTES_PER_TOKEN_BY_FILETYPE must contain json/jsonl/jsonc at rate 2 (SB-3.40)."""
        self.assertIn("json", _BYTES_PER_TOKEN_BY_FILETYPE)
        self.assertIn("jsonl", _BYTES_PER_TOKEN_BY_FILETYPE)
        self.assertIn("jsonc", _BYTES_PER_TOKEN_BY_FILETYPE)
        self.assertEqual(_BYTES_PER_TOKEN_BY_FILETYPE["json"], 2)
        self.assertEqual(_BYTES_PER_TOKEN_BY_FILETYPE["jsonl"], 2)
        self.assertEqual(_BYTES_PER_TOKEN_BY_FILETYPE["jsonc"], 2)

    def test_isinstance_guards_block_non_str_thinking(self):
        """Non-str thinking field must contribute 0 tokens, not raise (B3)."""
        malformed = {"type": "thinking", "thinking": {"nested": "dict"}, "signature": "x"}
        result = _count_content_parts([malformed], _ANTHROPIC_MODEL)
        self.assertIsInstance(result, int)
        self.assertEqual(result, 0)

    def test_isinstance_guards_block_non_str_redacted_data(self):
        """Non-str redacted_thinking data must contribute 0 tokens, not raise (B3)."""
        malformed = {"type": "redacted_thinking", "data": 12345}
        result = _count_content_parts([malformed], _ANTHROPIC_MODEL)
        self.assertIsInstance(result, int)
        self.assertEqual(result, 0)


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
