"""Shared code-awareness utilities extracted from the legacy planner package.

These functions gate ambient code-health retrieval injection in llm_bridge.py
and are used by both V2 heartbeat beats and foreground agentic turns.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Mapping, Optional


class HeartbeatPlannerCodeAwarenessRequestMode(str, Enum):
    DISABLED = "disabled"
    PLANNER_BUNDLE = "planner_bundle"


_REQUEST_MODE_KEY = "planner_code_awareness_request_mode"


def resolve_code_awareness_request_mode(
    context: Optional[Mapping[str, Any]],
) -> HeartbeatPlannerCodeAwarenessRequestMode:
    if not isinstance(context, Mapping):
        return HeartbeatPlannerCodeAwarenessRequestMode.DISABLED
    raw_value = str(context.get(_REQUEST_MODE_KEY) or "").strip().lower()
    if raw_value == HeartbeatPlannerCodeAwarenessRequestMode.PLANNER_BUNDLE.value:
        return HeartbeatPlannerCodeAwarenessRequestMode.PLANNER_BUNDLE
    return HeartbeatPlannerCodeAwarenessRequestMode.DISABLED


def should_suppress_ambient_code_health(mode: str | HeartbeatPlannerCodeAwarenessRequestMode) -> bool:
    normalized = str(getattr(mode, "value", mode) or "").strip().lower()
    return normalized in {
        HeartbeatPlannerCodeAwarenessRequestMode.DISABLED.value,
        HeartbeatPlannerCodeAwarenessRequestMode.PLANNER_BUNDLE.value,
    }


__all__ = [
    "HeartbeatPlannerCodeAwarenessRequestMode",
    "resolve_code_awareness_request_mode",
    "should_suppress_ambient_code_health",
]
