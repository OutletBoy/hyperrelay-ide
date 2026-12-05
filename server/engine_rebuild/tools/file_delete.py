"""FileDeleteTool -- stages a file deletion through the session StagingArea."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from server.engine_rebuild.session_read_tracker import (
    NEVER_READ,
    freshness,
    note_change,
    stale_refusal,
)
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["FileDeleteTool"]

logger = logging.getLogger(__name__)


class FileDeleteTool(BaseTool):
    """Record a file deletion against the session staging area.

    The staging system captures the file's current content as a backup
    before deleting, so the revert system can recreate the file if the
    user undoes the deletion.
    """

    @property
    def name(self) -> str:
        return "file_delete"

    def description(self) -> str:
        return (
            "Delete a file from the workspace. The file's content is backed up "
            "so the deletion can be reverted. A file_read on the target path "
            "must precede any delete in the same session."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative or absolute path of the file to delete.",
                },
            },
            "required": ["path"],
        }

    def path_params(self) -> tuple[str, ...]:
        return ("path",)

    def non_path_class(self) -> str:
        return "no other parameters -- the path is the whole input surface"

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            return ValidationResult.fail("parameter 'path' must be a non-empty string")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return True

    def stages_writes(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        raw_path = params["path"]
        target = Path(raw_path)
        if not target.is_absolute():
            target = Path(ctx.working_dir) / target
        resolved_key = str(target.absolute())

        if not target.exists():
            return ToolResult(
                content=json.dumps({
                    "summary": f"file not found: {raw_path}",
                    "deleted": False,
                }),
                is_error=True,
            )

        # readfresh F2: never read -> refused as before; changed on disk since
        # the read (another editor, another device) -> "read it again".
        state = freshness(ctx.recently_read_paths, resolved_key, getattr(ctx, "staging_area", None))
        if state == NEVER_READ:
            refusal = (
                f"delete blocked: {raw_path!r} has not been read in this session. "
                "Use file_read on the target path before deleting to confirm "
                "you are removing the correct file."
            )
        else:
            refusal = stale_refusal("delete", raw_path, state)
        if refusal is not None:
            return ToolResult(
                content=json.dumps({"summary": refusal, "deleted": False}),
                is_error=True,
            )

        staging = ctx.staging_area
        if staging is None:
            return ToolResult(
                content=json.dumps({
                    "summary": "no staging area attached to tool context",
                    "deleted": False,
                }),
                is_error=True,
            )

        try:
            staging.set_session_context(ctx.session_id)
        except AttributeError:
            pass

        try:
            staging.stage_delete(raw_path)
        except FileNotFoundError:
            return ToolResult(
                content=json.dumps({
                    "summary": f"file not found: {raw_path}",
                    "deleted": False,
                }),
                is_error=True,
            )
        except Exception as exc:
            return ToolResult(
                content=json.dumps({
                    "summary": f"stage_delete failed: {exc}",
                    "deleted": False,
                }),
                is_error=True,
            )

        note_change(ctx.recently_read_paths, resolved_key, None, staging)
        return ToolResult(
            content=json.dumps({
                "summary": f"staged deletion of {raw_path!r} (queued for commit)",
                "deleted": True,
                "session_id": ctx.session_id or "",
            }),
            is_error=False,
        )
