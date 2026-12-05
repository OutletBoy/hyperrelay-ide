"""
B4 Effort Catalog Bundle Tests
================================
Verification suite for the five sub-SBs landed in the B4 bundle:

  SB-3.42 (D-9)  -- EffortLevel.MINIMAL enum member added
  SB-3.43 (E-2)  -- gpt-5 prefix routes MINIMAL to reasoning_effort="minimal"
  SB-3.44 (E-8)  -- claude-opus-4-7 ModelProfile exists in catalog
  SB-3.45 (D-8/D-12) -- effort_to_thinking_budget removed (dead code)
  SB-3.46 (E-7)  -- gpt-5 family field consistency normalised

Per Section 13.1: only this file is run for B4 bundle changes.
"""

from __future__ import annotations

import pytest

from server.engine_rebuild.effort_system import EffortLevel, resolve_effort_for_provider
from server.engine_rebuild.model_router import ModelConfig, Provider, get_model_config
from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
# B3.5-iii (ADR-029 tripwire evolution): catalog.MODEL_PROFILES was DELETED. The
# capability layer is now the single source of truth, so the SB-3.44 / SB-3.46
# assertions below read the layer (get_model_config / resolve) and the manifest
# instead of the old dict. Every value is byte-identical to the pre-deletion
# MODEL_PROFILES datum (ADR-054 class-2, real profiled ids -- verified at the
# self-contain probe); membership ("in MODEL_PROFILES") becomes "resolves to its
# OWN exact manifest entry" (not a prefix inheritance).

_MANIFEST = load_manifest()


def _is_exact_manifest_entry(model_id: str) -> bool:
    """Layer equivalent of the old ``model_id in MODEL_PROFILES`` membership.

    Stale-test fix, 2026-09-23: C3-D1 (bc251e62, 2026-07-28) normalised
    match_manifest to compare both sides ('.' -> '-') and deleted the
    manifest's duplicate dotted/hyphenated row pairs, so ``matched_key`` is
    now always the row's ONE stored (often hyphenated) spelling regardless
    of which spelling the caller queried with -- a literal
    ``matched_key == model_id`` no longer means "resolved its own row" for
    the dotted alias of a deduped pair. ``ManifestEntryMatch.exact`` is the
    field the same commit added specifically to carry this: True exactly
    when the id (either spelling) resolved a row directly, False when it
    fell through to prefix matching."""
    return match_manifest(_MANIFEST, model_id).exact


def _rec(model_id: str) -> dict:
    return {"model": model_id}

def _openai_thinking_config(model_id: str) -> ModelConfig:
    """Build a minimal ModelConfig for an OpenAI thinking-capable model."""
    return ModelConfig(
        model_id=model_id,
        provider=Provider.OPENAI,
        max_output_tokens=32_768,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=True,
        context_window=128_000,
    )


def _openai_non_thinking_config(model_id: str) -> ModelConfig:
    """Build a minimal ModelConfig for an OpenAI model without thinking."""
    return ModelConfig(
        model_id=model_id,
        provider=Provider.OPENAI,
        max_output_tokens=16_384,
        supports_thinking=False,
        supports_vision=True,
        supports_effort=False,
        context_window=128_000,
    )


def _anthropic_thinking_config(model_id: str) -> ModelConfig:
    """Build a minimal ModelConfig for an Anthropic thinking-capable model."""
    return ModelConfig(
        model_id=model_id,
        provider=Provider.ANTHROPIC,
        max_output_tokens=16_384,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=True,
        context_window=200_000,
    )


def _google_thinking_config(model_id: str) -> ModelConfig:
    """Build a minimal ModelConfig for a Google thinking-capable model."""
    return ModelConfig(
        model_id=model_id,
        provider=Provider.GOOGLE,
        max_output_tokens=16_384,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=False,
        context_window=1_000_000,
    )


# ---------------------------------------------------------------------------
# SB-3.42 (D-9): EffortLevel.MINIMAL exists with expected value
# ---------------------------------------------------------------------------

class TestEffortMinimalPresent:
    """SB-3.42 -- five-tier EffortLevel enum with MINIMAL at the base."""

    def test_minimal_enum_member_exists(self) -> None:
        assert hasattr(EffortLevel, "MINIMAL"), (
            "EffortLevel.MINIMAL is missing -- SB-3.42 not applied"
        )

    def test_minimal_value_is_minimal_string(self) -> None:
        assert EffortLevel.MINIMAL.value == "minimal", (
            f"Expected 'minimal', got {EffortLevel.MINIMAL.value!r}"
        )

    def test_all_six_tiers_present(self) -> None:
        # settingslift S5 added XHIGH ("Extra high"), the level Anthropic
        # lists for Opus 5.5 between high and max (spec F11).
        names = {m.name for m in EffortLevel}
        assert names == {"MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH", "MAX"}, (
            f"Unexpected enum members: {names}"
        )


# ---------------------------------------------------------------------------
# SB-3.43 (E-2): gpt-5 prefix at MINIMAL routes to reasoning_effort="minimal"
# ---------------------------------------------------------------------------

class TestResolveOpenAIGpt5Minimal:
    """SB-3.43 -- _resolve_openai returns minimal for gpt-5 family at MINIMAL tier."""

    @pytest.mark.parametrize("model_id,sent", [
        ("gpt-5", {"reasoning_effort": "minimal"}), ("gpt-5.1", {}), ("gpt-5.2", {})])
    def test_gpt5_minimal_follows_the_rows_effort_tiers(self, model_id: str, sent: dict) -> None:
        """reasonday-c (A4): minimal goes where the RESOLVED profile lists it --
        gpt-5's row does; gpt-5.1 and gpt-5.2 list none instead -- never by the
        gpt-5 prefix."""
        import dataclasses
        config = dataclasses.replace(_openai_thinking_config(model_id),
                                     effort_tiers=get_model_config(model_id).effort_tiers)
        result = resolve_effort_for_provider(EffortLevel.MINIMAL, config)
        assert result == sent, f"model={model_id}: expected {sent}, got {result}"

    @pytest.mark.parametrize("model_id", ["o1", "o3-mini", "o4-mini", "gpt-4o"])
    def test_non_gpt5_minimal_returns_empty(self, model_id: str) -> None:
        config = _openai_thinking_config(model_id)
        result = resolve_effort_for_provider(EffortLevel.MINIMAL, config)
        assert result == {}, (
            f"model={model_id}: expected empty dict at MINIMAL, got {result}"
        )

    def test_gpt5_low_still_routes_to_low(self) -> None:
        config = _openai_thinking_config("gpt-5")
        result = resolve_effort_for_provider(EffortLevel.LOW, config)
        assert result == {"reasoning_effort": "low"}

    def test_gpt5_high_still_routes_to_high(self) -> None:
        config = _openai_thinking_config("gpt-5")
        result = resolve_effort_for_provider(EffortLevel.HIGH, config)
        assert result == {"reasoning_effort": "high"}

    def test_no_thinking_model_returns_empty_regardless(self) -> None:
        config = _openai_non_thinking_config("gpt-4o")
        result = resolve_effort_for_provider(EffortLevel.MINIMAL, config)
        assert result == {}


# ---------------------------------------------------------------------------
# SB-3.44 (E-8): claude-opus-4-7 ModelProfile in catalog
# ---------------------------------------------------------------------------

class TestClaudeOpus47ProfileInCatalog:
    """SB-3.44 -- claude-opus-4-7 (and dotted alias) resolve adaptive=True through
    the capability layer (B3.5-iii: was MODEL_PROFILES membership, now layer)."""

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_profile_exists(self, model_id: str) -> None:
        assert _is_exact_manifest_entry(model_id), (
            f"{model_id!r} is not an exact manifest entry -- SB-3.44 not applied"
        )

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_supports_thinking_true(self, model_id: str) -> None:
        assert get_model_config(model_id).supports_thinking is True

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_supports_adaptive_true(self, model_id: str) -> None:
        assert resolve(model_id, _rec(model_id)).thinking_adaptive is True, (
            f"{model_id}: expects adaptive thinking; thinking_adaptive should be True"
        )

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_supports_vision_true(self, model_id: str) -> None:
        assert get_model_config(model_id).supports_vision is True

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_supports_budget_control_false(self, model_id: str) -> None:
        """Stale-test fix, 2026-09-23: 79509feb (2026-07-28, LA-approved) flipped
        this row's thinking_budget_control to False -- the provider docs name
        Opus 4.7 and later in the reject list for thinking.type=enabled
        ("...do not support it and reject requests that use it, returning a
        400 error"). Was True (a faithful-but-wrong copy of the claude-opus-4
        parent row) prior to that fix; test_b4_ii_writer_routes.py's
        test_r6_opus_4_8_all_other_axes_are_faithful_parent_copies documents
        the same divergence for the 4-8 sibling row."""
        assert resolve(model_id, _rec(model_id)).thinking_budget_control is False

    @pytest.mark.parametrize("model_id", ["claude-opus-4-7", "claude-opus-4.7"])
    def test_context_window_200k(self, model_id: str) -> None:
        assert get_model_config(model_id).context_window == 200_000


# ---------------------------------------------------------------------------
# SB-3.45 (D-8/D-12): effort_to_thinking_budget has been removed
# ---------------------------------------------------------------------------

class TestEffortToThinkingBudgetIsRemoved:
    """SB-3.45 -- dead function removed; importing it must fail."""

    def test_function_not_importable(self) -> None:
        import importlib
        module = importlib.import_module("server.engine_rebuild.effort_system")
        assert not hasattr(module, "effort_to_thinking_budget"), (
            "effort_to_thinking_budget still present -- SB-3.45 not applied"
        )

    def test_budget_map_not_importable(self) -> None:
        import importlib
        module = importlib.import_module("server.engine_rebuild.effort_system")
        assert not hasattr(module, "_EFFORT_BUDGET_MAP"), (
            "_EFFORT_BUDGET_MAP still present -- SB-3.45 not applied"
        )


# ---------------------------------------------------------------------------
# SB-3.46 (E-7): gpt-5 family field consistency
# ---------------------------------------------------------------------------

class TestGpt5FamilyFieldConsistency:
    """SB-3.46 -- gpt-5, gpt-5.1, gpt-5.2 all have the same capability profile."""

    GPT5_MODELS = ["gpt-5", "gpt-5.1", "gpt-5.2"]

    def test_all_present_in_catalog(self) -> None:
        for model_id in self.GPT5_MODELS:
            assert _is_exact_manifest_entry(model_id), (
                f"{model_id!r} is not an exact manifest entry"
            )

    def test_all_support_thinking(self) -> None:
        for model_id in self.GPT5_MODELS:
            assert get_model_config(model_id).supports_thinking is True, (
                f"{model_id}: supports_thinking should be True (confirmed reasoning model)"
            )

    def test_all_support_budget_control(self) -> None:
        for model_id in self.GPT5_MODELS:
            assert resolve(model_id, _rec(model_id)).thinking_budget_control is True, (
                f"{model_id}: thinking_budget_control should be True"
            )

    def test_all_support_vision(self) -> None:
        for model_id in self.GPT5_MODELS:
            assert get_model_config(model_id).supports_vision is True

    def test_all_have_same_context_window(self) -> None:
        windows = {get_model_config(m).context_window for m in self.GPT5_MODELS}
        assert len(windows) == 1, (
            f"gpt-5 family context windows diverge: {windows}"
        )

    def test_none_support_adaptive(self) -> None:
        """GPT-5 family uses discrete reasoning_effort, not adaptive (Anthropic-specific)."""
        for model_id in self.GPT5_MODELS:
            assert resolve(model_id, _rec(model_id)).thinking_adaptive is False, (
                f"{model_id}: thinking_adaptive should be False (no adaptive thinking API)"
            )


# ---------------------------------------------------------------------------
# I2 coverage: MINIMAL tier returns {} for Anthropic + Gemini
# ---------------------------------------------------------------------------

class TestResolveMinimalNonGpt5:
    """MINIMAL tier routes to {} for all providers that lack a discrete minimal
    reasoning parameter -- specifically Anthropic and Google Gemini.

    This closes the per-provider MINIMAL table coverage introduced by SB-3.42/3.43.
    """

    def test_anthropic_minimal_returns_empty(self) -> None:
        """Anthropic has no discrete minimal-reasoning API parameter; MINIMAL -> {}."""
        config = _anthropic_thinking_config("claude-opus-4-6")
        result = resolve_effort_for_provider(EffortLevel.MINIMAL, config)
        assert result == {}, (
            f"Anthropic MINIMAL should return empty dict, got {result!r}"
        )

    def test_google_minimal_returns_empty(self) -> None:
        """Google Gemini has no discrete minimal-reasoning API parameter; MINIMAL -> {}."""
        config = _google_thinking_config("gemini-2.5-pro")
        result = resolve_effort_for_provider(EffortLevel.MINIMAL, config)
        assert result == {}, (
            f"Gemini MINIMAL should return empty dict, got {result!r}"
        )
