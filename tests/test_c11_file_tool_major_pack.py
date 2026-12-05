"""
test_c11_file_tool_major_pack.py -- Verification suite for SB-3.12 (C11 V2 MAJOR pack).

Covers three sub-defects landed in a single sprint slice:

  (a) Prior-Read enforcement on FileWriteTool and FileEditTool.
  (b) ExitWorktreeTool discard safety gate (refuses on uncommitted changes
      unless discard_changes=True is passed explicitly).
  (c) merge_worktree rollback on failure (host HEAD restored, worktree
      preserved, original exception re-raised).

All tests assert the FIXED behavior.  No test pins the pre-fix broken
behavior as the expected outcome (anti-coverage prohibition, CLAUDE.md §13).
"""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_read import FileReadTool
from server.engine_rebuild.tools.file_write import FileWriteTool
from server.engine_rebuild.tools.exit_worktree import ExitWorktreeTool
from server.engine_rebuild import worktree_manager
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.edit_log import (
    compute_content_hash,
    get_default_edit_log,
)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_ctx(tmp_path: Path, staging=None) -> ToolContext:
    """Build a ToolContext backed by tmp_path with a fresh recently_read_paths set."""
    return ToolContext(
        session_id="test-session",
        agent_id="test-agent",
        working_dir=str(tmp_path),
        staging_area=staging,
    )


def _make_staging_mock() -> MagicMock:
    """Return a staging area mock whose stage_write/stage_edit calls succeed."""
    m = MagicMock()
    m.stage_write.return_value = None
    m.stage_edit.return_value = None
    return m


# ---------------------------------------------------------------------------
# Sub-defect (a): Prior-Read gate -- FileWriteTool
# ---------------------------------------------------------------------------

class TestFileWritePriorReadGate:
    def test_write_without_prior_read_returns_error(self, tmp_path: Path):
        """Writing without a prior read must be refused with is_error=True."""
        target = tmp_path / "target.txt"
        target.write_text("original content", encoding="utf-8")

        ctx = _make_ctx(tmp_path, staging=_make_staging_mock())
        tool = FileWriteTool()
        result = tool.execute({"path": str(target), "content": "new content"}, ctx)

        assert result.is_error is True
        assert "write blocked" in result.content
        assert "file_read" in result.content

    def test_write_after_prior_read_succeeds(self, tmp_path: Path):
        """Writing after a file_read on the same path must be allowed."""
        target = tmp_path / "target.txt"
        target.write_text("original content", encoding="utf-8")

        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)

        # Simulate a prior read recording the path
        read_tool = FileReadTool()
        read_result = read_tool.execute({"path": str(target)}, ctx)
        assert not read_result.is_error

        write_tool = FileWriteTool()
        result = write_tool.execute({"path": str(target), "content": "new content"}, ctx)

        assert result.is_error is False
        staging.stage_write.assert_called_once()

    def test_write_after_read_relative_path_succeeds(self, tmp_path: Path):
        """Prior-read normalization must match across relative and absolute paths."""
        target = tmp_path / "rel.txt"
        target.write_text("hello", encoding="utf-8")

        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)

        # Read with relative path
        read_tool = FileReadTool()
        read_tool.execute({"path": "rel.txt"}, ctx)

        # Write with absolute path -- normalization must match
        write_tool = FileWriteTool()
        result = write_tool.execute({"path": str(target), "content": "updated"}, ctx)
        assert result.is_error is False

    def test_write_wrong_file_read_still_blocked(self, tmp_path: Path):
        """Reading file A must not unlock writes to file B."""
        file_a = tmp_path / "a.txt"
        file_b = tmp_path / "b.txt"
        file_a.write_text("aaa", encoding="utf-8")
        file_b.write_text("bbb", encoding="utf-8")

        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)

        read_tool = FileReadTool()
        read_tool.execute({"path": str(file_a)}, ctx)

        write_tool = FileWriteTool()
        result = write_tool.execute({"path": str(file_b), "content": "new"}, ctx)
        assert result.is_error is True
        assert "write blocked" in result.content

    def test_create_new_file_succeeds_without_prior_read(self, tmp_path: Path):
        """Creating a brand-new file must bypass the prior-read gate (file does not exist yet)."""
        target = tmp_path / "new_file.txt"
        # Deliberately do NOT create the file on disk -- it must not exist.
        assert not target.exists()

        ctx = _make_ctx(tmp_path, staging=_make_staging_mock())
        result = FileWriteTool().execute({"path": str(target), "content": "initial content"}, ctx)

        assert result.is_error is False
        assert "write blocked" not in result.content

    def test_overwrite_existing_unread_file_still_blocks(self, tmp_path: Path):
        """Overwriting an existing file without a prior read must still be blocked."""
        target = tmp_path / "existing.txt"
        target.write_text("original", encoding="utf-8")

        ctx = _make_ctx(tmp_path, staging=_make_staging_mock())
        # Empty recently_read_paths -- no reads recorded.
        result = FileWriteTool().execute({"path": str(target), "content": "replacement"}, ctx)

        assert result.is_error is True
        assert "write blocked" in result.content

    def test_overwrite_existing_read_file_still_proceeds(self, tmp_path: Path):
        """Overwriting an existing file after a prior read must be allowed."""
        target = tmp_path / "read_first.txt"
        target.write_text("original content", encoding="utf-8")

        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)

        # Record the read -- this must unlock the subsequent write.
        FileReadTool().execute({"path": str(target)}, ctx)

        result = FileWriteTool().execute({"path": str(target), "content": "updated"}, ctx)

        assert result.is_error is False


# ---------------------------------------------------------------------------
# Sub-defect (a): Prior-Read gate -- FileEditTool
# ---------------------------------------------------------------------------

class TestFileEditPriorReadGate:
    def test_edit_without_prior_read_returns_error(self, tmp_path: Path):
        """Editing without a prior read must be refused with is_error=True."""
        target = tmp_path / "edit_me.txt"
        target.write_text("old content", encoding="utf-8")

        ctx = _make_ctx(tmp_path, staging=_make_staging_mock())
        tool = FileEditTool()
        result = tool.execute(
            {"path": str(target), "old_str": "old", "new_str": "new"},
            ctx,
        )

        assert result.is_error is True
        assert "edit blocked" in result.content
        assert "file_read" in result.content

    def test_edit_after_prior_read_succeeds(self, tmp_path: Path):
        """Editing after a file_read on the same path must be allowed."""
        target = tmp_path / "edit_me.txt"
        target.write_text("old content", encoding="utf-8")

        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)

        read_tool = FileReadTool()
        read_tool.execute({"path": str(target)}, ctx)

        edit_tool = FileEditTool()
        result = edit_tool.execute(
            {"path": str(target), "old_str": "old", "new_str": "new"},
            ctx,
        )

        assert result.is_error is False
        staging.stage_edit.assert_called_once()


# ---------------------------------------------------------------------------
# Sub-defect (a): FileReadTool path recording
# ---------------------------------------------------------------------------

class TestFileReadRecordsPath:
    def test_read_records_path_in_recently_read_paths(self, tmp_path: Path):
        """FileReadTool must add the resolved absolute path to ctx.recently_read_paths."""
        target = tmp_path / "to_record.txt"
        target.write_text("content", encoding="utf-8")

        ctx = _make_ctx(tmp_path)
        assert len(ctx.recently_read_paths) == 0

        tool = FileReadTool()
        result = tool.execute({"path": str(target)}, ctx)

        assert not result.is_error
        assert str(target.absolute()) in ctx.recently_read_paths

    def test_read_failure_does_not_record_path(self, tmp_path: Path):
        """A failed read (file not found) must NOT record the path."""
        ctx = _make_ctx(tmp_path)
        tool = FileReadTool()
        result = tool.execute({"path": str(tmp_path / "nonexistent.txt")}, ctx)

        assert result.is_error is True
        assert len(ctx.recently_read_paths) == 0


# ---------------------------------------------------------------------------
# Sub-defect (b): ExitWorktree discard safety gate
# ---------------------------------------------------------------------------

def _init_git_repo(path: Path) -> None:
    """Initialize a bare-minimum git repo with one commit at *path*."""
    subprocess.run(["git", "init", str(path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@hyperrelay.test"],
        check=True, capture_output=True, cwd=str(path),
    )
    subprocess.run(
        ["git", "config", "user.name", "HyperRelay Test"],
        check=True, capture_output=True, cwd=str(path),
    )
    (path / "readme.txt").write_text("init", encoding="utf-8")
    subprocess.run(["git", "add", "readme.txt"], check=True, capture_output=True, cwd=str(path))
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        check=True, capture_output=True, cwd=str(path),
    )


class TestExitWorktreeDiscardSafetyGate:
    def setup_method(self):
        worktree_manager._reset_for_tests()

    def teardown_method(self):
        worktree_manager._reset_for_tests()

    def test_exit_worktree_discard_dirty_refuses_without_flag(self, tmp_path: Path):
        """Discarding a dirty worktree without discard_changes=True must be refused."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)

        handle = worktree_manager.create_worktree("sess-dirty", str(repo))
        # Leave an uncommitted file in the worktree
        (Path(handle.path) / "uncommitted.txt").write_text("dirty", encoding="utf-8")

        ctx = ToolContext(
            session_id="sess-dirty",
            agent_id="agent",
            working_dir=str(repo),
        )
        tool = ExitWorktreeTool()
        result = tool.execute({"action": "discard"}, ctx)

        assert result.is_error is True
        assert "uncommitted" in result.content.lower()
        # Worktree handle still present (discard was blocked)
        assert worktree_manager.get_handle("sess-dirty") is not None

    def test_exit_worktree_discard_dirty_proceeds_with_flag(self, tmp_path: Path):
        """Discarding a dirty worktree with discard_changes=True must succeed."""
        repo = tmp_path / "repo2"
        repo.mkdir()
        _init_git_repo(repo)

        handle = worktree_manager.create_worktree("sess-force", str(repo))
        (Path(handle.path) / "uncommitted.txt").write_text("dirty", encoding="utf-8")

        ctx = ToolContext(
            session_id="sess-force",
            agent_id="agent",
            working_dir=str(repo),
        )
        tool = ExitWorktreeTool()
        result = tool.execute({"action": "discard", "discard_changes": True}, ctx)

        assert result.is_error is False
        assert worktree_manager.get_handle("sess-force") is None

    def test_exit_worktree_discard_clean_proceeds(self, tmp_path: Path):
        """Discarding a clean worktree (no uncommitted changes) must succeed without flag."""
        repo = tmp_path / "repo3"
        repo.mkdir()
        _init_git_repo(repo)

        worktree_manager.create_worktree("sess-clean", str(repo))

        ctx = ToolContext(
            session_id="sess-clean",
            agent_id="agent",
            working_dir=str(repo),
        )
        tool = ExitWorktreeTool()
        result = tool.execute({"action": "discard"}, ctx)

        assert result.is_error is False
        assert worktree_manager.get_handle("sess-clean") is None


# ---------------------------------------------------------------------------
# Sub-defect (c): merge_worktree rollback on failure
# ---------------------------------------------------------------------------

def _make_conflicting_worktree(repo: Path) -> worktree_manager.WorktreeHandle:
    """Create a worktree branch whose changes conflict with master.

    Strategy:
      - master edits line 1 of conflict.txt to "master line"
      - worktree edits line 1 of conflict.txt to "worktree line"
      - merging worktree into master will produce a conflict
    """
    conflict_file = repo / "conflict.txt"
    conflict_file.write_text("shared line\n", encoding="utf-8")
    subprocess.run(["git", "add", "conflict.txt"], check=True, capture_output=True, cwd=str(repo))
    subprocess.run(
        ["git", "commit", "-m", "add conflict base"],
        check=True, capture_output=True, cwd=str(repo),
    )

    # Create the worktree
    handle = worktree_manager.create_worktree("sess-conflict", str(repo))
    wt_path = Path(handle.path)

    # Edit conflict.txt in the worktree and commit there
    (wt_path / "conflict.txt").write_text("worktree line\n", encoding="utf-8")
    subprocess.run(["git", "add", "conflict.txt"], check=True, capture_output=True, cwd=str(wt_path))
    subprocess.run(
        ["git", "commit", "-m", "worktree change"],
        check=True, capture_output=True, cwd=str(wt_path),
    )

    # Now edit conflict.txt on master too (diverging change)
    conflict_file.write_text("master line\n", encoding="utf-8")
    subprocess.run(["git", "add", "conflict.txt"], check=True, capture_output=True, cwd=str(repo))
    subprocess.run(
        ["git", "commit", "-m", "master change"],
        check=True, capture_output=True, cwd=str(repo),
    )

    return handle


class TestMergeWorktreeRollback:
    def setup_method(self):
        worktree_manager._reset_for_tests()

    def teardown_method(self):
        worktree_manager._reset_for_tests()

    def test_merge_worktree_success_path(self, tmp_path: Path):
        """Successful merge returns a SHA and cleans up the worktree."""
        repo = tmp_path / "repo_ok"
        repo.mkdir()
        _init_git_repo(repo)

        handle = worktree_manager.create_worktree("sess-ok", str(repo))
        wt_path = Path(handle.path)

        # Add a unique file in the worktree -- no conflict
        (wt_path / "new_feature.txt").write_text("feature content", encoding="utf-8")
        subprocess.run(["git", "add", "new_feature.txt"], check=True, capture_output=True, cwd=str(wt_path))
        subprocess.run(
            ["git", "commit", "-m", "add feature"],
            check=True, capture_output=True, cwd=str(wt_path),
        )

        sha = worktree_manager.merge_worktree("sess-ok", target_branch="master")

        assert isinstance(sha, str) and len(sha) == 40
        # Worktree handle removed after success
        assert worktree_manager.get_handle("sess-ok") is None
        # Worktree directory removed after success
        assert not wt_path.exists()
        # Feature file landed on master
        assert (repo / "new_feature.txt").exists()

    def test_merge_worktree_rollback_on_failure(self, tmp_path: Path):
        """Failed merge must restore host HEAD and preserve the worktree directory."""
        repo = tmp_path / "repo_conflict"
        repo.mkdir()
        _init_git_repo(repo)

        # Record master HEAD before merge attempt
        pre_merge_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, cwd=str(repo),
        ).stdout.strip()

        handle = _make_conflicting_worktree(repo)
        wt_path = Path(handle.path)

        # Record master HEAD again after the master diverging commit
        pre_attempt_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, cwd=str(repo),
        ).stdout.strip()

        with pytest.raises(worktree_manager.WorktreeError):
            worktree_manager.merge_worktree("sess-conflict", target_branch="master")

        # Host HEAD must be restored to pre-merge position
        post_attempt_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, cwd=str(repo),
        ).stdout.strip()
        assert post_attempt_sha == pre_attempt_sha, (
            f"Host HEAD drifted after rollback: expected {pre_attempt_sha!r}, "
            f"got {post_attempt_sha!r}"
        )

        # Worktree directory must still exist (preserved for user inspection)
        assert wt_path.exists(), "Worktree directory was removed on merge failure -- must be preserved"

        # No partial MERGE_HEAD left on the host repo
        merge_head = repo / ".git" / "MERGE_HEAD"
        assert not merge_head.exists(), "MERGE_HEAD still present after rollback (merge --abort failed)"


# ---------------------------------------------------------------------------
# Hotfix-2: Session-scoped read tracking
# ---------------------------------------------------------------------------

from server.engine_rebuild.session_read_tracker import SessionReadTracker  # noqa: E402


class TestSessionScopedReadTracking:
    """Verify that recently_read_paths persists across ToolContext instances
    sharing the same session_id (cross-turn read visibility).

    All tests use fresh SessionReadTracker instances (not the module-level
    default) to guarantee isolation from the rest of the test suite.
    """

    def test_session_a_read_visible_in_session_a_subsequent_turn(
        self, tmp_path: Path
    ):
        """A path recorded on turn N must be visible in turn N+1 for the same session.

        This is the direct regression test for the test6.json reproducer where
        file_read on turn 6 succeeded but file_edit on turn 8 returned
        'edit blocked: has not been read in this session.'
        """
        target = tmp_path / "shared.txt"
        target.write_text("some content", encoding="utf-8")

        session_id = "hotfix2-session-a"

        # Turn N: read the file
        ctx_turn1 = ToolContext(
            session_id=session_id,
            agent_id="agent",
            working_dir=str(tmp_path),
        )
        read_tool = FileReadTool()
        read_result = read_tool.execute({"path": str(target)}, ctx_turn1)
        assert not read_result.is_error, f"Read failed: {read_result.content}"

        # Turn N+1: fresh ToolContext with the same session_id
        ctx_turn2 = ToolContext(
            session_id=session_id,
            agent_id="agent",
            working_dir=str(tmp_path),
        )

        # The path recorded on turn N must be visible on turn N+1
        assert str(target.absolute()) in ctx_turn2.recently_read_paths, (
            "Cross-turn read visibility failed: path recorded on turn N "
            "not visible in turn N+1 ToolContext for the same session."
        )

    def test_session_a_read_invisible_in_session_b(self, tmp_path: Path):
        """Paths recorded under session A must not appear in session B's view."""
        target = tmp_path / "file.txt"
        target.write_text("content", encoding="utf-8")

        session_id_a = "hotfix2-isolation-a"
        session_id_b = "hotfix2-isolation-b"

        ctx_a = ToolContext(
            session_id=session_id_a,
            agent_id="agent",
            working_dir=str(tmp_path),
        )
        FileReadTool().execute({"path": str(target)}, ctx_a)

        ctx_b = ToolContext(
            session_id=session_id_b,
            agent_id="agent",
            working_dir=str(tmp_path),
        )

        assert str(target.absolute()) not in ctx_b.recently_read_paths, (
            "Cross-session isolation violated: path from session A "
            "visible in session B."
        )

    def test_path_normalization_consistency(self, tmp_path: Path):
        """Paths stored and retrieved via the proxy use exact-string keying."""
        tracker = SessionReadTracker()
        session_id = "hotfix2-norm-test"
        test_path = "/abs/foo.txt"

        tracker.record_read(session_id, test_path)

        assert test_path in tracker.session_paths(session_id), (
            "Exact-string path lookup failed after record_read."
        )
        assert tracker.has_read(session_id, test_path), (
            "has_read returned False for a path that was just recorded."
        )

    def test_record_idempotence(self, tmp_path: Path):
        """Recording the same (session_id, path) pair twice must not create duplicates."""
        tracker = SessionReadTracker()
        session_id = "hotfix2-idempotence"
        path = str(tmp_path / "idempotent.txt")

        tracker.record_read(session_id, path)
        tracker.record_read(session_id, path)

        assert len(tracker.session_paths(session_id)) == 1, (
            f"Expected exactly 1 entry after two identical record_read calls, "
            f"got {len(tracker.session_paths(session_id))}."
        )

    def test_reset_session_clears_only_target_session(self, tmp_path: Path):
        """reset_session(A) must clear A's paths without touching session B's paths."""
        tracker = SessionReadTracker()
        session_id_a = "hotfix2-reset-a"
        session_id_b = "hotfix2-reset-b"
        path_a = str(tmp_path / "a.txt")
        path_b = str(tmp_path / "b.txt")

        tracker.record_read(session_id_a, path_a)
        tracker.record_read(session_id_b, path_b)

        tracker.reset_session(session_id_a)

        # Session A must be cleared
        assert len(tracker.session_paths(session_id_a)) == 0, (
            "Session A paths not cleared after reset_session(session_a)."
        )
        # Session B must be intact
        assert tracker.has_read(session_id_b, path_b), (
            "Session B path disappeared after resetting session A -- "
            "cross-session side effect."
        )

    def test_cross_turn_read_then_edit_succeeds(self, tmp_path: Path):
        """Regression for test6.json: file_read on turn N must satisfy
        file_edit's read-gate on turn N+1 within the same session."""
        # Arrange: create a real file on disk so the tools can act on it
        target = tmp_path / "test_cross.txt"
        target.write_text("Hello from turn N.\n", encoding="utf-8")

        session_id = "cross-turn-session"

        # Turn N: read the file via a fresh ToolContext (no staging needed for reads)
        ctx_turn_n = ToolContext(
            session_id=session_id,
            agent_id="test-agent",
            working_dir=str(tmp_path),
            staging_area=_make_staging_mock(),
        )
        read_result = FileReadTool().execute({"path": str(target)}, ctx_turn_n)
        assert not read_result.is_error, f"Turn N read failed: {read_result.content}"

        # Turn N+1: fresh ToolContext, same session -- edit must NOT be blocked
        ctx_turn_n_plus_1 = ToolContext(
            session_id=session_id,
            agent_id="test-agent",
            working_dir=str(tmp_path),
            staging_area=_make_staging_mock(),
        )
        result = FileEditTool().execute(
            {
                "path": str(target),
                "old_str": "Hello from turn N.\n",
                "new_str": "Edited on turn N+1.\n",
            },
            ctx_turn_n_plus_1,
        )

        assert result.is_error is False, (
            f"FileEditTool blocked the edit on turn N+1: {result.content}"
        )
        assert "edit blocked" not in result.content, (
            f"Unexpected 'edit blocked' in result: {result.content}"
        )


# ---------------------------------------------------------------------------
# Wave 3d-alpha Task 2: file_edit / file_write enriched ToolResult JSON envelope
# ---------------------------------------------------------------------------

import json  # noqa: E402  (additive import for the new test class)


class TestFileDiffPayload:
    """Verify the JSON envelope shape returned from FileEditTool / FileWriteTool.

    Wave 3d-alpha Task 2 changes ToolResult.content from a plain string to a
    JSON-encoded envelope `{"summary": <prior plain-string>, "diff": <FileDiff JSON or null>}`.
    The summary field MUST be byte-identical to the prior plain-string output
    (zero behavioral drift for downstream consumers that read summary). The diff
    field carries a FileDiff payload computed via stdlib difflib.

    Failure paths emit `{"summary": "<error string>", "diff": null}`. Serialization
    failures fall back to plain-string content (graceful degradation -- the tool
    never breaks because of diff-payload trouble).
    """

    def _read_then_path(self, tmp_path: Path, name: str, content: str) -> tuple[Path, ToolContext]:
        """Helper: write `content` to `tmp_path/name`, do a prior file_read, return (path, ctx)."""
        target = tmp_path / name
        target.write_text(content, encoding="utf-8")
        staging = _make_staging_mock()
        ctx = _make_ctx(tmp_path, staging=staging)
        FileReadTool().execute({"path": str(target)}, ctx)
        return target, ctx

    def test_file_edit_emits_diff_envelope(self, tmp_path: Path):
        """file_edit success returns a JSON envelope with summary + diff fields."""
        target, ctx = self._read_then_path(tmp_path, "edit3.txt", "alpha\nbeta\ngamma\n")
        result = FileEditTool().execute(
            {"path": str(target), "old_str": "beta", "new_str": "BETA"},
            ctx,
        )
        assert result.is_error is False, f"unexpected error: {result.content}"
        envelope = json.loads(result.content)
        assert "summary" in envelope, f"missing summary in envelope: {envelope}"
        assert "diff" in envelope, f"missing diff in envelope: {envelope}"
        assert envelope["diff"] is not None, "diff should not be null on success"
        # Diff must reflect the substitution: one deletion (beta), one addition (BETA).
        kinds = [line["kind"] for line in envelope["diff"]["lines"]]
        assert "deletion" in kinds, f"expected a deletion line, got kinds={kinds}"
        assert "addition" in kinds, f"expected an addition line, got kinds={kinds}"
        # Verify the substitution shows up textually in the diff lines.
        deletion_texts = [
            line["text"] for line in envelope["diff"]["lines"] if line["kind"] == "deletion"
        ]
        addition_texts = [
            line["text"] for line in envelope["diff"]["lines"] if line["kind"] == "addition"
        ]
        assert "beta" in deletion_texts, f"deletion missing 'beta': {deletion_texts}"
        assert "BETA" in addition_texts, f"addition missing 'BETA': {addition_texts}"
        assert envelope["diff"]["operation"] == "edit"
        assert envelope["diff"]["is_create"] is False

    def test_file_edit_summary_preserves_prior_format(self, tmp_path: Path):
        """The summary field is byte-identical to the prior plain-string output."""
        target, ctx = self._read_then_path(tmp_path, "format.txt", "hello world\n")
        result = FileEditTool().execute(
            {"path": str(target), "old_str": "hello", "new_str": "howdy"},
            ctx,
        )
        envelope = json.loads(result.content)
        expected_summary = f"staged edit to {str(target)!r} (1 occurrence queued)"
        assert envelope["summary"] == expected_summary, (
            f"summary drift: expected {expected_summary!r}, got {envelope['summary']!r}"
        )

    def test_file_write_create_emits_is_create_diff(self, tmp_path: Path):
        """file_write to a path that does NOT yet exist -> is_create=True, all-additions diff."""
        target = tmp_path / "fresh_new.txt"
        assert not target.exists()  # creation mode (no prior read needed per cdb184a)
        ctx = _make_ctx(tmp_path, staging=_make_staging_mock())
        result = FileWriteTool().execute(
            {"path": str(target), "content": "line1\nline2\nline3\n"},
            ctx,
        )
        assert result.is_error is False, f"unexpected error: {result.content}"
        envelope = json.loads(result.content)
        assert envelope["diff"] is not None
        assert envelope["diff"]["is_create"] is True
        assert envelope["diff"]["old_line_count"] == 0
        # Body lines (excluding hunk_header) should all be additions.
        body_kinds = [
            line["kind"]
            for line in envelope["diff"]["lines"]
            if line["kind"] != "hunk_header"
        ]
        assert body_kinds, "expected body lines for a creation diff"
        assert all(k == "addition" for k in body_kinds), (
            f"expected all-addition body, got kinds={body_kinds}"
        )
        assert envelope["diff"]["operation"] == "write"

    def test_file_write_overwrite_emits_normal_diff(self, tmp_path: Path):
        """file_write to an existing read-then-overwrite path -> is_create=False, normal diff."""
        target, ctx = self._read_then_path(tmp_path, "overwrite.txt", "old1\nold2\nold3\n")
        result = FileWriteTool().execute(
            {"path": str(target), "content": "new1\nnew2\nnew3\n"},
            ctx,
        )
        assert result.is_error is False, f"unexpected error: {result.content}"
        envelope = json.loads(result.content)
        assert envelope["diff"] is not None
        assert envelope["diff"]["is_create"] is False
        assert envelope["diff"]["old_line_count"] == 3
        kinds = [line["kind"] for line in envelope["diff"]["lines"]]
        assert "deletion" in kinds, f"expected deletions in overwrite diff: {kinds}"
        assert "addition" in kinds, f"expected additions in overwrite diff: {kinds}"
        assert envelope["diff"]["operation"] == "write"

    def test_file_edit_failure_emits_null_diff(self, tmp_path: Path):
        """file_edit with old_str not present -> is_error=True; envelope summary + diff=null.

        The staging mock is configured to raise ValueError("old_str not found")
        because that is exactly what the real StagingArea.stage_edit raises
        when `old_str` is absent from the target file.
        """
        target = tmp_path / "notfound.txt"
        target.write_text("only this content\n", encoding="utf-8")
        staging = _make_staging_mock()
        staging.stage_edit.side_effect = ValueError("old_str not found")
        ctx = _make_ctx(tmp_path, staging=staging)
        FileReadTool().execute({"path": str(target)}, ctx)

        result = FileEditTool().execute(
            {"path": str(target), "old_str": "absent_marker", "new_str": "x"},
            ctx,
        )
        assert result.is_error is True, "expected is_error=True for missing old_str"
        envelope = json.loads(result.content)
        assert "summary" in envelope and isinstance(envelope["summary"], str)
        assert envelope["diff"] is None, (
            f"diff must be null on failure, got {envelope['diff']!r}"
        )
        # The summary should still carry the rejection text so downstream consumers
        # (and the existing TestFileEditPriorReadGate-style assertions) keep working.
        assert "edit rejected" in envelope["summary"] or "old_str" in envelope["summary"], (
            f"summary lost the rejection signal: {envelope['summary']!r}"
        )

    def test_envelope_serialization_failure_falls_back_to_plain_summary(
        self, tmp_path: Path
    ):
        """If the diff/serialization path raises, fall back to the plain-string summary.

        The tool never breaks because of diff-payload trouble. We monkey-patch the
        diff computation entry point so it raises; the tool must catch and degrade
        to ToolResult(content=<plain summary>, is_error=False).
        """
        target, ctx = self._read_then_path(tmp_path, "fallback.txt", "before\n")
        with patch(
            "server.engine_rebuild.tools.file_edit.compute_unified_diff",
            side_effect=RuntimeError("simulated serialization failure"),
        ):
            result = FileEditTool().execute(
                {"path": str(target), "old_str": "before", "new_str": "after"},
                ctx,
            )
        # Underlying tool result is a success -- staging_area mock didn't fail.
        assert result.is_error is False, f"unexpected error: {result.content}"
        # Content is the plain summary string, NOT a JSON envelope.
        assert result.content.startswith("staged edit to "), (
            f"fallback should be plain summary, got {result.content!r}"
        )
        # Sanity: not parseable as our envelope shape (or parseable to a non-dict).
        try:
            parsed = json.loads(result.content)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        # If by accident it parses, it must NOT carry the envelope keys.
        if isinstance(parsed, dict):
            assert "diff" not in parsed and "summary" not in parsed, (
                "fallback content must not carry envelope keys"
            )

    def test_existing_file_edit_assertions_still_hold(self, tmp_path: Path):
        """Regression marker: existing 'edit blocked' / 'write blocked' substrings
        must remain present in result.content despite the JSON envelope wrapping.

        The envelope encodes the prior plain-string text as the value of the
        `summary` field. Because JSON encoding includes the literal text inside
        quoted strings, naive `substring in result.content` checks against the
        previously known text continue to work without modification.
        """
        # file_edit error path -- "edit blocked" must still appear in result.content
        target_edit = tmp_path / "edit_no_read.txt"
        target_edit.write_text("untouched\n", encoding="utf-8")
        ctx_edit = _make_ctx(tmp_path, staging=_make_staging_mock())
        result_edit = FileEditTool().execute(
            {"path": str(target_edit), "old_str": "untouched", "new_str": "x"},
            ctx_edit,
        )
        assert result_edit.is_error is True
        assert "edit blocked" in result_edit.content
        assert "file_read" in result_edit.content

        # file_write error path -- "write blocked" must still appear in result.content
        target_write = tmp_path / "write_no_read.txt"
        target_write.write_text("untouched\n", encoding="utf-8")
        ctx_write = _make_ctx(tmp_path, staging=_make_staging_mock())
        result_write = FileWriteTool().execute(
            {"path": str(target_write), "content": "replacement"},
            ctx_write,
        )
        assert result_write.is_error is True
        assert "write blocked" in result_write.content
        assert "file_read" in result_write.content


# ---------------------------------------------------------------------------
# Wave 3d-beta-i Task 2: EditLog integration at staging-commit time
# ---------------------------------------------------------------------------

class TestEditLogIntegration:
    """Verify file_edit and file_write populate the default EditLog at commit.

    These tests use a REAL StagingArea (not a mock) and call commit() so the
    post-Phase-2 hook actually runs. Each test uses a unique session_id so the
    process-singleton EditLog cannot pollute across tests; teardown additionally
    calls reset_session() defensively.
    """

    def _fresh_session_id(self) -> str:
        """Return a uuid-based session id guaranteed unique per test."""
        import uuid
        return f"t2-edit-log-{uuid.uuid4().hex}"

    def _make_real_staging_ctx(
        self, tmp_path: Path, session_id: str
    ) -> tuple[ToolContext, StagingArea]:
        """Build a ToolContext + REAL StagingArea bound to *session_id*."""
        staging = StagingArea(tmp_path)
        ctx = ToolContext(
            session_id=session_id,
            agent_id="test-agent",
            working_dir=str(tmp_path),
            staging_area=staging,
        )
        return ctx, staging

    def test_file_edit_success_populates_edit_log(self, tmp_path: Path):
        """A successful file_edit + commit MUST append a FileEditRecord with
        operation=='edit', matching pre_content, and verifiable hashes."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "edit_target.txt"
            pre_text = "alpha beta gamma\n"
            # Use write_bytes to bypass platform newline translation so the
            # on-disk content matches `pre_text` byte-for-byte regardless of
            # Windows / POSIX. The staging area reads raw bytes, so the
            # recorded pre_content will reflect whatever is actually on disk.
            target.write_bytes(pre_text.encode("utf-8"))

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)

            # Satisfy the prior-read gate.
            FileReadTool().execute({"path": str(target)}, ctx)

            edit_result = FileEditTool().execute(
                {"path": str(target), "old_str": "beta", "new_str": "BETA"},
                ctx,
            )
            assert edit_result.is_error is False

            # Commit. This is the moment the EditLog is supposed to populate.
            staging.commit()

            records = log.all_records_for_session(session_id)
            assert len(records) == 1
            record = records[0]

            assert record.session_id == session_id
            assert record.path == str(target.absolute())
            assert record.operation == "edit"
            assert record.is_create is False
            assert record.pre_content == pre_text
            assert record.pre_content_hash == compute_content_hash(pre_text)
            post_bytes = target.read_bytes()
            post_text = post_bytes.decode("utf-8")
            assert record.post_content_hash == compute_content_hash(post_text)
            # edit_id and timestamp shape sanity
            assert isinstance(record.edit_id, str) and len(record.edit_id) == 32
            assert "T" in record.timestamp_iso  # ISO-8601 marker
        finally:
            log.reset_session(session_id)

    def test_file_write_create_populates_edit_log_with_is_create_true(
        self, tmp_path: Path
    ):
        """A file_write that creates a brand-new file MUST record is_create=True
        with empty pre_content and the empty-string SHA-256 in pre_content_hash."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "brand_new.txt"
            assert not target.exists()

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)

            new_text = "freshly authored body\n"
            write_result = FileWriteTool().execute(
                {"path": str(target), "content": new_text}, ctx
            )
            assert write_result.is_error is False

            staging.commit()

            records = log.all_records_for_session(session_id)
            assert len(records) == 1
            record = records[0]

            assert record.operation == "write"
            assert record.is_create is True
            assert record.pre_content == ""
            assert record.pre_content_hash == compute_content_hash("")
            assert record.post_content_hash == compute_content_hash(new_text)
            assert record.path == str(target.absolute())
        finally:
            log.reset_session(session_id)

    def test_file_write_overwrite_populates_edit_log_with_is_create_false(
        self, tmp_path: Path
    ):
        """A file_write that overwrites an existing file MUST record
        is_create=False and capture the prior on-disk content as pre_content."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "exists_first.txt"
            prior_text = "preexisting body\n"
            # Bypass platform newline translation -- on-disk bytes must match
            # `prior_text` exactly so the recorded pre_content compares equal.
            target.write_bytes(prior_text.encode("utf-8"))

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)

            # Satisfy the read-before-overwrite gate.
            FileReadTool().execute({"path": str(target)}, ctx)

            replacement = "fully replaced body\n"
            write_result = FileWriteTool().execute(
                {"path": str(target), "content": replacement}, ctx
            )
            assert write_result.is_error is False

            staging.commit()

            records = log.all_records_for_session(session_id)
            assert len(records) == 1
            record = records[0]

            assert record.operation == "write"
            assert record.is_create is False
            assert record.pre_content == prior_text
            assert record.pre_content_hash == compute_content_hash(prior_text)
            assert record.post_content_hash == compute_content_hash(replacement)
        finally:
            log.reset_session(session_id)

    def test_file_edit_failure_no_log_record_created(self, tmp_path: Path):
        """When file_edit fails (old_str not present), no FileEditRecord
        is created -- the file did not mutate."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "untouched.txt"
            target.write_text("only this content\n", encoding="utf-8")

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)
            FileReadTool().execute({"path": str(target)}, ctx)

            edit_result = FileEditTool().execute(
                {
                    "path": str(target),
                    "old_str": "string-that-does-not-appear",
                    "new_str": "irrelevant",
                },
                ctx,
            )
            assert edit_result.is_error is True

            # Commit on an empty staging area is a no-op; even if commit runs
            # it must produce no records since no op was staged.
            staging.commit()

            records = log.all_records_for_session(session_id)
            assert records == []
        finally:
            log.reset_session(session_id)

    def test_pre_content_hash_matches_pre_content(self, tmp_path: Path):
        """The recorded pre_content_hash MUST equal compute_content_hash(pre_content)."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "hash_check.txt"
            pre_text = "lines\nof\ncontent\n"
            target.write_bytes(pre_text.encode("utf-8"))

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)
            FileReadTool().execute({"path": str(target)}, ctx)

            FileEditTool().execute(
                {"path": str(target), "old_str": "lines", "new_str": "rows"},
                ctx,
            )
            staging.commit()

            records = log.all_records_for_session(session_id)
            assert len(records) == 1
            record = records[0]
            assert record.pre_content_hash == compute_content_hash(record.pre_content)
        finally:
            log.reset_session(session_id)

    def test_post_content_hash_matches_disk_after_commit(self, tmp_path: Path):
        """The recorded post_content_hash MUST equal the SHA-256 of the
        on-disk file content immediately after commit lands."""
        session_id = self._fresh_session_id()
        log = get_default_edit_log()
        try:
            target = tmp_path / "post_disk.txt"
            target.write_bytes(b"first version\n")

            ctx, staging = self._make_real_staging_ctx(tmp_path, session_id)
            FileReadTool().execute({"path": str(target)}, ctx)

            FileWriteTool().execute(
                {"path": str(target), "content": "second version\n"}, ctx
            )
            staging.commit()

            records = log.all_records_for_session(session_id)
            assert len(records) == 1
            record = records[0]

            # Read raw bytes to bypass platform newline translation; the
            # registry's stored hash is over the UTF-8 encoding of the
            # exact on-disk byte sequence.
            on_disk_after = target.read_bytes().decode("utf-8")
            assert record.post_content_hash == compute_content_hash(on_disk_after)
        finally:
            log.reset_session(session_id)
