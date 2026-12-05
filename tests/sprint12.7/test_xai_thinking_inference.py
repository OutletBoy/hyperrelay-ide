"""xAI thinking-capability resolution -- fast-reasoning edge case.

Context (2026-06-04): during the S2.5-b grok-4 live-verify the LA asked whether
the thought bubble was "forced". It is not -- it is the model's native reasoning
channel (response.reasoning_text.delta). While verifying, a latent edge case
surfaced in the FALLBACK heuristic model_router._infer_thinking: its xAI branch
excluded any id containing "fast", which is correct for non-reasoning fast
variants (grok-4-fast) but WRONG for fast-*reasoning* variants.

B3.5-iii (ADR-029 sanctioned tripwire evolution; this slice's plan ADDENDUM R6):
the fallback heuristic ``_infer_thinking`` was DELETED. The capability layer now
resolves EVERY id -- profiled or not -- by exact-then-LONGEST-PREFIX manifest
match (``get_model_config(id).supports_thinking``), NOT the old string heuristic.
This file is re-pointed to that surviving public view. Its expected values are
the LAYER's resolution:
  - REAL profiled ids keep their values bit-identical (ADR-054 class 2).
  - HYPOTHETICAL ids (no profiled entry) follow ADR-054 class 3: their old-
    heuristic expectation may legitimately FLIP under longest-prefix match. Two
    such flips are named + documented below. No live model of those ids exists;
    if one ships it gets a true-valued profiled manifest entry (ADDENDUM R7).
A FLIP on a REAL id would be a parity failure (STOP AND ESCALATE) -- none occur.
"""

from __future__ import annotations

from server.engine_rebuild.model_router import get_model_config


def test_unprofiled_fast_reasoning_variant_via_longest_prefix():
    # grok-4-fast-reasoning: HYPOTHETICAL. Old heuristic True (explicit
    # "reasoning" marker) -> layer False: longest-prefix matches the profiled
    # NON-reasoning "grok-4-fast" entry (len 11) over the reasoning "grok-4"
    # (len 6). Sanctioned class-3 FLIP (ADDENDUM R6); no such live model exists.
    assert get_model_config("grok-4-fast-reasoning").supports_thinking is False
    # grok-4-2-fast-reasoning: HYPOTHETICAL, no row of its own. newmodels N1
    # (replaces modelsense-floor): the next release of the fast-reasoning line
    # is ASSUMED from grok-4-1-fast-reasoning, a reasoning row.
    assert get_model_config("grok-4-2-fast-reasoning").supports_thinking is True


def test_plain_fast_variant_longest_prefix():
    # grok-4-fast: REAL profiled non-reasoning entry -> False (== old heuristic).
    assert get_model_config("grok-4-fast").supports_thinking is False
    # grok-4-turbo-fast: HYPOTHETICAL, no row of its own. newmodels N1
    # (replaces modelsense-floor): a variant of the versioned grok-4 row is
    # ASSUMED from it. No such live model exists.
    assert get_model_config("grok-4-turbo-fast").supports_thinking is True


def test_core_grok_reasoning_models_still_infer_true():
    # Real profiled reasoning ids -> unchanged (== old).
    assert get_model_config("grok-4").supports_thinking is True
    assert get_model_config("grok-3").supports_thinking is True
    assert get_model_config("grok-3-mini").supports_thinking is True


def test_non_grok34_prefix_is_non_reasoning():
    # grok-2-fast: HYPOTHETICAL -> longest-prefix bare "grok" (profiled,
    # non-reasoning) -> False (== old heuristic).
    assert get_model_config("grok-2-fast").supports_thinking is False
    # bare "grok": REAL profiled non-reasoning entry -> False (== old).
    assert get_model_config("grok").supports_thinking is False


def test_profiled_live_model_unaffected_supports_thinking_true():
    # The actual live agent's model is catalog-profiled -> resolves via its
    # exact entry -> already correct (regression guard that the profile wins).
    assert get_model_config("grok-4-1-reasoning-gdep").supports_thinking is True
    # And the profiled non-reasoning fast variant stays False.
    assert get_model_config("grok-4-1-fast").supports_thinking is False
