"""Tests for server/engine_rebuild/compaction/prompt.py (compaction slice C-0).

The prompt file docs/PLANS/ide-compaction/2026-09-23-compaction-prompt-v2.md
is the source of truth for the compaction instruction's substance; the
constants in prompt.py must equal its fenced blocks byte for byte.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from server.engine_rebuild.compaction import prompt as P

REPO_ROOT = Path(__file__).resolve().parents[1]
V2_FILE = REPO_ROOT / "docs" / "PLANS" / "ide-compaction" / "2026-09-23-compaction-prompt-v2.md"

# Where clean-room reference material lives when it is on disk (both are
# gitignored, so a worktree never has them; the main tree may).
REFERENCE_DIRS = (
    Path("reference material"),
    Path("docs") / "implementation-plans" / "reference material" / "reference material",
)
MIN_SENTENCE_WORDS = 5


def fenced_block(text: str, heading: str) -> str:
    """The body of the first ```text block after the exact heading line."""
    lines = text.split("\n")
    try:
        start = lines.index(heading)
    except ValueError:
        raise AssertionError(f"heading not found: {heading!r}")
    try:
        open_at = lines.index("```text", start + 1)
        close_at = lines.index("```", open_at + 1)
    except ValueError:
        raise AssertionError(f"no ```text block after {heading!r}")
    return "\n".join(lines[open_at + 1:close_at])


def _v2_text() -> str:
    # Bytes decoded, never newline-translated: a CRLF checkout must fail parity.
    return V2_FILE.read_bytes().decode("utf-8")


# --- parity with the source-of-truth file -----------------------------------

def test_prompt_v2_parity_with_file():
    assert fenced_block(_v2_text(), "## The prompt") == P.COMPACTION_PROMPT_V2


def test_prompt_v2_parity_negative_arm_one_char_edit_fails(tmp_path):
    original = _v2_text()
    block = fenced_block(original, "## The prompt")
    # Change one character inside the block (first "Facts" -> "Fncts").
    idx = original.index("Facts only.", original.index("```text"))
    edited = original[:idx + 1] + "n" + original[idx + 2:]
    copy = tmp_path / "v2-copy.md"
    copy.write_bytes(edited.encode("utf-8"))
    edited_block = fenced_block(copy.read_bytes().decode("utf-8"), "## The prompt")
    assert edited_block != P.COMPACTION_PROMPT_V2
    assert len(edited_block) == len(block)


def test_prompt_v2_parity_negative_arm_crlf_copy_fails(tmp_path):
    copy = tmp_path / "v2-crlf.md"
    copy.write_bytes(_v2_text().replace("\n", "\r\n").encode("utf-8"))
    raw = copy.read_bytes().decode("utf-8")
    # The heading line itself carries "\r" now, so the lookup must not match
    # a CRLF file silently; either it fails to find it or the block differs.
    with pytest.raises(AssertionError):
        assert fenced_block(raw, "## The prompt") == P.COMPACTION_PROMPT_V2


def test_v2_file_is_lf_only():
    assert b"\r" not in V2_FILE.read_bytes()


def test_separate_prompt_parity_with_file():
    text = _v2_text()
    assert fenced_block(text, "## The separate-prompt instruction") == P.SEPARATE_PROMPT_INSTRUCTION
    assert fenced_block(text, "### The standing-guidance heading") == P.STANDING_GUIDANCE_HEADING


def test_suffix_and_framing_parity_with_file():
    text = _v2_text()
    assert fenced_block(text, "### Length short") == P.LENGTH_SUFFIXES["short"]
    assert fenced_block(text, "### Length detailed") == P.LENGTH_SUFFIXES["detailed"]
    assert fenced_block(text, "### Focus") == P.FOCUS_HEADING + " <the user's line>"
    assert fenced_block(text, "## The continuation framing") == P.CONTINUATION_FRAMING_TEMPLATE
    assert fenced_block(text, "### After an automatic compaction") == P.AUTO_CONTINUE_LINE


# --- version and shape --------------------------------------------------------

def test_prompt_version_is_v2():
    assert P.COMPACTION_PROMPT_VERSION == "v2"
    assert "# SUMMARY (v2)" in P.COMPACTION_PROMPT_V2


def test_prompt_names_current_task_line_and_eight_headings_in_order():
    assert P.CURRENT_TASK_PREFIX == "CURRENT TASK:"
    lines = P.COMPACTION_PROMPT_V2.split("\n")
    assert any(line.startswith(P.CURRENT_TASK_PREFIX) for line in lines)
    assert len(P.SUMMARY_HEADINGS) == 8
    assert [h.split(".")[0] for h in P.SUMMARY_HEADINGS] == [f"## {n}" for n in range(1, 9)]
    positions = [P.COMPACTION_PROMPT_V2.index("\n" + h + "\n") for h in P.SUMMARY_HEADINGS]
    assert positions == sorted(positions)
    # The CURRENT TASK line is asked for before the first section.
    assert P.COMPACTION_PROMPT_V2.index("\nCURRENT TASK:") < positions[0]


def test_prompt_is_ascii_and_has_no_conversation_trailer():
    P.COMPACTION_PROMPT_V2.encode("ascii")
    P.SEPARATE_PROMPT_INSTRUCTION.encode("ascii")
    assert not P.COMPACTION_PROMPT_V2.rstrip().endswith("CONVERSATION")


def test_separate_prompt_is_under_2000_chars():
    assert 0 < len(P.SEPARATE_PROMPT_INSTRUCTION) < 2000


def test_package_is_reachable_from_the_rebuild_engine():
    import server.engine_rebuild as engine
    assert engine.compaction_prompt is P
    assert engine.build_compaction_instruction is P.build_instruction


# --- build_instruction ---------------------------------------------------------

def test_build_instruction_appends_focus_and_length():
    base = P.COMPACTION_PROMPT_V2
    # standard, no focus -> the constant unchanged
    assert P.build_instruction("cache_reusing") == base
    assert P.build_instruction("cache_reusing", length="standard") == base
    assert P.build_instruction("cache_reusing", length=None) == base
    # short / detailed -> exactly one line each, after the base
    for length in ("short", "detailed"):
        out = P.build_instruction("cache_reusing", length=length)
        assert out == base + "\n\n" + P.LENGTH_SUFFIXES[length]
        assert "\n" not in P.LENGTH_SUFFIXES[length]
    # focus present -> the focus paragraph is last
    out = P.build_instruction("cache_reusing", focus="the auth refactor", length="short")
    paragraphs = out.split("\n\n")
    assert paragraphs[-1] == "Focus for this compaction: the auth refactor"
    assert paragraphs[-2] == P.LENGTH_SUFFIXES["short"]
    # focus absent / blank -> no paragraph
    for blank in (None, "", "   \n\t "):
        assert "Focus for this compaction:" not in P.build_instruction("cache_reusing", focus=blank)


def test_build_instruction_focus_stays_one_paragraph():
    out = P.build_instruction("separate_prompt", focus="  line one\n\nline two\r\n ")
    assert out.split("\n\n")[-1] == "Focus for this compaction: line one line two"


def test_build_instruction_user_instruction_replaces_base():
    out = P.build_instruction("cache_reusing", user_instruction="Summarize tersely.", focus="tests")
    assert out == "Summarize tersely.\n\nFocus for this compaction: tests"
    assert P.COMPACTION_PROMPT_V2 not in out


def test_build_instruction_same_text_on_every_kind():
    outs = {k: P.build_instruction(k, focus="x", length="detailed") for k in P.KINDS}
    assert len(set(outs.values())) == 1
    assert set(P.KINDS) == {"cache_reusing", "separate_prompt", "native"}


def test_build_instruction_rejects_unknown_kind_and_length():
    with pytest.raises(ValueError):
        P.build_instruction("own")
    with pytest.raises(ValueError):
        P.build_instruction("cache_reusing", length="medium")


def test_build_instruction_rejects_blank_user_instruction():
    with pytest.raises(ValueError):
        P.build_instruction("cache_reusing", user_instruction="  \n ")


def test_native_instruction_cap_both_sides():
    cap = P.NATIVE_INSTRUCTIONS_MAX_CHARS
    assert cap == 16384
    at_cap = "a" * cap
    assert P.build_instruction("native", user_instruction=at_cap) == at_cap
    with pytest.raises(P.InstructionTooLongError):
        P.build_instruction("native", user_instruction="a" * (cap + 1))
    # the cap counts the suffixes too: at-cap text plus a focus is over
    with pytest.raises(P.InstructionTooLongError):
        P.build_instruction("native", user_instruction=at_cap, focus="x")
    # the own paths carry no such provider cap
    assert len(P.build_instruction("cache_reusing", user_instruction="a" * (cap + 1))) == cap + 1
    # the shipped default with every suffix fits the native cap
    assert len(P.build_instruction("native", length="short", focus="f" * 200)) <= cap


# --- clean room: no reference sentence (BCG recipe 1) ---------------------------

def _sentences(text: str) -> list[str]:
    out = []
    for chunk in re.split(r"(?<=[.!?:])\s+|\n+", text):
        s = " ".join(chunk.split())
        if len(s.split()) >= MIN_SENTENCE_WORDS:
            out.append(s)
    return out


def _find_reference_matches(sentences: list[str], roots: list[Path]) -> list[tuple[str, str]]:
    hits = []
    for root in roots:
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            body = " ".join(f.read_bytes().decode("utf-8", errors="ignore").split())
            for s in sentences:
                if s in body:
                    hits.append((s, str(f)))
    return hits


def _candidate_roots() -> list[Path]:
    roots = {REPO_ROOT}
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        if common:
            roots.add(Path(common).parent)
    except (OSError, subprocess.SubprocessError):
        pass
    return [r / d for r in sorted(roots) for d in REFERENCE_DIRS if (r / d).is_dir()]


def _all_instruction_text() -> str:
    return "\n".join([
        P.COMPACTION_PROMPT_V2, P.SEPARATE_PROMPT_INSTRUCTION, P.STANDING_GUIDANCE_HEADING,
        P.CONTINUATION_FRAMING_TEMPLATE, P.AUTO_CONTINUE_LINE, *P.LENGTH_SUFFIXES.values(),
    ])


def test_prompt_v2_has_no_reference_sentence(capsys):
    sentences = _sentences(_all_instruction_text())
    assert len(sentences) > 20
    roots = _candidate_roots()
    if not roots:
        with capsys.disabled():
            print("\n[clean-room] no reference directory on disk "
                  f"(looked for {[str(d) for d in REFERENCE_DIRS]}); passes vacuously")
        assert all(not (REPO_ROOT / d).exists() for d in REFERENCE_DIRS)
        return
    assert _find_reference_matches(sentences, roots) == []


def test_reference_finder_negative_control(tmp_path):
    ref = tmp_path / "ref" / "deep"
    ref.mkdir(parents=True)
    planted = _sentences(P.COMPACTION_PROMPT_V2)[3]
    (ref / "a.txt").write_text("noise\n" + planted.replace(" ", "\n  ", 2) + "\nmore", encoding="utf-8")
    (ref / "b.bin").write_bytes(b"\x00\xff unrelated")
    hits = _find_reference_matches([planted, "a sentence that is nowhere at all"], [tmp_path / "ref"])
    assert hits == [(planted, str(ref / "a.txt"))]
