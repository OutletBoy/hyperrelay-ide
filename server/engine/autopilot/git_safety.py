"""
T9.0 Autopilot — Git Safety Layer
====================================
Branch management, atomic commits, auto-revert, and scope enforcement
for autopilot task execution.

All git operations shell out to the ``git`` CLI — no library dependency.
Every function is designed to be safe: failures return structured errors
rather than raising exceptions, so the orchestrator can log and continue.

Public API:
    get_current_branch(root)                  → str | None
    create_task_branch(root, task_id)         → GitResult
    switch_to_branch(root, branch)            → GitResult
    commit_changes(root, task_id, title)      → GitResult
    revert_head(root)                         → GitResult
    delete_branch(root, branch)               → GitResult
    switch_to_main(root)                      → GitResult
    get_changed_files(root)                   → List[str]
    validate_scope(changed, allowed)          → ScopeResult

Created: T9.0 Phase A.3 — 2026-03-21
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


# ════════════════════════════════════════════════════════════════════════════
# Result Types
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class GitResult:
    success: bool
    message: str = ""
    sha: Optional[str] = None

    def __bool__(self) -> bool:
        return self.success


@dataclass
class ScopeResult:
    valid: bool
    violations: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.valid


# ════════════════════════════════════════════════════════════════════════════
# Internal helpers
# ════════════════════════════════════════════════════════════════════════════

_GIT_TIMEOUT = 30


def _run_git(args: List[str], cwd: str) -> GitResult:
    """Run a git command and return a structured result."""
    try:
        result = subprocess.run(
            ["git"] + args,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=_GIT_TIMEOUT,
        )
        if result.returncode == 0:
            return GitResult(success=True, message=result.stdout.strip())
        return GitResult(success=False, message=result.stderr.strip() or result.stdout.strip())
    except subprocess.TimeoutExpired:
        return GitResult(success=False, message=f"git {' '.join(args)} timed out after {_GIT_TIMEOUT}s")
    except FileNotFoundError:
        return GitResult(success=False, message="git not found on PATH")
    except Exception as e:
        return GitResult(success=False, message=str(e))


def _get_main_branch(cwd: str) -> str:
    """Detect the default branch name (main or master)."""
    result = _run_git(["branch", "--list", "main"], cwd)
    if result.success and "main" in result.message:
        return "main"
    result = _run_git(["branch", "--list", "master"], cwd)
    if result.success and "master" in result.message:
        return "master"
    return "main"  # Default assumption


# ════════════════════════════════════════════════════════════════════════════
# Branch Operations
# ════════════════════════════════════════════════════════════════════════════


def get_current_branch(project_root: str) -> Optional[str]:
    """Return the current branch name, or None on error."""
    result = _run_git(["branch", "--show-current"], project_root)
    if result.success and result.message:
        return result.message
    return None


def create_task_branch(project_root: str, task_id: str) -> GitResult:
    """Create and switch to ``autopilot/{task_id}``.

    If the branch already exists (stale from a previous attempt), it is
    deleted first and recreated fresh.
    """
    branch_name = f"autopilot/{task_id}"

    # Delete stale branch if it exists (edge case from plan §12)
    existing = _run_git(["branch", "--list", branch_name], project_root)
    if existing.success and branch_name in existing.message:
        _run_git(["branch", "-D", branch_name], project_root)

    # Ensure we're on main before branching
    main = _get_main_branch(project_root)
    switch = _run_git(["checkout", main], project_root)
    if not switch:
        return GitResult(success=False, message=f"Cannot switch to {main}: {switch.message}")

    # Create and switch
    result = _run_git(["checkout", "-b", branch_name], project_root)
    if result:
        return GitResult(success=True, message=branch_name)
    return result


def switch_to_branch(project_root: str, branch: str) -> GitResult:
    """Switch to an existing branch."""
    return _run_git(["checkout", branch], project_root)


def switch_to_main(project_root: str) -> GitResult:
    """Switch back to the main/master branch."""
    main = _get_main_branch(project_root)
    return _run_git(["checkout", main], project_root)


def delete_branch(project_root: str, branch: str) -> GitResult:
    """Force-delete a branch. Safe even if branch doesn't exist."""
    result = _run_git(["branch", "-D", branch], project_root)
    if not result and "not found" in result.message.lower():
        return GitResult(success=True, message="Branch already deleted")
    return result


# ════════════════════════════════════════════════════════════════════════════
# Commit / Revert
# ════════════════════════════════════════════════════════════════════════════


def commit_changes(
    project_root: str, task_id: str, title: str
) -> GitResult:
    """Stage all changes and commit with a structured message.

    Returns the commit SHA on success.
    """
    # Stage everything
    stage = _run_git(["add", "-A"], project_root)
    if not stage:
        return stage

    # Check if there's anything to commit
    status = _run_git(["status", "--porcelain"], project_root)
    if status.success and not status.message.strip():
        return GitResult(success=False, message="Nothing to commit")

    # Commit
    msg = f"autopilot({task_id}): {title}"
    commit = _run_git(["commit", "-m", msg], project_root)
    if not commit:
        return commit

    # Get the SHA
    sha_result = _run_git(["rev-parse", "HEAD"], project_root)
    sha = sha_result.message[:12] if sha_result.success else None

    return GitResult(success=True, message=msg, sha=sha)


def revert_head(project_root: str) -> GitResult:
    """Revert the last commit (``git revert HEAD --no-edit``)."""
    return _run_git(["revert", "HEAD", "--no-edit"], project_root)


# ════════════════════════════════════════════════════════════════════════════
# Changed Files + Scope Validation
# ════════════════════════════════════════════════════════════════════════════


def get_changed_files(project_root: str) -> List[str]:
    """Return list of files changed in the working tree + staged."""
    result = _run_git(["diff", "--name-only", "HEAD"], project_root)
    if not result.success:
        # Try unstaged only
        result = _run_git(["diff", "--name-only"], project_root)
    if result.success and result.message:
        return [f.strip() for f in result.message.splitlines() if f.strip()]
    return []


def validate_scope(
    changed_files: List[str],
    allowed_files: List[str],
    allowed_test_files: List[str] | None = None,
) -> ScopeResult:
    """Check that all changed files are within the task's declared scope.

    ``allowed_files`` + ``allowed_test_files`` form the complete set of
    files the agent is permitted to modify.  Any file outside this set
    is a scope violation → task must be FAILED immediately.
    """
    permitted = set(allowed_files)
    if allowed_test_files:
        permitted.update(allowed_test_files)

    violations = [f for f in changed_files if f not in permitted]
    return ScopeResult(valid=len(violations) == 0, violations=violations)


# ════════════════════════════════════════════════════════════════════════════
# Diff (Human Review Gate — B.1)
# ════════════════════════════════════════════════════════════════════════════


def get_branch_diff(project_root: str, branch: str) -> GitResult:
    """Return the unified diff between main and the given task branch.

    Used by ``GET /api/autopilot/diff/{task_id}`` so the UI can show a
    diff preview before the human decides to merge or reject.
    """
    main = _get_main_branch(project_root)
    result = _run_git(["diff", f"{main}...{branch}", "--stat"], project_root)
    stat = result.message if result.success else ""

    diff = _run_git(["diff", f"{main}...{branch}"], project_root)
    if not diff.success:
        return GitResult(success=False, message=f"Cannot compute diff: {diff.message}")

    return GitResult(success=True, message=diff.message, sha=stat)


def get_branch_log(project_root: str, branch: str) -> GitResult:
    """Return the commit log for the given branch relative to main."""
    main = _get_main_branch(project_root)
    result = _run_git(
        ["log", f"{main}..{branch}", "--oneline", "--no-decorate"],
        project_root,
    )
    if not result.success:
        return GitResult(success=False, message=f"Cannot get log: {result.message}")
    return GitResult(success=True, message=result.message)


# ════════════════════════════════════════════════════════════════════════════
# Merge (Human-triggered, called from API route)
# ════════════════════════════════════════════════════════════════════════════


def merge_task_branch(
    project_root: str, branch: str, delete_after: bool = True
) -> GitResult:
    """Merge an autopilot branch into main. Called by human review gate.

    Invariant D: This function is only called from the human-approved
    merge API endpoint. The orchestrator NEVER calls this directly.
    """
    main = _get_main_branch(project_root)

    # Switch to main
    switch = _run_git(["checkout", main], project_root)
    if not switch:
        return GitResult(success=False, message=f"Cannot switch to {main}: {switch.message}")

    # Merge
    merge = _run_git(["merge", branch, "--no-ff", "-m", f"Merge {branch}"], project_root)
    if not merge:
        # Abort the merge on conflict
        _run_git(["merge", "--abort"], project_root)
        return GitResult(success=False, message=f"Merge conflict: {merge.message}")

    # Get merge commit SHA
    sha_result = _run_git(["rev-parse", "HEAD"], project_root)
    sha = sha_result.message[:12] if sha_result.success else None

    # Cleanup branch
    if delete_after:
        delete_branch(project_root, branch)

    return GitResult(success=True, message=f"Merged {branch} into {main}", sha=sha)
