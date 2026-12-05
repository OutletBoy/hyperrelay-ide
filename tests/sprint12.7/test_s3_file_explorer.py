"""Sprint 12.7 S3 -- File Explorer tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
EXPL_CSS_PATH = (
    Path(__file__).resolve().parents[2] / "js" / "components" / "file-explorer.css"
)
INDEX_REFS_FILE_EXPLORER_CSS = re.compile(
    r'<link\s+rel="stylesheet"\s+href="js/components/file-explorer\.css"'
)


def test_file_explorer_css_exists():
    assert EXPL_CSS_PATH.exists(), "Missing js/components/file-explorer.css"


def test_index_imports_file_explorer_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert INDEX_REFS_FILE_EXPLORER_CSS.search(html), (
        "index.html must <link rel='stylesheet' href='js/components/file-explorer.css'>"
    )


def test_file_explorer_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\bfile-explorer\b", html), (
        "Explorer panel must use .file-explorer component class"
    )


def test_exp_head_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\bexp-head\b", html), (
        "Explorer header must use .exp-head component class"
    )


def test_explorer_width_240px():
    css = EXPL_CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.file-explorer\s*\{[^}]*width:\s*var\(--explorer-w\)"
    assert re.search(pattern, css, re.DOTALL), (
        "File explorer width must reference var(--explorer-w) (spec default 240px)"
    )


def test_dirty_danger_dot_states():
    css = EXPL_CSS_PATH.read_text(encoding="utf-8")
    # Dirty dot uses zinc-500
    assert re.search(r"\.dot\.dirty\b[^}]*background:\s*var\(--zinc-500\)", css, re.DOTALL), (
        "Missing .dot.dirty state (zinc-500 background)"
    )
    # Danger dot uses rose-400
    assert re.search(r"\.dot\.danger\b[^}]*background:\s*var\(--rose-400\)", css, re.DOTALL), (
        "Missing .dot.danger state (rose-400 background)"
    )
