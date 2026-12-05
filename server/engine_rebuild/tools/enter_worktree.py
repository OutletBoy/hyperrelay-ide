"""
enter_worktree.py -- provision an isolated git worktree for the session.

Hidden from the model by default (is_enabled() returns False) until the worktree pair is fixed (worktreefix).
Set HYPERRELAY_EXPOSE_PENDING_STUBS=1 to surface it during integration testing.
"""

from __future__ import annotations

from server.engine_rebuild import worktree_manager
from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


class EnterWorktreeTool(BaseTool):
    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "enter_worktree"

    def description(self) -> str:
        return (
            "Create an isolated git worktree bound to the current session. "
            "Returns the worktree path and branch name. Use exit_worktree "
            "to merge or discard when finished."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "base_branch": {
                    "type": "string",
                    "description": "Branch to branch off from. Defaults to master.",
                },
            },
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "base_branch is a git branch name; the worktree directory is chosen by the "
            "tool, never named by the caller"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        base = params.get("base_branch")
        if base is not None and not isinstance(base, str):
            return ValidationResult.fail("base_branch must be a string when provided")
        if not ctx.session_id:
            return ValidationResult.fail("session_id missing on context")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        base = params.get("base_branch") or "master"
        try:
            handle = worktree_manager.create_worktree(
                session_id=ctx.session_id,
                repo_root=ctx.working_dir,
                base_branch=base,
            )
        except worktree_manager.WorktreeError as exc:
            return self._enforce_result_limit(
                ToolResult(content=str(exc), is_error=True)
            )
        body = (
            f"Worktree ready.\n"
            f"  path:   {handle.path}\n"
            f"  branch: {handle.branch}\n"
            f"  base:   {base}"
        )
        return self._enforce_result_limit(ToolResult(content=body))
