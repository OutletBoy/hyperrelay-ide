"""team_create.py -- Spawn a named team of peer agents (stub).

Hidden from the model by default (is_enabled() returns False) until the
swarm coordination layer is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["TeamCreateTool"]


class TeamCreateTool(BaseTool):
    """Spawn a named team of peer agents with role assignments -- stub; hidden until swarm layer ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "team_create"

    def description(self) -> str:
        return (
            "Stand up a named team of cooperating peer agents. Each entry in the "
            "roles list pairs a role label (for example 'planner' or 'reviewer') "
            "with the model or agent configuration that will fill it. Once created, "
            "teammates communicate via send_message through their swarm mailboxes."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "team_id": {
                    "type": "string",
                    "description": "Unique identifier to assign to the new team.",
                },
                "roles": {
                    "type": "array",
                    "description": (
                        "Ordered list of role assignments; each entry pairs a role "
                        "label with the agent model or configuration that fills it."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string"},
                            "agent": {"type": "string"},
                        },
                        "required": ["role", "agent"],
                    },
                },
            },
            "required": ["team_id", "roles"],
        }

    def non_path_class(self) -> str:
        return (
            "team_id is a team identifier and roles is a list of role labels"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        team_id = params.get("team_id")
        if not isinstance(team_id, str) or not team_id.strip():
            return ValidationResult.fail("parameter 'team_id' must be a non-empty string")
        roles = params.get("roles")
        if not isinstance(roles, list) or not roles:
            return ValidationResult.fail("parameter 'roles' must be a non-empty list")
        for i, entry in enumerate(roles):
            if not isinstance(entry, dict):
                return ValidationResult.fail(f"roles[{i}] must be an object")
            role = entry.get("role")
            agent = entry.get("agent")
            if not isinstance(role, str) or not role.strip():
                return ValidationResult.fail(f"roles[{i}].role must be a non-empty string")
            if not isinstance(agent, str) or not agent.strip():
                return ValidationResult.fail(f"roles[{i}].agent must be a non-empty string")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "Swarm team instantiation is not yet operational in this build. "
                "The swarm coordination layer will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
