"""Sprint 12.7 S8 -- Panel Splitters tripwire.

Covers the final Phase 1 slice per the sub-plan S8 task body:
  1. NEW panel splitter component (CSS + JS + 2 index.html mounts + script registration).
  2. Two splitters at grid columns 3 (explorer/editor) and 5 (editor/cascade).
  3. WAI-ARIA separator pattern: role="separator" + aria-orientation="vertical" + tabindex="0".
  4. 9px effective hit-target via ::before -4px/+4px inset halo.
  5. localStorage persistence keys hr.cascadeW + hr.explorerW.
  6. Keyboard nudge handlers: ArrowLeft/Right, shiftKey modifier, Home/End.

Per ADR-025 the Sprint 12.7 UI surfaces are original work; the test reads files as
strings and asserts via regex (Tier B static-text tripwire per universal-test-discipline
section 8). No JS execution; behavioral parity is verified manually per S8 Step 7.
"""

import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
JS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "panel-splitters.js"
)
CSS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "panel-splitters.css"
)


def test_panel_splitters_js_exists():
    assert JS_PATH.exists(), f"Missing {JS_PATH}"


def test_panel_splitters_css_exists():
    assert CSS_PATH.exists(), f"Missing {CSS_PATH}"


def test_index_imports_panel_splitters():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(
        r'<link\s+rel="stylesheet"\s+href="js/components/panel-splitters\.css"', html
    ), "Missing panel-splitters.css <link> in index.html <head>"
    assert re.search(
        r'<script\s+[^>]*src="js/components/panel-splitters\.js"', html
    ), "Missing panel-splitters.js <script> in index.html body"


def test_both_splitter_elements_present():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<div\s+id="splitter-explorer"', html), (
        "Missing #splitter-explorer (between explorer and editor)"
    )
    assert re.search(r'<div\s+id="splitter-cascade"', html), (
        "Missing #splitter-cascade (between editor and cascade)"
    )


def test_splitter_role_separator():
    """Both splitters declare role=separator + aria-orientation=vertical + tabindex=0
    per the WAI-ARIA separator pattern (keyboard-focusable resizer)."""
    html = HTML_PATH.read_text(encoding="utf-8")
    for sid in ("splitter-explorer", "splitter-cascade"):
        pattern = (
            rf'<div\s+id="{sid}"[^>]*role="separator"[^>]*'
            r'aria-orientation="vertical"[^>]*tabindex="0"'
        )
        assert re.search(pattern, html), (
            f"Splitter #{sid} must declare role=separator + aria-orientation=vertical + tabindex=0"
        )


def test_splitter_grid_columns():
    """Explorer splitter occupies the 1px slot at grid-column 3; cascade splitter at column 5.
    Aligns with the .ide grid template:
        var(--rail-w) var(--explorer-w) 1px 1fr 1px var(--cascade-w)
                         col 1            col 2  3   4   5      6
    """
    css = CSS_PATH.read_text(encoding="utf-8")
    assert re.search(
        r"#splitter-explorer\s*\{[^}]*grid-column:\s*3", css, re.DOTALL
    ), "Missing grid-column: 3 on #splitter-explorer"
    assert re.search(
        r"#splitter-cascade\s*\{[^}]*grid-column:\s*5", css, re.DOTALL
    ), "Missing grid-column: 5 on #splitter-cascade"


def test_splitter_hit_target_halo():
    """9px effective hit-target via ::before -4px / +4px insets per DESIGN-SPEC.md Section 18."""
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"#splitter-(?:explorer|cascade)::before\s*\{[^}]*"
        r"position:\s*absolute"
        r"[^}]*inset:\s*0\s+-4px"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing ::before halo with position:absolute + inset:0 -4px (9px effective hit-target)"
    )


def test_splitter_persists_localstorage_keys():
    """hr.cascadeW + hr.explorerW localStorage keys must be referenced in the JS.
    The S7 ide-toolbar.js also writes hr.cascadeW during the cascade-bump on
    explorer-hide; S8's restore must agree with that key so the bump survives reload."""
    src = JS_PATH.read_text(encoding="utf-8")
    assert "hr.cascadeW" in src, "Missing hr.cascadeW localStorage key"
    assert "hr.explorerW" in src, "Missing hr.explorerW localStorage key"


def test_keyboard_nudge_handlers():
    """Keyboard parity per WAI-ARIA separator pattern:
       ArrowLeft / ArrowRight nudge 16px; Shift+arrow nudges 64px; Home maxes the panel; End mins it.
    """
    src = JS_PATH.read_text(encoding="utf-8")
    for token in ("ArrowLeft", "ArrowRight", "shiftKey", "Home", "End"):
        assert token in src, f"Missing keyboard handler token: {token}"
