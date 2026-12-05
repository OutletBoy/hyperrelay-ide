"""task_output.py -- read a background task's output: from a cursor, with a wait.

toolsfirst S3 (bgrun): a task started by bash or PowerShell with
``run_in_background`` (``bg_tasks``) is read here -- ``since`` (a byte cursor;
without it, where the AI's last read of that task ended), ``wait_sec`` (capped
at ``bg_tasks.MAX_WAIT_SEC``; the person's Stop ends it at once) and ``until``
(a regular expression the wait stops on). Only the tasks of the chat the
answer is bound to are visible. An id that is not a background task falls back
to the agent-task registry (``task_manager``), as before.
Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.
"""
from __future__ import annotations

import re

from server.engine_rebuild import bg_tasks, task_manager
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def chat_task(ctx: ToolContext, task_id: str):
    """``(registry, chat ref)`` when *task_id* is a background task of the chat
    the answer is bound to, else None."""
    bound = bg_tasks.chat_of_session(ctx.session_id)
    if bound is None:
        return None
    reg = bg_tasks.instance()
    if reg is None or not reg.owns(task_id, bound):
        return None
    return reg, bound


def unknown_task(task_id: str) -> ToolResult:
    return ToolResult(content=(f"No task with id {task_id!r} in this chat. Call task_list to "
                               "see this chat's tasks and their full ids."), is_error=True)


class TaskOutputTool(BaseTool):
    @property
    def name(self) -> str:
        return "task_output"

    def description(self) -> str:
        return (
            "Read the output of a background task (a shell command started with "
            "run_in_background), given its task_id. Each read says where the next one starts "
            "(since=N); without since it goes on from where your last read of that task "
            f"ended. wait_sec (at most {bg_tasks.MAX_WAIT_SEC:g}) waits for the task to end, "
            "or, with until (a regular expression), for a line matching it, such as a "
            "server saying it is ready. A read after the task ended gives its last output "
            "and exit code."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "task_id": {
                    "type": "string",
                    "description": "The task id run_in_background returned (task_list lists them).",
                },
                "since": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "The byte cursor to read from; 0 is the start.",
                },
                "wait_sec": {
                    "type": "number",
                    "minimum": 0,
                    "description": "Seconds to wait for the task to end, or for until to match.",
                },
                "until": {
                    "type": "string",
                    "description": "A regular expression; the wait ends when the output matches it.",
                },
            },
            "required": ["task_id"],
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return ("task_id is a task identifier; since is a byte cursor; wait_sec is a "
                "duration; until is a pattern matched against the task's output")

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        task_id = params.get("task_id")
        if task_id is None:
            return ValidationResult.fail("task_id is required")
        if not isinstance(task_id, str):
            return ValidationResult.fail("task_id must be a string")
        if not task_id.strip():
            return ValidationResult.fail("task_id must not be blank")
        since = params.get("since", 0)
        if not isinstance(since, int) or isinstance(since, bool) or since < 0:
            return ValidationResult.fail("since must be a whole number, 0 or more")
        wait = params.get("wait_sec", 0)
        if not _number(wait) or wait < 0:
            return ValidationResult.fail("wait_sec must be a number, 0 or more")
        if not isinstance(params.get("until", ""), str):
            return ValidationResult.fail("until must be a string")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        task_id = params["task_id"].strip()
        found = chat_task(ctx, task_id)
        if found is not None:
            until = params.get("until") or None
            try:
                if until:
                    re.compile(until)
                out = found[0].read(task_id, since=params.get("since"),
                                    wait_sec=params.get("wait_sec", 0), until=until,
                                    cancel=ctx.cancel)
            except re.error as exc:
                return ToolResult(content=(f"The until pattern is not a valid regular "
                                           f"expression ({exc}); nothing was read and "
                                           "nothing waited."), is_error=True)
            except KeyError:
                return unknown_task(task_id)
            return ToolResult(content=out.words)
        registry = task_manager.get_session_registry(ctx.session_id)   # agent tasks
        handle = registry.get(task_id)
        if handle is None:
            return unknown_task(task_id)
        if not handle.output:
            return ToolResult(content="(no output yet)")
        # Whole: the dispatcher stores a long output first, then shows it (resultorder).
        return ToolResult(content=handle.output)
