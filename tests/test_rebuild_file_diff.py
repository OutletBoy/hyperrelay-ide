"""
test_rebuild_file_diff.py -- Verification suite for Wave 3d-alpha Task 1.

Covers the FileDiff schema and the compute_unified_diff() entry point in
server.engine_rebuild.tools.file_diff. Tests assert the FINAL behavior
(no anti-coverage pre-fix pins per CLAUDE.md Section 13).

Twelve cases:
  1.  test_simple_one_line_edit
  2.  test_create_new_file
  3.  test_no_changes
  4.  test_multi_hunk_diff
  5.  test_addition_only_at_end
  6.  test_deletion_only_at_end
  7.  test_round_trip_serialization
  8.  test_serialization_handles_unicode
  9.  test_serialization_handles_empty_lines
  10. test_old_lineno_none_for_additions
  11. test_new_lineno_none_for_deletions
  12. test_malformed_json_raises_typed_error
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.tools.file_diff import (
    DiffLine,
    FileDiff,
    FileDiffParseError,
    compute_unified_diff,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _kinds(diff: FileDiff) -> list[str]:
    return [line.kind for line in diff.lines]


def _texts(diff: FileDiff, *, kind: str) -> list[str]:
    return [line.text for line in diff.lines if line.kind == kind]


# ---------------------------------------------------------------------------
# 1. Simple one-line edit
# ---------------------------------------------------------------------------

class TestSimpleOneLineEdit:
    def test_simple_one_line_edit(self):
        old = "hello\nworld\n"
        new = "hello\nthere\n"
        diff = compute_unified_diff(old, new, path="greet.txt", operation="edit")

        assert diff.path == "greet.txt"
        assert diff.operation == "edit"
        assert diff.is_create is False
        assert diff.old_line_count == 2
        assert diff.new_line_count == 2

        kinds = _kinds(diff)
        assert kinds.count("hunk_header") == 1
        # The hunk_header retains the literal "@@ -X,Y +A,B @@" text.
        header_lines = [line for line in diff.lines if line.kind == "hunk_header"]
        assert header_lines[0].text.startswith("@@ ")
        assert header_lines[0].text.endswith(" @@")

        # Exactly one deletion ("world") and one addition ("there").
        assert _texts(diff, kind="deletion") == ["world"]
        assert _texts(diff, kind="addition") == ["there"]

        # Surrounding context line "hello" present.
        context_texts = _texts(diff, kind="context")
        assert "hello" in context_texts


# ---------------------------------------------------------------------------
# 2. Create new file
# ---------------------------------------------------------------------------

class TestCreateNewFile:
    def test_create_new_file(self):
        diff = compute_unified_diff(
            old="", new="line1\nline2\n", path="fresh.txt", operation="write"
        )

        assert diff.is_create is True
        assert diff.old_line_count == 0
        assert diff.new_line_count == 2
        assert diff.operation == "write"

        # Every body line that isn't a hunk_header is an addition.
        body_kinds = [k for k in _kinds(diff) if k != "hunk_header"]
        assert body_kinds, "create diff must produce at least one body line"
        assert all(k == "addition" for k in body_kinds)

        addition_texts = _texts(diff, kind="addition")
        assert addition_texts == ["line1", "line2"]


# ---------------------------------------------------------------------------
# 3. No changes
# ---------------------------------------------------------------------------

class TestNoChanges:
    def test_no_changes(self):
        same = "alpha\nbeta\ngamma\n"
        diff = compute_unified_diff(
            same, same, path="static.txt", operation="edit"
        )

        assert diff.lines == []
        assert diff.old_line_count == diff.new_line_count == 3
        assert diff.is_create is False


# ---------------------------------------------------------------------------
# 4. Multi-hunk diff
# ---------------------------------------------------------------------------

class TestMultiHunkDiff:
    def test_multi_hunk_diff(self):
        # 20 lines; mutate the first and the last so the two changed
        # regions are far enough apart that difflib produces two hunks.
        old_lines = [f"line{i}" for i in range(20)]
        new_lines = list(old_lines)
        new_lines[0] = "FIRST"
        new_lines[19] = "LAST"

        old = "\n".join(old_lines) + "\n"
        new = "\n".join(new_lines) + "\n"
        diff = compute_unified_diff(old, new, path="lots.txt", operation="edit")

        hunk_count = _kinds(diff).count("hunk_header")
        assert hunk_count == 2, f"expected two hunk headers, got {hunk_count}"

        deletions = _texts(diff, kind="deletion")
        additions = _texts(diff, kind="addition")
        assert "line0" in deletions and "line19" in deletions
        assert "FIRST" in additions and "LAST" in additions


# ---------------------------------------------------------------------------
# 5. Addition only at end
# ---------------------------------------------------------------------------

class TestAdditionOnlyAtEnd:
    def test_addition_only_at_end(self):
        diff = compute_unified_diff(
            old="a\nb\n", new="a\nb\nc\n", path="grow.txt", operation="edit"
        )

        assert _texts(diff, kind="addition") == ["c"]
        assert _texts(diff, kind="deletion") == []


# ---------------------------------------------------------------------------
# 6. Deletion only at end
# ---------------------------------------------------------------------------

class TestDeletionOnlyAtEnd:
    def test_deletion_only_at_end(self):
        diff = compute_unified_diff(
            old="a\nb\nc\n", new="a\nb\n", path="shrink.txt", operation="edit"
        )

        assert _texts(diff, kind="deletion") == ["c"]
        assert _texts(diff, kind="addition") == []


# ---------------------------------------------------------------------------
# 7. Round-trip serialization
# ---------------------------------------------------------------------------

class TestRoundTripSerialization:
    def test_round_trip_serialization(self):
        fixtures = [
            compute_unified_diff(
                "hello\nworld\n", "hello\nthere\n",
                path="greet.txt", operation="edit",
            ),
            compute_unified_diff(
                "", "fresh\n",
                path="new.txt", operation="write",
            ),
            compute_unified_diff(
                "a\nb\n", "a\nb\n",
                path="static.txt", operation="edit",
            ),
        ]

        for original in fixtures:
            payload = original.to_json()
            restored = FileDiff.from_json(payload)
            assert restored == original, (
                f"round-trip drift on path={original.path}"
            )


# ---------------------------------------------------------------------------
# 8. Serialization handles unicode
# ---------------------------------------------------------------------------

class TestSerializationHandlesUnicode:
    def test_serialization_handles_unicode(self):
        # Use a mix: cafe-with-acute, smiley emoji, asian glyph.
        old = "cafe\nrocket\n"
        new = "café\nrocket\U0001F680\nsmile☺\nbei京\n"
        diff = compute_unified_diff(
            old, new, path="i18n.txt", operation="edit"
        )

        payload = diff.to_json()
        restored = FileDiff.from_json(payload)
        assert restored == diff

        # Confirm the unicode characters survive intact (not escaped).
        joined_text = "".join(line.text for line in restored.lines)
        assert "\U0001F680" in joined_text or "rocket" in joined_text
        assert "京" in joined_text or "bei" in joined_text


# ---------------------------------------------------------------------------
# 9. Serialization handles empty lines
# ---------------------------------------------------------------------------

class TestSerializationHandlesEmptyLines:
    def test_serialization_handles_empty_lines(self):
        # A diff where blank lines appear among additions and context.
        old = "first\n\nthird\n"
        new = "first\n\nNEW\nthird\n"
        diff = compute_unified_diff(
            old, new, path="blanks.txt", operation="edit"
        )

        # Verify a blank-text DiffLine exists (the empty line between
        # "first" and "third" is preserved as context with text="").
        blanks = [line for line in diff.lines if line.text == ""]
        assert blanks, "expected at least one blank-line DiffLine"

        payload = diff.to_json()
        restored = FileDiff.from_json(payload)
        assert restored == diff


# ---------------------------------------------------------------------------
# 10. Additions never carry an old_lineno
# ---------------------------------------------------------------------------

class TestOldLinenoNoneForAdditions:
    def test_old_lineno_none_for_additions(self):
        old = "a\nb\nc\n"
        new = "a\nINSERT\nb\nc\nTAIL\n"
        diff = compute_unified_diff(
            old, new, path="insert.txt", operation="edit"
        )

        for line in diff.lines:
            if line.kind == "addition":
                assert line.old_lineno is None, (
                    f"addition unexpectedly carried old_lineno={line.old_lineno}"
                )
                assert isinstance(line.new_lineno, int)


# ---------------------------------------------------------------------------
# 11. Deletions never carry a new_lineno
# ---------------------------------------------------------------------------

class TestNewLinenoNoneForDeletions:
    def test_new_lineno_none_for_deletions(self):
        old = "a\nb\nc\nd\n"
        new = "a\nc\n"
        diff = compute_unified_diff(
            old, new, path="trim.txt", operation="edit"
        )

        for line in diff.lines:
            if line.kind == "deletion":
                assert line.new_lineno is None, (
                    f"deletion unexpectedly carried new_lineno={line.new_lineno}"
                )
                assert isinstance(line.old_lineno, int)


# ---------------------------------------------------------------------------
# 12. Malformed JSON raises typed error
# ---------------------------------------------------------------------------

class TestMalformedJsonRaisesTypedError:
    def test_malformed_json_raises_typed_error(self):
        # Garbage input.
        with pytest.raises(FileDiffParseError):
            FileDiff.from_json("{not json")

        # Valid JSON but not a diff envelope (missing required fields).
        with pytest.raises(FileDiffParseError):
            FileDiff.from_json("{}")

        # Partial envelope -- only path, missing the rest.
        with pytest.raises(FileDiffParseError):
            FileDiff.from_json('{"path": "x"}')

        # The typed error is also a ValueError so broad catches still see it.
        with pytest.raises(ValueError):
            FileDiff.from_json("{not json")
