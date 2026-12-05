"""list_mcp_resources.py -- Enumerate MCP server resources (stub).

Hidden from the model by default (is_enabled() returns False) until the
MCP client transport is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["ListMcpResourcesTool"]


class ListMcpResourcesTool(BaseTool):
    """List resources advertised by a connected MCP server -- stub; hidden until MCP client ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "list_mcp_resources"

    def description(self) -> str:
        return (
            "Enumerate every resource advertised by a connected MCP server. "
            "The response is a catalog of resource identifiers -- files, documents, "
            "streams, or other data sources -- that the server exposes for reading. "
            "Use this as a discovery step before calling read_mcp_resource."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "server_name": {
                    "type": "string",
                    "description": "Name of the connected MCP server whose catalog should be listed.",
                },
            },
            "required": ["server_name"],
        }

    def non_path_class(self) -> str:
        return (
            "server_name is an MCP server label"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        val = params.get("server_name")
        if not isinstance(val, str) or not val.strip():
            return ValidationResult.fail("parameter 'server_name' must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "MCP resource enumeration is not yet operational in this build. "
                "The MCP client dispatcher will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
