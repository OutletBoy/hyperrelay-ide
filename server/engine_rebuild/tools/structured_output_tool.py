"""structured_output_tool.py -- Forced-schema final answer for non-interactive sessions.

Constrains the model's final answer to a caller-supplied JSON schema. Only
appears in the tool set for non-interactive / SDK sessions -- interactive IDE
sessions never see this tool. The schema is injected per-session at
construction time so each caller can supply its own output shape without
mutating shared state.

Design:
  - Constructor injection: each session instantiates its own StructuredOutputTool
    with the caller's output_schema. Avoids singleton mutation and keeps every
    session's schema independent.
  - Enablement gate: is_enabled() returns False unless is_noninteractive=True was
    passed at construction. Prevents accidental exposure in interactive IDE runs.
  - Pass-through execute(): the model has already produced the structured
    payload conforming to the schema; this tool serializes it back as JSON
    for the dispatcher to capture.

Layer 3 (runtime JSON-schema validation of the execute() payload against the
injected schema) is deferred to Sprint 3L where the dispatcher already
performs input validation and has the natural home for the jsonschema
dependency per CLAUDE.md Section 4.6.3.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["StructuredOutputTool"]


_FALLBACK_SCHEMA: dict = {
    "type": "object",
    "properties": {},
    "description": (
        "Structured final-answer payload. When the session does not inject a "
        "caller-specific schema, any well-formed JSON object is accepted."
    ),
}


class StructuredOutputTool(BaseTool):
    """Emit the final answer as a JSON object conforming to the session schema."""

    def __init__(
        self,
        output_schema: Optional[dict] = None,
        is_noninteractive: bool = False,
    ) -> None:
        self._output_schema = output_schema
        self._is_noninteractive = is_noninteractive

    @property
    def name(self) -> str:
        return "structured_output"

    def description(self) -> str:
        return (
            "Emit the final answer as a JSON object that matches the schema "
            "supplied by the session caller. Use this as the last action in a "
            "non-interactive session when the consuming program expects a "
            "machine-parseable response rather than free-form prose. The "
            "payload must conform to the schema shown under this tool's input "
            "fields. This tool is only available in programmatic / SDK "
            "sessions; interactive conversations do not expose it."
        )

    def input_schema(self) -> dict:
        if self._output_schema is not None:
            return self._output_schema
        return _FALLBACK_SCHEMA

    def is_enabled(self) -> bool:
        return self._is_noninteractive

    def is_read_only(self, params: dict) -> bool:
        return True

    def non_path_class(self) -> str:
        return (
            "properties are supplied by the SESSION CALLER, not by the model, and this "
            "tool only serializes the payload back -- it opens nothing. A caller schema "
            "naming a path would still be that caller's own file surface, never one "
            "this tool resolves"
        )

    def validate(self, params: Any, ctx: ToolContext) -> ValidationResult:
        if not isinstance(params, dict):
            return ValidationResult.fail(
                "structured_output payload must be a JSON object"
            )
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        try:
            serialized = json.dumps(params, indent=2)
        except (TypeError, ValueError) as exc:
            return ToolResult(
                content=f"Failed to serialize structured output: {exc}",
                is_error=True,
            )
        return self._enforce_result_limit(ToolResult(content=serialized))
