"""remote_trigger_tool.py -- Cross-process event dispatch tool (stub).

Hidden from the model by default (is_enabled() returns False) until the
MCP transport layer is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["RemoteTriggerTool"]


class RemoteTriggerTool(BaseTool):
    """Fire a named event at a remote endpoint or peer agent -- stub; hidden until transport ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "remote_trigger"

    def description(self) -> str:
        return (
            "Fire a named event at a remote endpoint or peer agent. Use this to signal "
            "another process -- a background worker, a webhook receiver, or a coordinating "
            "agent -- without blocking on its response. The MCP transport layer must be "
            "configured and active for events to be delivered."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "event": {
                    "type": "string",
                    "description": "Name of the event to fire (e.g. 'task.complete', 'build.start').",
                },
                "payload": {
                    "type": "object",
                    "description": "Optional data to attach to the event. Must be JSON-serializable.",
                },
                "target_agent_id": {
                    "type": "string",
                    "description": "Optional ID of a specific peer agent to route the event to.",
                },
            },
            "required": ["event"],
        }

    def non_path_params(self) -> tuple[str, ...]:
        return ("target_agent_id",)

    def non_path_class(self) -> str:
        return (
            "target_agent_id is an agent identifier, not a filesystem path; event and "
            "payload are the message name and body"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        event = params.get("event")
        if not isinstance(event, str) or not event.strip():
            return ValidationResult.fail("parameter 'event' must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "Cross-process event dispatch is not yet operational in this build. "
                "The remote-trigger transport layer will be activated in a forthcoming "
                "release; this call cannot be completed at this time."
            ),
            is_error=True,
        )
