# server/engine_rebuild/worktree_manager.py
"""
worktree_manager.py -- git worktree lifecycle for the Rebuild engine.

Each session can hold at most one active worktree. The module provides
create/merge/discard primitives over `git worktree`, with per-session
registry tracking and bounded subprocess timeouts. Failures surface as
WorktreeError carrying the captured stderr; callers never see a raw
subprocess.CalledProcessError.
"""

from __future__ import annotations

import dataclasses
import logging
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = [
    "WorktreeHandle",
    "WorktreeError",
    "create_worktree",
    "merge_worktree",
    "discard_worktree",
    "worktree_has_uncommitted_changes",
    "get_handle",
    "list_active",
    "is_inside_nested_worktree",
]


_SUBPROCESS_TIMEOUT_SEC = 60.0


class WorktreeError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class WorktreeHandle:
    session_id: str
    branch: str
    path: str
    repo_root: str
    created_at: datetime


_lock = threading.Lock()
_registry: dict[str, WorktreeHandle] = {}


def _run_git(args: list[str], cwd: str) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=_SUBPROCESS_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(
            f"git {' '.join(args)} timed out after {_SUBPROCESS_TIMEOUT_SEC:.0f}s"
        ) from exc
    if proc.returncode != 0:
        raise WorktreeError(
            f"git {' '.join(args)} failed (rc={proc.returncode}): {proc.stderr.strip()}"
        )
    return proc


def create_worktree(
    session_id: str,
    repo_root: str,
    base_branch: str = "master",
) -> WorktreeHandle:
    """Provision an isolated git worktree bound to *session_id*.

    The duplicate-session check, filesystem operations, and registry insert are
    performed inside a single lock acquisition so that no concurrent caller can
    pass the "slot already taken?" gate for the same session_id and race on the
    git worktree add.  The lock is intentionally held across the git subprocess;
    worktree creation is a session-start operation (low frequency), so the
    serialization cost is negligible in practice.  See SB-3.33 / audit seal
    9608058 in Design Decisions.
    """
    if not session_id:
        raise WorktreeError("session_id must be non-empty")

    root = Path(repo_root).resolve()
    if not (root / ".git").exists():
        raise WorktreeError(f"{root} is not a git repository")

    stamp = int(time.time() * 1000)
    wt_dir = root / ".hyperrelay-worktrees" / f"{session_id}-{stamp}"
    branch = f"hyperrelay/worktree/{session_id}-{stamp}"

    with _lock:
        if session_id in _registry:
            raise WorktreeError(
                f"session {session_id!r} already holds an active worktree"
            )

        wt_dir.parent.mkdir(parents=True, exist_ok=True)

        _run_git(["worktree", "add", "-b", branch, str(wt_dir), base_branch], cwd=str(root))

        handle = WorktreeHandle(
            session_id=session_id,
            branch=branch,
            path=str(wt_dir),
            repo_root=str(root),
            created_at=datetime.now(timezone.utc),
        )

        _registry[session_id] = handle

    return handle


def merge_worktree(session_id: str, target_branch: str = "master") -> str:
    """Merge the session's worktree branch into *target_branch*. Returns commit SHA.

    If the merge fails the host repository is restored to its pre-merge state:
    * ``git merge --abort`` clears any partial merge in progress.
    * The host HEAD is reset to the branch (or SHA) it held before checkout.
    * The worktree is preserved so the user can inspect their work.
    * The original WorktreeError is re-raised so the caller sees the failure.

    Host-state capture uses the symbolic branch name when the repo is on a
    named branch (``git symbolic-ref --short HEAD``), falling back to the raw
    SHA for detached-HEAD repos.  Restoring to a branch name keeps the repo
    on the branch rather than landing in a detached state.
    """
    handle = get_handle(session_id)
    if handle is None:
        raise WorktreeError(f"no active worktree for session {session_id!r}")

    # Capture the host's current position before we move it.  Prefer symbolic
    # branch name so checkout restores the branch pointer, not just a SHA.
    try:
        ref_proc = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=handle.repo_root,
            capture_output=True,
            text=True,
            timeout=_SUBPROCESS_TIMEOUT_SEC,
        )
        if ref_proc.returncode == 0:
            pre_merge_ref = ref_proc.stdout.strip()
        else:
            # Detached HEAD -- fall back to raw SHA
            sha_proc = _run_git(["rev-parse", "HEAD"], cwd=handle.repo_root)
            pre_merge_ref = sha_proc.stdout.strip()
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError("timed out capturing host HEAD before merge") from exc

    _run_git(["checkout", target_branch], cwd=handle.repo_root)
    try:
        _run_git(["merge", "--no-ff", handle.branch], cwd=handle.repo_root)
        sha_proc = _run_git(["rev-parse", "HEAD"], cwd=handle.repo_root)
        sha = sha_proc.stdout.strip()
        # Cleanup only on success -- on failure the worktree is preserved for
        # the user to inspect.
        _cleanup_worktree(handle, delete_branch=True)
        return sha
    except WorktreeError as merge_exc:
        # Abort any partial merge state before restoring host position.
        try:
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=handle.repo_root,
                capture_output=True,
                text=True,
                timeout=_SUBPROCESS_TIMEOUT_SEC,
            )
        except Exception as _abort_exc:
            _log.debug(
                "merge_worktree: git merge --abort raised an error in "
                "cleanup path -- continuing to restore original ref: %s",
                _abort_exc,
            )
            # Best-effort; absorb errors -- the restore below matters more.

        try:
            _run_git(["checkout", pre_merge_ref], cwd=handle.repo_root)
        except WorktreeError:
            pass  # Restore is best-effort; original error takes priority.

        raise


def worktree_has_uncommitted_changes(handle: WorktreeHandle) -> bool:
    """Return True if the worktree at *handle.path* has any uncommitted changes.

    Runs ``git status --porcelain`` inside the worktree directory (not the repo
    root) so only that worktree's index and working tree are examined.  Any
    non-empty output -- staged, unstaged, or untracked files -- counts as
    uncommitted.  A git failure is treated conservatively as dirty (returns True)
    so callers block the discard rather than silently destroying work.
    """
    try:
        proc = _run_git(["status", "--porcelain"], cwd=handle.path)
        return bool(proc.stdout.strip())
    except WorktreeError:
        # If git itself fails we cannot confirm the worktree is clean; block
        # the discard to avoid discarding potentially valuable work.
        return True


def discard_worktree(session_id: str) -> None:
    """Remove the session's worktree and branch without merging."""
    handle = get_handle(session_id)
    if handle is None:
        raise WorktreeError(f"no active worktree for session {session_id!r}")
    _cleanup_worktree(handle, delete_branch=True)


def _cleanup_worktree(handle: WorktreeHandle, *, delete_branch: bool) -> None:
    _run_git(["worktree", "remove", "--force", handle.path], cwd=handle.repo_root)
    if delete_branch:
        try:
            _run_git(["branch", "-D", handle.branch], cwd=handle.repo_root)
        except WorktreeError:
            # Branch may already be gone if merge fast-forwarded it.
            pass
    wt_path = Path(handle.path)
    if wt_path.exists():
        shutil.rmtree(wt_path, ignore_errors=True)
    with _lock:
        _registry.pop(handle.session_id, None)


def get_handle(session_id: str) -> Optional[WorktreeHandle]:
    with _lock:
        return _registry.get(session_id)


def list_active() -> list[WorktreeHandle]:
    with _lock:
        return list(_registry.values())


def is_inside_nested_worktree(path: str | Path, project_root: str | Path) -> bool:
    """Return True if *path* sits at or inside a nested git worktree boundary.

    A nested worktree is any ``.git`` directory or ``.git`` file that appears
    STRICTLY BELOW *project_root* in the filesystem tree.  Both linked worktrees
    (which use a ``.git`` file pointing to a worktrees sub-folder) and plain
    nested repositories (which use a ``.git`` directory) are recognised.

    The project's OWN ``.git`` -- located at or above *project_root* -- is NOT
    treated as a nested boundary.  That marker belongs to the project itself and
    must not cause any files under the project root to be excluded.

    Parameters
    ----------
    path:
        Candidate file or directory path to test.
    project_root:
        Resolved root of the project workspace.

    Returns
    -------
    bool
        ``True`` when *path* is located at or under a ``.git`` marker that is
        itself nested inside *project_root*; ``False`` otherwise (including when
        path resolution fails).
    """
    try:
        resolved_path = Path(path).resolve()
        resolved_root = Path(project_root).resolve()
    except OSError:
        return False

    # Walk upward from the candidate path collecting intermediate directories
    # (not including project_root itself and above -- those .git markers are
    # the project's own and must not trigger the nested check).
    current = resolved_path if resolved_path.is_dir() else resolved_path.parent
    while True:
        # Stop at or above the project root -- any .git at that level belongs
        # to the project's own repo, not a nested worktree.
        try:
            current.relative_to(resolved_root)
        except ValueError:
            # current is above project_root -- we've walked past the boundary
            break

        if current == resolved_root:
            # At the project root itself; .git here is the project's own repo.
            break

        git_marker = current / ".git"
        if git_marker.exists():
            # Found a .git directory or .git file strictly inside project_root.
            return True

        parent = current.parent
        if parent == current:
            break
        current = parent

    return False


def _reset_for_tests() -> None:
    """Clear the registry. Does NOT clean git state -- tests must use tmp_path."""
    with _lock:
        _registry.clear()
