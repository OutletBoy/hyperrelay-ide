"""team_delete.py -- Tear down a named team of peer agents (stub).

Hidden from the model by default (is_enabled() returns False) until the
swarm coordination layer is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["TeamDeleteTool"]


class TeamDeleteTool(BaseTool):
    """Shut down a named team and release its members -- stub; hidden until coordination ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "team_delete"

    def description(self) -> str:
        return (
            "Dismiss a previously created team identified by team_id. All peer "
            "agents that were members are released, their mailboxes emptied, and "
            "any pending messages addressed to them are dropped. No effect if the "
            "team_id is unknown."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "team_id": {
                    "type": "string",
                    "description": "Identifier of the team to dismiss.",
                },
            },
            "required": ["team_id"],
        }

    def non_path_class(self) -> str:
        return (
            "team_id is a team identifier"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        team_id = params.get("team_id")
        if not isinstance(team_id, str) or not team_id.strip():
            return ValidationResult.fail("parameter 'team_id' must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "Team teardown is not yet operational in this build. "
                "The swarm coordination layer will be activated in a forthcoming "
                "release; this call cannot be completed at this time."
            ),
            is_error=True,
        )
