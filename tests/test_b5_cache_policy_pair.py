"""
B5 Cache Policy Pair -- Tests for SB-3.29 and SB-3.30
=======================================================
SB-3.29: the cache partition must be GATED -- a prompt too small to reach the
         provider's minimum cacheable size gets no partition at all -- rather
         than emitted unconditionally.

SB-3.30: the mcp_servers SectionDescriptor carries cacheable=False in the
         default registry.

Audit seal: 79b1d31

EVOLVED AT C1 (prompt cache partition), not merely re-pointed.  The original
file pinned the SHAPE of the old mechanism as well as its intent:

  * ``worth_partitioning_cache(char_count)`` and ``_CACHE_PARTITION_MIN_CHARS
    == 1024`` -- a CHARACTER pre-filter, replaced by a per-breakpoint TOKEN
    estimate against a PER-MODEL floor.  Pinning "the constant is 1024" is the
    exact assertion C1 exists to falsify: the floor is 512 for Opus 5 and
    Fable 5 and 1,024 for Sonnet 5 (audit 2026-07-25 SecA-3), so a constant is
    now the defect rather than the contract.
  * ``segments[boundary_index] == CACHE_PARTITION_BOUNDARY`` -- the sentinel is
    retired; a marker string in the prompt is the defect C1 removes.

What SURVIVES verbatim is the GATING INTENT, restated below against the new
metadata: below the floor -> no breakpoint; above it -> a breakpoint exists and
no marker string is ever inserted into the prompt.
"""

from __future__ import annotations

from unittest.mock import patch, MagicMock

import pytest

# ---------------------------------------------------------------------------
# Imports under test
# ---------------------------------------------------------------------------

from server.engine_rebuild.assembler import (
    cache_breakpoint_margin,
    resolve_cache_min_tokens,
)
from server.engine_rebuild.dynamic_registry import get_default_registry

# The retired sentinel's literal value -- pinned as a LITERAL because the
# constant no longer exists, and a test that imports a deleted name cannot
# prove the string is absent.
CACHE_PARTITION_BOUNDARY = "__SYSTEM_PROMPT_DYNAMIC_BOUNDARY__"


# ===========================================================================
# SB-3.29 (evolved) -- the gate is a per-model TOKEN floor, never a constant
# ===========================================================================

class TestCacheFloorIsPerModel:
    """The predicate the char pre-filter became."""

    def test_floor_differs_across_roster_models(self):
        """A single constant cannot be right for the roster (audit SecA-3)."""
        opus = resolve_cache_min_tokens("claude-opus-5")
        sonnet = resolve_cache_min_tokens("claude-sonnet-5")
        assert opus == 512
        assert sonnet == 1024
        assert opus != sonnet, (
            "the whole point of C1 Task 4: a flat floor is wrong for two of "
            "three roster models"
        )

    def test_unknown_model_falls_back_conservatively(self):
        """An unknown model withholds a breakpoint rather than emitting one
        that the provider would silently ignore."""
        assert resolve_cache_min_tokens("not-a-real-model") == 1024
        assert resolve_cache_min_tokens("") == 1024

    def test_margin_is_positive_and_scales_with_the_floor(self):
        assert cache_breakpoint_margin(512) > 0
        assert cache_breakpoint_margin(1024) > cache_breakpoint_margin(512)


# ===========================================================================
# SB-3.29 -- assemble() pipeline integration (gated boundary)
# ===========================================================================

def _make_minimal_config(**overrides):
    """Build a PromptCompilationConfig with safe defaults for testing."""
    from server.engine_rebuild.assembler import PromptCompilationConfig
    defaults = dict(
        agent_name="test-agent",
        agent_id="agent-001",
        provider="anthropic",
        model="claude-sonnet-4-6",
        project_root="/tmp/project",
        relay_dir="/tmp/relay",
        enabled_tools=(),
        session_context={},
    )
    defaults.update(overrides)
    return PromptCompilationConfig(**defaults)


def _fake_identity_prefix(_session_kind) -> str:
    return "ID:"


def _patched_assemble(config, *, force_static_text: str):
    """
    Run assemble() with all heavy dependencies mocked.

    ``force_static_text`` is returned by every static producer so we can
    control the total static character count precisely.
    """
    from server.engine_rebuild.assembler import assemble

    static_block = force_static_text

    with (
        patch("server.engine_rebuild.assembler.get_identity_prefix",
              return_value="PREFIX:"),
        patch("server.engine_rebuild.assembler.detect_session_kind",
              return_value=MagicMock()),
        patch("server.engine_rebuild.assembler.produce_intro_block",
              return_value=static_block),
        patch("server.engine_rebuild.assembler.produce_system_rules_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_task_guidance_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_action_safety_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_tool_priority_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_communication_style_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_response_efficiency_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.gather_environment",
              side_effect=RuntimeError("no filesystem in test")),
        patch("server.engine_rebuild.assembler.evaluate_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.get_default_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.build_context_from_config",
              return_value=MagicMock()),
    ):
        return assemble(config)


class TestCachePartitionGating:
    """The SURVIVING intent of SB-3.29, restated against C1's metadata:
    below the floor -> nothing is emitted; above it -> a breakpoint exists.
    And in BOTH directions, no marker string ever enters the prompt."""

    def test_no_breakpoint_for_a_prompt_below_the_floor(self):
        """A tiny static block cannot clear any model's minimum cacheable size,
        so no breakpoint may be emitted -- a sub-floor marker is accepted by the
        provider and silently ignored, burning one of only four slots."""
        config = _make_minimal_config()
        payload = _patched_assemble(config, force_static_text="x" * 50)

        assert payload.cache_breakpoints == (), (
            f"expected no breakpoint below the floor, got "
            f"{payload.cache_breakpoints}"
        )

    def test_breakpoint_emitted_for_a_prompt_above_the_floor(self):
        config = _make_minimal_config()
        payload = _patched_assemble(config, force_static_text="y" * 40_000)

        assert payload.cache_breakpoints, (
            "expected a breakpoint once the prefix clears the floor"
        )
        for index in payload.cache_breakpoints:
            assert 0 <= index < len(payload.segments)

    def test_no_sentinel_string_in_segments_either_way(self):
        """The strongest half of the old assertion, kept and widened: the
        partition is metadata, so the marker string must be absent whether or
        not a breakpoint was emitted."""
        config = _make_minimal_config()
        for text in ("x" * 50, "y" * 40_000):
            payload = _patched_assemble(config, force_static_text=text)
            for segment in payload.segments:
                assert CACHE_PARTITION_BOUNDARY not in segment, (
                    "the retired sentinel reached the segment array"
                )

    def test_no_cache_boundary_fingerprint_survives(self):
        """The sentinel had its own diagnostics fingerprint; it retires too."""
        config = _make_minimal_config()
        payload = _patched_assemble(config, force_static_text="y" * 40_000)
        names = [fp.section_name for fp in payload.diagnostics.section_fingerprints]
        assert "cache_boundary" not in names


# ===========================================================================
# SB-3.30 -- mcp_servers SectionDescriptor cacheability
# ===========================================================================

class TestMcpServersSectionDescriptorCacheability:
    """Verify that the mcp_servers section in the default registry is uncacheable."""

    def test_mcp_servers_descriptor_is_uncacheable(self):
        """get_default_registry() must return mcp_servers with cacheable=False."""
        registry = get_default_registry()
        mcp_descriptor = next(
            (desc for desc in registry if desc.name == "mcp_servers"),
            None,
        )
        assert mcp_descriptor is not None, (
            "mcp_servers SectionDescriptor not found in default registry"
        )
        assert mcp_descriptor.cacheable is False, (
            f"mcp_servers.cacheable must be False (SB-3.30); got: {mcp_descriptor.cacheable}"
        )

    def test_mcp_servers_descriptor_fields_intact(self):
        """Flip of cacheable must not disturb other SectionDescriptor fields."""
        registry = get_default_registry()
        mcp_descriptor = next(
            (desc for desc in registry if desc.name == "mcp_servers"),
            None,
        )
        assert mcp_descriptor is not None
        assert mcp_descriptor.display_label == "MCP Servers"
        assert callable(mcp_descriptor.builder)

    def test_section_descriptor_is_frozen(self):
        """SectionDescriptor is a frozen dataclass -- mutation must raise."""
        registry = get_default_registry()
        mcp_descriptor = next(
            (desc for desc in registry if desc.name == "mcp_servers"),
            None,
        )
        assert mcp_descriptor is not None
        with pytest.raises((AttributeError, TypeError)):
            mcp_descriptor.cacheable = True  # type: ignore[misc]
