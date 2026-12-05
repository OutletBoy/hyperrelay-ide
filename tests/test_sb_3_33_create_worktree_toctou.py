# tests/test_sb_3_33_create_worktree_toctou.py
"""
SB-3.33 regression suite -- create_worktree TOCTOU race window (3H-F).

Defect: create_worktree previously released _lock between the "slot already
taken?" check and the registry insert, with filesystem + git ops in between.
Two concurrent callers with the same session_id could both pass the guard and
race on git worktree add, leaving orphan filesystem state on the losing thread.

Fix: Option A (single locked critical section) -- the check, all filesystem
mutations, and the registry insert now occur inside one `with _lock:` block.

Tests:
  1. test_sequential_duplicate_raises -- regression: second sequential call
     with same session_id must raise WorktreeError.
  2. test_distinct_sessions_succeed -- regression: two sequential calls with
     different session_ids must both succeed.
  3. test_concurrent_same_session_serializes -- concurrency assertion: two
     threads started simultaneously with the same session_id must produce
     exactly one success and one WorktreeError; no orphan filesystem state.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import server.engine_rebuild.worktree_manager as wm
from server.engine_rebuild.worktree_manager import (
    WorktreeError,
    WorktreeHandle,
    create_worktree,
    _reset_for_tests,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_fake_repo(tmp_path: Path) -> Path:
    """Create a minimal .git directory so the repo-root check passes."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    return repo


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    """Build a CompletedProcess for mocking _run_git return values."""
    return subprocess.CompletedProcess(
        args=["git"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_registry():
    """Wipe the module-level registry before and after every test."""
    _reset_for_tests()
    yield
    _reset_for_tests()


# ---------------------------------------------------------------------------
# Test 1: sequential duplicate raises
# ---------------------------------------------------------------------------

def test_sequential_duplicate_raises(tmp_path: Path):
    """Second create_worktree with the same session_id must raise WorktreeError."""
    repo = _make_fake_repo(tmp_path)

    handle_store: list[WorktreeHandle] = []

    with patch("server.engine_rebuild.worktree_manager._run_git") as mock_git, \
         patch("server.engine_rebuild.worktree_manager.shutil.rmtree"), \
         patch.object(Path, "mkdir"):

        mock_git.return_value = _completed()

        handle = create_worktree("sess-dup", str(repo))
        handle_store.append(handle)

        with pytest.raises(WorktreeError, match="already holds an active worktree"):
            create_worktree("sess-dup", str(repo))

    assert len(handle_store) == 1


# ---------------------------------------------------------------------------
# Test 2: distinct sessions both succeed
# ---------------------------------------------------------------------------

def test_distinct_sessions_succeed(tmp_path: Path):
    """Two sequential create_worktree calls with different session_ids must both succeed."""
    repo = _make_fake_repo(tmp_path)

    with patch("server.engine_rebuild.worktree_manager._run_git") as mock_git, \
         patch.object(Path, "mkdir"):

        mock_git.return_value = _completed()

        h1 = create_worktree("sess-alpha", str(repo))
        h2 = create_worktree("sess-beta", str(repo))

    assert h1.session_id == "sess-alpha"
    assert h2.session_id == "sess-beta"
    assert h1.branch != h2.branch


# ---------------------------------------------------------------------------
# Test 3: concurrent same session_id serializes correctly
# ---------------------------------------------------------------------------

def test_concurrent_same_session_serializes(tmp_path: Path):
    """
    Two threads fire create_worktree(same session_id) simultaneously.
    After both complete, exactly one must have succeeded and exactly one must
    have raised WorktreeError.  No orphan filesystem state should remain.

    Approach: mock _run_git to block on a threading.Event so both threads
    are guaranteed to be "in flight" concurrently before either returns.
    Thread 1 enters the lock first (races are non-deterministic, so we accept
    that either thread may win -- we only assert the outcome invariants).
    """
    repo = _make_fake_repo(tmp_path)

    # This event is set by the FIRST thread to acquire the lock, AFTER it has
    # started (and is inside) _run_git.  The second thread starts immediately
    # but will block on the lock until the first finishes the full critical
    # section.  We use a small sleep inside the mock so there is a real
    # window in which both threads are live.
    #
    # Under the pre-fix implementation (two separate lock acquisitions) both
    # threads would both pass the first guard and both call _run_git.
    # Under the fixed implementation (single lock) the second thread cannot
    # enter the body of create_worktree until the first has committed its
    # registry insert, so it always sees the slot occupied and raises.

    call_count = 0
    call_count_lock = threading.Lock()

    def slow_run_git(args, cwd):
        nonlocal call_count
        # Record that we were called, then pause briefly to maximise overlap.
        with call_count_lock:
            call_count += 1
        time.sleep(0.05)
        return _completed()

    results: list = []   # (True, handle) or (False, exception)
    results_lock = threading.Lock()

    def worker():
        try:
            h = create_worktree("sess-concurrent", str(repo))
            with results_lock:
                results.append((True, h))
        except WorktreeError as exc:
            with results_lock:
                results.append((False, exc))

    with patch("server.engine_rebuild.worktree_manager._run_git", side_effect=slow_run_git), \
         patch.object(Path, "mkdir"):

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

    # Both threads must have completed within the timeout.
    assert t1.is_alive() is False, "Thread 1 did not finish -- possible deadlock"
    assert t2.is_alive() is False, "Thread 2 did not finish -- possible deadlock"

    # Exactly two outcomes.
    assert len(results) == 2, f"Expected 2 results, got {len(results)}"

    successes = [r for r in results if r[0] is True]
    failures  = [r for r in results if r[0] is False]

    # Invariant: exactly one success, exactly one failure.
    assert len(successes) == 1, (
        f"Expected exactly 1 success; got {len(successes)}. "
        "If 2 successes are seen the TOCTOU race is still present."
    )
    assert len(failures) == 1, f"Expected exactly 1 WorktreeError; got {len(failures)}"

    # The failure must be the duplicate-session error, not some other issue.
    error_msg = str(failures[0][1])
    assert "already holds an active worktree" in error_msg, (
        f"WorktreeError message unexpected: {error_msg!r}"
    )

    # Under Option A the git command must have been called exactly once
    # (the losing thread never reaches _run_git).
    assert call_count == 1, (
        f"_run_git called {call_count} times; expected 1. "
        "If called twice the lock is not covering the git operation."
    )

    # Registry must contain exactly one entry for the session.
    active = wm.list_active()
    session_entries = [h for h in active if h.session_id == "sess-concurrent"]
    assert len(session_entries) == 1, (
        f"Registry has {len(session_entries)} entries for 'sess-concurrent'; expected 1."
    )
