"""GrepTool -- regex content search across files rooted at ctx.working_dir.

searchfloor: the files searched come from ``search_walk`` only, so a credential
file or an operating-system file is never opened (in any mode), read
confinement holds, a file over 5 MB is not read, a file whose path changed
between the walk and the read is not shown, and anything skipped is said in
plain words at the end of the result
(guide: docs/Master-Project-Guide/rebuild/backend/tools/grep-tool.md).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from server.engine_rebuild.confinement.path_spelling import resolve_plain
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools import search_walk
from server.engine_rebuild.tools.stoppable import stop_requested

__all__ = ["GrepTool"]


_VALID_OUTPUT_MODES = frozenset({"files_with_matches", "content"})

#: A file larger than this is counted and not read (plan S2).
MAX_FILE_BYTES = 5 * 1024 * 1024


class GrepTool(BaseTool):
    """Regex search across UTF-8 text files rooted at the session working directory."""

    @property
    def name(self) -> str:
        return "grep"

    def description(self) -> str:
        return (
            "Search files for a Python-compatible regular expression. "
            "Output mode 'files_with_matches' (default) returns one path per "
            "line; 'content' returns each matching line prefixed with its "
            "relative file path and line number. Restrict the search with an "
            "optional glob filter in the 'include' parameter. Files that hold "
            "credentials are never searched; when files are skipped, the result "
            "ends with a line saying how many and why."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Regular expression to search for.",
                },
                "include": {
                    "type": "string",
                    "description": "Optional glob filter limiting which files are scanned.",
                },
                "output_mode": {
                    "type": "string",
                    "enum": sorted(_VALID_OUTPUT_MODES),
                    "description": "files_with_matches (default) or content.",
                },
            },
            "required": ["pattern"],
        }

    def non_path_class(self) -> str:
        return (
            "pattern, include and output_mode are a search regex, a filename filter and "
            "an output selector, all rooted by the tool at the session working "
            "directory"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            return ValidationResult.fail("parameter 'pattern' must be a non-empty string")
        include = params.get("include")
        if include is not None and not isinstance(include, str):
            return ValidationResult.fail("parameter 'include' must be a string when provided")
        mode = params.get("output_mode")
        if mode is not None and mode not in _VALID_OUTPUT_MODES:
            return ValidationResult.fail(
                f"parameter 'output_mode' must be one of {sorted(_VALID_OUTPUT_MODES)}"
            )
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        root = Path(ctx.working_dir)
        pattern_str = params["pattern"]
        include = params.get("include") or "**/*"
        output_mode = params.get("output_mode", "files_with_matches")
        cancel = getattr(ctx, "cancel", None)   # None outside a turn

        try:
            regex = re.compile(pattern_str)
        except re.error as exc:
            return ToolResult(content=f"invalid regex: {exc}", is_error=True)

        # searchfloor: candidates come from the one walker, judged against the
        # secret floor and read confinement BEFORE any sort or read (plan S1/S2).
        try:
            walked = search_walk.walk(
                root, include, confined=search_walk.read_confinement_on(),
                stop=lambda: stop_requested(cancel),
            )
        except Exception as exc:
            return ToolResult(content=f"include glob failed: {exc}", is_error=True)

        matched: list[str] = []
        content_lines: list[str] = []
        big = unreadable = searched = 0
        for hit in sorted(walked.paths, key=lambda h: h.spelled):
            if stop_requested(cancel):
                walked.stopped = True
                break
            try:
                if hit.resolved.stat().st_size > MAX_FILE_BYTES:
                    big += 1
                    continue
                # The JUDGED path is the one read, never the spelling again.
                text, identity = _read_judged(hit.resolved)
            except _TooBig:
                big += 1
                continue
            except UnicodeDecodeError:
                continue                     # a binary file, as before
            except OSError:
                unreadable += 1
                continue
            rel = search_walk.display(hit.spelled, root)
            lines = [f"{rel}:{idx}:{line}"
                     for idx, line in enumerate(text.splitlines(), start=1)
                     if regex.search(line)]
            if lines and not _still_the_judged_file(hit.resolved, identity):
                unreadable += 1              # swapped between judgment and read
                continue
            searched += 1
            if lines:
                matched.append(rel)
                if output_mode == "content":
                    content_lines.extend(lines)

        notes = search_walk.skip_lines(walked, big=big, unreadable=unreadable,
                                       searched=searched)
        body = content_lines if output_mode == "content" else matched
        return search_walk.finish(body, notes, self.max_result_chars)


class _TooBig(Exception):
    """The file grew past MAX_FILE_BYTES between the size check and the read."""


def _read_judged(path: Path):
    """``(text, identity)`` of the file at the judged *path*. The size is
    checked again on the open handle and the read is bounded, so a file that
    grew is counted, not read whole. ``identity`` pins the opened file."""
    with open(path, "rb") as fh:
        st = os.fstat(fh.fileno())
        data = fh.read(MAX_FILE_BYTES + 1)
    if st.st_size > MAX_FILE_BYTES or len(data) > MAX_FILE_BYTES:
        raise _TooBig()
    return data.decode("utf-8"), (st.st_dev, st.st_ino)


def _still_the_judged_file(judged: Path, identity) -> bool:
    """True when the judged path still resolves to itself (no folder on it was
    swapped for a link since the walk) AND names the file that was read. Run
    only for a file with hits: nothing else is ever shown."""
    try:
        now = resolve_plain(judged)
        st = os.stat(now)
    except Exception:  # cannot be told: never shown
        return False
    return now == judged and (st.st_dev, st.st_ino) == identity
