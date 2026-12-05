"""
T9.0 Autopilot — Git Safety Layer Tests
==========================================
Verifies:
1. Branch creation/deletion with stale branch cleanup
2. Commit with structured message + SHA extraction
3. Scope validation (allowed vs violation files)
4. Merge with conflict handling
5. _run_git error handling (timeout, git not found)

All git operations are mocked — no real git repo needed.

Run:  py -m pytest tests/test_t9_autopilot_git_safety.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.engine.autopilot.git_safety import (
    GitResult,
    ScopeResult,
    commit_changes,
    create_task_branch,
    delete_branch,
    get_changed_files,
    get_current_branch,
    merge_task_branch,
    revert_head,
    switch_to_branch,
    switch_to_main,
    validate_scope,
)


# ════════════════════════════════════════════════════════════════════════════
# GitResult / ScopeResult
# ════════════════════════════════════════════════════════════════════════════


class TestResultTypes:
    def test_git_result_truthy(self):
        assert GitResult(success=True)
        assert not GitResult(success=False)

    def test_scope_result_truthy(self):
        assert ScopeResult(valid=True)
        assert not ScopeResult(valid=False, violations=["bad.py"])


# ════════════════════════════════════════════════════════════════════════════
# Branch Operations (mocked git)
# ════════════════════════════════════════════════════════════════════════════


def _mock_run(returncode=0, stdout="", stderr=""):
    m = MagicMock()
    m.returncode = returncode
    m.stdout = stdout
    m.stderr = stderr
    return m


class TestGetCurrentBranch:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_returns_branch_name(self, mock_run):
        mock_run.return_value = _mock_run(stdout="main\n")
        assert get_current_branch("/root") == "main"

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_returns_none_on_failure(self, mock_run):
        mock_run.return_value = _mock_run(returncode=128, stdout="")
        assert get_current_branch("/root") is None


class TestCreateTaskBranch:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_creates_new_branch(self, mock_run):
        # Calls: branch --list (check stale), branch --list main, checkout main, checkout -b
        mock_run.side_effect = [
            _mock_run(stdout=""),                    # branch --list autopilot/T1 (not found)
            _mock_run(stdout="  main"),              # branch --list main
            _mock_run(stdout="Switched to main"),    # checkout main
            _mock_run(stdout="Switched to new"),     # checkout -b autopilot/T1
        ]
        result = create_task_branch("/root", "T1")
        assert result.success
        assert result.message == "autopilot/T1"

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_deletes_stale_branch_first(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout="  autopilot/T1"),      # branch --list (found stale)
            _mock_run(stdout="Deleted"),              # branch -D autopilot/T1
            _mock_run(stdout="  main"),               # branch --list main
            _mock_run(stdout="Switched to main"),     # checkout main
            _mock_run(stdout="Switched to new"),      # checkout -b autopilot/T1
        ]
        result = create_task_branch("/root", "T1")
        assert result.success

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_fail_if_cannot_switch_to_main(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout=""),                     # branch --list (not found)
            _mock_run(stdout="  main"),               # branch --list main
            _mock_run(returncode=1, stderr="error"),  # checkout main fails
        ]
        result = create_task_branch("/root", "T1")
        assert not result.success


class TestCommitChanges:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_successful_commit(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout=""),                          # git add -A
            _mock_run(stdout="M server/engine/foo.py"),    # git status --porcelain
            _mock_run(stdout="[autopilot/T1 abc1234]"),    # git commit
            _mock_run(stdout="abc1234def5"),                # git rev-parse HEAD
        ]
        result = commit_changes("/root", "T1", "Fix the thing")
        assert result.success
        assert result.sha == "abc1234def5"
        assert "autopilot(T1)" in result.message

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_nothing_to_commit(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout=""),   # git add -A
            _mock_run(stdout=""),   # git status --porcelain (empty = nothing staged)
        ]
        result = commit_changes("/root", "T1", "Fix")
        assert not result.success
        assert "Nothing to commit" in result.message


# ════════════════════════════════════════════════════════════════════════════
# Scope Validation
# ════════════════════════════════════════════════════════════════════════════


class TestScopeValidation:
    def test_all_files_in_scope(self):
        result = validate_scope(
            changed_files=["server/engine/foo.py", "server/engine/bar.py"],
            allowed_files=["server/engine/foo.py", "server/engine/bar.py"],
        )
        assert result.valid
        assert result.violations == []

    def test_violation_detected(self):
        result = validate_scope(
            changed_files=["server/engine/foo.py", "js/app.js"],
            allowed_files=["server/engine/foo.py"],
        )
        assert not result.valid
        assert result.violations == ["js/app.js"]

    def test_test_files_in_scope(self):
        result = validate_scope(
            changed_files=["server/engine/foo.py", "tests/test_foo.py"],
            allowed_files=["server/engine/foo.py"],
            allowed_test_files=["tests/test_foo.py"],
        )
        assert result.valid

    def test_empty_changed_files(self):
        result = validate_scope(changed_files=[], allowed_files=["a.py"])
        assert result.valid

    def test_multiple_violations(self):
        result = validate_scope(
            changed_files=["a.py", "b.py", "c.py"],
            allowed_files=["a.py"],
        )
        assert not result.valid
        assert set(result.violations) == {"b.py", "c.py"}


# ════════════════════════════════════════════════════════════════════════════
# Merge
# ════════════════════════════════════════════════════════════════════════════


class TestMergeTaskBranch:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_successful_merge(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout="  main"),              # branch --list main
            _mock_run(stdout="Switched to main"),    # checkout main
            _mock_run(stdout="Merge made"),           # merge --no-ff
            _mock_run(stdout="abc123def456"),          # rev-parse HEAD
            _mock_run(stdout="Deleted"),               # branch -D (cleanup)
        ]
        result = merge_task_branch("/root", "autopilot/T1")
        assert result.success
        assert result.sha == "abc123def456"

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_merge_conflict_aborts(self, mock_run):
        mock_run.side_effect = [
            _mock_run(stdout="  main"),                    # branch --list main
            _mock_run(stdout="Switched to main"),          # checkout main
            _mock_run(returncode=1, stderr="CONFLICT"),    # merge fails
            _mock_run(stdout=""),                           # merge --abort
        ]
        result = merge_task_branch("/root", "autopilot/T1")
        assert not result.success
        assert "conflict" in result.message.lower()


# ════════════════════════════════════════════════════════════════════════════
# Changed Files
# ════════════════════════════════════════════════════════════════════════════


class TestGetChangedFiles:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_returns_file_list(self, mock_run):
        mock_run.return_value = _mock_run(stdout="a.py\nb.py\nc.py\n")
        files = get_changed_files("/root")
        assert files == ["a.py", "b.py", "c.py"]

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_empty_on_no_changes(self, mock_run):
        mock_run.return_value = _mock_run(stdout="")
        files = get_changed_files("/root")
        assert files == []


# ════════════════════════════════════════════════════════════════════════════
# Error Handling
# ════════════════════════════════════════════════════════════════════════════


class TestErrorHandling:
    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_git_not_found(self, mock_run):
        mock_run.side_effect = FileNotFoundError("git not found")
        result = switch_to_branch("/root", "main")
        assert not result.success
        assert "not found" in result.message.lower()

    @patch("server.engine.autopilot.git_safety.subprocess.run")
    def test_git_timeout(self, mock_run):
        import subprocess as sp
        mock_run.side_effect = sp.TimeoutExpired(cmd="git", timeout=30)
        result = revert_head("/root")
        assert not result.success
        assert "timed out" in result.message.lower()
