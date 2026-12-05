"""Tests for the extraction-directory check shipped with the clean-room skill.

The script (BUNDLED-SKILLS/universal-clean-room-ip-sanitization/scripts/check_extraction_dir.py)
answers one question before a release: is a directory of reference material kept out of the
repository? It must fail closed: exit 0 only when every check is proven, anything else non-zero
with its reason.

Every repo here is built under the system temp folder (tempfile.mkdtemp), never under the project.
GIT_CEILING_DIRECTORIES stops git walking up out of the temp root, so "outside a repo" is truly
outside; GIT_CONFIG_GLOBAL, HOME and XDG_CONFIG_HOME point into the temp root and the system config
is off, so the machine's own excludes can never change a result.

Each operand of the script's guard has its own negative test (named test_negative_...) that fails
when that operand alone is removed: the exact-0 exit of `check-ignore -q`, the empty `ls-files`, the
empty `ls-tree HEAD`, the rule's source being a file named .gitignore, the rule's line being in HEAD at the reported line, the
source having no uncommitted change, and the release listing.
"""
import sys

sys.dont_write_bytecode = True  # nothing may leave a __pycache__ under the skill

import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = (REPO / "BUNDLED-SKILLS" / "universal-clean-room-ip-sanitization" / "scripts"
          / "check_extraction_dir.py")


@pytest.fixture
def sandbox(monkeypatch):
    """A temp root with a sealed git environment; yields (root, env)."""
    root = Path(tempfile.mkdtemp(prefix="extract check "))  # a space on purpose
    home = root / "home"
    home.mkdir()
    gconf = home / "gitconfig"
    gconf.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n"
                     "[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("GIT_"):
            del env[key]
    env.update({
        "GIT_CEILING_DIRECTORIES": str(root),
        "GIT_CONFIG_GLOBAL": str(gconf),
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(home / "xdg"),
    })
    for key, value in env.items():
        if os.environ.get(key) != value:
            monkeypatch.setenv(key, value)
    for key in list(os.environ):
        if key.startswith("GIT_") and key not in env:
            monkeypatch.delenv(key)
    try:
        yield root, env
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _git(env, cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


def _repo(sandbox, gitignore="ext/\n", tracked_file=False, name="repo"):
    """A repo holding an `ext` directory with one file, `gitignore` committed at the root."""
    root, env = sandbox
    repo = root / name
    repo.mkdir()
    _git(env, repo, "init", "-q")
    (repo / "README").write_text("readme\n", encoding="utf-8")
    ext = repo / "ext"
    ext.mkdir()
    (ext / "notes.txt").write_text("reference notes\n", encoding="utf-8")
    paths = ["README"]
    if gitignore is not None:
        (repo / ".gitignore").write_text(gitignore, encoding="utf-8")
        paths.append(".gitignore")
    if tracked_file:
        paths.append("ext/notes.txt")
        _git(env, repo, "add", "-f", *paths)
    else:
        _git(env, repo, "add", *paths)
    _git(env, repo, "commit", "-q", "-m", "init")
    return repo


def _run(env, *args, cwd=None):
    proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    return proc, json.loads(proc.stdout) if proc.stdout.strip() else None


def _check(out, name):
    return next(c for c in out["checks"] if c["check"] == name)


# ------------------------------------------------------------------ the safe case

def test_ignored_dir_passes(sandbox):
    repo = _repo(sandbox)
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["safe"] is True
    assert out["path"] == "ext"
    assert all(c["ok"] for c in out["checks"])


def test_ignored_dir_in_a_subfolder_with_its_own_gitignore_passes(sandbox):
    root, env = sandbox
    repo = _repo(sandbox, gitignore="")
    sub = repo / "research"
    (sub / "ext").mkdir(parents=True)
    (sub / ".gitignore").write_text("/ext/\n", encoding="utf-8")
    _git(env, repo, "add", "research/.gitignore")
    _git(env, repo, "commit", "-q", "-m", "sub ignore")
    proc, out = _run(env, str(sub / "ext"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["path"] == "research/ext"
    assert "research/.gitignore" in _check(out, "rule-committed")["detail"]


def test_path_with_spaces_passes(sandbox):
    root, env = sandbox
    repo = _repo(sandbox, gitignore="/ref material/\n")
    (repo / "ref material").mkdir()
    proc, out = _run(env, str(repo / "ref material"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["path"] == "ref material"


def test_relative_path_and_backslash_separators_give_the_same_answer(sandbox):
    root, env = sandbox
    repo = _repo(sandbox, gitignore="/research/ext/\n")
    (repo / "research" / "ext").mkdir(parents=True)
    proc, out = _run(env, "research\\ext", cwd=repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out["path"] == "research/ext"


def test_release_listing_without_the_dir_passes(sandbox):
    repo = _repo(sandbox)
    listing = sandbox[0] / "listing.txt"
    listing.write_text("pkg-1.0/README\npkg-1.0/src/extra.py\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"), "--release-listing", str(listing))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _check(out, "not-in-release")["ok"] is True


def test_help_exits_zero():
    proc = subprocess.run([sys.executable, "-B", str(SCRIPT), "--help"], capture_output=True,
                          text=True, timeout=60)
    assert proc.returncode == 0
    assert "--release-listing" in proc.stdout


# ------------------------------------------------------------------ exposure: each check

def test_negative_not_ignored_dir_fails(sandbox):
    repo = _repo(sandbox, gitignore="other/\n")
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 1
    assert out["safe"] is False
    assert _check(out, "ignored")["ok"] is False


def test_negative_tracked_file_under_ignored_dir_fails(sandbox):
    # the ignore rule exists and check-ignore says "ignored", but a file was committed first
    repo = _repo(sandbox, tracked_file=True)
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "untracked")["ok"] is False
    assert "ext/notes.txt" in _check(out, "untracked")["detail"]


def test_negative_file_staged_under_ignored_dir_fails(sandbox):
    # force-added but not committed: in the index only, so only the ls-files half catches it
    root, env = sandbox
    repo = _repo(sandbox)
    _git(env, repo, "add", "-f", "ext/notes.txt")
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is True
    assert "in the index" in _check(out, "untracked")["detail"]


def test_negative_file_removed_from_index_but_still_in_head_fails(sandbox):
    # `git rm --cached` without a commit: the index is clean, HEAD still ships the file, so only
    # the ls-tree HEAD half catches it
    root, env = sandbox
    repo = _repo(sandbox, tracked_file=True)
    _git(env, repo, "rm", "-q", "--cached", "ext/notes.txt")
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is True
    assert "in HEAD" in _check(out, "untracked")["detail"]


def test_negative_check_ignore_fatal_exit_fails(sandbox, monkeypatch):
    # check-ignore -q exiting 128 (a broken run) is not "ignored", even when every other check
    # would pass: only an exact 0 counts
    repo = _repo(sandbox)
    spec = importlib.util.spec_from_file_location("check_extraction_dir_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    real = mod.run_git

    def broken(args, cwd, feed=None):
        if args[:3] == ["check-ignore", "-q", "--no-index"]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: simulated\n")
        return real(args, cwd, feed=feed)

    monkeypatch.setattr(mod, "run_git", broken)
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = mod.main([str(repo / "ext")])
    out = json.loads(buf.getvalue())
    assert code != 0
    assert out["safe"] is False
    assert _check(out, "ignored")["ok"] is False
    assert "128" in _check(out, "ignored")["detail"]
    assert all(c["ok"] for c in out["checks"] if c["check"] != "ignored")


def test_negative_outside_a_repo_fails(sandbox):
    root, env = sandbox
    plain = root / "plain" / "ext"
    plain.mkdir(parents=True)
    proc, out = _run(env, str(plain))
    assert proc.returncode == 2
    assert out["safe"] is False
    assert "repository" in out["reason"]


def test_negative_missing_directory_fails(sandbox):
    repo = _repo(sandbox)
    proc, out = _run(sandbox[1], str(repo / "no-such-dir"))
    assert proc.returncode == 2
    assert out["safe"] is False
    assert "does not exist" in out["reason"]


def test_negative_ignore_only_in_info_exclude_fails(sandbox):
    # protects this clone only; a fresh clone or a release built elsewhere ships the directory
    repo = _repo(sandbox, gitignore=None)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text("ext/\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False
    assert "exclude" in _check(out, "rule-committed")["detail"]


def test_negative_ignore_only_in_global_excludes_fails(sandbox):
    # a global excludes file named .gitignore in the home folder: the right name, the wrong place
    root, env = sandbox
    repo = _repo(sandbox, gitignore=None)
    gexcl = root / "home" / ".gitignore"
    gexcl.write_text("ext/\n", encoding="utf-8")
    with open(env["GIT_CONFIG_GLOBAL"], "a", encoding="utf-8") as fh:
        fh.write("[core]\n\texcludesFile = %s\n" % gexcl.as_posix())
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False


def test_negative_rule_from_a_committed_file_not_named_gitignore_fails(sandbox):
    # core.excludesFile pointed at a committed file: in HEAD, unchanged, but only this clone's
    # config reads it -- only the .gitignore name check catches this
    root, env = sandbox
    repo = _repo(sandbox, gitignore=None)
    (repo / "ignores.txt").write_text("ext/\n", encoding="utf-8")
    _git(env, repo, "add", "ignores.txt")
    _git(env, repo, "commit", "-q", "-m", "ignores")
    _git(env, repo, "config", "core.excludesFile", "ignores.txt")
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False
    assert ".gitignore" in _check(out, "rule-committed")["detail"]


def test_negative_rule_in_working_copy_not_committed_fails(sandbox):
    repo = _repo(sandbox, gitignore="other/\n")
    (repo / ".gitignore").write_text("other/\next/\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False


def test_negative_rule_staged_not_committed_fails(sandbox):
    root, env = sandbox
    repo = _repo(sandbox, gitignore="other/\n")
    (repo / ".gitignore").write_text("other/\next/\n", encoding="utf-8")
    _git(env, repo, "add", ".gitignore")
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False


def test_negative_rule_hidden_by_skip_worktree_fails(sandbox):
    # skip-worktree makes `git diff HEAD` quiet although the working copy differs: only the
    # "rule's line is in HEAD at the reported line" check catches this
    root, env = sandbox
    repo = _repo(sandbox, gitignore="other/\n")
    _git(env, repo, "update-index", "--skip-worktree", ".gitignore")
    (repo / ".gitignore").write_text("other/\next/\n", encoding="utf-8")
    proc, out = _run(env, str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False
    assert "HEAD" in _check(out, "rule-committed")["detail"]


def test_negative_committed_rule_with_uncommitted_edit_fails(sandbox):
    # the rule line is in HEAD at the same line, but the file has an uncommitted change: only the
    # "no uncommitted change" check catches this
    repo = _repo(sandbox, gitignore="ext/\n")
    (repo / ".gitignore").write_text("ext/\nscratch/\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"))
    assert proc.returncode == 1
    assert _check(out, "ignored")["ok"] is True
    assert _check(out, "rule-committed")["ok"] is False
    assert "uncommitted" in _check(out, "rule-committed")["detail"]


def test_negative_release_listing_naming_the_dir_fails(sandbox):
    repo = _repo(sandbox)
    listing = sandbox[0] / "listing.txt"
    listing.write_text("pkg-1.0/README\npkg-1.0/ext/notes.txt\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"), "--release-listing", str(listing))
    assert proc.returncode == 1
    assert all(c["ok"] for c in out["checks"] if c["check"] != "not-in-release")
    assert _check(out, "not-in-release")["ok"] is False


def test_negative_release_listing_with_windows_separators_fails(sandbox):
    repo = _repo(sandbox)
    listing = sandbox[0] / "listing.txt"
    listing.write_text("pkg-1.0\\README\npkg-1.0\\ext\\notes.txt\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"), "--release-listing", str(listing))
    assert proc.returncode == 1
    assert _check(out, "not-in-release")["ok"] is False


def test_release_listing_with_a_similar_name_is_not_a_match(sandbox):
    repo = _repo(sandbox)
    listing = sandbox[0] / "listing.txt"
    listing.write_text("pkg-1.0/text/readme\npkg-1.0/ext2/a\n", encoding="utf-8")
    proc, out = _run(sandbox[1], str(repo / "ext"), "--release-listing", str(listing))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_negative_unreadable_release_listing_fails(sandbox):
    repo = _repo(sandbox)
    proc, out = _run(sandbox[1], str(repo / "ext"), "--release-listing",
                     str(sandbox[0] / "missing.txt"))
    assert proc.returncode == 2
    assert out["safe"] is False


def test_script_leaves_no_bytecode_cache():
    assert not (SCRIPT.parent / "__pycache__").exists()
