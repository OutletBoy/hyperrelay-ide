"""
BCG Structural Assertion Tests for compact_service.py (Sprint 4 Phase B Task 2)

These tests codify the durable behavioral properties of the two Tier-1 BCG
surfaces composed in Sprint 4 Phase B Task 2:

  1. build_compaction_prompt -- the model-facing instruction string
  2. summary_text re-injection wrapping inside compact()

Section 13 minimum-necessary rule: run only this file plus the original
  py -m pytest tests/test_compact_service.py tests/test_compact_service_bcg.py -v

P7 anti-coverage discipline (CRITICAL for BCG tests):
  - Do NOT pin literal strings from the composition.  Asserting that the
    prompt contains the exact word "decisions" is behavior-testing; asserting
    that it contains the verbatim phrase "The chain of decisions that were
    reached" would be source-pinning -- a §13 violation.  The tests below
    assert CONCEPTS and STRUCTURAL PROPERTIES, not verbatim text.
  - The forbidden-token regex tests assert the ABSENCE of meta-commentary
    categories, not the presence of specific composed wording.
  - No test in this file grep-matches against the composed string body.
"""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from server.engine_rebuild.compact_service import (
    _reset_compaction_states_for_tests,
    build_compaction_prompt,
    compact,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_state():
    """Clean per-session state before and after each test."""
    _reset_compaction_states_for_tests()
    yield
    _reset_compaction_states_for_tests()


def _simple_history(n: int = 5) -> list[dict[str, Any]]:
    """Build a minimal n-message alternating history for structural tests."""
    messages = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        messages.append({"role": role, "content": f"Turn {i}: some content here."})
    return messages


def _larger_history(n: int = 40) -> list[dict[str, Any]]:
    """Build a larger history to verify prompt length scales with input size."""
    messages = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        messages.append({"role": role, "content": f"Turn {i}: expanded content {i * 'x'}"})
    return messages


# ---------------------------------------------------------------------------
# TestBuildCompactionPromptStructure
# ---------------------------------------------------------------------------

class TestBuildCompactionPromptStructure:
    """Verify that build_compaction_prompt returns a string with the correct
    behavioral properties: retention-category coverage, removal-category
    coverage, and input embedding."""

    def test_returns_a_non_empty_string(self):
        """The prompt must be a non-empty string for any non-empty history."""
        history = _simple_history(3)
        result = build_compaction_prompt(history)
        assert isinstance(result, str)
        assert len(result) > 0

    def test_prompt_covers_decision_retention_concept(self):
        """The prompt must instruct retention of decisions made during the session."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        # Test for the CONCEPT of decision-retention, not a specific phrase.
        # Case-insensitive search for any form of "decision" -- the behavior
        # we care about is that the model is directed to retain decisions.
        assert re.search(r"\bdecision", prompt, re.IGNORECASE), (
            "Prompt must direct the model to retain decisions or decision-related content"
        )

    def test_prompt_covers_error_resolution_concept(self):
        """The prompt must instruct retention of resolved errors."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        assert re.search(r"\berror", prompt, re.IGNORECASE), (
            "Prompt must direct the model to retain resolved error information"
        )

    def test_prompt_covers_user_preference_concept(self):
        """The prompt must instruct retention of user-declared preferences."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        assert re.search(r"\bpreference", prompt, re.IGNORECASE), (
            "Prompt must direct the model to retain user-declared preferences"
        )

    def test_prompt_covers_task_progress_concept(self):
        """The prompt must instruct retention of in-progress task status."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        # Any of: "progress", "in-progress", "task", "status" suffices as evidence
        # that the model is directed to retain current task state.
        assert re.search(r"\b(progress|in.progress|task|status)\b", prompt, re.IGNORECASE), (
            "Prompt must direct the model to retain in-progress task state"
        )

    def test_prompt_covers_state_change_retention(self):
        """The prompt must instruct retention of state changes (tracked values, file paths)."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        assert re.search(r"\b(state|chang|track|path)\b", prompt, re.IGNORECASE), (
            "Prompt must direct retention of state changes and tracked values"
        )

    def test_prompt_instructs_removal_of_boilerplate(self):
        """The prompt must identify some category of content to omit."""
        history = _simple_history(4)
        prompt = build_compaction_prompt(history)
        # Any of: "remove", "omit", "skip", "exclude", "strip", "discard" indicates
        # the model is directed to drop certain categories of content.
        # Note: word-stem matching (r"\bremov") catches "Remove", "removes", "removed".
        assert re.search(r"\bremov|\bomit|\bskip|\bexclud|\bstrip|\bdiscard", prompt, re.IGNORECASE), (
            "Prompt must direct the model to remove some categories of low-value content"
        )

    def test_prompt_embeds_history_input(self):
        """History content must appear inside the prompt (the model needs the input data)."""
        history = [
            {"role": "user", "content": "UNIQUE_HISTORY_MARKER_12345"},
            {"role": "assistant", "content": "UNIQUE_REPLY_MARKER_67890"},
        ]
        prompt = build_compaction_prompt(history)
        # The history is embedded (serialized) into the prompt, so both
        # unique markers must be findable somewhere in the string.
        assert "UNIQUE_HISTORY_MARKER_12345" in prompt, (
            "History content must be embedded in the prompt for the model to process"
        )
        assert "UNIQUE_REPLY_MARKER_67890" in prompt, (
            "Full history including assistant turns must be embedded"
        )

    def test_prompt_scales_with_history_length(self):
        """A larger history must produce a longer prompt than a small history."""
        small = _simple_history(3)
        large = _larger_history(40)
        prompt_small = build_compaction_prompt(small)
        prompt_large = build_compaction_prompt(large)
        assert len(prompt_large) > len(prompt_small), (
            "Prompt length must grow with history size because the history "
            "is embedded in the prompt as input data"
        )

    def test_prompt_with_empty_history_still_returns_string(self):
        """An empty history must produce a valid (non-crashing) prompt string."""
        result = build_compaction_prompt([])
        assert isinstance(result, str)
        # An empty history is a degenerate case but must not raise or return None.

    def test_prompt_with_single_message_history(self):
        """Single-message history must produce a valid prompt without crashing."""
        history = [{"role": "user", "content": "Hello."}]
        result = build_compaction_prompt(history)
        assert isinstance(result, str)
        assert len(result) > 0


# ---------------------------------------------------------------------------
# TestSummaryReinjectionWrapping
# ---------------------------------------------------------------------------

class TestSummaryReinjectionWrapping:
    """Verify the BCG-composed summary_text re-injection wrapping.

    The wrapping must:
    - Preserve summary_text verbatim inside the new_history entry.
    - Add NO meta-commentary about the compaction process.
    - Produce a new_history list of exactly one entry.
    - Assign an appropriate role to the wrapped entry.
    """

    MOCK_SUMMARY = "Agent chose TypeScript. File src/index.ts is being refactored. User prefers single-file output."

    # Regex for forbidden meta-commentary patterns.  These are the behavioral
    # categories that must NOT appear -- tested by pattern not literal phrase.
    _FORBIDDEN_PATTERNS = [
        re.compile(r"\bsummariz", re.IGNORECASE),          # "summarized", "summary of", etc.
        re.compile(r"\bcompact", re.IGNORECASE),            # "compacted", "compaction", etc.
        re.compile(r"\bpreviously\b", re.IGNORECASE),       # narrator framing
        re.compile(r"\bearlier\b", re.IGNORECASE),          # retrospective framing
        re.compile(r"\bin our conversation\b", re.IGNORECASE),  # meta-conversation reference
        re.compile(r"\bwas removed\b", re.IGNORECASE),      # removal enumeration
        re.compile(r"\bhas been (redacted|omitted)\b", re.IGNORECASE),  # omission narration
    ]

    @pytest.mark.asyncio
    async def test_wrapped_entry_preserves_summary_verbatim(self):
        """summary_text must appear unchanged inside the re-injected history entry."""
        history = _simple_history(10)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-bcg-wrap-test")

        assert result.success is True
        assert len(result.new_history) == 1
        wrapped_entry = result.new_history[0]
        content = wrapped_entry.get("content", "")
        assert self.MOCK_SUMMARY in content, (
            "summary_text must be preserved verbatim inside the wrapped history entry"
        )

    @pytest.mark.asyncio
    async def test_wrapped_entry_has_no_forbidden_meta_commentary(self):
        """The wrapping prefix must not contain meta-commentary about compaction."""
        history = _simple_history(10)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-bcg-meta-test")

        assert result.success is True
        wrapped_entry = result.new_history[0]
        content = wrapped_entry.get("content", "")

        # Isolate the WRAPPING PREFIX by stripping the summary itself.
        # The forbidden patterns should not appear in the prefix framing.
        prefix = content.replace(self.MOCK_SUMMARY, "")

        for pattern in self._FORBIDDEN_PATTERNS:
            assert not pattern.search(prefix), (
                f"Wrapping prefix must not contain meta-commentary matching "
                f"pattern {pattern.pattern!r}; found in prefix: {prefix!r}"
            )

    @pytest.mark.asyncio
    async def test_new_history_has_exactly_one_entry_on_success(self):
        """Successful compaction must produce a replacement history of exactly one entry."""
        history = _simple_history(20)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-bcg-length-test")

        assert result.success is True
        assert len(result.new_history) == 1, (
            "new_history must contain exactly one entry after successful compaction"
        )

    @pytest.mark.asyncio
    async def test_wrapped_entry_has_valid_role(self):
        """The wrapped history entry must have a role field with a valid value."""
        history = _simple_history(5)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-bcg-role-test")

        assert result.success is True
        wrapped_entry = result.new_history[0]
        role = wrapped_entry.get("role")
        # Design Decision (f) in compact-service.md: the wrapped entry is
        # specifically a user-role message so the next-turn model treats the
        # summary as authoritative incoming context rather than as its own
        # prior output.  Assigning "assistant" would corrupt attribution
        # under the Team Protocol; "system" carries different authority
        # semantics across providers.  The role choice is a load-bearing
        # architectural invariant -- assert it precisely.
        assert role == "user", (
            f"Wrapped entry role must be 'user' per Design Decision (f); got {role!r}"
        )

    @pytest.mark.asyncio
    async def test_wrapped_content_is_a_non_empty_string(self):
        """The wrapped entry content must be a non-empty string."""
        history = _simple_history(5)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-bcg-str-test")

        assert result.success is True
        content = result.new_history[0].get("content", "")
        assert isinstance(content, str) and len(content) > 0


# ---------------------------------------------------------------------------
# TestNoTokensSavedRegression
# ---------------------------------------------------------------------------

class TestNoTokensSavedRegression:
    """Smoke tests: verify that the wrapping change did not regress the
    tokens_saved calculation or the overall success path."""

    MOCK_SUMMARY = "State: file edit complete. Decision: keep async approach. No open errors."

    @pytest.mark.asyncio
    async def test_compaction_still_produces_success_true(self):
        """End-to-end compaction must still return success=True with mocked provider."""
        history = _simple_history(30)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-regression-smoke")

        assert result.success is True

    @pytest.mark.asyncio
    async def test_compaction_still_produces_positive_tokens_saved(self):
        """tokens_saved must remain > 0 after the wrapping change (D2 regression guard)."""
        history = _simple_history(30)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                return_value=self.MOCK_SUMMARY,
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-regression-tokens")

        assert result.tokens_saved > 0, (
            "D2 wrapping change must not regress tokens_saved to 0 or negative"
        )

    @pytest.mark.asyncio
    async def test_original_history_preserved_on_provider_failure(self):
        """D2 wrapping must not affect the failure path: original history preserved on error."""
        history = _simple_history(10)

        with (
            patch(
                "server.engine_rebuild.compact_service.build_compaction_prompt",
                return_value="MOCK PROMPT",
            ),
            patch(
                "server.engine_rebuild.compact_service._dispatch_compaction_call",
                new_callable=AsyncMock,
                side_effect=RuntimeError("provider down"),
            ),
        ):
            result = await compact(history, "claude-haiku-4-5", "session-regression-fail")

        assert result.success is False
        assert result.new_history == history
