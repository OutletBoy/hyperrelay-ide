"""test_task_registry_isolation.py -- SB-3.52 per-session TaskRegistry isolation.

Reproducer for DEFECT-SB24-TASKBLEED: cross-session task bleed through the
shared _default_registry singleton.

Isolation invariant:
    For any two distinct session IDs A and B, tasks spawned under session A
    MUST NOT appear in session B's list_all(), and vice versa.  The runner
    slot (registered via register_runner) must also be per-session: a runner
    registered under session A must not overwrite or be reachable from session B.

These tests exercise the post-fix API (get_session_registry(session_id)).
Before the fix, the test fails with AttributeError because get_session_registry
does not exist.  After the fix, all assertions pass.

Test strategy:
    - Use REAL TaskRegistry instances via the new resolver (not mocked).
    - Two distinct session IDs: SESSION_A and SESSION_B.
    - Use synchronous-completing runners (no time.sleep race windows).
    - Deterministic coordination via threading.Event for any concurrent paths.
    - _reset_session_registries_for_tests() called in teardown to isolate test state.
"""
from __future__ import annotations

import threading

import pytest

import server.engine_rebuild.task_manager as task_manager
from server.engine_rebuild.task_manager import TaskError, TaskRegistry, TaskStatus


SESSION_A = "test-session-alpha"
SESSION_B = "test-session-beta"


def _instant_runner(prompt, model, agent_id, append_output, should_cancel):
    """Runner that completes synchronously so tests need no thread coordination."""
    append_output(f"done: {prompt}")


def _setup_session(session_id: str) -> TaskRegistry:
    """Get the per-session registry and wire an instant runner into it."""
    reg = task_manager.get_session_registry(session_id)
    reg.register_runner(_instant_runner)
    return reg


# ---------------------------------------------------------------------------
# Core isolation invariant: list_all() returns ONLY the owning session's tasks
# ---------------------------------------------------------------------------

class TestSessionIsolation:
    """The core bleed-prevention invariant: no cross-session task visibility."""

    def setup_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def test_session_a_tasks_not_visible_to_session_b(self):
        """Tasks spawned in session A must not appear in session B's list_all()."""
        reg_a = _setup_session(SESSION_A)
        _setup_session(SESSION_B)  # ensure session B registry exists

        handle_a = reg_a.spawn("task from session A")

        reg_b = task_manager.get_session_registry(SESSION_B)
        tasks_in_b = reg_b.list_all()
        task_ids_in_b = {h.task_id for h in tasks_in_b}

        assert handle_a.task_id not in task_ids_in_b, (
            f"BLEED DETECTED: task {handle_a.task_id!r} from session A "
            f"appears in session B's list_all(). Cross-session isolation failed."
        )

    def test_session_b_tasks_not_visible_to_session_a(self):
        """Tasks spawned in session B must not appear in session A's list_all()."""
        _setup_session(SESSION_A)
        reg_b = _setup_session(SESSION_B)

        handle_b = reg_b.spawn("task from session B")

        reg_a = task_manager.get_session_registry(SESSION_A)
        tasks_in_a = reg_a.list_all()
        task_ids_in_a = {h.task_id for h in tasks_in_a}

        assert handle_b.task_id not in task_ids_in_a, (
            f"BLEED DETECTED: task {handle_b.task_id!r} from session B "
            f"appears in session A's list_all(). Cross-session isolation failed."
        )

    def test_each_session_sees_only_its_own_tasks(self):
        """Both sessions populated simultaneously -- each sees only its own."""
        reg_a = _setup_session(SESSION_A)
        reg_b = _setup_session(SESSION_B)

        handle_a1 = reg_a.spawn("A task one")
        handle_a2 = reg_a.spawn("A task two")
        handle_b1 = reg_b.spawn("B task one")

        tasks_a = {h.task_id for h in reg_a.list_all()}
        tasks_b = {h.task_id for h in reg_b.list_all()}

        # Session A sees both its tasks
        assert handle_a1.task_id in tasks_a
        assert handle_a2.task_id in tasks_a
        # Session A does NOT see session B's task
        assert handle_b1.task_id not in tasks_a

        # Session B sees its own task
        assert handle_b1.task_id in tasks_b
        # Session B does NOT see session A's tasks
        assert handle_a1.task_id not in tasks_b
        assert handle_a2.task_id not in tasks_b

    def test_get_session_registry_returns_distinct_instances(self):
        """Two different session IDs must resolve to two distinct registry objects."""
        reg_a = task_manager.get_session_registry(SESSION_A)
        reg_b = task_manager.get_session_registry(SESSION_B)
        assert reg_a is not reg_b, (
            "get_session_registry returned the same instance for two different "
            "session IDs -- isolation cannot hold if instances are shared."
        )

    def test_get_session_registry_same_session_returns_same_instance(self):
        """The same session ID must resolve to the same registry (stable mapping)."""
        reg_a1 = task_manager.get_session_registry(SESSION_A)
        reg_a2 = task_manager.get_session_registry(SESSION_A)
        assert reg_a1 is reg_a2, (
            "get_session_registry returned different instances for the same "
            "session ID -- callers would each see a different task pool."
        )


# ---------------------------------------------------------------------------
# Runner-slot isolation: register_runner per session does not bleed
# ---------------------------------------------------------------------------

class TestRunnerSlotIsolation:
    """Runner registered in session A must not be reachable from session B."""

    def setup_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def test_runner_registered_in_a_not_present_in_b(self):
        """Session B's registry has no runner before one is explicitly registered."""
        reg_a = task_manager.get_session_registry(SESSION_A)
        reg_a.register_runner(_instant_runner)

        reg_b = task_manager.get_session_registry(SESSION_B)
        # Session B should have no runner (last-write-wins bleed would put runner there).
        # Attempting to spawn must raise TaskError because no runner is registered.
        with pytest.raises(TaskError, match="no task runner registered"):
            reg_b.spawn("this should fail -- no runner in session B")

    def test_runner_registered_in_b_does_not_overwrite_a_runner(self):
        """Registering a runner in session B does not affect session A."""
        # Use threading.Event to confirm which runner actually fired, with no
        # reliance on wall-clock ordering.
        runner_a_fired = threading.Event()
        runner_b_fired = threading.Event()

        def runner_a(prompt, model, agent_id, append_output, should_cancel):
            runner_a_fired.set()
            append_output("runner A output")

        def runner_b(prompt, model, agent_id, append_output, should_cancel):
            runner_b_fired.set()
            append_output("runner B output")

        reg_a = task_manager.get_session_registry(SESSION_A)
        reg_a.register_runner(runner_a)

        reg_b = task_manager.get_session_registry(SESSION_B)
        reg_b.register_runner(runner_b)

        # Session A spawns -- wait until the task completes so we know which
        # runner executed.
        handle_a = reg_a.spawn("task in A")
        _wait_for_completion(reg_a, handle_a.task_id)

        assert runner_a_fired.is_set(), (
            "Session A's runner never executed -- runner slot may be missing."
        )
        assert not runner_b_fired.is_set(), (
            "Session B's runner executed during a session A spawn -- "
            "runner slot bleed detected."
        )


# ---------------------------------------------------------------------------
# Back-compat: module-level shims and _default_registry remain reachable
# ---------------------------------------------------------------------------

class TestBackCompatShimsPreserved:
    """The module-level shims and _default_registry must remain functional."""

    def setup_method(self, _method):
        task_manager._reset_session_registries_for_tests()
        task_manager._default_registry._reset_for_tests()

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()
        task_manager._default_registry._reset_for_tests()

    def test_default_registry_is_reachable(self):
        """_default_registry must still exist and be a TaskRegistry."""
        assert isinstance(task_manager._default_registry, TaskRegistry)

    def test_module_level_shims_delegate_to_default_registry(self):
        """Module-level list_all() delegates to _default_registry (back-compat)."""
        # Register a runner on the default registry and spawn a task via shim.
        task_manager._default_registry.register_runner(_instant_runner)
        handle = task_manager._default_registry.spawn("shim compat task")
        # Module-level list_all() must return this task.
        all_tasks = {h.task_id for h in task_manager.list_all()}
        assert handle.task_id in all_tasks, (
            "Module-level list_all() no longer delegates to _default_registry. "
            "Back-compat surface is broken."
        )

    def test_pep562_getattr_runner_still_resolves(self):
        """task_manager._runner resolves to _default_registry._runner (PEP 562)."""
        task_manager._default_registry.register_runner(_instant_runner)
        assert task_manager._runner is _instant_runner
        task_manager._default_registry.clear_runner()
        assert task_manager._runner is None


# ---------------------------------------------------------------------------
# Reset helper: _reset_session_registries_for_tests clears all per-session state
# ---------------------------------------------------------------------------

class TestSessionResetHelper:
    """The module-level reset helper must clear the per-session registry dict."""

    def teardown_method(self, _method):
        task_manager._reset_session_registries_for_tests()

    def test_reset_clears_all_session_registries(self):
        """After reset, previously created sessions must not be reachable as same instance."""
        reg_before = task_manager.get_session_registry(SESSION_A)
        task_manager._reset_session_registries_for_tests()
        reg_after = task_manager.get_session_registry(SESSION_A)
        # After reset the mapping is gone; a new instance is created.
        assert reg_before is not reg_after, (
            "_reset_session_registries_for_tests did not clear the session "
            "registry dict; the pre-reset instance was returned."
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _wait_for_completion(reg: TaskRegistry, task_id: str, timeout: float = 2.0) -> None:
    """Block until the given task reaches a terminal state."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        handle = reg.get(task_id)
        if handle and handle.status in (
            TaskStatus.DONE, TaskStatus.ERROR, TaskStatus.CANCELLED
        ):
            return
        time.sleep(0.02)
