"""
Phase 10 Verification Tests — Prompt Diff Viewer

Tests the prompt_diff module (semantic normalization, semantic hashing,
diff computation, summary formatting), PromptSectionReport semantic_sha256
field, and build report serialization.

All tests run offline — no network calls or API keys required.
"""

import hashlib
import json
import unittest

from server.engine.prompt_diff import (
    PromptDiffSummary,
    diff_reports,
    semantic_normalize,
    semantic_sha256,
    summarize_diff,
)


# ════════════════════════════════════════════════════════════════════════════
# Test: Semantic Normalization
# ════════════════════════════════════════════════════════════════════════════


class TestSemanticNormalize(unittest.TestCase):
    """Test semantic normalization for diff stability."""

    def test_strips_html_comments(self):
        text = "Hello <!-- this is a comment --> World"
        result = semantic_normalize(text)
        self.assertEqual(result, "Hello  World")

    def test_strips_multiline_html_comments(self):
        text = "Before\n<!-- multi\nline\ncomment -->\nAfter"
        result = semantic_normalize(text)
        self.assertEqual(result, "Before\n\nAfter")

    def test_strips_trailing_whitespace(self):
        text = "line1   \nline2\t\nline3"
        result = semantic_normalize(text)
        self.assertEqual(result, "line1\nline2\nline3")

    def test_collapses_blank_lines(self):
        text = "a\n\n\n\n\nb"
        result = semantic_normalize(text)
        self.assertEqual(result, "a\n\nb")

    def test_strips_leading_trailing_blank_lines(self):
        text = "\n\n\nHello\n\n\n"
        result = semantic_normalize(text)
        self.assertEqual(result, "Hello")

    def test_normalizes_line_endings(self):
        text = "line1\r\nline2\rline3\nline4"
        result = semantic_normalize(text)
        self.assertEqual(result, "line1\nline2\nline3\nline4")

    def test_preserves_meaningful_content(self):
        text = "<identity>\nYou are Agent X\n</identity>"
        result = semantic_normalize(text)
        self.assertEqual(result, "<identity>\nYou are Agent X\n</identity>")

    def test_does_not_lowercase(self):
        text = "CRITICAL SAFETY RULE"
        result = semantic_normalize(text)
        self.assertEqual(result, "CRITICAL SAFETY RULE")

    def test_empty_string(self):
        self.assertEqual(semantic_normalize(""), "")

    def test_none_like_empty(self):
        self.assertEqual(semantic_normalize(""), "")

    def test_deterministic_output(self):
        text = "Hello <!-- comment --> World   \n\n\n\nEnd"
        r1 = semantic_normalize(text)
        r2 = semantic_normalize(text)
        self.assertEqual(r1, r2)


# ════════════════════════════════════════════════════════════════════════════
# Test: Semantic SHA-256
# ════════════════════════════════════════════════════════════════════════════


class TestSemanticSha256(unittest.TestCase):
    """Test semantic hashing."""

    def test_identical_content_same_hash(self):
        h1 = semantic_sha256("Hello World")
        h2 = semantic_sha256("Hello World")
        self.assertEqual(h1, h2)

    def test_whitespace_only_diff_same_hash(self):
        h1 = semantic_sha256("Hello   \nWorld")
        h2 = semantic_sha256("Hello\nWorld")
        self.assertEqual(h1, h2)

    def test_comment_diff_same_hash(self):
        h1 = semantic_sha256("Before <!-- v1 --> After")
        h2 = semantic_sha256("Before <!-- v2 --> After")
        self.assertEqual(h1, h2)

    def test_content_diff_different_hash(self):
        h1 = semantic_sha256("You are Agent X")
        h2 = semantic_sha256("You are Agent Y")
        self.assertNotEqual(h1, h2)

    def test_returns_hex_string(self):
        h = semantic_sha256("test")
        self.assertEqual(len(h), 64)  # SHA-256 hex = 64 chars
        self.assertTrue(all(c in "0123456789abcdef" for c in h))

    def test_blank_line_diff_same_hash(self):
        h1 = semantic_sha256("A\n\n\n\n\nB")
        h2 = semantic_sha256("A\n\nB")
        self.assertEqual(h1, h2)


# ════════════════════════════════════════════════════════════════════════════
# Test: Diff Reports
# ════════════════════════════════════════════════════════════════════════════


def _make_report(sections, final_tokens=1000, final_sha="abc123", injection=None):
    """Helper to build a report dict for testing."""
    return {
        "final_prompt_sha256": final_sha,
        "final_prompt_tokens_est": final_tokens,
        "sections": sections,
        "injection": injection or {},
    }


def _make_section(sid, sha="aaa", semantic_sha="bbb", tokens=100):
    """Helper to build a section dict for testing."""
    return {
        "section_id": sid,
        "sha256": sha,
        "semantic_sha256": semantic_sha,
        "tokens_est": tokens,
    }


class TestDiffReports(unittest.TestCase):
    """Test hash-based prompt diff computation."""

    def test_identical_reports_no_changes(self):
        s1 = _make_section("identity", sha="x", semantic_sha="y", tokens=100)
        s2 = _make_section("safety", sha="a", semantic_sha="b", tokens=200)
        r = _make_report([s1, s2], final_tokens=300, final_sha="hash1")

        diff = diff_reports(r, r)
        self.assertEqual(len(diff.added), 0)
        self.assertEqual(len(diff.removed), 0)
        self.assertEqual(len(diff.changed), 0)
        self.assertEqual(len(diff.unchanged), 2)
        self.assertEqual(diff.total_token_delta, 0)

    def test_first_turn_no_prev(self):
        s = _make_section("identity", tokens=150)
        r = _make_report([s], final_tokens=150, final_sha="hash_new")

        diff = diff_reports(None, r)
        self.assertEqual(diff.added, ("identity",))
        self.assertEqual(len(diff.removed), 0)
        self.assertEqual(len(diff.changed), 0)
        self.assertEqual(diff.total_token_delta, 150)
        self.assertEqual(diff.prev_final_sha256, "")
        self.assertEqual(diff.curr_final_sha256, "hash_new")

    def test_added_section(self):
        s1 = _make_section("identity")
        prev = _make_report([s1], final_tokens=100)

        s2 = _make_section("safety", sha="new", semantic_sha="new_sem")
        curr = _make_report([s1, s2], final_tokens=200)

        diff = diff_reports(prev, curr)
        self.assertIn("safety", diff.added)
        self.assertNotIn("identity", diff.added)
        self.assertEqual(len(diff.removed), 0)

    def test_removed_section(self):
        s1 = _make_section("identity")
        s2 = _make_section("safety")
        prev = _make_report([s1, s2], final_tokens=200)
        curr = _make_report([s1], final_tokens=100)

        diff = diff_reports(prev, curr)
        self.assertIn("safety", diff.removed)
        self.assertEqual(len(diff.added), 0)
        self.assertEqual(diff.total_token_delta, -100)

    def test_changed_section(self):
        s_old = _make_section("identity", sha="old", semantic_sha="old_sem", tokens=100)
        s_new = _make_section("identity", sha="new", semantic_sha="new_sem", tokens=120)
        prev = _make_report([s_old], final_tokens=100)
        curr = _make_report([s_new], final_tokens=120)

        diff = diff_reports(prev, curr)
        self.assertIn("identity", diff.changed)
        self.assertEqual(len(diff.unchanged), 0)
        self.assertEqual(diff.total_token_delta, 20)

    def test_unchanged_uses_semantic_hash(self):
        """Sections with different raw sha but same semantic_sha are unchanged."""
        s_old = _make_section("identity", sha="raw1", semantic_sha="same", tokens=100)
        s_new = _make_section("identity", sha="raw2", semantic_sha="same", tokens=100)
        prev = _make_report([s_old], final_tokens=100)
        curr = _make_report([s_new], final_tokens=100)

        diff = diff_reports(prev, curr)
        self.assertIn("identity", diff.unchanged)
        self.assertEqual(len(diff.changed), 0)

    def test_token_delta_computed(self):
        s = _make_section("identity", tokens=100)
        prev = _make_report([s], final_tokens=500)
        curr = _make_report([s], final_tokens=600)

        diff = diff_reports(prev, curr)
        self.assertEqual(diff.total_token_delta, 100)

    def test_per_section_token_delta(self):
        s_old = _make_section("identity", sha="old", semantic_sha="old_sem", tokens=100)
        s_new = _make_section("identity", sha="new", semantic_sha="new_sem", tokens=150)
        prev = _make_report([s_old], final_tokens=100)
        curr = _make_report([s_new], final_tokens=150)

        diff = diff_reports(prev, curr)
        self.assertEqual(diff.per_section_token_delta.get("identity"), 50)

    def test_empty_sections(self):
        prev = _make_report([], final_tokens=0)
        curr = _make_report([], final_tokens=0)

        diff = diff_reports(prev, curr)
        self.assertEqual(len(diff.added), 0)
        self.assertEqual(len(diff.removed), 0)
        self.assertEqual(len(diff.changed), 0)
        self.assertEqual(len(diff.unchanged), 0)

    def test_multiple_changes(self):
        prev = _make_report([
            _make_section("identity", sha="a", semantic_sha="a"),
            _make_section("safety", sha="b", semantic_sha="b"),
            _make_section("environment", sha="c", semantic_sha="c"),
        ], final_tokens=300)

        curr = _make_report([
            _make_section("identity", sha="a_new", semantic_sha="a_new"),  # changed
            _make_section("safety", sha="b", semantic_sha="b"),  # unchanged
            _make_section("examples", sha="d", semantic_sha="d"),  # added
        ], final_tokens=300)

        diff = diff_reports(prev, curr)
        self.assertIn("identity", diff.changed)
        self.assertIn("safety", diff.unchanged)
        self.assertIn("examples", diff.added)
        self.assertIn("environment", diff.removed)

    def test_injection_layer_diff(self):
        prev = _make_report([], injection={"soul": {"sha256": "aaa", "tokens_est": 50}})
        curr = _make_report([], injection={"soul": {"sha256": "bbb", "tokens_est": 60}})

        diff = diff_reports(prev, curr)
        self.assertIn("soul", diff.injection_changed)

    def test_injection_layer_unchanged(self):
        prev = _make_report([], injection={"soul": {"sha256": "aaa", "tokens_est": 50}})
        curr = _make_report([], injection={"soul": {"sha256": "aaa", "tokens_est": 50}})

        diff = diff_reports(prev, curr)
        self.assertIn("soul", diff.injection_unchanged)
        self.assertEqual(len(diff.injection_changed), 0)

    def test_injection_new_layer(self):
        prev = _make_report([], injection={})
        curr = _make_report([], injection={"artifacts": {"sha256": "xxx", "tokens_est": 100}})

        diff = diff_reports(prev, curr)
        self.assertIn("artifacts", diff.injection_changed)

    def test_fallback_to_sha256_when_no_semantic(self):
        """When semantic_sha256 is missing, fall back to sha256."""
        s_old = {"section_id": "identity", "sha256": "old", "tokens_est": 100}
        s_new = {"section_id": "identity", "sha256": "new", "tokens_est": 100}
        prev = _make_report([s_old])
        curr = _make_report([s_new])

        diff = diff_reports(prev, curr)
        self.assertIn("identity", diff.changed)


# ════════════════════════════════════════════════════════════════════════════
# Test: Summarize Diff
# ════════════════════════════════════════════════════════════════════════════


class TestSummarizeDiff(unittest.TestCase):
    """Test human-readable diff summary."""

    def test_first_turn(self):
        diff = PromptDiffSummary(
            added=("identity", "safety"),
            removed=(), changed=(), unchanged=(),
            total_token_delta=200,
            per_section_token_delta={"identity": 100, "safety": 100},
            prev_final_sha256="",
            curr_final_sha256="abc",
            injection_changed=(), injection_unchanged=(),
        )
        s = summarize_diff(diff)
        self.assertIn("First turn", s)
        self.assertIn("2 sections", s)

    def test_no_changes(self):
        diff = PromptDiffSummary(
            added=(), removed=(), changed=(),
            unchanged=("identity", "safety", "environment"),
            total_token_delta=0,
            per_section_token_delta={},
            prev_final_sha256="abc",
            curr_final_sha256="abc",
            injection_changed=(), injection_unchanged=("soul",),
        )
        s = summarize_diff(diff)
        self.assertIn("No changes", s)
        self.assertIn("3 sections", s)

    def test_with_changes(self):
        diff = PromptDiffSummary(
            added=("examples",),
            removed=("environment",),
            changed=("identity",),
            unchanged=("safety",),
            total_token_delta=50,
            per_section_token_delta={"examples": 100, "environment": -80, "identity": 30},
            prev_final_sha256="old",
            curr_final_sha256="new",
            injection_changed=(), injection_unchanged=(),
        )
        s = summarize_diff(diff)
        self.assertIn("+1 added", s)
        self.assertIn("-1 removed", s)
        self.assertIn("~1 changed", s)
        self.assertIn("=1 unchanged", s)
        self.assertIn("Δtokens: +50", s)

    def test_negative_token_delta(self):
        diff = PromptDiffSummary(
            added=(), removed=("big_section",), changed=(),
            unchanged=("identity",),
            total_token_delta=-500,
            per_section_token_delta={"big_section": -500},
            prev_final_sha256="old",
            curr_final_sha256="new",
            injection_changed=(), injection_unchanged=(),
        )
        s = summarize_diff(diff)
        self.assertIn("Δtokens: -500", s)

    def test_injection_changes_shown(self):
        diff = PromptDiffSummary(
            added=(), removed=(), changed=(),
            unchanged=("identity",),
            total_token_delta=0,
            per_section_token_delta={},
            prev_final_sha256="old",
            curr_final_sha256="new",
            injection_changed=("soul", "working_memory"),
            injection_unchanged=(),
        )
        s = summarize_diff(diff)
        self.assertIn("injection:", s)
        self.assertIn("soul", s)


# ════════════════════════════════════════════════════════════════════════════
# Test: V2 Compile Produces semantic_sha256
# ════════════════════════════════════════════════════════════════════════════


class TestPromptSectionReportSemantic(unittest.TestCase):
    """Test that V2 compile produces semantic_sha256 on section reports."""

    def test_v2_sections_have_semantic_hash(self):
        from server.engine.llm_bridge import PromptCompilerInput, compile_system_prompt_v2

        inp = PromptCompilerInput(
            provider="test",
            model="test-model",
            identity_block="Test Agent",
            os_environment="Test OS",
        )
        _, report = compile_system_prompt_v2(inp)

        for section in report.section_reports:
            self.assertTrue(
                hasattr(section, 'semantic_sha256'),
                f"Section '{section.section_id}' missing semantic_sha256"
            )
            self.assertTrue(
                len(section.semantic_sha256) == 64,
                f"Section '{section.section_id}' semantic_sha256 not 64 chars: {len(section.semantic_sha256)}"
            )

    def test_semantic_hash_stable_across_comments(self):
        """Two sections differing only in XML comments should have same semantic_sha256."""
        from server.engine.prompt_diff import semantic_sha256 as _sem_sha

        text1 = "<identity>\nYou are Agent X\n<!-- version 1 -->\n</identity>"
        text2 = "<identity>\nYou are Agent X\n<!-- version 2 -->\n</identity>"

        self.assertEqual(_sem_sha(text1), _sem_sha(text2))


# ════════════════════════════════════════════════════════════════════════════
# Test: Build Report Serialization Format
# ════════════════════════════════════════════════════════════════════════════


class TestBuildReportSerialization(unittest.TestCase):
    """Integration: verify report serialization format matches diff input."""

    def test_serialized_report_has_required_keys(self):
        from server.engine.llm_bridge import (
            PromptCompilerInput,
            compile_system_prompt_v2,
            _prompt_build_report_to_dict,
        )

        inp = PromptCompilerInput(provider="test", model="test-model")
        _, report = compile_system_prompt_v2(inp)
        d = _prompt_build_report_to_dict(report)

        required = [
            "provider", "model", "prompt_version",
            "final_prompt_tokens_est", "final_prompt_sha256",
            "section_reports", "metadata",
        ]
        for key in required:
            self.assertIn(key, d, f"Missing required key: {key}")

    def test_sections_have_semantic_sha256(self):
        from server.engine.llm_bridge import (
            PromptCompilerInput,
            compile_system_prompt_v2,
            _prompt_build_report_to_dict,
        )

        inp = PromptCompilerInput(provider="test", model="test-model")
        _, report = compile_system_prompt_v2(inp)
        d = _prompt_build_report_to_dict(report)

        for section in d["section_reports"]:
            self.assertIn("semantic_sha256", section,
                          f"Section '{section['section_id']}' missing semantic_sha256 in dict")

    def test_serialized_report_is_json_serializable(self):
        from server.engine.llm_bridge import (
            PromptCompilerInput,
            compile_system_prompt_v2,
            _prompt_build_report_to_dict,
        )

        inp = PromptCompilerInput(provider="test", model="test-model")
        _, report = compile_system_prompt_v2(inp)
        d = _prompt_build_report_to_dict(report)

        # Should not raise
        serialized = json.dumps(d, ensure_ascii=False, default=str)
        deserialized = json.loads(serialized)
        self.assertEqual(deserialized["provider"], "test")

    def test_diff_reports_accepts_serialized_format(self):
        """Ensure diff_reports works with the serialized dict format."""
        from server.engine.llm_bridge import (
            PromptCompilerInput,
            compile_system_prompt_v2,
            _prompt_build_report_to_dict,
        )

        inp = PromptCompilerInput(provider="test", model="test-model")
        _, report = compile_system_prompt_v2(inp)
        d = _prompt_build_report_to_dict(report)

        # Build the compact summary as routes.py would
        summary = {
            'final_prompt_sha256': d.get('final_prompt_sha256', ''),
            'final_prompt_tokens_est': d.get('final_prompt_tokens_est', 0),
            'sections': [
                {'section_id': s['section_id'], 'sha256': s['sha256'],
                 'semantic_sha256': s.get('semantic_sha256', ''), 'tokens_est': s['tokens_est']}
                for s in d.get('section_reports', [])
            ],
            'injection': {},
        }

        # First turn — should work
        diff = diff_reports(None, summary)
        self.assertTrue(len(diff.added) > 0)

        # Same report — no changes
        diff2 = diff_reports(summary, summary)
        self.assertEqual(len(diff2.changed), 0)
        self.assertEqual(diff2.total_token_delta, 0)


if __name__ == "__main__":
    unittest.main()
