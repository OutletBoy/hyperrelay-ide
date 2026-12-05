"""
Rebuild Prompt Engine -- Auto-Bootstrap Hook (Sprint 1L-delta)
==============================================================
Fires scaffold + migration for both tiers on the first request that
establishes a project context. Idempotent: once receipts are written,
subsequent calls short-circuit via ``is_migrated`` with no disk I/O
beyond the receipt read.

Disk failures never raise -- a chat request must not 500 because the
filesystem is full. Failures are reported through the returned
:class:`BootstrapReport` and logged at WARNING.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from server.engine_rebuild.customization_loader import (
    scaffold_project_tier,
    scaffold_user_tier,
)
from server.engine_rebuild.customization_migration import (
    is_migrated,
    migrate_project_tier,
    migrate_user_tier,
)

logger = logging.getLogger(__name__)

BootstrapAction = Literal["migrated", "already", "failed", "skipped"]


@dataclass(frozen=True)
class BootstrapReport:
    project_action: BootstrapAction
    user_action: BootstrapAction
    project_surfaces_migrated: tuple[str, ...] = ()
    user_surfaces_migrated: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


_locks_mutex = threading.Lock()
_locks: dict[tuple[str, str], threading.Lock] = {}


def _lock_for(project_root: Path, user_home: Path) -> threading.Lock:
    key = (str(project_root), str(user_home))
    with _locks_mutex:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def _run_project(project_root: Path) -> tuple[BootstrapAction, tuple[str, ...], list[str]]:
    warnings: list[str] = []
    if is_migrated("project", project_root):
        return "already", (), warnings
    try:
        scaffold_project_tier(project_root)
        receipt = migrate_project_tier(project_root)
    except OSError as exc:
        msg = f"project-tier bootstrap failed at {project_root}: {exc}"
        logger.warning(msg)
        warnings.append(msg)
        return "failed", (), warnings
    return "migrated", tuple(receipt.surfaces_migrated), warnings


def _run_user(user_home: Path) -> tuple[BootstrapAction, tuple[str, ...], list[str]]:
    warnings: list[str] = []
    if is_migrated("user", None, user_home_override=user_home):
        return "already", (), warnings
    try:
        scaffold_user_tier(user_home_override=user_home)
        receipt = migrate_user_tier(user_home_override=user_home)
    except OSError as exc:
        msg = f"user-tier bootstrap failed at {user_home}: {exc}"
        logger.warning(msg)
        warnings.append(msg)
        return "failed", (), warnings
    return "migrated", tuple(receipt.surfaces_migrated), warnings


def ensure_customization_bootstrap(
    project_root: Path | str,
    *,
    user_home_override: Path | None = None,
) -> BootstrapReport:
    """Materialise ``.pinpals/`` for both tiers if not already present.

    Thread-safe and idempotent. A second concurrent caller on the same
    (project_root, user_home) pair blocks on the lock, then observes the
    receipt written by the first caller and short-circuits.
    """
    ws = Path(project_root).resolve()
    home = Path(user_home_override).resolve() if user_home_override else Path.home()

    lock = _lock_for(ws, home)
    with lock:
        project_action, project_surfaces, proj_warn = _run_project(ws)
        user_action, user_surfaces, user_warn = _run_user(home)

    report = BootstrapReport(
        project_action=project_action,
        user_action=user_action,
        project_surfaces_migrated=project_surfaces,
        user_surfaces_migrated=user_surfaces,
        warnings=tuple(proj_warn + user_warn),
    )
    return report


__all__ = [
    "BootstrapReport",
    "ensure_customization_bootstrap",
]
