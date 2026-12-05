"""read_mcp_resource.py -- Fetch a specific MCP resource (stub).

Hidden from the model by default (is_enabled() returns False) until the
MCP client transport is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["ReadMcpResourceTool"]


class ReadMcpResourceTool(BaseTool):
    """Fetch a single resource from a connected MCP server -- stub; hidden until MCP client ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "read_mcp_resource"

    def description(self) -> str:
        return (
            "Retrieve the contents of a single resource exposed by a connected MCP "
            "server. Target the resource by its URI (as returned by list_mcp_resources) "
            "together with the server name it lives on. The server decides how to "
            "format the returned payload -- text, JSON, or opaque binary."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "server_name": {
                    "type": "string",
                    "description": "Name of the connected MCP server hosting the resource.",
                },
                "resource_uri": {
                    "type": "string",
                    "description": "Identifier of the resource to fetch (as seen in list_mcp_resources).",
                },
            },
            "required": ["server_name", "resource_uri"],
        }

    def non_path_class(self) -> str:
        return (
            "server_name is a server label and resource_uri is an address that server "
            "resolves, not a local filesystem path"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        for field in ("server_name", "resource_uri"):
            val = params.get(field)
            if not isinstance(val, str) or not val.strip():
                return ValidationResult.fail(f"parameter '{field}' must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "MCP resource retrieval is not yet operational in this build. "
                "The MCP client dispatcher will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
