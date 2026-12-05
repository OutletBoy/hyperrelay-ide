"""mcp_tool.py -- Generic MCP tool invocation (stub).

Hidden from the model by default (is_enabled() returns False) until the
MCP client transport is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["McpTool"]


class McpTool(BaseTool):
    """Invoke a tool on a connected MCP server -- stub; hidden until MCP client ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "mcp"

    def description(self) -> str:
        return (
            "Call a named tool on a connected MCP (Model Context Protocol) server. "
            "Forward a structured JSON argument payload to the server and return its "
            "response verbatim. Use this when a capability lives behind a remote MCP "
            "endpoint rather than inside the local tool registry."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "server_name": {
                    "type": "string",
                    "description": "Name of the connected MCP server to target.",
                },
                "tool_name": {
                    "type": "string",
                    "description": "Name of the tool exposed by that server to invoke.",
                },
                "arguments": {
                    "type": "object",
                    "description": (
                        "Structured key-value pairs forwarded verbatim as input payload "
                        "to the MCP tool being invoked."
                    ),
                },
            },
            "required": ["server_name", "tool_name", "arguments"],
        }

    def non_path_class(self) -> str:
        return (
            "server_name and tool_name are labels and arguments is an opaque payload "
            "forwarded to that server, resolved there and never as a local path here"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        for field in ("server_name", "tool_name"):
            val = params.get(field)
            if not isinstance(val, str) or not val.strip():
                return ValidationResult.fail(f"parameter '{field}' must be a non-empty string")
        if not isinstance(params.get("arguments"), dict):
            return ValidationResult.fail("parameter 'arguments' must be an object (dict)")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "MCP server invocation is not yet operational in this build. "
                "The MCP client dispatcher will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
