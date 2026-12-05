"""check_worktree_storage: MASTER_PLAN storage rule 8, enforced over the trees
that are actually on disk.

WHY THIS IS A TEST AND NOT A VERIFICATION SCRIPT. The first proof of this gate
was written to `verification/`, which is gitignored (`.gitignore`), so it was
re-runnable on exactly one machine and absent from every clone -- a proof
nobody else can run is a sentence, not a gate. The playbook's rule is the other
way round: a rule a test can enforce becomes a test.

WHAT IT DISCRIMINATES. A check that reports nothing against the live repo
proves only that the live repo is currently clean, which it is -- the last
offending worktree (`hyperrelay-runnercommit`, 6 commits of real work sitting
inside OneDrive) was moved out in the same change that added the check. So each
case here builds a REAL git repository with a REAL worktree and varies ONLY the
path: same repo, same branch, same commit.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import framework_staleness_check as F  # noqa: E402


def _git(*args: str, cwd: Path) -> None:
    proc = subprocess.run(["git", *args], cwd=str(cwd),
                          capture_output=True, text=True)
    assert proc.returncode == 0, (
        "git %s failed in %s:\n%s%s" % (" ".join(args), cwd, proc.stdout, proc.stderr))


def _storage_findings(repo: Path) -> list[str]:
    """Run ONLY check 9 against `repo` and return what it appended.

    The module accumulates into shared lists, so both are cleared first and the
    result is filtered to this check's own prefix -- otherwise a future check
    appending to `findings` would silently pass or fail these assertions.
    """
    F.findings.clear()
    F.notes.clear()
    F.check_worktree_storage(repo)
    return [f for f in F.findings if f.startswith("[storage]")]


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git("init", "-q", "-b", "master", cwd=r)
    _git("-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-q", "--allow-empty", "-m", "base", cwd=r)
    yield r
    subprocess.run(["git", "worktree", "prune"], cwd=str(r),
                   capture_output=True, text=True)


def test_fires_on_a_worktree_inside_a_sync_root(repo: Path, tmp_path: Path) -> None:
    """A sync-root segment ANYWHERE in the path is the trigger, not just a drive root."""
    dirty = tmp_path / "OneDrive" / "Desktop" / "worker-tree"
    dirty.parent.mkdir(parents=True)
    _git("worktree", "add", "-q", str(dirty), "-b", "slice", cwd=repo)

    hits = _storage_findings(repo)
    assert len(hits) == 1, hits
    assert "onedrive" in hits[0].lower(), "the finding must name the root it matched"
    assert "git worktree move" in hits[0], (
        "a finding an operator cannot act on is noise; it must carry the fix")


def test_silent_once_the_same_worktree_moves_to_a_clean_path(
        repo: Path, tmp_path: Path) -> None:
    """The PATH is the whole discriminator -- same repo, branch and commit."""
    dirty = tmp_path / "OneDrive" / "Desktop" / "worker-tree"
    dirty.parent.mkdir(parents=True)
    _git("worktree", "add", "-q", str(dirty), "-b", "slice", cwd=repo)
    assert _storage_findings(repo), "precondition: it must fire before the move"

    clean = tmp_path / "dev" / "workers" / "worker-tree"
    clean.parent.mkdir(parents=True)
    _git("worktree", "move", str(dirty), str(clean), cwd=repo)

    assert _storage_findings(repo) == []


def test_the_main_tree_is_never_reported_even_inside_a_sync_root(
        repo: Path, tmp_path: Path) -> None:
    """HyperRelay's own checkout lives under OneDrive, legitimately.

    `_worktrees` excludes the main tree, so this holds structurally rather than
    by a special case. If it ever broke, the check would be permanently red on
    this machine and would therefore be ignored.
    """
    sync_main = tmp_path / "OneDrive" / "main-checkout"
    shutil.copytree(repo, sync_main)
    assert _storage_findings(sync_main) == []


def test_the_sync_root_literal_has_one_home(repo: Path) -> None:
    """ADR-072: the authoring gate and the on-disk gate share ONE literal.

    check_worktree_storage imports SYNC_ROOTS from dispatch_profile_lint rather
    than re-typing it. Re-typing is exactly how two gates come to disagree about
    what they are guarding.
    """
    sys.path.insert(0, str(ROOT / "tools"))
    import dispatch_profile_lint  # noqa: PLC0415 -- the coupling under test

    assert dispatch_profile_lint.SYNC_ROOTS, "an empty set of roots gates nothing"
    src = (ROOT / "tools" / "framework_staleness_check.py").read_text(encoding="utf-8")
    assert "from dispatch_profile_lint import SYNC_ROOTS" in src, (
        "check 9 must IMPORT the literal, not carry its own copy")
    assert "SYNC_ROOTS = " not in src, (
        "check 9 re-typed SYNC_ROOTS -- that is the drift ADR-072 forbids")


def test_check_9_actually_evaluates_and_reports(repo: Path, tmp_path: Path) -> None:
    """nightly-a group D: SYNC_ROOTS moved to lib/target_tree.py and check 9
    silently stopped running (its import failed into the 'did NOT evaluate'
    note). Its old home re-exports it, so the check runs and SAYS it ran."""
    import dispatch_profile_lint  # noqa: PLC0415
    sys.path.insert(0, str(ROOT / "tools" / "cc-relay"))
    from lib import target_tree  # noqa: PLC0415

    assert dispatch_profile_lint.SYNC_ROOTS is target_tree.SYNC_ROOTS, (
        "the lint re-exports the one literal; it never re-types it")
    clean = tmp_path / "clean-workers" / "slice"
    clean.parent.mkdir(parents=True)
    _git("worktree", "add", "-q", str(clean), "-b", "slice", cwd=repo)
    assert _storage_findings(repo) == []
    assert not any("did NOT evaluate" in n for n in F.notes), F.notes
    assert any(n.startswith("[storage] evaluated 1 worktree path(s)") for n in F.notes), F.notes


def test_a_failed_import_reports_instead_of_passing_quietly(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty denominator must never read as a clean result.

    This repo has already shipped gates that passed because they were measuring
    nothing, so the import failure path is asserted rather than assumed.
    """
    monkeypatch.setitem(sys.modules, "dispatch_profile_lint", None)
    F.findings.clear()
    F.notes.clear()
    F.check_worktree_storage(repo)

    assert [f for f in F.findings if f.startswith("[storage]")] == []
    assert any("did NOT evaluate" in n for n in F.notes), (
        "a check that could not run must say so: %r" % (F.notes,))
