"""Sprint 12.7 F1 -- Design Token Declaration Tripwire.

Asserts every locked token from DESIGN-SPEC.md Section 1 + Section 21 is declared
in styles/main.css with the EXACT hex / curve / timing value.

Tier B static-text tripwire per universal-test-discipline. Pure regex match against
the CSS source. No browser, no JS, no rendering.
"""
import re
from pathlib import Path

CSS_PATH = Path(__file__).resolve().parents[2] / "styles" / "main.css"

# DESIGN-SPEC.md Section 1 -- Zinc surface family
ZINC_TOKENS = {
    "--zinc-950": "#0d0d0f",
    "--zinc-900": "#1a1a1d",
    "--zinc-880": "#1d1d20",
    "--zinc-850": "#202024",
    "--zinc-800": "#27272a",
    "--zinc-750": "#2f2f33",
    "--zinc-700": "#3f3f46",
    "--zinc-600": "#52525b",
    "--zinc-500": "#71717a",
    "--zinc-400": "#a1a1aa",
    "--zinc-300": "#d4d4d8",
    "--zinc-200": "#e4e4e7",
    "--zinc-100": "#f4f4f5",
}

# DESIGN-SPEC.md Section 1 -- Rose destructive family
ROSE_TOKENS = {
    "--rose-300": "#fda4af",
    "--rose-400": "#fb7185",
    "--rose-500": "#f43f5e",
}

# Rose tints use rgba values, not hex
ROSE_RGBA_TOKENS = {
    "--rose-tint-04": "rgba(244, 63, 94, 0.04)",
    "--rose-tint-08": "rgba(244, 63, 94, 0.08)",
    "--rose-rule": "rgba(244, 63, 94, 0.35)",
}

# DESIGN-SPEC.md Section 1 -- Green additive family
GREEN_TOKENS = {
    "--green-300": "#86efac",
    "--green-400": "#4ade80",
}

# DESIGN-SPEC.md Section 21 -- Motion token system
MOTION_TOKENS = {
    "--motion-press": "80ms ease-out",
    "--motion-hover": "180ms ease-out",
    "--motion-base": "200ms cubic-bezier(.4, 0, .2, 1)",
    "--motion-modal": "200ms cubic-bezier(0.2, 0.7, 0.2, 1)",
    "--motion-pill": "220ms cubic-bezier(.4, 0, .2, 1)",
}

# DESIGN-SPEC.md Section 1 -- Typography stacks
TYPE_TOKENS = {
    "--sans": 'ui-sans-serif, system-ui, -apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif',
    "--mono": 'ui-monospace, "JetBrains Mono", "SF Mono", Menlo, Consolas, monospace',
}


def _css_text():
    return CSS_PATH.read_text(encoding="utf-8")


def _assert_token(token, value, css):
    # Allow flexible whitespace + optional trailing semicolon
    # Pattern: --token-name : value (with possible whitespace variations)
    pattern = rf"{re.escape(token)}\s*:\s*{re.escape(value)}\s*;"
    assert re.search(pattern, css), (
        f"Missing token declaration: {token}: {value};\n"
        f"Expected in: {CSS_PATH}"
    )


def test_zinc_tokens_declared():
    css = _css_text()
    for token, value in ZINC_TOKENS.items():
        _assert_token(token, value, css)


def test_rose_tokens_declared():
    css = _css_text()
    for token, value in ROSE_TOKENS.items():
        _assert_token(token, value, css)


def test_rose_rgba_tokens_declared():
    css = _css_text()
    for token, value in ROSE_RGBA_TOKENS.items():
        _assert_token(token, value, css)


def test_green_tokens_declared():
    css = _css_text()
    for token, value in GREEN_TOKENS.items():
        _assert_token(token, value, css)


def test_motion_tokens_declared():
    css = _css_text()
    for token, value in MOTION_TOKENS.items():
        _assert_token(token, value, css)


def test_type_tokens_declared():
    css = _css_text()
    for token, value in TYPE_TOKENS.items():
        _assert_token(token, value, css)


def test_tokens_in_root_selector():
    """All tokens MUST be declared under :root (not scoped to a component)."""
    css = _css_text()
    # Find the :root block (greedy match through closing brace)
    root_match = re.search(r":root\s*\{([^}]+)\}", css, re.DOTALL)
    assert root_match, "Missing :root selector in main.css"
    root_body = root_match.group(1)
    # Spot-check a few tokens are inside the :root block
    for spot in ["--zinc-950", "--rose-500", "--motion-modal", "--sans"]:
        assert spot in root_body, f"Token {spot} not inside :root block"
