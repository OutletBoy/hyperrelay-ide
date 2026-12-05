"""The Agent Skills standard's own checker (skills-ref) runs beside our lint.

Every skill folder under each root in ROOTS (BUNDLED-SKILLS/ and the loop's
tools/cc-relay/skills/) must pass the standard maintainers' validator, so a
drift between our reading of the standard (tools/skill_lint.py) and theirs is caught by a test.

- One case per skill folder, in-process (skills_ref.validate) under pytest's own Python.
- One case runs the command form, `<python> -m skills_ref.cli validate <folder>`, both ways.
- Negative fixtures, one per rule the checker owns, each built under tmp_path and each breaking
  exactly one rule, prove the checker can go red.
- Parity: our lint also reports an ERROR on every negative fixture.
- A missing skills_ref is a FAILURE carrying the install line, never a skip: a skipped
  validator is a vacuous pass.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "BUNDLED-SKILLS"
LOOP_SKILLS = ROOT / "tools" / "cc-relay" / "skills"
ROOTS = {"bundled": SKILLS, "loop": LOOP_SKILLS}
sys.path.insert(0, str(ROOT / "tools"))

import skill_lint as L  # noqa: E402

PIN = "skills-ref==0.1.1"
INSTALL_LINE = "skills_ref is not importable: install it with `py -m pip install %s`" % PIN

try:
    import skills_ref as _skills_ref
except ImportError:  # handled by checker(): a failure, never a skip
    _skills_ref = None


_UNSET = object()


def checker(mod=_UNSET):
    """The skills_ref module, or a test FAILURE naming the install line."""
    mod = _skills_ref if mod is _UNSET else mod
    if mod is None:
        pytest.fail(INSTALL_LINE)
    return mod


def _folders(root: Path) -> list[Path]:
    return [p for p in sorted(root.iterdir())
            if p.is_dir() and not p.name.startswith(".") and (p / "SKILL.md").is_file()]


FOLDERS = [(key, p) for key, root in ROOTS.items() for p in _folders(root)]


# --------------------------------------------------------------------------- installed

def test_checker_is_installed():
    checker()


def test_a_missing_checker_fails_with_the_install_line_never_skips():
    with pytest.raises(pytest.fail.Exception) as info:
        checker(None)  # what the module-level import leaves when skills_ref is absent
    assert PIN in str(info.value)
    assert "pip install" in str(info.value)


def test_requirements_pin_the_checker():
    lines = [ln.split("#")[0].strip() for ln in
             (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
    assert PIN in lines


# --------------------------------------------------------------------------- every live skill

@pytest.mark.parametrize("key", sorted(ROOTS))
def test_the_folder_list_is_the_lints_list_and_not_empty(key):
    root = ROOTS[key]
    folders = _folders(root)
    assert folders, "no skill folders found under %s" % root
    assert [p.name for p in folders] == [p.name for p in L.skill_folders(root)]


@pytest.mark.parametrize("key,folder", FOLDERS, ids=["%s/%s" % (k, p.name) for k, p in FOLDERS])
def test_every_live_skill_passes_the_official_checker(key, folder):
    errors = checker().validate(folder)
    assert errors == [], "%s fails skills-ref:\n  - %s" % (folder.name, "\n  - ".join(errors))


def _cli(folder: Path) -> subprocess.CompletedProcess:
    checker()
    return subprocess.run([sys.executable, "-m", "skills_ref.cli", "validate", str(folder)],
                          capture_output=True, text=True, timeout=60)


# The product's skills (skills/, the ones a HyperRelay user's AI reads) are a further root. ADR-155:
# the tutorial is the one still failing; job 10b makes it pass and MUST delete it from this set,
# because test_the_product_pending_set_is_exactly_what_still_fails reddens the day it passes.
PRODUCT_SKILLS = ROOT / "skills"
PRODUCT_PENDING = {"hyperrelay-tutorial"}
PRODUCT_FOLDERS = [p for p in L.skill_folders(PRODUCT_SKILLS) if p.name not in PRODUCT_PENDING]


def test_the_product_folder_list_is_not_empty():
    assert {p.name for p in PRODUCT_FOLDERS} >= {"docker", "github", "memory", "postgres"}


@pytest.mark.parametrize("folder", PRODUCT_FOLDERS, ids=[p.name for p in PRODUCT_FOLDERS])
def test_every_product_skill_passes_the_official_checker(folder):
    errors = checker().validate(folder)
    assert errors == [], "%s fails skills-ref:\n  - %s" % (folder.name, "\n  - ".join(errors))


def test_the_product_pending_set_is_exactly_what_still_fails():
    failing = {p.name for p in L.skill_folders(PRODUCT_SKILLS) if checker().validate(p)}
    assert failing == PRODUCT_PENDING


@pytest.mark.parametrize("folder", [SKILLS / "universal-skill-authoring",
                                    LOOP_SKILLS / "craft-a-dispatch"], ids=["bundled", "loop"])
def test_the_command_form_passes_a_live_skill(folder):
    assert folder.is_dir(), folder
    run = _cli(folder)
    assert run.returncode == 0, run.stderr
    assert "Valid skill" in run.stdout


# --------------------------------------------------------------------------- negatives

GOOD_DESC = "Checks a fixture thing. Use when a fixture needs checking."

# ADR-072: one fixture per frontmatter rule the official checker owns that our lint also owns
# (uppercase name, consecutive hyphens, folder mismatch, missing description). Closed: these are
# the shared rules the plan names (skills-verify-b decision 5); body rules stay the lint's alone,
# and a rule added to either validator adds its row here in the same change.
# Each breaks EXACTLY one rule: the folder always equals the name except in the mismatch case,
# and that case differs by a whole lowercase word, never by case alone (a case-insensitive file
# system must not let one fixture trip two rules).
NEGATIVES = {
    # case id: (folder, frontmatter name, description, the one expected checker error fragment)
    "uppercase-name": ("Upper-name", "Upper-name", GOOD_DESC, "must be lowercase"),
    "consecutive-hyphens": ("bad--name", "bad--name", GOOD_DESC, "consecutive hyphens"),
    "folder-mismatch": ("apple-skill", "pear-skill", GOOD_DESC, "must match skill name"),
    "missing-description": ("no-desc", "no-desc", None, "Missing required field in frontmatter: description"),
}


def _broken(tmp_path: Path, case: str) -> Path:
    folder, name, desc, _ = NEGATIVES[case]
    text = "---\nname: %s\n" % name
    if desc is not None:
        text += "description: %s\n" % desc
    text += "---\n\n# Fixture\n\nBody.\n"
    path = tmp_path / "root" / folder / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path.parent


@pytest.mark.parametrize("case", sorted(NEGATIVES))
def test_negative_fixture_fails_the_checker_with_exactly_its_rule(tmp_path, case):
    folder = _broken(tmp_path, case)
    assert folder.name == NEGATIVES[case][0]  # the file system kept the folder name as written
    errors = checker().validate(folder)
    fragment = NEGATIVES[case][3]
    assert len(errors) == 1, "%s: expected one error, got %r" % (case, errors)
    assert fragment in errors[0], "%s: expected %r, got %r" % (case, fragment, errors)


def test_negative_fixture_fails_the_command_form_with_exit_one(tmp_path):
    folder = _broken(tmp_path, "consecutive-hyphens")
    run = _cli(folder)
    assert run.returncode == 1, run.stdout
    assert "consecutive hyphens" in run.stderr


def test_a_good_fixture_passes_so_the_negatives_are_not_vacuous(tmp_path):
    path = tmp_path / "root" / "good-skill" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: good-skill\ndescription: %s\n---\n\n# G\n\nBody.\n" % GOOD_DESC,
                    encoding="utf-8")
    assert checker().validate(path.parent) == []
    assert [f for f in L.lint_root(path.parent.parent).findings if f.level == "ERROR"] == []


# --------------------------------------------------------------------------- parity with our lint

@pytest.mark.parametrize("case", sorted(NEGATIVES))
def test_parity_our_lint_also_rejects_each_negative_fixture(tmp_path, case):
    folder = _broken(tmp_path, case)
    errors = [f for f in L.lint_root(folder.parent).findings if f.level == "ERROR"]
    assert errors, "%s: skills-ref rejects it but tools/skill_lint.py does not" % case
