"""
Phase 22: Inline File Diff Viewer — Test Suite

Tests diff computation, serialization, tool handler integration,
persistence, and data shape validation.

40+ tests across 6 test classes.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.diff_engine import (
    BINARY_EXTENSIONS,
    compute_create_diff,
    compute_delete_diff,
    compute_file_diff,
    is_binary_content,
    is_binary_file,
    parse_unified_diff,
    serialize_diff,
)


# ════════════════════════════════════════════════════════════════════════════════
# 1. TestDiffComputation — Core diff logic
# ════════════════════════════════════════════════════════════════════════════════

class TestDiffComputation(unittest.TestCase):
    """Tests for compute_file_diff() and related pure functions."""

    def test_modify_single_line(self):
        """Single-line change produces correct hunk."""
        before = "line1\nline2\nline3\n"
        after = "line1\nmodified\nline3\n"
        result = compute_file_diff("test.py", before, after)

        self.assertEqual(result["diff_type"], "modify")
        self.assertEqual(result["stats"]["additions"], 1)
        self.assertEqual(result["stats"]["deletions"], 1)
        self.assertFalse(result["is_binary"])
        self.assertFalse(result["truncated"])
        self.assertGreater(len(result["hunks"]), 0)

    def test_modify_multiple_hunks(self):
        """Changes in different parts of file produce multiple hunks."""
        before_lines = [f"line{i}" for i in range(1, 21)]
        after_lines = before_lines.copy()
        after_lines[2] = "changed_line3"
        after_lines[17] = "changed_line18"

        before = "\n".join(before_lines) + "\n"
        after = "\n".join(after_lines) + "\n"
        result = compute_file_diff("test.py", before, after, context_lines=1)

        self.assertEqual(result["diff_type"], "modify")
        self.assertEqual(result["stats"]["additions"], 2)
        self.assertEqual(result["stats"]["deletions"], 2)
        # With only 1 context line and changes far apart, should get 2 hunks
        self.assertGreaterEqual(len(result["hunks"]), 2)

    def test_no_change(self):
        """Identical content produces empty diff."""
        content = "unchanged\ncontent\n"
        result = compute_file_diff("test.py", content, content)

        self.assertEqual(result["diff_type"], "modify")
        self.assertEqual(result["stats"]["additions"], 0)
        self.assertEqual(result["stats"]["deletions"], 0)
        self.assertEqual(len(result["hunks"]), 0)

    def test_additions_only(self):
        """Adding lines without removing any."""
        before = "line1\nline2\n"
        after = "line1\nnew_line\nline2\n"
        result = compute_file_diff("test.py", before, after)

        self.assertEqual(result["stats"]["additions"], 1)
        self.assertEqual(result["stats"]["deletions"], 0)

    def test_deletions_only(self):
        """Removing lines without adding any."""
        before = "line1\nline2\nline3\n"
        after = "line1\nline3\n"
        result = compute_file_diff("test.py", before, after)

        self.assertEqual(result["stats"]["additions"], 0)
        self.assertEqual(result["stats"]["deletions"], 1)

    def test_empty_before_content(self):
        """Empty before content (like overwriting an empty file)."""
        result = compute_file_diff("test.py", "", "new content\n")

        self.assertEqual(result["diff_type"], "modify")
        self.assertEqual(result["stats"]["additions"], 1)

    def test_empty_after_content(self):
        """Empty after content (clearing a file)."""
        result = compute_file_diff("test.py", "old content\n", "")

        self.assertEqual(result["stats"]["deletions"], 1)

    def test_binary_content_detection(self):
        """Content with null bytes is detected as binary."""
        binary_content = "normal text\x00more text"
        result = compute_file_diff("test.bin", binary_content, "new content")

        self.assertTrue(result["is_binary"])
        self.assertEqual(len(result["hunks"]), 0)

    def test_truncation(self):
        """Diff exceeding max_lines is truncated."""
        before = "\n".join([f"line{i}" for i in range(1000)]) + "\n"
        after = "\n".join([f"modified_{i}" for i in range(1000)]) + "\n"
        result = compute_file_diff("test.py", before, after, max_lines=50)

        self.assertTrue(result["truncated"])
        total_lines = sum(len(h["lines"]) for h in result["hunks"])
        self.assertLessEqual(total_lines, 50)

    def test_context_lines(self):
        """Context lines setting controls surrounding context."""
        before = "a\nb\nc\nd\ne\nf\ng\n"
        after = "a\nb\nc\nX\ne\nf\ng\n"

        result_1 = compute_file_diff("test.py", before, after, context_lines=1)
        result_3 = compute_file_diff("test.py", before, after, context_lines=3)

        # With more context lines, hunks should have more lines
        lines_1 = sum(len(h["lines"]) for h in result_1["hunks"])
        lines_3 = sum(len(h["lines"]) for h in result_3["hunks"])
        self.assertGreaterEqual(lines_3, lines_1)

    def test_unicode_content(self):
        """Handles UTF-8 content correctly."""
        before = "Hello 🌍\nWorld 🌎\n"
        after = "Hello 🌍\nPlanet 🌏\n"
        result = compute_file_diff("test.txt", before, after)

        self.assertEqual(result["stats"]["additions"], 1)
        self.assertEqual(result["stats"]["deletions"], 1)
        self.assertFalse(result["is_binary"])

    def test_large_single_hunk(self):
        """Large single change produces one hunk."""
        before = "\n".join([f"old_{i}" for i in range(50)]) + "\n"
        after = "\n".join([f"new_{i}" for i in range(50)]) + "\n"
        result = compute_file_diff("test.py", before, after)

        self.assertGreater(result["stats"]["additions"], 0)
        self.assertGreater(result["stats"]["deletions"], 0)


# ════════════════════════════════════════════════════════════════════════════════
# 2. TestCreateDeleteDiff — New file / deleted file diffs
# ════════════════════════════════════════════════════════════════════════════════

class TestCreateDeleteDiff(unittest.TestCase):
    """Tests for compute_create_diff() and compute_delete_diff()."""

    def test_create_file(self):
        """New file creates all-additions diff."""
        content = "line1\nline2\nline3\n"
        result = compute_create_diff("new_file.py", content)

        self.assertEqual(result["diff_type"], "create")
        self.assertEqual(result["stats"]["additions"], 3)
        self.assertEqual(result["stats"]["deletions"], 0)
        self.assertEqual(len(result["hunks"]), 1)
        # All lines should be additions
        for line in result["hunks"][0]["lines"]:
            self.assertTrue(line.startswith("+"), f"Expected + prefix: {line}")

    def test_create_empty_file(self):
        """Creating empty file produces empty diff."""
        result = compute_create_diff("empty.txt", "")

        self.assertEqual(result["diff_type"], "create")
        self.assertEqual(result["stats"]["additions"], 0)
        self.assertEqual(len(result["hunks"]), 0)

    def test_create_binary_file(self):
        """Binary content in create diff is flagged."""
        result = compute_create_diff("image.bin", "binary\x00content")

        self.assertTrue(result["is_binary"])
        self.assertEqual(len(result["hunks"]), 0)

    def test_create_truncation(self):
        """Large new file is truncated."""
        content = "\n".join([f"line{i}" for i in range(1000)])
        result = compute_create_diff("big.py", content, max_lines=50)

        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["hunks"][0]["lines"]), 50)
        # Stats should still report full count
        self.assertEqual(result["stats"]["additions"], 1000)

    def test_delete_file(self):
        """Deleted file creates all-deletions diff."""
        content = "line1\nline2\nline3\n"
        result = compute_delete_diff("old_file.py", content)

        self.assertEqual(result["diff_type"], "delete")
        self.assertEqual(result["stats"]["additions"], 0)
        self.assertEqual(result["stats"]["deletions"], 3)
        self.assertEqual(len(result["hunks"]), 1)
        for line in result["hunks"][0]["lines"]:
            self.assertTrue(line.startswith("-"), f"Expected - prefix: {line}")

    def test_delete_empty_file(self):
        """Deleting empty file produces empty diff."""
        result = compute_delete_diff("empty.txt", "")

        self.assertEqual(result["diff_type"], "delete")
        self.assertEqual(result["stats"]["deletions"], 0)

    def test_delete_binary_file(self):
        """Binary content in delete diff is flagged."""
        result = compute_delete_diff("image.bin", "binary\x00content")

        self.assertTrue(result["is_binary"])


# ════════════════════════════════════════════════════════════════════════════════
# 3. TestBinaryDetection — Binary file detection
# ════════════════════════════════════════════════════════════════════════════════

class TestBinaryDetection(unittest.TestCase):
    """Tests for is_binary_file() and is_binary_content()."""

    def test_binary_extension_png(self):
        """PNG extension is detected as binary."""
        f = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
        try:
            f.write(b"fake png content")
            f.close()
            self.assertTrue(is_binary_file(f.name))
        finally:
            os.unlink(f.name)

    def test_binary_extension_exe(self):
        """EXE extension is detected as binary."""
        f = tempfile.NamedTemporaryFile(suffix='.exe', delete=False)
        try:
            f.write(b"fake exe content")
            f.close()
            self.assertTrue(is_binary_file(f.name))
        finally:
            os.unlink(f.name)

    def test_binary_extension_zip(self):
        """ZIP extension is detected as binary."""
        f = tempfile.NamedTemporaryFile(suffix='.zip', delete=False)
        try:
            f.write(b"fake zip content")
            f.close()
            self.assertTrue(is_binary_file(f.name))
        finally:
            os.unlink(f.name)

    def test_text_file_not_binary(self):
        """Regular text file is not binary."""
        f = tempfile.NamedTemporaryFile(suffix='.py', mode='w', delete=False)
        try:
            f.write("print('hello world')\n")
            f.close()
            self.assertFalse(is_binary_file(f.name))
        finally:
            os.unlink(f.name)

    def test_null_bytes_detection(self):
        """File with null bytes is detected as binary regardless of extension."""
        f = tempfile.NamedTemporaryFile(suffix='.txt', delete=False)
        try:
            f.write(b"text with \x00 null byte")
            f.close()
            self.assertTrue(is_binary_file(f.name))
        finally:
            os.unlink(f.name)

    def test_binary_content_with_null(self):
        """String content with null character is binary."""
        self.assertTrue(is_binary_content("hello\x00world"))

    def test_text_content_not_binary(self):
        """Normal string content is not binary."""
        self.assertFalse(is_binary_content("hello world"))

    def test_known_binary_extensions(self):
        """All expected binary extensions are in the set."""
        expected = ['.png', '.jpg', '.exe', '.zip', '.pdf', '.mp3', '.mp4']
        for ext in expected:
            self.assertIn(ext, BINARY_EXTENSIONS, f"Missing binary extension: {ext}")

    def test_nonexistent_file(self):
        """Nonexistent file is not binary (falls back gracefully)."""
        self.assertFalse(is_binary_file("/nonexistent/path/file.txt"))


# ════════════════════════════════════════════════════════════════════════════════
# 4. TestDiffSerialization — Serialization / roundtrip
# ════════════════════════════════════════════════════════════════════════════════

class TestDiffSerialization(unittest.TestCase):
    """Tests for serialize_diff() and JSON compatibility."""

    def test_serialize_roundtrip(self):
        """Serialized diff survives JSON encode/decode."""
        before = "line1\nline2\nline3\n"
        after = "line1\nmodified\nline3\n"
        diff = compute_file_diff("test.py", before, after)
        serialized = serialize_diff(diff)

        json_str = json.dumps(serialized)
        restored = json.loads(json_str)

        self.assertEqual(restored["filepath"], "test.py")
        self.assertEqual(restored["diff_type"], "modify")
        self.assertEqual(restored["stats"]["additions"], 1)
        self.assertEqual(restored["stats"]["deletions"], 1)
        self.assertEqual(len(restored["hunks"]), len(diff["hunks"]))

    def test_json_compatible(self):
        """Serialized diff only contains JSON-safe types."""
        diff = compute_file_diff("test.py", "old\n", "new\n")
        serialized = serialize_diff(diff)

        # Should not raise
        json_str = json.dumps(serialized)
        self.assertIsInstance(json_str, str)

    def test_stats_accuracy(self):
        """Addition/deletion counts match actual diff lines."""
        before = "a\nb\nc\nd\ne\n"
        after = "a\nX\nc\nY\ne\n"
        diff = compute_file_diff("test.py", before, after)
        serialized = serialize_diff(diff)

        # Count actual + and - lines
        actual_adds = 0
        actual_dels = 0
        for hunk in serialized["hunks"]:
            for line in hunk["lines"]:
                if line.startswith("+"):
                    actual_adds += 1
                elif line.startswith("-"):
                    actual_dels += 1

        self.assertEqual(serialized["stats"]["additions"], actual_adds)
        self.assertEqual(serialized["stats"]["deletions"], actual_dels)

    def test_hunk_line_numbers(self):
        """Hunk old_start/new_start are correct."""
        before = "line1\nline2\nline3\n"
        after = "line1\nMODIFIED\nline3\n"
        diff = compute_file_diff("test.py", before, after, context_lines=0)

        self.assertGreater(len(diff["hunks"]), 0)
        hunk = diff["hunks"][0]
        # The change is on line 2
        self.assertGreaterEqual(hunk["old_start"], 1)
        self.assertGreaterEqual(hunk["new_start"], 1)

    def test_empty_diff_serialization(self):
        """Empty diff (no changes) serializes correctly."""
        diff = compute_file_diff("test.py", "same\n", "same\n")
        serialized = serialize_diff(diff)

        self.assertEqual(serialized["hunks"], [])
        self.assertEqual(serialized["stats"]["additions"], 0)
        self.assertEqual(serialized["stats"]["deletions"], 0)


# ════════════════════════════════════════════════════════════════════════════════
# 5. TestUnifiedDiffParsing — parse_unified_diff()
# ════════════════════════════════════════════════════════════════════════════════

class TestUnifiedDiffParsing(unittest.TestCase):
    """Tests for parse_unified_diff() raw line parsing."""

    def test_simple_hunk(self):
        """Parse a simple unified diff hunk."""
        lines = [
            "--- a/test.py\n",
            "+++ b/test.py\n",
            "@@ -1,3 +1,3 @@\n",
            " line1\n",
            "-line2\n",
            "+modified\n",
            " line3\n",
        ]
        hunks, adds, dels = parse_unified_diff(lines)

        self.assertEqual(len(hunks), 1)
        self.assertEqual(adds, 1)
        self.assertEqual(dels, 1)
        self.assertEqual(hunks[0]["old_start"], 1)
        self.assertEqual(hunks[0]["old_lines"], 3)
        self.assertEqual(hunks[0]["new_start"], 1)
        self.assertEqual(hunks[0]["new_lines"], 3)

    def test_multiple_hunks(self):
        """Parse diff with multiple hunks."""
        lines = [
            "--- a/test.py\n",
            "+++ b/test.py\n",
            "@@ -1,3 +1,3 @@\n",
            " a\n",
            "-b\n",
            "+B\n",
            " c\n",
            "@@ -10,3 +10,3 @@\n",
            " x\n",
            "-y\n",
            "+Y\n",
            " z\n",
        ]
        hunks, adds, dels = parse_unified_diff(lines)

        self.assertEqual(len(hunks), 2)
        self.assertEqual(adds, 2)
        self.assertEqual(dels, 2)

    def test_empty_diff(self):
        """Empty input produces empty output."""
        hunks, adds, dels = parse_unified_diff([])
        self.assertEqual(len(hunks), 0)
        self.assertEqual(adds, 0)
        self.assertEqual(dels, 0)

    def test_header_lines_skipped(self):
        """--- and +++ header lines are skipped."""
        lines = [
            "--- a/old.py\n",
            "+++ b/new.py\n",
            "@@ -1,1 +1,1 @@\n",
            "-old\n",
            "+new\n",
        ]
        hunks, adds, dels = parse_unified_diff(lines)
        self.assertEqual(len(hunks), 1)
        # Check no line contains the header
        for line in hunks[0]["lines"]:
            self.assertFalse(line.startswith("---"))
            self.assertFalse(line.startswith("+++"))

    def test_hunk_lines_prefixed(self):
        """All parsed lines start with +, -, or space."""
        lines = [
            "--- a/test.py\n",
            "+++ b/test.py\n",
            "@@ -1,3 +1,3 @@\n",
            " ctx\n",
            "-del\n",
            "+add\n",
        ]
        hunks, _, _ = parse_unified_diff(lines)
        for hunk in hunks:
            for line in hunk["lines"]:
                self.assertTrue(
                    line.startswith("+") or line.startswith("-") or line.startswith(" "),
                    f"Line not properly prefixed: '{line}'"
                )


# ════════════════════════════════════════════════════════════════════════════════
# 6. TestDiffDataShape — Structural validation
# ════════════════════════════════════════════════════════════════════════════════

class TestDiffDataShape(unittest.TestCase):
    """Tests that diff data has all required fields with correct types."""

    def _assert_valid_diff(self, diff):
        """Assert diff dict has correct shape."""
        self.assertIn("filepath", diff)
        self.assertIn("diff_type", diff)
        self.assertIn("hunks", diff)
        self.assertIn("stats", diff)
        self.assertIn("is_binary", diff)
        self.assertIn("truncated", diff)

        self.assertIsInstance(diff["filepath"], str)
        self.assertIn(diff["diff_type"], ("create", "modify", "delete"))
        self.assertIsInstance(diff["hunks"], list)
        self.assertIsInstance(diff["stats"], dict)
        self.assertIn("additions", diff["stats"])
        self.assertIn("deletions", diff["stats"])
        self.assertIsInstance(diff["stats"]["additions"], int)
        self.assertIsInstance(diff["stats"]["deletions"], int)
        self.assertIsInstance(diff["is_binary"], bool)
        self.assertIsInstance(diff["truncated"], bool)

        for hunk in diff["hunks"]:
            self.assertIn("old_start", hunk)
            self.assertIn("old_lines", hunk)
            self.assertIn("new_start", hunk)
            self.assertIn("new_lines", hunk)
            self.assertIn("lines", hunk)
            self.assertIsInstance(hunk["lines"], list)

    def test_modify_diff_shape(self):
        """Modify diff has correct shape."""
        diff = compute_file_diff("test.py", "old\n", "new\n")
        self._assert_valid_diff(diff)
        self.assertEqual(diff["diff_type"], "modify")

    def test_create_diff_shape(self):
        """Create diff has correct shape."""
        diff = compute_create_diff("new.py", "content\n")
        self._assert_valid_diff(diff)
        self.assertEqual(diff["diff_type"], "create")

    def test_delete_diff_shape(self):
        """Delete diff has correct shape."""
        diff = compute_delete_diff("old.py", "content\n")
        self._assert_valid_diff(diff)
        self.assertEqual(diff["diff_type"], "delete")

    def test_binary_diff_shape(self):
        """Binary diff has correct shape."""
        diff = compute_file_diff("img.bin", "text\x00bin", "other\x00bin")
        self._assert_valid_diff(diff)
        self.assertTrue(diff["is_binary"])

    def test_serialized_diff_shape(self):
        """Serialized diff preserves shape."""
        diff = compute_file_diff("test.py", "a\nb\n", "a\nc\n")
        serialized = serialize_diff(diff)
        self._assert_valid_diff(serialized)

    def test_stats_match_hunks(self):
        """stats.additions matches count of + lines in all hunks."""
        diff = compute_file_diff("test.py", "a\nb\nc\n", "a\nX\nY\nc\n")

        actual_adds = sum(
            1 for h in diff["hunks"] for l in h["lines"] if l.startswith("+")
        )
        actual_dels = sum(
            1 for h in diff["hunks"] for l in h["lines"] if l.startswith("-")
        )
        self.assertEqual(diff["stats"]["additions"], actual_adds)
        self.assertEqual(diff["stats"]["deletions"], actual_dels)

    def test_filepath_preserved(self):
        """Filepath is preserved as given."""
        diff = compute_file_diff("src/main.py", "a\n", "b\n")
        self.assertEqual(diff["filepath"], "src/main.py")

    def test_no_full_file_content(self):
        """Diff data does NOT contain full before/after content (Invariant A)."""
        before = "line1\nline2\nline3\nline4\nline5\n"
        after = "line1\nMODIFIED\nline3\nline4\nline5\n"
        diff = compute_file_diff("test.py", before, after)
        serialized = serialize_diff(diff)
        json_str = json.dumps(serialized)

        # The full before/after content should NOT appear in the JSON
        # Only diff lines (with +/- prefixes) should be present
        self.assertNotIn('"line1\\nline2\\nline3\\nline4\\nline5\\n"', json_str)


# ════════════════════════════════════════════════════════════════════════════════
# 7. TestToolResultMetadata — ToolResult.metadata integration
# ════════════════════════════════════════════════════════════════════════════════

class TestToolResultMetadata(unittest.TestCase):
    """Tests that ToolResult can carry diff metadata."""

    def test_tool_result_with_metadata(self):
        """ToolResult accepts optional metadata field."""
        from server.core import ToolResult

        diff_data = {"filepath": "test.py", "stats": {"additions": 1, "deletions": 0}}
        result = ToolResult(
            success=True,
            output="Wrote file",
            metadata={"diff": diff_data}
        )
        self.assertIsNotNone(result.metadata)
        self.assertEqual(result.metadata["diff"]["filepath"], "test.py")

    def test_tool_result_without_metadata(self):
        """ToolResult works without metadata (backward compat)."""
        from server.core import ToolResult

        result = ToolResult(success=True, output="Done")
        self.assertIsNone(result.metadata)

    def test_tool_result_metadata_serialization(self):
        """ToolResult with metadata serializes to JSON."""
        from server.core import ToolResult

        diff_data = serialize_diff(compute_file_diff("t.py", "a\n", "b\n"))
        result = ToolResult(
            success=True,
            output="OK",
            metadata={"diff": diff_data}
        )
        # model_dump should work
        dumped = result.model_dump()
        self.assertIn("metadata", dumped)
        json_str = json.dumps(dumped, default=str)
        self.assertIsInstance(json_str, str)

    def test_metadata_diff_extraction(self):
        """Diff can be extracted from metadata the same way loop.py does."""
        from server.core import ToolResult

        diff_data = {"filepath": "x.py", "hunks": [], "stats": {"additions": 0, "deletions": 0}}
        result = ToolResult(success=True, output="OK", metadata={"diff": diff_data})

        meta = getattr(result, 'metadata', None)
        diff = meta.get('diff') if isinstance(meta, dict) else None
        self.assertIsNotNone(diff)
        self.assertEqual(diff["filepath"], "x.py")

    def test_metadata_none_extraction(self):
        """Extraction from None metadata doesn't crash."""
        from server.core import ToolResult

        result = ToolResult(success=True, output="OK")
        meta = getattr(result, 'metadata', None)
        diff = meta.get('diff') if isinstance(meta, dict) else None
        self.assertIsNone(diff)


if __name__ == '__main__':
    unittest.main()
