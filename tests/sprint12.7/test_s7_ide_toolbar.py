"""Sprint 12.7 S7 -- Floating IDE Toolbar tripwire.

Covers two cohesive concerns per the Phase 1 sub-plan S7 task body:
  1. NEW floating IDE toolbar component (CSS + JS + index.html mount + script registration
     + Ctrl+B / Ctrl+\\ shortcut wiring in shortcut-manager.js).
  2. 4-cluster a11y consolidation (inherited from S2/S3/S4/S5 CQ reviewers) -- the four
     pre-existing icon-button cluster containers in index.html each carry role="toolbar"
     + aria-orientation + aria-label per the sub-plan inherited-obligation table.

Per ADR-025 the Sprint 12.7 UI surfaces are original work; the test reads files as
strings and asserts via regex (Tier B static-text tripwire per universal-test-discipline
§8). No JS execution; behavioral parity is verified manually per S7 Step 8.
"""

import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
JS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "ide-toolbar.js"
CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "ide-toolbar.css"
SHORTCUT_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "ui" / "shortcut-manager.js"
)


# --- Group 1: ide-toolbar.{js,css} exist + are wired in index.html ---------

def test_ide_toolbar_js_exists():
    assert JS_PATH.exists(), f"Missing {JS_PATH}"


def test_ide_toolbar_css_exists():
    assert CSS_PATH.exists(), f"Missing {CSS_PATH}"


def test_index_imports_ide_toolbar():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(
        r'<link\s+rel="stylesheet"\s+href="js/components/ide-toolbar\.css"', html
    ), "index.html must <link> ide-toolbar.css"
    assert re.search(
        r'<script\s+[^>]*src="js/components/ide-toolbar\.js"', html
    ), "index.html must <script src> ide-toolbar.js"


def test_ide_toolbar_mount_point():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<div\s+id="ide-toolbar"', html), (
        "Missing <div id='ide-toolbar'> mount point in index.html"
    )


# --- Group 2: CSS visual contract (sub-plan Step 3) ------------------------

def test_toolbar_position_fixed_top_right():
    """Per S7 polish 2026-05-18: top: 2px (was 4px pre-polish) to baseline-
    align the toolbar with cascade-header .icon-btn cluster. The 2px value is
    derived from the cascade-header geometry (22px icon-btn centered in 36px
    --header-h => center at y=18) matching the toolbar geometry (28px button
    with 2px top-padding => 2+2+14 = y=18). Do not revert to 4px without
    re-deriving the baseline math."""
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"#ide-toolbar\s*\{[^}]*"
        r"position:\s*fixed"
        r"[^}]*top:\s*2px"
        r"[^}]*right:\s*6px"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "#ide-toolbar must be position:fixed top:2px right:6px (DESIGN-SPEC §17 + S7 polish baseline)"
    )


def test_toolbar_button_geometry():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.ide-tb-btn\s*\{[^}]*"
        r"width:\s*30px"
        r"[^}]*height:\s*28px"
    )
    assert re.search(pattern, css, re.DOTALL), (
        ".ide-tb-btn must be 30x28 (DESIGN-SPEC §17 button geometry)"
    )


def test_aria_pressed_state_styling():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.ide-tb-btn\[aria-pressed="true"\]\s*\{[^}]*'
        r"background:\s*var\(--zinc-800\)"
    )
    assert re.search(pattern, css, re.DOTALL), (
        ".ide-tb-btn[aria-pressed='true'] must set background to var(--zinc-800) "
        "(DESIGN-SPEC §17 pressed state)"
    )


# --- Group 3: shortcut-manager.js registers Ctrl+B + Ctrl+\\ ---------------

def test_shortcut_manager_registers_ctrl_b():
    src = SHORTCUT_PATH.read_text(encoding="utf-8")
    pattern = r"(?:Ctrl\+B|ctrl\+b).*toggle.*explorer"
    assert re.search(pattern, src, re.IGNORECASE | re.DOTALL), (
        "shortcut-manager.js must register Ctrl+B -> toggle explorer"
    )


def test_shortcut_manager_registers_ctrl_backslash():
    src = SHORTCUT_PATH.read_text(encoding="utf-8")
    pattern = r"(?:Ctrl\+\\\\|ctrl\+\\\\).*toggle.*(?:chat|cascade)"
    assert re.search(pattern, src, re.IGNORECASE | re.DOTALL), (
        "shortcut-manager.js must register Ctrl+\\\\ -> toggle chat panel"
    )


# --- Group 4: 4-cluster a11y consolidation (inherited from S2/S3/S4/S5) ----
#
# Per the sub-plan S7 body's inherited-obligation table, each of the four pre-existing
# icon-button cluster containers in index.html MUST carry role="toolbar" plus the
# correct aria-orientation + aria-label. Lookahead patterns make the assertion
# order-independent so a future reorder of attributes does not break the tripwire.

def _container_attrs(html: str, class_name: str, orientation: str, label: str) -> bool:
    pattern = (
        r'<div[^>]*class="[^"]*' + re.escape(class_name) + r'[^"]*"'
        r'(?=[^>]*role="toolbar")'
        r'(?=[^>]*aria-orientation="' + re.escape(orientation) + r'")'
        r'(?=[^>]*aria-label="' + re.escape(label) + r'")'
        r'[^>]*>'
    )
    return re.search(pattern, html) is not None


def test_cluster_a11y_activity_rail():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert _container_attrs(html, "activity-rail", "vertical", "Activity rail"), (
        ".activity-rail must carry role=toolbar + aria-orientation=vertical + "
        'aria-label="Activity rail" (S2 CQ-3 inherited obligation)'
    )


def test_cluster_a11y_exp_actions():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert _container_attrs(html, "exp-actions", "horizontal", "Explorer actions"), (
        ".exp-actions must carry role=toolbar + aria-orientation=horizontal + "
        'aria-label="Explorer actions" (S3 CQ-3 inherited obligation)'
    )


def test_cluster_a11y_editor_tab_actions():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert _container_attrs(
        html, "editor-tab-actions", "horizontal", "Editor tab actions"
    ), (
        ".editor-tab-actions must carry role=toolbar + aria-orientation=horizontal + "
        'aria-label="Editor tab actions" (S4 CQ-3 inherited obligation)'
    )


def test_cluster_a11y_chat_head_right():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert _container_attrs(html, "chat-head-right", "horizontal", "Cascade actions"), (
        ".chat-head-right must carry role=toolbar + aria-orientation=horizontal + "
        'aria-label="Cascade actions" (S5 CQ-3 inherited obligation)'
    )
