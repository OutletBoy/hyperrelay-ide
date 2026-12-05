"""ReplTool -- sandboxed Python snippet execution via subprocess."""
from __future__ import annotations

import sys

from server.engine_rebuild.confinement.child_env import scrubbed_child_env
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild import tool_progress
from server.engine_rebuild.tools.bash_mutation_recorder import record_around
from server.engine_rebuild.tools.bash_tool import time_limit_sentence
from server.engine_rebuild.tools.stoppable import command_result, run_command

__all__ = ["ReplTool"]


# The ceiling is the USER'S, not ours. Its shipped default (300s -- LA-directed
# 2026-07-26, up from a 60s that aborted real work mid-run) now lives once in
# timeout_config's registry, where the Settings panel can move it or remove it
# entirely. No literal here: a copy kept beside the consumer is a copy free to
# drift from the value the panel shows.
#
# The per-call `timeout_sec` parameter is unchanged -- the resolver supplies the
# DEFAULT, not a cap on what a single call may ask for.


class ReplTool(BaseTool):
    """Execute a Python snippet in a fresh subprocess and return captured output."""

    @property
    def name(self) -> str:
        return "repl"

    def description(self) -> str:
        return (
            "Run a Python snippet in a fresh interpreter subprocess rooted at "
            "the session working directory. Output is captured as STDOUT / "
            "STDERR / EXIT CODE. Uncaught exceptions inside the snippet exit "
            "non-zero and surface as error results. "
            f"{time_limit_sentence('repl', 'Python snippets')} "
            "Pass a larger timeout_sec for long-running work."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source to execute.",
                },
                "timeout_sec": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum runtime in seconds.",
                },
            },
            "required": ["code"],
        }

    def non_path_class(self) -> str:
        return (
            "code executor -- a path inside the code string is reached by the "
            "catastrophic-payload floor and the protected-surface scan, never by this "
            "floor; timeout_sec is a duration"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        code = params.get("code")
        if not isinstance(code, str) or not code.strip():
            return ValidationResult.fail("parameter 'code' must be a non-empty string")
        if "timeout_sec" in params:
            t = params["timeout_sec"]
            if not isinstance(t, int) or t < 1:
                return ValidationResult.fail("parameter 'timeout_sec' must be a positive integer")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return True

    @property
    def requires_approval(self) -> bool:
        # SECURITY DECLARATION (Epic A hotfix RIDER A; mode-aware since C2 Slice B). repl runs
        # arbitrary code in a child subprocess; the permission classifier cannot inspect that
        # payload (repl is not "bash" -> it skips _classify_bash: no danger-table coverage, no
        # network axis). This True keeps repl cards-by-default.
        #
        # C2 Slice B made the veto MODE-AWARE (spec sec.6): repl cards in every mode EXCEPT
        # BYPASS. apply_yolo treats requires_approval as an absolute veto ONLY when
        # effective_mode != 'bypass'; in BYPASS (true yolo) the override lets repl auto-run, and
        # the sec.3.4 catastrophic floor + the repl catastrophic speed-bump (permission_engine
        # _repl_payload_is_catastrophic) + the per-entry (stateless) consent modal govern instead of the card.
        # ADR-029 sanctioned tripwire-evolution: tests/sprint12.8/test_repl_requires_approval_floor.py
        # asserts the EVOLVED rule (cards unless BYPASS; BYPASS keeps the floor + speed-bump). Do
        # NOT restore an unconditional veto -- that regresses the BYPASS-override.
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        code = params["code"]
        timeout = params.get("timeout_sec", resolve_timeout("repl"))

        # stopall-d: the person's Stop (ctx.cancel) ends the whole process tree.
        # shellrecord: recorded for undo like bash (bash_mutation_recorder.record_around).
        def start() -> ToolResult:
            try:
                run = run_command([sys.executable, "-c", code], cwd=ctx.working_dir,
                                  timeout=timeout, env=scrubbed_child_env(), cancel=ctx.cancel,
                                  on_output=tool_progress.sink(ctx))  # liveout B1: live lines
            except OSError as exc:
                return ToolResult(content=f"repl execution failed: {exc}", is_error=True)
            return command_result(run, what="repl snippet", timeout=timeout)  # whole

        return record_around(ctx, code, start, what="repl snippet")
