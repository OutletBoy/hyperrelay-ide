"""
SB-3.40 -- File-type bytes-per-token rate table (SUPERSEDES SB-3.28)
====================================================================
Verifies that:

1. ``bytes_per_token_for_filetype`` returns the correct rate for each
   documented file type (JSON family: 2; all others: 4 default).
2. The JSON family rate produces higher token counts from the heuristic
   than the default rate for the same input length.
3. Case folding works (``"JSON"`` == ``"json"``).
4. Unknown file types return the default rate without raising.
5. ``count_text`` applies the filetype hint via the heuristic fallback path
   (tested under forced-heuristic conditions).
6. The tiktoken exact path is unaffected by the filetype hint.

Heuristic-path assertions use a model string that resolves to ``None``
encoding (forces heuristic: we use ``"gemini-2.5-pro"`` which falls through
to the heuristic in the Rebuild engine's token counter because Gemini is not
in the tiktoken-supported family).

Run with: py -m pytest tests/test_token_counter_filetype_rates.py -v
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
    _DEFAULT_BYTES_PER_TOKEN,
    _BYTES_PER_TOKEN_BY_FILETYPE,
    bytes_per_token_for_filetype,
    count_text,
    _heuristic_count,
)

# Model that forces the heuristic path (Gemini has no tiktoken encoding
# in the Rebuild engine; _resolve_encoding_name returns None for it).
_HEURISTIC_MODEL = "gemini-2.5-pro"

# Claude/OpenAI models that use tiktoken (exact path).
_EXACT_MODEL = "claude-sonnet-4-6"


# ---------------------------------------------------------------------------
# 1. bytes_per_token_for_filetype: direct rate lookups
# ---------------------------------------------------------------------------

class TestBytesPerTokenForFiletype(unittest.TestCase):
    """bytes_per_token_for_filetype returns the correct rate for each type."""

    def test_json_rate_is_2(self):
        self.assertEqual(bytes_per_token_for_filetype("json"), 2)

    def test_jsonl_rate_is_2(self):
        self.assertEqual(bytes_per_token_for_filetype("jsonl"), 2)

    def test_jsonc_rate_is_2(self):
        self.assertEqual(bytes_per_token_for_filetype("jsonc"), 2)

    def test_default_rate_for_text_is_4(self):
        """Plain text file type returns the default 4 bytes/token rate."""
        self.assertEqual(bytes_per_token_for_filetype("txt"), _DEFAULT_BYTES_PER_TOKEN)

    def test_default_rate_for_markdown_is_4(self):
        self.assertEqual(bytes_per_token_for_filetype("md"), _DEFAULT_BYTES_PER_TOKEN)

    def test_default_rate_for_python_is_4(self):
        self.assertEqual(bytes_per_token_for_filetype("py"), _DEFAULT_BYTES_PER_TOKEN)

    def test_default_rate_for_unknown_is_4(self):
        self.assertEqual(
            bytes_per_token_for_filetype("zz_completely_unknown"),
            _DEFAULT_BYTES_PER_TOKEN,
        )

    def test_case_folding_json(self):
        """Uppercase 'JSON' is treated the same as lowercase 'json'."""
        self.assertEqual(bytes_per_token_for_filetype("JSON"), 2)

    def test_case_folding_jsonl(self):
        self.assertEqual(bytes_per_token_for_filetype("JSONL"), 2)

    def test_does_not_raise_for_empty_string(self):
        """Empty file type string returns the default rate without raising."""
        rate = bytes_per_token_for_filetype("")
        self.assertEqual(rate, _DEFAULT_BYTES_PER_TOKEN)

    def test_returns_int(self):
        """Return type is always int."""
        self.assertIsInstance(bytes_per_token_for_filetype("json"), int)
        self.assertIsInstance(bytes_per_token_for_filetype("unknown"), int)


# ---------------------------------------------------------------------------
# 2. Rate table completeness
# ---------------------------------------------------------------------------

class TestRateTableCompleteness(unittest.TestCase):
    """All entries in the internal rate table have rate 2 (the JSON-family rate)."""

    def test_all_json_family_entries_have_rate_2(self):
        for ft, rate in _BYTES_PER_TOKEN_BY_FILETYPE.items():
            self.assertEqual(
                rate,
                2,
                f"File type '{ft}' in rate table has unexpected rate {rate}",
            )

    def test_default_constant_is_4(self):
        self.assertEqual(_DEFAULT_BYTES_PER_TOKEN, 4)


# ---------------------------------------------------------------------------
# 3. Heuristic count differences by filetype
# ---------------------------------------------------------------------------

class TestHeuristicCountsByFiletype(unittest.TestCase):
    """JSON-family rates produce higher token counts than the default for same text."""

    # 100-character payload representing dense JSON content.
    _PAYLOAD = '{"items": [{"id": 1, "value": "alpha"}, {"id": 2, "value": "beta"}]}'[:100].ljust(100)

    def test_json_rate_count_vs_default_rate(self):
        """100 chars at rate=2 gives ~50 tokens; at rate=4 gives ~25 tokens."""
        text = "x" * 100
        json_count = _heuristic_count(text, bytes_per_token=2)
        default_count = _heuristic_count(text, bytes_per_token=4)
        self.assertEqual(json_count, 50)
        self.assertEqual(default_count, 25)
        self.assertGreater(json_count, default_count)

    def test_json_count_is_double_default(self):
        """At rate=2, count is exactly double the rate=4 count for equal-length input."""
        text = "x" * 80
        self.assertEqual(
            _heuristic_count(text, 2),
            _heuristic_count(text, 4) * 2,
        )

    def test_heuristic_minimum_floor_holds(self):
        """Single character at any rate returns at least 1 (floor enforced)."""
        self.assertEqual(_heuristic_count("x", 2), 1)
        self.assertEqual(_heuristic_count("x", 4), 1)


# ---------------------------------------------------------------------------
# 4. count_text: filetype hint via heuristic path
# ---------------------------------------------------------------------------

class TestCountTextFiletypeHint(unittest.TestCase):
    """count_text applies the filetype hint on the heuristic path."""

    def test_json_hint_doubles_heuristic_count(self):
        """On the heuristic path, filetype='json' doubles the token estimate.

        F3 note: all known providers now receive an offline tokenizer via the
        dispatcher, so the heuristic fallback is only exercised when
        _get_encoder_for_model returns None.  We force that condition via
        patch to keep this test focused on the filetype-rate logic rather
        than provider routing.
        """
        text = "y" * 100
        with patch(
            "server.engine_rebuild.token_counter._get_encoder_for_model",
            return_value=None,
        ):
            json_count = count_text(text, _HEURISTIC_MODEL, filetype="json")
            default_count = count_text(text, _HEURISTIC_MODEL, filetype=None)
        # json rate=2 vs default rate=4: expect double
        self.assertEqual(json_count, default_count * 2)

    def test_no_filetype_hint_uses_default_rate(self):
        """Omitting filetype uses the default 4 bytes/token rate."""
        text = "z" * 100
        no_hint = count_text(text, _HEURISTIC_MODEL)
        explicit_default = count_text(text, _HEURISTIC_MODEL, filetype=None)
        self.assertEqual(no_hint, explicit_default)

    def test_unknown_filetype_hint_uses_default(self):
        """An unknown filetype hint falls back to the default rate silently."""
        text = "a" * 100
        unknown = count_text(text, _HEURISTIC_MODEL, filetype="totally_unknown_ext")
        default = count_text(text, _HEURISTIC_MODEL, filetype=None)
        self.assertEqual(unknown, default)

    def test_empty_string_returns_zero_regardless_of_filetype(self):
        """Empty strings always return 0 regardless of filetype hint."""
        self.assertEqual(count_text("", _HEURISTIC_MODEL, filetype="json"), 0)
        self.assertEqual(count_text("   ", _HEURISTIC_MODEL, filetype="json"), 0)

    def test_filetype_hint_does_not_affect_exact_path(self):
        """The filetype hint has no effect when an offline tokenizer is active.

        Post-F3: the dispatcher always provides a tokenizer for all known
        providers (cl100k_base for Anthropic, o200k_base for OpenAI, etc.).
        When the tokenizer's .count() path is active, the filetype hint is
        ignored -- the hint only applies to the character-ratio heuristic.
        We verify this using _EXACT_MODEL (Claude) which is guaranteed to
        have a live tokenizer regardless of tiktoken availability.
        """
        import server.engine_rebuild.token_counter as tc
        text = "The quick brown fox jumps over the lazy dog."
        exact_no_hint = count_text(text, _EXACT_MODEL, filetype=None)
        exact_json_hint = count_text(text, _EXACT_MODEL, filetype="json")
        if tc._TIKTOKEN_AVAILABLE:
            # Tokenizer path active: filetype hint must be ignored.
            self.assertEqual(
                exact_no_hint,
                exact_json_hint,
                "Offline tokenizer path must ignore the filetype hint",
            )
        else:
            # No tiktoken + dispatcher returns None -> heuristic applies hint.
            self.assertGreater(exact_json_hint, exact_no_hint)

    def test_backward_compatible_positional_call(self):
        """Existing callers using count_text(text, model) continue to work."""
        result = count_text("Hello world", "claude-sonnet-4-6")
        self.assertIsInstance(result, int)
        self.assertGreater(result, 0)

    def test_count_text_returns_int_for_default_and_json_paths(self):
        """count_text must return int on both the heuristic default and JSON paths.

        Regression guard for M2 (_heuristic_count int cast).  If bytes_per_token
        were a float (e.g., from a future misconfigured caller), floor division
        would return a float without the explicit int() cast, silently breaking
        the -> int annotation contract.  This test confirms int type on both
        heuristic paths so the annotation is enforced at runtime, not just static
        analysis.
        """
        text = "The quick brown fox." * 5
        result_default = count_text(text, _HEURISTIC_MODEL, filetype=None)
        result_json = count_text(text, _HEURISTIC_MODEL, filetype="json")
        self.assertIsInstance(
            result_default,
            int,
            f"count_text with default filetype must return int, got {type(result_default)}",
        )
        self.assertIsInstance(
            result_json,
            int,
            f"count_text with filetype='json' must return int, got {type(result_json)}",
        )


# ---------------------------------------------------------------------------
# 5. End-to-end: JSON vs prose token estimation under heuristic
# ---------------------------------------------------------------------------

class TestEndToEndFiletypeRates(unittest.TestCase):
    """Integration: JSON content is estimated as more tokens than plain prose."""

    def test_same_byte_length_json_counts_more_than_prose(self):
        """100-byte JSON string estimates more tokens than 100-byte prose string."""
        json_text = '{"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": "hello"}'[:100].ljust(100)
        prose_text = ("The quick brown fox jumped over the lazy dog. " * 3)[:100]

        json_count = count_text(json_text, _HEURISTIC_MODEL, filetype="json")
        prose_count = count_text(prose_text, _HEURISTIC_MODEL, filetype=None)

        self.assertGreater(
            json_count,
            prose_count,
            f"JSON (filetype hint) must count more tokens than prose; got {json_count} vs {prose_count}",
        )


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    unittest.main(verbosity=2)
