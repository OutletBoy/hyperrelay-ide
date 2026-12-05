"""Sprint 12.7 S6 -- Status Bar tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
CSS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "status-bar.css"
)


def test_status_bar_css_exists():
    assert CSS_PATH.exists()


def test_index_imports_status_bar_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/status-bar\.css"', html)


def test_status_bar_no_bg_blue_600():
    html = HTML_PATH.read_text(encoding="utf-8")
    # The status bar div must NOT carry bg-blue-600 (legacy Tailwind utility)
    pattern = r"<div[^>]*class=\"[^\"]*\bstatus-bar\b[^\"]*bg-blue-600\b"
    assert not re.search(pattern, html), (
        "Status bar must NOT retain legacy bg-blue-600 Tailwind utility"
    )


def test_status_bar_height_uses_statusbar_h_var():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.status-bar\s*\{[^}]*height:\s*var\(--statusbar-h\)"
    assert re.search(pattern, css, re.DOTALL)


def test_status_bar_zinc_900_bg():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.status-bar\s*\{[^}]*background:\s*var\(--zinc-900\)"
    assert re.search(pattern, css, re.DOTALL)


def test_status_bar_mono_caps_zinc_500_text():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.status-bar\s*\{[^}]*font-family:\s*var\(--mono\)"
        r"[^}]*text-transform:\s*uppercase"
        r"[^}]*color:\s*var\(--zinc-500\)"
    )
    assert re.search(pattern, css, re.DOTALL)
