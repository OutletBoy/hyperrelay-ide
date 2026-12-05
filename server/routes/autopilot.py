"""
T9.0 Route Handlers — Autopilot Engine
========================================
Handles:
    GET  /api/autopilot/status      — Queue snapshot + orchestrator state
    GET  /api/autopilot/queue       — Full task list
    GET  /api/autopilot/task/{id}   — Single task detail
    GET  /api/autopilot/diff/{id}   — Git diff for a task branch (B.1)
    GET  /api/autopilot/log/{id}    — Commit log for a task branch (B.1)
    POST /api/autopilot/queue       — Add a task (GAP-5)
    POST /api/autopilot/start       — Pick + execute next task
    POST /api/autopilot/complete    — Report task completion (test pass/fail)
    POST /api/autopilot/merge       — Human-approved merge (Invariant D)
    POST /api/autopilot/reject      — Human-rejected task

5 GET + 5 POST = 10 endpoints

Created: T9.0 Phase A.6 — 2026-03-21
Updated: T9.0 Phase B.1 — 2026-03-21 (diff, log, SSE events)
"""

from __future__ import annotations

import json
import os
from typing import Optional

from server.routes.handler_utils import (
    read_json_body,
    send_json_error,
    send_json_ok,
    send_json_response,
)
from server.routes.shared_state import state

from server.engine.autopilot.contracts import (
    AutopilotConfig,
    AutopilotTask,
    TaskStatus,
)
from server.engine.autopilot.queue import (
    add_task,
    load_queue,
    update_task_status,
)
from server.engine.autopilot.git_safety import merge_task_branch, get_branch_diff, get_branch_log
from server.engine.autopilot.orchestrator import AutopilotOrchestrator
from server.engine.autopilot.plan_parser import parse_plan, parse_plan_file
from server.engine.autopilot.events import (
    emit_task_update,
    emit_review_ready,
    emit_merged,
    emit_rejected,
    emit_error,
)


# ════════════════════════════════════════════════════════════════════════════
# Singleton orchestrator (lazily initialized)
# ════════════════════════════════════════════════════════════════════════════

_orchestrator: Optional[AutopilotOrchestrator] = None


def _get_orchestrator() -> AutopilotOrchestrator:
    """Return (or create) the singleton orchestrator."""
    global _orchestrator
    if _orchestrator is None:
        project_root = _get_project_root()
        config = _load_config(project_root)
        _orchestrator = AutopilotOrchestrator(project_root, config)
    return _orchestrator


def _get_project_root() -> str:
    """Resolve the project root from shared state."""
    if hasattr(state, "active_project_root") and state.active_project_root:
        return state.active_project_root
    # Fallback: directory containing server.py
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_config(project_root: str) -> AutopilotConfig:
    """Load autopilot config from disk, or return defaults."""
    config_path = os.path.join(project_root, "relay", "autopilot", "config.json")
    try:
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                return AutopilotConfig.from_dict(json.load(f))
    except (json.JSONDecodeError, OSError):
        pass
    return AutopilotConfig()


def _get_queue_path() -> str:
    orch = _get_orchestrator()
    return orch.queue_path


# ════════════════════════════════════════════════════════════════════════════
# GET handlers
# ════════════════════════════════════════════════════════════════════════════


def handle_get(handler, path, query):
    """Handle GET requests for autopilot endpoints."""
    if path == "/api/autopilot/status":
        return _get_status(handler)
    if path == "/api/autopilot/queue":
        return _get_queue(handler)
    if path.startswith("/api/autopilot/parse"):
        return _get_parse(handler, query)
    if path.startswith("/api/autopilot/diff/"):
        task_id = path.split("/api/autopilot/diff/", 1)[1]
        return _get_diff(handler, task_id)
    if path.startswith("/api/autopilot/log/"):
        task_id = path.split("/api/autopilot/log/", 1)[1]
        return _get_log(handler, task_id)
    if path.startswith("/api/autopilot/task/"):
        task_id = path.split("/api/autopilot/task/", 1)[1]
        return _get_task(handler, task_id)
    return False


# ════════════════════════════════════════════════════════════════════════════
# POST handlers
# ════════════════════════════════════════════════════════════════════════════


def handle_post(handler, path):
    """Handle POST requests for autopilot endpoints."""
    if path == "/api/autopilot/queue":
        return _post_add_task(handler)
    if path == "/api/autopilot/import":
        return _post_import(handler)
    if path == "/api/autopilot/start":
        return _post_start(handler)
    if path == "/api/autopilot/complete":
        return _post_complete(handler)
    if path == "/api/autopilot/merge":
        return _post_merge(handler)
    if path == "/api/autopilot/reject":
        return _post_reject(handler)
    return False


# ════════════════════════════════════════════════════════════════════════════
# GET Implementations
# ════════════════════════════════════════════════════════════════════════════


def _get_status(handler):
    """GET /api/autopilot/status — Orchestrator state snapshot."""
    orch = _get_orchestrator()
    send_json_response(handler, orch.get_status())
    return True


def _get_queue(handler):
    """GET /api/autopilot/queue — Full task list."""
    tasks = load_queue(_get_queue_path())
    send_json_response(handler, [t.to_dict() for t in tasks])
    return True


def _get_task(handler, task_id: str):
    """GET /api/autopilot/task/{id} — Single task detail."""
    tasks = load_queue(_get_queue_path())
    for t in tasks:
        if t.id == task_id:
            send_json_response(handler, t.to_dict())
            return True
    send_json_error(handler, f"Task '{task_id}' not found", status=404)
    return True


def _get_parse(handler, query):
    """GET /api/autopilot/parse?path=... — Preview parsed plan without importing (C.1).

    Returns the parsed tasks so the user can review before importing.
    """
    import urllib.parse

    file_path = (query or {}).get("path", [None])[0]
    if not file_path:
        parsed_query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
        file_path = parsed_query.get("path", [None])[0]

    if not file_path:
        send_json_error(handler, "'path' query parameter is required", status=400)
        return True

    result = parse_plan_file(file_path)
    send_json_response(handler, result.to_dict())
    return True


def _get_diff(handler, task_id: str):
    """GET /api/autopilot/diff/{id} — Git diff for a task branch (B.1)."""
    tasks = load_queue(_get_queue_path())
    task = None
    for t in tasks:
        if t.id == task_id:
            task = t
            break

    if not task:
        send_json_error(handler, f"Task '{task_id}' not found", status=404)
        return True

    if not task.branch:
        send_json_error(handler, f"Task '{task_id}' has no branch", status=400)
        return True

    project_root = _get_project_root()
    diff_result = get_branch_diff(project_root, task.branch)

    if not diff_result:
        send_json_error(handler, f"Diff failed: {diff_result.message}", status=500)
        return True

    send_json_response(handler, {
        "ok": True,
        "task_id": task_id,
        "branch": task.branch,
        "diff": diff_result.message,
        "stat": diff_result.sha or "",
    })
    return True


def _get_log(handler, task_id: str):
    """GET /api/autopilot/log/{id} — Commit log for a task branch (B.1)."""
    tasks = load_queue(_get_queue_path())
    task = None
    for t in tasks:
        if t.id == task_id:
            task = t
            break

    if not task:
        send_json_error(handler, f"Task '{task_id}' not found", status=404)
        return True

    if not task.branch:
        send_json_error(handler, f"Task '{task_id}' has no branch", status=400)
        return True

    project_root = _get_project_root()
    log_result = get_branch_log(project_root, task.branch)

    send_json_response(handler, {
        "ok": True,
        "task_id": task_id,
        "branch": task.branch,
        "commits": log_result.message.splitlines() if log_result.success else [],
    })
    return True


# ════════════════════════════════════════════════════════════════════════════
# POST Implementations
# ════════════════════════════════════════════════════════════════════════════


def _post_import(handler):
    """POST /api/autopilot/import — Import tasks from a parsed plan (C.2).

    Body: { path: str } — path to the markdown plan file.
    OR:   { markdown: str, plan_ref?: str } — raw markdown content.

    Parses the plan, adds all extracted tasks to the queue, returns the result.
    Skips tasks whose IDs already exist in the queue (no duplicates).
    """
    body = read_json_body(handler)
    if body is None:
        return True

    file_path = body.get("path", "").strip()
    markdown = body.get("markdown", "").strip()
    plan_ref = body.get("plan_ref", "").strip()

    if not file_path and not markdown:
        send_json_error(handler, "Either 'path' or 'markdown' is required", status=400)
        return True

    if file_path:
        # Resolve relative paths against project root (file picker sends relative paths)
        if not os.path.isabs(file_path):
            file_path = os.path.join(_get_project_root(), file_path)
        result = parse_plan_file(file_path)
    else:
        result = parse_plan(markdown, plan_ref=plan_ref)

    if not result.ok:
        send_json_response(handler, {
            "ok": False,
            "reason": "no_tasks",
            "warnings": result.warnings,
        })
        return True

    # Load existing queue to check for duplicates
    queue_path = _get_queue_path()
    existing = load_queue(queue_path)
    existing_ids = {t.id for t in existing}

    imported = []
    skipped = []
    for task in result.tasks:
        if task.id in existing_ids:
            skipped.append(task.id)
            continue
        try:
            add_task(queue_path, task)
            imported.append(task.id)
            existing_ids.add(task.id)
        except ValueError:
            skipped.append(task.id)

    send_json_response(handler, {
        "ok": True,
        "plan_title": result.plan_title,
        "imported_count": len(imported),
        "imported_ids": imported,
        "skipped_count": len(skipped),
        "skipped_ids": skipped,
        "warnings": result.warnings,
    }, status=201)
    return True


def _post_add_task(handler):
    """POST /api/autopilot/queue — Add a task to the queue (GAP-5).

    Body: { id, title, plan_ref?, scope?, files?, test_files?, done_when?,
            priority?, depends_on?, estimated_minutes? }
    """
    body = read_json_body(handler)
    if body is None:
        return True

    task_id = body.get("id", "").strip()
    title = body.get("title", "").strip()
    if not task_id or not title:
        send_json_error(handler, "Both 'id' and 'title' are required", status=400)
        return True

    task = AutopilotTask(
        id=task_id,
        title=title,
        plan_ref=body.get("plan_ref", ""),
        scope=body.get("scope", "backend"),
        files=body.get("files", []),
        test_files=body.get("test_files", []),
        done_when=body.get("done_when", ""),
        priority=body.get("priority", 10),
        depends_on=body.get("depends_on", []),
        estimated_minutes=body.get("estimated_minutes", 60),
    )

    try:
        add_task(_get_queue_path(), task)
    except ValueError as e:
        send_json_error(handler, str(e), status=409)
        return True

    send_json_response(handler, {"ok": True, "task": task.to_dict()}, status=201)
    return True


def _post_start(handler):
    """POST /api/autopilot/start — Pick and prepare the next task.

    Returns the prepared task with system_prompt and first_message.
    The caller (frontend/integration) is responsible for feeding these
    into the LLM chat session.
    """
    orch = _get_orchestrator()

    if orch.is_running:
        send_json_error(handler, "Autopilot is already running a task", status=409)
        return True

    task = orch.run_next_task()
    if task is None:
        send_json_response(handler, {"ok": False, "reason": "no_tasks"})
        return True

    response = {
        "ok": True,
        "task": task.to_dict(),
        "branch": task.branch,
        "system_prompt": getattr(task, "_system_prompt", ""),
        "first_message": getattr(task, "_first_message", ""),
    }
    send_json_response(handler, response)
    return True


def _post_complete(handler):
    """POST /api/autopilot/complete — Report task completion.

    Body: { task_id, test_passed: bool, test_output?, files_changed?, token_usage? }
    """
    body = read_json_body(handler)
    if body is None:
        return True

    task_id = body.get("task_id", "").strip()
    if not task_id:
        send_json_error(handler, "'task_id' is required", status=400)
        return True

    test_passed = body.get("test_passed", False)
    test_output = body.get("test_output", "")
    files_changed = body.get("files_changed")
    token_usage = body.get("token_usage", 0)

    orch = _get_orchestrator()
    result = orch.complete_task(
        task_id=task_id,
        test_passed=test_passed,
        test_output=test_output,
        files_changed=files_changed,
        token_usage=token_usage,
    )

    if result is None:
        send_json_error(handler, f"Task '{task_id}' not found", status=404)
        return True

    # B.1: SSE notification — task status changed
    emit_task_update(
        task_id=task_id,
        status=result.status,
        title=result.title,
        branch=result.branch or "",
    )
    if result.status == TaskStatus.REVIEW:
        emit_review_ready(
            task_id=task_id,
            title=result.title,
            branch=result.branch or "",
            files_changed=len(files_changed) if files_changed else 0,
        )

    send_json_response(handler, {"ok": True, "task": result.to_dict()})
    return True


def _post_merge(handler):
    """POST /api/autopilot/merge — Human-approved merge (Invariant D).

    Body: { task_id }
    Only tasks in REVIEW status can be merged.
    """
    body = read_json_body(handler)
    if body is None:
        return True

    task_id = body.get("task_id", "").strip()
    if not task_id:
        send_json_error(handler, "'task_id' is required", status=400)
        return True

    tasks = load_queue(_get_queue_path())
    task = None
    for t in tasks:
        if t.id == task_id:
            task = t
            break

    if not task:
        send_json_error(handler, f"Task '{task_id}' not found", status=404)
        return True

    if task.status != TaskStatus.REVIEW:
        send_json_error(
            handler,
            f"Task '{task_id}' is in '{task.status}' status — only REVIEW tasks can be merged",
            status=400,
        )
        return True

    if not task.branch:
        send_json_error(handler, f"Task '{task_id}' has no branch to merge", status=400)
        return True

    project_root = _get_project_root()
    merge_result = merge_task_branch(project_root, task.branch)

    if not merge_result:
        send_json_error(handler, f"Merge failed: {merge_result.message}", status=500)
        return True

    update_task_status(_get_queue_path(), task_id, TaskStatus.MERGED)

    # B.1: SSE notification — task merged
    emit_merged(task_id=task_id, title=task.title, sha=merge_result.sha or "")

    send_json_response(handler, {
        "ok": True,
        "task_id": task_id,
        "merge_sha": merge_result.sha,
        "message": merge_result.message,
    })
    return True


def _post_reject(handler):
    """POST /api/autopilot/reject — Human rejects a task in REVIEW.

    Body: { task_id, reason? }
    Reverts the branch and marks task as REJECTED.
    """
    body = read_json_body(handler)
    if body is None:
        return True

    task_id = body.get("task_id", "").strip()
    if not task_id:
        send_json_error(handler, "'task_id' is required", status=400)
        return True

    reason = body.get("reason", "Rejected by human reviewer")

    tasks = load_queue(_get_queue_path())
    task = None
    for t in tasks:
        if t.id == task_id:
            task = t
            break

    if not task:
        send_json_error(handler, f"Task '{task_id}' not found", status=404)
        return True

    if task.status != TaskStatus.REVIEW:
        send_json_error(
            handler,
            f"Task '{task_id}' is in '{task.status}' status — only REVIEW tasks can be rejected",
            status=400,
        )
        return True

    # Clean up branch
    from server.engine.autopilot.git_safety import switch_to_main, delete_branch
    project_root = _get_project_root()
    switch_to_main(project_root)
    if task.branch:
        delete_branch(project_root, task.branch)

    update_task_status(_get_queue_path(), task_id, TaskStatus.REJECTED)

    # B.1: SSE notification — task rejected
    emit_rejected(task_id=task_id, title=task.title, reason=reason)

    send_json_response(handler, {
        "ok": True,
        "task_id": task_id,
        "reason": reason,
    })
    return True
