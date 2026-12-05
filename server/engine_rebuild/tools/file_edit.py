"""FileEditTool -- stages a string replacement (one match, or every match)."""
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
from server.engine_rebuild.staging import match_and_replace, view_text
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

__all__ = ["FileEditTool"]

logger = logging.getLogger(__name__)


def _wrap_envelope(summary: str, diff: FileDiff | None, session_id: str = "") -> str:
    """Compose the JSON envelope `{"summary": ..., "diff": ..., "session_id": ...}` payload.

    `summary` carries the human-readable confirmation or error text exactly
    as the prior plain-string output produced it -- summary-only consumers
    never observe the schema change. `diff` is the FileDiff payload when
    one is available, or `None` for failure paths and unsupported cases.
    `session_id` is the server-authoritative session identifier so the
    frontend can recover the correct namespace for revert lookups without
    relying on client-side globals that may reference a different engine's
    session scope.

    Raises any underlying serialization error so the caller can degrade
    gracefully to the plain summary string per the §11 graceful-degradation
    rule (the tool MUST NOT fail solely because the diff payload could not
    be serialized).
    """
    diff_payload = None if diff is None else json.loads(diff.to_json())
    envelope = {"summary": summary, "diff": diff_payload, "session_id": session_id}
    return json.dumps(envelope, ensure_ascii=False)


def _wrote_here(staging: object, path: str) -> bool:
    """True iff *staging* holds a full write of *path* from this reply."""
    check = getattr(staging, "has_staged_write", None)
    try:
        return callable(check) and check(path) is True
    except Exception:
        return False


def _gate(raw_path: str, key: str, ctx: ToolContext, staging: object) -> str | None:
    """The refusal words when the edit may not run, else None (readfresh F2).

    Never read: refused unless this reply wrote the whole file itself.
    Changed on disk since the read, or deleted since: "read it again".
    """
    state = freshness(ctx.recently_read_paths, key, staging)
    if state == NEVER_READ:
        if _wrote_here(staging, raw_path):
            return None
        return (
            f"edit blocked: {raw_path!r} has not been read in this session. "
            "Use file_read on the target path before editing to ensure "
            "the replacement targets current file contents."
        )
    return stale_refusal("edit", raw_path, state)


def _utf8_diff(
    staging: object, raw_path: str, target: Path, params: dict, replace_all: bool
) -> tuple[FileDiff | None, bool]:
    """The card diff for a UTF-8 file, computed BEFORE staging.

    From the staging area's view of the file (earlier staged ops first, disk
    second) and the same matcher stage_edit uses, so the card shows exactly
    this edit, through read_text's newline view. Best-effort: (None, True)
    on any failure, so the success path degrades to the plain summary.
    """
    try:
        old_text = view_text(staging, raw_path, target)
        if old_text is None:
            raise FileNotFoundError(raw_path)
        new_text, _count = match_and_replace(
            old_text, params["old_str"], params["new_str"], replace_all
        )
        return compute_unified_diff(
            old=newline_view(old_text),
            new=newline_view(new_text),
            path=raw_path,
            operation="edit",
        ), False
    except Exception as exc:
        logger.debug("file_edit pre-stage diff computation failed for %r: %r", raw_path, exc)
        return None, True


def _encoded_edit(
    staging: object, raw_path: str, target: Path, params: dict, replace_all: bool
) -> tuple[int, FileDiff | None] | None:
    """Stage an edit of a non-UTF-8 text file in its own encoding (readfresh F5).

    None = the file is UTF-8 (or not text, or missing) and the caller stages
    as before. Otherwise the replaced text is encoded back as the file was
    (a UTF-16 file stays UTF-16 with its byte-order mark) and staged whole;
    returns (match count, diff or None). Raises ValueError in plain words.
    """
    try:
        data = staged_bytes(staging, raw_path, target)
        old_text, enc = decode_text(data) if data is not None else (None, None)
    except (NotTextError, OSError):
        return None
    if enc is None or enc.codec == "utf-8":
        return None
    new_text, count = match_and_replace(old_text, params["old_str"], params["new_str"], replace_all)
    payload = encode_text(new_text, enc)
    diff = None
    try:
        diff = compute_unified_diff(
            old=newline_view(old_text), new=newline_view(new_text),
            path=raw_path, operation="edit",
        )
    except Exception as exc:  # the card is best-effort
        logger.debug("file_edit diff failed for %r: %r", raw_path, exc)
    staging.stage_write(raw_path, payload)
    return count, diff


class FileEditTool(BaseTool):
    """Queue a targeted substring replacement in an existing file.

    The staging area computes the post-replacement bytes at stage time
    from its staged view of the file (earlier edits in the same reply
    first, disk second), so a chain of edits builds on itself. Ambiguous
    matches raise and the tool surfaces them as an error result rather
    than guessing; ``replace_all`` replaces every match instead.

    A prior file_read on the same path is required before any edit, unless
    this reply already staged a full write of the file (its whole text came
    from the model).
    """

    @property
    def name(self) -> str:
        return "file_edit"

    def description(self) -> str:
        return (
            "Replace exactly one occurrence of old_str with new_str in an "
            "existing text file; its encoding is kept. The match must be unique; ambiguous or "
            "missing matches are rejected so the model is forced to disambiguate. "
            "Set replace_all to true to replace every occurrence instead (for "
            "example a rename across the file). Edits in the same reply build on "
            "each other, and the file's line endings are kept: write old_str and "
            "new_str with plain newlines. A file_read on the target path must "
            "precede any edit in the same session. If old_str is not found, read the "
            "file again and correct old_str; do not fall back to rewriting the whole file."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_str": {"type": "string"},
                "new_str": {"type": "string"},
                "replace_all": {
                    "type": "boolean",
                    "description": (
                        "Replace every occurrence of old_str (default false: "
                        "exactly one must match)."
                    ),
                },
            },
            "required": ["path", "old_str", "new_str"],
        }

    def path_params(self) -> tuple[str, ...]:
        return ("path",)

    def non_path_class(self) -> str:
        return "old_str and new_str are literal text spans inside the file"

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip():
            return ValidationResult.fail("parameter 'path' must be a non-empty string")
        old_str = params.get("old_str")
        if not isinstance(old_str, str) or old_str == "":
            return ValidationResult.fail("parameter 'old_str' must be a non-empty string")
        new_str = params.get("new_str")
        if not isinstance(new_str, str):
            return ValidationResult.fail("parameter 'new_str' must be a string")
        if not isinstance(params.get("replace_all", False), bool):
            return ValidationResult.fail("parameter 'replace_all' must be true or false")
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
                "file_edit envelope serialization failed; "
                "falling back to plain summary: %r",
                exc,
            )
            content = summary
        return ToolResult(content=content, is_error=is_error)

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        # Prior-read gate: resolve path using the same normalization that
        # FileReadTool uses when recording (str(target.absolute())), so the
        # lookup key is guaranteed to match the recorded key.
        raw_path = params["path"]
        target = Path(raw_path)
        if not target.is_absolute():
            target = Path(ctx.working_dir) / target
        resolved_key = str(target.absolute())

        staging = ctx.staging_area
        refusal = _gate(raw_path, resolved_key, ctx, staging)
        if refusal is not None:
            return self._emit_envelope(
                summary=refusal, diff=None, is_error=True, session_id=ctx.session_id or "",
            )

        if staging is None:
            return self._emit_envelope(
                summary="no staging area attached to tool context",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )

        replace_all = params.get("replace_all", False) is True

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
            encoded = _encoded_edit(staging, raw_path, target, params, replace_all)
            if encoded is not None:
                count, diff = encoded
                diff_compute_failed = diff is None
            else:
                diff, diff_compute_failed = _utf8_diff(
                    staging, raw_path, target, params, replace_all
                )
                count = staging.stage_edit(
                    params["path"], params["old_str"], params["new_str"], replace_all
                )
        except FileNotFoundError as exc:
            return self._emit_envelope(
                summary=f"edit target not found: {exc}",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )
        except ValueError as exc:
            return self._emit_envelope(
                summary=f"edit rejected: {exc}",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )
        except Exception as exc:
            return self._emit_envelope(
                summary=f"stage_edit failed: {exc}",
                diff=None,
                is_error=True,
                session_id=ctx.session_id or "",
            )
        # The AI's own change: its next edit (this reply or after the change
        # lands) is not refused as "changed since you read it" (readfresh F2).
        note_change(ctx.recently_read_paths, resolved_key, staged_view(staging, raw_path), staging)

        # Success path. If diff computation raised earlier, degrade to
        # plain summary string per the §11 graceful-degradation contract;
        # the underlying staging operation succeeded so is_error=False.
        count = count if isinstance(count, int) and count > 0 else 1
        noun = "occurrence" if count == 1 else "occurrences"
        success_summary = (
            f"staged edit to {params['path']!r} ({count} {noun} queued)"
        )
        if diff_compute_failed:
            return ToolResult(content=success_summary, is_error=False)
        return self._emit_envelope(
            summary=success_summary,
            diff=diff,
            is_error=False,
            session_id=ctx.session_id or "",
        )
