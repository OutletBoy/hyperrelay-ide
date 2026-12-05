from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from server.core.state_schema import ToolResult
from server.engine.context_engine.models import ToolRecallPayload
from server.engine.context_engine.tool_recall_builders import build_payload_by_tool


def build_tool_recall(
    *,
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    project_root: str,
    call_id: str,
    status: Optional[str] = None,
) -> ToolRecallPayload:
    return build_payload_by_tool(
        tool_name=str(tool_name or getattr(result, "tool", "unknown") or "unknown"),
        params=dict(params or {}),
        result=result,
        project_root=Path(project_root),
        call_id=call_id,
        status=status,
    )
