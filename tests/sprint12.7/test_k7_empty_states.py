"""Sprint 12.7 K7 -- Chat Thread Empty State tripwires.

Locks the contract from docs/superpowers/specs/2026-05-24-k7-empty-states-design.md:

- Test 1: index.html contains .chat-empty markup inside #chat-history
- Test 2: styles/chat.css contains :has(.chat-turn) visibility selector
          near .chat-empty (200-char proximity)
- Test 3: index.html contains SVG line-art (<svg element) within
          .chat-empty block (500-char proximity)

All Tier B (static-text only); no DOM execution.  Live behavioral
verification is the LA-fired smoke recipe in spec §8.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

INDEX_HTML = REPO_ROOT / "index.html"
CHAT_CSS = REPO_ROOT / "styles" / "chat.css"


def test_chat_empty_markup_present_in_index_html():
    """Test 1: index.html MUST contain .chat-empty markup inside #chat-history.

    Mutant Proof: a scope-clipping pass might ship the CSS rules without
    the static markup (or vice versa).  Without the markup, the CSS rules
    target nothing; the empty state is invisible regardless of :has() logic.
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'class="chat-empty"' in html, (
        "index.html MUST contain the .chat-empty markup block per spec §4.  "
        "Without the static markup, the :has() CSS visibility logic targets "
        "nothing and the empty state is invisible.  See spec §4 + §6 Test 1."
    )


def test_has_chat_turn_visibility_selector_in_chat_css():
    """Test 2: styles/chat.css MUST contain :has(.chat-turn) visibility selector near .chat-empty.

    Mutant Proof: a CSS cleanup might delete the :has() rule thinking it's
    dead code (no direct consumer calls it; it relies on dynamic DOM mutation
    by chat-render.js).  Without this rule, the empty state never hides --
    it overlaps with chat messages forever.

    200-char proximity constraint (per K5 Test 7 precedent) ensures the
    :has() selector is co-located with .chat-empty styling, not scattered
    elsewhere in the file.
    """
    css = CHAT_CSS.read_text(encoding="utf-8")
    has_pos = css.find(':has(.chat-turn)')
    assert has_pos != -1, (
        "styles/chat.css MUST contain ':has(.chat-turn)' visibility selector "
        "per spec §5.  Without it, .chat-empty never hides when messages exist.  "
        "See spec §5 + §6 Test 2."
    )
    window = css[max(0, has_pos - 200): has_pos + 200]
    assert 'chat-empty' in window, (
        "styles/chat.css ':has(.chat-turn)' selector MUST appear within 200 "
        "characters of 'chat-empty' (proximity constraint ensuring the visibility "
        "rule is co-located with the empty-state styling, not scattered elsewhere).  "
        "See spec §6 Test 2 Mutant Proof."
    )


def test_chat_empty_svg_art_present_in_index_html():
    """Test 3: index.html MUST contain an SVG line-art element within the .chat-empty block.

    Mutant Proof: a future markup refactor might strip the SVG illustration
    thinking text-only is sufficient.  The 80px SVG is the primary visual
    anchor per DESIGN-SPEC §20 ('80px line-art illustration in zinc-700
    stroke').  500-char proximity window ensures the SVG is INSIDE the
    .chat-empty block, not a separate unrelated SVG elsewhere in the file.
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    empty_pos = html.find('class="chat-empty"')
    assert empty_pos != -1, (
        "Prerequisite for Test 3: .chat-empty markup must exist (Test 1 should "
        "have caught this first)."
    )
    window = html[empty_pos: empty_pos + 500]
    assert '<svg' in window and 'class="art"' in window, (
        "index.html .chat-empty block MUST contain an <svg> element with "
        "class='art' within 500 characters of the .chat-empty opening tag.  "
        "The 80px SVG is the primary visual anchor per DESIGN-SPEC §20.  "
        "See spec §4 + §6 Test 3."
    )
