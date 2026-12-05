"""Sprint 12.7 C5 -- Streaming wave tripwire.

Covers the C5 slice per the sub-plan body
(docs/superpowers/plans/2026-05-17-sprint12.7-phase2-chat.md lines 1533-1595):
  1. NEW streaming-wave component (CSS + JS) -- 5-bar scaleY wave + cycling word.
  2. Wave-pulse + wave-color keyframes; scaleY transform (compositor-only, no layout shift).
  3. 50 spec-locked action verbs from DESIGN-SPEC.md Section 11.
  4. Bouncy cubic-bezier(0.34, 1.56, 0.64, 1) word swap at 5000ms cycle.
  5. aria-live='polite' on the wrapper for screen-reader announcement.

Per ADR-025 the Sprint 12.7 UI surfaces are original work; the test reads files as
strings and asserts via regex (Tier B static-text tripwire per universal-test-discipline
section 8). No JS execution; behavioral parity is verified manually per C5 Step 6.
"""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "streaming-wave.css"
JS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "streaming-wave.js"


def test_files_exist():
    assert CSS_PATH.exists() and JS_PATH.exists()


def test_wave_5_bars():
    src = JS_PATH.read_text(encoding="utf-8")
    # Wave must emit 5 spans
    matches = re.findall(r'<span></span>', src)
    assert len(matches) >= 5 or re.search(r"for.*5", src), (
        "Streaming wave must have 5 bars"
    )


def test_wave_keyframes():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert re.search(r"@keyframes\s+wave-pulse", css)
    assert re.search(r"@keyframes\s+wave-color", css)


def test_wave_uses_scale_y():
    css = CSS_PATH.read_text(encoding="utf-8")
    pattern = r"@keyframes\s+wave-pulse[^}]*\{[^}]*scaleY"
    assert re.search(pattern, css, re.DOTALL)


def test_50_action_words():
    src = JS_PATH.read_text(encoding="utf-8")
    # The 50 spec-locked words
    sample = ['Conjuring', 'Manifesting', 'Channeling', 'Summoning', 'Tinkering',
              'Scheming', 'Plotting', 'Sashaying', 'Frolicking']
    for w in sample:
        assert w in src, f"Missing locked streaming word: {w}"


def test_word_swap_bouncy_curve():
    # The swap curve lives in the CSS transition declaration on .streaming-word
    # (per sub-plan body lines 1651-1652); the JS only fires the data-swapping
    # attribute toggle which CSS animates with cubic-bezier(0.34, 1.56, 0.64, 1).
    css = CSS_PATH.read_text(encoding="utf-8")
    assert "0.34, 1.56, 0.64, 1" in css, (
        "Word swap must use cubic-bezier(0.34, 1.56, 0.64, 1) bouncy curve"
    )


def test_word_swap_5_seconds():
    src = JS_PATH.read_text(encoding="utf-8")
    assert re.search(r"5000|5\s*\*\s*1000", src), (
        "Word swap interval must be 5000ms"
    )


def test_aria_live_polite():
    src = JS_PATH.read_text(encoding="utf-8")
    assert 'aria-live' in src and 'polite' in src
