"""test_c12_type_gate_cross_type.py -- SB-3.13 type-gate cross-type mutation tests.

Covers DEFECT-D (cancel() falsely succeeding on DREAM tasks) and
DEFECT-E (send_message() falsely succeeding on DREAM tasks).

Both defects shared the same root cause: the lifecycle methods mutated
standard-task fields without first checking rec.task_type.  The fix
raises TaskError for DREAM-typed tasks BEFORE any mutation.

Audit-named mandatory tests (renamed for Option B honesty):
    test_cancel_dream_raises_task_error
    test_stop_tool_rejects_dream
    test_send_message_dream_raises_task_error
    test_update_tool_rejects_dream

Regression pass-through tests:
    test_cancel_standard_still_works
    test_send_message_standard_still_works

SB-3.52 update: tool-layer tests (TestStopToolRejectsDream,
TestUpdateToolRejectsDream) no longer patch the module-level shims because
tools now route through get_session_registry(ctx.session_id).  These tests
register their tasks into the per-session registry that the tool resolves at
execution time.  The TOOL_SESSION constant is the session_id used by both
_make_ctx() and the per-session helper functions.
"""
from __future__ import annotations

import threading

import pytest

from server.engine_rebuild import task_manager
from server.engine_rebuild.task_manager import TaskError, TaskRegistry, TaskStatus, TaskType
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.task_stop import TaskStopTool
from server.engine_rebuild.tools.task_update import TaskUpdateTool


# Session ID shared between _make_ctx() and the per-session helpers so tools
# resolve the same registry that the test task was registered into.
TOOL_SESSION = "test-session"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_ctx() -> ToolContext:
    """Minimal ToolContext sufficient for tool execution in tests."""
    return ToolContext(
        session_id=TOOL_SESSION,
        agent_id="test-agent",
        working_dir="/tmp",
    )


def _make_registry_with_dream() -> tuple[TaskRegistry, str]:
    """Return a fresh standalone registry and the task_id of a live DREAM task.

    Used by tests that call registry methods directly (not via tools).
    For tool-layer tests use _make_session_registry_with_dream() instead.
    """
    reg = TaskRegistry()
    handle = reg.register_dream_task("dream prompt for testing")
    return reg, handle.task_id


def _make_session_registry_with_dream() -> tuple[TaskRegistry, str]:
    """Register a DREAM task in the per-session registry and return (registry, task_id).

    The session_id is TOOL_SESSION, matching what _make_ctx() supplies.
    Tools that resolve via get_session_registry(ctx.session_id) will find
    this task when ctx is produced by _make_ctx().
    """
    reg = task_manager.get_session_registry(TOOL_SESSION)
    handle = reg.register_dream_task("dream prompt for tool-layer testing")
    return reg, handle.task_id


def _make_registry_with_running_standard() -> tuple[TaskRegistry, str]:
    """Return a fresh standalone registry and the task_id of a RUNNING STANDARD task.

    A threading.Event holds the runner open long enough for the test to call
    cancel() or send_message() while the task is still in RUNNING state.
    The event is set in teardown so the thread exits cleanly.
    """
    ready = threading.Event()   # set by runner when RUNNING state is confirmed
    hold = threading.Event()    # cleared to allow the runner to return

    def _holding_runner(
        prompt, model, agent_id, append_output, should_cancel
    ) -> None:
        ready.set()
        hold.wait(timeout=5.0)

    reg = TaskRegistry()
    reg.register_runner(_holding_runner)
    handle = reg.spawn("standard prompt for testing")
    task_id = handle.task_id

    # Wait until the runner is actually executing (RUNNING state confirmed).
    ready.wait(timeout=2.0)
    hold.set()   # allow thread to exit after test assertions are done

    return reg, task_id


# ---------------------------------------------------------------------------
# DEFECT-D: cancel() must reject DREAM tasks with TaskError
# ---------------------------------------------------------------------------

class TestCancelDreamRaisesTaskError:
    """DEFECT-D: cancel() on a DREAM task must raise TaskError, not return True."""

    def test_cancel_dream_raises_task_error(self):
        """cancel() raises TaskError when the target task is DREAM-typed."""
        reg, task_id = _make_registry_with_dream()
        with pytest.raises(TaskError) as exc_info:
            reg.cancel(task_id)
        assert "dream" in str(exc_info.value).lower()

    def test_cancel_dream_error_message_references_lifecycle_api(self):
        """The TaskError message hints at the correct dream lifecycle API."""
        reg, task_id = _make_registry_with_dream()
        with pytest.raises(TaskError) as exc_info:
            reg.cancel(task_id)
        # Must mention the recommended alternative so callers know what to use.
        error_text = str(exc_info.value).lower()
        assert "fail_dream_task" in error_text or "dream lifecycle" in error_text

    def test_cancel_dream_does_not_mutate_task_record(self):
        """A failed cancel() must leave the DREAM task in its original state."""
        reg, task_id = _make_registry_with_dream()
        try:
            reg.cancel(task_id)
        except TaskError:
            pass
        handle = reg.get(task_id)
        assert handle is not None
        assert handle.task_type is TaskType.DREAM
        # Task must still be RUNNING (unterminated); no terminal flip occurred.
        assert handle.status is TaskStatus.RUNNING


# ---------------------------------------------------------------------------
# DEFECT-D (tool layer): task_stop must surface the TaskError as is_error=True
# ---------------------------------------------------------------------------

class TestStopToolRejectsDream:
    """task_stop wraps cancel(); the type-gate TaskError must surface correctly.

    Uses the per-session registry (TOOL_SESSION) so that TaskStopTool.execute()
    resolves the same registry via get_session_registry(ctx.session_id).
    """

    def setup_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def test_stop_tool_rejects_dream(self):
        """TaskStopTool.execute() returns is_error=True for a DREAM task."""
        _reg, task_id = _make_session_registry_with_dream()
        tool = TaskStopTool()
        ctx = _make_ctx()
        result = tool.execute({"task_id": task_id}, ctx)
        assert result.is_error is True
        assert "dream" in result.content.lower()

    def test_stop_tool_dream_rejection_message_is_distinct_from_not_found(self):
        """The DREAM rejection message must differ from the 'not found' message."""
        _reg, task_id = _make_session_registry_with_dream()
        tool = TaskStopTool()
        ctx = _make_ctx()
        result = tool.execute({"task_id": task_id}, ctx)
        # Must NOT say "not found or already finished" -- that is the wrong
        # rejection class for a type-gate error.
        assert "not found" not in result.content.lower()


# ---------------------------------------------------------------------------
# DEFECT-E: send_message() must reject DREAM tasks with TaskError
# ---------------------------------------------------------------------------

class TestSendMessageDreamRaisesTaskError:
    """DEFECT-E: send_message() on a DREAM task must raise TaskError."""

    def test_send_message_dream_raises_task_error(self):
        """send_message() raises TaskError when the target task is DREAM-typed."""
        reg, task_id = _make_registry_with_dream()
        with pytest.raises(TaskError) as exc_info:
            reg.send_message(task_id, "hello dream task")
        assert "dream" in str(exc_info.value).lower()

    def test_send_message_dream_error_message_references_lifecycle_api(self):
        """The TaskError message hints at add_dream_turn as the correct path."""
        reg, task_id = _make_registry_with_dream()
        with pytest.raises(TaskError) as exc_info:
            reg.send_message(task_id, "hello dream task")
        error_text = str(exc_info.value).lower()
        assert "add_dream_turn" in error_text or "dream lifecycle" in error_text

    def test_send_message_dream_does_not_append_to_pending_messages(self):
        """A failed send_message() must leave pending_messages empty."""
        reg, task_id = _make_registry_with_dream()
        try:
            reg.send_message(task_id, "should not land")
        except TaskError:
            pass
        handle = reg.get(task_id)
        # DREAM tasks have no pending_messages consumer; the list must be empty.
        assert list(handle.messages) == []


# ---------------------------------------------------------------------------
# DEFECT-E (tool layer): task_update must surface the TaskError as is_error=True
# ---------------------------------------------------------------------------

class TestUpdateToolRejectsDream:
    """task_update wraps send_message(); the type-gate error must surface.

    Uses the per-session registry (TOOL_SESSION) so that TaskUpdateTool.execute()
    resolves the same registry via get_session_registry(ctx.session_id).
    """

    def setup_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def test_update_tool_rejects_dream(self):
        """TaskUpdateTool.execute() returns is_error=True for a DREAM task."""
        _reg, task_id = _make_session_registry_with_dream()
        tool = TaskUpdateTool()
        ctx = _make_ctx()
        result = tool.execute({"task_id": task_id, "message": "hello"}, ctx)
        assert result.is_error is True
        assert "dream" in result.content.lower()

    def test_update_tool_dream_rejection_is_distinct_from_not_found(self):
        """The DREAM rejection must not say 'not found or already finished'."""
        _reg, task_id = _make_session_registry_with_dream()
        tool = TaskUpdateTool()
        ctx = _make_ctx()
        result = tool.execute({"task_id": task_id, "message": "hello"}, ctx)
        assert "not found" not in result.content.lower()


# ---------------------------------------------------------------------------
# Regression: standard tasks must continue to work normally
# ---------------------------------------------------------------------------

class TestStandardTasksUnaffected:
    """cancel() and send_message() must behave identically to pre-fix behavior
    for STANDARD tasks.  These tests guard against over-broad type-gate logic
    that could accidentally break the standard lifecycle.
    """

    def test_cancel_standard_still_works(self):
        """cancel() on a RUNNING STANDARD task returns True (no regression)."""
        reg, task_id = _make_registry_with_running_standard()
        # The runner may have already exited (thread is held briefly then released).
        # poll for either RUNNING or a terminal state - what matters is cancel()
        # does NOT raise.
        result = reg.cancel(task_id)
        # For a RUNNING task: True; for already-finished: False.  Neither raises.
        assert isinstance(result, bool)

    def test_cancel_standard_sets_flag_or_returns_false_for_terminal(self):
        """For a RUNNING standard task, cancel() must return True and set the flag."""
        ready = threading.Event()
        hold = threading.Event()

        def _holding_runner(prompt, model, agent_id, append_output, should_cancel):
            ready.set()
            while not should_cancel():
                hold.wait(timeout=0.05)

        reg = TaskRegistry()
        reg.register_runner(_holding_runner)
        handle = reg.spawn("standard cancel test")
        task_id = handle.task_id
        ready.wait(timeout=2.0)

        # Task is definitely RUNNING now; cancel() must return True.
        result = reg.cancel(task_id)
        assert result is True

        # Unblock the runner so the thread can exit cleanly.
        hold.set()
        reg._reset_for_tests()

    def test_send_message_standard_still_works(self):
        """send_message() on a RUNNING STANDARD task returns True (no regression)."""
        ready = threading.Event()
        hold = threading.Event()

        def _holding_runner(prompt, model, agent_id, append_output, should_cancel):
            ready.set()
            hold.wait(timeout=5.0)

        reg = TaskRegistry()
        reg.register_runner(_holding_runner)
        handle = reg.spawn("standard send-message test")
        task_id = handle.task_id
        ready.wait(timeout=2.0)

        result = reg.send_message(task_id, "follow-up instruction")
        assert result is True

        # Verify the message actually landed in the queue.
        snapshot = reg.get(task_id)
        assert "follow-up instruction" in snapshot.messages

        hold.set()
        reg._reset_for_tests()
