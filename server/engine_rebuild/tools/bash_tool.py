"""BashTool -- shell-command execution with bounded timeout and captured output."""
from __future__ import annotations

from server.engine_rebuild.confinement.child_env import scrubbed_child_env
from server.engine_rebuild.timeout_config import entry_for, resolve_timeout, stated_timeout
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools.bash_mutation_recorder import record_around
from server.engine_rebuild.tools.shell_provider import get_stoppable_bash_argv
from server.engine_rebuild import tool_progress
from server.engine_rebuild.tools.stoppable import command_result, run_command
from server.engine_rebuild.task_runners import (
    background_property,
    background_sentence,
    scratch_sentence,
    start_shell_task,
)

__all__ = ["BashTool", "label_property", "label_sentence", "time_limit_sentence"]


# liveout-a (A1/A2): every shell call carries a one-line `description` the model writes --
# what the command does and why. The card the person watches and the approval card show
# it BESIDE the command (js/components/tool-card-title.js); it is never run, never read by
# the command classifier or the A3 reviewer, and a call without it is never refused (the
# card falls back to the command). Shared with powershell_tool.py so both say the same.
_LABEL_ASK = ("one line of 5 to 12 words, active voice, saying what the command does and "
              "why, in words the person understands")


def label_property() -> dict:
    """The `description` input property both shell tools declare."""
    return {
        "type": "string",
        "description": (f"What this command does and why: {_LABEL_ASK}, with no command "
                        "syntax. Shown to the person beside the command; never run."),
    }


def label_sentence() -> str:
    return (f"Give every call a description: {_LABEL_ASK}. For example \"Find how the relay "
            "loads its config\" or \"Run the parser tests after the fix\". Use no command syntax "
            "in it. The person sees it on the command's card, beside the command itself.")


def _seconds(value: float) -> str:
    if isinstance(value, int):           # never through float: a huge int would overflow
        return f"{value}s"
    return f"{int(value)}s" if float(value).is_integer() else f"{value:g}s"


def time_limit_sentence(key: str, what: str) -> str:
    """The time-limit sentence, built from the person's resolved time limit for *key*
    (timeout_config.stated_timeout: read once, again only after a change in Settings, so
    the tools block is not rewritten per request) -- never a typed number, so the text
    cannot drift from the value the run uses and the Settings panel shows."""
    shipped = entry_for(key).default_timeout_seconds
    value = stated_timeout(key)
    if value is None:
        return (f"Without timeout_sec, {what} run with no time limit: the person turned the "
                "limit off in Settings.")
    if value == shipped:
        return (f"Without timeout_sec, the person's time limit for {what} applies: "
                f"{_seconds(shipped)} as shipped, a setting they can change or turn off in "
                "Settings.")
    return (f"Without timeout_sec, the person's time limit for {what} applies: "
            f"{_seconds(value)}, as the person set it in Settings, where they can change it "
            "or turn it off.")


# The ceiling is the USER'S, not ours. Its shipped default (180s -- LA-directed
# 2026-07-26, the 3-minute tool floor) now lives once in timeout_config's
# registry, where the Settings panel can move it or remove it entirely. No
# literal here: a copy kept beside the consumer is free to drift from the value
# the panel shows.
#
# The per-call `timeout_sec` parameter is unchanged -- the resolver supplies the
# DEFAULT, not a cap on what a single call may ask for.


class BashTool(BaseTool):
    """Run a shell command string and return its captured output."""

    # liveout-a fix 1: the label is the model's words ABOUT the call, not the call, so the
    # permission fingerprint (permission_engine._fingerprint) drops it: a person's Recently
    # Blocked pass matches the same command however the model labels it.
    display_only_params: tuple[str, ...] = ("description",)

    @property
    def name(self) -> str:
        return "bash"

    def description(self) -> str:
        return (
            "Run a single shell command string in the session working directory. "
            "Output is captured as a labelled block (STDOUT, STDERR, EXIT CODE). "
            f"{time_limit_sentence('bash', 'bash commands')} "
            "Non-zero exit codes surface as error results. "
            f"{label_sentence()} {background_sentence()} {scratch_sentence()}"
        )

    def input_schema(self) -> dict:
        # `description` is listed in `required` as the strong ask the LA ruled; the
        # dispatcher never enforces it (it schema-checks StructuredOutputTool only).
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to execute.",
                },
                "description": label_property(),
                "timeout_sec": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum runtime in seconds before the process is killed.",
                },
                "run_in_background": background_property(),
            },
            "required": ["command", "description"],
        }

    def non_path_class(self) -> str:
        return (
            "command executor -- a path inside the command string is reached by the "
            "bash AST walker and the shell effect resolver, never by this floor; "
            "timeout_sec is a duration; description is display text, never run; "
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
        command = params["command"]
        timeout = params.get("timeout_sec", resolve_timeout("bash"))

        # Resolve the real bash executable and build an explicit argv so we
        # never fall into cmd.exe on Windows. See shell_provider.py for the
        # resolution ladder (env override -> Git-Bash -> WSL -> POSIX).
        # stopall-d: under WSL the argv records the command's Linux pid, and
        # inside_kill ends it there on Stop (killing wsl.exe does not).
        try:
            argv, inside_kill = get_stoppable_bash_argv(command)
        except RuntimeError as exc:
            return ToolResult(content=f"bash execution failed: {exc}", is_error=True)

        # subprocess.run requires cwd in native OS form (Windows CreateProcess
        # rejects /c/foo/bar). Git-Bash inherits the native cwd and exposes it
        # inside the shell as POSIX via its own MSYS translation layer, so we
        # keep ctx.working_dir untouched for the subprocess call. The
        # to_posix_path helper on ShellProvider is retained for callers that
        # need to embed a working-dir reference INSIDE the bash command string.
        working_dir = ctx.working_dir
        if params.get("run_in_background") is True:   # bgrun: a task id at once, no undo
            return start_shell_task(ctx, params, argv, shell="bash", inside_kill=inside_kill,
                                    env=scrubbed_child_env())

        # stopall-d: the person's Stop (ctx.cancel) ends the command's whole process
        # tree at once. shellrecord: the recording window around it saves what the
        # command changes for undo, still takes its second look after a kill, and
        # never breaks the command (bash_mutation_recorder.record_around).
        def start() -> ToolResult:
            try:
                run = run_command(argv, cwd=working_dir, timeout=timeout,
                                  env=scrubbed_child_env(), cancel=ctx.cancel,
                                  inside_kill=inside_kill,
                                  on_output=tool_progress.sink(ctx))  # liveout B1: live lines
            except OSError as exc:
                return ToolResult(content=f"bash execution failed: {exc}", is_error=True)
            # The dispatcher is the one cut (result_show): handed back whole.
            return command_result(run, what="bash command", timeout=timeout)

        return record_around(ctx, command, start, what="bash command")
