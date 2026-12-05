"""SB-3.15 stub hotfix regression suite.

Locks the theta-prime + iota-prime fixes from Cluster S3K-INTEGRATION-STUBS V2
audit (seal `636d033`):
  theta-prime (F-MAJOR-2): 7 stub tools (8 with RemoteTrigger) override
    is_enabled() to return False unless HYPERRELAY_EXPOSE_PENDING_STUBS=1
    is set, keeping unfinished tools out of the model's tool list and
    conserving tokens.
  iota-prime (F-MAJOR-1): error bodies no longer name internal sprint
    identifiers ("Sprint 7B", "Sprint 7D", "Sprint 8C"). Generic deferral
    phrasing replaces the leakage.

Coverage:
  - Each stub's is_enabled() returns False when env var is unset.
  - Each stub's is_enabled() returns True when HYPERRELAY_EXPOSE_PENDING_STUBS=1.
  - Each stub's execute() error body contains zero references to specific
    sprint identifiers.
  - Each stub's execute() still emits is_error=True with non-empty content
    describing the deferral.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tools.cron_schedule import CronScheduleTool
from server.engine_rebuild.tools.list_mcp_resources import ListMcpResourcesTool
from server.engine_rebuild.tools.mcp_tool import McpTool
from server.engine_rebuild.tools.read_mcp_resource import ReadMcpResourceTool
from server.engine_rebuild.tools.remote_trigger_tool import RemoteTriggerTool
from server.engine_rebuild.tools.send_message import SendMessageTool
from server.engine_rebuild.tools.team_create import TeamCreateTool
from server.engine_rebuild.tools.team_delete import TeamDeleteTool
from server.engine_rebuild.tools.agent_tool import AgentTool
from server.engine_rebuild.tools.skill_tool import SkillTool
from server.engine_rebuild.tools.notebook_edit_tool import NotebookEditTool
from server.engine_rebuild.tools.task_create import TaskCreateTool
from server.engine_rebuild.tools.task_get import TaskGetTool
from server.engine_rebuild.tools.task_list import TaskListTool
from server.engine_rebuild.tools.task_output import TaskOutputTool
from server.engine_rebuild.tools.task_stop import TaskStopTool
from server.engine_rebuild.tools.task_update import TaskUpdateTool
from server.engine_rebuild.tools.enter_worktree import EnterWorktreeTool
from server.engine_rebuild.tools.exit_worktree import ExitWorktreeTool
from server.engine_rebuild import tools as _tools_pkg
from server.engine_rebuild.mode_policy import CANONICAL_MODES, is_tool_available
from server.engine_rebuild.permission_engine import SessionPermConfig
from server.engine_rebuild.tool_registry import build_session_registry


# All 8 stub tools subject to SB-3.15. The audit cited 7; RemoteTriggerTool
# was already retargeted in Sprint 3K but inherited the same sprint-id leak
# pattern, so it's included in scope.
STUB_TOOL_CLASSES = [
    McpTool,
    ListMcpResourcesTool,
    ReadMcpResourceTool,
    SendMessageTool,
    TeamCreateTool,
    TeamDeleteTool,
    CronScheduleTool,
    RemoteTriggerTool,
]

# Unfinished tools hidden by the same gate (deadtools, 2026-11-21): they answer
# every call with an error, report a false success (task_create's stub runner),
# or are off until their own job ships (the worktree pair). They do not share
# the error-body shape, so the error-body tests below stay on STUB_TOOL_CLASSES.
# A new unfinished tool joins this list by one line.
PENDING_TOOL_CLASSES = [
    AgentTool,
    SkillTool,
    NotebookEditTool,
    TaskCreateTool,
    TaskGetTool,
    TaskUpdateTool,
    EnterWorktreeTool,
    ExitWorktreeTool,
]

GATED_TOOL_CLASSES = STUB_TOOL_CLASSES + PENDING_TOOL_CLASSES

# Every registered tool that ships on by default. A new tool class must be named
# here or in one of the two gated lists; the census refuses one that is in none.
SHIPPED_TOOL_CLASS_NAMES = frozenset({
    "AskUserQuestionTool", "BashTool", "BriefTool", "ConfigTool",
    "ContextInspectTool", "DiaryWriteTool", "EnterPlanModeTool", "ExitPlanModeTool",
    "FileDeleteTool", "FileEditTool", "FileReadTool", "FileWriteTool",
    "GlobTool", "GrepTool", "MakeupWriteTool", "PowerShellTool", "ReplTool", "ResultFetchTool",
    "RoleWriteTool", "SleepTool", "SoulWriteTool", "StructuredOutputTool",
    "TodoWriteTool", "ToolSearchTool", "WebFetchTool", "WebSearchTool",
    # toolsfirst S3 (bgrun): the background-run trio ships; task_create/get/update stay pending.
    "TaskListTool", "TaskOutputTool", "TaskStopTool",
})

# Sprint identifiers that previously leaked through model-visible error bodies
# and must NOT appear in any stub's execute() output.
LEAKED_SPRINT_IDS = ("Sprint 7B", "Sprint 7D", "Sprint 8C", "Sprint 3K")


@pytest.fixture
def tool_context(tmp_path):
    """Minimal ToolContext for execute() invocations."""
    return ToolContext(
        session_id="test-session",
        agent_id="test-agent",
        working_dir=str(tmp_path),
    )


# ---------------------------------------------------------------------------
# theta-prime (F-MAJOR-2): is_enabled() gating
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool_cls", GATED_TOOL_CLASSES)
def test_stub_is_disabled_by_default(tool_cls, monkeypatch):
    """Each stub tool returns is_enabled()=False when the env var is unset."""
    monkeypatch.delenv("HYPERRELAY_EXPOSE_PENDING_STUBS", raising=False)
    tool = tool_cls()
    assert tool.is_enabled() is False, (
        f"{tool_cls.__name__} must default to disabled to avoid wasting tokens "
        "on a model-visible tool that cannot fulfill any request."
    )


@pytest.mark.parametrize("tool_cls", GATED_TOOL_CLASSES)
def test_stub_is_enabled_when_env_var_set(tool_cls, monkeypatch):
    """HYPERRELAY_EXPOSE_PENDING_STUBS=1 surfaces the stub for integration testing."""
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", "1")
    tool = tool_cls()
    assert tool.is_enabled() is True


@pytest.mark.parametrize("value", ["true", " 1", "1 ", "0", ""])
@pytest.mark.parametrize("tool_cls", GATED_TOOL_CLASSES)
def test_stub_is_disabled_when_env_var_set_to_other_value(tool_cls, value, monkeypatch):
    """Only literal '1' enables; any other value keeps the stub hidden."""
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", value)
    tool = tool_cls()
    assert tool.is_enabled() is False


# ---------------------------------------------------------------------------
# deadtools census: the session registry in every mode
# ---------------------------------------------------------------------------

_GATED_NAMES = frozenset(cls().name for cls in GATED_TOOL_CLASSES)


def _registry_names(mode):
    return set(build_session_registry(SessionPermConfig(working_dir="."), mode=mode))


@pytest.mark.parametrize("mode", CANONICAL_MODES)
def test_no_flag_hides_every_pending_tool(mode, monkeypatch):
    """Flag unset: no mode's tool list carries any of the gated tools."""
    monkeypatch.delenv("HYPERRELAY_EXPOSE_PENDING_STUBS", raising=False)
    leaked = sorted(_registry_names(mode) & _GATED_NAMES)
    assert leaked == [], f"mode {mode!r} offers unfinished tools: {leaked}"


@pytest.mark.parametrize("mode", CANONICAL_MODES)
def test_flag_shows_every_pending_tool_the_mode_allows(mode, monkeypatch):
    """Flag "1": every gated tool the mode's tiers allow is back, whole."""
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", "1")
    expected = {n for n in _GATED_NAMES if is_tool_available(n, mode)}
    assert expected <= _registry_names(mode)


def test_flag_shows_all_gated_tools_in_code_mode(monkeypatch):
    """Code mode exposes every tier, so all sixteen come back with the flag
    (toolsfirst S3 shipped task_list, task_output and task_stop: 19 -> 16)."""
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", "1")
    assert len(_GATED_NAMES) == 16
    assert _GATED_NAMES <= _registry_names("code")


def test_flag_read_per_session(monkeypatch):
    """The flag changing mid-process is honoured by the next session's registry."""
    monkeypatch.delenv("HYPERRELAY_EXPOSE_PENDING_STUBS", raising=False)
    assert not (_registry_names("code") & _GATED_NAMES)
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", "1")
    assert _GATED_NAMES <= _registry_names("code")
    monkeypatch.delenv("HYPERRELAY_EXPOSE_PENDING_STUBS", raising=False)
    assert not (_registry_names("code") & _GATED_NAMES)


def test_every_registered_tool_is_shipped_or_pending():
    """A registered tool class is shipped or gated, never neither and never both."""
    gated = {cls.__name__ for cls in GATED_TOOL_CLASSES}
    registered = set(_tools_pkg.__all__)
    unclassified = sorted(registered - gated - SHIPPED_TOOL_CLASS_NAMES)
    assert unclassified == [], (
        f"new tool class(es) {unclassified}: add to SHIPPED_TOOL_CLASS_NAMES if it "
        "works, or to PENDING_TOOL_CLASSES (with the expose_pending_stubs gate) if not"
    )
    assert not (gated & SHIPPED_TOOL_CLASS_NAMES)
    assert not ((gated | SHIPPED_TOOL_CLASS_NAMES) - registered)


# ---------------------------------------------------------------------------
# iota-prime (F-MAJOR-1): no sprint-id leakage in error bodies
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool_cls", STUB_TOOL_CLASSES)
def test_stub_error_body_contains_no_sprint_id(tool_cls, tool_context):
    """Each stub's execute() error must not name any internal sprint identifier."""
    tool = tool_cls()
    # Provide minimal-but-valid params for each stub's validate() shape; we are
    # asserting on the error content emitted by execute(), not on validation.
    params = _minimal_params_for(tool_cls)
    result = tool.execute(params, tool_context)
    assert isinstance(result, ToolResult)
    assert result.is_error is True
    for sprint_id in LEAKED_SPRINT_IDS:
        assert sprint_id not in result.content, (
            f"{tool_cls.__name__}.execute() error body still names {sprint_id!r}; "
            "iota-prime fix incomplete."
        )


@pytest.mark.parametrize("tool_cls", STUB_TOOL_CLASSES)
def test_stub_error_body_carries_deferral_signal(tool_cls, tool_context):
    """Each stub's error must still describe that the capability is unavailable.

    The iota-prime rewrite removes sprint identifiers but preserves the
    semantic: the model needs to know the call cannot succeed and that the
    capability is deferred. We assert the content is non-empty and contains
    at least one signal word from the deferral vocabulary.
    """
    tool = tool_cls()
    params = _minimal_params_for(tool_cls)
    result = tool.execute(params, tool_context)
    assert result.content.strip(), f"{tool_cls.__name__} error content must not be empty"
    deferral_signals = (
        "not yet operational",
        "forthcoming release",
        "cannot be completed",
        "future release",
        "future update",
        "not yet wired",
        "pending",
        "deferred",
    )
    lowered = result.content.lower()
    assert any(s.lower() in lowered for s in deferral_signals), (
        f"{tool_cls.__name__} error body must signal deferral. "
        f"Got: {result.content!r}"
    )


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _minimal_params_for(tool_cls) -> dict:
    """Produce minimal valid params for each stub's input_schema, so execute()
    is reached even when validate() is strict."""
    if tool_cls is McpTool:
        return {"server_name": "fake", "tool_name": "fake", "arguments": {}}
    if tool_cls is ListMcpResourcesTool:
        return {"server_name": "fake"}
    if tool_cls is ReadMcpResourceTool:
        return {"server_name": "fake", "uri": "fake://x"}
    if tool_cls is SendMessageTool:
        return {"agent_id": "fake", "message": "hi"}
    if tool_cls is TeamCreateTool:
        return {"team_name": "fake", "members": [{"role": "x", "agent_id": "y"}]}
    if tool_cls is TeamDeleteTool:
        return {"team_id": "fake"}
    if tool_cls is CronScheduleTool:
        return {"schedule": "* * * * *", "action": {}}
    if tool_cls is RemoteTriggerTool:
        return {"event": "fake.event"}
    raise AssertionError(f"No minimal params defined for {tool_cls.__name__}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
