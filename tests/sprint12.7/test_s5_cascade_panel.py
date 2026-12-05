"""Sprint 12.7 S5 -- Cascade Panel tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
CSS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "cascade-panel.css"
)


def test_cascade_panel_css_exists():
    assert CSS_PATH.exists()


def test_index_imports_cascade_panel_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(
        r'<link\s+rel="stylesheet"\s+href="js/components/cascade-panel\.css"',
        html,
    )


def test_cascade_panel_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\bcascade-panel\b", html)


def test_chat_head_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\bchat-head\b", html)


def test_cascade_panel_width_540():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.cascade-panel\s*\{[^}]*width:\s*var\(--cascade-w\)"
    assert re.search(pattern, css, re.DOTALL)


def test_chat_head_right_padding_132():
    """132px right-padding reservation per spec Section 6 (prevents floating IDE toolbar overlap)."""
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.chat-head\s*\{[^}]*padding-right:\s*132px"
    assert re.search(pattern, css, re.DOTALL)


def test_chat_resize_handle_removed():
    """Legacy <div id="chat-resize-handle"> retired at S5 (root cause of the
    LA-reported 2026-05-18 'chat splitter extending in reverse' defect: the
    legacy JS at js/utils/ui-utilities.js mutated #chat-pane.style.width, but
    CSS Grid template (post-S1) governs the cascade-panel column width, so the
    inline mutation produced inverted/disconnected drag behavior). S8 will
    introduce grid-aware splitters at columns 3 and 5. Do not reintroduce."""
    html = HTML_PATH.read_text(encoding="utf-8")
    assert 'id="chat-resize-handle"' not in html, (
        "Legacy splitter handle removed at S5 -- do not reintroduce. "
        "S8 introduces grid-aware splitters; see DESIGN-SPEC.md §6."
    )
