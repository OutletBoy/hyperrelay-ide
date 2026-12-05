"""Tier-B tripwire: the two rulebooks carry matching CORE-SYNC stamps.

HyperRelay's CLAUDE.md (gitignored overlay) interweaves universal + project
rules; Presets/default/pinpals.md (tracked) is the pure universal core.
Universal-rule edits must land in BOTH. The stamp is bumped in both files by
any universal-rule edit; a forgotten mirror = stamp mismatch = this test is
red at the next run / sprint seal.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKIP_REASON = "CLAUDE.md is not in this checkout (gitignored)"


def _overlay(root: Path = ROOT) -> Path:
    """The overlay CLAUDE.md, or a skip in a worktree that has none.

    CLAUDE.md is gitignored, so a git WORKTREE (``.git`` is a file there) cut
    for a worker or the nightly never carries it; that is a checkout fact, not
    a rulebook drift, and the tests skip with the reason. In the main tree
    (``.git`` is a directory) a missing CLAUDE.md is still a failure.
    """
    overlay = root / "CLAUDE.md"
    if not overlay.exists() and (root / ".git").is_file():
        pytest.skip(SKIP_REASON)
    assert overlay.exists(), "HyperRelay overlay CLAUDE.md missing"
    return overlay
STAMP = re.compile(r"CORE-SYNC:\s*(\d{4}-\d{2}-\d{2}\s+r\d+)")

GATE_CANARIES = [
    "GATE 1", "GATE 2", "GATE 3", "GATE 4",
    "SESSION GATES",
]

# Universal sections that MUST be byte-identical in both rulebooks (the verbatim-mirrored
# core). Curated anchors -- NOT all §0.x: §0.1 ("SUPERPOWERS..." vs "SKILLS...") and others
# legitimately diverge with project specifics. Extend this list as more sections are
# verbatim-mirrored (the full-taxonomy backlog item just adds anchors here -- zero rework).
MIRRORED_SECTION_ANCHORS = [
    "## 0.4. CURRENT-POSITION RECORD",
]

# Subsections DECLARED CLAUDE.md-only (the ADR-045 pattern: project dev-tooling that
# deliberately does NOT mirror into the portable preset -- like the §24.1 relay note).
# They are stripped from BOTH sides before the byte-identity comparison, so the mirror
# check still guards every genuinely-universal line around them. Each entry must carry
# the matching "CLAUDE.md-ONLY" declaration in CLAUDE.md at the named heading.
# 2026-07-09: §0.4.6 (the LA execution-checklist dashboard discipline -- names
# HyperRelay-only artifacts; added 2026-07-07 without a mirror, surfaced by the W7 S3
# stamp bump).
CLAUDE_MD_ONLY_SUBSECTIONS = [
    "### 0.4.6",
]


def _strip_claude_only_subsections(body: str) -> str:
    lines = body.splitlines(keepends=True)
    out, skipping = [], False
    for ln in lines:
        if any(ln.startswith(h) for h in CLAUDE_MD_ONLY_SUBSECTIONS):
            skipping = True
            continue
        if skipping and (ln.startswith("### ") or ln.startswith("## ")):
            skipping = False
        if not skipping:
            out.append(ln)
    body = "".join(out).strip()
    # normalize a trailing '---' horizontal-rule separator (cosmetic layout, not core
    # content) so a carved-out final subsection doesn't leave an asymmetric separator
    while body.endswith("---"):
        body = body[:-3].strip()
    return body


def _section_body(text: str, anchor: str) -> str:
    """Slice from the anchor heading to the next top-level '## ' heading (exclusive),
    minus any declared CLAUDE.md-only subsections."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, ln in enumerate(lines) if ln.startswith(anchor)]
    assert starts, f"anchor not found: {anchor!r}"
    start = starts[0]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
               len(lines))
    return _strip_claude_only_subsections("".join(lines[start:end]).strip())


def test_mirrored_sections_byte_identical():
    overlay = _overlay().read_text(encoding="utf-8")
    core = (ROOT / "Presets" / "default" / "pinpals.md").read_text(encoding="utf-8")
    for anchor in MIRRORED_SECTION_ANCHORS:
        a = _section_body(overlay, anchor)
        b = _section_body(core, anchor)
        # non-vacuity guard: a parity assertion over two EMPTY slices is trivially green and
        # guards nothing. Require real content before trusting the equality.
        assert len(a) > 200, f"{anchor!r} body suspiciously short in CLAUDE.md ({len(a)} ch)"
        assert len(b) > 200, f"{anchor!r} body suspiciously short in pinpals.md ({len(b)} ch)"
        assert a == b, (
            f"MIRRORED SECTION DIVERGED: {anchor!r} is not byte-identical between CLAUDE.md "
            f"and pinpals.md. A universal-core edit landed in one rulebook but not the other. "
            f"Re-mirror verbatim, then bump both CORE-SYNC stamps."
        )


def _stamp(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    m = STAMP.search(text)
    assert m, f"{path.name}: CORE-SYNC stamp missing"
    return m.group(1)


def test_core_sync_stamps_match():
    overlay = _overlay()
    core = ROOT / "Presets" / "default" / "pinpals.md"
    assert core.exists(), "Presets/default/pinpals.md missing"
    assert _stamp(overlay) == _stamp(core), (
        "CORE-SYNC stamp mismatch: a universal-rule edit landed in one "
        "rulebook but not the other (or the stamp bump was forgotten on one "
        "side). Mirror the edit, then set BOTH stamps to the same value."
    )


def test_session_gates_present_in_both():
    for path in (_overlay(), ROOT / "Presets" / "default" / "pinpals.md"):
        text = path.read_text(encoding="utf-8")
        for canary in GATE_CANARIES:
            assert canary in text, f"{path}: missing canary '{canary}'"


# --- the skip rule itself (nightly-a group C), each case on a temp checkout ---

def test_overlay_present_is_used(tmp_path):
    (tmp_path / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("x", encoding="utf-8")
    assert _overlay(tmp_path) == tmp_path / "CLAUDE.md"


def test_overlay_absent_in_a_worktree_skips_with_the_reason(tmp_path):
    (tmp_path / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    with pytest.raises(pytest.skip.Exception, match=re.escape(SKIP_REASON)):
        _overlay(tmp_path)


def test_overlay_absent_in_the_main_tree_still_fails(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(AssertionError, match="CLAUDE.md missing"):
        _overlay(tmp_path)
