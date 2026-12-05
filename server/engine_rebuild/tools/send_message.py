"""send_message.py -- Inter-agent peer messaging within a swarm (stub).

Hidden from the model by default (is_enabled() returns False) until the
swarm coordination layer is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.

This tool is distinct from send_task_message, which appends to a background
task's input queue.  SendMessageTool routes messages between peer agents in
an active swarm via their mailboxes.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["SendMessageTool"]


class SendMessageTool(BaseTool):
    """Route a message from one peer agent to another in the active swarm -- stub; hidden until swarm layer ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "send_message"

    def description(self) -> str:
        return (
            "Deliver a textual message from the calling agent to a named peer agent "
            "inside the currently active swarm. The message lands in the peer's "
            "mailbox and will be processed on its next tick. Use this for "
            "coordination between teammates sharing a swarm, not for injecting input "
            "into a background task."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "from_agent": {
                    "type": "string",
                    "description": "Identifier of the sending peer agent.",
                },
                "to_agent": {
                    "type": "string",
                    "description": "Identifier of the receiving peer agent in the same swarm.",
                },
                "message": {
                    "type": "string",
                    "description": "Message body to deliver to the recipient's mailbox.",
                },
            },
            "required": ["from_agent", "to_agent", "message"],
        }

    def non_path_class(self) -> str:
        return (
            "from_agent and to_agent are agent identifiers and message is the body"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        for field in ("from_agent", "to_agent", "message"):
            val = params.get(field)
            if not isinstance(val, str) or not val.strip():
                return ValidationResult.fail(f"parameter '{field}' must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "Swarm peer messaging is not yet operational in this build. "
                "The swarm coordination layer will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
