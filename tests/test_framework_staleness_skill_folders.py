"""tools/framework_staleness_check.py after the skills became <name>/SKILL.md folders.

Checks 1-5 on a tmp skills root and tmp rulebooks: the matrix row regex accepts the bare
name, the folder path and the old flat path; skills are the folders (a loose .md and a
dot-folder are not); composes-with and version read SKILL.md; the CLAUDE.md-dependent checks
skip ONLY when CLAUDE.md is absent AND the checkout is a worktree (.git is a file).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import framework_staleness_check as F  # noqa: E402

SKIP = "skipped: no CLAUDE.md (worktree)"


def _skill(skills: Path, name: str, extra: str = "") -> None:
    (skills / name).mkdir(parents=True)
    (skills / name / "SKILL.md").write_text(
        "---\nname: %s\ndescription: x\n%s---\n\nBody.\n" % (name, extra), encoding="utf-8")


@pytest.fixture
def rig(tmp_path, monkeypatch):
    skills = tmp_path / "BUNDLED-SKILLS"
    for name in ("universal-a", "universal-b", "universal-c", "universal-getting-started"):
        _skill(skills, name)
    (skills / ".claude-plugin").mkdir()
    (skills / "universal-loose.md").write_text("---\nname: universal-loose\n---\n")
    rows = ("- **universal-a** -- bare name\n"
            "- **BUNDLED-SKILLS/universal-b/SKILL.md** -- folder path\n"
            "- **BUNDLED-SKILLS/universal-c.md** -- old flat path\n")
    claude, pinpals = tmp_path / "CLAUDE.md", tmp_path / "pinpals.md"
    claude.write_text("<!-- CORE-SYNC: 2026-10-22 r57 -->\n" + rows
                      + "Provider capability table last reviewed: 2099-01-01\n")
    pinpals.write_text("<!-- CORE-SYNC: 2026-10-22 r57 -->\n" + rows)
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(F, "ROOT", tmp_path)
    monkeypatch.setattr(F, "SKILLS", skills)
    monkeypatch.setattr(F, "CLAUDE_MD", claude)
    monkeypatch.setattr(F, "PINPALS", pinpals)
    monkeypatch.setattr(F, "CLAUDE_ONLY_ROWS", set())
    monkeypatch.setattr(F, "findings", [])
    monkeypatch.setattr(F, "notes", [])
    return tmp_path


def test_all_three_row_forms_match_folder_skills(rig):
    F.check_matrix_sync()
    assert F.findings == []


def test_a_folder_without_a_row_is_a_finding_and_a_loose_file_is_not_a_skill(rig):
    _skill(rig / "BUNDLED-SKILLS", "universal-d")
    F.check_matrix_sync()
    assert F.findings == [
        "[matrix] CLAUDE.md: skill 'universal-d' has NO trigger row",
        "[matrix] pinpals.md: skill 'universal-d' has NO trigger row",
    ]
    assert "universal-loose" not in F.skill_names()


def test_a_row_without_a_folder_is_a_finding(rig):
    (rig / "BUNDLED-SKILLS" / "universal-c" / "SKILL.md").unlink()
    F.check_matrix_sync()
    assert "[matrix] pinpals.md: row 'universal-c' has NO skill file on disk" in F.findings


def test_composes_with_reads_skill_md_and_names_the_folder(rig):
    _skill(rig / "BUNDLED-SKILLS", "universal-e",
           "metadata:\n  composes-with: \"universal-a, universal-gone\"\n")
    F.check_composes_with()
    assert len(F.findings) == 1 and "universal-e" in F.findings[0] and "universal-gone" in F.findings[0]


# ---------------------------------------------------------------- dead skill names (check 3)
# A name that is a key of skills_migrate's RETIRED or RENAMES tables and has no folder is a
# [dead-skill-name] finding; any other universal-* name without a folder is an
# [unknown-skill-name] note (report only). Every .md and .json under a skill folder is read.

@pytest.fixture
def gone(monkeypatch):
    monkeypatch.setattr(F, "RETIRED", {"universal-gone": "universal-a"})
    monkeypatch.setattr(F, "RENAMED", {"universal-old": "universal-b"})


def _write(rig, rel, text):
    path = rig / "BUNDLED-SKILLS" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _dead(F_):
    return [f for f in F_.findings if f.startswith("[dead-skill-name]")]


def _unknown(F_):
    return [n for n in F_.notes if n.startswith("[unknown-skill-name]")]


def test_dead_name_in_a_skill_body_is_a_finding(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nSee universal-gone first.\n")
    F.check_composes_with()
    assert _dead(F) == ["[dead-skill-name] universal-a: 'universal-gone'"]


def test_dead_name_in_a_reference_is_a_finding(rig, gone):
    _write(rig, "universal-b/references/more.md", "Read universal-gone when sizing.\n")
    F.check_composes_with()
    assert _dead(F) == ["[dead-skill-name] universal-b: 'universal-gone'"]


def test_one_finding_per_folder_and_name_however_often_it_appears(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nuniversal-gone, universal-gone.\n")
    _write(rig, "universal-a/references/r.md", "universal-gone\n")
    F.check_composes_with()
    assert _dead(F) == ["[dead-skill-name] universal-a: 'universal-gone'"]


def test_renamed_old_name_is_a_dead_finding_too(rig, gone):
    _write(rig, "universal-b/evals/triggers.json", '[{"query": "use universal-old"}]\n')
    F.check_composes_with()
    assert _dead(F) == ["[dead-skill-name] universal-b: 'universal-old'"]


def test_live_name_is_not_reported(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nPairs with universal-b.\n")
    F.check_composes_with()
    assert _dead(F) == [] and _unknown(F) == []


def test_a_retired_key_that_has_a_folder_again_is_not_dead(rig, gone):
    _skill(rig / "BUNDLED-SKILLS", "universal-gone")
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nSee universal-gone.\n")
    F.check_composes_with()
    assert _dead(F) == []


def test_unknown_name_is_a_note_with_file_and_line_never_a_finding(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nline\nSee universal-nowhere.\n")
    F.check_composes_with()
    assert F.findings == []
    assert _unknown(F) == ["[unknown-skill-name] universal-a/SKILL.md:6: 'universal-nowhere'"]


def test_longer_word_is_reported_as_itself_not_the_shorter_name(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nSee universal-gone-x and universal-a-x.\n")
    F.check_composes_with()
    assert _dead(F) == []
    assert [n.split(": ", 1)[1] for n in _unknown(F)] == ["'universal-gone-x'", "'universal-a-x'"]


def test_a_name_inside_a_longer_word_on_the_left_is_not_a_skill_name(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nThe non-universal-gone path.\n")
    F.check_composes_with()
    assert _dead(F) == [] and _unknown(F) == []


def test_name_broken_across_a_line_wrap_is_unknown_not_guessed(rig, gone):
    _write(rig, "universal-a/SKILL.md", "---\nname: universal-a\n---\n\nSee universal-gone-\nthing.\n")
    F.check_composes_with()
    assert _dead(F) == []
    assert [n.split(": ", 1)[1] for n in _unknown(F)] == ["'universal-gone-'"]


def test_only_md_and_json_are_read(rig, gone):
    _write(rig, "universal-a/scripts/tool.py", "# universal-gone\n")
    _write(rig, "universal-a/evals/files/input.txt", "universal-gone\n")
    F.check_composes_with()
    assert _dead(F) == []


def test_pycache_and_workspace_folders_are_skipped(rig, gone):
    _write(rig, "universal-a/__pycache__/x.md", "universal-gone\n")
    _write(rig, "universal-a/run-workspace/x.json", '"universal-gone"\n')
    F.check_composes_with()
    assert _dead(F) == []


def test_undecodable_bytes_do_not_stop_the_scan(rig, gone):
    path = rig / "BUNDLED-SKILLS" / "universal-a" / "references" / "bin.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe junk universal-gone\n")
    F.check_composes_with()
    assert _dead(F) == ["[dead-skill-name] universal-a: 'universal-gone'"]


def test_dead_tables_are_the_migrations():
    import skills_migrate as M
    assert F.RETIRED == M.RETIRED and F.RENAMED == M.RENAMES


def test_version_check_reads_skill_md(rig):
    path = rig / "BUNDLED-SKILLS" / "universal-a" / "SKILL.md"
    path.write_text(path.read_text() + "*Skill version: 1.1*\n*- **v1.2 (2026)** x\n")
    F.check_version_vs_changelog()
    assert len(F.findings) == 1 and "universal-a" in F.findings[0]


# ---------------------------------------------------------------- the CLAUDE.md guard

def _worktree_without_claude(rig):
    F.CLAUDE_MD.unlink()
    (rig / ".git").rmdir()
    (rig / ".git").write_text("gitdir: elsewhere\n")


def test_worktree_without_claude_md_skips_its_three_checks(rig):
    _worktree_without_claude(rig)
    F.check_matrix_sync()
    F.check_core_sync_stamps()
    F.check_sec14_review_age()
    assert F.findings == []
    assert sum(SKIP in n for n in F.notes) == 3


def test_worktree_skip_still_checks_the_pinpals_side(rig):
    _worktree_without_claude(rig)
    _skill(rig / "BUNDLED-SKILLS", "universal-d")
    F.check_matrix_sync()
    assert F.findings == ["[matrix] pinpals.md: skill 'universal-d' has NO trigger row"]


def test_main_tree_without_claude_md_is_a_finding_not_a_skip(rig):
    F.CLAUDE_MD.unlink()                      # .git is still a directory: the main tree
    F.check_core_sync_stamps()
    F.check_sec14_review_age()
    assert not any(SKIP in n for n in F.notes)
    assert len(F.findings) == 2


def test_present_claude_md_is_evaluated_even_in_a_worktree(rig):
    (rig / ".git").rmdir()
    (rig / ".git").write_text("gitdir: elsewhere\n")
    F.PINPALS.write_text("<!-- CORE-SYNC: 2026-01-01 r1 -->\n")
    F.check_core_sync_stamps()
    assert len(F.findings) == 1 and "diverge" in F.findings[0]


# ---------------------------------------------------------------- the live carve-outs

def test_carve_outs_name_live_skill_folders():
    live = {p.parent.name for p in (ROOT / "BUNDLED-SKILLS").glob("*/SKILL.md")}
    assert F.NO_ROW_BY_DESIGN <= live
    assert F.CLAUDE_ONLY_ROWS <= live
