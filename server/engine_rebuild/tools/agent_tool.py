"""agent_tool.py -- Named-role subagent spawning (stub).

FUTURE IMPLEMENTATION CONSTRAINTS (read before wiring in Sprint 8B):
  - AgentTool launches a named role (e.g. 'researcher', 'code-reviewer') as a
    fresh subagent via the Subagent Coordinator (Sprint 8B). Each call produces
    a new, isolated agent context; the calling agent does NOT share history
    with the spawned subagent.
  - Requires a role registry that maps role names to their system-prompt
    customization bundle + default model. The registry is built in Sprint 8B
    alongside the SubagentHandle + spawn_subagent() dispatch machinery.
  - The spawned subagent inherits the parent session's working_dir and
    staging_area so it can operate on shared workspace state, but receives a
    NEW session_id and agent_id to keep attribution clean under the Team
    Protocol (CLAUDE.md Section 3).
  - MODE INHERITANCE (BINDING -- C2 G-smoke route-around finding, LA-approved
    2026-07-16): because mode_state is keyed by session_id, a NEW session_id
    starts UN-MODED. Sprint 8B MUST seed the spawned session's mode_state from
    the PARENT session's mode (or stricter) BEFORE the subagent's first tool
    decision -- otherwise a relay becomes an escape hatch from a restrictive
    mode (observed live: a strict_chat agent, blocked from write_file, tried
    to relay the write to a peer; only these stubs' inertness closed the door).
    Same rule applies to send_message.py when the swarm layer ships.
  - The optional 'model' parameter overrides the role's default model for a
    single invocation; if omitted, the role's registered default is used.
  - Errors cleanly if the named role is not registered. No silent fallback
    to a generic default role -- an unregistered role is a caller bug.
  - Returns a SubagentHandle.task_id in the ToolResult so the caller can poll
    progress via TaskGetTool / TaskOutputTool (Sprint 3I).

Real dispatch wiring is deferred to Sprint 8B.

Hidden from the model by default (is_enabled() returns False) until the subagent coordinator ships.
Set HYPERRELAY_EXPOSE_PENDING_STUBS=1 to surface it during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["AgentTool"]


class AgentTool(BaseTool):
    """Spawn a named-role subagent -- stub pending Sprint 8B."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "agent"

    def description(self) -> str:
        return (
            "Spawn a fresh subagent in a named role (e.g. 'researcher', "
            "'code-reviewer', 'architect') to handle a focused subtask. The "
            "subagent runs in an isolated context with its own conversation "
            "history and returns only its final result to the caller, keeping "
            "the main context window uncluttered. A helper costs more than it "
            "looks: it knows only the brief you write, and its mistakes come "
            "back sounding as sure as its right answers, so treat its result as "
            "a claim to check. Make a handful of calls yourself, and delegate "
            "when the reading is broad and spread over many files or when parts "
            "of the work can truly run side by side. Write the brief as you "
            "would for a capable colleague: the goal, what is already ruled "
            "out, where to look, and where the task stops. Once a task is "
            "handed over, do not also do it yourself, because the same work is "
            "then paid for twice. Specify "
            "the role name and the prompt describing what the subagent should "
            "accomplish; optionally override the default model assigned to "
            "that role. Returns a task handle the caller can poll for progress."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "agent_role": {
                    "type": "string",
                    "description": (
                        "Registered role for the spawned subagent "
                        "(e.g. 'researcher', 'code-reviewer', 'architect')."
                    ),
                },
                "prompt": {
                    "type": "string",
                    "description": (
                        "Task description delivered to the subagent as its "
                        "initial user message. Should be self-contained -- the "
                        "subagent does not inherit the caller's conversation."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": (
                        "Optional model override. When omitted, the role's "
                        "registered default model is used."
                    ),
                },
            },
            "required": ["agent_role", "prompt"],
        }

    def non_path_class(self) -> str:
        return (
            "agent_role, prompt and model are routing identifiers and prompt text; the "
            "sub-agent's own tool calls are gated on their own"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        role = params.get("agent_role")
        if not isinstance(role, str) or not role.strip():
            return ValidationResult.fail(
                "parameter 'agent_role' must be a non-empty string"
            )
        prompt = params.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return ValidationResult.fail(
                "parameter 'prompt' must be a non-empty string"
            )
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "AgentTool: subagent coordinator not yet initialized. "
                "Spawn dispatch is deferred to Sprint 8B "
                "(Subagent Coordinator + SubagentHandle registry)."
            ),
            is_error=True,
        )
