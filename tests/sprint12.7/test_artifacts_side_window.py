"""Sprint 12.7 Pre-K4 Item 3 -- Artifacts side window Tier B tripwires.

Locks the design invariants captured in the LA-approved spec at
docs/superpowers/specs/2026-05-22-artifacts-side-window-design.md.
"""
from __future__ import annotations
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = ROOT / "index.html"
CSS_PATH = ROOT / "js" / "components" / "artifacts-sidebar.css"
JS_PATH = ROOT / "js" / "components" / "artifacts-sidebar.js"
CHAT_LIST_PATH = ROOT / "js" / "components" / "chat-list.js"


def test_css_file_exists():
    """The component-collocated stylesheet must exist (CLAUDE.md sec9)."""
    assert CSS_PATH.exists(), (
        f"missing component CSS at {CSS_PATH} -- "
        "CLAUDE.md sec9 requires per-component stylesheet"
    )


def test_no_position_fixed_or_absolute_in_artifact_css():
    """LA Constraint #1: 'No clipping into chat or any other window' --
    the artifact panel must be a flex member, never position:fixed/absolute.
    """
    css = CSS_PATH.read_text(encoding="utf-8") if CSS_PATH.exists() else ""
    assert not re.search(r"position\s*:\s*(fixed|absolute)", css, re.IGNORECASE), (
        "artifacts-sidebar.css must NOT use position:fixed/absolute "
        "(LA Constraint #1: no overlay)"
    )


def test_flex_member_invariants_in_css():
    """The wrapper must be display:flex (panel participates in the flex row,
    not float, not absolute, not grid-out-of-flow). LA revision 2026-05-22
    removed the prior 480px chat-content floor: chat shrinks freely so the
    artifact panel can always open and push the chat aside per LA verbatim
    ('we want it to open, just push the chat to the side to make room').
    """
    css = CSS_PATH.read_text(encoding="utf-8") if CSS_PATH.exists() else ""
    assert re.search(
        r"\.chat-and-artifact-wrapper[^{]*\{[^}]*display\s*:\s*flex",
        css, re.IGNORECASE | re.DOTALL,
    ), ".chat-and-artifact-wrapper must declare display: flex"


def test_artifact_panel_has_width_transition():
    """200ms width transition with ease-out (spec section 'Animation').
    prefers-reduced-motion handling is inherited from F2 universal block
    at styles/main.css:115-140 -- this file does not duplicate it.
    """
    css = CSS_PATH.read_text(encoding="utf-8") if CSS_PATH.exists() else ""
    assert re.search(
        r"\.artifacts-panel[^{]*\{[^}]*transition\s*:[^;]*width\s+200ms",
        css, re.IGNORECASE | re.DOTALL,
    ), ".artifacts-panel must declare transition: width 200ms ease-out"


def test_js_localstorage_round_trip_for_open_state():
    """LA Constraint #4: 'persists open/closed state across page refresh
    (localStorage)'. LA revision 2026-05-22 moved from a single global
    'hr.artifactsPanelOpen' key to per-chat keys 'hr.artifactsPanelOpen.<chatId>'
    so each chat remembers its own state. The JS must reference the
    hr.artifactsPanelOpen prefix and do a localStorage round-trip (get + set).
    """
    js = JS_PATH.read_text(encoding="utf-8") if JS_PATH.exists() else ""
    assert "hr.artifactsPanelOpen" in js, (
        "artifacts-sidebar.js must reference 'hr.artifactsPanelOpen' "
        "localStorage key prefix (per-chat keys are "
        "'hr.artifactsPanelOpen.<chatId>')"
    )
    assert "localStorage.getItem" in js, (
        "artifacts-sidebar.js must READ localStorage (per-chat panel state)"
    )
    assert "localStorage.setItem" in js, (
        "artifacts-sidebar.js must WRITE localStorage (per-chat panel state)"
    )


def test_js_localstorage_round_trip_for_width():
    """Splitter-set width persists per spec section 'Width + Splitter'."""
    js = JS_PATH.read_text(encoding="utf-8") if JS_PATH.exists() else ""
    assert "hr.artifactsPanelWidth" in js, (
        "artifacts-sidebar.js must reference 'hr.artifactsPanelWidth' "
        "localStorage key (splitter persistence)"
    )


def test_chat_switch_applies_per_chat_state():
    """LA revision 2026-05-22: per-chat panel state. switchChat() must invoke
    applyArtifactPanelForCurrentChat() after updating currentChat so the new
    chat's persisted open/closed state is applied. LA verbatim: 'switching
    to chats that had the window open it must remain at that state.'
    """
    chat_list = CHAT_LIST_PATH.read_text(encoding="utf-8") if CHAT_LIST_PATH.exists() else ""
    assert "applyArtifactPanelForCurrentChat" in chat_list, (
        "chat-list.js must invoke applyArtifactPanelForCurrentChat() in "
        "switchChat to apply the new chat's persisted panel state "
        "(LA verbatim: 'switching to chats that had the window open it "
        "must remain at that state')"
    )


def test_clamp_bounds_320_and_720_present_in_js():
    """Spec section 'Width + Splitter': clamp width to 320..720 px."""
    js = JS_PATH.read_text(encoding="utf-8") if JS_PATH.exists() else ""
    assert "320" in js and "720" in js, (
        "artifacts-sidebar.js must reference both 320 (min) and 720 (max) "
        "splitter clamp bounds"
    )


def test_index_html_uses_flex_wrapper_not_overlay():
    """The relocated #artifacts-sidebar must live INSIDE .chat-and-artifact-wrapper,
    not as a top-level overlay sibling. The wrapper element must exist.
    """
    html = HTML_PATH.read_text(encoding="utf-8") if HTML_PATH.exists() else ""
    assert "chat-and-artifact-wrapper" in html, (
        "index.html must contain a .chat-and-artifact-wrapper flex container"
    )
    # No inline position:fixed/absolute on #artifacts-sidebar (legacy overlay
    # styling must be removed from inline markup if it was ever present)
    artifact_match = re.search(
        r"id=[\"']artifacts-sidebar[\"'][^>]*style=[\"']([^\"']*)[\"']",
        html,
    )
    if artifact_match:
        inline_style = artifact_match.group(1)
        assert "position:fixed" not in inline_style.replace(" ", "").lower(), (
            "#artifacts-sidebar must not have inline position:fixed (legacy "
            "overlay residue)"
        )
        assert "position:absolute" not in inline_style.replace(" ", "").lower(), (
            "#artifacts-sidebar must not have inline position:absolute"
        )
