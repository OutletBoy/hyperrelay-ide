"""The worker status vocabulary is one list: the escalation skill and the relay code that reads
handbacks must name the same codes.

Sources compared:
- the skill: the status-shaped first word of every level-3 heading in
  BUNDLED-SKILLS/universal-worker-escalation-calibration/SKILL.md (headings, never prose, so an
  example or a "never write X" sentence cannot fake or hide a code);
- the code: `lib/handback_schema.STATUS_WORDS` (the words a handback status line may carry) and
  `lib/replay_commands._WHY_STATUS` (the words a run's reason is mapped to).

Every code word must be a skill code. A skill code that is not in STATUS_WORDS must be on the
closed list below, with its reason.

Outside the set on purpose: `FAILED`. The relay envelope accepts it (envelope.HANDBACK_STATUSES),
but it is the runner's word for a run that died, never a status a worker chooses, so the skill
does not teach it and this test does not ask for it.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "cc-relay"))

from lib import handback_schema as schema  # noqa: E402
from lib import replay_commands as replay  # noqa: E402

SKILL = ROOT / "BUNDLED-SKILLS" / "universal-worker-escalation-calibration" / "SKILL.md"

# The closed list: skill codes the handback status line does not carry, each with its reason.
SKILL_ONLY_CODES = {
    # An interactive worker pauses and asks its controller; a headless worker cannot ask, so it
    # reports BLOCKED and names the missing context. The status line never carries it.
    "NEEDS_CONTEXT": "asked of a controller by a worker that can ask; headless runs say BLOCKED",
}

_HEADING = re.compile(r"^###\s+(\S+)", re.MULTILINE)
_CODE = re.compile(r"[A-Z]{2,}(?:_[A-Z]{2,})*")


def skill_codes(text: str) -> set[str]:
    """Status codes a skill declares: level-3 headings whose first word is wholly a code.

    The whole first word must match, so DONE_WITH_CONCERNS never counts as DONE.
    """
    return {word for word in _HEADING.findall(text) if _CODE.fullmatch(word)}


def code_words() -> set[str]:
    return set(schema.STATUS_WORDS) | {word for _said, word in replay._WHY_STATUS}


def parity_errors(codes: set[str]) -> list[str]:
    errors = ["code word %s is not a status heading in the skill" % w
              for w in sorted(code_words() - codes)]
    errors += ["skill code %s is neither in STATUS_WORDS nor on the closed list" % w
               for w in sorted(codes - set(schema.STATUS_WORDS) - set(SKILL_ONLY_CODES))]
    errors += ["closed-list code %s is now in STATUS_WORDS; drop it from the list" % w
               for w in sorted(set(SKILL_ONLY_CODES) & set(schema.STATUS_WORDS))]
    return errors


def _fixture(codes):
    lines = ["# Escalation", "", "## The four status codes", ""]
    for code in codes:
        lines += ["### %s -- meaning" % code, "", "Prose.", ""]
    lines += ["### Anti-pattern: the silent downgrade", "", "Never write DONE here.", ""]
    return "\n".join(lines)


FULL = ["DONE", "DONE_WITH_CONCERNS", "NEEDS_CONTEXT", "BLOCKED"]


def test_the_live_skill_matches_the_code():
    assert parity_errors(skill_codes(SKILL.read_text(encoding="utf-8"))) == []


def test_the_full_fixture_passes():
    assert parity_errors(skill_codes(_fixture(FULL))) == []


# One negative case per code word, DONE first: DONE is a prefix of DONE_WITH_CONCERNS, so a
# substring match would wrongly find it.
@pytest.mark.parametrize("missing", ["DONE", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT"])
def test_a_skill_missing_a_code_word_fails(missing):
    assert missing in code_words()
    codes = skill_codes(_fixture([c for c in FULL if c != missing]))
    assert parity_errors(codes) == ["code word %s is not a status heading in the skill" % missing]


def test_a_skill_with_an_unlisted_extra_code_fails():
    codes = skill_codes(_fixture(FULL + ["PARTIAL"]))
    assert parity_errors(codes) == [
        "skill code PARTIAL is neither in STATUS_WORDS nor on the closed list"]


def test_prose_cannot_declare_or_hide_a_code():
    text = _fixture(FULL) + "\nNever write Status 5 or PARTIAL. **DONE** in bold is prose.\n"
    assert skill_codes(text) == set(FULL)


def test_failed_is_outside_the_set():
    assert "FAILED" not in code_words()
    assert "FAILED" not in skill_codes(SKILL.read_text(encoding="utf-8"))
