"""task_stop.py -- end a background task and every process it started.

toolsfirst S3 (bgrun): a background task of the chat the answer is bound to
(``bg_tasks``) is ended with its whole process tree (``stoppable``'s tree
kill); the end note and the work panel say the AI stopped it. An id that is
not a background task falls back to the agent-task registry's cooperative
cancel (``task_manager``), as before.
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.
"""
from __future__ import annotations

from server.engine_rebuild import task_manager
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools.task_output import chat_task, unknown_task


def _stop_words(task_id: str, result: str, view: dict | None) -> ToolResult:
    notes = "".join(f" {n}" for n in (view or {}).get("notes") or ())
    if result == "stopped":
        return ToolResult(content=f"Stopped background task {task_id} and every process it "
                                  f"started.{notes}")
    if result == "already stopped":
        return ToolResult(content=f"Task {task_id} was already being stopped; it has ended.")
    if result == "already ended":
        state = (view or {}).get("state", "ended")
        code = (view or {}).get("exit_code")
        how = f"it exited with exit code {code}" if state == "exited" else f"it was {state}"
        return ToolResult(content=f"Task {task_id} had already ended ({how}); nothing was "
                                  "stopped.")
    return ToolResult(content=(f"Task {task_id} was told to stop but has not ended yet; check "
                               "it with task_list."), is_error=True)


class TaskStopTool(BaseTool):
    @property
    def name(self) -> str:
        return "task_stop"

    def description(self) -> str:
        return (
            "End a background task started with run_in_background, and every process it "
            "started, given its task_id. Use it when a dev server or watcher is no longer "
            "needed. Stopping a task that already ended changes nothing."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "The task id run_in_background returned (task_list lists them).",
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
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        task_id = params["task_id"].strip()
        found = chat_task(ctx, task_id)
        if found is not None:
            reg = found[0]
            result = reg.stop(task_id, by="ai")
            return _stop_words(task_id, result, reg.view(task_id))
        registry = task_manager.get_session_registry(ctx.session_id)   # agent tasks
        try:
            cancelled = registry.cancel(task_id)
        except task_manager.TaskError as exc:
            return self._enforce_result_limit(
                ToolResult(content=str(exc), is_error=True)
            )
        if not cancelled:
            if registry.get(task_id) is None:
                return unknown_task(task_id)
            return self._enforce_result_limit(
                ToolResult(
                    content=f"Cannot stop task {task_id!r}: not found or already finished.",
                    is_error=True,
                )
            )
        return self._enforce_result_limit(
            ToolResult(content=f"Cancellation requested for task {task_id!r}.")
        )
