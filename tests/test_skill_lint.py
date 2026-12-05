"""tools/skill_lint.py -- every rule in both polarities, on fixtures; one read-only live guard.

Every rule test runs on fixtures. The exceptions are the last two tests,
test_live_bundled_skills_lint_clean and test_live_loop_skills_lint_clean_strict: read-only guards
that the real BUNDLED-SKILLS/ and tools/cc-relay/skills/ lint clean at this head (they never
write there).

Static fixtures: tests/fixtures/skills/lint/good (one clean root that exercises every rule's
passing side) and tests/fixtures/skills/lint/bad/<case> (one root per failing case; each must
raise EXACTLY its own rule, so a fixture cannot pass by tripping a neighbour). Boundary cases
(64-char name, 1024-char description, 500 lines, 5,000 tokens), CRLF and the allow-list are
built in tmp_path so their sizes are exact.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import skill_lint as L  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "skills" / "lint"
GOOD = FIX / "good"
BAD = FIX / "bad"
LINT = ROOT / "tools" / "skill_lint.py"

OK_DESC = "Checks a fixture thing. Use when a fixture needs checking."


def _rules(root: Path, strict: bool = False, level: str = "ERROR") -> set[str]:
    rep = L.lint_root(root, strict=strict)
    return {f.rule for f in rep.findings if f.level == level}


def _skill(root: Path, folder: str, *, name: str | None = None, desc: str | None = OK_DESC,
           extra: str = "", body: str = "# T\n\nBody.\n", newline: str = "\n") -> Path:
    name = folder if name is None else name
    text = "---\nname: %s\n" % name
    if desc is not None:
        text += "description: %s\n" % desc
    text += extra + "---\n\n" + body
    path = root / folder / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return path


# --------------------------------------------------------------------------- failing side

BAD_CASES = [
    ("folder-name", "folder-name"),
    ("name-upper", "name-format"),
    ("name-double-hyphen", "name-format"),
    ("name-edge-hyphen", "name-format"),
    ("name-missing", "name-format"),
    ("name-reserved-claude", "name-reserved"),
    ("name-reserved-anthropic", "name-reserved"),
    ("description-missing", "description"),
    ("description-xml", "description-xml"),
    ("frontmatter-keys", "frontmatter-keys"),
    ("metadata-number", "metadata-strings"),
    ("metadata-list", "metadata-strings"),
    # skills-product-a decision 2: only the two extension blocks may hold a mapping, and must
    ("metadata-nested-other", "metadata-strings"),
    ("metadata-pinpals-string", "metadata-strings"),
    ("frontmatter-none", "frontmatter"),
    ("frontmatter-yaml", "frontmatter"),
    ("link-missing", "link-missing"),
    ("link-depth", "link-depth"),
    ("link-absolute", "link-absolute"),
    ("link-backslash", "link-backslash"),
    ("security-pipe-skill", "security-pipe-shell"),
    ("security-pipe-script", "security-pipe-shell"),
    ("security-pipe-ps", "security-pipe-shell"),
    ("security-invoke-expression", "security-pipe-shell"),
    # decision 1 (skills-shape-fix): one fixture per install form PIPE_SHELL names
    ("security-pipe-bash-c", "security-pipe-shell"),
    ("security-pipe-sh-c", "security-pipe-shell"),
    ("security-pipe-zsh-c", "security-pipe-shell"),
    ("security-pipe-procsub", "security-pipe-shell"),
    ("security-pipe-iex-iwr", "security-pipe-shell"),
    ("security-pipe-iex-webclient", "security-pipe-shell"),
    ("security-pipe-sudo-flags", "security-pipe-shell"),
    ("security-pipe-tee", "security-pipe-shell"),
    ("security-prompt-py", "security-prompt"),
    ("security-prompt-ps", "security-prompt"),
    ("security-prompt-sh", "security-prompt"),
    # decision 2 / fold 6: one fixture per stdin form PROMPT_CALLS / PROMPT_COMMANDS name
    ("security-prompt-read-bare", "security-prompt"),
    ("security-prompt-pause", "security-prompt"),
    ("security-prompt-stdin-py", "security-prompt"),
    ("security-prompt-host-ui", "security-prompt"),
    ("security-prompt-console", "security-prompt"),
    ("allowed-tools-unused", "allowed-tools-unused"),
    ("not-a-skill", "not-a-skill"),
]


@pytest.mark.parametrize("case,rule", BAD_CASES, ids=[c for c, _ in BAD_CASES])
def test_bad_fixture_raises_exactly_its_rule(case, rule):
    assert _rules(BAD / case) == {rule}


@pytest.mark.parametrize("case,rule", BAD_CASES, ids=[c for c, _ in BAD_CASES])
def test_bad_fixture_exits_one_from_the_cli(case, rule):
    proc = subprocess.run([sys.executable, str(LINT), "--root", str(BAD / case)],
                          capture_output=True, text=True)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if (": %s: " % rule) in ln]
    assert lines, proc.stdout
    # one line per finding: <path>: <rule>: <detail>
    path, got_rule, detail = lines[0].split(": ", 2)
    assert got_rule == rule and detail.strip() and path


def test_every_rule_has_a_failing_fixture():
    covered = {rule for _, rule in BAD_CASES}
    dynamic = {"lines", "body-tokens", "allow-stale", "allow-file", "no-skills", "script-binary"}
    assert covered | dynamic == set(L.RULES)


# --------------------------------------------------------------------------- passing side

def test_good_root_is_clean_and_exits_zero():
    rep = L.lint_root(GOOD)
    assert rep.findings == []
    assert rep.skills == 3
    proc = subprocess.run([sys.executable, str(LINT), "--root", str(GOOD), "--strict"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("rule", sorted(L.RULES))
def test_good_root_passes_each_rule(rule):
    assert rule not in _rules(GOOD) | _rules(GOOD, strict=True)


def test_dot_folders_and_loose_files_are_skipped():
    # good/ carries .claude-plugin/ (no SKILL.md) and README.md: neither is a skill nor a finding
    assert (GOOD / ".claude-plugin").is_dir() and (GOOD / "README.md").is_file()
    assert L.skill_dirs(GOOD) == [GOOD / "extension-skill", GOOD / "full-skill", GOOD / "plain-skill"]


def test_skill_folders_is_the_one_list_of_skills(tmp_path):
    assert L.skill_folders(GOOD) == [GOOD / "extension-skill", GOOD / "full-skill", GOOD / "plain-skill"]
    assert L.skill_folders(BAD / "not-a-skill") == [BAD / "not-a-skill" / "ok-skill"]
    assert L.skill_folders(tmp_path / "missing") == []
    (tmp_path / "dir-not-file" / "SKILL.md").mkdir(parents=True)   # a folder named SKILL.md
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "SKILL.md").write_text("x")
    _skill(tmp_path, "real")
    assert L.skill_folders(tmp_path) == [tmp_path / "real"]


def test_framework_staleness_lists_skills_through_the_lint(tmp_path, monkeypatch):
    import framework_staleness_check as F
    (tmp_path / "dir-not-file" / "SKILL.md").mkdir(parents=True)
    _skill(tmp_path, "real")
    monkeypatch.setattr(F, "SKILLS", tmp_path)
    assert F.skill_files() == [tmp_path / "real" / "SKILL.md"]
    assert F.skill_names() == {"real"}


def test_name_boundaries(tmp_path):
    _skill(tmp_path, "a" * 64)
    assert _rules(tmp_path) == set()
    _skill(tmp_path, "b" * 65)
    assert _rules(tmp_path) == {"name-format"}


def test_name_leading_hyphen_and_charset_each_fail(tmp_path):
    _skill(tmp_path / "lead", "-lead")
    _skill(tmp_path / "under", "has_underscore")
    assert _rules(tmp_path / "lead") == {"name-format"}
    assert _rules(tmp_path / "under") == {"name-format"}


def test_description_boundaries(tmp_path):
    _skill(tmp_path / "ok", "desc-ok", desc="d" * 1024)
    _skill(tmp_path / "long", "desc-long", desc="d" * 1025)
    _skill(tmp_path / "empty", "desc-empty", desc='""')
    assert _rules(tmp_path / "ok") == set()
    assert _rules(tmp_path / "long") == {"description"}
    assert _rules(tmp_path / "empty") == {"description"}


def test_arrow_and_spaced_less_than_are_not_xml_tags(tmp_path):
    _skill(tmp_path, "arrow", desc="Maps a -> b when a < b. Use when mapping.")
    assert _rules(tmp_path) == set()


def test_line_limit(tmp_path):
    head = 7  # 4 frontmatter lines + blank + title + blank, written by _skill
    _skill(tmp_path / "ok", "lines-ok", body="# T\n\n" + "x\n" * (500 - head))
    _skill(tmp_path / "over", "lines-over", body="# T\n\n" + "x\n" * (501 - head))
    assert L.count_lines((tmp_path / "ok" / "lines-ok" / "SKILL.md").read_text()) == 500
    assert _rules(tmp_path / "ok") == set()
    assert _rules(tmp_path / "over") == {"lines"}


def _sized(root: Path, folder: str, chars: int) -> None:
    # body = "\n" + "# T\n" + filler; tokens = chars // 4 of the body after the frontmatter
    filler = chars - len("\n# T\n")
    _skill(root, folder, body="# T\n" + "y" * filler)


def test_body_tokens_warn_strict_and_boundary(tmp_path):
    _sized(tmp_path / "ok", "tokens-ok", 5000 * 4)
    assert _rules(tmp_path / "ok") == set()
    assert _rules(tmp_path / "ok", level="WARN") == set()
    _sized(tmp_path / "big", "tokens-big", 5000 * 4 + 4)
    assert _rules(tmp_path / "big") == set()
    assert _rules(tmp_path / "big", level="WARN") == {"body-tokens"}
    assert _rules(tmp_path / "big", strict=True) == {"body-tokens"}
    proc = subprocess.run([sys.executable, str(LINT), "--root", str(tmp_path / "big")],
                          capture_output=True, text=True)
    assert proc.returncode == 0 and "body-tokens" in proc.stdout
    proc = subprocess.run([sys.executable, str(LINT), "--root", str(tmp_path / "big"), "--strict"],
                          capture_output=True, text=True)
    assert proc.returncode == 1


def test_allow_list_silences_an_oversized_skill_even_under_strict(tmp_path):
    _sized(tmp_path, "tokens-big", 5000 * 4 + 400)
    (tmp_path / L.ALLOW_FILE).write_text(json.dumps({"body-tokens": ["tokens-big"]}))
    assert L.lint_root(tmp_path, strict=True).findings == []


def test_allow_entry_whose_skill_is_no_longer_oversized_fails(tmp_path):
    _skill(tmp_path, "small")
    (tmp_path / L.ALLOW_FILE).write_text(json.dumps({"body-tokens": ["small"]}))
    assert _rules(tmp_path) == {"allow-stale"}


def test_allow_entry_for_a_missing_skill_fails(tmp_path):
    _skill(tmp_path, "small")
    (tmp_path / L.ALLOW_FILE).write_text(json.dumps({"body-tokens": ["gone"]}))
    assert _rules(tmp_path) == {"allow-stale"}


def test_empty_allow_file_is_no_allows(tmp_path):
    _skill(tmp_path, "small")
    (tmp_path / L.ALLOW_FILE).write_text("")
    assert L.lint_root(tmp_path).findings == []


@pytest.mark.parametrize("text", ["{not json", '["a list"]', '{"body-tokens": "one"}'])
def test_malformed_allow_file_fails(tmp_path, text):
    _skill(tmp_path, "small")
    (tmp_path / L.ALLOW_FILE).write_text(text)
    assert _rules(tmp_path) == {"allow-file"}


def test_crlf_skill_reads_the_same(tmp_path):
    _skill(tmp_path, "crlf-skill", extra='metadata:\n  version: "1.0"\n', newline="\r\n")
    assert b"\r\n" in (tmp_path / "crlf-skill" / "SKILL.md").read_bytes()
    assert L.lint_root(tmp_path).findings == []


def test_crlf_does_not_hide_a_bad_value(tmp_path):
    _skill(tmp_path, "crlf-bad", extra="metadata:\n  version: 1.0\n", newline="\r\n")
    assert _rules(tmp_path) == {"metadata-strings"}


def test_no_skills_at_all(tmp_path):
    assert _rules(tmp_path) == {"no-skills"}
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "README.md").write_text("x")
    assert _rules(tmp_path) == {"no-skills"}


def test_dot_relative_link_resolves(tmp_path):
    p = _skill(tmp_path, "dot-link", body="# L\n\n[g](./references/g.md) and `./assets/a.txt`\n")
    (p.parent / "references").mkdir()
    (p.parent / "references" / "g.md").write_text("g")
    (p.parent / "assets").mkdir()
    (p.parent / "assets" / "a.txt").write_text("a")
    assert _rules(tmp_path) == set()


def test_missing_evals_link_is_reported_and_a_present_one_resolves(tmp_path):
    p = _skill(tmp_path, "evals-link", body="# L\n\nCases: [x](evals/x.json) and `evals/y.json`.\n")
    rep = L.lint_root(tmp_path)
    assert sorted(f.detail for f in rep.findings if f.rule == "link-missing") == [
        "link 'evals/x.json' does not resolve", "link 'evals/y.json' does not resolve"]
    (p.parent / "evals").mkdir()
    (p.parent / "evals" / "x.json").write_text("{}")
    (p.parent / "evals" / "y.json").write_text("{}")
    assert L.lint_root(tmp_path).findings == []


def test_docstring_points_at_the_key_constant_instead_of_copying_it():
    rule_line = next(ln for ln in L.__doc__.splitlines() if ln.strip().startswith("frontmatter-keys"))
    assert "ALLOWED_KEYS" in rule_line and "compatibility" not in rule_line
    assert "evals" in L.LINK_DIRS


def test_link_anchor_and_web_links_are_not_local(tmp_path):
    p = _skill(tmp_path, "anchors", body=(
        "# L\n\n[g](references/g.md#part) [web](https://example.invalid/references/x.md)\n"))
    (p.parent / "references").mkdir()
    (p.parent / "references" / "g.md").write_text("g")
    assert _rules(tmp_path) == set()


def test_windows_absolute_link_is_absolute_and_backslashed(tmp_path):
    p = _skill(tmp_path, "win-link", body="# L\n\n[g](C:\\skills\\win-link\\references\\g.md)\n")
    (p.parent / "references").mkdir()
    (p.parent / "references" / "g.md").write_text("g")
    assert _rules(tmp_path) == {"link-absolute", "link-backslash"}


def test_allowed_tools_as_a_list_all_mentioned_passes(tmp_path):
    _skill(tmp_path, "tools-list", extra="allowed-tools:\n  - Bash(git status:*)\n  - Read\n",
           body="# T\n\nUse Bash for git and Read for files.\n")
    assert _rules(tmp_path) == set()


def test_allowed_tools_wrong_type_is_a_finding_not_a_crash(tmp_path):
    _skill(tmp_path, "tools-num", extra="allowed-tools: 7\n")
    assert _rules(tmp_path) == {"allowed-tools-unused"}


def test_metadata_must_be_a_mapping(tmp_path):
    _skill(tmp_path, "meta-str", extra="metadata: just text\n")
    assert _rules(tmp_path) == {"metadata-strings"}


def test_frontmatter_must_be_a_mapping(tmp_path):
    path = tmp_path / "fm-list" / "SKILL.md"
    path.parent.mkdir()
    path.write_text("---\n- a\n- b\n---\n\nBody.\n")
    assert _rules(tmp_path) == {"frontmatter"}


@pytest.mark.parametrize("line", [
    "curl -o out.txt https://example.invalid/data.txt",
    "curl -fsSL https://example.invalid/d.txt | tee d.txt | sort",
    "curl -fsSL https://example.invalid/d.txt | bash-completion-check",
    'bash -c "echo $(date)"',
    "bash <(cat local.sh)",
    "sudo -E bash ./local-setup.sh",
    "iex (Get-Content local.ps1)",
])
def test_pipe_shell_near_misses_do_not_match(line):
    assert not L.PIPE_SHELL.search(line)


@pytest.mark.parametrize("line,waits", [
    ("read answer", True),                      # bare read at the line start
    ("  read -r x", True),                      # indented, no redirect
    ("read -r x < input.txt", False),           # the redirect operand alone makes it safe
    ("while read -r l; do :; done < f", False), # not at the line start; redirected anyway
    ("echo read x", False),                     # the line-start operand alone makes it safe
    ("# read answer", False),                   # comment operand: each marker on its own
    ("// Console.ReadLine()", False),
    (":: pause", False),
    ("REM pause", False),
    ("rem input(", False),
    ("remember = input('x')", True),            # `rem` is a comment only as its own word
    ("pause", True),
    ("@pause", True),
    ("pause_seconds=2", False),
    ("pause = 3", False),
    ("if read -p 'go? ' a; then :; fi", True),  # read -p prompts anywhere on the line
    ("x = input('go? ')", True),
    ("line = sys.stdin.readline()", True),
    ("$l = $Host.UI.ReadLine()", True),
    ("var l = Console.ReadLine();", True),
    ("$a = Read-Host 'go?'", True),
])
def test_stdin_forms(line, waits):
    assert L.waits_for_input(line) is waits


def test_binary_script_is_skipped_and_named_not_failed(tmp_path):
    p = _skill(tmp_path, "bin-script")
    (p.parent / "scripts").mkdir()
    # a NUL in the first 1 KB, and bytes that WOULD trip both text rules if scanned
    (p.parent / "scripts" / "tool.bin").write_bytes(
        b"\x7fELF\x00\x01" + b"read answer\ncurl x | sh\n")
    rep = L.lint_root(tmp_path)
    assert [(f.rule, f.level) for f in rep.findings] == [("script-binary", "WARN")]
    assert "binary script, not scanned" in rep.findings[0].detail
    assert _rules(tmp_path, strict=True) == {"script-binary"}
    # a NUL past the first 1 KB is a text file: it is scanned
    (p.parent / "scripts" / "tool.bin").write_bytes(b"read answer\n" + b"x" * 1100 + b"\x00")
    assert _rules(tmp_path) == {"security-prompt"}


def test_skill_without_scripts_folder_skips_the_script_rules(tmp_path):
    _skill(tmp_path, "no-scripts", body="# T\n\nBody.\n")
    assert L.lint_root(tmp_path).findings == []


def test_prompt_in_skill_prose_is_not_a_script_prompt(tmp_path):
    _skill(tmp_path, "prose", body="# T\n\nA script must never call input( or Read-Host.\n")
    assert _rules(tmp_path) == set()


# --------------------------------------------------------------------------- the live folder

def test_live_bundled_skills_lint_clean():
    """The real BUNDLED-SKILLS/ at this head: no ERROR (WARNs are the allow-listed sizes)."""
    rep = L.lint_root(L.DEFAULT_ROOT)
    assert [f.line() for f in rep.findings if f.level == "ERROR"] == []
    assert rep.skills > 0 and rep.skills == len(L.skill_dirs(L.DEFAULT_ROOT))


# --------------------------------------------------------------------------- the extension blocks

def _reader_block_names() -> set[str]:
    """The metadata block names server/engine/skill_metadata.py dispatches on, read from its
    source: every `"<name>" in metadata_block` test inside parse_skill_metadata."""
    import ast
    src = (ROOT / "server" / "engine" / "skill_metadata.py").read_text(encoding="utf-8")
    func = next(n for n in ast.walk(ast.parse(src))
                if isinstance(n, ast.FunctionDef) and n.name == "parse_skill_metadata")
    names = set()
    for node in ast.walk(func):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant)
                and isinstance(node.left.value, str) and len(node.ops) == 1
                and isinstance(node.ops[0], ast.In)
                and isinstance(node.comparators[0], ast.Name)
                and node.comparators[0].id == "metadata_block"):
            names.add(node.left.value)
    return names


def test_extension_block_keys_are_exactly_the_readers_block_names():
    """ADR-072: the lint's one exception is closed by the app's own reader, so a block the
    reader adds or drops reddens here instead of drifting."""
    reader = _reader_block_names()
    assert reader, "found no `\"<name>\" in metadata_block` dispatch in skill_metadata.py"
    assert set(L.METADATA_BLOCK_KEYS) == reader


def test_extension_block_mapping_passes_and_each_misuse_fails(tmp_path):
    ok = "metadata:\n  pinpals:\n    emoji: \"x\"\n  openclaw:\n    requires: {bins: [gh]}\n"
    _skill(tmp_path / "a", "ok-ext", extra=ok)
    assert _rules(tmp_path / "a", strict=True) == set()
    # a mapping under any other key is still a finding
    _skill(tmp_path / "b", "other-map", extra="metadata:\n  extras:\n    emoji: \"x\"\n")
    assert _rules(tmp_path / "b") == {"metadata-strings"}
    # an extension block that is a string or a list is a finding (the reader would ignore it)
    for i, value in enumerate(('"x"', "[a, b]", "3")):
        root = tmp_path / ("c%d" % i)
        _skill(root, "bad-ext", extra="metadata:\n  openclaw: %s\n" % value)
        assert _rules(root) == {"metadata-strings"}, value


# --------------------------------------------------------------------------- the product folder

PRODUCT_ROOT = ROOT / "skills"
# ADR-155: the skills that still fail the standard. Job 10b (the tutorial split) makes the
# tutorial clean and MUST delete it here: the equality below fails the day it lints clean.
PRODUCT_PENDING = {"hyperrelay-tutorial"}


def test_live_product_skills_lint_clean_but_the_pending_set():
    rep = L.lint_root(PRODUCT_ROOT, strict=True)
    base = PRODUCT_ROOT.resolve()
    failing = {Path(f.path).resolve().relative_to(base).parts[0] for f in rep.findings}
    assert failing == PRODUCT_PENDING, [f.line() for f in rep.findings]
    assert rep.skills == len(L.skill_dirs(PRODUCT_ROOT)) >= 5


LOOP_ROOT = ROOT / "tools" / "cc-relay" / "skills"
LOOP_SKILLS = 12  # gp7a job 7: the eleven loop procedures moved to folders; a new one bumps this (agyseat: +1, enroll-an-antigravity-seat)


def test_live_loop_skills_lint_clean_strict():
    """The real tools/cc-relay/skills/ at this head: no finding even under --strict, exactly the
    eleven loop skills as folders, and lessons.md still a loose ledger the lint skips."""
    rep = L.lint_root(LOOP_ROOT, strict=True)
    assert [f.line() for f in rep.findings] == []
    assert rep.skills == LOOP_SKILLS == len(L.skill_dirs(LOOP_ROOT))
    assert (LOOP_ROOT / "lessons.md").is_file()
    assert not (LOOP_ROOT / "lessons").exists()
    assert [p.name for p in LOOP_ROOT.glob("*.md")] == ["lessons.md"]


# --------------------------------------------------------------------------- the game plan page skills
# gpskill-b (plan docs/PLANS/loop-cost-and-ops/2026-11-21-gpskill-the-game-plan-page-skills-and-
# their-rulebook.md, part b): the two page skills and their one rulebook hold to the authoring
# standard, their evals parse and cover the rules, and their trigger sets never claim one ask twice.

GP_ROOT = ROOT / "BUNDLED-SKILLS"
GP_PAGE, GP_KEEP = "universal-game-plan-page", "universal-game-plan-keeper"
GP_SKILLS = (GP_PAGE, GP_KEEP)
GP_RULEBOOK = GP_ROOT / GP_PAGE / "references" / "rulebook.md"


def _gp_docs():
    return [GP_ROOT / s / "SKILL.md" for s in GP_SKILLS] + [GP_RULEBOOK]


def _gp_frontmatter(skill):
    import yaml
    text = (GP_ROOT / skill / "SKILL.md").read_text(encoding="utf-8")
    return yaml.safe_load(text.split("---", 2)[1])


def test_gp_skills_lint_clean():
    """Both skills: no lint finding even under --strict, body under 500 lines, description under
    1024 characters, the one prefix every `pagekeep` command runs under, no section-number
    anchor, no live page link, and no bare clock time in the rulebook (K8)."""
    import re
    rep = L.lint_root(GP_ROOT, strict=True)
    mine = [f.line() for f in rep.findings
            if any(s in Path(f.path).parts for s in GP_SKILLS)]
    assert mine == []
    for skill in GP_SKILLS:
        md = (GP_ROOT / skill / "SKILL.md").read_text(encoding="utf-8")
        assert len(md.splitlines()) < 500, skill
        assert len(_gp_frontmatter(skill)["description"]) <= 1024, skill
        assert "py tools/cc-relay/relay.py pagekeep" in md, skill
    for doc in _gp_docs():
        text = doc.read_text(encoding="utf-8")
        assert not re.search(r"\b(rulebook )?section \d", text, re.I), doc
    for skill in GP_SKILLS:
        for path in (GP_ROOT / skill).rglob("*"):
            if path.is_file():
                links = re.findall(r"claude\.ai/artifact/([A-Za-z0-9]+)",
                                   path.read_text(encoding="utf-8"))
                assert all(x.startswith("EXAMPLE") for x in links), (path, links)
    assert not re.search(r"\b\d{1,2}:\d{2}\b", GP_RULEBOOK.read_text(encoding="utf-8"))


@pytest.mark.parametrize("skill", GP_SKILLS)
def test_skill_evals_parse(skill):
    """Each eval file parses in the standard's shape, each trigger set is 10 and 10, and the
    output evals carry one case per rule they are meant to prove (a case id opens `rN-`)."""
    evals = json.loads((GP_ROOT / skill / "evals" / "evals.json").read_text(encoding="utf-8"))
    assert evals["skill_name"] == skill
    ids = []
    for case in evals["evals"]:
        assert {"id", "prompt", "expected_output", "files", "assertions"} <= set(case), case
        assert case["assertions"] and all(isinstance(a, str) and a for a in case["assertions"])
        ids.append(case["id"])
    assert len(ids) == len(set(ids))
    trig = json.loads((GP_ROOT / skill / "evals" / "triggers.json").read_text(encoding="utf-8"))
    assert all(set(q) == {"query", "should_trigger"} for q in trig)
    assert sum(q["should_trigger"] is True for q in trig) == 10
    assert sum(q["should_trigger"] is False for q in trig) == 10
    rules = {i.split("-", 1)[0] for i in ids if i[:1] == "r" and i[1:2].isdigit()}
    want = {GP_PAGE: {"r5", "r6", "r10"}, GP_KEEP: {"r1", "r2", "r3", "r4", "r5", "r7", "r8"}}
    assert want[skill] <= rules, (skill, sorted(rules))


def test_gp_triggers_disjoint():
    """No ask loads both skills: a query one set says should load is never a should-load query
    of the other, and the asks that belong to the keeper (republish, add a job mid-plan) are the
    page skill's negatives."""
    def load(skill):
        return json.loads((GP_ROOT / skill / "evals" / "triggers.json").read_text(encoding="utf-8"))
    norm = lambda q: " ".join(q.lower().split())
    page, keep = load(GP_PAGE), load(GP_KEEP)
    page_yes = {norm(q["query"]) for q in page if q["should_trigger"]}
    keep_yes = {norm(q["query"]) for q in keep if q["should_trigger"]}
    assert page_yes & keep_yes == set()
    page_no = {norm(q["query"]) for q in page if not q["should_trigger"]}
    assert any("publish the updated" in q for q in page_no)
    assert any("add job" in q for q in page_no)
