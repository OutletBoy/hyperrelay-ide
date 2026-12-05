"""Sprint 12.7 C4 -- Kebab menu tripwires (C4a create + C4b MAM retirement)."""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "kebab-menu.css"
JS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "kebab-menu.js"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
MAM_JS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "message-action-menu.js"
MAM_CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "message-action-menu.css"


def test_kebab_menu_files_exist():
    assert CSS_PATH.exists() and JS_PATH.exists()


def test_index_imports():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/kebab-menu\.css"', html)
    assert re.search(r'<script\s+[^>]*src="js/components/kebab-menu\.js"', html)


def test_kebab_role_menu():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "role" in src and "menu" in src and "menuitem" in src


def test_min_width_220():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.kebab-menu\s*\{[^}]*min-width:\s*220px"
    assert re.search(pattern, css, re.DOTALL)


def test_destructive_rose_300():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r'\.kebab-menu\s+\[data-tone="destructive"\]\s*\{[^}]*color:\s*var\(--rose-300\)'
    assert re.search(pattern, css, re.DOTALL)


def test_destructive_hover_rose_tint_08():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.kebab-menu\s+\[data-tone="destructive"\]:hover\s*\{[^}]*'
        r"background:\s*var\(--rose-tint-08\)"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_outside_click_close():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "document.addEventListener" in src
    assert "Escape" in src or "Esc" in src


# C4b retirement tripwires (added 2026-05-20). Mirror the C3b pattern that
# locked in MessageEditPencil retirement: assert the retired source files no
# longer exist on disk AND that index.html carries no <link>/<script>/string
# references to the retired module. These tripwires fail with the C4a-only
# state (MAM files still present) and pass once C4b deletes them + scrubs the
# index.html reference at line 59.
def test_retired_mam_files_deleted():
    assert not MAM_JS_PATH.exists(), (
        "message-action-menu.js must be deleted by C4b -- MAM retired wholesale"
    )
    assert not MAM_CSS_PATH.exists(), (
        "message-action-menu.css must be deleted by C4b -- OG Revert section "
        "migrates to js/components/ogrevert-primary-pill.css per Path A"
    )


def test_html_no_references_to_mam():
    html = HTML_PATH.read_text(encoding="utf-8").lower()
    assert "message-action-menu" not in html, (
        "index.html must not reference message-action-menu after C4b SEAL "
        "(MAM CSS <link> at line 59 removed)"
    )
