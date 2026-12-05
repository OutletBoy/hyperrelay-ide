"""SB-3.19 per-model thinking budget regression suite.

Locks the C-5 hotfix from Cluster S2-MAP-EFFORT-ROUTING V2 audit (seal `96c8c1f`):
the flat `_FALLBACK_BUDGET = 10_000` constant in `thinking_config.py` was replaced
with a per-model derivation `get_default_thinking_budget(model)` returning
`max_output_tokens - 1`. The `-1` sentinel margin keeps the thinking budget strictly
below the model's hard output ceiling, preventing off-by-one validation rejections
on provider APIs.

Coverage:
- Per-model derivation matches the max_output_tokens resolution (historically the
  `_resolve_max_output` table in `model_router.py`, deleted at B3.5-iii -- the
  value now resolves through the capability layer / get_model_config).
- ENABLED mode resolution wires the new function (no more flat 10_000).
- Unknown models retain a conservative 9_999 fallback (preserves prior behavior).
- The removed `_FALLBACK_BUDGET` symbol is no longer importable.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.thinking_config import (
    ThinkingMode,
    ThinkingSpec,
    get_default_thinking_budget,
    resolve_thinking_config,
)


# ---------------------------------------------------------------------------
# Per-model budget derivation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # Anthropic opus/sonnet -> max_output_tokens=16_384 -> 16_383
        ("claude-opus-4-6", 16_383),
        ("claude-opus-4-7", 16_383),
        ("claude-sonnet-4-6", 16_383),
        # Anthropic haiku -> max_output_tokens=8_192 -> 8_191
        ("claude-haiku-4-5", 8_191),
        ("claude-haiku-4", 8_191),
        # OpenAI o-series -> max_output_tokens=32_768 -> 32_767 (model_id must include
        # an identifying suffix; bare "o4" is treated as UNKNOWN by the router because
        # the provider-detection cascade looks for full o-series identifiers)
        ("o3-mini", 32_767),
        ("o4-mini", 32_767),
    ],
)
def test_default_budget_returns_max_output_minus_one(model: str, expected: int) -> None:
    """Each known model receives max_output_tokens - 1 as the default budget."""
    assert get_default_thinking_budget(model) == expected


def test_unknown_model_returns_conservative_fallback() -> None:
    """Models not classifiable by the router fall back to the 9_999 sentinel."""
    assert get_default_thinking_budget("totally-fake-model-xyz-not-in-router") == 9_999


def test_unknown_model_fallback_is_below_prior_flat_default() -> None:
    """The unknown-model fallback (9_999) is strictly below the prior flat 10_000.

    This ensures the -1 sentinel margin holds even on the conservative path: providers
    that previously accepted exactly 10_000 will not see a regression for unrecognized
    model IDs because we deliberately stay one token below the prior value.
    """
    assert get_default_thinking_budget("genuinely-unknown") == 9_999
    assert 9_999 < 10_000


# ---------------------------------------------------------------------------
# Integration with resolve_thinking_config
# ---------------------------------------------------------------------------

def test_enabled_without_explicit_budget_uses_per_model_default() -> None:
    """When ENABLED mode resolves and no explicit_budget is given, the per-model default
    fires (NOT the prior flat 10_000)."""
    spec = resolve_thinking_config(
        model="claude-haiku-4-5",
        provider="anthropic",
        explicit_mode=ThinkingMode.ENABLED,
        explicit_budget=None,
    )
    assert isinstance(spec, ThinkingSpec)
    assert spec.mode is ThinkingMode.ENABLED
    assert spec.budget_tokens == 8_191  # haiku: 8192 - 1
    assert spec.budget_tokens != 10_000  # not the prior flat default


def test_enabled_with_explicit_budget_overrides_per_model_default() -> None:
    """Explicit caller budget takes precedence over the per-model derivation."""
    spec = resolve_thinking_config(
        model="claude-opus-4-6",
        provider="anthropic",
        explicit_mode=ThinkingMode.ENABLED,
        explicit_budget=2_500,
    )
    assert spec.mode is ThinkingMode.ENABLED
    assert spec.budget_tokens == 2_500


def test_disabled_mode_yields_no_budget() -> None:
    """DISABLED mode never invokes the per-model budget path."""
    spec = resolve_thinking_config(
        model="claude-opus-4-6",
        provider="anthropic",
        explicit_mode=ThinkingMode.DISABLED,
    )
    assert spec.mode is ThinkingMode.DISABLED
    assert spec.budget_tokens is None


def test_adaptive_mode_yields_no_budget() -> None:
    """ADAPTIVE mode delegates budget management to the provider; no per-model lookup."""
    spec = resolve_thinking_config(
        model="claude-opus-4-6",
        provider="anthropic",
        explicit_mode=ThinkingMode.ADAPTIVE,
    )
    assert spec.mode is ThinkingMode.ADAPTIVE
    assert spec.budget_tokens is None


# ---------------------------------------------------------------------------
# Removal canary
# ---------------------------------------------------------------------------

def test_fallback_budget_constant_is_removed() -> None:
    """The pre-SB-3.19 `_FALLBACK_BUDGET = 10_000` constant is no longer importable.

    Importing the removed symbol must raise ImportError. This canary fires if a
    future refactor accidentally reintroduces the flat constant.
    """
    with pytest.raises(ImportError):
        from server.engine_rebuild.thinking_config import _FALLBACK_BUDGET  # noqa: F401


def test_module_does_not_expose_removed_constant() -> None:
    """`_FALLBACK_BUDGET` must not appear as a module-level attribute."""
    import server.engine_rebuild.thinking_config as tc_mod

    assert not hasattr(tc_mod, "_FALLBACK_BUDGET")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
