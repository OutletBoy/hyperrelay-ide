"""Heartbeat handoff detection and execution helpers.

When a heartbeat beat triggers a relay handoff, the agentic loop in routes.py
normally executes it within the same handle_chat() generator.  These helpers
provide defense-in-depth: after a beat completes, check whether the handoff
target actually responded, and if not, fire a follow-up handle_chat() call.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from server.core.locks import FileLockManager

logger = logging.getLogger(__name__)


def check_for_pending_handoff(chat_file_path: str) -> Optional[Dict[str, str]]:
    """Read chat JSON and check if the last relay handoff target responded.

    Returns a dict with handoff target info if a follow-up is needed,
    or None if the handoff completed or no handoff occurred.

    Args:
        chat_file_path: Absolute path to the chat JSON file.
    """
    chat_path = Path(chat_file_path)
    if not chat_path.exists():
        return None

    try:
        with FileLockManager.lock(str(chat_path)):
            history = json.loads(chat_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("[Heartbeat Handoff] Failed to read chat file: %s", exc)
        return None

    if not isinstance(history, list):
        return None

    # Find the LAST relay "executed" event (scanning backwards)
    last_handoff_idx = None
    last_handoff: Optional[Dict[str, Any]] = None
    for i in range(len(history) - 1, -1, -1):
        msg = history[i]
        if (
            isinstance(msg, dict)
            and msg.get("system_event") == "relay"
            and msg.get("relay_action") == "executed"
        ):
            last_handoff_idx = i
            last_handoff = msg
            break

    if last_handoff is None or last_handoff_idx is None:
        return None

    target_agent_id = last_handoff.get("to_agent_id")
    target_agent_name = last_handoff.get("to_agent", "Unknown")
    from_agent_name = last_handoff.get("from_agent", "Unknown")

    if not target_agent_id:
        return None

    # Check if there's an assistant message from the target agent AFTER the
    # relay event.  If so, the handoff already completed — no follow-up.
    for msg in history[last_handoff_idx + 1:]:
        if (
            isinstance(msg, dict)
            and msg.get("role") == "assistant"
            and msg.get("agent_id") == target_agent_id
        ):
            return None

    # Handoff was executed but target never responded — follow-up needed
    return {
        "to_agent_id": target_agent_id,
        "to_agent_name": target_agent_name,
        "from_agent_name": from_agent_name,
        "to_slug": last_handoff.get("to_slug", ""),
    }


def _parse_sse_event_name(sse_chunk: str) -> str:
    """Extract the event name from an SSE chunk for logging/routing."""
    for line in str(sse_chunk or "").splitlines():
        if line.startswith("event:"):
            return line.split(":", 1)[1].strip() or "message"
    return "message"


def execute_handoff_beat(
    *,
    handoff_info: Dict[str, str],
    chat_file: str,
    project_root: str,
    relay_dir: str,
    chats_dir: str,
    route_handler_factory: Callable,
    session_id: str,
    max_duration_seconds: int = 300,
    heartbeat_owner_agent_id: Optional[str] = None,
    event_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> bool:
    """Fire a follow-up handle_chat() for the handoff target agent.

    This is a defense-in-depth mechanism — normally the handoff executes
    within the same handle_chat() generator during the beat.  This function
    only fires if the target agent didn't respond (detected by
    check_for_pending_handoff).

    BUG-HB-2 FIX: SSE events are now logged and forwarded through the
    optional event_callback so the heartbeat system has visibility into
    what the defense-in-depth handler is doing.  The handler's internal
    sse_sender still emits events through the broker for frontend delivery.

    Returns True if the handoff beat completed, False on error.
    """
    target_agent_id = handoff_info["to_agent_id"]
    from_agent = handoff_info.get("from_agent_name", "previous agent")

    logger.info(
        "[Heartbeat Handoff] Executing follow-up for %s (from %s): session=%s",
        target_agent_id, from_agent, session_id,
    )

    handler = route_handler_factory(
        project_root=project_root,
        relay_dir=relay_dir,
        chats_dir=chats_dir,
    )

    request_data = {
        "message": (
            f"You were handed off from {from_agent} during a heartbeat check. "
            "Review the previous conversation and the HEARTBEAT.md checklist. "
            "Complete any tasks assigned to you, then respond."
        ),
        "chat": chat_file,
        "agent_id": target_agent_id,
        "auto_approve": True,
        "interaction_mode": "heartbeat",
        "includeTree": True,
        "relayEnabled": True,
        "_heartbeat_injected_message": True,
        "_heartbeat_agent_id": heartbeat_owner_agent_id,
        "_heartbeat_stream_context": {
            "stream_source": "heartbeat_handoff",
            "heartbeat_runtime_session_id": session_id,
            "heartbeat_chat_file": chat_file,
        },
    }

    beat_start = time.monotonic()
    _sse_event_counts: Dict[str, int] = {}
    try:
        chat_stream = handler.handle_chat(request_data)
        try:
            for _sse_chunk in chat_stream:
                # BUG-HB-2 FIX: Track SSE events instead of silently consuming
                _evt_name = _parse_sse_event_name(_sse_chunk)
                _sse_event_counts[_evt_name] = _sse_event_counts.get(_evt_name, 0) + 1

                # Forward significant events through heartbeat emitter
                if event_callback and _evt_name in (
                    "agent_done", "handoff", "agent_change", "error", "warning",
                ):
                    try:
                        event_callback("heartbeat_handoff_sse", {
                            "event": _evt_name,
                            "target_agent_id": target_agent_id,
                            "session_id": session_id,
                        })
                    except Exception:
                        pass

                # Safety cap — don't let the handoff run forever
                if time.monotonic() - beat_start >= max_duration_seconds:
                    logger.warning(
                        "[Heartbeat Handoff] Duration cap reached (%ds) for %s",
                        max_duration_seconds, target_agent_id,
                    )
                    break
        finally:
            try:
                chat_stream.close()
            except Exception:
                pass

        elapsed = time.monotonic() - beat_start
        logger.info(
            "[Heartbeat Handoff] Follow-up for %s completed (%.1fs): "
            "session=%s, sse_events=%s",
            target_agent_id, elapsed, session_id, dict(_sse_event_counts),
        )
        return True
    except Exception as exc:
        logger.error(
            "[Heartbeat Handoff] Follow-up failed for %s: %s",
            target_agent_id, exc, exc_info=True,
        )
        return False
