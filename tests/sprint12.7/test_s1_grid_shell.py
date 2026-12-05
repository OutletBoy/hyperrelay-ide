"""Sprint 12.7 S1 -- IDE Shell CSS Grid tripwire.

Asserts the CSS Grid root .ide is declared with the spec column template,
state classes .no-explorer / .no-chat / .no-explorer.no-chat are present,
and the transition timing references --motion-modal.
"""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "styles" / "main.css"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"


def _css():
    return CSS_PATH.read_text(encoding="utf-8")


def _html():
    return HTML_PATH.read_text(encoding="utf-8")


def test_ide_grid_root_declared():
    css = _css()
    pattern = (
        r"\.ide\s*\{[^}]*"
        r"display:\s*grid"
        r"[^}]*grid-template-columns:\s*var\(--rail-w\)\s+var\(--explorer-w\)\s+1px\s+1fr\s+1px\s+var\(--cascade-w\)"
        r"[^}]*grid-template-rows:\s*1fr\s+var\(--statusbar-h\)"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing .ide grid root declaration with spec column/row template"
    )


def test_no_explorer_state_class():
    css = _css()
    pattern = (
        r"\.ide\.no-explorer\s*\{[^}]*"
        r"grid-template-columns:\s*var\(--rail-w\)\s+1fr\s+1px\s+var\(--cascade-w\)"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing .ide.no-explorer state class (must hide explorer + its splitter)"
    )


def test_no_chat_state_class():
    css = _css()
    pattern = (
        r"\.ide\.no-chat\s*\{[^}]*"
        r"grid-template-columns:\s*var\(--rail-w\)\s+var\(--explorer-w\)\s+1px\s+1fr"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing .ide.no-chat state class (must hide cascade + its splitter)"
    )


def test_no_explorer_no_chat_combined_state():
    css = _css()
    pattern = (
        r"\.ide\.no-explorer\.no-chat\s*\{[^}]*"
        r"grid-template-columns:\s*var\(--rail-w\)\s+1fr"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Missing .ide.no-explorer.no-chat combined state (only rail + editor)"
    )


def test_grid_transition_uses_motion_modal():
    css = _css()
    pattern = (
        r"\.ide\s*\{[^}]*"
        r"transition:[^;]*grid-template-columns\s+var\(--motion-modal\)"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Grid transition must reference var(--motion-modal) for state-class shifts"
    )


def test_body_uses_ide_class_not_flex_shell():
    html = _html()
    # The body should carry .ide class on the GRID root; the old flex shell classes
    # must be removed from body (legacy: 'flex overflow-hidden')
    pattern = r"<body[^>]*class=\"[^\"]*\bide\b"
    assert re.search(pattern, html), (
        "<body> must carry the .ide class on the grid root"
    )
    # Forbid the legacy flex shell on body
    legacy_pattern = r"<body[^>]*class=\"[^\"]*\bflex overflow-hidden\b"
    assert not re.search(legacy_pattern, html), (
        "<body> must NOT retain legacy 'flex overflow-hidden' classes (Tailwind layout was on the body shell)"
    )


def test_transitional_nth_child_grid_placement():
    """Sprint 12.7 S1 transitional placement (RATIFIED 2026-05-17 post-worker
    handback): CSS Grid auto-placement does NOT skip 1px cells, so the .ide
    block originally declared explicit nth-child placement for the 4 main
    panels.

    Per-slice retirement history:
      Post-S2: nth-child(2) rule retired (activity rail has component class).
      Post-S3: nth-child(3) rule retired (file explorer has component class).
      Post-S4: nth-child(4) rule retired (editor pane has component class).
      Post-S5: nth-child(5) rule retired (cascade panel has component class).

    All four panel-restyle slices have landed; the transitional block is now
    empty. This test is kept as a no-op shell so the historical mechanism is
    documented at the test-suite level (future readers tracing why nth-child
    rules existed can land here). Safe to delete entirely at the next refactor.
    No assertions remain.
    """
    return
