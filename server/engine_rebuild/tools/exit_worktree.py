# server/engine_rebuild/tools/exit_worktree.py
"""
exit_worktree.py -- finalize the session's git worktree via merge or discard.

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

_VALID_ACTIONS = ("merge", "discard")


class ExitWorktreeTool(BaseTool):
    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "exit_worktree"

    def description(self) -> str:
        return (
            "Close the session's git worktree. action=merge folds the worktree "
            "branch into target_branch (default master) and deletes the worktree. "
            "action=discard deletes the worktree without keeping any changes. "
            "When discarding a worktree that has uncommitted changes, pass "
            "discard_changes=true to confirm intentional data loss; without it "
            "the discard is blocked to prevent accidental work loss."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(_VALID_ACTIONS),
                    "description": "merge to keep changes, discard to throw them away.",
                },
                "target_branch": {
                    "type": "string",
                    "description": "Branch to merge into when action=merge. Defaults to master.",
                },
                "discard_changes": {
                    "type": "boolean",
                    "description": (
                        "When action=discard, set to true to confirm that uncommitted "
                        "changes in the worktree should be permanently discarded. "
                        "If the worktree is dirty and this flag is absent or false, "
                        "the operation is refused. Ignored when action=merge."
                    ),
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        }

    def non_path_params(self) -> tuple[str, ...]:
        return ("target_branch",)

    def non_path_class(self) -> str:
        return (
            "target_branch is a git branch name, not a filesystem path; action and "
            "discard_changes are the exit verb and its flag"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        action = params.get("action")
        if action not in _VALID_ACTIONS:
            return ValidationResult.fail(
                f"action must be one of {_VALID_ACTIONS}, got {action!r}"
            )
        target = params.get("target_branch")
        if target is not None and not isinstance(target, str):
            return ValidationResult.fail("target_branch must be a string when provided")
        discard_changes = params.get("discard_changes")
        if discard_changes is not None and not isinstance(discard_changes, bool):
            return ValidationResult.fail("discard_changes must be a boolean when provided")
        if not ctx.session_id:
            return ValidationResult.fail("session_id missing on context")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return params.get("action") == "discard"  # noqa: inherited signature

    def is_concurrency_safe(self, params: dict) -> bool:  # noqa: inherited signature
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        action = params.get("action")
        target = params.get("target_branch") or "master"
        try:
            if action == "discard":
                handle = worktree_manager.get_handle(ctx.session_id)
                if handle is None:
                    return self._enforce_result_limit(
                        ToolResult(
                            content=f"no active worktree for session {ctx.session_id!r}",
                            is_error=True,
                        )
                    )
                # Safety gate: refuse to destroy uncommitted work unless the
                # caller has explicitly confirmed with discard_changes=True.
                if (
                    not params.get("discard_changes", False)
                    and worktree_manager.worktree_has_uncommitted_changes(handle)
                ):
                    return self._enforce_result_limit(
                        ToolResult(
                            content=(
                                "discard blocked: the worktree has uncommitted changes. "
                                "Commit or stash your work first, or pass "
                                "discard_changes=true to permanently discard all "
                                "uncommitted changes."
                            ),
                            is_error=True,
                        )
                    )
                worktree_manager.discard_worktree(ctx.session_id)
                body = f"Worktree for session {ctx.session_id!r} discarded."
            else:
                sha = worktree_manager.merge_worktree(ctx.session_id, target_branch=target)
                body = (
                    f"Worktree merged into {target} at {sha}. "
                    f"Worktree branch and directory removed."
                )
        except worktree_manager.WorktreeError as exc:
            return self._enforce_result_limit(
                ToolResult(content=str(exc), is_error=True)
            )
        return self._enforce_result_limit(ToolResult(content=body))
