"""Unit tests for Block 8 -- Session Guidance producer.

Coverage:
- Individual affordance gating (4 cases: one per affordance)
- Combination cases (2 cases)
- Empty guard: returns "" when no affordances enabled
- Absent-affordance content suppression (intent #7)
- collect_static_blocks registration and ordering
- Assembler integration: PromptCompilationConfig -> payload segments
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.static_blocks import (
    collect_static_blocks,
    produce_session_guidance_block,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ALL_TOOLS = ("ask_user_question", "agent", "file_read", "bash", "grep")
_NO_AFFORDANCE_TOOLS = ("file_read", "bash", "grep")  # neither ask_user_question nor agent


# ---------------------------------------------------------------------------
# Individual affordance gating -- 4 minimal cases
# ---------------------------------------------------------------------------

class TestIndividualAffordanceGating:
    """Each affordance in isolation produces content when its gate fires."""

    def test_ask_user_question_gate(self):
        """ask_user_question in enabled_tools -> question capability mentioned."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result, "Expected non-empty output when ask_user_question is enabled"
        assert "ask_user_question" in result

    def test_shell_escape_gate(self):
        """shell_escape_enabled=True -> shell passthrough capability mentioned."""
        result = produce_session_guidance_block(
            enabled_tools=[],
            shell_escape_enabled=True,
            skills_available=False,
        )
        assert result, "Expected non-empty output when shell_escape_enabled is True"
        # The block must mention the `!` prefix character
        assert "!" in result

    def test_agent_gate(self):
        """agent in enabled_tools -> sub-agent delegation capability mentioned."""
        result = produce_session_guidance_block(
            enabled_tools=["agent"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result, "Expected non-empty output when agent tool is enabled"
        assert "agent" in result.lower()

    def test_skills_available_gate(self):
        """skills_available=True -> skills catalog capability mentioned."""
        result = produce_session_guidance_block(
            enabled_tools=[],
            shell_escape_enabled=False,
            skills_available=True,
        )
        assert result, "Expected non-empty output when skills_available is True"
        # Should mention skills or routines
        lower = result.lower()
        assert "skill" in lower or "routine" in lower


# ---------------------------------------------------------------------------
# Combination cases -- 2 cases
# ---------------------------------------------------------------------------

class TestCombinationCases:
    """Multiple affordances enabled together produce compound output."""

    def test_ask_user_and_agent(self):
        """Both question tool and agent delegation present in same block."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question", "agent"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result
        assert "ask_user_question" in result
        # agent sub-agent delegation mentioned
        lower = result.lower()
        assert "agent" in lower or "sub-agent" in lower or "delegate" in lower

    def test_all_four_affordances(self):
        """All four affordances active -> all four capability bullets present."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question", "agent"],
            shell_escape_enabled=True,
            skills_available=True,
        )
        assert result
        # Confirm all four concept areas appear
        assert "ask_user_question" in result
        assert "!" in result
        lower = result.lower()
        assert "agent" in lower or "sub-agent" in lower or "delegate" in lower
        assert "skill" in lower or "routine" in lower


# ---------------------------------------------------------------------------
# Empty guard (intent #8)
# ---------------------------------------------------------------------------

class TestEmptyGuard:
    """Block returns empty string when zero affordances are enabled."""

    def test_returns_empty_when_no_affordances(self):
        result = produce_session_guidance_block(
            enabled_tools=_NO_AFFORDANCE_TOOLS,
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result == "", (
            f"Expected empty string when no affordances enabled; got: {result!r}"
        )

    def test_returns_empty_with_empty_tool_list(self):
        result = produce_session_guidance_block(
            enabled_tools=[],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result == ""

    def test_returns_empty_with_tuple_tool_list(self):
        """Accepts tuple[str,...] as well as list[str] -- type union in signature."""
        result = produce_session_guidance_block(
            enabled_tools=(),
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert result == ""


# ---------------------------------------------------------------------------
# Disabled affordance suppression (intent #7)
# ---------------------------------------------------------------------------

class TestDisabledAffordanceSuppression:
    """Disabled affordances must not appear in the block output."""

    def test_disabled_shell_escape_not_mentioned(self):
        """When shell_escape_enabled=False, ! prefix must not appear in output."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        # The shell-bang section introduces "!" as a prefix; its absence confirms
        # the shell passthrough affordance was not emitted.
        assert "Shell passthrough" not in result
        assert _GUIDANCE_SHELL_BANG_MARKER not in result

    def test_disabled_skills_not_mentioned(self):
        """When skills_available=False, skills catalog must not appear."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert "Skills catalog" not in result
        assert "named procedural routines" not in result

    def test_disabled_agent_not_mentioned(self):
        """When agent not in enabled_tools, sub-agent delegation not mentioned."""
        result = produce_session_guidance_block(
            enabled_tools=["ask_user_question"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert "Sub-agent delegation" not in result
        assert "delegate" not in result.lower()

    def test_disabled_ask_user_question_not_mentioned(self):
        """When ask_user_question not in enabled_tools, question capability absent."""
        result = produce_session_guidance_block(
            enabled_tools=["agent"],
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert "ask_user_question" not in result
        assert "Targeted question" not in result


# Sentinel strings used in suppression tests above -- derived from the
# actual block text to make the assertions robust.
_GUIDANCE_SHELL_BANG_MARKER = "Shell passthrough"


# ---------------------------------------------------------------------------
# collect_static_blocks registration and ordering
# ---------------------------------------------------------------------------

class TestCollectStaticBlocksRegistration:
    """produce_session_guidance_block is registered in collect_static_blocks."""

    def test_eight_blocks_when_all_affordances_active(self):
        """collect_static_blocks returns 8 blocks when task guidance is active
        and all session affordances are enabled."""
        blocks = collect_static_blocks(
            enabled_tools=list(_ALL_TOOLS),
            output_style=None,
            shell_escape_enabled=True,
            skills_available=True,
        )
        assert len(blocks) == 8, (
            f"Expected 8 blocks (all affordances active), got {len(blocks)}"
        )

    def test_seven_blocks_when_no_session_affordances(self):
        """collect_static_blocks returns 7 blocks when session guidance is empty
        (no affordances active) -- empty block is filtered out."""
        blocks = collect_static_blocks(
            enabled_tools=list(_NO_AFFORDANCE_TOOLS),
            output_style=None,
            shell_escape_enabled=False,
            skills_available=False,
        )
        assert len(blocks) == 7, (
            f"Expected 7 blocks (no session affordances), got {len(blocks)}"
        )

    def test_session_guidance_is_last_static_block(self):
        """Session guidance is the final entry in the ordered block list."""
        blocks = collect_static_blocks(
            enabled_tools=list(_ALL_TOOLS),
            output_style=None,
            shell_escape_enabled=True,
            skills_available=True,
        )
        # The last block must contain session-guidance content
        last = blocks[-1]
        assert "ask_user_question" in last or "!" in last or "skill" in last.lower(), (
            "Last static block should be session guidance content"
        )

    def test_session_guidance_appears_after_response_efficiency(self):
        """Session guidance block follows response efficiency in ordering."""
        blocks = collect_static_blocks(
            enabled_tools=list(_ALL_TOOLS),
            output_style=None,
            shell_escape_enabled=True,
            skills_available=True,
        )
        # Response efficiency block contains "Response Efficiency" heading
        response_eff_idx = next(
            (i for i, b in enumerate(blocks) if "Response Efficiency" in b),
            None,
        )
        session_idx = next(
            (i for i, b in enumerate(blocks) if "ask_user_question" in b),
            None,
        )
        assert response_eff_idx is not None, "Response Efficiency block not found"
        assert session_idx is not None, "Session Guidance block not found"
        assert session_idx > response_eff_idx, (
            "Session guidance must appear after response efficiency"
        )


# ---------------------------------------------------------------------------
# Assembler integration test
# ---------------------------------------------------------------------------

class TestAssemblerIntegration:
    """End-to-end: PromptCompilationConfig -> PromptPayload contains guidance."""

    def test_assembler_includes_session_guidance_when_affordances_present(self):
        """Building a payload with ask_user_question enabled yields a segment
        whose text includes session guidance content."""
        from server.engine_rebuild.assembler import (
            PromptCompilationConfig,
            assemble,
        )

        cfg = PromptCompilationConfig(
            agent_name="test-agent",
            agent_id="test-agent-01",
            provider="anthropic",
            model="claude-sonnet-4-6",
            project_root="/tmp/test_project",
            relay_dir="/tmp/test_relay",
            enabled_tools=("ask_user_question", "agent", "file_read"),
            session_context={
                "shell_escape_enabled": True,
                "skills_available": True,
                "is_interactive": True,
            },
        )

        payload = assemble(cfg)
        combined = "\n".join(payload.segments)

        # The session guidance block must appear in the compiled prompt
        assert "ask_user_question" in combined, (
            "Session guidance for ask_user_question not found in assembled payload"
        )
        # Shell passthrough guidance must appear (shell_escape_enabled=True)
        assert "!" in combined, (
            "Shell passthrough guidance not found in assembled payload"
        )

    def test_assembler_omits_session_guidance_when_no_affordances(self):
        """Building a payload with no affordances active yields no session
        guidance section."""
        from server.engine_rebuild.assembler import (
            PromptCompilationConfig,
            assemble,
        )

        cfg = PromptCompilationConfig(
            agent_name="test-agent",
            agent_id="test-agent-02",
            provider="anthropic",
            model="claude-sonnet-4-6",
            project_root="/tmp/test_project",
            relay_dir="/tmp/test_relay",
            enabled_tools=("file_read", "bash"),
            session_context={
                "shell_escape_enabled": False,
                "skills_available": False,
                "is_interactive": True,
            },
        )

        payload = assemble(cfg)
        combined = "\n".join(payload.segments)

        # Session guidance header must not appear
        assert "The following capabilities are active in this session" not in combined
