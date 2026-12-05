"""Sprint 12.7 S4 -- Editor Tab Bar tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
CSS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "editor-tabbar.css"
)


def test_editor_tabbar_css_exists():
    assert CSS_PATH.exists()


def test_index_imports_editor_tabbar_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(
        r'<link\s+rel="stylesheet"\s+href="js/components/editor-tabbar\.css"',
        html,
    )


def test_editor_pane_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\beditor-pane\b", html)


def test_editor_tabbar_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\beditor-tabbar\b", html)


def test_active_tab_top_accent_zinc_200():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.editor-tab\.active\s*\{[^}]*"
        r"border-top:\s*1px\s+solid\s+var\(--zinc-200\)"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_tabbar_height_uses_tabbar_h_var():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.editor-tabbar\s*\{[^}]*height:\s*var\(--tabbar-h\)"
    assert re.search(pattern, css, re.DOTALL)
