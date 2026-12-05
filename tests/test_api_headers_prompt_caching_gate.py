"""
SB-3.27 / SB-3.34 Regression Guard: prompt-caching field + GA verification
============================================================================
Prompt caching graduated to GA (Anthropic API, 2026-04).  The "prompt-caching-
2024-07-31" beta header has been removed from the registry.  These tests:

  1. Confirm the header no longer appears in assemble_beta_headers output.
  2. Verify has_cache_breakpoints still detects cache_control markers correctly
     (the utility is retained for telemetry / future use).
  3. Confirm cache_breakpoints_present is accepted on HeaderContext without error
     (field is preserved for forward compatibility).
  4. Regression guard: other headers (fast-mode) continue to fire independently.

Run with:  py -m pytest tests/test_api_headers_prompt_caching_gate.py -v
"""
import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.engine_rebuild.api_headers import (
    HeaderContext,
    FAST_MODE_HEADER,
    assemble_beta_headers,
    has_cache_breakpoints,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _anthropic_ctx(**overrides) -> HeaderContext:
    """Return a minimal Anthropic HeaderContext, optionally overriding fields."""
    defaults = dict(
        model="claude-opus-4-7",
        provider="anthropic",
    )
    defaults.update(overrides)
    return HeaderContext(**defaults)


# ---------------------------------------------------------------------------
# Test 1: prompt-caching header NOT emitted -- prompt caching is GA
# ---------------------------------------------------------------------------

class TestPromptCachingHeaderRemovedFromRegistry(unittest.TestCase):
    """The "prompt-caching-2024-07-31" header must never appear in output.

    Prompt caching graduated to GA; sending an unsolicited beta header for a
    GA feature is a correctness defect.  SB-3.34 removed the constant and its
    registry entry.
    """

    LEGACY_HEADER = "prompt-caching-2024-07-31"

    def test_legacy_header_absent_when_no_cache_markers(self):
        ctx = _anthropic_ctx()
        headers = assemble_beta_headers(ctx)
        self.assertNotIn(
            self.LEGACY_HEADER, headers,
            "Prompt-caching beta header must NOT appear -- feature is GA.",
        )

    def test_legacy_header_absent_even_with_cache_markers(self):
        """cache_breakpoints_present=True must NOT re-introduce the removed header."""
        ctx = _anthropic_ctx(cache_breakpoints_present=True)
        headers = assemble_beta_headers(ctx)
        self.assertNotIn(
            self.LEGACY_HEADER, headers,
            "Prompt-caching beta header must be absent even when cache markers are "
            "present -- the predicate and registry entry were removed in SB-3.34.",
        )


# ---------------------------------------------------------------------------
# Test 2: cache_breakpoints_present field accepted without error
# ---------------------------------------------------------------------------

class TestCacheBreakpointFieldPreserved(unittest.TestCase):
    """HeaderContext still accepts cache_breakpoints_present (forward compat)."""

    def test_field_accepted_true(self):
        ctx = _anthropic_ctx(cache_breakpoints_present=True)
        self.assertTrue(ctx.cache_breakpoints_present)

    def test_field_accepted_false(self):
        ctx = _anthropic_ctx(cache_breakpoints_present=False)
        self.assertFalse(ctx.cache_breakpoints_present)


# ---------------------------------------------------------------------------
# Test 3: has_cache_breakpoints utility still functions correctly
# ---------------------------------------------------------------------------

class TestHasCacheBreakpoints(unittest.TestCase):
    """Unit tests for the has_cache_breakpoints payload scanner."""

    def test_empty_params_returns_false(self):
        self.assertFalse(has_cache_breakpoints({}))

    def test_system_block_with_cache_control_returns_true(self):
        params = {
            "system": [
                {"type": "text", "text": "You are helpful.", "cache_control": {"type": "ephemeral"}},
            ],
        }
        self.assertTrue(has_cache_breakpoints(params))

    def test_system_block_without_cache_control_returns_false(self):
        params = {
            "system": [
                {"type": "text", "text": "No cache here."},
            ],
        }
        self.assertFalse(has_cache_breakpoints(params))

    def test_tool_definition_with_cache_control_returns_true(self):
        params = {
            "tools": [
                {
                    "name": "read_file",
                    "description": "Read a file.",
                    "cache_control": {"type": "ephemeral"},
                },
            ],
        }
        self.assertTrue(has_cache_breakpoints(params))

    def test_message_content_part_with_cache_control_returns_true(self):
        params = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Hello", "cache_control": {"type": "ephemeral"}},
                    ],
                },
            ],
        }
        self.assertTrue(has_cache_breakpoints(params))

    def test_message_with_string_content_returns_false(self):
        """String-typed content (non-list) must not crash and must return False."""
        params = {
            "messages": [
                {"role": "user", "content": "plain string content"},
            ],
        }
        self.assertFalse(has_cache_breakpoints(params))

    def test_all_locations_absent_returns_false(self):
        params = {
            "system": [{"type": "text", "text": "No marker."}],
            "tools": [{"name": "bash", "description": "Run shell commands."}],
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "Hi"}]},
            ],
        }
        self.assertFalse(has_cache_breakpoints(params))


# ---------------------------------------------------------------------------
# Test 4: regression -- other predicates unaffected
# ---------------------------------------------------------------------------

class TestOtherPredicatesUnaffected(unittest.TestCase):
    """Unrelated header predicates must continue working after SB-3.34 removal."""

    def test_fast_mode_header_still_emitted(self):
        ctx = _anthropic_ctx(is_fast_mode=True)
        headers = assemble_beta_headers(ctx)
        self.assertIn(
            FAST_MODE_HEADER, headers,
            "fast-mode header must appear when is_fast_mode=True.",
        )

    def test_fast_mode_not_present_without_flag(self):
        ctx = _anthropic_ctx(is_fast_mode=False)
        headers = assemble_beta_headers(ctx)
        self.assertNotIn(FAST_MODE_HEADER, headers)

    def test_non_anthropic_provider_always_empty(self):
        ctx = HeaderContext(
            model="gemini-2.5-pro",
            provider="google",
            cache_breakpoints_present=True,
        )
        headers = assemble_beta_headers(ctx)
        self.assertEqual(headers, [], "Non-Anthropic providers must always return [].")


if __name__ == "__main__":
    unittest.main()
