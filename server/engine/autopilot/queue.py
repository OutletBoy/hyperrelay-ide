"""
T9.0 Autopilot — Task Queue CRUD
==================================
Reads, writes, and manages the ``relay/autopilot/queue.json`` task queue.

All operations are atomic — the entire queue is loaded, modified, and
written back as a single JSON file.  This is safe for a single-writer
system (the orchestrator).

Public API:
    load_queue(path)              → List[AutopilotTask]
    save_queue(path, tasks)       → None
    pick_next_task(tasks)         → Optional[AutopilotTask]
    add_task(path, task)          → AutopilotTask
    update_task_status(path, id, status, **fields) → Optional[AutopilotTask]
    get_task_by_id(tasks, id)     → Optional[AutopilotTask]
    resolve_dependencies(tasks)   → None  (mutates blocked/unblocked)

Created: T9.0 Phase A.2 — 2026-03-21
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.autopilot.contracts import (
    AutopilotTask,
    TaskResult,
    TaskStatus,
)


# ════════════════════════════════════════════════════════════════════════════
# Load / Save
# ════════════════════════════════════════════════════════════════════════════


def load_queue(queue_path: str) -> List[AutopilotTask]:
    """Load the task queue from disk.  Returns empty list if missing."""
    p = Path(queue_path)
    if not p.exists():
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return [AutopilotTask.from_dict(d) for d in data if isinstance(d, dict)]
    except (json.JSONDecodeError, OSError):
        return []


def save_queue(queue_path: str, tasks: List[AutopilotTask]) -> None:
    """Atomically write the task queue to disk."""
    p = Path(queue_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    serialized = [t.to_dict() for t in tasks]
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(serialized, f, indent=2, ensure_ascii=False, default=str)
    tmp.replace(p)


# ════════════════════════════════════════════════════════════════════════════
# Dependency Resolution
# ════════════════════════════════════════════════════════════════════════════


def resolve_dependencies(tasks: List[AutopilotTask]) -> None:
    """Mutate task statuses based on dependency satisfaction.

    - If a task is ``BLOCKED`` and all its ``depends_on`` tasks are
      ``MERGED``, promote it to ``NEXT``.
    - If a task is ``NEXT`` but has unmet dependencies, demote it
      to ``BLOCKED``.
    """
    merged_ids = {t.id for t in tasks if t.status == TaskStatus.MERGED}
    for task in tasks:
        if not task.depends_on:
            continue
        all_met = all(dep_id in merged_ids for dep_id in task.depends_on)
        if task.status == TaskStatus.BLOCKED and all_met:
            task.status = TaskStatus.NEXT
        elif task.status == TaskStatus.NEXT and not all_met:
            task.status = TaskStatus.BLOCKED


# ════════════════════════════════════════════════════════════════════════════
# Task Picking
# ════════════════════════════════════════════════════════════════════════════


def pick_next_task(tasks: List[AutopilotTask]) -> Optional[AutopilotTask]:
    """Return the highest-priority NEXT task, or None if queue is empty.

    Lower ``priority`` number = higher priority.  FIFO within same level.
    """
    candidates = [t for t in tasks if t.status == TaskStatus.NEXT]
    if not candidates:
        return None
    candidates.sort(key=lambda t: t.priority)
    return candidates[0]


# ════════════════════════════════════════════════════════════════════════════
# CRUD
# ════════════════════════════════════════════════════════════════════════════


def get_task_by_id(
    tasks: List[AutopilotTask], task_id: str
) -> Optional[AutopilotTask]:
    """Find a task by ID, or None."""
    for t in tasks:
        if t.id == task_id:
            return t
    return None


def add_task(queue_path: str, task: AutopilotTask) -> AutopilotTask:
    """Append a task to the queue and save.  Returns the task."""
    tasks = load_queue(queue_path)
    # Prevent duplicate IDs
    if get_task_by_id(tasks, task.id):
        raise ValueError(f"Task '{task.id}' already exists in queue")
    tasks.append(task)
    save_queue(queue_path, tasks)
    return task


def update_task_status(
    queue_path: str,
    task_id: str,
    new_status: str,
    **extra_fields: Any,
) -> Optional[AutopilotTask]:
    """Update a task's status (and optional extra fields) and save.

    Supported extra fields: branch, result, started_at, completed_at,
    retry_count, assigned_agent.
    """
    tasks = load_queue(queue_path)
    task = get_task_by_id(tasks, task_id)
    if not task:
        return None

    task.status = new_status

    for key, val in extra_fields.items():
        if hasattr(task, key):
            setattr(task, key, val)

    save_queue(queue_path, tasks)
    return task


def recover_stale_tasks(queue_path: str) -> List[str]:
    """GAP-7: Reset stale IN_PROGRESS tasks on startup.

    Returns list of task IDs that were recovered.
    """
    tasks = load_queue(queue_path)
    recovered = []
    for task in tasks:
        if task.status == TaskStatus.IN_PROGRESS:
            task.status = TaskStatus.NEXT
            task.branch = None
            task.started_at = None
            recovered.append(task.id)
    if recovered:
        save_queue(queue_path, tasks)
    return recovered
