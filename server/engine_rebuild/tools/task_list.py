"""task_list.py -- this chat's tasks, with their full ids.

toolsfirst S3 (bgrun): the background tasks of the chat the answer is bound to
(``bg_tasks``) -- full id (B-6: a cut id could not be passed back), state, run
time and command -- then any agent tasks of the session (``task_manager``).
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.
"""
from __future__ import annotations

from server.engine_rebuild import bg_tasks, task_manager
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


def _line(view: dict) -> str:
    state = view["state"]
    if state == "exited":
        state = f"exited ({view['exit_code']})"
    command = " ".join(str(view["command"]).split())
    if len(command) > 100:
        command = command[:100] + "..."
    return f"{view['id']}  {state:<12}  {view['run_seconds']}s  {command}"


class TaskListTool(BaseTool):
    @property
    def name(self) -> str:
        return "task_list"

    def description(self) -> str:
        return (
            "List this chat's background tasks (started with run_in_background): each "
            "one's full task_id, state (running, exited with its exit code, stopped, or "
            "lost when the server restarted), run time and command. Takes no input."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "no parameters at all -- there is nothing to classify"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        lines: list = []
        bound = bg_tasks.chat_of_session(ctx.session_id)
        reg = bg_tasks.instance() if bound is not None else None
        if reg is not None:
            views = reg.list_for_chat(bound)
            if views:
                lines.append(f"{len(views)} background task(s) in this chat:")
                lines.extend(_line(v) for v in views)
        handles = task_manager.get_session_registry(ctx.session_id).list_all()
        if handles:
            lines.append(f"{len(handles)} agent task(s):")
            lines.extend(f"{h.task_id}  {h.status.value:<10}  {h.prompt[:60]}" for h in handles)
        if not lines:
            return self._enforce_result_limit(ToolResult(content="No tasks in this chat."))
        return self._enforce_result_limit(ToolResult(content="\n".join(lines)))
