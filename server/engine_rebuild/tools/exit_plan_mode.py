"""
exit_plan_mode.py -- the AI proposes its plan; the person approves it on a card.

In plan mode this tool puts the plan (markdown, the ``plan`` parameter) on a
plan card and the reply waits for the person (toolsfirst S5; the pause itself
is plan_exit.PlanPause, called by the agent runner). Approve returns the chat
to the mode it had before plan mode (never to bypass, which needs the person's
typed consent each time); Keep planning keeps plan mode and hands the AI the
person's words. Running the tool changes no mode on its own: only the person's
answer does. Outside plan mode it says so and shows no card; in heartbeat mode
(nobody watching) it is refused, as a card there would wait forever (fix-1).

Read-only (it changes no file), so the plan gate lets it run in plan mode.
"""

from __future__ import annotations

from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)


class ExitPlanModeTool(BaseTool):
    # The plan card shows the person's own words back to the model; never offloaded.
    allow_offload = False

    @property
    def name(self) -> str:
        return "exit_plan_mode"

    def description(self) -> str:
        return (
            "Propose your plan and ask to leave plan mode. Pass the whole plan as "
            "markdown in `plan`. The person sees it on a card and either approves "
            "it -- plan mode ends and the chat returns to the mode it had before "
            "(never Bypass; the default instead) -- or keeps planning and tells you "
            "what to change. Plan mode stays on until they approve. Outside plan "
            "mode there is nothing to approve; in heartbeat mode nobody is there to "
            "answer, so it is refused."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "plan": {
                    "type": "string",
                    "description": "The plan, in markdown, as the person should read it.",
                },
            },
            "required": ["plan"],
            "additionalProperties": False,
        }

    def non_path_class(self) -> str:
        return (
            "plan is markdown the person reads on the plan card; it names no path "
            "the tool touches"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        plan = params.get("plan")
        if not isinstance(plan, str) or not plan.strip():
            return ValidationResult.fail(
                "Write the plan first: pass the whole plan as markdown in `plan`.")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_destructive(self, params: dict) -> bool:
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        # One plan card at a time: a second call waits for the first card's answer.
        return False

    def approval_context(self, params: dict, ctx: ToolContext) -> dict | None:
        from server.engine_rebuild import plan_exit
        return plan_exit.card_context(ctx.session_id, params.get("plan") or "")

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        from server.engine_rebuild import mode_state, plan_exit
        if mode_state.unattended(ctx.session_id):
            return self._enforce_result_limit(ToolResult(content=(
                "This chat is running in heartbeat mode, where nobody is there to "
                "answer a plan card, so the plan was not put to the person. Carry on "
                "within what the current mode allows.")))
        if mode_state.get_mode(ctx.session_id) != "plan":
            return self._enforce_result_limit(ToolResult(content=(
                "Plan mode is not on, so there is no plan to approve. Carry on in "
                "the current mode.")))
        if plan_exit.card_open(ctx.session_id):
            return self._enforce_result_limit(ToolResult(content=(
                "A plan card is already open in this chat. Wait for the person's "
                "answer to it before proposing another plan.")))
        return ToolResult(content=plan_exit.card_marker())
