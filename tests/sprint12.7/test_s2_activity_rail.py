"""Sprint 12.7 S2 -- Activity Rail tripwire."""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "styles" / "main.css"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"


def test_activity_rail_class_in_html():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r"class=\"[^\"]*\bactivity-rail\b", html), (
        "Activity rail must use .activity-rail component class"
    )


def test_rail_btn_class_used():
    html = HTML_PATH.read_text(encoding="utf-8")
    # At least 5 .rail-btn entries (Explorer / Search / Source Control / Account / Settings)
    matches = re.findall(r"class=\"[^\"]*\brail-btn\b", html)
    assert len(matches) >= 5, (
        f"Expected at least 5 .rail-btn entries (one per rail item); found {len(matches)}"
    )


def test_active_state_2px_vertical_bar():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.rail-btn\.active::before\s*\{[^}]*"
        r"width:\s*2px"
        r"[^}]*height:\s*18px"
        r"[^}]*background:\s*var\(--zinc-200\)"
    )
    assert re.search(pattern, css, re.DOTALL), (
        "Active rail-btn must show 2px vertical bar at left edge in zinc-200"
    )


def test_rail_hover_uses_motion_hover():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.rail-btn\s*\{[^}]*transition:[^;]*var\(--motion-hover\)"
    assert re.search(pattern, css, re.DOTALL), (
        ".rail-btn must transition at var(--motion-hover)"
    )
