"""tool_search_tool.py -- Keyword search over the active tool registry (stub).

Real wiring is deferred to Sprint 3L (Dispatcher), when the registry is populated.
"""
from __future__ import annotations

from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["ToolSearchTool"]


class ToolSearchTool(BaseTool):
    """Keyword search over registered tools -- stub pending Sprint 3L."""

    @property
    def name(self) -> str:
        return "tool_search"

    def description(self) -> str:
        return (
            "Search the active tool registry by keyword and return a ranked list of "
            "matching entries. Each entry includes the tool's registered name and a "
            "brief summary of its purpose. The registry must be populated before this "
            "tool is functional; calling it before initialization returns an error. "
            "Put every tool the task needs into one query instead of searching once "
            "per tool, because each search is another round the person waits through."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Keyword or phrase to match against tool names and descriptions.",
                },
                "max_results": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "description": "Maximum number of results to return. Defaults to 10.",
                },
            },
            "required": ["query"],
        }

    def non_path_class(self) -> str:
        return (
            "query is a search string and max_results is a cap"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        query = params.get("query")
        if not isinstance(query, str) or not query.strip():
            return ValidationResult.fail("parameter 'query' must be a non-empty string")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_enabled(self) -> bool:
        # Stub: wiring deferred to Sprint 3L. Disabled so the AI doesn't
        # see a broken tool in the schema and try to use it.
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "ToolSearchTool: tool registry not yet populated. "
                "Wiring is deferred to Sprint 3L (Dispatcher)."
            ),
            is_error=True,
        )
