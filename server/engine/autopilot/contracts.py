"""
T9.0 Autopilot — Typed Contracts
==================================
Dataclasses and enums for the autopilot task queue, configuration,
and task results.

All autopilot data is JSON-serializable for storage in
``relay/autopilot/queue.json`` and ``relay/autopilot/config.json``.

Created: T9.0 Phase A.2 — 2026-03-21
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


# ════════════════════════════════════════════════════════════════════════════
# Enums
# ════════════════════════════════════════════════════════════════════════════


class TaskStatus(str, Enum):
    NEXT = "next"
    IN_PROGRESS = "in_progress"
    REVIEW = "review"
    MERGED = "merged"
    REJECTED = "rejected"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class TaskScope(str, Enum):
    BACKEND = "backend"
    FRONTEND = "frontend"
    FULL = "full"
    DOCS = "docs"


# ════════════════════════════════════════════════════════════════════════════
# Task Result
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class TaskResult:
    status: str  # "passed" | "failed" | "error"
    test_output: str = ""
    files_changed: List[str] = field(default_factory=list)
    commit_sha: Optional[str] = None
    error_message: Optional[str] = None
    duration_seconds: int = 0
    token_usage: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> TaskResult:
        if not d:
            return cls(status="unknown")
        return cls(
            status=d.get("status", "unknown"),
            test_output=d.get("test_output", ""),
            files_changed=d.get("files_changed", []),
            commit_sha=d.get("commit_sha"),
            error_message=d.get("error_message"),
            duration_seconds=d.get("duration_seconds", 0),
            token_usage=d.get("token_usage", 0),
        )


# ════════════════════════════════════════════════════════════════════════════
# Autopilot Task
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class AutopilotTask:
    id: str
    title: str
    plan_ref: str = ""
    scope: str = "backend"
    files: List[str] = field(default_factory=list)
    test_files: List[str] = field(default_factory=list)
    done_when: str = ""
    priority: int = 10
    status: str = "next"
    depends_on: List[str] = field(default_factory=list)
    estimated_minutes: int = 60
    max_retries: int = 2
    retry_count: int = 0
    assigned_agent: Optional[str] = None
    branch: Optional[str] = None
    result: Optional[TaskResult] = None
    created_at: str = ""
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if self.result:
            d["result"] = self.result.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> AutopilotTask:
        result_data = d.pop("result", None) if isinstance(d.get("result"), dict) else None
        task = cls(
            id=d.get("id", ""),
            title=d.get("title", ""),
            plan_ref=d.get("plan_ref", ""),
            scope=d.get("scope", "backend"),
            files=d.get("files", []),
            test_files=d.get("test_files", []),
            done_when=d.get("done_when", ""),
            priority=d.get("priority", 10),
            status=d.get("status", "next"),
            depends_on=d.get("depends_on", []),
            estimated_minutes=d.get("estimated_minutes", 60),
            max_retries=d.get("max_retries", 2),
            retry_count=d.get("retry_count", 0),
            assigned_agent=d.get("assigned_agent"),
            branch=d.get("branch"),
            created_at=d.get("created_at", ""),
            started_at=d.get("started_at"),
            completed_at=d.get("completed_at"),
        )
        if result_data:
            task.result = TaskResult.from_dict(result_data)
        return task


# ════════════════════════════════════════════════════════════════════════════
# Autopilot Config
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class AutopilotConfig:
    enabled: bool = False
    queue_path: str = "relay/autopilot/queue.json"
    log_dir: str = "relay/autopilot/logs"
    chat_dir: str = "relay/autopilot/chats"
    max_tokens_per_task: int = 500_000
    max_api_calls_per_hour: int = 100
    max_tasks_per_session: int = 5
    max_concurrent_tasks: int = 1
    default_agent_slug: Optional[str] = None
    allowed_scopes: List[str] = field(default_factory=lambda: ["backend", "docs"])
    git_auto_branch: bool = True
    git_auto_revert_on_failure: bool = True
    watchdog_ping_interval_seconds: int = 10
    watchdog_max_failures: int = 3
    require_human_merge: bool = True  # Invariant D — CANNOT be disabled

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> AutopilotConfig:
        cfg = cls(
            enabled=d.get("enabled", False),
            queue_path=d.get("queue_path", "relay/autopilot/queue.json"),
            log_dir=d.get("log_dir", "relay/autopilot/logs"),
            chat_dir=d.get("chat_dir", "relay/autopilot/chats"),
            max_tokens_per_task=d.get("max_tokens_per_task", 500_000),
            max_api_calls_per_hour=d.get("max_api_calls_per_hour", 100),
            max_tasks_per_session=d.get("max_tasks_per_session", 5),
            max_concurrent_tasks=d.get("max_concurrent_tasks", 1),
            default_agent_slug=d.get("default_agent_slug"),
            allowed_scopes=d.get("allowed_scopes", ["backend", "docs"]),
            git_auto_branch=d.get("git_auto_branch", True),
            git_auto_revert_on_failure=d.get("git_auto_revert_on_failure", True),
            watchdog_ping_interval_seconds=d.get("watchdog_ping_interval_seconds", 10),
            watchdog_max_failures=d.get("watchdog_max_failures", 3),
        )
        # Invariant D: require_human_merge is ALWAYS True — ignore config override
        cfg.require_human_merge = True
        return cfg
