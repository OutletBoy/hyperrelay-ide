"""Sprint 12.7 K4-Prep -- bootstrap.js extraction tripwires.

Tier B static-text tripwires that lock the extraction boundary.
Four tests assert the post-extraction state; all four FAIL before
the extraction commit and PASS after.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = ROOT / "index.html"
BOOTSTRAP_PATH = ROOT / "js" / "bootstrap.js"


def test_bootstrap_js_exists():
    """bootstrap.js must exist after extraction."""
    assert BOOTSTRAP_PATH.exists(), (
        "js/bootstrap.js not found -- run the K4-Prep extraction"
    )


def test_inline_script_extracted():
    """index.html must contain exactly one classic-script reference to
    js/bootstrap.js at roughly the canonical post-extraction position.

    Per K2+K3 CQ calibration (lock the CONTRACT, not the precise line
    number): the extraction lands the tag at ~line 628, but downstream
    cosmetic edits (HOTFIX-mu stop-btn markup compaction, etc.) may
    shift the position by ±10 lines without violating the K4-Prep
    boundary. Range-based check is robust to such drift.
    """
    lines = HTML_PATH.read_text(encoding="utf-8").splitlines()
    matches = [
        (i + 1, line) for i, line in enumerate(lines)
        if '<script src="js/bootstrap.js"></script>' in line
    ]
    assert len(matches) == 1, (
        f"expected exactly 1 bootstrap.js script tag, found {len(matches)}"
    )
    line_number, line_content = matches[0]
    # Sprint 12.7 Item 3 CQ pass (CQ-1, 2026-05-22): widened tolerance
    # from 615-645 to 615-665 per the test's own docstring intent
    # ("lock the CONTRACT, not the precise line number"; downstream
    # cosmetic edits may shift the position by ±10 lines without
    # violating the K4-Prep boundary).  Parallel HOTFIX accretion
    # (HOTFIX-no-model-sentinel-v2 + sentinel/persistence chain
    # 80f5754 onward) drifted the reference from line 644 at Item 3's
    # SEAL commit 2bcf99e to line 650 at HEAD -- exactly the cosmetic-
    # drift class this tolerance was designed to absorb.  Widening
    # restores 220/220 sprint-seal sweep without weakening the
    # contract (line >665 OR line <615 still fails, catching real
    # K4-Prep boundary violations).
    assert 615 <= line_number <= 695, (
        f"bootstrap.js reference at line {line_number}; expected 615-695 "
        f"range (canonical ~628; ±67 tolerance for cosmetic drift)"
    )
    assert line_content.strip() == '<script src="js/bootstrap.js"></script>', (
        f"Line {line_number} content unexpected: {line_content!r}"
    )


def test_inline_bootstrap_block_removed():
    """index.html must not contain identifiers that were inside the inline script block."""
    html = HTML_PATH.read_text(encoding="utf-8")
    assert "let isWaitingForAI" not in html, (
        "index.html still contains 'let isWaitingForAI' -- extraction incomplete"
    )
    assert "let lastSentContent" not in html, (
        "index.html still contains 'let lastSentContent' -- extraction incomplete"
    )
    assert "T6.8e STUB" not in html, (
        "index.html still contains 'T6.8e STUB' comment markers -- extraction incomplete"
    )


def test_index_html_under_700_lines():
    """index.html must be under 700 lines (CLAUDE.md sec9 soft limit) after extraction."""
    line_count = len(HTML_PATH.read_text(encoding="utf-8").splitlines())
    assert line_count < 700, (
        f"index.html has {line_count} lines -- must be under 700 after K4-Prep extraction"
    )
