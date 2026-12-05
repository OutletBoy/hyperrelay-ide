"""
T9.0 Autopilot — Session Orchestrator
========================================
The central coordinator that picks tasks, spawns isolated sessions,
manages the beat cycle (branch → implement → test → commit → review),
and enforces scope/budget constraints.

Design rule (§19 convergence): The orchestrator exposes a ``TaskExecutor``
interface separating *what to do next* (strategy — replaceable by T3.3.4
Supervisor) from *how to do it* (execution — shared infrastructure).

Public API:
    AutopilotOrchestrator(project_root, config)
        .run_next_task()    → Optional[AutopilotTask]  (execute one task)
        .get_status()       → Dict                      (queue snapshot)
        .is_running          → bool

Created: T9.0 Phase A.5 — 2026-03-21
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.autopilot.contracts import (
    AutopilotConfig,
    AutopilotTask,
    TaskResult,
    TaskStatus,
)
from server.engine.autopilot.queue import (
    load_queue,
    pick_next_task,
    recover_stale_tasks,
    resolve_dependencies,
    save_queue,
    update_task_status,
)
from server.engine.autopilot.git_safety import (
    commit_changes,
    create_task_branch,
    delete_branch,
    get_changed_files,
    get_current_branch,
    revert_head,
    switch_to_main,
    validate_scope,
)
from server.engine.autopilot.agent_soul import (
    build_autopilot_prompt,
    build_first_message,
)


# ════════════════════════════════════════════════════════════════════════════
# Audit Logger
# ════════════════════════════════════════════════════════════════════════════


def _write_audit_log(
    log_dir: str, task_id: str, event: str, data: Dict[str, Any]
) -> None:
    """Append a structured event to the task's audit log."""
    d = Path(log_dir)
    d.mkdir(parents=True, exist_ok=True)
    log_file = d / f"{task_id}.jsonl"
    record = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,
        **data,
    }
    try:
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


# ════════════════════════════════════════════════════════════════════════════
# Orchestrator
# ════════════════════════════════════════════════════════════════════════════


class AutopilotOrchestrator:
    """Manages the autopilot task execution lifecycle.

    This class implements the *execution* layer.  The *strategy* layer
    (what task to pick next) is currently deterministic (priority queue).
    T3.3.4 will replace the strategy with an LLM Supervisor.
    """

    def __init__(
        self,
        project_root: str,
        config: Optional[AutopilotConfig] = None,
    ) -> None:
        self.project_root = project_root
        self.config = config or AutopilotConfig()
        self.queue_path = os.path.join(project_root, self.config.queue_path)
        self.log_dir = os.path.join(project_root, self.config.log_dir)
        self._running = False
        self._current_task: Optional[AutopilotTask] = None

        # GAP-7: Recover stale tasks on startup
        recovered = recover_stale_tasks(self.queue_path)
        if recovered:
            print(f"🔧 [Autopilot] Recovered {len(recovered)} stale tasks: {recovered}")

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def current_task(self) -> Optional[AutopilotTask]:
        return self._current_task

    # ── Strategy Layer (replaceable by T3.3.4 Supervisor) ──────────────

    def _pick_task(self) -> Optional[AutopilotTask]:
        """Select the next task from the queue.

        This is the strategy method T3.3.4 will replace with LLM-based
        decision-making.
        """
        tasks = load_queue(self.queue_path)
        resolve_dependencies(tasks)
        save_queue(self.queue_path, tasks)
        return pick_next_task(tasks)

    # ── Execution Layer (shared infrastructure) ────────────────────────

    def run_next_task(self) -> Optional[AutopilotTask]:
        """Execute the next eligible task through the full beat cycle.

        Returns the task after execution (with result populated), or
        None if no tasks are available.

        Beat cycle:
            1. Pick task
            2. Create branch
            3. Build prompt (agent_soul)
            4. [Execute via LLM — deferred to caller/API route]
            5. Validate scope
            6. Run tests
            7. Commit or revert
        """
        if self._running:
            return None

        task = self._pick_task()
        if not task:
            return None

        self._running = True
        self._current_task = task
        start_time = time.time()

        _write_audit_log(self.log_dir, task.id, "TASK_STARTED", {
            "title": task.title,
            "scope": task.scope,
            "files": task.files,
        })

        try:
            # Validate scope is allowed
            if task.scope not in self.config.allowed_scopes:
                return self._fail_task(
                    task, f"Scope '{task.scope}' not in allowed_scopes {self.config.allowed_scopes}"
                )

            # Step 2: Create git branch
            branch_result = create_task_branch(self.project_root, task.id)
            if not branch_result:
                return self._fail_task(task, f"Git branch creation failed: {branch_result.message}")

            branch_name = branch_result.message

            # Update task status to in_progress
            update_task_status(
                self.queue_path, task.id, TaskStatus.IN_PROGRESS,
                branch=branch_name,
                started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )

            _write_audit_log(self.log_dir, task.id, "BRANCH_CREATED", {
                "branch": branch_name,
            })

            # Step 3: Build the autopilot prompt + first message
            system_prompt = build_autopilot_prompt(task)
            first_message = build_first_message(task)

            # Return the prepared task — the actual LLM execution is
            # handled by the API route / caller, not the orchestrator.
            # This keeps the orchestrator LLM-agnostic.
            task.branch = branch_name
            task._system_prompt = system_prompt
            task._first_message = first_message
            return task

        except Exception as e:
            return self._fail_task(task, f"Orchestrator error: {e}")
        finally:
            self._running = False

    def complete_task(
        self,
        task_id: str,
        test_passed: bool,
        test_output: str = "",
        files_changed: Optional[List[str]] = None,
        token_usage: int = 0,
    ) -> Optional[AutopilotTask]:
        """Called after the LLM finishes executing.  Handles commit/revert.

        If tests passed → validate scope → commit → mark REVIEW.
        If tests failed → increment retry or revert → mark FAILED.
        """
        tasks = load_queue(self.queue_path)
        task = None
        for t in tasks:
            if t.id == task_id:
                task = t
                break
        if not task:
            return None

        actual_changed = files_changed or get_changed_files(self.project_root)
        duration = 0
        if task.started_at:
            try:
                import datetime
                start = datetime.datetime.fromisoformat(task.started_at.replace("Z", "+00:00"))
                duration = int((datetime.datetime.now(datetime.timezone.utc) - start).total_seconds())
            except Exception:
                pass

        if test_passed:
            # Scope validation
            scope_check = validate_scope(actual_changed, task.files, task.test_files)
            if not scope_check:
                _write_audit_log(self.log_dir, task_id, "SCOPE_VIOLATION", {
                    "violations": scope_check.violations,
                })
                # Revert and fail
                revert_head(self.project_root)
                switch_to_main(self.project_root)
                if task.branch:
                    delete_branch(self.project_root, task.branch)

                task.status = TaskStatus.FAILED
                task.result = TaskResult(
                    status="failed",
                    error_message=f"Scope violation: {scope_check.violations}",
                    files_changed=actual_changed,
                    duration_seconds=duration,
                    token_usage=token_usage,
                )
                task.completed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                save_queue(self.queue_path, tasks)
                return task

            # Commit
            commit_result = commit_changes(self.project_root, task_id, task.title)
            if commit_result:
                task.status = TaskStatus.REVIEW
                task.result = TaskResult(
                    status="passed",
                    test_output=test_output,
                    files_changed=actual_changed,
                    commit_sha=commit_result.sha,
                    duration_seconds=duration,
                    token_usage=token_usage,
                )
                _write_audit_log(self.log_dir, task_id, "TASK_REVIEW", {
                    "commit_sha": commit_result.sha,
                    "files_changed": actual_changed,
                })
            else:
                task.status = TaskStatus.FAILED
                task.result = TaskResult(
                    status="error",
                    error_message=f"Commit failed: {commit_result.message}",
                    duration_seconds=duration,
                    token_usage=token_usage,
                )
        else:
            # Test failed — retry or fail
            task.retry_count += 1
            if task.retry_count >= task.max_retries:
                # Revert and fail permanently
                revert_head(self.project_root)
                switch_to_main(self.project_root)
                if task.branch:
                    delete_branch(self.project_root, task.branch)

                task.status = TaskStatus.FAILED
                task.result = TaskResult(
                    status="failed",
                    test_output=test_output,
                    error_message=f"Tests failed after {task.retry_count} retries",
                    files_changed=actual_changed,
                    duration_seconds=duration,
                    token_usage=token_usage,
                )
                task.completed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                _write_audit_log(self.log_dir, task_id, "TASK_FAILED", {
                    "retries": task.retry_count,
                    "test_output": test_output[:500],
                })
            else:
                # Still has retries left — stay in_progress
                _write_audit_log(self.log_dir, task_id, "RETRY", {
                    "retry_count": task.retry_count,
                    "max_retries": task.max_retries,
                })

        if task.status in (TaskStatus.REVIEW, TaskStatus.FAILED):
            task.completed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        save_queue(self.queue_path, tasks)
        return task

    def _fail_task(self, task: AutopilotTask, reason: str) -> AutopilotTask:
        """Mark a task as FAILED and clean up."""
        _write_audit_log(self.log_dir, task.id, "TASK_FAILED", {"reason": reason})

        # Try to switch back to main and clean up branch
        switch_to_main(self.project_root)
        if task.branch:
            delete_branch(self.project_root, task.branch)

        update_task_status(
            self.queue_path, task.id, TaskStatus.FAILED,
            completed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        task.status = TaskStatus.FAILED
        task.result = TaskResult(status="error", error_message=reason)
        self._current_task = None
        return task

    # ── Status ─────────────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        """Return a snapshot of the autopilot state for the API."""
        tasks = load_queue(self.queue_path)
        counts = {}
        for t in tasks:
            counts[t.status] = counts.get(t.status, 0) + 1

        return {
            "enabled": self.config.enabled,
            "running": self._running,
            "current_task": self._current_task.to_dict() if self._current_task else None,
            "queue_size": len(tasks),
            "status_counts": counts,
            "allowed_scopes": self.config.allowed_scopes,
            "require_human_merge": True,  # Invariant D
        }
