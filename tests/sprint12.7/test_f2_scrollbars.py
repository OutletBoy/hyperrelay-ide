"""Sprint 12.7 F2 -- Universal Scrollbars + Reduced-Motion Tripwire.

Asserts the 6px thin-scrollbar rules apply universally to the 7 spec-listed
overflow containers, and the prefers-reduced-motion universal block exists.

Tier B static-text tripwire per universal-test-discipline.
"""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "styles" / "main.css"

SCROLLBAR_TARGETS = [
    ".chat-thread",
    ".exp-body",
    ".editor-body",
    ".modal-body",
    ".kebab-menu",
    ".diff-content",
    ".composer-text",
]


def _css_text():
    return CSS_PATH.read_text(encoding="utf-8")


def test_scrollbar_universal_block_present():
    css = _css_text()
    # The universal selector list MUST include all 7 targets (comma-separated)
    # and declare scrollbar-width: thin + scrollbar-color
    pattern = r"scrollbar-width:\s*thin"
    assert re.search(pattern, css), "Missing 'scrollbar-width: thin' (Firefox rule)"

    pattern = r"scrollbar-color:\s*var\(--zinc-600\)\s+transparent"
    assert re.search(pattern, css), (
        "Missing 'scrollbar-color: var(--zinc-600) transparent' (Firefox rule)"
    )


def test_scrollbar_gutter_stable():
    css = _css_text()
    pattern = r"scrollbar-gutter:\s*stable"
    assert re.search(pattern, css), (
        "Missing 'scrollbar-gutter: stable' (prevents layout jump on scrollbar appear)"
    )


def test_webkit_scrollbar_thumb_zinc_600():
    css = _css_text()
    # WebKit thumb base color
    pattern = r"::-webkit-scrollbar-thumb\s*\{[^}]*background:\s*var\(--zinc-600\)"
    assert re.search(pattern, css, re.DOTALL), (
        "Missing WebKit scrollbar thumb base color var(--zinc-600)"
    )


def test_webkit_scrollbar_thumb_hover_zinc_500():
    css = _css_text()
    # WebKit thumb hover lift
    pattern = r"::-webkit-scrollbar-thumb:hover\s*\{[^}]*background:\s*var\(--zinc-500\)"
    assert re.search(pattern, css, re.DOTALL), (
        "Missing WebKit scrollbar thumb hover var(--zinc-500)"
    )


def test_webkit_scrollbar_6px_wide():
    css = _css_text()
    pattern = r"::-webkit-scrollbar\s*\{[^}]*width:\s*6px"
    assert re.search(pattern, css, re.DOTALL), (
        "Missing WebKit scrollbar 6px width"
    )


def test_all_seven_targets_in_universal_selector():
    """The scrollbar rules MUST apply to all 7 spec-listed containers."""
    css = _css_text()
    # Find the scrollbar block (look for the comment marker for Phase 0 F2)
    block_match = re.search(
        r"/\*\s*Sprint 12\.7 Phase 0 -- F2.*?\*/(.*?)(?=/\*|$)",
        css,
        re.DOTALL,
    )
    assert block_match, (
        "Missing 'Sprint 12.7 Phase 0 -- F2' marker comment in main.css"
    )
    block = block_match.group(1)
    for target in SCROLLBAR_TARGETS:
        assert target in block, (
            f"Scrollbar target {target} not in F2 universal block"
        )


def test_prefers_reduced_motion_block_present():
    css = _css_text()
    pattern = (
        r"@media \(prefers-reduced-motion:\s*reduce\)\s*\{"
        r"[^}]*\*[^}]*\{[^}]*transition-duration:\s*0ms\s*!important"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing universal prefers-reduced-motion override "
        "(must zero transition-duration on *)"
    )


def test_reduced_motion_keeps_hover_tray_visible():
    css = _css_text()
    # The reduced-motion block must keep .hover-tray visible at rest
    pattern = (
        r"@media \(prefers-reduced-motion:\s*reduce\).*?"
        r"\.hover-tray\s*\{[^}]*opacity:\s*1\s*!important"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Reduced-motion block must keep .hover-tray opacity: 1 !important"
    )


def test_legacy_base_css_scrollbar_tokenized():
    """Sprint 12.7 F2 also updates the global ::-webkit-scrollbar rules in
    base.css to token references at 6px width (was 8px hex)."""
    base_path = Path(__file__).resolve().parents[2] / "styles" / "base.css"
    base_css = base_path.read_text(encoding="utf-8")
    # Width must be 6px (was 8px)
    assert re.search(
        r"::-webkit-scrollbar\s*\{[^}]*width:\s*6px", base_css, re.DOTALL
    ), "base.css ::-webkit-scrollbar must be 6px wide (was 8px)"
    # Thumb must be var(--zinc-600)
    assert re.search(
        r"::-webkit-scrollbar-thumb\s*\{[^}]*background:\s*var\(--zinc-600\)",
        base_css, re.DOTALL,
    ), "base.css ::-webkit-scrollbar-thumb must reference var(--zinc-600)"
    # Hover must be var(--zinc-500)
    assert re.search(
        r"::-webkit-scrollbar-thumb:hover\s*\{[^}]*background:\s*var\(--zinc-500\)",
        base_css, re.DOTALL,
    ), "base.css ::-webkit-scrollbar-thumb:hover must reference var(--zinc-500)"
