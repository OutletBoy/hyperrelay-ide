"""Fix Slice B tripwires -- thinking resolution: Vertex normalization + catalog gaps.

Fixes three live-verified DISABLED defects in ``resolve_thinking_config`` for
genuinely-reasoning roster agents, with a no-regression sweep proving the fix is
surgical.

ORACLE PROVENANCE (ADR-022 -- the oracle is NEVER the current code):
- Vertex normalization: the established descriptor-layer strip precedent
  (``agent_capabilities._bare_model_id`` / ``vertex_stream._bare_model_id``) --
  a Vertex-routed Gemini id must resolve capability off its BARE family, exactly
  as the capability descriptor already does.
- gemini-3.5-flash: real current Google model with thinking support, verified
  2026-07-07 vs https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash
  (thinking via thinking_level; 1,048,576 ctx; vision) -> thinking-ENABLED.
- grok-4-1-fast-reasoning: real xAI reasoning SKU (reasoning_effort low/medium/
  high), verified 2026-07-07 vs
  https://docs.aimlapi.com/api-references/text-models-llm/xai/grok-4-1-fast-reasoning
  (2M ctx; vision). NOTE deprecated 2026-05-15 -> redirects to grok-4.3 with low
  reasoning; still reasons, so thinking-ENABLED is the correct resolution.
- No-regression sweep: today's already-correct resolutions are the parity
  contract -- every unrelated agent must resolve UNCHANGED (deepseek-chat stays
  DISABLED because DeepSeek V3 has no reasoning channel, which is CORRECT).
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.catalog import get_knowledge_cutoff, get_marketing_name
from server.engine_rebuild.thinking_config import ThinkingMode, resolve_thinking_config


_VERTEX_PREFIX = "publishers/google/models/"


def test_vertex_gemini_prefix_resolves_enabled():
    """A Vertex-routed Gemini id resolves off its bare family, not the generic
    Vertex baseline. The bare id already has a catalog family; normalization
    alone (no new catalog entry) flips it from DISABLED to ENABLED."""
    vertex_id = _VERTEX_PREFIX + "gemini-3.1-pro-preview"
    assert resolve_thinking_config(vertex_id, "google").mode is ThinkingMode.ENABLED


def test_gemini_3_5_flash_enabled():
    """gemini-3.5-flash (new catalog entry) resolves thinking-ENABLED in both the
    bare and Vertex-prefixed forms (catalog entry + normalization)."""
    assert resolve_thinking_config("gemini-3.5-flash", "google").mode is ThinkingMode.ENABLED
    assert (
        resolve_thinking_config(_VERTEX_PREFIX + "gemini-3.5-flash", "google").mode
        is ThinkingMode.ENABLED
    )


def test_grok_4_1_fast_reasoning_enabled():
    """The exact reasoning-SKU entry beats the non-reasoning ``grok-4-1-fast``
    prefix (exact-match wins in the resolver), so the reasoning variant resolves
    ENABLED instead of inheriting the non-reasoning DISABLED."""
    assert (
        resolve_thinking_config("grok-4-1-fast-reasoning", "xai").mode
        is ThinkingMode.ENABLED
    )


# --- No-regression sweep (ADR-019 meaningfulness): every already-correct agent
# resolves UNCHANGED. This tripwire proves the fix is surgical. ---
_KNOWN_AGENTS = [
    ("gemini-3-flash-preview", "google", ThinkingMode.ENABLED),
    ("gemini-3-pro-preview", "google", ThinkingMode.ENABLED),
    ("claude-opus-4-6", "anthropic", ThinkingMode.ADAPTIVE),
    ("gpt-5.1", "openai", ThinkingMode.ENABLED),
    ("grok-4", "xai", ThinkingMode.ENABLED),
    # The non-reasoning fast SKU stays DISABLED -- adding the longer
    # grok-4-1-fast-reasoning key must NOT change this shorter exact match.
    ("grok-4-1-fast", "xai", ThinkingMode.DISABLED),
    # DeepSeek V3 has no reasoning channel -- DISABLED is CORRECT, not a defect.
    ("deepseek-chat", "deepseek", ThinkingMode.DISABLED),
    ("deepseek-reasoner", "deepseek", ThinkingMode.ENABLED),
]


@pytest.mark.parametrize("model,provider,expected", _KNOWN_AGENTS)
def test_no_regression_known_agents(model, provider, expected):
    assert resolve_thinking_config(model, provider).mode is expected


# --- Knowledge-cutoff tripwires (Spec CRITICAL revision, 2026-07-07) -------------
# The two catalog entries added in Slice B silently INHERITED a wrong knowledge
# cutoff via the longest-prefix fallback in ``get_knowledge_cutoff`` (both landed
# on "March 2025" -- gemini-3.5-flash via the ``gemini-3`` key, grok-4-1-fast-
# reasoning via the ``grok-4`` key). That cutoff is injected into the LIVE system
# prompt (env_snapshot.format_environment_block -> "Knowledge cutoff: {cutoff}"),
# so a wrong value reaches model-facing behavior. These tripwires lock the
# provider-native-verified values against future silent-inheritance drift.
#
# ORACLE PROVENANCE (ADR-022 -- never the current code):
# - gemini-3.5-flash = "January 2025": verified 2026-07-07 vs Google-native
#   https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash
#   ("Knowledge cutoff: January 2025").
# - grok-4-1-fast-reasoning = "November 2024": xAI publishes NO per-model cutoff
#   (the docs.x.ai model page 404s; deprecated 2026-05-15 -> redirects to grok-4.3,
#   whose page states no cutoff). Best available xAI-NATIVE value: docs.x.ai/docs/
#   models states "The knowledge cut-off date of Grok 3 and Grok 4 is November,
#   2024" (family-level). Documented family-level, not a guess.
def test_gemini_3_5_flash_knowledge_cutoff():
    """Explicit entry -- must NOT inherit the gemini-3 family 'March 2025'."""
    assert get_knowledge_cutoff("gemini-3.5-flash") == "January 2025"


def test_grok_4_1_fast_reasoning_knowledge_cutoff():
    """Explicit entry -- must NOT inherit the grok-4 family 'March 2025'."""
    assert get_knowledge_cutoff("grok-4-1-fast-reasoning") == "November 2024"


# --- Vertex-prefix SYMMETRY tripwires for the SIBLING catalog consumers ----------
# resolve_thinking_config already strips the Vertex ``publishers/google/models/``
# prefix (via _bare_model_id); its two catalog SIBLINGS -- get_knowledge_cutoff and
# get_marketing_name -- did NOT. So the REAL Vertex agent got cutoff=None (the
# bdec746 January-2025 value never reached the env_snapshot system-prompt line) and
# a raw 'publishers/...' marketing name. These lock the symmetry contract.
#
# ORACLE PROVENANCE (ADR-022 -- never the current code; ADR-054 axis-class-split
# parity): a Vertex-prefixed id MUST resolve identically to its bare form across
# EVERY descriptor consumer, exactly as the thinking resolver already does. Current
# code is the DEFECT being pinned, not the oracle.
def test_vertex_prefix_knowledge_cutoff_symmetry():
    """A Vertex-prefixed Gemini id resolves the SAME cutoff as its bare form --
    the real Vertex agent must see 'January 2025' in its system prompt, not None."""
    assert (
        get_knowledge_cutoff(_VERTEX_PREFIX + "gemini-3.5-flash")
        == get_knowledge_cutoff("gemini-3.5-flash")
        == "January 2025"
    )


def test_vertex_prefix_marketing_name_symmetry():
    """A Vertex-prefixed Gemini id resolves the SAME marketing name as its bare
    form and does NOT leak the raw 'publishers/...' path to the user."""
    prefixed = get_marketing_name(_VERTEX_PREFIX + "gemini-3.5-flash")
    assert prefixed == get_marketing_name("gemini-3.5-flash")
    assert not prefixed.startswith("publishers/")
