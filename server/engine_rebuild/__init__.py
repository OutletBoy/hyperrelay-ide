"""
HyperRelay Rebuild Prompt Engine
================================
Clean-room prompt compilation pipeline for the Rebuild engine.

Public API -- external callers (route handlers, tests) import from this
package and never reach into submodules directly.

Exports:
    compile_prompt          -- compile a PromptPayload from config
    PromptPayload           -- assembly result (segments + diagnostics)
    PromptCompilationConfig -- frozen input descriptor
    BuildDiagnostics        -- observability report
"""

from server.engine_rebuild.assembler import (
    PromptCompilationConfig,
    PromptPayload,
    assemble,
)
from server.engine_rebuild.diagnostics import BuildDiagnostics


def compile_prompt(config: PromptCompilationConfig) -> PromptPayload:
    """Compile a prompt payload from *config*.

    Thin entry point that delegates to :func:`assembler.assemble`.
    """
    return assemble(config)


from server.engine_rebuild.stream_events import (
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    AdvisorBlock,
    InputTokensUsed,
    OutputTokensUsed,
    TurnComplete,
    TurnError,
    TurnResult,
    StreamEvent,
)
from server.engine_rebuild.turn_handler import (
    TurnContext,
    stream_turn,
)
from server.engine_rebuild.token_budget import (
    TokenBudget,
    BudgetStatus,
    parse_token_target,
    update_budget,
    check_status,
    should_auto_continue,
    format_budget_section,
)
from server.engine_rebuild.api_client import stream_api_call
from server.engine_rebuild.agent_loop import AgentLoopConfig, run_agent_loop
from server.engine_rebuild.completion_detector import (
    LoopVerdict,
    evaluate_turn_result,
    ACTION_AUTO_CONTINUE,
    ACTION_DONE,
    ACTION_ERROR,
    ACTION_MAX_TURNS,
    ACTION_POOL_PAUSED,
    ACTION_REFUSED,
    ACTION_TOOL_USE,
)
from server.engine_rebuild.sse_event_catalog import WireEventCatalog, UnregisteredWireEvent
from server.engine_rebuild.sse_format import format_sse_event, format_sse_stream_end
from server.engine_rebuild.handoff_dispatcher import (
    HandoffEvent,
    process as process_handoff,
    BLOCK_SELF_HANDOFF,
    BLOCK_CHAIN_DEPTH,
    BLOCK_SUMMARIZER,
    BLOCK_BATON_LOCKED,
)
from server.engine_rebuild.customization_loader import (
    CustomizationEntry,
    CustomizationBundle,
    ScaffoldReceipt,
    load_customization,
    scaffold_project_tier,
    scaffold_user_tier,
    invalidate_customization_cache,
)
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolResult,
    ToolContext,
    ValidationResult,
)
from server.engine_rebuild.staging import (
    StagedOperation,
    StagingArea,
    StagingSealedError,
    StagingCommitError,
)
from server.engine_rebuild.tool_schema_cache import (
    SchemaCacheEntry,
    ToolSchemaCache,
)
from server.engine_rebuild.bash_parser import (
    BashNode,
    CommandNode,
    BashAST,
    DangerousPattern,
    parse_bash_command,
    get_command_names,
    has_dangerous_pattern,
)
from server.engine_rebuild.tool_result_storage import (
    StoredResultRef,
    ToolResultStorage,
)
from server.engine_rebuild.permission_engine import (
    PermissionTier,
    PermissionDecision,
    SessionPermConfig,
    PermissionEngine,
    DANGEROUS_PATTERNS,
)
from server.engine_rebuild.tools import (
    FileDeleteTool,
    FileReadTool,
    FileWriteTool,
    FileEditTool,
    GlobTool,
    GrepTool,
    BashTool,
    AskUserQuestionTool,
    TodoWriteTool,
    ReplTool,
    PowerShellTool,
    WebFetchTool,
    WebSearchTool,
    BriefTool,
    ConfigTool,
    NotebookEditTool,
    RemoteTriggerTool,
    SkillTool,
    SleepTool,
    ToolSearchTool,
    AgentTool,
    StructuredOutputTool,
    CronScheduleTool,
    ListMcpResourcesTool,
    McpTool,
    ReadMcpResourceTool,
    SendMessageTool,
    TeamCreateTool,
    TeamDeleteTool,
    RoleWriteTool,
    MakeupWriteTool,
    DiaryWriteTool,
    SoulWriteTool,
)
from server.engine_rebuild.plan_mode_state import (
    PlanModeSnapshot,
    enter as enter_plan_mode_state,
    exit as exit_plan_mode_state,
    is_active as plan_mode_is_active,
    snapshot as plan_mode_snapshot,
)
from server.engine_rebuild.mode_policy import (
    Tier,
    CANONICAL_MODES,
    RELAY_TOOL_NAMES,
    UNGATED_CONTROL_TOOLS,
    normalize_interaction_mode,
    availability_tiers,
    approval_posture,
    tool_tier,
    is_tool_available,
)
from server.engine_rebuild.mode_state import (
    set_mode as set_session_mode,
    get_mode as get_session_mode,
    clear as clear_session_mode,
)
from server.engine_rebuild.worktree_manager import (
    WorktreeError,
    WorktreeHandle,
    create_worktree,
    discard_worktree,
    get_handle,
    list_active as list_active_worktrees,
    merge_worktree,
)
from server.engine_rebuild.task_manager import (
    DreamTurn,
    MAX_OUTPUT_PARTS,
    MAX_PENDING_MESSAGES,
    TaskError,
    TaskHandle,
    TaskRegistry,
    TaskRunner,
    TaskStatus,
    TaskType,
    add_dream_turn,
    cancel as cancel_task,
    clear_runner as clear_task_runner,
    complete_dream_task,
    fail_dream_task,
    get as get_task,
    get_session_registry,
    list_all as list_tasks,
    register_dream_task,
    register_runner as register_task_runner,
    send_message as send_task_message,
    spawn as spawn_task,
)
from server.engine_rebuild.tools.task_create import TaskCreateTool
from server.engine_rebuild.tools.task_get import TaskGetTool
from server.engine_rebuild.tools.task_list import TaskListTool
from server.engine_rebuild.tools.task_output import TaskOutputTool
from server.engine_rebuild.tools.task_stop import TaskStopTool
from server.engine_rebuild.tools.task_update import TaskUpdateTool
from server.engine_rebuild.tools.enter_plan_mode import EnterPlanModeTool
from server.engine_rebuild.tools.enter_worktree import EnterWorktreeTool
from server.engine_rebuild.tools.exit_plan_mode import ExitPlanModeTool
from server.engine_rebuild.tools.exit_worktree import ExitWorktreeTool
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tool_dispatcher import (
    DispatchLogEntry,
    ToolResultBlock,
    dispatch_tool_use,
)
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild.env_resolution import (
    should_disable_thinking,
    should_disable_adaptive_thinking,
    max_thinking_tokens_override,
    effort_level_env_override,
    always_enable_effort_override,
)
# Compaction slice C-0: the v2 compaction instruction and its builder.
from server.engine_rebuild.compaction import prompt as compaction_prompt
from server.engine_rebuild.compaction.prompt import (
    build_instruction as build_compaction_instruction,
)
# Compaction slice C-1: the budget arithmetic and the per-chat state.
from server.engine_rebuild.compaction import budget as compaction_budget
from server.engine_rebuild.compaction import state as compaction_state

__all__ = [
    "compile_prompt",
    "PromptPayload",
    "PromptCompilationConfig",
    "BuildDiagnostics",
    "TextDelta",
    "ThinkingDelta",
    "ToolUseBlock",
    "AdvisorBlock",
    "InputTokensUsed",
    "OutputTokensUsed",
    "TurnComplete",
    "TurnError",
    "StreamEvent",
    "TurnContext",
    "TurnResult",
    "stream_turn",
    "TokenBudget",
    "BudgetStatus",
    "parse_token_target",
    "update_budget",
    "check_status",
    "should_auto_continue",
    "format_budget_section",
    "stream_api_call",
    "AgentLoopConfig",
    "run_agent_loop",
    "LoopVerdict",
    "evaluate_turn_result",
    "ACTION_AUTO_CONTINUE",
    "ACTION_DONE",
    "ACTION_ERROR",
    "ACTION_MAX_TURNS",
    "ACTION_POOL_PAUSED",
    "ACTION_REFUSED",
    "ACTION_TOOL_USE",
    "format_sse_event",
    "format_sse_stream_end",
    "WireEventCatalog",
    "UnregisteredWireEvent",
    "HandoffEvent",
    "process_handoff",
    "BLOCK_SELF_HANDOFF",
    "BLOCK_CHAIN_DEPTH",
    "BLOCK_SUMMARIZER",
    "BLOCK_BATON_LOCKED",
    "CustomizationEntry",
    "CustomizationBundle",
    "ScaffoldReceipt",
    "load_customization",
    "scaffold_project_tier",
    "scaffold_user_tier",
    "invalidate_customization_cache",
    "BaseTool",
    "ToolResult",
    "ToolContext",
    "ValidationResult",
    "StagedOperation",
    "StagingArea",
    "StagingSealedError",
    "StagingCommitError",
    "SchemaCacheEntry",
    "ToolSchemaCache",
    "BashNode",
    "CommandNode",
    "BashAST",
    "DangerousPattern",
    "parse_bash_command",
    "get_command_names",
    "has_dangerous_pattern",
    "StoredResultRef",
    "ToolResultStorage",
    "PermissionTier",
    "PermissionDecision",
    "SessionPermConfig",
    "PermissionEngine",
    "DANGEROUS_PATTERNS",
    "FileDeleteTool",
    "FileReadTool",
    "FileWriteTool",
    "FileEditTool",
    "GlobTool",
    "GrepTool",
    "BashTool",
    "AskUserQuestionTool",
    "TodoWriteTool",
    "ReplTool",
    "PowerShellTool",
    "WebFetchTool",
    "WebSearchTool",
    "BriefTool",
    "NotebookEditTool",
    "RemoteTriggerTool",
    "SleepTool",
    "ToolSearchTool",
    "ConfigTool",
    "SkillTool",
    "AgentTool",
    "StructuredOutputTool",
    "PlanModeSnapshot",
    "enter_plan_mode_state",
    "exit_plan_mode_state",
    "plan_mode_is_active",
    "plan_mode_snapshot",
    "Tier",
    "CANONICAL_MODES",
    "RELAY_TOOL_NAMES",
    "UNGATED_CONTROL_TOOLS",
    "normalize_interaction_mode",
    "availability_tiers",
    "approval_posture",
    "tool_tier",
    "is_tool_available",
    "set_session_mode",
    "get_session_mode",
    "clear_session_mode",
    "WorktreeError",
    "WorktreeHandle",
    "create_worktree",
    "discard_worktree",
    "get_handle",
    "list_active_worktrees",
    "merge_worktree",
    "DreamTurn",
    "MAX_OUTPUT_PARTS",
    "MAX_PENDING_MESSAGES",
    "TaskError",
    "TaskHandle",
    "TaskRegistry",
    "TaskRunner",
    "TaskStatus",
    "TaskType",
    "add_dream_turn",
    "cancel_task",
    "clear_task_runner",
    "complete_dream_task",
    "fail_dream_task",
    "get_task",
    "list_tasks",
    "register_dream_task",
    "register_task_runner",
    "send_task_message",
    "spawn_task",
    "TaskCreateTool",
    "TaskGetTool",
    "TaskListTool",
    "TaskOutputTool",
    "TaskStopTool",
    "TaskUpdateTool",
    "EnterPlanModeTool",
    "EnterWorktreeTool",
    "ExitPlanModeTool",
    "ExitWorktreeTool",
    # Sprint 3K-alpha: MCP tools
    "McpTool",
    "ListMcpResourcesTool",
    "ReadMcpResourceTool",
    # Sprint 3K-beta: Team tools
    "SendMessageTool",
    "TeamCreateTool",
    "TeamDeleteTool",
    "RoleWriteTool",
    "MakeupWriteTool",
    "DiaryWriteTool",
    "SoulWriteTool",
    # Sprint 3K-gamma: Cron
    "CronScheduleTool",
    # Sprint 3L: Dispatcher
    "build_session_registry",
    "dispatch_tool_use",
    "DispatchLogEntry",
    "ToolResultBlock",
    "run_agent_session",
    # SB-3.17: env-var override registry
    "should_disable_thinking",
    "should_disable_adaptive_thinking",
    "max_thinking_tokens_override",
    "effort_level_env_override",
    "always_enable_effort_override",
    # Compaction C-0
    "compaction_prompt",
    "build_compaction_instruction",
    # Compaction C-1
    "compaction_budget",
    "compaction_state",
]
