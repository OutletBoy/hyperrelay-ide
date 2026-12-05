"""
T9.0 Autopilot — Task Queue Tests
====================================
Verifies:
1. AutopilotTask / TaskResult / AutopilotConfig serialization round-trips
2. Queue load/save with atomic writes
3. pick_next_task priority ordering
4. Dependency resolution (blocked ↔ next transitions)
5. CRUD operations (add, update, get_by_id)
6. GAP-7 stale IN_PROGRESS recovery
7. Invariant D: require_human_merge cannot be disabled

Run:  py -m pytest tests/test_t9_autopilot_queue.py -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.engine.autopilot.contracts import (
    AutopilotConfig,
    AutopilotTask,
    TaskResult,
    TaskScope,
    TaskStatus,
)
from server.engine.autopilot.queue import (
    add_task,
    get_task_by_id,
    load_queue,
    pick_next_task,
    recover_stale_tasks,
    resolve_dependencies,
    save_queue,
    update_task_status,
)


# ════════════════════════════════════════════════════════════════════════════
# Contracts — Serialization
# ════════════════════════════════════════════════════════════════════════════


class TestTaskResultSerialization:
    def test_round_trip(self):
        r = TaskResult(
            status="passed",
            test_output="12/12 pass",
            files_changed=["a.py", "b.py"],
            commit_sha="abc123",
            duration_seconds=45,
            token_usage=12000,
        )
        d = r.to_dict()
        r2 = TaskResult.from_dict(d)
        assert r2.status == "passed"
        assert r2.files_changed == ["a.py", "b.py"]
        assert r2.commit_sha == "abc123"
        assert r2.token_usage == 12000

    def test_from_empty_dict(self):
        r = TaskResult.from_dict({})
        assert r.status == "unknown"

    def test_from_none(self):
        r = TaskResult.from_dict(None)
        assert r.status == "unknown"


class TestAutopilotTaskSerialization:
    def test_round_trip(self):
        t = AutopilotTask(
            id="T3.3.3-5A",
            title="HEARTBEAT_OK Suppression",
            plan_ref="docs/plans/heartbeat.md#phase-5a",
            scope="backend",
            files=["server/engine/heartbeat/heartbeat.py"],
            test_files=["tests/test_heartbeat.py"],
            done_when="HEARTBEAT_OK not persisted",
            priority=1,
            depends_on=["T3.3.3-4"],
        )
        d = t.to_dict()
        t2 = AutopilotTask.from_dict(d)
        assert t2.id == "T3.3.3-5A"
        assert t2.priority == 1
        assert t2.depends_on == ["T3.3.3-4"]
        assert t2.created_at  # Auto-populated

    def test_round_trip_with_result(self):
        t = AutopilotTask(
            id="X1",
            title="Test task",
            result=TaskResult(status="passed", commit_sha="def456"),
        )
        d = t.to_dict()
        t2 = AutopilotTask.from_dict(d)
        assert t2.result is not None
        assert t2.result.commit_sha == "def456"

    def test_auto_created_at(self):
        t = AutopilotTask(id="X2", title="Test")
        assert t.created_at  # Should be auto-populated


class TestAutopilotConfigSerialization:
    def test_round_trip(self):
        c = AutopilotConfig(enabled=True, max_tokens_per_task=300_000)
        d = c.to_dict()
        c2 = AutopilotConfig.from_dict(d)
        assert c2.enabled is True
        assert c2.max_tokens_per_task == 300_000

    def test_invariant_d_cannot_disable_human_merge(self):
        """Invariant D: require_human_merge is ALWAYS True."""
        d = {"enabled": True, "require_human_merge": False}
        c = AutopilotConfig.from_dict(d)
        assert c.require_human_merge is True, "Invariant D violated!"

    def test_defaults(self):
        c = AutopilotConfig()
        assert c.enabled is False
        assert c.allowed_scopes == ["backend", "docs"]
        assert c.require_human_merge is True


# ════════════════════════════════════════════════════════════════════════════
# Queue — Load / Save
# ════════════════════════════════════════════════════════════════════════════


class TestQueueLoadSave:
    def test_save_and_load_round_trip(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        tasks = [
            AutopilotTask(id="A", title="Task A", priority=2),
            AutopilotTask(id="B", title="Task B", priority=1),
        ]
        save_queue(qp, tasks)
        loaded = load_queue(qp)
        assert len(loaded) == 2
        assert loaded[0].id == "A"
        assert loaded[1].id == "B"

    def test_load_missing_file(self, tmp_path):
        qp = str(tmp_path / "nonexistent.json")
        tasks = load_queue(qp)
        assert tasks == []

    def test_load_corrupt_json(self, tmp_path):
        qp = tmp_path / "queue.json"
        qp.write_text("NOT VALID JSON {{{")
        tasks = load_queue(str(qp))
        assert tasks == []

    def test_load_non_array_json(self, tmp_path):
        qp = tmp_path / "queue.json"
        qp.write_text('{"not": "an array"}')
        tasks = load_queue(str(qp))
        assert tasks == []

    def test_save_creates_parent_dirs(self, tmp_path):
        qp = str(tmp_path / "deep" / "nested" / "queue.json")
        save_queue(qp, [AutopilotTask(id="X", title="Test")])
        loaded = load_queue(qp)
        assert len(loaded) == 1

    def test_atomic_write_uses_tmp(self, tmp_path):
        """Save should use .tmp → rename for atomicity."""
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [AutopilotTask(id="A", title="Test")])
        # .tmp should not remain
        assert not Path(qp).with_suffix(".tmp").exists()
        assert Path(qp).exists()


# ════════════════════════════════════════════════════════════════════════════
# Queue — Pick Next Task
# ════════════════════════════════════════════════════════════════════════════


class TestPickNextTask:
    def test_picks_highest_priority(self):
        tasks = [
            AutopilotTask(id="A", title="Low", priority=10, status="next"),
            AutopilotTask(id="B", title="High", priority=1, status="next"),
            AutopilotTask(id="C", title="Med", priority=5, status="next"),
        ]
        picked = pick_next_task(tasks)
        assert picked is not None
        assert picked.id == "B"

    def test_fifo_within_same_priority(self):
        tasks = [
            AutopilotTask(id="A", title="First", priority=1, status="next"),
            AutopilotTask(id="B", title="Second", priority=1, status="next"),
        ]
        picked = pick_next_task(tasks)
        assert picked.id == "A"  # First in list wins

    def test_skips_non_next_statuses(self):
        tasks = [
            AutopilotTask(id="A", title="Done", priority=1, status="merged"),
            AutopilotTask(id="B", title="Doing", priority=1, status="in_progress"),
            AutopilotTask(id="C", title="Ready", priority=5, status="next"),
        ]
        picked = pick_next_task(tasks)
        assert picked.id == "C"

    def test_empty_queue(self):
        assert pick_next_task([]) is None

    def test_no_next_tasks(self):
        tasks = [
            AutopilotTask(id="A", title="Done", status="merged"),
            AutopilotTask(id="B", title="Failed", status="failed"),
        ]
        assert pick_next_task(tasks) is None


# ════════════════════════════════════════════════════════════════════════════
# Queue — Dependency Resolution
# ════════════════════════════════════════════════════════════════════════════


class TestDependencyResolution:
    def test_unblock_when_deps_merged(self):
        tasks = [
            AutopilotTask(id="A", title="Dep", status="merged"),
            AutopilotTask(id="B", title="Blocked", status="blocked", depends_on=["A"]),
        ]
        resolve_dependencies(tasks)
        assert tasks[1].status == "next"

    def test_stay_blocked_when_deps_not_merged(self):
        tasks = [
            AutopilotTask(id="A", title="Dep", status="in_progress"),
            AutopilotTask(id="B", title="Blocked", status="blocked", depends_on=["A"]),
        ]
        resolve_dependencies(tasks)
        assert tasks[1].status == "blocked"

    def test_block_next_with_unmet_deps(self):
        tasks = [
            AutopilotTask(id="A", title="Dep", status="next"),
            AutopilotTask(id="B", title="Premature", status="next", depends_on=["A"]),
        ]
        resolve_dependencies(tasks)
        assert tasks[1].status == "blocked"

    def test_no_deps_unaffected(self):
        tasks = [
            AutopilotTask(id="A", title="Free", status="next"),
        ]
        resolve_dependencies(tasks)
        assert tasks[0].status == "next"

    def test_multi_dep_all_merged(self):
        tasks = [
            AutopilotTask(id="A", title="Dep1", status="merged"),
            AutopilotTask(id="B", title="Dep2", status="merged"),
            AutopilotTask(id="C", title="Target", status="blocked", depends_on=["A", "B"]),
        ]
        resolve_dependencies(tasks)
        assert tasks[2].status == "next"

    def test_multi_dep_partial(self):
        tasks = [
            AutopilotTask(id="A", title="Dep1", status="merged"),
            AutopilotTask(id="B", title="Dep2", status="in_progress"),
            AutopilotTask(id="C", title="Target", status="blocked", depends_on=["A", "B"]),
        ]
        resolve_dependencies(tasks)
        assert tasks[2].status == "blocked"


# ════════════════════════════════════════════════════════════════════════════
# Queue — CRUD
# ════════════════════════════════════════════════════════════════════════════


class TestQueueCRUD:
    def test_add_task(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        task = AutopilotTask(id="NEW-1", title="New task")
        result = add_task(qp, task)
        assert result.id == "NEW-1"
        loaded = load_queue(qp)
        assert len(loaded) == 1

    def test_add_duplicate_raises(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        add_task(qp, AutopilotTask(id="DUP", title="First"))
        with pytest.raises(ValueError, match="already exists"):
            add_task(qp, AutopilotTask(id="DUP", title="Second"))

    def test_update_task_status(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        add_task(qp, AutopilotTask(id="T1", title="Task"))
        updated = update_task_status(qp, "T1", "in_progress", branch="autopilot/T1")
        assert updated is not None
        assert updated.status == "in_progress"
        assert updated.branch == "autopilot/T1"

    def test_update_nonexistent_returns_none(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        assert update_task_status(qp, "NOPE", "failed") is None

    def test_get_task_by_id(self):
        tasks = [
            AutopilotTask(id="A", title="A"),
            AutopilotTask(id="B", title="B"),
        ]
        assert get_task_by_id(tasks, "B").title == "B"
        assert get_task_by_id(tasks, "C") is None


# ════════════════════════════════════════════════════════════════════════════
# GAP-7: Stale IN_PROGRESS Recovery
# ════════════════════════════════════════════════════════════════════════════


class TestStaleRecovery:
    def test_recover_stale_in_progress(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        tasks = [
            AutopilotTask(id="A", title="Stale", status="in_progress", branch="autopilot/A"),
            AutopilotTask(id="B", title="Normal", status="next"),
        ]
        save_queue(qp, tasks)
        recovered = recover_stale_tasks(qp)
        assert recovered == ["A"]
        reloaded = load_queue(qp)
        assert reloaded[0].status == "next"
        assert reloaded[0].branch is None

    def test_no_stale_tasks(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        tasks = [
            AutopilotTask(id="A", title="Done", status="merged"),
            AutopilotTask(id="B", title="Ready", status="next"),
        ]
        save_queue(qp, tasks)
        recovered = recover_stale_tasks(qp)
        assert recovered == []

    def test_recover_multiple_stale(self, tmp_path):
        qp = str(tmp_path / "queue.json")
        tasks = [
            AutopilotTask(id="A", title="Stale1", status="in_progress"),
            AutopilotTask(id="B", title="Stale2", status="in_progress"),
            AutopilotTask(id="C", title="Fine", status="next"),
        ]
        save_queue(qp, tasks)
        recovered = recover_stale_tasks(qp)
        assert set(recovered) == {"A", "B"}
