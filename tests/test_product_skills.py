"""The four product skills (skills/github, docker, postgres, memory) as the app itself sees them.

skills-product-a decision 6 (docs/PLANS/skills-upgrade/
2026-10-23-skills-product-a-four-product-skills-and-the-right-tools.md). Every check runs the real
skills/ folder through the app's own loader, metadata reader, eligibility reader, installer,
slash-command builder, stage-1 scanner and catalog builder, because those decide what a user
sees. Nothing here writes under skills/; the per-skill setting and the workspace override are
built in tmp_path.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.engine_rebuild import skill_loader as SL  # noqa: E402
from server.engine.skill_commands import build_skill_command_specs  # noqa: E402
from server.engine.skill_eligibility import EligibilityRequirements  # noqa: E402
from server.engine.skill_installer import get_install_options  # noqa: E402
from server.engine.skill_metadata import parse_skill_metadata  # noqa: E402
from server.engine.skill_scanner import Severity, scan_stage1  # noqa: E402

PRODUCT = ("docker", "github", "memory", "postgres")

# Decision 3: the closed verb list each ask-first rule must hold, one item per verb.
ASK_FIRST = {
    "github": ("repo create", "issue create", "issue close", "pr create", "pr checkout",
               "pr merge", "pr review"),
    "docker": ("stop", "rm", "rmi", "push", "compose down", "compose down -v", "system prune"),
    "postgres": ("UPDATE", "DELETE", "ALTER", "CREATE INDEX", "DROP", "TRUNCATE"),
}
# Decision 3: the command forms that would stall a chat, each a backticked item of that
# skill's rule, with the non-stalling form the rule gives instead (spec nit 4: a bare
# substring such as "psql" proved nothing).
NEVER_WAIT = {
    "github": {"gh run watch": ("gh run view <id>",)},
    "docker": {"docker logs -f": ("--tail",), "compose logs -f": ("--tail",),
               "exec -it": ("docker exec <container> <command>",)},
    "postgres": {"psql": ("-c \"...\"", "-w")},
}
ASK_HEADING = "## Ask the user first"
WAIT_HEADING = "## Never wait on a command"


@pytest.fixture(scope="module")
def bundled():
    return {s.id: s for s in SL.load_bundled_skills()}


def _frontmatter(skill):
    return SL.get_skill_frontmatter(skill.skill_dir)


def _section(body: str, heading: str) -> str:
    """The text under *heading* up to the next `## ` heading ('' when absent)."""
    start = body.find(heading + "\n")
    if start < 0:
        return ""
    rest = body[start + len(heading):]
    nxt = re.search(r"\n## ", rest)
    return rest[:nxt.start()] if nxt else rest


def _items(rule: str) -> set:
    """The rule's backticked items, each one command: `rm` and `rmi` are two members."""
    return set(re.findall(r"`([^`]+)`", rule))


def _covers(body: str, verbs) -> bool:
    items = _items(_section(body, ASK_HEADING))
    return all(v in items for v in verbs)


# --------------------------------------------------------------------------- (a) ids and names

def test_a_ids_are_exactly_the_shipped_set(bundled):
    assert set(bundled) == {"docker", "github", "hyperrelay-tutorial", "memory", "postgres"}


@pytest.mark.parametrize("skill_id", PRODUCT)
def test_a_name_equals_its_folder_id(bundled, skill_id):
    assert bundled[skill_id].name == skill_id
    assert bundled[skill_id].source == "bundled" and bundled[skill_id].version == "1.0"


# --------------------------------------------------------------------------- (b) eligibility

@pytest.mark.parametrize("skill_id,bins,any_bins", [
    ("github", ["gh"], []),
    ("docker", ["docker"], []),
    ("postgres", [], ["psql", "pgcli"]),
    ("memory", [], []),
])
def test_b_eligibility_requirements_unchanged(bundled, skill_id, bins, any_bins):
    req = EligibilityRequirements.from_metadata(_frontmatter(bundled[skill_id]))
    assert (req.bins, req.any_bins, req.env) == (bins, any_bins, [])


# --------------------------------------------------------------------------- (c) install options

@pytest.mark.parametrize("skill_id,expected", [
    ("github", [("brew", "gh"), ("winget", "GitHub.cli"), ("apt", "gh")]),
    ("docker", [("brew", "docker"), ("winget", "Docker.DockerDesktop")]),
    ("postgres", [("brew", "postgresql@16"), ("apt", "postgresql-client"),
                  ("winget", "PostgreSQL.PostgreSQL.16")]),
    ("memory", []),
])
def test_c_install_options_unchanged(bundled, skill_id, expected):
    meta = parse_skill_metadata(_frontmatter(bundled[skill_id]))
    assert [(o.kind, o.package) for o in get_install_options(meta)] == expected


@pytest.mark.parametrize("skill_id,emoji,always", [
    ("github", chr(0x1F419), False), ("docker", chr(0x1F433), False),
    ("postgres", chr(0x1F418), False), ("memory", chr(0x1F9E0), True),
])
def test_c_extension_values_moved_unchanged(bundled, skill_id, emoji, always):
    """Decision 1: emoji and always moved under metadata.pinpals, unchanged in value."""
    fm = _frontmatter(bundled[skill_id])
    assert set(fm) == {"name", "description", "metadata"}
    meta = parse_skill_metadata(fm)
    assert (meta.emoji, meta.always_active) == (emoji, always)


# --------------------------------------------------------------------------- (d) slash commands

def test_d_slash_commands_name_each_skill_once(bundled):
    names = [c.name for c in build_skill_command_specs(list(bundled.values()))]
    assert {"github", "docker", "postgres", "memory"} <= set(names)
    assert "postgresql" not in names
    assert len(names) == len(set(names))
    assert not [n for n in names if re.fullmatch(r"(github|docker|postgres|memory)_\d+", n)]


# --------------------------------------------------------------------------- (e) the scanner

@pytest.mark.parametrize("skill_id", PRODUCT)
def test_e_stage1_scanner_finds_nothing_critical(bundled, skill_id):
    findings = scan_stage1(bundled[skill_id].instructions).findings
    critical = [f for f in findings if f.severity == Severity.CRITICAL]
    assert critical == [], [(f.description, f.evidence) for f in critical]


# --------------------------------------------------------------------------- (f) ask first

@pytest.mark.parametrize("skill_id", sorted(ASK_FIRST))
def test_f_ask_first_rule_covers_its_closed_verb_list(bundled, skill_id):
    body = bundled[skill_id].instructions
    assert _covers(body, ASK_FIRST[skill_id]), _section(body, ASK_HEADING)


@pytest.mark.parametrize("skill_id", sorted(ASK_FIRST))
def test_f_ask_first_rule_comes_before_the_command_lists(bundled, skill_id):
    body = bundled[skill_id].instructions
    first_list = {"github": "## Common Operations", "docker": "## Container Management",
                  "postgres": "## Connecting"}[skill_id]
    assert 0 <= body.find(ASK_HEADING) < body.find(WAIT_HEADING) < body.find(first_list)


_NEGATIVES = [(s, v) for s in sorted(ASK_FIRST) for v in ASK_FIRST[s]]


@pytest.mark.parametrize("skill_id,verb", _NEGATIVES, ids=["%s:%s" % p for p in _NEGATIVES])
def test_f_each_verb_removed_from_the_rule_fails_the_check(bundled, skill_id, verb):
    body = bundled[skill_id].instructions
    rule = _section(body, ASK_HEADING)
    assert "`%s`" % verb in rule
    broken = body.replace(rule, rule.replace("`%s`" % verb, ""), 1)
    assert not _covers(broken, ASK_FIRST[skill_id])
    assert _covers(broken, [v for v in ASK_FIRST[skill_id] if v != verb])


def test_f_command_boundaries_hold_for_the_look_alike_verbs(bundled):
    """`rmi` never stands in for `rm`, nor `compose down -v` for `compose down`."""
    body = bundled["docker"].instructions
    for verb, twin in (("rm", "rmi"), ("compose down", "compose down -v")):
        rule = _section(body, ASK_HEADING)
        broken = body.replace(rule, rule.replace("`%s`" % verb, ""), 1)
        assert twin in _items(_section(broken, ASK_HEADING))
        assert verb not in _items(_section(broken, ASK_HEADING))
        assert not _covers(broken, [verb])


def test_f_a_missing_rule_fails_the_check():
    assert not _covers("# T\n\nNo rule here.\n", ["stop"])


@pytest.mark.parametrize("skill_id", sorted(NEVER_WAIT))
def test_never_wait_rule_names_each_stalling_form(bundled, skill_id):
    items = _items(_section(bundled[skill_id].instructions, WAIT_HEADING))
    for form, instead in NEVER_WAIT[skill_id].items():
        assert form in items, (skill_id, form)
        for safe in instead:
            assert safe in items, (skill_id, form, safe)


def test_never_wait_check_fails_when_the_safe_form_is_gone(bundled):
    body = bundled["postgres"].instructions.replace("`-w`", "w")
    assert "-w" not in _items(_section(body, WAIT_HEADING))


def test_postgres_counts_first_wraps_the_change_and_keeps_secrets_out(bundled):
    body = bundled["postgres"].instructions
    rule = _section(body, ASK_HEADING)
    for word in ("count", "BEGIN", "ROLLBACK", "COMMIT"):
        assert word in rule, word
    assert not re.search(r"postgresql://[^@\s\"]*:[^@\s\"]*@", body), "inline password"
    assert ".pgpass" in body and "PGPASSWORD" in body
    assert re.search(r"pg_stat_statements[^\n]*installed first", body)


def test_hang_forms_are_gone_from_the_command_lists(bundled):
    assert "gh run watch <id>`" not in bundled["github"].instructions
    docker = bundled["docker"].instructions
    assert "docker logs <container>`" not in docker and "logs -f`" not in docker.split(WAIT_HEADING)[0]
    assert "`docker exec -it" not in docker


# --------------------------------------------------------------------------- (g) memory

def test_g_memory_names_soul_write_and_the_no_save_fallback(bundled):
    skill = bundled["memory"]
    body = skill.instructions
    assert "soul_write" in skill.description and "soul_write" in body
    assert "`append`" in body and "`replace_section`" in body
    assert "`preferences`" in body and "`do_not_repeat`" in body
    assert re.search(r"Settings, under Agent identity", body)
    assert "Never say it was saved" in body
    assert "if a `memory_write` tool is offered, use it for durable memories" in body
    assert "Never store sensitive data" in body


def test_g_memory_says_approval_depends_on_the_mode(bundled):
    body = bundled["memory"].instructions.lower()
    assert "in modes that ask before edits, the user approves each save" in body
    assert ("in modes that run edits without asking, it saves at once, so tell the user what "
            "you saved") in body


def test_g_memory_recall_reads_the_saved_notes_section_by_its_real_heading(bundled):
    from server.engine_rebuild.section_builders import SAVED_NOTES_HEADING
    assert '"%s"' % SAVED_NOTES_HEADING in bundled["memory"].instructions


def test_g_memory_names_the_shortened_marker_the_prompt_really_shows(bundled):
    """CQ finding 1: the skill forbids replace_section on a section the prompt shows only
    in part, naming the marker by the words the builder really prints (one source)."""
    from server.engine_rebuild.section_builders import SECTION_SHORTENED, shortened_marker
    body = bundled["memory"].instructions
    marker = shortened_marker(3, 1)
    assert marker.startswith("(" + SECTION_SHORTENED + " -- ")
    named = '"(%s -- ...)"' % SECTION_SHORTENED
    assert named in body
    rule = next(p for p in body.split("\n") if named in p)
    assert "never `replace_section`" in rule
    assert "`append`" in rule and "ask the user first" in rule


# --------------------------------------------------------------------------- (h) catalog budget

def test_h_bundled_catalog_stays_under_its_budget_and_drops_no_skill(bundled):
    skills = list(bundled.values())
    catalog = SL.get_skill_catalog_for_injection(skills)
    assert len(catalog) <= SL.MAX_CATALOG_TOKENS * 4
    for skill in skills:
        assert 'name="%s"' % skill.name in catalog, skill.id


# --------------------------------------------------------------------------- (i) saved settings

def test_i_a_saved_setting_keyed_postgres_still_applies(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    assert SL.write_skill_config(str(project), "postgres", {"injection_mode": "inline"})
    skills = {s.id: s for s in SL.load_skills(str(project))}
    assert skills["postgres"].name == "postgres"
    assert skills["postgres"].injection_mode == "inline"
    # negative: the other skills keep the default, so the key is what applied it
    assert skills["docker"].injection_mode == "auto"


# --------------------------------------------------------------------------- the workspace override

def test_a_users_own_flat_format_github_still_wins(tmp_path):
    """Edge case: a user's .pinpals/skills/github/ in the old flat format beats the bundled one."""
    project = tmp_path / "project"
    skill_md = project / ".pinpals" / "skills" / "github" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text(
        "---\nname: GitHub\ndescription: My own GitHub helper\nversion: \"2.0\"\n"
        "requires:\n  bins:\n    - gh\n---\n\n# Mine\n\nUse gh.\n", encoding="utf-8")
    skills = {s.id: s for s in SL.load_skills(str(project))}
    mine = skills["github"]
    assert (mine.name, mine.origin, mine.version) == ("GitHub", "file", "2.0")
    req = EligibilityRequirements.from_metadata(SL.get_skill_frontmatter(mine.skill_dir))
    assert req.bins == ["gh"]
    assert skills["postgres"].origin == "bundled"
