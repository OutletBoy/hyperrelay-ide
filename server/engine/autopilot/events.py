"""
T9.0 Autopilot — SSE Event Emitter
=====================================
Broadcasts autopilot state changes to all connected SSE subscribers
via the StreamBroker singleton.

Events:
    autopilot_task_update   — Task status changed (any transition)
    autopilot_review_ready  — Task entered REVIEW status (human action needed)
    autopilot_merged        — Task merged into main
    autopilot_rejected      — Task rejected by human
    autopilot_error         — Task failed or error occurred

Created: T9.0 Phase B.1 — 2026-03-21
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional


def _get_broker():
    """Lazy import to avoid circular dependency at module load time."""
    from server.engine.stream_broker import StreamBroker
    return StreamBroker.get_instance()


def emit_task_update(
    task_id: str,
    status: str,
    *,
    title: str = "",
    branch: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Broadcast a generic task status change."""
    payload: Dict[str, Any] = {
        "task_id": task_id,
        "status": status,
        "title": title,
        "branch": branch,
        "timestamp": time.time(),
    }
    if extra:
        payload.update(extra)

    try:
        broker = _get_broker()
        broker.broadcast_event("autopilot_task_update", payload)
    except Exception as e:
        print(f"⚠️ [Autopilot] SSE broadcast failed (non-fatal): {e}")


def emit_review_ready(
    task_id: str,
    title: str = "",
    branch: str = "",
    files_changed: int = 0,
) -> None:
    """Broadcast that a task is ready for human review (Invariant D).

    This triggers a notification badge + toast in the frontend.
    """
    payload = {
        "task_id": task_id,
        "title": title,
        "branch": branch,
        "files_changed": files_changed,
        "timestamp": time.time(),
    }

    try:
        broker = _get_broker()
        broker.broadcast_event("autopilot_review_ready", payload)
    except Exception as e:
        print(f"⚠️ [Autopilot] SSE review_ready broadcast failed (non-fatal): {e}")


def emit_merged(task_id: str, title: str = "", sha: str = "") -> None:
    """Broadcast that a task was merged into main."""
    payload = {
        "task_id": task_id,
        "title": title,
        "merge_sha": sha,
        "timestamp": time.time(),
    }

    try:
        broker = _get_broker()
        broker.broadcast_event("autopilot_merged", payload)
    except Exception as e:
        print(f"⚠️ [Autopilot] SSE merged broadcast failed (non-fatal): {e}")


def emit_rejected(task_id: str, title: str = "", reason: str = "") -> None:
    """Broadcast that a task was rejected by the human reviewer."""
    payload = {
        "task_id": task_id,
        "title": title,
        "reason": reason,
        "timestamp": time.time(),
    }

    try:
        broker = _get_broker()
        broker.broadcast_event("autopilot_rejected", payload)
    except Exception as e:
        print(f"⚠️ [Autopilot] SSE rejected broadcast failed (non-fatal): {e}")


def emit_error(task_id: str, error: str, title: str = "") -> None:
    """Broadcast a task error."""
    payload = {
        "task_id": task_id,
        "title": title,
        "error": error,
        "timestamp": time.time(),
    }

    try:
        broker = _get_broker()
        broker.broadcast_event("autopilot_error", payload)
    except Exception as e:
        print(f"⚠️ [Autopilot] SSE error broadcast failed (non-fatal): {e}")
