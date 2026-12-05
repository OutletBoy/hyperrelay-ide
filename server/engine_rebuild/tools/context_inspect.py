"""context_inspect.py -- read-only: the chat's true size, for the model.

Spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md sec-5 (R2);
chatsize-c C3 (docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md).

Hands the model its OWN chat's size as the engine last read it -- the whole
prompt the last provider call sent, the model's window, the percent, the
reading's age and the basis (context_fill.fill_report) -- so it can adapt
(summarize, offload, wrap up) before the window fills. Never the session's
summed billed tokens: those only grow and say nothing about the fill.
Strictly read-side: it never triggers compaction, never writes, never
touches the ledger, and reads only this session's store.
"""
from __future__ import annotations

import json

from server.engine_rebuild.context_fill import fill_report
from server.engine_rebuild.context_stats import get_session_stats_store
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["ContextInspectTool"]


class ContextInspectTool(BaseTool):
    """Report this chat's true size against its model's window."""

    allow_offload = False  # small structured payload; must always arrive inline

    @property
    def name(self) -> str:
        return "context_inspect"

    def description(self) -> str:
        return (
            "Inspect how full this chat's context window is: the size of the "
            "whole prompt the last model call sent, the model's window, the "
            "percent used, how old that reading is, and the same words the "
            "person sees on the meter. Use it to decide when to summarize, "
            "finish up, or offload detail before the window fills. Takes no "
            "parameters and changes nothing."
        )

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    def non_path_class(self) -> str:
        return (
            "no parameters at all -- there is nothing to classify"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        try:
            store = get_session_stats_store(ctx.session_id)
            payload = fill_report(store.last_fill)
        except Exception as exc:  # service defect surfaces honestly, never raises out
            return ToolResult(
                content=f"Reading this chat's size failed: {exc!r}.",
                is_error=True,
            )
        return ToolResult(content=json.dumps(payload, sort_keys=True))
