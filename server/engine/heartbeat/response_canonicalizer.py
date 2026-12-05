"""Heartbeat response canonicalization.

Normalizes heartbeat completion responses before chat persistence:
- Collapses adjacent text parts into one
- Deduplicates repeated HEARTBEAT_OK sentinels
- Strips trailing completion chatter after the terminal signal

Used by handle_stop() when stop_reason == "heartbeat_ok" and the beat
performed real tool work (i.e. NOT a silent noop).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional


# Matches standalone HEARTBEAT_OK on a line (with optional prefix like "- " or "Status: ")
# BUG-HB-15 FIX: Also matches markdown-formatted variants like **HEARTBEAT_OK**, *HEARTBEAT_OK*
_HEARTBEAT_OK_LINE_RE = re.compile(
    r"^(?:[-*]\s*)?(?:.*:\s*)?[*_]{0,3}HEARTBEAT_OK[*_]{0,3}\s*$", re.MULTILINE
)


def canonicalize_heartbeat_response(
    content_parts: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Canonicalize a heartbeat work-beat response for chat persistence.

    1. Collapse adjacent ``type: text`` parts into a single text part.
    2. If the merged text contains multiple ``HEARTBEAT_OK`` lines, keep only
       the first occurrence and strip everything after it.
    3. Remove empty text parts.

    Non-text parts (tool_use, tool_result, thought) are passed through
    unchanged and in order.

    Args:
        content_parts: Raw content-part list from the streaming accumulator.

    Returns:
        Canonicalized content-part list, safe for chat JSON persistence.
    """
    if not content_parts:
        return []

    result: List[Dict[str, Any]] = []
    text_buffer: List[str] = []

    def _flush_text() -> None:
        """Merge buffered text fragments and append a single text part."""
        if not text_buffer:
            return
        merged = "\n".join(text_buffer).strip()
        if not merged:
            text_buffer.clear()
            return
        merged = _deduplicate_heartbeat_ok(merged)
        result.append({"type": "text", "text": merged})
        text_buffer.clear()

    for part in content_parts:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            text = part.get("text", "")
            if text:
                text_buffer.append(text)
        else:
            # Non-text part — flush any pending text first, then pass through
            _flush_text()
            result.append(part)

    # Flush any trailing text
    _flush_text()

    return result


def _deduplicate_heartbeat_ok(text: str) -> str:
    """Keep only the first HEARTBEAT_OK occurrence and trim trailing noise.

    If the text contains multiple HEARTBEAT_OK lines (e.g. from
    auto-continuation repeating the completion), keep everything up to
    and including the first HEARTBEAT_OK line. Anything after the first
    occurrence is stripped.

    Also handles the ``HEARTBEAT_OKHEARTBEAT_OK`` concatenation artifact
    where the sentinel was emitted twice without a newline separator.
    """
    # Fix concatenated sentinels: "HEARTBEAT_OKHEARTBEAT_OK" → "HEARTBEAT_OK"
    text = text.replace("HEARTBEAT_OKHEARTBEAT_OK", "HEARTBEAT_OK")

    # Find all HEARTBEAT_OK line positions
    matches = list(_HEARTBEAT_OK_LINE_RE.finditer(text))
    if len(matches) <= 1:
        return text

    # Keep everything up to and including the first match
    first_end = matches[0].end()
    truncated = text[:first_end].rstrip()
    return truncated
