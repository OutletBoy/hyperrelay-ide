"""task_create.py -- TaskCreateTool.

Thin BaseTool adapter over task_manager.spawn(). Validates the prompt,
confirms a runner is registered, and returns a ToolResult whose content
carries the new task id so downstream polling tools can reference it.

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


class TaskCreateTool(BaseTool):
    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "task_create"

    def description(self) -> str:
        return (
            "Launches an asynchronous agent job that runs on its own worker "
            "thread using the directive you pass in, and responds with an "
            "identifier string which the paired task_* tools accept when you "
            "want to inspect progress, retrieve accumulated output, or halt "
            "the job before it finishes on its own."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": (
                        "Directive text that the background agent begins "
                        "working from."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": (
                        "Optional model identifier choosing which engine "
                        "handles the job; omit to let the system pick one."
                    ),
                },
                "agent_id": {
                    "type": "string",
                    "description": (
                        "Optional persona label recorded on the job so logs "
                        "and later queries can group it."
                    ),
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "prompt, model and agent_id are the spawned task's instructions and "
            "routing; that task's own tool calls are gated on their own"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        prompt = params.get("prompt")
        if prompt is None:
            return ValidationResult.fail("prompt is required")
        if not isinstance(prompt, str):
            return ValidationResult.fail("prompt must be a string")
        if not prompt.strip():
            return ValidationResult.fail("prompt must not be blank")
        model = params.get("model")
        if model is not None and not isinstance(model, str):
            return ValidationResult.fail("model must be a string when provided")
        agent_id = params.get("agent_id")
        if agent_id is not None and not isinstance(agent_id, str):
            return ValidationResult.fail("agent_id must be a string when provided")
        return ValidationResult.ok()

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def is_read_only(self, params: dict) -> bool:
        return False

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        prompt = params["prompt"]
        model = params.get("model")
        agent_id = params.get("agent_id") or ctx.agent_id or None
        registry = task_manager.get_session_registry(ctx.session_id)
        try:
            handle = registry.spawn(prompt, model=model, agent_id=agent_id)
        except task_manager.TaskError as exc:
            return self._enforce_result_limit(
                ToolResult(content=str(exc), is_error=True)
            )
        body = (
            f"Task spawned.\n"
            f"  task_id: {handle.task_id}\n"
            f"  status:  {handle.status.value}"
        )
        return self._enforce_result_limit(ToolResult(content=body))
