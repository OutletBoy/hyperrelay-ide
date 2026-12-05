"""task_update.py -- deliver a follow-up message to a running background task.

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


class TaskUpdateTool(BaseTool):
    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "task_update"

    def description(self) -> str:
        return (
            "Posts a follow-up instruction or context payload to a background "
            "task that is still running, given the task's identifier and the "
            "text to deliver. The task's worker thread can retrieve queued "
            "messages during its next processing cycle."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": (
                        "The identifier that was provided when the task was first spawned."
                    ),
                },
                "message": {
                    "type": "string",
                    "description": (
                        "Follow-up instruction or context to enqueue for the task; "
                        "its worker thread reads from this queue on each iteration."
                    ),
                },
            },
            "required": ["task_id", "message"],
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "task_id is a task identifier and message is free text"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        task_id = params.get("task_id")
        if task_id is None:
            return ValidationResult.fail("task_id is required")
        if not isinstance(task_id, str):
            return ValidationResult.fail("task_id must be a string")
        if not task_id.strip():
            return ValidationResult.fail("task_id must not be blank")
        message = params.get("message")
        if message is None:
            return ValidationResult.fail("message is required")
        if not isinstance(message, str):
            return ValidationResult.fail("message must be a string")
        if not message.strip():
            return ValidationResult.fail("message must not be blank")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        task_id = params["task_id"]
        message = params["message"]
        registry = task_manager.get_session_registry(ctx.session_id)
        try:
            sent = registry.send_message(task_id, message)
        except task_manager.TaskError as exc:
            return self._enforce_result_limit(
                ToolResult(content=str(exc), is_error=True)
            )
        if not sent:
            return self._enforce_result_limit(
                ToolResult(
                    content=f"Cannot update task {task_id!r}: not found or already finished.",
                    is_error=True,
                )
            )
        return self._enforce_result_limit(
            ToolResult(content=f"Message delivered to task {task_id!r}.")
        )
