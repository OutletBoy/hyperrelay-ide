"""PowerShellTool -- cross-platform PowerShell command execution."""
from __future__ import annotations

import shutil
import sys

from server.engine_rebuild.confinement.child_env import scrubbed_child_env
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools.bash_mutation_recorder import record_around
from server.engine_rebuild.tools.bash_tool import (
    label_property,
    label_sentence,
    time_limit_sentence,
)
from server.engine_rebuild import tool_progress
from server.engine_rebuild.tools.stoppable import command_result, run_command
from server.engine_rebuild.task_runners import (
    background_property,
    background_sentence,
    scratch_sentence,
    start_shell_task,
)

__all__ = ["PowerShellTool"]


# The ceiling is the USER'S, not ours. Its shipped default (180s -- LA-directed
# 2026-07-26, the 3-minute tool floor) now lives once in timeout_config's
# registry, where the Settings panel can move it or remove it entirely. No
# literal here: a copy kept beside the consumer is free to drift from the value
# the panel shows.
#
# The per-call `timeout_sec` parameter is unchanged -- the resolver supplies the
# DEFAULT, not a cap on what a single call may ask for.


def _pwsh_executable() -> str | None:
    """Return the preferred PowerShell executable or None when unavailable.

    pwsh (PowerShell 7+) is cross-platform and preferred. On Windows we fall
    back to the built-in Windows PowerShell 5.x binary when pwsh is absent.
    """
    hit = shutil.which("pwsh")
    if hit:
        return hit
    if sys.platform.startswith("win"):
        return shutil.which("powershell")
    return None


class PowerShellTool(BaseTool):
    """Execute a PowerShell command string and return its captured output."""

    # liveout-a fix 1: as bash -- the label never decides whether a permission matches.
    display_only_params: tuple[str, ...] = ("description",)

    @property
    def name(self) -> str:
        return "powershell"

    def description(self) -> str:
        return (
            "Run a PowerShell command string under pwsh (PowerShell 7+) or "
            "Windows PowerShell fallback. Output captured as STDOUT / STDERR "
            f"/ EXIT CODE. {time_limit_sentence('powershell', 'PowerShell commands')} "
            "Non-zero exit codes surface as error results. "
            f"{label_sentence()} {background_sentence()} {scratch_sentence()}"
        )

    def input_schema(self) -> dict:
        # liveout-a: the same `description` as bash (bash_tool.label_property); required
        # as the ask, never enforced by the dispatcher.
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "PowerShell command or script to execute.",
                },
                "description": label_property(),
                "timeout_sec": {
                    "type": "integer",
                    "minimum": 1,
                },
                "run_in_background": background_property(),
            },
            "required": ["command", "description"],
        }

    def non_path_class(self) -> str:
        return (
            "command executor -- a path inside the command string is reached by the "
            "PowerShell danger table and the shell effect resolver, never by this "
            "floor; timeout_sec is a duration; description is display text, never run; "
            "run_in_background is a switch"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        command = params.get("command")
        if not isinstance(command, str) or not command.strip():
            return ValidationResult.fail("parameter 'command' must be a non-empty string")
        if "timeout_sec" in params:
            t = params["timeout_sec"]
            if not isinstance(t, int) or t < 1:
                return ValidationResult.fail("parameter 'timeout_sec' must be a positive integer")
        if not isinstance(params.get("run_in_background", False), bool):
            return ValidationResult.fail("parameter 'run_in_background' must be true or false")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        exe = _pwsh_executable()
        if exe is None:
            return ToolResult(
                content="no PowerShell interpreter found (pwsh / powershell)",
                is_error=True,
            )
        command = params["command"]
        timeout = params.get("timeout_sec", resolve_timeout("powershell"))
        argv = [exe, "-NoProfile", "-NonInteractive", "-Command", command]
        if params.get("run_in_background") is True:   # bgrun: a task id at once, no undo
            return start_shell_task(ctx, params, argv, shell="powershell",
                                    env=scrubbed_child_env())

        # stopall-d: the person's Stop (ctx.cancel) ends the whole process tree.
        # shellrecord: recorded for undo like bash (bash_mutation_recorder.record_around).
        def start() -> ToolResult:
            try:
                run = run_command(argv, cwd=ctx.working_dir, timeout=timeout,
                                  env=scrubbed_child_env(), cancel=ctx.cancel,
                                  on_output=tool_progress.sink(ctx))  # liveout B1: live lines
            except OSError as exc:
                return ToolResult(content=f"powershell execution failed: {exc}", is_error=True)
            return command_result(run, what="powershell command", timeout=timeout)  # whole

        return record_around(ctx, command, start, what="powershell command")
