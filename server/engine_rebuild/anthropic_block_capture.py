"""
Rebuild Engine -- Anthropic content-block capture (opus55bridge-e, plan D9)
===========================================================================
Keeps each content block of an Anthropic reply as the provider sent it, in
stream order, so the tool loop can send the assistant turn back unmodified.

The provider's contract (build-with-claude/thinking, fetched 2026-09-23):
within a tool-use turn every ``thinking`` block goes back "complete and
unmodified" with its ``signature``, ``redacted_thinking`` blocks go back with
their opaque ``data``, and the blocks of that assistant message cannot be
rearranged, edited or partially dropped. A thinking block streams as a start,
``thinking_delta`` events (empty under ``display: "omitted"``), ONE
``signature_delta`` just before its stop; a redacted block carries its
``data`` on the start event.

Capture is independent of display. ``anthropic_stream`` decides what the UI
shows (ThinkingDelta, ProgressDelta, or nothing); this module keeps every
block whatever was shown, so what the UI shows never decides what is sent
back. Only the fields the vendor documents per block type are kept.
"""

from __future__ import annotations

import json
from typing import Any

from server.engine_rebuild.stream_events import ContentBlockCaptured

__all__ = ["capture_start", "capture_delta", "capture_stop"]

#: Tool-call block types. Their input streams as JSON fragments.
_TOOL_TYPES = frozenset({"tool_use", "server_tool_use"})

#: Open blocks keyed by content-block index. ``None`` means "capture nothing"
#: (a direct caller of the bridge's event parser that passed no state).
_State = dict[int, dict[str, Any]]


def capture_start(captures: _State | None, idx: int, cb: Any) -> None:
    """Open capture state for the block starting at *idx* (content_block_start)."""
    if captures is None:
        return
    btype = getattr(cb, "type", None)
    if btype == "thinking":
        captures[idx] = {"type": "thinking",
                         "thinking": [str(getattr(cb, "thinking", "") or "")],
                         "signature": str(getattr(cb, "signature", "") or "")}
    elif btype == "redacted_thinking":
        captures[idx] = {"type": "redacted_thinking", "data": getattr(cb, "data", "")}
    elif btype == "text":
        captures[idx] = {"type": "text", "text": [str(getattr(cb, "text", "") or "")]}
    elif btype in _TOOL_TYPES:
        captures[idx] = {"type": btype, "id": cb.id, "name": cb.name, "input": []}
    # Any other block type (tool results, fallback markers) is not captured.


def capture_delta(captures: _State | None, idx: int, delta: Any) -> None:
    """Fold one content_block_delta into the open block at *idx*."""
    state = captures.get(idx) if captures is not None else None
    if state is None:
        return
    dtype = getattr(delta, "type", None)
    if dtype == "thinking_delta" and state["type"] == "thinking":
        state["thinking"].append(delta.thinking or "")
    elif dtype == "signature_delta" and state["type"] == "thinking":
        # The vendor sends one signature per block; it is opaque, kept as is.
        state["signature"] = delta.signature
    elif dtype == "text_delta" and state["type"] == "text":
        state["text"].append(delta.text or "")
    elif dtype == "input_json_delta" and state["type"] in _TOOL_TYPES:
        state["input"].append(delta.partial_json or "")


def capture_stop(captures: _State | None, idx: int) -> ContentBlockCaptured | None:
    """Close the block at *idx* and return it as the provider's wire shape."""
    state = captures.pop(idx, None) if captures is not None else None
    if state is None:
        return None
    btype = state["type"]
    if btype == "thinking":
        block = {"type": "thinking", "thinking": "".join(state["thinking"]),
                 "signature": state["signature"]}
    elif btype == "redacted_thinking":
        block = {"type": "redacted_thinking", "data": state["data"]}
    elif btype == "text":
        block = {"type": "text", "text": "".join(state["text"])}
    else:
        block = {"type": btype, "id": state["id"], "name": state["name"],
                 "input": _parse_input("".join(state["input"]))}
    return ContentBlockCaptured(index=idx, block=block)


def _parse_input(raw: str) -> dict[str, Any]:
    """Tool input from its JSON fragments; ``{}`` when absent or unparseable.

    Quiet on purpose: the bridge's own tool-call parse of the same fragments
    already warns once, and the tool loop sends the input of the tool call it
    dispatched, not this copy.
    """
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
