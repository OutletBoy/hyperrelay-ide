"""skill_tool.py -- Autonomous skill invocation via subagent dispatch (stub).

FUTURE IMPLEMENTATION CONSTRAINTS (read before wiring in Sprint 5K):
  - SkillTool launches a named skill as a SUBAGENT using the TaskManager (Sprint 3I).
    It does NOT inject skill content into the current agent's context window.
    Context injection is for interactive slash-command use; this tool is for
    autonomous operation where the agent initiates a skill without human input.
  - Requires a skill registry that maps skill names to instruction file paths.
    The registry is built in Sprint 5K alongside the Magic Docs system.
  - The spawned subagent receives the current session context (session_id,
    working_dir, agent_id) so it can operate on behalf of the calling agent.
  - The Magic Docs system (Sprint 5K) uses this tool path for all background
    skill invocations (e.g. scheduled commits, automated PR reviews).
  - Errors cleanly if the named skill is not in the registered registry.

Real dispatch wiring is deferred to Sprint 5K.

Hidden from the model by default (is_enabled() returns False) until the skill runner ships (skillsrun).
Set HYPERRELAY_EXPOSE_PENDING_STUBS=1 to surface it during integration testing.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import expose_pending_stubs
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult

__all__ = ["SkillTool"]


class SkillTool(BaseTool):
    """Launch a named skill as an autonomous subagent -- stub pending Sprint 5K."""

    def is_enabled(self) -> bool:
        return expose_pending_stubs()

    @property
    def name(self) -> str:
        return "skill"

    def description(self) -> str:
        return (
            "Invoke a named HyperRelay skill as an autonomous background subagent. "
            "Use this when the agent needs to execute a skill workflow -- such as "
            "committing changes, reviewing a pull request, or running a debugging "
            "sequence -- without blocking the current conversation or consuming the "
            "main context window. The skill runs in a separate agent context and "
            "reports its result back through the task channel. Requires the skill "
            "registry to be initialized; returns an error if the named skill is not "
            "registered."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "skill_name": {
                    "type": "string",
                    "description": (
                        "Name of the registered skill to invoke "
                        "(e.g. 'commit', 'review-pr', 'debugging')."
                    ),
                },
                "context": {
                    "type": "object",
                    "description": (
                        "Optional key-value pairs passed to the skill subagent "
                        "as additional session context."
                    ),
                },
            },
            "required": ["skill_name"],
        }

    def non_path_class(self) -> str:
        return (
            "skill_name is resolved against the skills registry rather than opened as a "
            "caller-named path; context is free text"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        skill_name = params.get("skill_name")
        if not isinstance(skill_name, str) or not skill_name.strip():
            return ValidationResult.fail(
                "parameter 'skill_name' must be a non-empty string"
            )
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(
            content=(
                "SkillTool: skill registry not yet initialized. "
                "Subagent dispatch is deferred to Sprint 5K (Magic Docs integration)."
            ),
            is_error=True,
        )
