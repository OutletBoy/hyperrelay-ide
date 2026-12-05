"""FileWriteTool -- stages a full-file write through the session StagingArea."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from server.engine_rebuild.edit_log import newline_view
from server.engine_rebuild.session_read_tracker import (
    NEVER_READ,
    freshness,
    note_change,
    stale_refusal,
)
from server.engine_rebuild.staging import view_text
from server.engine_rebuild.staging_text import keep_text_format
from server.engine_rebuild.tools.file_read import (
    NotTextError,
    decode_text,
    encode_text,
    staged_bytes,
    staged_view,
)
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools.file_diff import (
    FileDiff,
    compute_unified_diff,
)

__all__ = ["FileWriteTool"]

logger = logging.getLogger(__name__)


def _wrap_envelope(summary: str, diff: FileDiff | None, session_id: str = "") -> str:
    """Compose the JSON envelope `{"summary": ..., "diff": ..., "session_id": ...}` payload.

    Mirror of the helper in file_edit; kept module-local so each tool can
    fall back independently if its serialization path raises. `summary`
    carries the exact prior plain-string output; `diff` is the FileDiff
    payload when one is available, or `None` for failure paths. `session_id`
    is the server-authoritative session identifier so the frontend can recover
    the correct namespace for revert lookups without relying on client-side
    globals that may reference a different engine's session scope.
    """
    diff_payload = None if diff is None else json.loads(diff.to_json())
    envelope = {"summary": summary, "diff": diff_payload, "session_id": session_id}
    return json.dumps(envelope, ensure_ascii=False)


def _utf8_diff(
    staging: object, raw_path: str, target: Path, new_content: str
) -> tuple[FileDiff | None, bool]:
    """The card diff for a UTF-8 (or new) file, computed BEFORE staging.

    For creation the OLD content is empty; for overwrite it is the staging
    area's view (earlier staged ops first, disk second -- what stage_write
    captures as backup), through read_text's newline view. Best-effort:
    returns (None, True) on any failure so the success path degrades to the
    plain summary string per §11.
    """
    try:
        raw_old = view_text(staging, raw_path, target)
        kept_new = new_content if raw_old is None else keep_text_format(raw_old, new_content)
        return compute_unified_diff(
            old=newline_view(raw_old or ""),
            new=newline_view(kept_new),
            path=raw_path,
            operation="write",
        ), False
    except Exception as exc:
        logger.debug("file_write pre-stage diff computation failed for %r: %r", raw_path, exc)
        return None, True


class FileWriteTool(BaseTool):
    """Record a full-file write against the session staging area.

    The tool never touches disk directly. The dispatcher commits the
    staging area at end-of-turn so every file mutation in the turn
    lands atomically or not at all.

    A prior file_read on the same path is required before any write.
    This prevents the model from overwriting file contents it has not
    seen, protecting against silent data loss on unread state.
    """

    @property
    def name(self) -> str:
        return "file_write"

    def description(self) -> str:
        return (
            "Queue a full-file write operation against the session staging area. "
            "The target is created if it does not exist and overwritten if it does. "
            "Changes become visible only after the turn's staging commit succeeds. "
            "Over an existing file that uses Windows line endings (CRLF) or starts "
            "with a byte-order mark, the written text keeps them. "
            "A file_read on the target path must precede any write in the same session."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative or absolute target path.",
                },
                "content": {
                    "type": "string",
                    "description": "Full UTF-8 text body to write.",
                },
            },
            "required": ["path", "content"],
        }

    def path_params(self) -> tuple[str, ...]:
        return ("path",)

    def non_path_class(self) -> str:
        return "content is the file body to be written, not a filesystem path"

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            return ValidationResult.fail("parameter 'path' must be a non-empty string")
        content = params.get("content")
        if not isinstance(content, str):
            return ValidationResult.fail("parameter 'content' must be a string")
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return True

    def stages_writes(self, params: dict) -> bool:
        return True

    def _emit_envelope(
        self,
        summary: str,
        diff: FileDiff | None,
        is_error: bool,
        session_id: str = "",
    ) -> ToolResult:
        """Return a ToolResult whose content is the JSON envelope.

        Used when `diff` is either a real FileDiff (success) or a deliberate
        `None` carrying error context (failure paths that still want the
        envelope shape so frontend canRender returns false uniformly). The
        `session_id` field carries the server-authoritative session identifier
        so the frontend diff card can expose the correct revert namespace. On
        envelope serialization failure, falls back to the plain summary
        string -- the diff payload is best-effort and must never make the
        tool itself fail.
        """
        try:
            content = _wrap_envelope(summary, diff, session_id)
        except Exception as exc:
            logger.debug(
                "file_write envelope serialization failed; "
                "falling back to plain summary: %r",
                exc,
            )
            content = summary
        return ToolResult(content=content, is_error=is_error)

    def _gate(self, raw_path: str, target: Path, key: str, ctx: ToolContext) -> str | None:
        """The refusal words when the write may not land, else None (readfresh F2).

        Never read and existing: refused as before. Changed on disk since the
        read (another editor, another device) or deleted since: refused with
        "read it again". A new file nobody read is not refused.
        """
        state = freshness(ctx.recently_read_paths, key, getattr(ctx, "staging_area", None))
        if state == NEVER_READ:
            if not target.exists():
                return None
            return (
                f"write blocked: {raw_path!r} has not been read in this session. "
                "Use file_read on the target path before writing to avoid "
                "overwriting unseen content."
            )
        return stale_refusal("write", raw_path, state)

    def _stage_encoded(
        self, staging: object, raw_path: str, target: Path, content: str
    ) -> tuple[bool, FileDiff | None]:
        """Stage *content* in the encoding of a non-UTF-8 text file (readfresh F5).

        Returns (handled, diff): handled False = the file is new, UTF-8 or not
        text, and the caller stages as before. Raises ValueError when the
        new text does not fit the file's encoding.
        """
        try:
            data = staged_bytes(staging, raw_path, target)
            old_text, enc = decode_text(data) if data is not None else (None, None)
        except (NotTextError, OSError):
            return False, None
        if enc is None or enc.codec == "utf-8":
            return False, None
        kept = keep_text_format(old_text, content)
        payload = encode_text(kept, enc)
        diff = None
        try:
            diff = compute_unified_diff(
                old=newline_view(old_text), new=newline_view(kept),
                path=raw_path, operation="write",
            )
        except Exception as exc:  # the card is best-effort
            logger.debug("file_write diff failed for %r: %r", raw_path, exc)
        staging.stage_write(raw_path, payload)
        return True, diff

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        # Prior-read gate: resolve path using the same normalization that
        # FileReadTool uses when recording (str(target.absolute())); the
        # tracker folds spellings of one file together (path_key).
        raw_path = params["path"]
        target = Path(raw_path)
        if not target.is_absolute():
            target = Path(ctx.working_dir) / target
        resolved_key = str(target.absolute())

        refusal = self._gate(raw_path, target, resolved_key, ctx)
        if refusal is not None:
            return self._emit_envelope(
                summary=refusal, diff=None, is_error=True, session_id=ctx.session_id or "",
            )

        staging = ctx.staging_area
        if staging is None:
            return self._emit_envelope(
                summary="no staging area attached to tool context",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )

        new_content = params["content"]

        # Bind the active session to the staging area so the post-commit hook
        # can attribute the resulting FileEditRecord to the correct session.
        # The setter is idempotent within a turn -- multiple tools sharing
        # one staging area all assert the same session_id.
        try:
            staging.set_session_context(ctx.session_id)
        except AttributeError:
            # Older / mocked staging surfaces without the setter still commit
            # successfully; the EditLog simply does not populate. This guard
            # lets the test suite's MagicMock staging mocks continue to work.
            pass

        try:
            handled, diff = self._stage_encoded(staging, raw_path, target, new_content)
            diff_compute_failed = handled and diff is None
            if not handled:
                diff, diff_compute_failed = _utf8_diff(staging, raw_path, target, new_content)
                staging.stage_write(params["path"], new_content, keep_file_format=True)
        except ValueError as exc:
            return self._emit_envelope(
                summary=f"write rejected: {exc}",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )
        except Exception as exc:
            return self._emit_envelope(
                summary=f"stage_write failed: {exc}",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )
        # The AI's own change: its next edit (this reply or after the change
        # lands) is not refused as "changed since you read it" (readfresh F2).
        note_change(ctx.recently_read_paths, resolved_key, staged_view(staging, raw_path), staging)

        char_count = len(new_content)
        success_summary = (
            f"staged write to {params['path']!r} "
            f"({char_count} characters queued for commit)"
        )
        # Success path. If diff computation raised earlier, degrade to a
        # plain summary string per the §11 graceful-degradation contract;
        # the staging operation succeeded so is_error=False.
        if diff_compute_failed:
            return ToolResult(content=success_summary, is_error=False)
        return self._emit_envelope(
            summary=success_summary,
            diff=diff,
            is_error=False,
            session_id=ctx.session_id or "",
        )
