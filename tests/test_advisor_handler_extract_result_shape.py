"""
Tests for extract_advisor_result -- type-allowlist enforcement (SB-3.48 / F2).

These tests verify that _extract_text_from_content_object now requires
obj.get("type") == "advisor_result" before extracting text. Any other type
value -- including hypothetical future Anthropic variants carrying a 'text'
field -- must be rejected silently (return None), surfacing no text to the
model as if it were curated advisor output.

The 7-test corpus covers:
  1. Canonical happy path (type matches, text present)
  2. Hypothetical future error variant (type present but wrong -- rejected)
  3. Redacted-thinking variant explicitly named in V2 audit (must not extract)
  4. Missing type field (fail-closed)
  5. Empty text (pre-existing empty-string gate preserved)
  6. Missing text field (pre-existing missing-key gate preserved)
  7. List branch: first item type-matches; second item type-mismatches and
     must be silently skipped (allowlist applies per-item, not at the top level)
"""

import pytest

from server.engine_rebuild.advisor_handler import extract_advisor_result


def _wrap(content):
    """Wrap a content value inside a minimal advisor_tool_result block."""
    return {"type": "advisor_tool_result", "content": content}


class TestExtractAdvisorResult:

    def test_canonical_type_match_returns_text(self):
        """Happy path: content object with type='advisor_result' and text present."""
        block = _wrap({"type": "advisor_result", "text": "actual advisor output"})
        result = extract_advisor_result(block)
        assert result == "actual advisor output"

    def test_hypothetical_error_variant_is_rejected(self):
        """F2 fix: a future variant with a different type carrying text must not extract.

        An object shaped like {type: "advisor_error", text: "..."} would previously
        have been silently extracted by the old forward-compat measure. The type
        allowlist gate now rejects it and returns None.
        """
        block = _wrap({"type": "advisor_error", "text": "internal error state"})
        result = extract_advisor_result(block)
        assert result is None

    def test_redacted_thinking_variant_is_rejected(self):
        """V2 audit-named variant: redacted_thinking must never be extracted.

        This is the specific variant flagged in the Cluster 5 V2 F2 finding.
        Even though the block carries a 'text' field, the type does not match
        the advisor_result allowlist and must be rejected.
        """
        block = _wrap({"type": "redacted_thinking", "text": "redacted blob"})
        result = extract_advisor_result(block)
        assert result is None

    def test_missing_type_field_is_rejected(self):
        """Fail-closed: a content object with no 'type' key returns None.

        obj.get("type") returns None, which != "advisor_result", so the gate
        rejects it without inspecting the text field.
        """
        block = _wrap({"text": "no type field"})
        result = extract_advisor_result(block)
        assert result is None

    def test_empty_text_returns_none(self):
        """Pre-existing empty-string guard preserved: type matches but text is empty."""
        block = _wrap({"type": "advisor_result", "text": ""})
        result = extract_advisor_result(block)
        assert result is None

    def test_missing_text_field_returns_none(self):
        """Pre-existing missing-key guard preserved: type matches but 'text' absent."""
        block = _wrap({"type": "advisor_result"})
        result = extract_advisor_result(block)
        assert result is None

    def test_list_branch_filters_mismatched_type_per_item(self):
        """List branch: each item is independently type-gated via the inner helper.

        The first item has type='advisor_result' and extracts normally.
        The second item has type='advisor_error' and is silently skipped --
        its text must NOT appear in the joined output.
        The list branch's existing 'if text: parts.append(text)' filter absorbs
        the None return from the type-mismatched item, so no None leaks into
        the join.
        """
        block = _wrap([
            {"type": "advisor_result", "text": "first"},
            {"type": "advisor_error", "text": "MUST NOT LEAK"},
        ])
        result = extract_advisor_result(block)
        assert result == "first"
        assert "MUST NOT LEAK" not in (result or "")
