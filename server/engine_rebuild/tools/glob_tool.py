"""GlobTool -- path-pattern enumeration rooted at the session working directory.

searchfloor: the names listed come from ``search_walk``, the walker grep uses.
A credential FILE inside the project is still listed, marked, because listing a
name opens nothing; names inside a key folder are not listed (the folder is
shown, marked); a name in an operating-system folder is listed, marked; with
read confinement on, nothing outside the project is listed. Anything left out is said in plain words at the end
(guide: docs/Master-Project-Guide/rebuild/backend/tools/glob-tool.md).
"""
from __future__ import annotations

from pathlib import Path

from server.engine_rebuild.confinement.secret_paths import in_secret_directory
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools import search_walk
from server.engine_rebuild.tools.stoppable import stop_requested

__all__ = ["GlobTool"]

_MARK = "  (credential file: its contents are blocked)"
_DIR_MARK = "  (credential folder: its contents are blocked)"
_SYS_MARK = "  (operating-system file: its contents are blocked)"
_SYS_DIR_MARK = "  (operating-system folder: its contents are blocked)"


class GlobTool(BaseTool):
    """Enumerate filesystem paths matching a shell-style glob pattern."""

    @property
    def name(self) -> str:
        return "glob"

    def description(self) -> str:
        return (
            "List filesystem paths matching a shell-style glob pattern rooted at "
            "the session working directory. Use ** to recurse. Results are "
            "alphabetically sorted, one path per line, relative to the root. "
            "Credential files are listed with a mark and their contents stay "
            "blocked; anything left out is named in a line at the end."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob expression (supports ** for recursion).",
                },
            },
            "required": ["pattern"],
        }

    def non_path_class(self) -> str:
        return (
            "pattern is a glob expression the tool itself roots at the session working "
            "directory -- the caller names no path this floor could resolve"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            return ValidationResult.fail("parameter 'pattern' must be a non-empty string")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        root = Path(ctx.working_dir)
        confined = search_walk.read_confinement_on()
        try:
            walked = search_walk.walk(
                root, params["pattern"], confined=confined,
                stop=lambda: stop_requested(getattr(ctx, "cancel", None)), files_only=False,
            )
        except Exception as exc:
            return ToolResult(content=f"glob failed: {exc}", is_error=True)

        hits = [(h.spelled, "") for h in walked.paths]
        outside = hidden = 0
        # A credential or operating-system NAME is listed, marked (listing opens
        # nothing, and a model that knows `.env` exists will not guess at it) --
        # unless confinement keeps it out, or it sits inside a key folder.
        blocked = ([(h, "system") for h in walked.skipped_system]
                   + [(h, "secret") for h in walked.skipped_secret])
        for hit, kind in blocked:
            if confined and not search_walk.inside_root(hit.resolved, root):
                outside += 1
            elif kind == "secret" and _in_key_folder(hit.spelled.parent, hit.resolved.parent):
                hidden += 1
            else:
                hits.append((hit.spelled, _mark(hit, kind)))
        lines = [search_walk.display(p, root) + mark for p, mark in sorted(hits)]
        notes = search_walk.skip_lines(walked, secret=0, system=0, outside_extra=outside,
                                       hidden_names=hidden, narrow="a narrower pattern")
        return search_walk.finish(lines, notes, self.max_result_chars)


def _in_key_folder(*paths: Path) -> bool:
    """True when a path is a key folder or inside one (``.ssh``, or an innocent
    link into one) -- spelled or resolved. A folder only NAMED like a credential
    file (``.env.d``) is not: its files are judged by their own names."""
    return any(in_secret_directory(p) for p in paths)


def _mark(hit: search_walk.Hit, kind: str) -> str:
    folder = search_walk.is_dir(hit.resolved)
    if kind == "system":
        return _SYS_DIR_MARK if folder else _SYS_MARK
    if not folder:
        return _MARK
    # A folder's contents are blocked only when it is a key folder; one merely
    # named like a credential file is listed plainly (its files are searched).
    return _DIR_MARK if _in_key_folder(hit.spelled, hit.resolved) else ""

