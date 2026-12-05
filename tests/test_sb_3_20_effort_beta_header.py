"""
SB-3.20 -- Effort Beta Header Removal Verification
====================================================
D-7 from Cluster S2-MAP-EFFORT-ROUTING V2 audit (seal 96c8c1f).

D-7 finding: EFFORT_HEADER not emitted for GA models using output_config.effort.
D-7 resolution (2026-04-26): The effort-2025-11-24 beta header is deprecated and
GA on all supported models.  Anthropic docs state "no beta header required."
Correct fix: remove from registry entirely rather than add an emission path.
Sources:
  - platform.claude.com/docs/en/build-with-claude/effort (2026-04-26)
  - platform.claude.com/docs/en/api/beta-headers (2026-04-26)

These tests verify the removal is complete and no path re-introduces the header.

Run with:  py -m pytest tests/test_sb_3_20_effort_beta_header.py -v
"""
import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.engine_rebuild.api_headers import (
    HeaderContext,
    assemble_beta_headers,
    _HEADER_REGISTRY,
    _needs_effort,
)

DEPRECATED_EFFORT_HEADER = "effort-2025-11-24"


def _ctx(model: str = "claude-opus-4-7", provider: str = "anthropic", **kwargs) -> HeaderContext:
    return HeaderContext(model=model, provider=provider, **kwargs)


def _legacy_model() -> str:
    return "claude-3-7-sonnet-20250219"


# ---------------------------------------------------------------------------
# test_has_effort_config_field_default_is_false (regression: field exists)
# ---------------------------------------------------------------------------

class TestHasEffortConfigFieldRegression(unittest.TestCase):
    """has_budget_control field is preserved (RESERVED) after SB-3.20."""

    def test_has_budget_control_field_default_is_false(self):
        ctx = _ctx()
        self.assertFalse(ctx.has_budget_control)

    def test_has_budget_control_field_accepts_true(self):
        ctx = _ctx(has_budget_control=True)
        self.assertTrue(ctx.has_budget_control)


# ---------------------------------------------------------------------------
# test_ga_model_with_effort_config_emits_effort_header -- THE FIX (D-7)
# Resolution: header is deprecated; GA model must NOT receive it regardless.
# ---------------------------------------------------------------------------

class TestGaModelEffortHeaderAbsent(unittest.TestCase):
    """GA models with effort config must NOT receive the deprecated effort header."""

    def test_ga_model_with_budget_control_flag_omits_effort_header(self):
        """GA model + has_budget_control=True: effort header must still be absent."""
        headers = assemble_beta_headers(_ctx(
            model="claude-opus-4-6", has_budget_control=True,
        ))
        self.assertNotIn(
            DEPRECATED_EFFORT_HEADER, headers,
            "effort-2025-11-24 must not be emitted for a GA model -- "
            "the header is deprecated (SB-3.20, 2026-04-26).",
        )

    def test_sonnet_46_with_budget_control_flag_omits_effort_header(self):
        headers = assemble_beta_headers(_ctx(
            model="claude-sonnet-4-6", has_budget_control=True,
        ))
        self.assertNotIn(DEPRECATED_EFFORT_HEADER, headers)

    def test_opus_47_with_budget_control_flag_omits_effort_header(self):
        headers = assemble_beta_headers(_ctx(
            model="claude-opus-4-7", has_budget_control=True,
        ))
        self.assertNotIn(DEPRECATED_EFFORT_HEADER, headers)


# ---------------------------------------------------------------------------
# test_legacy_budget_control_emits_effort_header_unchanged
# Resolution: legacy model also must NOT emit it -- header is globally removed.
# ---------------------------------------------------------------------------

class TestLegacyModelEffortHeaderAlsoAbsent(unittest.TestCase):
    """Legacy (pre-4.6) models with budget control must also NOT get the header."""

    def test_legacy_model_with_budget_control_omits_effort_header(self):
        """SB-3.20: even legacy models no longer receive effort-2025-11-24."""
        headers = assemble_beta_headers(_ctx(
            model=_legacy_model(), has_budget_control=True,
        ))
        self.assertNotIn(
            DEPRECATED_EFFORT_HEADER, headers,
            "effort-2025-11-24 is deprecated -- must not be emitted for "
            "any model, including legacy pre-4.6 Claude models.",
        )


# ---------------------------------------------------------------------------
# test_ga_model_without_effort_config_omits_effort_header
# ---------------------------------------------------------------------------

class TestGaModelNoEffortOmitsHeader(unittest.TestCase):
    """GA model with has_budget_control=False also never emits the effort header."""

    def test_ga_model_without_budget_control_flag_omits_effort_header(self):
        headers = assemble_beta_headers(_ctx(
            model="claude-opus-4-6", has_budget_control=False,
        ))
        self.assertNotIn(DEPRECATED_EFFORT_HEADER, headers)


# ---------------------------------------------------------------------------
# test_non_anthropic_provider_returns_empty_list (regression)
# ---------------------------------------------------------------------------

class TestNonAnthropicProviderRegression(unittest.TestCase):
    """Non-Anthropic providers always return empty list -- no effort header either."""

    def test_google_provider_returns_empty(self):
        headers = assemble_beta_headers(_ctx(
            model="gemini-2.5-pro", provider="google", has_budget_control=True,
        ))
        self.assertEqual(headers, [])
        self.assertNotIn(DEPRECATED_EFFORT_HEADER, headers)

    def test_openai_provider_returns_empty(self):
        headers = assemble_beta_headers(_ctx(
            model="o4-mini", provider="openai", has_budget_control=True,
        ))
        self.assertEqual(headers, [])


# ---------------------------------------------------------------------------
# _needs_effort predicate always returns False after retirement
# ---------------------------------------------------------------------------

class TestNeedsEffortPredicateRetired(unittest.TestCase):
    """_needs_effort is retained as a symbol but always returns False (retired)."""

    def test_needs_effort_returns_false_for_legacy_model(self):
        ctx = _ctx(model=_legacy_model(), has_budget_control=True)
        self.assertFalse(_needs_effort(ctx))

    def test_needs_effort_returns_false_for_ga_model(self):
        ctx = _ctx(model="claude-opus-4-7", has_budget_control=True)
        self.assertFalse(_needs_effort(ctx))

    def test_needs_effort_not_registered(self):
        """_needs_effort must not be present in the live registry."""
        registered_predicates = [pred for _, pred in _HEADER_REGISTRY]
        self.assertNotIn(
            _needs_effort, registered_predicates,
            "_needs_effort must be unregistered after SB-3.20 retirement.",
        )


# ---------------------------------------------------------------------------
# Registry state after SB-3.20
# ---------------------------------------------------------------------------

class TestRegistryStateAfterSb320(unittest.TestCase):
    """Registry must have 3 entries; effort-2025-11-24 absent from all."""

    def test_registry_size_is_five(self):
        # 3 after SB-3.20; opus55bridge-b added thinking-display-updates and
        # opus55bridge-c thinking-binding-controls (both 2026-09-23). Red at 4
        # since opus55bridge-b merged; the set itself is pinned in
        # tests/test_api_headers_beta_header_set.py::TestRegistrySize.
        self.assertEqual(
            len(_HEADER_REGISTRY), 5,
            f"Registry must have 5 entries (3 after SB-3.20 removal of effort "
            f"header, +2 opus55bridge betas); "
            f"found {len(_HEADER_REGISTRY)}: {[h for h, _ in _HEADER_REGISTRY]}",
        )

    def test_effort_header_string_absent_from_registry(self):
        header_strings = {h for h, _ in _HEADER_REGISTRY}
        self.assertNotIn(DEPRECATED_EFFORT_HEADER, header_strings)


if __name__ == "__main__":
    unittest.main()
