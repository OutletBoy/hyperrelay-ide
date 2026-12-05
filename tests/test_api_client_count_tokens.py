"""
Sprint 1M Slice 0A -- F1: request_token_count wrapper tests
============================================================
Verifies the api_client.py addition:

1. Success path: SDK returns an object with .input_tokens -> wrapper returns
   that integer.
2. Hard failure: any SDK exception is converted to ``TokenCountUnavailable``
   (the typed exception exposed from api_client).
3. TokenCountUnavailable is a distinct, importable exception type.
4. The wrapper is a proper async function.

Run with: py -m pytest tests/test_api_client_count_tokens.py -v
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

from server.engine_rebuild.api_client import (
    TokenCountUnavailable,
    request_token_count,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(coro):
    """Execute an async coroutine synchronously in a fresh event loop."""
    return asyncio.run(coro)


_API_KEY = "sk-ant-test-key"
_MODEL = "claude-sonnet-4-6"
_MESSAGES = [
    {"role": "user", "content": "How far is the moon?"},
]
_SYSTEM = "You are an astronomy assistant."
_TOOLS: list[dict] = []


def _make_count_response(input_tokens: int):
    """Build a mock response object with .input_tokens attribute."""
    resp = MagicMock()
    resp.input_tokens = input_tokens
    return resp


# ---------------------------------------------------------------------------
# 1. TokenCountUnavailable: importable and distinct
# ---------------------------------------------------------------------------

class TestTokenCountUnavailableType(unittest.TestCase):
    """TokenCountUnavailable is an independently importable exception type."""

    def test_is_exception_subclass(self):
        """TokenCountUnavailable must subclass Exception."""
        self.assertTrue(issubclass(TokenCountUnavailable, Exception))

    def test_can_be_raised_and_caught(self):
        """TokenCountUnavailable can be raised and caught by name."""
        with self.assertRaises(TokenCountUnavailable):
            raise TokenCountUnavailable("test message")

    def test_message_preserved(self):
        """The message string is accessible via str()."""
        exc = TokenCountUnavailable("network unreachable")
        self.assertIn("network unreachable", str(exc))

    def test_is_not_generic_exception(self):
        """TokenCountUnavailable must NOT be the base Exception class itself."""
        self.assertIsNot(TokenCountUnavailable, Exception)


# ---------------------------------------------------------------------------
# 2. request_token_count: success path
# ---------------------------------------------------------------------------

class TestRequestTokenCountSuccess(unittest.TestCase):
    """When the SDK call succeeds, request_token_count returns the integer count."""

    def test_returns_input_tokens_integer(self):
        """Mock SDK returning input_tokens=83 -> wrapper returns 83."""
        mock_response = _make_count_response(83)

        # Patch the AsyncAnthropic client's messages.count_tokens method
        mock_client = MagicMock()
        mock_client.messages.count_tokens = AsyncMock(return_value=mock_response)

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            result = _run(request_token_count(
                api_key=_API_KEY,
                model=_MODEL,
                messages=_MESSAGES,
                system_text=_SYSTEM,
                tools=_TOOLS,
            ))

        self.assertEqual(result, 83)
        self.assertIsInstance(result, int)

    def test_returns_zero_count(self):
        """A response with input_tokens=0 is returned as-is."""
        mock_response = _make_count_response(0)
        mock_client = MagicMock()
        mock_client.messages.count_tokens = AsyncMock(return_value=mock_response)

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            result = _run(request_token_count(
                api_key=_API_KEY,
                model=_MODEL,
                messages=_MESSAGES,
            ))

        self.assertEqual(result, 0)

    def test_sdk_called_with_model_and_messages(self):
        """The SDK call receives the model and messages arguments."""
        mock_response = _make_count_response(42)
        mock_client = MagicMock()
        count_mock = AsyncMock(return_value=mock_response)
        mock_client.messages.count_tokens = count_mock

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            _run(request_token_count(
                api_key=_API_KEY,
                model=_MODEL,
                messages=_MESSAGES,
            ))

        count_mock.assert_awaited_once()
        call_kwargs = count_mock.call_args.kwargs
        self.assertEqual(call_kwargs.get("model"), _MODEL)
        self.assertEqual(call_kwargs.get("messages"), _MESSAGES)


# ---------------------------------------------------------------------------
# 3. request_token_count: failure -> TokenCountUnavailable
# ---------------------------------------------------------------------------

class TestRequestTokenCountFailure(unittest.TestCase):
    """SDK exceptions are converted to TokenCountUnavailable."""

    def test_sdk_exception_raises_token_count_unavailable(self):
        """Any SDK exception surface is converted to TokenCountUnavailable."""
        import anthropic as _anthropic

        mock_client = MagicMock()
        mock_client.messages.count_tokens = AsyncMock(
            side_effect=_anthropic.APIStatusError(
                "rate limited",
                response=MagicMock(status_code=429),
                body={},
            )
        )

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            with self.assertRaises(TokenCountUnavailable):
                _run(request_token_count(
                    api_key=_API_KEY,
                    model=_MODEL,
                    messages=_MESSAGES,
                ))

    def test_connection_error_raises_token_count_unavailable(self):
        """Connection-level errors are also converted to TokenCountUnavailable."""
        mock_client = MagicMock()
        mock_client.messages.count_tokens = AsyncMock(
            side_effect=Exception("connection refused"),
        )

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            with self.assertRaises(TokenCountUnavailable):
                _run(request_token_count(
                    api_key=_API_KEY,
                    model=_MODEL,
                    messages=_MESSAGES,
                ))

    def test_token_count_unavailable_is_raised_not_returned(self):
        """Failures raise, they do not return a sentinel value."""
        mock_client = MagicMock()
        mock_client.messages.count_tokens = AsyncMock(
            side_effect=Exception("test failure"),
        )

        with patch(
            "server.engine_rebuild.api_client.anthropic.AsyncAnthropic",
            return_value=mock_client,
        ):
            raised = False
            try:
                _run(request_token_count(
                    api_key=_API_KEY,
                    model=_MODEL,
                    messages=_MESSAGES,
                ))
            except TokenCountUnavailable:
                raised = True

        self.assertTrue(raised, "TokenCountUnavailable must be raised on SDK failure")


# ---------------------------------------------------------------------------
# 4. request_token_count is async
# ---------------------------------------------------------------------------

class TestRequestTokenCountIsAsync(unittest.TestCase):
    """The wrapper is an async function (importable as a coroutine)."""

    def test_is_coroutine_function(self):
        """request_token_count must be declared with async def."""
        import inspect
        self.assertTrue(
            inspect.iscoroutinefunction(request_token_count),
            "request_token_count must be an async def",
        )


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
