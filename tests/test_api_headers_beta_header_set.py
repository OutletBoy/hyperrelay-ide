"""
B1 Bundle -- Beta Header Set Verification (SB-3.34 / SB-3.35 / SB-3.36 / SB-3.20)
====================================================================================
Verifies the complete current beta header set after the 2026-04-24 and 2026-04-26
audits:

  SB-3.34: Prompt-caching beta header removed (feature is GA).
  SB-3.35: Extended-output header value updated to "output-300k-2026-03-24".
  SB-3.36: No new headers added; fine-grained tool streaming and
           extended-cache-ttl are GA; computer-use excluded.
  SB-3.20: Effort beta header "effort-2025-11-24" removed (effort is GA on all
           supported models; no beta header required per Anthropic docs 2026-04-26).

Coverage:
  - All three active registry entries emit when their predicate fires.
  - No removed header ("prompt-caching-2024-07-31", "effort-2025-11-24") ever appears.
  - Updated EXTENDED_OUTPUT_HEADER carries the current value string.
  - Anthropic-only gate: non-Anthropic provider always returns [].
  - Negative tests: each header absent when its predicate condition is false.

Run with:  py -m pytest tests/test_api_headers_beta_header_set.py -v
"""
import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.engine_rebuild.api_headers import (
    HeaderContext,
    INTERLEAVED_THINKING_HEADER,
    EXTENDED_OUTPUT_HEADER,
    FAST_MODE_HEADER,
    assemble_beta_headers,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ctx(provider: str = "anthropic", **overrides) -> HeaderContext:
    """Build a HeaderContext with sensible defaults."""
    defaults = dict(model="claude-opus-4-7", provider=provider)
    defaults.update(overrides)
    return HeaderContext(**defaults)


def _legacy_model() -> str:
    """Return a model ID that predates the GA thinking band (needs beta headers)."""
    return "claude-3-7-sonnet-20250219"


# ---------------------------------------------------------------------------
# SB-3.34: prompt-caching header permanently removed
# ---------------------------------------------------------------------------

class TestSB334PromptCachingRemoved(unittest.TestCase):
    """No request should ever produce the old prompt-caching beta header."""

    REMOVED_HEADER = "prompt-caching-2024-07-31"

    def test_absent_in_default_context(self):
        headers = assemble_beta_headers(_ctx())
        self.assertNotIn(self.REMOVED_HEADER, headers)

    def test_absent_even_with_cache_markers(self):
        headers = assemble_beta_headers(_ctx(cache_breakpoints_present=True))
        self.assertNotIn(self.REMOVED_HEADER, headers)

    def test_absent_with_all_flags_true(self):
        headers = assemble_beta_headers(_ctx(
            model=_legacy_model(),
            has_thinking=True,
            has_budget_control=True,
            is_fast_mode=True,
            has_extended_output=True,
            cache_breakpoints_present=True,
        ))
        self.assertNotIn(self.REMOVED_HEADER, headers)


# ---------------------------------------------------------------------------
# SB-3.35: EXTENDED_OUTPUT_HEADER value is the current string
# ---------------------------------------------------------------------------

class TestSB335ExtendedOutputHeaderValue(unittest.TestCase):
    """EXTENDED_OUTPUT_HEADER must carry the current Anthropic Batch API value."""

    def test_constant_value_is_current(self):
        self.assertEqual(
            EXTENDED_OUTPUT_HEADER,
            "output-300k-2026-03-24",
            "EXTENDED_OUTPUT_HEADER must be 'output-300k-2026-03-24' "
            "(updated from stale 'output-128k-2025-02-19' in SB-3.35).",
        )

    def test_extended_output_header_emits_when_flag_true(self):
        headers = assemble_beta_headers(_ctx(has_extended_output=True))
        self.assertIn(EXTENDED_OUTPUT_HEADER, headers)

    def test_extended_output_header_absent_when_flag_false(self):
        headers = assemble_beta_headers(_ctx(has_extended_output=False))
        self.assertNotIn(EXTENDED_OUTPUT_HEADER, headers)


# ---------------------------------------------------------------------------
# All four active headers emit when their predicate fires
# ---------------------------------------------------------------------------

class TestActiveRegistryHeaders(unittest.TestCase):
    """Every registered (header, predicate) pair must fire on the correct condition."""

    # -- INTERLEAVED_THINKING_HEADER --

    def test_interleaved_thinking_emits_for_legacy_model_with_thinking(self):
        headers = assemble_beta_headers(_ctx(
            model=_legacy_model(), has_thinking=True,
        ))
        self.assertIn(INTERLEAVED_THINKING_HEADER, headers)

    def test_interleaved_thinking_absent_for_ga_model(self):
        """GA models (4.6+) use GA thinking; beta header must be suppressed."""
        headers = assemble_beta_headers(_ctx(
            model="claude-sonnet-4-6", has_thinking=True,
        ))
        self.assertNotIn(INTERLEAVED_THINKING_HEADER, headers)

    def test_interleaved_thinking_absent_when_thinking_disabled(self):
        headers = assemble_beta_headers(_ctx(
            model=_legacy_model(), has_thinking=False,
        ))
        self.assertNotIn(INTERLEAVED_THINKING_HEADER, headers)

    # -- EFFORT_HEADER (SB-3.20 2026-04-26: removed; effort is GA) --

    def test_effort_header_absent_for_any_model_after_sb_3_20(self):
        """effort-2025-11-24 is deprecated GA; must never appear regardless of flags."""
        REMOVED_EFFORT_HEADER = "effort-2025-11-24"
        for model in (_legacy_model(), "claude-opus-4-7", "claude-sonnet-4-6"):
            with self.subTest(model=model):
                headers = assemble_beta_headers(_ctx(
                    model=model, has_budget_control=True,
                ))
                self.assertNotIn(
                    REMOVED_EFFORT_HEADER, headers,
                    f"effort-2025-11-24 must not appear for {model} -- "
                    "effort graduated to GA (SB-3.20, 2026-04-26).",
                )

    # -- FAST_MODE_HEADER --

    def test_fast_mode_emits_when_flag_true(self):
        headers = assemble_beta_headers(_ctx(is_fast_mode=True))
        self.assertIn(FAST_MODE_HEADER, headers)

    def test_fast_mode_absent_when_flag_false(self):
        headers = assemble_beta_headers(_ctx(is_fast_mode=False))
        self.assertNotIn(FAST_MODE_HEADER, headers)


# ---------------------------------------------------------------------------
# Anthropic-only gate
# ---------------------------------------------------------------------------

class TestAnthropicOnlyGate(unittest.TestCase):
    """Non-Anthropic providers must always receive an empty list."""

    def test_google_provider_returns_empty(self):
        ctx = _ctx(
            provider="google",
            model="gemini-2.5-pro",
            has_thinking=True,
            is_fast_mode=True,
            has_extended_output=True,
        )
        self.assertEqual(assemble_beta_headers(ctx), [])

    def test_openai_provider_returns_empty(self):
        ctx = _ctx(provider="openai", model="gpt-5", has_thinking=True)
        self.assertEqual(assemble_beta_headers(ctx), [])

    def test_anthropic_provider_is_not_empty_when_flags_set(self):
        ctx = _ctx(provider="anthropic", model=_legacy_model(), has_thinking=True)
        self.assertNotEqual(assemble_beta_headers(ctx), [])


# ---------------------------------------------------------------------------
# No SB-3.36 additions -- verify known-GA headers absent from registry
# ---------------------------------------------------------------------------

class TestSB336NoSpuriousHeaders(unittest.TestCase):
    """Headers that graduated to GA or are out of scope must not appear."""

    GA_OR_EXCLUDED = [
        "effort-2025-11-24",                       # GA; deprecated (SB-3.20, 2026-04-26)
        "fine-grained-tool-streaming-2025-05-14",  # GA via eager_input_streaming param
        "computer-use-2024-10-22",                 # Screen-control; not an IDE feature
        "files-api-2025-04-14",                    # No Files API integration yet
        "extended-cache-ttl-2025-08-13",           # GA via ttl:"1h" in cache_control body
        "context-management-2025-06-27",           # Managed Agents API, not Rebuild engine
        "managed-agents-2026-04-01",               # Managed Agents, not Rebuild engine
    ]

    def test_spurious_headers_never_emitted(self):
        ctx = _ctx(
            model=_legacy_model(),
            has_thinking=True,
            has_budget_control=True,
            is_fast_mode=True,
            has_extended_output=True,
            cache_breakpoints_present=True,
        )
        headers = assemble_beta_headers(ctx)
        for excluded in self.GA_OR_EXCLUDED:
            with self.subTest(header=excluded):
                self.assertNotIn(
                    excluded, headers,
                    f"'{excluded}' must not appear -- either graduated to GA "
                    "or outside HyperRelay Rebuild engine scope.",
                )


# ---------------------------------------------------------------------------
# Registry size guard
# ---------------------------------------------------------------------------

class TestRegistrySize(unittest.TestCase):
    """Registry entries after SB-3.34 + SB-3.20 removals, the opus55bridge-b
    addition (thinking-display-updates, 2026-09-23) and the opus55bridge-c
    addition (thinking-binding-controls, 2026-09-23)."""

    def test_exactly_five_active_headers(self):
        from server.engine_rebuild.api_headers import _HEADER_REGISTRY
        self.assertEqual(
            len(_HEADER_REGISTRY), 5,
            f"Expected 5 registry entries after SB-3.34 (prompt-caching removed), "
            f"SB-3.20 (effort-2025-11-24 removed -- effort is GA), "
            f"opus55bridge-b (thinking-display-updates added) and "
            f"opus55bridge-c (thinking-binding-controls added); "
            f"found {len(_HEADER_REGISTRY)}: {[h for h, _ in _HEADER_REGISTRY]}",
        )

    def test_registry_header_values(self):
        from server.engine_rebuild.api_headers import _HEADER_REGISTRY
        actual = {h for h, _ in _HEADER_REGISTRY}
        expected = {
            INTERLEAVED_THINKING_HEADER,
            EXTENDED_OUTPUT_HEADER,
            FAST_MODE_HEADER,
            "thinking-display-updates-2026-08-18",
            "thinking-binding-controls-2026-08-01",
        }
        self.assertEqual(actual, expected)

    def test_effort_header_not_in_registry(self):
        """effort-2025-11-24 must not appear anywhere in the registry after SB-3.20."""
        from server.engine_rebuild.api_headers import _HEADER_REGISTRY
        header_strings = {h for h, _ in _HEADER_REGISTRY}
        self.assertNotIn(
            "effort-2025-11-24", header_strings,
            "effort-2025-11-24 was removed from the registry at SB-3.20 (effort is GA).",
        )


if __name__ == "__main__":
    unittest.main()
