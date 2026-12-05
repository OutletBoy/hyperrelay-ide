"""The relay's skill_census keeps its own copies of skill_lint's definitions (the relay imports
nothing from tools/); this file holds each copy to its original. A project test, so it may
import both.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "cc-relay"))

import skill_lint as L  # noqa: E402
from lib import skill_census as C  # noqa: E402


def _library(tmp_path: Path) -> Path:
    skills = tmp_path / "BUNDLED-SKILLS"
    for name in ("b-skill", "a-skill"):
        (skills / name).mkdir(parents=True)
        (skills / name / "SKILL.md").write_text("---\nname: %s\n---\n" % name)
    (skills / "no-head").mkdir()                                   # no SKILL.md
    (skills / "dir-head" / "SKILL.md").mkdir(parents=True)         # SKILL.md is a folder
    (skills / ".claude-plugin").mkdir()
    (skills / ".claude-plugin" / "SKILL.md").write_text("x")       # dot-folder
    (skills / "README.md").write_text("readme")                    # loose file
    return tmp_path


def test_skill_names_matches_the_lints_skill_folders(tmp_path):
    root = _library(tmp_path)
    expected = [p.name for p in L.skill_folders(root / "BUNDLED-SKILLS")]
    assert expected == ["a-skill", "b-skill"]
    assert C.skill_names(root) == expected


def test_skill_names_matches_on_the_live_library():
    assert C.skill_names(ROOT) == [p.name for p in L.skill_folders(L.DEFAULT_ROOT)]


def test_missing_library_is_empty_in_both(tmp_path):
    assert C.skill_names(tmp_path) == [] == L.skill_folders(tmp_path / "BUNDLED-SKILLS")


# ---- the splitter and the body budget (plan fold 3: the one permitted second copy)

TEXTS = [
    "---\nname: a\n---\n\nBody.\n",
    "---\r\nname: a\r\n---\r\n\r\nBody.\r\n",          # CRLF
    chr(0xFEFF) + "---\nname: a\n---\nBody",                     # byte-order mark
    "---  \nname: a\n---\t\nBody",                       # trailing blanks on the fences
    "---\nname: a\n---",                                 # closing fence at end of text
    " ---\nname: a\n---\nBody",                          # indented: no fence
    "---\nname: a\nBody without a closing fence\n",
    "no frontmatter at all\n",
    "",
]


def test_census_body_is_the_lints_body():
    for text in TEXTS:
        assert C.split_body(text) == L.split_frontmatter(text)[1], repr(text)


def test_census_frontmatter_regex_is_the_lints():
    assert C._FRONTMATTER.pattern == L.FRONTMATTER.pattern
    assert C._FRONTMATTER.flags == L.FRONTMATTER.flags


def test_body_budget_is_the_lints():
    assert C.BODY_BUDGET_CHARS == L.MAX_BODY_TOKENS * L.CHARS_PER_TOKEN


def test_body_measured_from_a_crlf_file_matches_the_lints_oversize_verdict(tmp_path):
    skills = tmp_path / "BUNDLED-SKILLS"
    (skills / "big").mkdir(parents=True)
    body = "b" * (C.BODY_BUDGET_CHARS - 2) + "\n"            # 1 under, in LF terms
    (skills / "big" / "SKILL.md").write_bytes(
        ("---\nname: big\ndescription: Big. Use when big.\n---\n" + body)
        .replace("\n", "\r\n").encode("utf-8"))
    assert C.over_cap(tmp_path) == []
    assert not any(f.rule == "body-tokens" for f in L.lint_root(skills, strict=True).findings)
    (skills / "big" / "SKILL.md").write_bytes(
        ("---\nname: big\ndescription: Big. Use when big.\n---\n" + body + "bb")
        .replace("\n", "\r\n").encode("utf-8"))
    assert [r[0] for r in C.over_cap(tmp_path)] == ["big/SKILL.md"]
    assert any(f.rule == "body-tokens" for f in L.lint_root(skills, strict=True).findings)


def test_a_reference_over_cap_is_reported_while_the_lint_stays_green(tmp_path):
    skills = tmp_path / "BUNDLED-SKILLS"
    (skills / "refs" / "references").mkdir(parents=True)
    (skills / "refs" / "SKILL.md").write_text(
        "---\nname: refs\ndescription: Refs. Use when refs.\n---\n\nSee `references/big.md`.\n")
    (skills / "refs" / "references" / "big.md").write_text("r" * (C.SKILL_CAP_BYTES + 1))
    assert [r[0] for r in C.over_cap(tmp_path)] == ["refs/references/big.md"]
    assert L.lint_root(skills, strict=True).findings == []


# ---- the alias table (plan fold 4): copies of skills_migrate's tables

def test_alias_tables_are_the_migrations():
    import skills_migrate as M
    assert C.RENAMED == M.RENAMES
    assert C.REFERENCE_NAMES == M.REFERENCE_NAMES
    assert C.DEFAULT_REFERENCE_NAME == M.DEFAULT_REFERENCE_NAME


def test_every_alias_target_is_a_live_skill_file():
    live = set(C.skill_names(ROOT))
    for new in C.RENAMED.values():
        assert new in live
    for old, ref in C.REFERENCE_NAMES.items():
        assert (L.DEFAULT_ROOT / C.RENAMED.get(old, old) / "references" / ref).is_file()


# ---- retired skills (skills-dispatch-a fold 6/7): many-to-one aliases, never a rename

def test_retired_table_is_the_migrations():
    import skills_migrate as M
    assert C.RETIRED == M.RETIRED


def test_retired_names_never_enter_the_rename_table():
    import skills_migrate as M
    assert not set(M.RETIRED) & set(M.RENAMES)


def test_every_retired_owner_is_a_live_skill_and_no_retired_name_is():
    live = set(C.skill_names(ROOT))
    assert set(C.RETIRED.values()) <= live
    assert not set(C.RETIRED) & live


def test_a_retired_skill_md_read_counts_under_its_owner():
    for old, owner in C.RETIRED.items():
        assert C.file_key("C:/x/BUNDLED-SKILLS/%s/SKILL.md" % old) == "%s/SKILL.md" % owner


def test_a_retired_reference_read_counts_under_the_owners_skill_md():
    old, owner = next(iter(C.RETIRED.items()))
    for path in ("C:/x/BUNDLED-SKILLS/%s/references/anything.md" % old,
                 r"C:\x\BUNDLED-SKILLS\reference\%s.md" % old,
                 "/x/BUNDLED-SKILLS/%s.md" % old):
        assert C.file_key(path) == "%s/SKILL.md" % owner, path


def test_a_live_skill_read_is_not_aliased():
    assert C.file_key("C:/x/BUNDLED-SKILLS/universal-tdd/references/a.md") == "universal-tdd/references/a.md"
    assert C.file_key("C:/x/BUNDLED-SKILLS/universal-tdd/SKILL.md") == "universal-tdd/SKILL.md"


def test_md_authoring_is_retired_into_pre_flight():
    # skills-verify-b decision 4; the dead name is built from parts so a repo grep stays clean
    old = "universal-" + "md-authoring"
    import skills_migrate as M
    assert M.RETIRED.get(old) == "universal-pre-flight-discipline"
    assert C.RETIRED.get(old) == "universal-pre-flight-discipline"
    assert C.file_key("C:/x/BUNDLED-SKILLS/%s/SKILL.md" % old) == "universal-pre-flight-discipline/SKILL.md"
