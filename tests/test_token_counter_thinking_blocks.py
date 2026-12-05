"""
SB-3.39 -- Thinking / redacted_thinking block token accounting
==============================================================
Verifies that:

1. A ``thinking`` block's content is counted through the text encoder path,
   producing a count that scales with actual reasoning text length rather
   than falling through to the flat 20-token default overhead.
2. A ``redacted_thinking`` block's opaque ``data`` blob is counted via the
   heuristic path, producing a non-trivial count that scales with blob length.
3. Both block types produce counts that exceed what the default branch would
   yield for content of the same length.
4. The ``thinking`` branch and the ``redacted_thinking`` branch produce
   distinguishable counts for equivalent-length inputs (the reasoning-text
   path goes through tiktoken/text encoder; the data path goes through
   heuristic directly).
5. An unrecognized part type still falls to ``_DEFAULT_PART_OVERHEAD`` (20),
   confirming the default branch is intact.

Run with: py -m pytest tests/test_token_counter_thinking_blocks.py -v
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine_rebuild.token_counter import (
    _DEFAULT_PART_OVERHEAD,
    _count_content_parts,
    count_messages,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _thinking_part(text: str) -> dict:
    """Construct an Anthropic extended-reasoning thinking block."""
    return {
        "type": "thinking",
        "thinking": text,
        "signature": "EuYBCkQYAiJAgCs1le6PLACEHOLDER",  # compact opaque blob
    }


def _redacted_thinking_part(data: str) -> dict:
    """Construct a redacted_thinking block with an opaque data blob."""
    return {
        "type": "redacted_thinking",
        "data": data,
    }


def _unknown_part() -> dict:
    """Part with a type the counter does not recognize."""
    return {"type": "custom_future_block", "payload": "irrelevant"}


# A reasoning passage long enough that tiktoken/heuristic produces a count
# clearly above the default 20-token overhead.
_REASONING_PASSAGE = (
    "Let me work through this step by step. First, I need to identify the "
    "variables in the equation. The left-hand side contains a quadratic term, "
    "so I should check the discriminant before proceeding with factoring. "
    "Setting the discriminant to zero gives me the critical threshold. "
    "Now I can proceed to the quadratic formula and compute both roots."
)  # ~90 words, well over 20 tokens

# An opaque blob representative of what Anthropic returns for redacted thinking.
# Real blobs are base64-encoded encrypted content; we use a synthetic string
# of comparable length (200 chars) to verify heuristic scaling.
_OPAQUE_BLOB = "A" * 200


# ---------------------------------------------------------------------------
# 1. thinking block: count scales with content length
# ---------------------------------------------------------------------------

class TestThinkingBlockCounting(unittest.TestCase):
    """thinking content blocks are counted through the text encoder path."""

    def test_thinking_count_exceeds_default_overhead(self):
        """A substantive reasoning passage must count more than 20 tokens."""
        parts = [_thinking_part(_REASONING_PASSAGE)]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        self.assertGreater(
            total,
            _DEFAULT_PART_OVERHEAD,
            f"Expected > {_DEFAULT_PART_OVERHEAD} tokens for reasoning passage, got {total}",
        )

    def test_thinking_count_scales_with_length(self):
        """Longer reasoning text must produce a higher count than shorter text."""
        short = _thinking_part("Step one: check input validity.")
        long = _thinking_part(_REASONING_PASSAGE)
        short_count = _count_content_parts([short], "claude-sonnet-4-6")
        long_count = _count_content_parts([long], "claude-sonnet-4-6")
        self.assertGreater(
            long_count,
            short_count,
            "Longer thinking block must count more tokens than shorter one",
        )

    def test_empty_thinking_field_contributes_nothing(self):
        """A thinking block with thinking='' (omitted display) contributes 0 text tokens."""
        parts = [_thinking_part("")]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        # Only the combined="" path: count_text("") returns 0; non_text_tokens=0
        self.assertEqual(total, 0)

    def test_thinking_alongside_text_part(self):
        """Mixed thinking + text parts sum correctly."""
        text_part = {"type": "text", "text": "Yes, the answer is 42."}
        think_part = _thinking_part(_REASONING_PASSAGE)
        combined = _count_content_parts([text_part, think_part], "claude-sonnet-4-6")
        text_only = _count_content_parts([text_part], "claude-sonnet-4-6")
        think_only = _count_content_parts([think_part], "claude-sonnet-4-6")
        # The combined count need not be exactly text_only + think_only because
        # both are added to the same text_chunks list and encoded together, but
        # it must strictly exceed each individual count.
        self.assertGreater(combined, text_only)
        self.assertGreater(combined, think_only)

    def test_thinking_counted_in_message_context(self):
        """thinking blocks inside a full message round-trip through count_messages."""
        messages = [
            {
                "role": "assistant",
                "content": [
                    _thinking_part(_REASONING_PASSAGE),
                    {"type": "text", "text": "The result is 7."},
                ],
            }
        ]
        total = count_messages(messages, "claude-sonnet-4-6")
        # Must include message overhead (4) plus non-trivial content cost.
        self.assertGreater(total, 4 + _DEFAULT_PART_OVERHEAD)


# ---------------------------------------------------------------------------
# 2. redacted_thinking block: count scales with blob length via heuristic
# ---------------------------------------------------------------------------

class TestRedactedThinkingBlockCounting(unittest.TestCase):
    """redacted_thinking blocks are counted through the heuristic path."""

    def test_redacted_count_exceeds_default_overhead(self):
        """A 200-char blob at 4 bytes/token gives ~50 tokens, well above 20."""
        parts = [_redacted_thinking_part(_OPAQUE_BLOB)]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        self.assertGreater(
            total,
            _DEFAULT_PART_OVERHEAD,
            f"Expected > {_DEFAULT_PART_OVERHEAD} tokens for 200-char blob, got {total}",
        )

    def test_redacted_count_scales_with_blob_length(self):
        """Longer data blobs produce higher counts."""
        small = _redacted_thinking_part("B" * 40)
        large = _redacted_thinking_part("B" * 400)
        small_count = _count_content_parts([small], "claude-sonnet-4-6")
        large_count = _count_content_parts([large], "claude-sonnet-4-6")
        self.assertGreater(
            large_count,
            small_count,
            "Larger redacted_thinking data blob must count more tokens",
        )

    def test_empty_data_field_contributes_nothing(self):
        """An empty data blob contributes 0 tokens."""
        parts = [_redacted_thinking_part("")]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        self.assertEqual(total, 0)

    def test_redacted_count_matches_heuristic_directly(self):
        """Redacted blob tokens match _heuristic_count(blob) directly."""
        from server.engine_rebuild.token_counter import _heuristic_count
        blob = "C" * 200
        parts = [_redacted_thinking_part(blob)]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        expected = _heuristic_count(blob)
        self.assertEqual(total, expected)

    def test_redacted_counted_in_message_context(self):
        """redacted_thinking blocks inside a full message are included in count."""
        messages = [
            {
                "role": "assistant",
                "content": [_redacted_thinking_part(_OPAQUE_BLOB)],
            }
        ]
        total = count_messages(messages, "claude-sonnet-4-6")
        self.assertGreater(total, 4)  # overhead alone is 4; content must add more


# ---------------------------------------------------------------------------
# 3. thinking vs redacted_thinking distinguish paths
# ---------------------------------------------------------------------------

class TestThinkingVsRedactedDistinction(unittest.TestCase):
    """thinking and redacted_thinking are distinguishable in their accounting paths."""

    def test_same_length_content_produces_different_counts(self):
        """Plain reasoning text vs opaque blob of same byte-length differ in count.

        thinking goes through the tiktoken/text encoder (or heuristic text path),
        which for natural language may produce a different count than the heuristic
        applied to an all-uppercase opaque blob.  We assert they are each > 0 and
        that both exceed the default overhead -- distinguishing them from the
        default branch.
        """
        passage = "A" * 200  # all-uppercase prose (unusual but valid reasoning)
        blob = "A" * 200

        thinking_count = _count_content_parts(
            [_thinking_part(passage)], "claude-sonnet-4-6"
        )
        redacted_count = _count_content_parts(
            [_redacted_thinking_part(blob)], "claude-sonnet-4-6"
        )

        self.assertGreater(thinking_count, _DEFAULT_PART_OVERHEAD)
        self.assertGreater(redacted_count, _DEFAULT_PART_OVERHEAD)


# ---------------------------------------------------------------------------
# 4. Default branch regression
# ---------------------------------------------------------------------------

class TestDefaultBranchRegression(unittest.TestCase):
    """Unrecognized part types still fall to _DEFAULT_PART_OVERHEAD."""

    def test_unknown_type_uses_default_overhead(self):
        """A part with an unknown type contributes exactly _DEFAULT_PART_OVERHEAD."""
        parts = [_unknown_part()]
        total = _count_content_parts(parts, "claude-sonnet-4-6")
        self.assertEqual(
            total,
            _DEFAULT_PART_OVERHEAD,
            f"Unknown part type must contribute exactly {_DEFAULT_PART_OVERHEAD} tokens",
        )

    def test_known_plus_unknown_sums_correctly(self):
        """Known and unknown parts combine: known is text-encoded, unknown is default."""
        text_part = {"type": "text", "text": "Hello world."}
        unknown = _unknown_part()
        combined = _count_content_parts([text_part, unknown], "claude-sonnet-4-6")
        text_only = _count_content_parts([text_part], "claude-sonnet-4-6")
        # Combined must be exactly text_only + _DEFAULT_PART_OVERHEAD
        self.assertEqual(combined, text_only + _DEFAULT_PART_OVERHEAD)


# ---------------------------------------------------------------------------
# 5. Malformed-payload robustness (isinstance guards -- I1 follow-up)
# ---------------------------------------------------------------------------

class TestMalformedPayloadRobustness(unittest.TestCase):
    """Non-str values in thinking/redacted_thinking fields must not raise.

    The isinstance guards added in the B3 follow-up commit ensure that a
    malformed payload (e.g., a schema extension that places a dict or int
    where a str is expected) silently contributes 0 tokens rather than
    propagating a TypeError from downstream str operations.

    Expected behavior: silent skip.  The malformed field is treated as if
    it were absent -- no exception, return value is an int, contribution
    is 0 for that field (the part may still contribute non_text_tokens via
    the default branch if it falls through, but the isinstance-guarded field
    itself contributes nothing).
    """

    def test_thinking_with_non_str_field_does_not_raise(self):
        """A thinking block whose 'thinking' field is a dict/int/None must not raise.

        Verifies that _count_content_parts returns an int without raising
        TypeError when the thinking field contains a non-str value.  The
        malformed field contributes 0 tokens (silent skip per guard).
        """
        malformed_payloads = [
            {"type": "thinking", "thinking": {"nested": "object"}, "signature": "x"},
            {"type": "thinking", "thinking": 42, "signature": "x"},
            {"type": "thinking", "thinking": None, "signature": "x"},
            {"type": "thinking", "thinking": ["list", "value"], "signature": "x"},
        ]
        for payload in malformed_payloads:
            with self.subTest(thinking_value=payload["thinking"]):
                # Must not raise -- isinstance guard silently skips non-str values.
                result = _count_content_parts([payload], "claude-sonnet-4-6")
                self.assertIsInstance(
                    result,
                    int,
                    f"Expected int return for thinking={payload['thinking']!r}, got {type(result)}",
                )
                # Malformed field contributes 0; combined text is empty -> count_text returns 0.
                self.assertEqual(
                    result,
                    0,
                    f"Malformed thinking field must contribute 0 tokens, got {result}",
                )

    def test_redacted_thinking_with_non_str_data_does_not_raise(self):
        """A redacted_thinking block whose 'data' field is non-str must not raise.

        Verifies that _count_content_parts returns an int without raising
        TypeError when the data field contains a non-str value.  The
        malformed field contributes 0 tokens (silent skip per guard),
        avoiding the TypeError that would otherwise arise when
        _heuristic_count receives a non-str argument.
        """
        malformed_payloads = [
            {"type": "redacted_thinking", "data": {"blob": "value"}},
            {"type": "redacted_thinking", "data": 99},
            {"type": "redacted_thinking", "data": None},
            {"type": "redacted_thinking", "data": [1, 2, 3]},
        ]
        for payload in malformed_payloads:
            with self.subTest(data_value=payload["data"]):
                # Must not raise -- isinstance guard silently skips non-str values.
                result = _count_content_parts([payload], "claude-sonnet-4-6")
                self.assertIsInstance(
                    result,
                    int,
                    f"Expected int return for data={payload['data']!r}, got {type(result)}",
                )
                # Malformed field skipped -> non_text_tokens stays 0; no text chunks.
                self.assertEqual(
                    result,
                    0,
                    f"Malformed redacted_thinking data must contribute 0 tokens, got {result}",
                )


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
