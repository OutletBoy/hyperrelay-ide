"""
Phase 12 — Dynamic Few-Shot Examples: Verification Tests

Tests cover:
- Golden Example registry integrity (no duplicates, no fenced JSON, token bounds)
- Deterministic selector behavior (same input → same output)
- Keyword-triggered selection (artifact, handoff, patch, tool)
- Budget clipping and tight budget enforcement
- Text formatter output (no JSON, titles present)
- Budget constants (default > tight, positive values)

All tests run offline — no network calls, no API keys (Invariant F).
"""

import re
import unittest
from typing import List

from server.engine.examples_registry import Example, GOLDEN_EXAMPLES, ExampleKind
from server.engine.examples_selector import (
    DefaultExampleSelector,
    ExampleSelectionRequest,
    ExampleSelectionResult,
    build_examples_text,
    MAX_EXAMPLE_TOKENS_DEFAULT,
    MAX_EXAMPLE_TOKENS_TIGHT,
    TIGHT_BUDGET_USAGE_PERCENT,
)


def _make_request(
    user_message: str = "Hello",
    active_file: str = None,
    force_tool_use: bool = False,
    max_example_tokens: int = MAX_EXAMPLE_TOKENS_DEFAULT,
    provider: str = "google",
    model: str = "gemini-3-pro-preview",
) -> ExampleSelectionRequest:
    """Helper to build a request with sensible defaults."""
    return ExampleSelectionRequest(
        provider=provider,
        model=model,
        user_message=user_message,
        active_file=active_file,
        force_tool_use=force_tool_use,
        max_example_tokens=max_example_tokens,
    )


class TestExampleRegistry(unittest.TestCase):
    """Test the Golden Example registry."""

    def test_golden_examples_not_empty(self):
        self.assertGreater(len(GOLDEN_EXAMPLES), 0)

    def test_all_examples_have_required_fields(self):
        for ex in GOLDEN_EXAMPLES:
            self.assertTrue(ex.example_id, f"Missing example_id: {ex}")
            self.assertTrue(ex.kind, f"Missing kind: {ex.example_id}")
            self.assertTrue(ex.title, f"Missing title: {ex.example_id}")
            self.assertTrue(ex.body, f"Missing body: {ex.example_id}")
            self.assertIsInstance(ex.tags, list, f"Tags not a list: {ex.example_id}")
            self.assertGreater(len(ex.tags), 0, f"Empty tags: {ex.example_id}")

    def test_no_duplicate_ids(self):
        ids = [ex.example_id for ex in GOLDEN_EXAMPLES]
        self.assertEqual(len(ids), len(set(ids)), f"Duplicate IDs found: {ids}")

    def test_no_fenced_code_in_body(self):
        """Invariant D: No fenced code blocks with JSON in body."""
        fenced_pattern = re.compile(r"```")
        for ex in GOLDEN_EXAMPLES:
            self.assertIsNone(
                fenced_pattern.search(ex.body),
                f"Fenced code block in body of {ex.example_id}",
            )

    def test_tokens_est_reasonable(self):
        for ex in GOLDEN_EXAMPLES:
            self.assertGreater(
                ex.tokens_est, 0,
                f"Zero tokens_est for {ex.example_id}",
            )
            self.assertLess(
                ex.tokens_est, 200,
                f"tokens_est too large for {ex.example_id}: {ex.tokens_est}",
            )

    def test_total_tokens_within_budget(self):
        total = sum(ex.tokens_est for ex in GOLDEN_EXAMPLES)
        self.assertLess(
            total, MAX_EXAMPLE_TOKENS_DEFAULT,
            f"Total golden example tokens ({total}) exceed default budget ({MAX_EXAMPLE_TOKENS_DEFAULT})",
        )

    def test_valid_example_kinds(self):
        valid_kinds = {"tool_call", "patch_file", "artifact", "handoff"}
        for ex in GOLDEN_EXAMPLES:
            self.assertIn(ex.kind, valid_kinds, f"Invalid kind for {ex.example_id}")

    def test_examples_are_frozen(self):
        ex = GOLDEN_EXAMPLES[0]
        with self.assertRaises(AttributeError):
            ex.title = "mutated"


class TestExampleSelector(unittest.TestCase):
    """Test deterministic selection logic."""

    def setUp(self):
        self.selector = DefaultExampleSelector()

    def test_empty_user_message_returns_empty(self):
        req = _make_request(user_message="")
        result = self.selector.select(req)
        self.assertEqual(len(result.selected), 0)
        self.assertEqual(result.skipped_reason, "no_user_message")

    def test_whitespace_user_message_returns_empty(self):
        req = _make_request(user_message="   ")
        result = self.selector.select(req)
        self.assertEqual(len(result.selected), 0)
        self.assertEqual(result.skipped_reason, "no_user_message")

    def test_deterministic_same_input_same_output(self):
        """Invariant B: identical input → identical output."""
        req = _make_request(user_message="Read the file and edit it")
        r1 = self.selector.select(req)
        r2 = self.selector.select(req)
        self.assertEqual(
            [e.example_id for e in r1.selected],
            [e.example_id for e in r2.selected],
        )
        self.assertEqual(r1.tokens_used, r2.tokens_used)

    def test_force_tool_use_includes_tool_examples(self):
        req = _make_request(
            user_message="Add a comment to this file",
            force_tool_use=True,
        )
        result = self.selector.select(req)
        tool_ids = {e.example_id for e in result.selected if e.kind == "tool_call"}
        self.assertGreater(len(tool_ids), 0, "No tool_call examples selected with force_tool_use")

    def test_artifact_keywords_include_artifact_examples(self):
        for keyword in ["artifact", "plan", "checklist", "todo"]:
            req = _make_request(user_message=f"Create a {keyword} for this project")
            result = self.selector.select(req)
            artifact_ids = {e.example_id for e in result.selected if e.kind == "artifact"}
            self.assertGreater(
                len(artifact_ids), 0,
                f"No artifact examples for keyword '{keyword}'",
            )

    def test_handoff_keywords_include_handoff_examples(self):
        for keyword in ["handoff", "hand off", "delegate", "[!"]:
            req = _make_request(user_message=f"Please {keyword} to Claude")
            result = self.selector.select(req)
            handoff_ids = {e.example_id for e in result.selected if e.kind == "handoff"}
            self.assertGreater(
                len(handoff_ids), 0,
                f"No handoff examples for keyword '{keyword}'",
            )

    def test_active_file_includes_patch_examples(self):
        req = _make_request(
            user_message="Fix the bug in this file",
            active_file="src/main.py",
        )
        result = self.selector.select(req)
        patch_ids = {e.example_id for e in result.selected if e.kind == "patch_file"}
        self.assertGreater(len(patch_ids), 0, "No patch_file examples with active_file")

    def test_budget_clipping_respects_limit(self):
        req = _make_request(
            user_message="Read and edit a file with a plan and handoff",
            max_example_tokens=MAX_EXAMPLE_TOKENS_DEFAULT,
        )
        result = self.selector.select(req)
        self.assertLessEqual(result.tokens_used, req.max_example_tokens)

    def test_zero_budget_returns_empty(self):
        req = _make_request(
            user_message="Do something",
            max_example_tokens=0,
        )
        result = self.selector.select(req)
        self.assertEqual(len(result.selected), 0)
        self.assertEqual(result.skipped_reason, "zero_budget")

    def test_tight_budget_fewer_examples(self):
        req_normal = _make_request(
            user_message="Read the file and edit it",
            max_example_tokens=MAX_EXAMPLE_TOKENS_DEFAULT,
        )
        req_tight = _make_request(
            user_message="Read the file and edit it",
            max_example_tokens=MAX_EXAMPLE_TOKENS_TIGHT,
        )
        r_normal = self.selector.select(req_normal)
        r_tight = self.selector.select(req_tight)
        self.assertLessEqual(
            len(r_tight.selected), len(r_normal.selected),
            "Tight budget should select equal or fewer examples",
        )

    def test_skipped_reason_when_over_budget(self):
        req = _make_request(
            user_message="Read the file and edit it with a plan and handoff to Claude",
            max_example_tokens=10,
        )
        result = self.selector.select(req)
        self.assertIsNotNone(result.skipped_reason)
        self.assertIn("budget_exceeded", result.skipped_reason)

    def test_normal_request_returns_some_examples(self):
        req = _make_request(user_message="What files are in this project?")
        result = self.selector.select(req)
        self.assertGreater(len(result.selected), 0, "Normal request should return some examples")

    def test_selected_examples_are_from_golden_set(self):
        req = _make_request(user_message="Edit the file to fix the import")
        result = self.selector.select(req)
        golden_ids = {e.example_id for e in GOLDEN_EXAMPLES}
        for ex in result.selected:
            self.assertIn(ex.example_id, golden_ids)


class TestBuildExamplesText(unittest.TestCase):
    """Test text formatting."""

    def test_empty_list_returns_empty(self):
        self.assertEqual(build_examples_text([]), "")

    def test_formatted_text_has_titles(self):
        text = build_examples_text(GOLDEN_EXAMPLES[:3])
        for ex in GOLDEN_EXAMPLES[:3]:
            self.assertIn(ex.title, text)

    def test_no_json_in_output(self):
        text = build_examples_text(GOLDEN_EXAMPLES)
        self.assertNotIn("{", text)
        self.assertNotIn("}", text)

    def test_no_fenced_code_in_output(self):
        text = build_examples_text(GOLDEN_EXAMPLES)
        self.assertNotIn("```", text)

    def test_has_header(self):
        text = build_examples_text(GOLDEN_EXAMPLES[:1])
        self.assertIn("best practices", text.lower())

    def test_bullet_format(self):
        text = build_examples_text(GOLDEN_EXAMPLES[:2])
        self.assertIn("•", text)


class TestBudgetConstants(unittest.TestCase):
    """Test budget configuration."""

    def test_default_greater_than_tight(self):
        self.assertGreater(MAX_EXAMPLE_TOKENS_DEFAULT, MAX_EXAMPLE_TOKENS_TIGHT)

    def test_tight_budget_positive(self):
        self.assertGreater(MAX_EXAMPLE_TOKENS_TIGHT, 0)

    def test_default_budget_positive(self):
        self.assertGreater(MAX_EXAMPLE_TOKENS_DEFAULT, 0)

    def test_threshold_reasonable(self):
        self.assertGreater(TIGHT_BUDGET_USAGE_PERCENT, 0)
        self.assertLessEqual(TIGHT_BUDGET_USAGE_PERCENT, 100)


class TestNonFatalBehavior(unittest.TestCase):
    """Invariant E: Example selection must never crash."""

    def test_none_context_values_handled(self):
        """None values in request should not crash."""
        req = ExampleSelectionRequest(
            provider="google",
            model="gemini-3-pro-preview",
            user_message="test",
            active_file=None,
            force_tool_use=False,
            max_example_tokens=MAX_EXAMPLE_TOKENS_DEFAULT,
        )
        selector = DefaultExampleSelector()
        result = selector.select(req)
        self.assertIsInstance(result, ExampleSelectionResult)


if __name__ == "__main__":
    unittest.main()
