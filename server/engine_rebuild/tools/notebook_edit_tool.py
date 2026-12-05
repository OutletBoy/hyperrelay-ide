"""notebook_edit_tool.py -- Jupyter notebook cell editor (stub).

Real wiring is deferred to a future sprint when Jupyter integration is available.

Hidden from the model by default (is_enabled() returns False) until Jupyter integration ships.
Set HYPERRELAY_EXPOSE_PENDING_STUBS=1 to surface it during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["NotebookEditTool"]

_VALID_ACTIONS = frozenset({"append_cell", "update_cell", "delete_cell"})
_VALID_CELL_TYPES = frozenset({"code", "markdown", "raw"})


class NotebookEditTool(BaseTool):
    """Create, update, or remove cells in a Jupyter notebook -- stub pending Jupyter sprint."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "notebook_edit"

    def description(self) -> str:
        return (
            "Create, update, or remove cells in a Jupyter notebook file on the local "
            "filesystem. Supports code cells, markdown cells, and raw cells. The target "
            "file must be a valid .ipynb document; this tool does not create new notebook "
            "files from scratch."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "notebook_path": {
                    "type": "string",
                    "description": "Absolute path to the target .ipynb file.",
                },
                "action": {
                    "type": "string",
                    "enum": ["append_cell", "update_cell", "delete_cell"],
                    "description": "Operation to perform on the notebook.",
                },
                "cell_index": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Zero-based index of the cell to update or delete. Required for update_cell and delete_cell.",
                },
                "source": {
                    "type": "string",
                    "description": "Cell content. Required for append_cell and update_cell.",
                },
                "cell_type": {
                    "type": "string",
                    "enum": ["code", "markdown", "raw"],
                    "description": "Type of cell to create. Defaults to 'code'. Applies to append_cell only.",
                },
            },
            "required": ["notebook_path", "action"],
        }

    def path_params(self) -> tuple[str, ...]:
        """``notebook_path`` is a filesystem path and must reach ``_validate_path``.

        This declaration is the fix for census row B7: the key sat outside the
        permission engine's module vocabulary, so the floor never saw it and a
        notebook_edit at a system root carded instead of blocking -- then got
        auto-promoted in auto modes."""
        return ("notebook_path",)

    def non_path_params(self) -> tuple[str, ...]:
        return ("source",)

    def non_path_class(self) -> str:
        return (
            "source, cell_index, cell_type and action address a cell INSIDE the "
            "notebook named by notebook_path -- payload and selectors, not paths"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        notebook_path = params.get("notebook_path")
        if not isinstance(notebook_path, str) or not notebook_path.strip():
            return ValidationResult.fail("parameter 'notebook_path' must be a non-empty string")
        action = params.get("action")
        if action not in _VALID_ACTIONS:
            return ValidationResult.fail(
                f"parameter 'action' must be one of: {sorted(_VALID_ACTIONS)}"
            )
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "NotebookEditTool: Jupyter notebook integration not yet available. "
                "Wiring is deferred to a future sprint."
            ),
            is_error=True,
        )
