"""
Tool Recall Builder
====================
Helpers for building context-engine tool recall payloads.

These are pure utility functions with no dependency on AgentRouteHandler
state — they operate only on their arguments.

Extracted from server.engine.routes in Phase A2 Step 1.
routes.py imports all three functions back with identical names.

Public API:
    _tool_recall_fields(recall_payload) -> dict
    _attach_recall_to_result(result, recall_fields) -> ToolResult
    _build_tool_recall_fields(...) -> dict
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from server.core import ToolCall, ToolResult
from server.engine.context_engine import build_tool_recall


def _tool_recall_fields(recall_payload: Any) -> Dict[str, Any]:
    return {
        "summary": recall_payload.summary,
        "retrieval_text": recall_payload.retrieval_text,
        "importance": recall_payload.importance,
        "summary_struct": dict(recall_payload.summary_struct or {}),
    }


def _attach_recall_to_result(result: ToolResult, recall_fields: Dict[str, Any]) -> ToolResult:
    if not recall_fields:
        return result
    _metadata = dict(getattr(result, "metadata", None) or {})
    _metadata["recall"] = dict(recall_fields)
    return result.model_copy(update={"metadata": _metadata})


def _build_tool_recall_fields(
    *,
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    project_root: str,
    call_id: str,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        _recall_payload = build_tool_recall(
            tool_name=tool_name,
            params=params,
            result=result,
            project_root=project_root,
            call_id=call_id,
            status=status,
        )
        return _tool_recall_fields(_recall_payload)
    except Exception as _recall_err:
        print(f"⚠️ [T8.1] Failed to build tool recall for {tool_name}: {_recall_err}")
        return {}
