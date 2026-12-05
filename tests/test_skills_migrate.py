"""tools/skills_migrate.py -- dry run, apply, re-apply, resume and the identical-body proof.

Every test runs on a tmp_path git repo seeded from tests/fixtures/skills/migrate/ (one file
rewritten to CRLF before the first commit, core.autocrlf off so its bytes are kept), never
on the live BUNDLED-SKILLS/. The fixture names a reserved-word skill; the tests pass their own
rename table so the real table stays the real tree's.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import skill_lint  # noqa: E402
import skills_migrate as M  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "skills" / "migrate"
TOOL = ROOT / "tools" / "skills_migrate.py"
RENAMES = {"universal-claude-helper": "universal-harness-helper"}
REF_NAMES = {"universal-head": "method.md"}
CRLF_FILE = "BUNDLED-SKILLS/universal-beta.md"
SOURCES = ["universal-alpha", "universal-beta", "universal-claude-helper", "universal-head"]


def _git(repo: Path, *args) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _seed_bytes(rel: str) -> bytes:
    """A fixture file's bytes as the tests seed them: LF, except CRLF_FILE in CRLF -- the same
    on any checkout, whatever core.autocrlf did to the fixture in the working tree."""
    data = (FIX / rel).read_bytes().replace(b"\r\n", b"\n")
    return data.replace(b"\n", b"\r\n") if rel == CRLF_FILE else data


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "tree"
    shutil.copytree(FIX, repo)
    for path in repo.rglob("*"):
        if path.is_file():
            path.write_bytes(_seed_bytes(path.relative_to(repo).as_posix()))
    _git(repo, "init", "-q")
    _git(repo, "config", "core.autocrlf", "false")
    _git(repo, "config", "user.email", "fixture@example.invalid")
    _git(repo, "config", "user.name", "fixture")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "seed")
    return repo


def _run(repo: Path, apply: bool):
    return M.run(repo, apply=apply, renames=RENAMES, ref_names=REF_NAMES)


def _before(stem: str) -> bytes:
    return _seed_bytes("BUNDLED-SKILLS/%s.md" % stem)


def _split(data: bytes):
    lines = data.splitlines(keepends=True)
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == b"---")
    return lines[:end + 1], lines[end + 1:]


def _rename(line: bytes) -> bytes:
    text, _ = M.apply_renames(line.decode("utf-8"), RENAMES)
    return text.encode("utf-8")


# ----------------------------------------------------------------------------- dry run

def test_dry_run_lists_every_move_and_changes_nothing(tmp_path):
    repo = _repo(tmp_path)
    code, lines = _run(repo, apply=False)
    assert code == 0
    moves = [ln for ln in lines if ln.startswith("move ")]
    assert len(moves) == 5
    assert "move BUNDLED-SKILLS/universal-claude-helper.md -> " \
           "BUNDLED-SKILLS/universal-harness-helper/SKILL.md" in moves
    assert "move BUNDLED-SKILLS/reference/universal-head.md -> " \
           "BUNDLED-SKILLS/universal-head/references/method.md" in moves
    assert any(ln.startswith("skip BUNDLED-SKILLS/README.md") for ln in lines)
    assert lines[-1].startswith("dry run: 5 move(s)")
    assert _git(repo, "status", "--porcelain") == ""


def test_cli_refuses_a_tree_whose_output_fails_the_lint(tmp_path):
    """The CLI runs the REAL rename table, which does not know the fixture's reserved-word
    skill: the lint post-check refuses before anything moves."""
    repo = _repo(tmp_path)
    cli = [sys.executable, str(TOOL), "--root", str(repo)]
    for extra in ([], ["--apply"]):
        proc = subprocess.run(cli + extra, capture_output=True, text=True)
        assert proc.returncode == 1, proc.stdout
        assert "refused: the planned output fails skill_lint" in proc.stdout
        assert "universal-claude-helper/SKILL.md: name-reserved:" in proc.stdout
    assert _git(repo, "status", "--porcelain") == ""


def test_cli_dry_run_is_the_default_and_apply_twice_says_nothing_to_do(tmp_path):
    repo = _repo(tmp_path)
    _git(repo, "rm", "-q", "BUNDLED-SKILLS/universal-claude-helper.md")   # see the test above
    _git(repo, "commit", "-qm", "no reserved-word skill")
    cli = [sys.executable, str(TOOL), "--root", str(repo)]
    dry = subprocess.run(cli, capture_output=True, text=True)
    assert dry.returncode == 0 and "dry run:" in dry.stdout
    assert _git(repo, "status", "--porcelain") == ""
    first = subprocess.run(cli + ["--apply"], capture_output=True, text=True)
    assert first.returncode == 0 and "applied:" in first.stdout, first.stdout
    second = subprocess.run(cli + ["--apply"], capture_output=True, text=True)
    assert second.returncode == 0, second.stdout
    assert "nothing to do" in second.stdout
    assert "move " not in second.stdout


# ----------------------------------------------------------------------------- apply

def test_apply_renames_44_style_and_git_sees_renames(tmp_path):
    repo = _repo(tmp_path)
    code, lines = _run(repo, apply=True)
    assert code == 0, lines
    skills = repo / "BUNDLED-SKILLS"
    for name in ["universal-alpha", "universal-beta", "universal-harness-helper", "universal-head"]:
        assert (skills / name / "SKILL.md").is_file()
    assert (skills / "universal-head" / "references" / "method.md").is_file()
    assert not (skills / "reference").exists(), "the emptied reference/ folder must be gone"
    assert (skills / "README.md").is_file()
    assert not list(skills.glob("universal-*.md"))
    _git(repo, "add", "-A")
    status = _git(repo, "diff", "--cached", "-M", "--name-status").splitlines()
    assert len([s for s in status if s.startswith("R")]) == 5, status
    assert [s for s in status if not s.startswith("R")] == ["M	docs/RUNBOOK.md"], status


def test_second_apply_is_a_no_op(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "moved")
    code, lines = _run(repo, apply=True)
    assert code == 0 and lines[-1].startswith("nothing to do")
    assert _git(repo, "status", "--porcelain") == ""


def test_moved_tree_passes_the_lint(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    rep = skill_lint.lint_root(repo / "BUNDLED-SKILLS")
    assert [f.line() for f in rep.findings if f.level == "ERROR"] == []
    assert rep.skills == 4


# ----------------------------------------------------------------------------- the bytes

@pytest.mark.parametrize("stem", SOURCES)
def test_body_is_byte_identical_except_pointers_and_renames(tmp_path, stem):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    after = (repo / "BUNDLED-SKILLS" / RENAMES.get(stem, stem) / "SKILL.md").read_bytes()
    before = _before(stem)
    b_fm, b_body = _split(before)
    a_fm, a_body = _split(after)
    assert len(a_body) == len(b_body)
    changed = [i for i, (b, a) in enumerate(zip(b_body, a_body)) if _rename(b) != a]
    if stem == "universal-head":
        assert len(changed) == 1
        assert a_body[changed[0]] == b"`references/method.md`, moved byte-for-byte.\n"
    else:
        assert changed == []
    # frontmatter: each line is identical, renamed, or the same value now quoted
    assert len(a_fm) == len(b_fm)
    for b, a in zip(b_fm, a_fm):
        if _rename(b) == a:
            continue
        key, raw = b.decode().rstrip("\r\n").split(": ", 1)
        assert a.decode().rstrip("\r\n").startswith(key + ': "')
        assert yaml.safe_load(a.decode().strip())[key.strip()] == raw


def test_reference_half_changes_only_its_back_pointer(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    before = _seed_bytes("BUNDLED-SKILLS/reference/universal-head.md").split(b"\n")
    after = (repo / "BUNDLED-SKILLS" / "universal-head" / "references" / "method.md") \
        .read_bytes().split(b"\n")
    diff = [i for i, (b, a) in enumerate(zip(before, after)) if b != a]
    assert len(before) == len(after) and diff == [2]
    assert after[2] == b"The head is `../SKILL.md`; read it first."


def test_crlf_is_kept(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    data = (repo / "BUNDLED-SKILLS" / "universal-beta" / "SKILL.md").read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n")
    assert b'description: "Beta governs three things: the first, the second, and a colon."\r\n' in data


def test_values_are_quoted_only_when_they_do_not_read_back(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    alpha = (repo / "BUNDLED-SKILLS" / "universal-alpha" / "SKILL.md").read_text()
    assert '  version: "1.0"\n' in alpha
    assert '  authored: "2026-06-10"\n' in alpha
    assert "  revised: 2026-09-26 (a string already)\n" in alpha        # already a string
    assert '  note: "already quoted, left alone"\n' in alpha            # untouched
    beta = (repo / "BUNDLED-SKILLS" / "universal-beta" / "SKILL.md").read_bytes()
    assert b'  note: "plain text with a # hash that YAML would cut"\r\n' in beta
    helper = (repo / "BUNDLED-SKILLS" / "universal-harness-helper" / "SKILL.md").read_text()
    assert "  version: 2.3.1\n" in helper                               # reads back as str
    assert "name: universal-harness-helper\n" in helper


def test_readers_are_repointed(tmp_path):
    repo = _repo(tmp_path)
    assert _run(repo, apply=True)[0] == 0
    text = (repo / "docs" / "RUNBOOK.md").read_text()
    assert "`BUNDLED-SKILLS/universal-alpha/SKILL.md`" in text
    assert "`universal-beta/SKILL.md`" in text
    assert "BUNDLED-SKILLS/universal-*/SKILL.md" in text
    assert "BUNDLED-SKILLS/universal-head/references/method.md" in text
    assert "`BUNDLED-SKILLS/universal-head/SKILL.md`" in text            # already new: untouched
    assert "Renamed: universal-harness-helper." in text


# ----------------------------------------------------------------------------- refusals + resume

def test_name_that_is_not_the_stem_refuses_before_any_move(tmp_path):
    repo = _repo(tmp_path)
    bad = repo / "BUNDLED-SKILLS" / "universal-zeta.md"
    bad.write_text("---\nname: universal-other\ndescription: Mismatch.\n---\n\nBody.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "mismatch")
    code, lines = _run(repo, apply=True)
    assert code == 1 and "universal-zeta.md: name 'universal-other'" in lines[0]
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "BUNDLED-SKILLS" / "universal-alpha.md").is_file()


def test_unparseable_frontmatter_beyond_repair_refuses(tmp_path):
    repo = _repo(tmp_path)
    bad = repo / "BUNDLED-SKILLS" / "universal-zeta.md"
    bad.write_text("---\nname: universal-zeta\nmetadata: [unclosed\n---\n\nBody.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "broken")
    code, lines = _run(repo, apply=True)
    assert code == 1 and "universal-zeta.md" in lines[0]
    assert _git(repo, "status", "--porcelain") == ""


def test_flat_and_folder_both_present_refuses(tmp_path):
    repo = _repo(tmp_path)
    clash = repo / "BUNDLED-SKILLS" / "universal-alpha" / "SKILL.md"
    clash.parent.mkdir()
    clash.write_text("---\nname: universal-alpha\ndescription: Clash.\n---\n")
    code, lines = _run(repo, apply=True)
    assert code == 1 and "both exist" in lines[0]


def test_half_done_move_is_healed_by_running_again(tmp_path):
    repo = _repo(tmp_path)
    # a crash after one git mv and before its content edit
    (repo / "BUNDLED-SKILLS" / "universal-alpha").mkdir()
    _git(repo, "mv", "BUNDLED-SKILLS/universal-alpha.md", "BUNDLED-SKILLS/universal-alpha/SKILL.md")
    code, lines = _run(repo, apply=True)
    assert code == 0, lines
    assert "skip BUNDLED-SKILLS/universal-alpha (already a folder)" in lines
    assert not any(ln.startswith("move BUNDLED-SKILLS/universal-alpha.md") for ln in lines)
    alpha = (repo / "BUNDLED-SKILLS" / "universal-alpha" / "SKILL.md").read_text()
    assert '  version: "1.0"\n' in alpha and "universal-harness-helper" in alpha
    assert _run(repo, apply=True)[1][-1].startswith("nothing to do")


# ----------------------------------------------------------------------------- one splitter

def test_migrate_uses_the_lints_splitter_and_no_literal_bom():
    src = TOOL.read_text(encoding="utf-8")
    assert "_frontmatter_span" not in src and "skill_lint.split_frontmatter" in src
    assert chr(0xFEFF) not in src                       # the escape, never the pasted character


def test_indented_fence_is_rejected_by_both_tools_the_same_way(tmp_path):
    text = " ---\nname: universal-zeta\ndescription: Indented.\n---\n\nBody.\n"
    assert skill_lint.split_frontmatter(text)[0] is None
    with pytest.raises(M.MigrateError, match="no frontmatter"):
        M.parse_frontmatter(text)
    assert M.quote_frontmatter(text) == (text, 0)
    path = tmp_path / "universal-zeta" / "SKILL.md"
    path.parent.mkdir()
    path.write_text(text)
    assert {f.rule for f in skill_lint.lint_root(tmp_path).findings} == {"frontmatter"}


def test_crlf_skill_passes_the_lint_and_migrates_like_its_lf_twin(tmp_path):
    lf = ("---\nname: universal-zeta\ndescription: Zeta: a colon value.\nmetadata:\n"
          "  version: 1.0\n---\n\n# Z\n\nBody.\n")
    crlf = lf.replace("\n", "\r\n")
    fm_lf, body_lf, span_lf = skill_lint.split_frontmatter(lf)
    fm_crlf, body_crlf, span_crlf = skill_lint.split_frontmatter(crlf)
    assert fm_crlf is not None and span_crlf == span_lf == (1, 5)
    assert fm_crlf == fm_lf.replace("\n", "\r\n")
    assert body_crlf == body_lf.replace("\n", "\r\n")
    out_lf, n_lf = M.quote_frontmatter(lf)
    out_crlf, n_crlf = M.quote_frontmatter(crlf)
    assert n_lf == n_crlf == 2 and out_crlf == out_lf.replace("\n", "\r\n")
    for text in (out_lf, out_crlf):
        path = tmp_path / ("crlf" if "\r" in text else "lf") / "universal-zeta" / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode("utf-8"))
        assert skill_lint.lint_root(path.parent.parent).findings == []


def _add_bad_flat_skill(repo: Path) -> Path:
    """A flat skill migrate itself would move happily, whose OUTPUT the lint rejects."""
    bad = repo / "BUNDLED-SKILLS" / "universal-zeta.md"
    bad.write_text("---\nname: universal-zeta\n---\n\nNo description.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "zeta")
    return bad


@pytest.mark.parametrize("apply", [True, False])
def test_planned_output_failing_the_lint_refuses_before_any_move(tmp_path, apply):
    repo = _repo(tmp_path)
    _add_bad_flat_skill(repo)
    code, lines = _run(repo, apply=apply)
    assert code == 1, lines
    refusal = [ln for ln in lines if ln.startswith("refused:")]
    assert refusal and "lint" in refusal[0]
    assert any("BUNDLED-SKILLS/universal-zeta/SKILL.md: description:" in ln for ln in lines), lines
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "BUNDLED-SKILLS" / "universal-alpha.md").is_file()


def _folder_skill(repo: Path, name: str, text: str) -> None:
    path = repo / "BUNDLED-SKILLS" / name / "SKILL.md"
    path.parent.mkdir()
    path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", name)


def test_an_edited_folder_skill_is_linted_too(tmp_path):
    """The post-check covers folders the run EDITS, not only the ones it moves."""
    repo = _repo(tmp_path)
    _folder_skill(repo, "universal-eta", "---\nname: universal-eta\nmetadata:\n  v: 1.0\n---\n\nB.\n")
    code, lines = _run(repo, apply=True)
    assert code == 1 and any("universal-eta/SKILL.md: description:" in ln for ln in lines), lines
    assert _git(repo, "status", "--porcelain") == ""


def test_a_folder_the_run_does_not_write_is_not_its_problem(tmp_path):
    """Only written folders are linted: a pre-existing problem elsewhere is the lint's own job."""
    repo = _repo(tmp_path)
    _folder_skill(repo, "universal-eta", "---\nname: universal-eta\n---\n\nNo description.\n")
    code, lines = _run(repo, apply=True)
    assert code == 0 and lines[-1].startswith("applied: 5 move(s)"), lines


def test_a_run_after_a_refused_apply_still_sees_the_work(tmp_path):
    repo = _repo(tmp_path)
    bad = _add_bad_flat_skill(repo)
    assert _run(repo, apply=True)[0] == 1
    code, lines = _run(repo, apply=True)          # still broken: refused again, same moves listed
    assert code == 1 and len([ln for ln in lines if ln.startswith("move ")]) == 6
    bad.write_text("---\nname: universal-zeta\ndescription: Fixed. Use when testing.\n---\n\nB.\n")
    code, lines = _run(repo, apply=True)
    assert code == 0 and lines[-1].startswith("applied: 6 move(s)"), lines


def test_not_a_git_tree_refuses(tmp_path):
    (tmp_path / "BUNDLED-SKILLS").mkdir()
    code, lines = M.run(tmp_path, apply=True)
    assert code == 1 and "not a git work tree" in lines[0]


def test_missing_skills_folder_refuses(tmp_path):
    _git(tmp_path, "init", "-q")
    code, lines = M.run(tmp_path, apply=False)
    assert code == 1 and "not found" in lines[0]
