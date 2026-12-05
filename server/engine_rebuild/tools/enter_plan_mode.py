"""
enter_plan_mode.py -- tool that turns on HyperRelay plan mode.

While plan mode is active, the permission engine refuses write tools
outside <workspace>/plans/ and auto-runs writes under plans/ (the
plan-artifact carve-out; see permission_engine._check_plan_mode_block).
Deleting or moving a file under plans/ still cards (ASK_USER). The model
leaves plan mode only through exit_plan_mode's plan card, approved by the
person, or by the person's own mode selector (toolsfirst S5).

Entering saves the mode it left (mode_state.enter_plan), so the plan card's
Approve can return to it, and tells the chat's pages (`mode_changed`) so the
mode selector shows Plan on every device. Read-only: it changes no file, so the
plan gate lets it run in plan mode as it does reads. Refused where the chat's mode
allows less than plan mode does (fix-1: plan mode never widens what the person
allowed; mode_state.enter_plan derives it from the modes' tiers).
"""

from __future__ import annotations

from server.engine_rebuild import plan_mode_state
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


class EnterPlanModeTool(BaseTool):
    @property
    def name(self) -> str:
        return "enter_plan_mode"

    def description(self) -> str:
        return (
            "Switch the session into plan mode before a large or uncertain change: "
            "look around and write the plan before changing anything. File-writing "
            "tools are refused outside <workspace>/plans/; writes under plans/ run "
            "automatically so plan artifacts can be drafted (deleting or moving a "
            "file under plans/ still asks for confirmation). Commands remain "
            "unavailable. When the plan is ready, propose it with exit_plan_mode; "
            "the person approves it on a card. Refused when the chat's mode allows "
            "less than plan mode does (a talk mode or heartbeat): plan mode never "
            "widens what the person allowed. Accepts an optional reason string "
            "that is shown to the user."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "Short rationale for entering plan mode.",
                },
            },
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "reason is free text shown to the user when the mode changes"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        reason = params.get("reason")
        if reason is not None and not isinstance(reason, str):
            return ValidationResult.fail("reason must be a string when provided")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        from server.engine_rebuild import mode_state, plan_exit
        reason = (params.get("reason") or "").strip()
        outcome, mode = mode_state.enter_plan(ctx.session_id)
        if outcome == "already":
            body = ("Plan mode is already on. When the plan is ready, propose it "
                    "with exit_plan_mode.")
        elif outcome == "person_chose":
            body = (f"The person switched this chat to {mode} mode themselves during "
                    "this reply, so plan mode was not turned on. Work within "
                    f"{mode} mode, or ask them before planning first.")
        elif outcome == "narrower":
            shown = plan_exit.page_mode(mode)
            body = (f"This chat is in {shown} mode, which the person chose, and {shown} "
                    "allows less than plan mode does (plan mode can write plan files "
                    "and read web pages), so plan mode was not turned on. Work within "
                    f"{shown} mode; if a plan would help, say so and let the person "
                    "switch modes.")
        else:
            plan_mode_state.exit(ctx.session_id)    # a fresh entry, never the last one's record
            snap = plan_mode_state.enter(ctx.session_id, reason)   # diagnostic snapshot
            plan_exit.announce_mode(ctx.session_id, "plan")         # never raises
            body = (
                f"Plan mode active (entered at {snap.entered_at.isoformat()}). "
                "When the plan is ready, propose it with exit_plan_mode; the "
                "person approves it on a card."
                + (f" Reason: {snap.reason}" if snap.reason else "")
            )
        return self._enforce_result_limit(ToolResult(content=body))
