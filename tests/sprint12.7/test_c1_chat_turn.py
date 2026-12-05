"""Sprint 12.7 C1 -- Chat turn rendering tripwire."""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "chat-turn.css"
HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
RENDER_PATH = Path(__file__).resolve().parents[2] / "js" / "ui" / "chat-render.js"


def test_chat_turn_css_exists():
    assert CSS_PATH.exists()


def test_index_imports_chat_turn_css():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/chat-turn\.css"', html)


def test_chat_turn_uses_article_tag():
    src = RENDER_PATH.read_text(encoding="utf-8")
    # The render function must emit <article class="chat-turn" data-role="...">
    assert re.search(r'<article\s+class=["\']chat-turn["\']\s+data-role=', src) or \
           re.search(r'article.*?chat-turn.*?data-role', src, re.DOTALL), (
        "chat-render.js must emit <article class='chat-turn' data-role='...'>"
    )


def test_rail_above_body_block_layout():
    css = CSS_PATH.read_text(encoding="utf-8")
    # .chat-turn is block (not grid); .chat-rail renders ABOVE .chat-body
    pattern = r"\.chat-turn\s*\{[^}]*display:\s*block"
    assert re.search(pattern, css, re.DOTALL)


def test_user_body_zinc_300_135px():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.chat-turn\[data-role="user"\]\s+\.chat-body\s*\{[^}]*'
        r"font-size:\s*13\.5px"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_assistant_body_zinc_200_145px():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.chat-turn\[data-role="assistant"\]\s+\.chat-body\s*\{[^}]*'
        r"font-size:\s*14\.5px"
        r"[^}]*color:\s*var\(--zinc-200\)"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_role_change_hairline_user_after_assistant():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r'\.chat-turn\[data-role="assistant"\]\s*\+\s*\.chat-turn\[data-role="user"\]\s*\{[^}]*'
        r"border-top:\s*1px\s+solid\s+var\(--zinc-800\)"
    )
    assert re.search(pattern, css, re.DOTALL)


def test_streaming_dot_pulse_keyframe():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert re.search(r"@keyframes\s+dot-pulse", css), (
        "Missing @keyframes dot-pulse for streaming rail dot"
    )


# HYBRID compat contract tripwires (per C1 CQ CONCERN 11, IMPORTANT). These
# lock down the load-bearing affordance hooks that C6/C7 inherit. A
# future implementer who "simplifies" buildTurnShell by dropping legacyRoleClass
# would silently break message-affordances.js,
# file-diff-card, og-revert-pill, provenance-pill,
# fork-rewind-warning-pill, streaming, and dedup -- these tripwires red BEFORE
# that silent breakage ships. (message-edit-pencil retired at Sprint 12.7 C3b;
# message-action-menu retired at Sprint 12.7 C4b.)
def test_hybrid_compat_legacy_classes_emitted():
    src = RENDER_PATH.read_text(encoding="utf-8")
    # The article must carry the legacy chat-message class plus a per-role
    # legacy class (user-msg or ai-msg). The buildTurnShell factory emits these
    # via 'chat-turn chat-message ' + legacyRoleClass where legacyRoleClass
    # resolves to 'user-msg' or 'ai-msg'.
    assert re.search(r"chat-turn chat-message", src), (
        "buildTurnShell must emit 'chat-turn chat-message' on the article"
    )
    assert re.search(r"user-msg", src) and re.search(r"ai-msg", src), (
        "buildTurnShell must emit per-role legacy class (user-msg / ai-msg)"
    )


def test_data_msg_id_attribute_emitted():
    src = RENDER_PATH.read_text(encoding="utf-8")
    assert re.search(r"setAttribute\(['\"]data-msg-id['\"]", src), (
        "buildTurnShell must set data-msg-id on the article (affordance identity)"
    )


def test_data_streaming_attribute_emitted():
    src = RENDER_PATH.read_text(encoding="utf-8")
    assert re.search(r"data-streaming['\"]\s*,\s*['\"]true", src), (
        "buildTurnShell must set data-streaming='true' on .chat-rail when isStreaming"
    )
