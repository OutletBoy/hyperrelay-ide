"""result_fetch.py -- paged read-back of this session's offloaded tool results.

Spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md sec-4 (R4a);
resultorder O4 (docs/PLANS/ide-product/2026-11-19-resultorder-a-long-result-is-kept-whole-and-a-cut-says-so.md).

When the dispatcher stores a long result, the model reads a placeholder (or,
for an error, a marker line) naming the result's HANDLE ("r1"). This tool
loads the stored body back by that handle -- or by the call's tool_use_id --
paged so a fetched chunk always fits inline. Session-scoped self-data only:
the store key embeds ctx.session_id, so one session can never read another
session's results, and a handle is read only through its grammar, never as a
path. No file paths or store internals appear in the returned text.
"""
from __future__ import annotations

from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["ResultFetchTool"]

# Page size ceiling. Sits under max_result_chars (20K) with headroom for the
# paging header so a fetched chunk is never truncated by the tool's own cap
# and never re-enters the offload path (allow_offload=False belt-and-braces).
_PAGE_CAP = 18_000
_KEYS = ("handle", "tool_use_id")


class ResultFetchTool(BaseTool):
    """Read back one offloaded result of THIS session, in pages."""

    allow_offload = False
    max_result_chars = 20_000

    @property
    def name(self) -> str:
        return "result_fetch"

    def description(self) -> str:
        return (
            "Retrieve the full text of one of this session's earlier tool "
            "results that was moved to the external result store (you saw a "
            "notice naming its handle, like \"r1\"). Pass that handle; the "
            "tool_use_id of the earlier call works too. Large bodies return in "
            "pages: use offset (character position) and max_chars to walk "
            "through them; each page reports how much remains. Only results "
            "from this session are retrievable."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "handle": {
                    "type": "string",
                    "description": (
                        "The stored result's handle, as the notice named it "
                        "(for example \"r1\")."
                    ),
                },
                "tool_use_id": {
                    "type": "string",
                    "description": (
                        "Instead of a handle: the id of the earlier tool call "
                        "whose stored output should be read back."
                    ),
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Character position to start the page at (default 0).",
                },
                "max_chars": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        f"Page size in characters (default and ceiling {_PAGE_CAP})."
                    ),
                },
            },
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "handle and tool_use_id address a stored result (a handle is read only "
            "through its r<number> grammar) and offset and max_chars window it; the "
            "store's own location is never caller-named"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        for key in _KEYS:
            value = params.get(key)
            if value is not None and not isinstance(value, str):
                return ValidationResult.fail(f"parameter '{key}' must be a string")
        if not any((params.get(key) or "").strip() for key in _KEYS):
            return ValidationResult.fail(
                "parameter 'handle' (or 'tool_use_id') must be a non-empty string"
            )
        offset = params.get("offset")
        if offset is not None and (not isinstance(offset, int) or offset < 0):
            return ValidationResult.fail(
                "parameter 'offset' must be a non-negative integer"
            )
        max_chars = params.get("max_chars")
        if max_chars is not None and (not isinstance(max_chars, int) or max_chars < 1):
            return ValidationResult.fail(
                "parameter 'max_chars' must be a positive integer"
            )
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        storage = ctx.result_storage
        if storage is None:
            return ToolResult(
                content=(
                    "The external result store is not available in this "
                    "session, so stored results cannot be read back here."
                ),
                is_error=True,
            )

        key = next((params[k].strip() for k in _KEYS if (params.get(k) or "").strip()), "")
        try:
            found = storage.load_by_key(ctx.session_id, key)
        except Exception as exc:  # store defect surfaces honestly, never raises out
            return ToolResult(
                content=f"Reading the stored result failed: {exc!r}.",
                is_error=True,
            )
        if found is None:
            return ToolResult(
                content=(
                    f"There is no stored result {key[:100]!r} in this session. "
                    "Only results that were moved to the external store (you "
                    "received a notice naming their handle) can be read back."
                ),
                is_error=True,
            )

        handle, content = found
        offset = params.get("offset") or 0
        max_chars = min(params.get("max_chars") or _PAGE_CAP, _PAGE_CAP)
        total = len(content)
        chunk = content[offset:offset + max_chars]
        end = offset + len(chunk)
        more = "yes" if end < total else "no"
        header = (
            f"[stored result {handle or key}: chars {offset}-{end} of {total}; "
            f"more={more}]\n"
        )
        return ToolResult(content=header + chunk)
