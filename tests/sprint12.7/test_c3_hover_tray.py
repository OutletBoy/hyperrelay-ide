"""Sprint 12.7 C3 -- Hover-tray pattern tripwire.

C3 was split into C3a (create-only) + C3b (retirement cascade) on 2026-05-20
per LA-ratified Option 2 after a first-dispatch worker BLOCKED on a hidden ES6
import chain that would have produced a hard module-resolution failure on
page load.

C3a shipped 8 tripwires (create-only). C3b adds 2 retirement tripwires
(test_retired_files_deleted + test_html_no_references_to_retired_files) for
a final total of 10/10.
"""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "hover-tray.css"
JS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "hover-tray.js"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"


def test_hover_tray_assets_exist():
    assert CSS_PATH.exists()
    assert JS_PATH.exists()


def test_hover_tray_in_html():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/hover-tray\.css"', html)
    assert re.search(r'<script\s+[^>]*src="js/components/hover-tray\.js"', html)


def test_retired_files_deleted():
    root = Path(__file__).resolve().parents[2] / "js" / "components"
    assert not (root / "message-edit-pencil.js").exists(), "message-edit-pencil.js must be deleted"
    assert not (root / "message-edit-pencil.css").exists(), "message-edit-pencil.css must be deleted"
    assert not (root / "message-copy-clipboard.css").exists(), "message-copy-clipboard.css must be deleted"
    assert not (root / "message-regenerate-trigger.css").exists(), "message-regenerate-trigger.css must be deleted"


def test_html_no_references_to_retired_files():
    html = HTML_PATH.read_text(encoding="utf-8").lower()
    for name in ('message-edit-pencil', 'message-copy-clipboard', 'message-regenerate-trigger'):
        assert name not in html, f"index.html still references retired module {name}"


def test_hover_tray_role_toolbar():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "role" in src and "toolbar" in src, "hover-tray must set role='toolbar'"
    assert "aria-label" in src, "hover-tray must set aria-label"


def test_hover_tray_position_absolute():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.hover-tray\s*\{[^}]*"
        r"position:\s*absolute"
        r"[^}]*top:\s*8px"
        r"[^}]*right:\s*0"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_hover_tray_fade_motion():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.hover-tray\s*\{[^}]*transition:\s*opacity\s+var\(--motion-hover\)"
    assert re.search(pattern, css, re.DOTALL)


def test_hover_icon_stagger():
    css = CSS_PATH.read_text(encoding="utf-8")
    # 30ms stagger per :nth-child
    assert re.search(r":nth-child\(1\)[^{]*\{[^}]*transition-delay:\s*0ms", css, re.DOTALL)
    assert re.search(r":nth-child\(2\)[^{]*\{[^}]*transition-delay:\s*30ms", css, re.DOTALL)
    assert re.search(r":nth-child\(3\)[^{]*\{[^}]*transition-delay:\s*60ms", css, re.DOTALL)


def test_success_feedback_copy_aria_live():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "Copied to clipboard" in src, "Missing aria-live announcement 'Copied to clipboard.'"


def test_success_feedback_regenerate_aria_live():
    src = JS_PATH.read_text(encoding="utf-8")
    assert "Regenerating response" in src, "Missing aria-live announcement 'Regenerating response.'"
