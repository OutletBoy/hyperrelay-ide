"""
T9.0 Autopilot — Orchestrator Tests
======================================
Verifies:
1. Task picking + dependency resolution integration
2. run_next_task creates branch and builds prompt
3. complete_task with passing tests → commit → REVIEW
4. complete_task with failing tests → retry → FAILED
5. Scope violation detection and revert
6. GAP-7 stale recovery on init
7. Status reporting
8. Agent soul prompt construction

Run:  py -m pytest tests/test_t9_autopilot_orchestrator.py -v
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.engine.autopilot.contracts import (
    AutopilotConfig,
    AutopilotTask,
    TaskResult,
    TaskStatus,
)
from server.engine.autopilot.queue import save_queue, load_queue
from server.engine.autopilot.agent_soul import (
    build_autopilot_prompt,
    build_first_message,
    build_task_context,
)
from server.engine.autopilot.orchestrator import (
    AutopilotOrchestrator,
    _write_audit_log,
)


# ════════════════════════════════════════════════════════════════════════════
# Agent Soul Tests
# ════════════════════════════════════════════════════════════════════════════


class TestAgentSoul:
    def test_build_prompt_contains_protocol(self):
        task = AutopilotTask(id="T1", title="Fix bug", files=["a.py"])
        prompt = build_autopilot_prompt(task)
        assert "Autopilot Agent" in prompt
        assert "AUTOPILOT_SUCCESS" in prompt
        assert "AUTOPILOT_FAILURE" in prompt
        assert "`a.py`" in prompt

    def test_build_prompt_includes_test_command(self):
        task = AutopilotTask(
            id="T1", title="Fix", files=["a.py"],
            test_files=["tests/test_a.py", "tests/test_b.py"],
        )
        prompt = build_autopilot_prompt(task)
        assert "py -m pytest tests/test_a.py tests/test_b.py -v" in prompt

    def test_build_task_context_includes_done_when(self):
        task = AutopilotTask(
            id="T1", title="Fix", done_when="Tests pass and no regressions",
            files=["a.py"],
        )
        ctx = build_task_context(task)
        assert "Tests pass and no regressions" in ctx

    def test_build_first_message(self):
        task = AutopilotTask(
            id="T1", title="Fix heartbeat",
            plan_ref="docs/plans/hb.md#phase-5",
            done_when="HEARTBEAT_OK suppressed",
            files=["server/engine/hb.py"],
        )
        msg = build_first_message(task)
        assert "T1" in msg
        assert "Fix heartbeat" in msg
        assert "docs/plans/hb.md#phase-5" in msg
        assert "HEARTBEAT_OK suppressed" in msg


# ════════════════════════════════════════════════════════════════════════════
# Audit Logger
# ════════════════════════════════════════════════════════════════════════════


class TestAuditLog:
    def test_writes_jsonl(self, tmp_path):
        _write_audit_log(str(tmp_path), "T1", "TEST_EVENT", {"key": "val"})
        log_file = tmp_path / "T1.jsonl"
        assert log_file.exists()
        record = json.loads(log_file.read_text().strip())
        assert record["event"] == "TEST_EVENT"
        assert record["key"] == "val"
        assert "timestamp" in record

    def test_appends_multiple_events(self, tmp_path):
        _write_audit_log(str(tmp_path), "T1", "EVENT_1", {})
        _write_audit_log(str(tmp_path), "T1", "EVENT_2", {})
        lines = (tmp_path / "T1.jsonl").read_text().strip().splitlines()
        assert len(lines) == 2


# ════════════════════════════════════════════════════════════════════════════
# Orchestrator — Initialization
# ════════════════════════════════════════════════════════════════════════════


class TestOrchestratorInit:
    def test_recovers_stale_tasks_on_init(self, tmp_path):
        qp = tmp_path / "relay" / "autopilot" / "queue.json"
        qp.parent.mkdir(parents=True)
        tasks = [
            AutopilotTask(id="STALE", title="Stale", status="in_progress"),
            AutopilotTask(id="OK", title="Ready", status="next"),
        ]
        save_queue(str(qp), tasks)

        config = AutopilotConfig(queue_path="relay/autopilot/queue.json")
        orch = AutopilotOrchestrator(str(tmp_path), config)

        reloaded = load_queue(str(qp))
        assert reloaded[0].status == "next"  # Recovered

    def test_status_report(self, tmp_path):
        qp = tmp_path / "relay" / "autopilot" / "queue.json"
        qp.parent.mkdir(parents=True)
        tasks = [
            AutopilotTask(id="A", title="A", status="next"),
            AutopilotTask(id="B", title="B", status="merged"),
        ]
        save_queue(str(qp), tasks)

        config = AutopilotConfig(queue_path="relay/autopilot/queue.json")
        orch = AutopilotOrchestrator(str(tmp_path), config)
        status = orch.get_status()

        assert status["queue_size"] == 2
        assert status["status_counts"]["next"] == 1
        assert status["status_counts"]["merged"] == 1
        assert status["require_human_merge"] is True


# ════════════════════════════════════════════════════════════════════════════
# Orchestrator — run_next_task
# ════════════════════════════════════════════════════════════════════════════


class TestRunNextTask:
    def _setup_queue(self, tmp_path, tasks):
        qp = tmp_path / "relay" / "autopilot" / "queue.json"
        qp.parent.mkdir(parents=True, exist_ok=True)
        save_queue(str(qp), tasks)
        config = AutopilotConfig(
            queue_path="relay/autopilot/queue.json",
            log_dir="relay/autopilot/logs",
        )
        return AutopilotOrchestrator(str(tmp_path), config)

    @patch("server.engine.autopilot.orchestrator.create_task_branch")
    def test_picks_and_branches(self, mock_branch, tmp_path):
        from server.engine.autopilot.git_safety import GitResult
        mock_branch.return_value = GitResult(success=True, message="autopilot/T1")

        orch = self._setup_queue(tmp_path, [
            AutopilotTask(id="T1", title="Fix bug", status="next",
                          files=["server/foo.py"], scope="backend"),
        ])
        task = orch.run_next_task()

        assert task is not None
        assert task.id == "T1"
        assert task.branch == "autopilot/T1"
        assert hasattr(task, "_system_prompt")
        assert "Autopilot Agent" in task._system_prompt

    @patch("server.engine.autopilot.orchestrator.create_task_branch")
    def test_no_tasks_returns_none(self, mock_branch, tmp_path):
        orch = self._setup_queue(tmp_path, [
            AutopilotTask(id="A", title="Done", status="merged"),
        ])
        assert orch.run_next_task() is None

    @patch("server.engine.autopilot.orchestrator.create_task_branch")
    @patch("server.engine.autopilot.orchestrator.switch_to_main")
    def test_disallowed_scope_fails(self, mock_main, mock_branch, tmp_path):
        from server.engine.autopilot.git_safety import GitResult
        mock_main.return_value = GitResult(success=True)

        orch = self._setup_queue(tmp_path, [
            AutopilotTask(id="T1", title="Frontend", status="next",
                          files=["js/app.js"], scope="frontend"),
        ])
        task = orch.run_next_task()
        assert task.status == TaskStatus.FAILED
        assert "Scope" in task.result.error_message

    @patch("server.engine.autopilot.orchestrator.create_task_branch")
    @patch("server.engine.autopilot.orchestrator.switch_to_main")
    def test_branch_failure_fails_task(self, mock_main, mock_branch, tmp_path):
        from server.engine.autopilot.git_safety import GitResult
        mock_branch.return_value = GitResult(success=False, message="git error")
        mock_main.return_value = GitResult(success=True)

        orch = self._setup_queue(tmp_path, [
            AutopilotTask(id="T1", title="Fix", status="next",
                          files=["a.py"], scope="backend"),
        ])
        task = orch.run_next_task()
        assert task.status == TaskStatus.FAILED


# ════════════════════════════════════════════════════════════════════════════
# Orchestrator — complete_task
# ════════════════════════════════════════════════════════════════════════════


class TestCompleteTask:
    def _setup(self, tmp_path, task_status="in_progress", retry_count=0):
        qp = tmp_path / "relay" / "autopilot" / "queue.json"
        qp.parent.mkdir(parents=True, exist_ok=True)
        # Write as 'next' initially so stale recovery in __init__ doesn't touch it
        tasks = [
            AutopilotTask(
                id="T1", title="Fix bug", status="next",
                files=["server/foo.py"], test_files=["tests/test_foo.py"],
                branch="autopilot/T1",
                started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                max_retries=2, retry_count=retry_count,
            ),
        ]
        save_queue(str(qp), tasks)
        config = AutopilotConfig(
            queue_path="relay/autopilot/queue.json",
            log_dir="relay/autopilot/logs",
        )
        orch = AutopilotOrchestrator(str(tmp_path), config)
        # Now set the actual desired status AFTER init
        if task_status != "next":
            from server.engine.autopilot.queue import update_task_status
            update_task_status(str(qp), "T1", task_status, retry_count=retry_count)
        return orch

    @patch("server.engine.autopilot.orchestrator.commit_changes")
    @patch("server.engine.autopilot.orchestrator.validate_scope")
    @patch("server.engine.autopilot.orchestrator.get_changed_files")
    def test_passing_tests_commit_review(self, mock_files, mock_scope, mock_commit, tmp_path):
        from server.engine.autopilot.git_safety import GitResult, ScopeResult
        mock_files.return_value = ["server/foo.py"]
        mock_scope.return_value = ScopeResult(valid=True)
        mock_commit.return_value = GitResult(success=True, message="committed", sha="abc123")

        orch = self._setup(tmp_path)
        result = orch.complete_task("T1", test_passed=True, test_output="12/12 pass")

        assert result is not None
        assert result.status == TaskStatus.REVIEW
        assert result.result.status == "passed"
        assert result.result.commit_sha == "abc123"

    @patch("server.engine.autopilot.orchestrator.get_changed_files")
    def test_failing_tests_retry(self, mock_files, tmp_path):
        mock_files.return_value = ["server/foo.py"]

        orch = self._setup(tmp_path, task_status="in_progress")
        result = orch.complete_task("T1", test_passed=False, test_output="2 FAILED")

        assert result is not None
        assert result.retry_count == 1
        # Still in_progress — has retries left
        assert result.status == TaskStatus.IN_PROGRESS

    @patch("server.engine.autopilot.orchestrator.delete_branch")
    @patch("server.engine.autopilot.orchestrator.switch_to_main")
    @patch("server.engine.autopilot.orchestrator.revert_head")
    @patch("server.engine.autopilot.orchestrator.get_changed_files")
    def test_max_retries_revert_fail(self, mock_files, mock_revert, mock_main, mock_del, tmp_path):
        from server.engine.autopilot.git_safety import GitResult
        mock_files.return_value = ["server/foo.py"]
        mock_revert.return_value = GitResult(success=True)
        mock_main.return_value = GitResult(success=True)
        mock_del.return_value = GitResult(success=True)

        # retry_count=1 + this failure = 2 = max_retries → FAILED
        orch = self._setup(tmp_path, task_status="in_progress", retry_count=1)
        result = orch.complete_task("T1", test_passed=False, test_output="STILL FAILING")

        assert result.status == TaskStatus.FAILED
        assert "2 retries" in result.result.error_message
        mock_revert.assert_called_once()

    @patch("server.engine.autopilot.orchestrator.delete_branch")
    @patch("server.engine.autopilot.orchestrator.switch_to_main")
    @patch("server.engine.autopilot.orchestrator.revert_head")
    @patch("server.engine.autopilot.orchestrator.validate_scope")
    @patch("server.engine.autopilot.orchestrator.get_changed_files")
    def test_scope_violation_reverts(self, mock_files, mock_scope, mock_revert, mock_main, mock_del, tmp_path):
        from server.engine.autopilot.git_safety import GitResult, ScopeResult
        mock_files.return_value = ["server/foo.py", "js/evil.js"]
        mock_scope.return_value = ScopeResult(valid=False, violations=["js/evil.js"])
        mock_revert.return_value = GitResult(success=True)
        mock_main.return_value = GitResult(success=True)
        mock_del.return_value = GitResult(success=True)

        orch = self._setup(tmp_path)
        result = orch.complete_task("T1", test_passed=True, test_output="12/12 pass")

        assert result.status == TaskStatus.FAILED
        assert "Scope violation" in result.result.error_message
        mock_revert.assert_called_once()

    def test_complete_nonexistent_task(self, tmp_path):
        orch = self._setup(tmp_path)
        result = orch.complete_task("NOPE", test_passed=True)
        assert result is None
