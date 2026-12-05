"""task_get.py -- retrieve the full status record of a background task.

Hidden from the model by default (is_enabled() returns False) until the background task runner ships.
Set HYPERRELAY_EXPOSE_PENDING_STUBS=1 to surface it during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild import task_manager
from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


class TaskGetTool(BaseTool):
    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "task_get"

    def description(self) -> str:
        return (
            "Fetches the full status record for a background task identified by its "
            "task_id. The returned snapshot includes the task's current lifecycle phase, "
            "when it was created and whether it has finished, which model and agent "
            "persona were assigned, the original directive, any error details, and the "
            "character length of output produced so far."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": (
                        "The unique identifier returned by the task creation call."
                    ),
                },
            },
            "required": ["task_id"],
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "task_id is a task identifier"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        task_id = params.get("task_id")
        if task_id is None:
            return ValidationResult.fail("task_id is required")
        if not isinstance(task_id, str):
            return ValidationResult.fail("task_id must be a string")
        if not task_id.strip():
            return ValidationResult.fail("task_id must not be blank")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        task_id = params["task_id"]
        registry = task_manager.get_session_registry(ctx.session_id)
        handle = registry.get(task_id)
        if handle is None:
            return self._enforce_result_limit(
                ToolResult(content=f"No task found with id {task_id!r}", is_error=True)
            )
        completed = handle.completed_at.isoformat() if handle.completed_at else "(running)"
        body = (
            f"task_id:      {handle.task_id}\n"
            f"status:       {handle.status.value}\n"
            f"prompt:       {handle.prompt}\n"
            f"model:        {handle.model or '(default)'}\n"
            f"agent_id:     {handle.agent_id or '(none)'}\n"
            f"created_at:   {handle.created_at.isoformat()}\n"
            f"completed_at: {completed}\n"
            f"error:        {handle.error or '(none)'}\n"
            f"output_len:   {len(handle.output)} chars"
        )
        return self._enforce_result_limit(ToolResult(content=body))
