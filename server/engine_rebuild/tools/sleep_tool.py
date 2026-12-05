"""sleep_tool.py -- Controlled pause tool for the Rebuild engine."""
from __future__ import annotations

from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tools.stoppable import pause

__all__ = ["SleepTool"]

_MAX_SECONDS: float = 60.0


class SleepTool(BaseTool):
    """Pause the agent's execution loop for a bounded interval."""

    @property
    def name(self) -> str:
        return "sleep"

    def description(self) -> str:
        return (
            "Pause the agent's execution loop for a bounded interval. Useful when a "
            "downstream operation -- a file write, a build job, an external API call -- "
            "needs a moment to settle before the next step. Maximum allowed pause is "
            "60 seconds; do not use for open-ended waiting or polling."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "duration": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 60,
                    "description": "Number of seconds to pause. Accepts integers and decimals. Range: 0 to 60.",
                }
            },
            "required": ["duration"],
        }

    def non_path_class(self) -> str:
        return (
            "duration is a scalar number of seconds"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        duration = params.get("duration")
        if duration is None:
            return ValidationResult.fail("parameter 'duration' is required")
        try:
            duration = float(duration)
        except (TypeError, ValueError):
            return ValidationResult.fail("parameter 'duration' must be a number")
        if duration < 0:
            return ValidationResult.fail("parameter 'duration' must be non-negative")
        if duration > _MAX_SECONDS:
            return ValidationResult.fail(
                f"parameter 'duration' exceeds the maximum of {_MAX_SECONDS} seconds"
            )
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        duration = float(params["duration"])
        # stopall-d: the person's Stop (ctx.cancel) ends the pause at once.
        waited = pause(duration, getattr(ctx, "cancel", None))
        if waited < duration:
            return ToolResult(content=(f"Stopped by the person after {waited:.3f} of "
                                       f"{duration:.3f} seconds."), is_error=True)
        return ToolResult(content=f"Paused for {duration:.3f} seconds.", is_error=False)
