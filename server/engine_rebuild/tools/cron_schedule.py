"""cron_schedule.py -- Register a recurring scheduled action (stub).

Hidden from the model by default (is_enabled() returns False) until the
cron scheduler module is wired.  Set HYPERRELAY_EXPOSE_PENDING_STUBS=1
to surface this tool during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["CronScheduleTool"]


class CronScheduleTool(BaseTool):
    """Register a recurring action against a cron schedule -- stub; hidden until scheduler ships."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "cron_schedule"

    def description(self) -> str:
        return (
            "Register a recurring action -- a prompt, a tool invocation, or an agent "
            "trigger -- against a cron-style schedule so it fires autonomously at the "
            "specified cadence. Use this to automate periodic work that should "
            "continue without the calling agent being awake."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "schedule": {
                    "type": "string",
                    "description": (
                        "Standard five-field cron expression (minute, hour, "
                        "day-of-month, month, day-of-week) describing the firing cadence."
                    ),
                },
                "action": {
                    "type": "object",
                    "description": "Structured payload describing what fires on each tick.",
                },
                "name": {
                    "type": "string",
                    "description": "Optional human-friendly label for this schedule entry.",
                },
            },
            "required": ["schedule", "action"],
        }

    def non_path_class(self) -> str:
        return (
            "schedule is a cron expression; action and name are the verb and the "
            "schedule's label"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        schedule = params.get("schedule")
        if not isinstance(schedule, str) or not schedule.strip():
            return ValidationResult.fail("parameter 'schedule' must be a non-empty string")
        token_count = len(schedule.strip().split())
        if token_count < 5 or token_count > 7:
            return ValidationResult.fail(
                "parameter 'schedule' must have between 5 and 7 whitespace-separated fields"
            )
        if not isinstance(params.get("action"), dict):
            return ValidationResult.fail("parameter 'action' must be an object (dict)")
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "Recurring schedule registration is not yet operational in this build. "
                "The cron scheduler dispatcher will be activated in a forthcoming release; "
                "this call cannot be completed at this time."
            ),
            is_error=True,
        )
