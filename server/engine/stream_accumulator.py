"""
Streaming Accumulator
=====================
Provider-agnostic streaming content accumulator for stop persistence.

Captures ALL streamed content (text, thoughts, tools) for ANY LLM provider
during streaming, enabling handle_stop() to persist partial responses when the
user presses Stop.

Problem solved: The old XAI-only snapshot only worked for Grok. Gemini,
DeepSeek, OpenAI, and Claude had no snapshot mechanism, causing all content
to vanish on Stop. This accumulator lives at the SSE layer, so every provider
benefits automatically.

Extracted from server.engine.routes in Phase A2 Step 1.
routes.py imports all three functions back with identical names.

Public API:
    update_streaming_accumulator(session_id, content_parts) -> None
    get_streaming_accumulator(session_id) -> Optional[list]
    clear_streaming_accumulator(session_id) -> None
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

_STREAMING_ACCUMULATORS: Dict[str, List[Dict[str, Any]]] = {}
_ACCUMULATOR_LOCK = threading.RLock()


def update_streaming_accumulator(session_id: str, content_parts: List[Dict[str, Any]]) -> None:
    """
    Thread-safe update of streaming content for a session.

    Called by sse_sender() on each delta/thought/tool_use event.
    The accumulator stores the FULL content-parts array, not diffs.
    """
    if not session_id:
        return
    with _ACCUMULATOR_LOCK:
        _STREAMING_ACCUMULATORS[str(session_id)] = list(content_parts)


def get_streaming_accumulator(session_id: str) -> Optional[List[Dict[str, Any]]]:
    """
    Get accumulated streaming content for stop persistence.

    Called by handle_stop() to retrieve partial response for saving.
    Returns a copy to prevent mutation issues.
    """
    if not session_id:
        return None
    with _ACCUMULATOR_LOCK:
        parts = _STREAMING_ACCUMULATORS.get(str(session_id))
        return list(parts) if parts else None


def clear_streaming_accumulator(session_id: str) -> None:
    """
    Clear accumulator after successful persist or normal completion.

    Called after:
    - Normal response completion (in _handle_chat_async)
    - Successful stop persistence (in handle_stop)
    """
    if not session_id:
        return
    with _ACCUMULATOR_LOCK:
        _STREAMING_ACCUMULATORS.pop(str(session_id), None)
