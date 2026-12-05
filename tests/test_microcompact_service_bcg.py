"""
BCG Structural Assertion Tests for microcompact_service.py (Sprint 4 Phase C Task 2)

These tests codify the durable behavioral properties of the Tier-1 BCG surface
composed in Sprint 4 Phase C Task 2:

  build_microcompaction_summary_line -- the replacement line standing in for a
  collapsed redundant tool-result batch in the conversation history.

Composed under Section 4.5.9 context-isolation discipline.  See Design Decision
(g) in docs/Master-Project-Guide/rebuild/backend/streaming/microcompact-service.md
for the full BCG Stage 1-3 audit trail.

Section 13 minimum-necessary rule:
  py -m pytest tests/test_microcompact_service.py tests/test_microcompact_service_bcg.py -v

P7 anti-coverage discipline (CRITICAL for BCG tests):
  - Do NOT pin literal output strings from the composition.  Asserting that the
    result contains "invocations" is behavior-testing; pasting the exact formatted
    sentence into an assertEqual would be source-pinning -- a Section 13 violation.
  - The structural-divergence assertion tests CONFIRM the composed vocabulary by
    asserting absence of reference-style phrasing and presence of composed-specific
    phrasing.  These assertions are the durable codification of the Section 4.5.7
    Stage 2 audit; if a future refactor accidentally regresses to reference-style
    phrasing, the relevant test fails.
  - Outcome-enum coverage tests assert DISTINCT output per outcome value -- the
    behavioral invariant is distinction, not specific wording.
"""

from __future__ import annotations

import re

import pytest

from server.engine_rebuild.microcompact_service import build_microcompaction_summary_line


# ---------------------------------------------------------------------------
# TestCompositionPresence
# ---------------------------------------------------------------------------

class TestCompositionPresence:
    """Verify that build_microcompaction_summary_line is implemented (not a STUB)
    and returns a string for standard inputs.  These are the Task 2 presence
    guards that replace the Task 1 NotImplementedError assertions."""

    def test_returns_string_for_standard_call(self):
        """Must return a non-empty string; must NOT raise NotImplementedError."""
        result = build_microcompaction_summary_line(3, "file_read", "success")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_does_not_raise_for_failure_outcome(self):
        """Must return a string for outcome='failure'."""
        result = build_microcompaction_summary_line(4, "bash_exec", "failure")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_does_not_raise_for_mixed_outcome(self):
        """Must return a string for outcome='mixed'."""
        result = build_microcompaction_summary_line(7, "search", "mixed")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_does_not_raise_for_unknown_tool_category(self):
        """Must handle the default 'unknown_tool' category without error."""
        result = build_microcompaction_summary_line(5, "unknown_tool", "success")
        assert isinstance(result, str)
        assert len(result) > 0


# ---------------------------------------------------------------------------
# TestFormatInvariants
# ---------------------------------------------------------------------------

class TestFormatInvariants:
    """Verify that the composed output preserves all three required data points:
    count, tool_category, and outcome -- as stated in the BCG Stage 1 intent."""

    def test_output_contains_replaced_count_as_numeral(self):
        """The integer count must appear as a numeral in the output string."""
        result = build_microcompaction_summary_line(9, "file_read", "success")
        assert "9" in result, (
            f"replaced_count=9 must appear as '9' in output; got: {result!r}"
        )

    def test_output_contains_tool_category_label(self):
        """The tool_category string must be present verbatim in the output."""
        result = build_microcompaction_summary_line(3, "bash_exec", "success")
        assert "bash_exec" in result, (
            f"tool_category='bash_exec' must appear in output; got: {result!r}"
        )

    def test_output_contains_outcome_value(self):
        """The outcome string must be present in the output."""
        result = build_microcompaction_summary_line(4, "search", "failure")
        assert "failure" in result, (
            f"outcome='failure' must appear in output; got: {result!r}"
        )

    def test_output_contains_unknown_tool_category_verbatim(self):
        """'unknown_tool' category label must appear unchanged in the output."""
        result = build_microcompaction_summary_line(6, "unknown_tool", "mixed")
        assert "unknown_tool" in result, (
            f"tool_category='unknown_tool' must appear in output; got: {result!r}"
        )

    def test_large_count_represented_correctly(self):
        """Counts larger than single digits must appear accurately as numerals."""
        result = build_microcompaction_summary_line(42, "code_search", "success")
        assert "42" in result, (
            f"replaced_count=42 must appear as '42' in output; got: {result!r}"
        )


# ---------------------------------------------------------------------------
# TestNoContentInvariant
# ---------------------------------------------------------------------------

class TestNoContentInvariant:
    """Verify the BCG Stage 1 'without carrying any individual result's content'
    requirement.  The function must interpolate only its three declared
    parameters -- it must not grow content fields or embed arbitrary payloads."""

    def test_output_length_is_bounded(self):
        """Output must be a concise single sentence, not an unbounded expansion.

        The behavioral intent specifies a single self-descriptive sentence.
        We enforce an upper bound on character count to prevent the function
        from accidentally embedding tool-result content.  200 characters is
        a generous ceiling for a format-string one-liner.
        """
        result = build_microcompaction_summary_line(5, "file_read", "success")
        assert len(result) <= 200, (
            f"Output must be a concise sentence (<= 200 chars); got {len(result)} chars: {result!r}"
        )

    def test_adversarial_tool_category_safely_interpolated(self):
        """A tool_category string containing special characters must not break
        the output or cause the function to raise."""
        # This tests that the function does not attempt to evaluate, parse, or
        # execute the tool_category value -- only safely interpolate it.
        adversarial = "malicious; payload"
        result = build_microcompaction_summary_line(2, adversarial, "success")
        assert isinstance(result, str)
        assert adversarial in result  # The value is preserved verbatim, not escaped or dropped

    def test_outcome_with_whitespace_safely_interpolated(self):
        """An outcome value with embedded whitespace must be included verbatim (including the space)."""
        result = build_microcompaction_summary_line(3, "file_write", "success ")
        assert isinstance(result, str)
        # Verbatim including the trailing space (no strip / no normalize).
        assert "success " in result


# ---------------------------------------------------------------------------
# TestOutcomeEnumCoverage
# ---------------------------------------------------------------------------

class TestOutcomeEnumCoverage:
    """Verify that the three recognized outcome values produce distinct outputs.
    This codifies that the BCG composition distinguishes dispositions rather
    than producing a generic string that ignores the outcome parameter."""

    def _results_for_all_outcomes(self, count: int = 5, category: str = "file_read") -> dict[str, str]:
        return {
            "success": build_microcompaction_summary_line(count, category, "success"),
            "failure": build_microcompaction_summary_line(count, category, "failure"),
            "mixed":   build_microcompaction_summary_line(count, category, "mixed"),
        }

    def test_success_and_failure_produce_distinct_strings(self):
        """success and failure outcomes must yield different output strings."""
        results = self._results_for_all_outcomes()
        assert results["success"] != results["failure"], (
            "outcome='success' and outcome='failure' must produce distinct outputs"
        )

    def test_success_and_mixed_produce_distinct_strings(self):
        """success and mixed outcomes must yield different output strings."""
        results = self._results_for_all_outcomes()
        assert results["success"] != results["mixed"], (
            "outcome='success' and outcome='mixed' must produce distinct outputs"
        )

    def test_failure_and_mixed_produce_distinct_strings(self):
        """failure and mixed outcomes must yield different output strings."""
        results = self._results_for_all_outcomes()
        assert results["failure"] != results["mixed"], (
            "outcome='failure' and outcome='mixed' must produce distinct outputs"
        )

    def test_all_three_outcomes_contain_their_value(self):
        """Each outcome string must be present in its corresponding output."""
        for outcome in ("success", "failure", "mixed"):
            result = build_microcompaction_summary_line(3, "bash_exec", outcome)
            assert outcome in result, (
                f"outcome={outcome!r} must appear in the output string; got: {result!r}"
            )


# ---------------------------------------------------------------------------
# TestStructuralDivergence
# ---------------------------------------------------------------------------

class TestStructuralDivergence:
    """Codify Section 4.5.7 Stage 2 structural-divergence audit results.

    These assertions confirm that the composed surface uses vocabulary and
    sentence architecture that are genuinely independent of reference-style
    phrasing.  If a future refactor accidentally drifts toward reference-style
    wording, the relevant test fails, signaling a re-composition is needed.

    The forbidden-vocabulary assertions test the ABSENCE of reference-style
    meta-commentary categories.  The signature-vocabulary assertions test the
    PRESENCE of at least one distinctive word or phrase from the composed surface
    -- chosen specifically because a reference implementation would not naturally
    select it.

    P7 anti-coverage note: these tests assert VOCABULARY CATEGORIES and
    STRUCTURAL PROPERTIES, not verbatim output strings.  The composition
    signature word "invocations" is the narrowest assertion that uniquely
    identifies the composed framing without pinning the full sentence.
    """

    # Vocabulary categories that would indicate regression to reference-style
    # phrasing.  Each pattern represents a category of expression, not a single word.
    _FORBIDDEN_VOCABULARY = [
        re.compile(r"\bcollapsed?\b", re.IGNORECASE),    # "collapsed", "collapse"
        re.compile(r"\bsummarized?\b", re.IGNORECASE),   # "summarized", "summary"
        re.compile(r"\bcompacted?\b", re.IGNORECASE),    # "compacted", "compaction"
        re.compile(r"\bresults?\b", re.IGNORECASE),      # "result", "results" -- reference-style noun
        re.compile(r"\ball\s+(succeeded|failed|succeeded\b)", re.IGNORECASE),  # "all succeeded" pattern
    ]

    # Vocabulary that is the composition signature -- words chosen specifically
    # because the composition framed the surface distinctively.
    _SIGNATURE_VOCABULARY = [
        re.compile(r"\binvocations?\b", re.IGNORECASE),  # "invocations" -- composed noun choice
        re.compile(r"\bretired?\b", re.IGNORECASE),      # "retired" -- composed disposal verb
    ]

    def test_output_lacks_forbidden_vocabulary(self):
        """Output must not contain reference-style phrasing that would indicate
        the composition regressed toward a vocabulary-substitution rewrite."""
        result = build_microcompaction_summary_line(5, "file_read", "success")
        for pattern in self._FORBIDDEN_VOCABULARY:
            assert not pattern.search(result), (
                f"Output must not contain reference-style vocabulary matching "
                f"pattern {pattern.pattern!r}; found in: {result!r}"
            )

    def test_output_carries_composition_signature_vocabulary(self):
        """Output must carry at least one word from the composition's distinctive
        vocabulary -- confirming the composed framing is intact."""
        result = build_microcompaction_summary_line(5, "file_read", "success")
        matched = [p for p in self._SIGNATURE_VOCABULARY if p.search(result)]
        assert matched, (
            f"Output must carry at least one composition-signature word "
            f"(e.g., 'invocations', 'retired'); got: {result!r}"
        )

    def test_output_is_a_single_sentence_not_a_list(self):
        """The composed surface must be a single sentence, not a bullet list
        or multi-clause enumeration.  Verifies Directive Count criterion (Stage 2.1)."""
        result = build_microcompaction_summary_line(3, "search", "mixed")
        # A bullet list would contain newlines or leading hyphens / asterisks
        assert "\n" not in result, "Output must be a single sentence with no newlines"
        assert not result.lstrip().startswith(("-", "*", "+")), (
            "Output must not begin with a bullet marker"
        )

    def test_sentence_does_not_open_with_bracket_notation(self):
        """The composed output is a sentence, not a bracket-notation label.
        Verifies Sentence Architecture criterion (Stage 2.3)."""
        result = build_microcompaction_summary_line(4, "bash_exec", "failure")
        # Bracket-notation format would be something like "[4 bash_exec results...]"
        assert not result.strip().startswith("["), (
            f"Output must be a sentence, not a bracket-delimited label; got: {result!r}"
        )

    def test_outcome_label_uses_distinctive_field_name(self):
        """The outcome is labeled with a field name that distinguishes it from
        a bare 'outcome: value' or 'all succeeded' pattern.  Verifies Sub-topic
        Ordering and Sentence Architecture criteria (Stage 2.2, 2.3)."""
        result = build_microcompaction_summary_line(6, "code_read", "success")
        # The composition uses "batch disposition:" as the outcome label.
        # We test that SOME label introduces the outcome value -- we don't
        # pin the exact phrase per P7, but we verify it's not bare "outcome:".
        # The distinctive label is part of the structural divergence evidence.
        assert re.search(r"\bdisposition\b", result, re.IGNORECASE), (
            f"Outcome must be introduced with the 'disposition' label per composition; got: {result!r}"
        )
