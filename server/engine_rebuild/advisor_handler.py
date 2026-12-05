"""
Advisor block detection and extraction for Anthropic server-initiated tool use.

Anthropic's API emits `server_tool_use` blocks (name='advisor') containing
guidance from the model's advisor system, paired with `advisor_tool_result`
blocks carrying the advisor's response. This module provides typed wrappers
and pure extraction functions so the streaming pipeline can handle these
blocks through structured types rather than raw dict inspection.

Other providers do not emit advisor blocks -- detection functions simply
return False for non-matching input.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


_SERVER_TOOL_USE_TYPE = "server_tool_use"
_ADVISOR_RESULT_TYPE = "advisor_tool_result"
_ADVISOR_CONTENT_TYPE = "advisor_result"
_ADVISOR_NAME = "advisor"


@dataclass(frozen=True)
class AdvisorToolUse:
    """Parsed representation of a server_tool_use block with name='advisor'."""

    id: str
    input: dict[str, Any]


@dataclass(frozen=True)
class AdvisorToolResult:
    """Parsed representation of an advisor_tool_result block."""

    tool_use_id: str
    content: str


def is_advisor_block(block: Any) -> bool:
    """Check whether a block is an advisor server_tool_use or advisor_tool_result.

    Safe on arbitrary input -- returns False for non-dict, missing keys,
    or blocks belonging to other server tools.
    """
    if not isinstance(block, dict):
        return False

    block_type = block.get("type")

    if block_type == _SERVER_TOOL_USE_TYPE:
        return block.get("name") == _ADVISOR_NAME

    if block_type == _ADVISOR_RESULT_TYPE:
        return True

    return False


def parse_advisor_tool_use(block: Any) -> AdvisorToolUse | None:
    """Attempt to parse a raw dict into an AdvisorToolUse.

    Returns None if the block is not a server_tool_use with name='advisor'
    or lacks the required fields.
    """
    if not isinstance(block, dict):
        return None

    if block.get("type") != _SERVER_TOOL_USE_TYPE:
        return None

    if block.get("name") != _ADVISOR_NAME:
        return None

    block_id = block.get("id")
    if not isinstance(block_id, str):
        return None

    raw_input = block.get("input")
    if not isinstance(raw_input, dict):
        raw_input = {}

    return AdvisorToolUse(id=block_id, input=raw_input)


def extract_advisor_result(block: Any) -> str | None:
    """Extract text content from an advisor_tool_result block.

    Handles three content shapes defensively:
      - Object with type='advisor_result' and a 'text' field (canonical API shape)
      - Plain string (forward-compatible fallback)
      - List of content objects (concatenates text parts)

    Returns None if the block is not an advisor result, the content is
    encrypted/redacted, an error occurred, or no text is extractable.
    """
    if not isinstance(block, dict):
        return None

    if block.get("type") != _ADVISOR_RESULT_TYPE:
        return None

    content = block.get("content")

    if content is None:
        return None

    # Plain string -- return directly
    if isinstance(content, str):
        return content if content else None

    # Single content object (canonical Anthropic shape)
    if isinstance(content, dict):
        return _extract_text_from_content_object(content)

    # List of content objects -- concatenate text parts
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = _extract_text_from_content_object(item)
                if text:
                    parts.append(text)
            elif isinstance(item, str) and item:
                parts.append(item)
        return "\n".join(parts) if parts else None

    return None


def _extract_text_from_content_object(obj: dict[str, Any]) -> str | None:
    """Pull text from a single content object, if it carries readable text.

    Requires the object's 'type' field to equal the canonical advisor content
    type (_ADVISOR_CONTENT_TYPE). Any other type value -- including unknown
    future variants carrying a 'text' field -- returns None. This conservative
    allowlist posture means a new legitimate variant must be added explicitly
    via a deliberate code change, rather than being silently absorbed.
    """
    if obj.get("type") != _ADVISOR_CONTENT_TYPE:
        return None
    text = obj.get("text")
    if isinstance(text, str) and text:
        return text
    return None
