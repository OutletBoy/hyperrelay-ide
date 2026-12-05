"""Sprint 12.7 C2 -- User bubble collapsible tripwire."""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "user-bubble.css"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
RENDER_PATH = Path(__file__).resolve().parents[2] / "js" / "ui" / "chat-render.js"
APP_PATH = Path(__file__).resolve().parents[2] / "js" / "app.js"


def test_user_bubble_css_exists():
    assert CSS_PATH.exists()


def test_index_imports_user_bubble_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/user-bubble\.css"', html)


def test_user_bubble_bg_zinc_900():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"\.user-bubble\s*\{[^}]*background:\s*var\(--zinc-900\)"
    assert re.search(pattern, css, re.DOTALL)


def test_collapsible_attribute():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r'\.user-bubble\[data-collapsible="true"\]\[data-expanded="false"\]'
    assert re.search(pattern, css)


def test_expand_chevron_rotates_on_expand():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.user-bubble\[data-expanded="true"\]\s+\.user-expand'
        r"[^{]*\{[^}]*transform:\s*rotate\(180deg\)"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_collapse_threshold_computed():
    src = RENDER_PATH.read_text(encoding="utf-8")
    # 6 lines at 13.5px * 1.6 line-height ~= 130px threshold
    assert re.search(r"13\.5\s*\*\s*1\.6\s*\*\s*6", src) or \
           re.search(r"COLLAPSE_THRESHOLD", src), (
        "User bubble collapse threshold (6 lines * 13.5px * 1.6) must be coded"
    )


# C2 CQ IMPORTANT-tier follow-up: tripwire on the fresh-send integration call
# in app.js. Without this, a future refactor of sendMessage that drops the
# inline applyUserBubbleCollapse call would silently regress the fresh-send
# auto-collapse with no test catching it -- exactly the failure mode the
# 4ef861b integration commit closed.
def test_app_js_fresh_send_integration_call():
    src = APP_PATH.read_text(encoding="utf-8")
    # Verify chatHistory.appendChild(userArticle) is followed (within 500 chars
    # to tolerate intervening comment blocks) by a window.applyUserBubbleCollapse
    # (userArticle) call.
    pattern = (
        r"chatHistory\.appendChild\(userArticle\)[\s\S]{0,500}?"
        r"window\.applyUserBubbleCollapse\(userArticle\)"
    )
    assert re.search(pattern, src), (
        "app.js must call window.applyUserBubbleCollapse(userArticle) after "
        "chatHistory.appendChild(userArticle) so fresh-sent long prompts "
        "auto-collapse without waiting for the global re-measure triggers"
    )
