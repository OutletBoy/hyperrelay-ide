"""gpskill: the two game plan page skills and their one rulebook.

The plan's Inputs table, each cell a test: every rule carries a check, the rulebook stays inside its
size, every command the skills name exists in the real `pagekeep` parser, each rule lives once (both
skills cite it, neither copies it), each of rules 1-5 has a task eval, and the trigger sets keep the
twins apart. Each structural check is proven both ways on a small fixture.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import pytest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "BUNDLED-SKILLS"
PAGE = SKILLS / "universal-game-plan-page"
KEEPER = SKILLS / "universal-game-plan-keeper"
RULEBOOK = PAGE / "references" / "rulebook.md"
KEEPER_CITE = "../universal-game-plan-page/references/rulebook.md"

RULE_HEAD = re.compile(r"^### (R\d+) -- (.+)$", re.M)
FIELDS = ("Rule:", "Why:", "Check:", "From:")
MAX_RULEBOOK_LINES = 500
MAX_RULEBOOK_TOKENS = 6000   # chars / 4, the lint's measure; past it the references split
MAX_SKILL_LINES = 150        # "keep each SKILL.md short"
CODE = re.compile(r"`([^`]+)`")
PK = re.compile(r"\bpagekeep\s+([a-z][a-z-]*)")
FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z-]*)")
RELAY = re.compile(r"\brelay\.py\s+([a-z][a-z-]*)")
# the relay commands besides `pagekeep` the skills may name (the rulebook's R16 pause hold); each is
# checked against the real command's --help, so a renamed command or flag still fails here
OTHER_RELAY = ("hold",)
CITE = re.compile(r"\bR(\d+)\b")


# --------------------------------------------------------------------------- readers

def parse_rules(text: str) -> dict:
    """{"R1": {"title", "Rule:", "Why:", "Check:", "From:"}} -- each field is the text from its
    label up to the next label or heading (wrapped lines joined)."""
    heads = list(RULE_HEAD.finditer(text))
    rules = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        nxt = re.search(r"^## ", text[m.end():end], re.M)
        body = text[m.end():m.end() + nxt.start()] if nxt else text[m.end():end]
        entry = {"title": m.group(2).strip()}
        label, buf = None, []
        for line in body.splitlines():
            hit = next((f for f in FIELDS if line.startswith(f)), None)
            if hit:
                if label:
                    entry[label] = " ".join(buf).strip()
                label, buf = hit, [line[len(hit):].strip()]
            elif label:
                buf.append(line.strip())
        if label:
            entry[label] = " ".join(buf).strip()
        if m.group(1) in rules:
            raise ValueError("rule %s is defined twice" % m.group(1))
        rules[m.group(1)] = entry
    return rules


def missing_fields(rules: dict) -> list:
    return sorted("%s %s" % (rid, f) for rid, r in rules.items() for f in FIELDS if not r.get(f))


def pagekeep_parser():
    """The real `pagekeep` subcommand, registered the way relay.py registers it."""
    sys.path.insert(0, str(ROOT / "tools" / "cc-relay"))
    from lib import pagekeep_commands as pc  # noqa: E402
    top = argparse.ArgumentParser()
    sub = top.add_subparsers(dest="cmd")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true")
    pc.register(sub, common)
    keep = sub.choices["pagekeep"]
    verbs = next(a.choices for a in keep._actions if a.dest == "pagekeep_cmd")
    flags = {o for a in keep._actions for o in a.option_strings}
    return set(verbs), flags


def named_commands(text: str):
    """Every `pagekeep <verb>` in the text, every --flag inside a code span that names pagekeep,
    and every `relay.py <sub>`."""
    verbs = PK.findall(text)
    # a code span may wrap across lines (a long command); [^`] reads through the line end
    flags = [f for span in CODE.findall(text) if "pagekeep" in span for f in FLAG.findall(span)]
    return verbs, flags, RELAY.findall(text)


@lru_cache(maxsize=None)
def relay_flags(sub: str):
    """The flags `relay.py <sub> --help` lists, or None when the command does not run."""
    got = subprocess.run([sys.executable, str(ROOT / "tools" / "cc-relay" / "relay.py"), sub, "--help"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    return set(FLAG.findall(got.stdout)) if got.returncode == 0 else None


def bad_commands(text: str, verbs: set, flags: set) -> list:
    v, f, r = named_commands(text)
    out = ["pagekeep %s" % x for x in v if x not in verbs]
    out += [x for x in f if x not in flags]
    for x in r:
        if x == "pagekeep":
            continue
        known = relay_flags(x) if x in OTHER_RELAY else None
        if known is None:
            out.append("relay.py %s" % x)
            continue
        spans = [s for s in CODE.findall(text) if re.search(r"\brelay\.py\s+%s\b" % x, s)]
        out += [g for s in spans for g in FLAG.findall(s) if g not in known]
    return out


def copied_rules(rules: dict, skill_text: str) -> list:
    """A rule whose own sentence (its first 60 characters, spacing folded) appears in a skill."""
    flat = " ".join(skill_text.split())
    return sorted(rid for rid, r in rules.items() if " ".join(r["Rule:"].split())[:60] in flat)


def cited(skill_text: str) -> set:
    return {"R%s" % n for n in CITE.findall(skill_text)}


def body(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1] if text.startswith("---\n") else text


def _evals(folder: Path) -> list:
    return json.loads((folder / "evals" / "evals.json").read_text(encoding="utf-8"))["evals"]


def _triggers(folder: Path) -> list:
    return json.loads((folder / "evals" / "triggers.json").read_text(encoding="utf-8"))


GOOD = """# x

## 5. The rules

### R1 -- A rule

Rule: a thing holds.
Why: it broke once.
Check: `pagekeep status` says "page current".
From: IDE first.

### R2 -- Another

Rule: another thing holds and
wraps onto a second line.
Why: it broke too.
Check: the look.
From: IDE first.

## 6. Today this is wrong
- R1: nothing.
"""


# --------------------------------------------------------------------------- the rules (S1)

def test_every_rule_has_a_check():
    rules = parse_rules(RULEBOOK.read_text(encoding="utf-8"))
    assert len(rules) >= 9, sorted(rules)
    assert missing_fields(rules) == []


def test_a_rule_with_no_check_is_refused():
    rules = parse_rules(GOOD.replace('Check: `pagekeep status` says "page current".\n', ""))
    assert missing_fields(rules) == ["R1 Check:"]


@pytest.mark.parametrize("field", FIELDS)
def test_each_missing_field_is_named(field):
    block = GOOD.split("### R2")[1]
    line = next(x for x in block.splitlines() if x.startswith(field))
    rules = parse_rules(GOOD.replace("### R2" + block, "### R2" + block.replace(line + "\n", "")))
    assert missing_fields(rules) == ["R2 " + field]


def test_the_good_fixture_parses_clean_and_joins_wrapped_lines():
    rules = parse_rules(GOOD)
    assert missing_fields(rules) == []
    assert rules["R2"]["Rule:"] == "another thing holds and wraps onto a second line."
    assert "Today" not in rules["R2"]["From:"]


def test_a_rule_defined_twice_is_refused():
    with pytest.raises(ValueError):
        parse_rules(GOOD + "\n### R1 -- Again\nRule: x\n")


def test_rules_are_numbered_from_one_without_gaps():
    rules = parse_rules(RULEBOOK.read_text(encoding="utf-8"))
    assert sorted(rules, key=lambda r: int(r[1:])) == ["R%d" % n for n in range(1, len(rules) + 1)]


def test_the_plans_nine_lessons_are_rules_one_to_nine():
    rules = parse_rules(RULEBOOK.read_text(encoding="utf-8"))
    words = {
        "R1": "republished", "R2": "what", "R3": "added", "R4": "stale", "R5": "version",
        "R6": "phone width", "R7": "asks", "R8": "one page", "R9": "plain english"}
    for rid, w in words.items():
        assert w in rules[rid]["title"].lower(), (rid, rules[rid]["title"])


def test_every_rule_says_which_game_plan_taught_it():
    text = RULEBOOK.read_text(encoding="utf-8")
    assert re.search(r"^Revised after: ", text, re.M)
    for rid, r in parse_rules(text).items():
        assert "IDE first" in r["From:"], rid


def test_rulebook_size():
    text = RULEBOOK.read_text(encoding="utf-8")
    lines = text.count("\n") + 1
    assert lines <= MAX_RULEBOOK_LINES, lines
    assert len(text) / 4 <= MAX_RULEBOOK_TOKENS, len(text) // 4
    if lines > 100:
        assert "\nContents\n" in text, "a reference over 100 lines opens with a contents list"


# pageplain C4: "Today this is wrong" says only what is still wrong. Each closed owed fix, by the
# words its bullet used: the part that closed it, or the fault it named.
CLOSED_OWED = ("pageplain-b", "\"Sliced\"", "hashes only the records",
               "does not yet open with the line", "no automatic check fails a card")


def wrong_today(text: str) -> list:
    """The bullets of section 6, wrapped lines joined."""
    part = text.split("## 6. Today this is wrong", 1)[-1]
    return [" ".join(b.split()) for b in re.split(r"\n(?=- )", part) if b.startswith("- ")]


def closed_owed(text: str) -> list:
    return [b for b in wrong_today(text) if any(c in b for c in CLOSED_OWED)]


def test_rulebook_no_closed_owed():
    assert closed_owed(RULEBOOK.read_text(encoding="utf-8")) == []
    fixture = "## 6. Today this is wrong\n\n- R7: the tab shows \"Sliced\".\n- R8: still open.\n"
    assert closed_owed(fixture) == ["- R7: the tab shows \"Sliced\"."]   # a closed one is seen


def test_rulebook_r4_next_part():
    # pagefaults-a fixed it: a job between parts reads parked, and status no longer flags it,
    # so its "Today this is wrong" line is gone and must not come back.
    r4 = [b for b in wrong_today(RULEBOOK.read_text(encoding="utf-8")) if b.startswith("- R4:")]
    assert r4 == [], r4


def test_each_skill_body_stays_short():
    for folder in (PAGE, KEEPER):
        n = (folder / "SKILL.md").read_text(encoding="utf-8").count("\n")
        assert n <= MAX_SKILL_LINES, (folder.name, n)


# --------------------------------------------------------------------------- the commands

def test_commands_exist():
    verbs, flags = pagekeep_parser()
    named = 0
    for path in (RULEBOOK, PAGE / "SKILL.md", KEEPER / "SKILL.md"):
        text = path.read_text(encoding="utf-8")
        v, f, _ = named_commands(text)
        named += len(v) + len(f)
        assert bad_commands(text, verbs, flags) == [], path.name
    assert named >= 20, "too few commands found; the reader is not reading the files"


@pytest.mark.parametrize("text, bad", [
    ("run `pagekeep republish --plan x`", ["pagekeep republish"]),
    ("run `pagekeep status --everything`", ["--everything"]),  # --all became real (pagetrue-b1)
    ("run `relay.py gppage --for-landing`", ["relay.py gppage"]),
    ("`pagekeep pushed --plan p --batch b\n--force`", ["--force"]),
    ("`relay.py hold --declare --forever`", ["--forever"]),
    ("run `relay.py drop --seat x`", ["relay.py drop"]),
])
def test_a_command_that_does_not_exist_is_refused(text, bad):
    verbs, flags = pagekeep_parser()
    assert bad_commands(text, verbs, flags) == bad


def test_real_commands_pass_the_same_reader():
    verbs, flags = pagekeep_parser()
    text = ("`pagekeep versions --plan p --set \"steps/j04=7\"` then `relay.py pagekeep status`; "
            "`pagekeep published --plan p --file t` and pagekeep draw")
    assert bad_commands(text, verbs, flags) == []


def test_the_parser_reader_sees_the_real_verbs():
    verbs, flags = pagekeep_parser()
    assert {"build", "status", "draw", "published", "pushed", "versions", "seen"} <= verbs
    assert {"--plan", "--batch", "--versions", "--set", "--file"} <= flags


# --------------------------------------------------------------------------- one rulebook, cited

def test_rules_live_once():
    rules = parse_rules(RULEBOOK.read_text(encoding="utf-8"))
    used = set()
    for folder in (PAGE, KEEPER):
        text = body(folder / "SKILL.md")
        assert copied_rules(rules, text) == [], folder.name
        c = cited(text)
        assert c and c <= set(rules), (folder.name, sorted(c - set(rules)))
        used |= c
    assert used == set(rules), "a rule no skill cites: %s" % sorted(set(rules) - used)


def test_a_copied_rule_is_found():
    rules = parse_rules(GOOD)
    assert copied_rules(rules, "Steps:\nanother thing holds   and\nwraps onto a second line.") == ["R2"]
    assert copied_rules(rules, "Apply R2 here.") == []


def test_a_citation_of_a_missing_rule_is_seen():
    assert cited("see R2 and R14") - set(parse_rules(GOOD)) == {"R14"}


def test_both_skills_point_at_the_one_rulebook():
    assert "`references/rulebook.md`" in body(PAGE / "SKILL.md")
    assert "`%s`" % KEEPER_CITE in body(KEEPER / "SKILL.md")
    assert (KEEPER / KEEPER_CITE).resolve() == RULEBOOK.resolve()
    assert not (KEEPER / "references").exists(), "the keeper keeps no second rulebook"


# --------------------------------------------------------------------------- the evals (S4)

def test_each_of_rules_one_to_five_has_a_task_eval():
    ids = [e["id"] for f in (PAGE, KEEPER) for e in _evals(f)]
    for n in range(1, 6):
        hits = [i for i in ids if i.startswith("r%d-" % n)]
        assert hits, "no task eval for R%d" % n
    for f in (PAGE, KEEPER):
        for e in _evals(f):
            assert len(e["assertions"]) >= 2, e["id"]
            assert set(e) == {"id", "prompt", "expected_output", "files", "assertions"}, e["id"]


def test_the_named_task_evals_exist():
    ids = {e["id"] for e in _evals(KEEPER)}
    assert {"r1-template-change-republished", "plain-words-on-page"} <= ids


def test_trigger_sets_are_full_both_ways():
    for f in (PAGE, KEEPER):
        q = _triggers(f)
        pos = sum(1 for x in q if x["should_trigger"])
        assert pos >= 6 and len(q) - pos >= 6, f.name
        assert all(set(x) == {"query", "should_trigger"} for x in q), f.name


def test_one_fires_the_twins_keep_apart():
    """Each skill's own asks are near-misses for the other (eval one_fires)."""
    page, keep = _triggers(PAGE), _triggers(KEEPER)
    page_pos = {x["query"] for x in page if x["should_trigger"]}
    keep_pos = {x["query"] for x in keep if x["should_trigger"]}
    keep_neg = {x["query"] for x in keep if not x["should_trigger"]}
    page_neg = {x["query"] for x in page if not x["should_trigger"]}
    assert len(page_pos & keep_neg) >= 3 and len(keep_pos & page_neg) >= 3
    assert not (page_pos & keep_pos), "one query cannot belong to both"


def test_keeper_fires_on_behind_and_make_or_keep_and_not_other_pages():
    keep = {x["query"]: x["should_trigger"] for x in _triggers(KEEPER)}
    page = {x["query"]: x["should_trigger"] for x in _triggers(PAGE)}
    behind = [q for q, t in keep.items() if t and "behind" in q and "universal" not in q]
    assert behind, "keeper_fires_on_behind: a page-behind notice that names no skill"
    assert any(t and q.startswith("page?") for q, t in keep.items())      # make_or_keep: one exists
    # make_or_keep, existence unknown: gpskill-b I6 swapped the page skill's spoon-fed "page?" query
    # for one that does not say whether the page exists; the skill's first step finds out.
    assert any(t and "link to our game plan page" in q for q, t in page.items())
    for qs in (keep, page):                                               # not_other_pages
        assert sum(1 for q, t in qs.items() if not t and "dashboard" in q) >= 1


def test_each_description_says_which_twin_it_is_not():
    for folder, twin in ((PAGE, "universal-game-plan-keeper"), (KEEPER, "universal-game-plan-page")):
        head = (folder / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[0]
        desc = next(x for x in head.splitlines() if x.startswith("description:"))
        assert "Not for" in desc and twin in desc, folder.name
