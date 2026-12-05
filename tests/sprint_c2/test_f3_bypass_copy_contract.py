"""C2 Slice F3 -- bypass consent + badge copy contract tripwires.

Tier B static-text source-introspection (no JS runner). Locks the user-facing
copy for the bypass consent modal + danger badge against the F3 content
contract: every constant exists and is non-empty, the modal body covers the
four required points (capability / what-still-holds / residual gap / exit),
the confirm word is exactly "bypass", and the module is ASCII-only (Windows
cp1252 console safety). Oracle: the F3 dispatch content contract.

Subject: js/components/bypass-consent-copy.js
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "js" / "components" / "bypass-consent-copy.js"
SRC = MODULE_PATH.read_text(encoding="utf-8")

EXPECTED_EXPORTS = [
    "BYPASS_MODAL_TITLE",
    "BYPASS_MODAL_BODY",
    "BYPASS_CONFIRM_INSTRUCTION",
    "BYPASS_CONFIRM_WORD",
    "BYPASS_CANCEL_LABEL",
    "BYPASS_ENABLE_LABEL",
    "BYPASS_BADGE_LABEL",
    "BYPASS_BADGE_ARIA_LABEL",
    "BYPASS_BADGE_TOOLTIP",
]

_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"|`([^`]*)`")


def _block(name):
    """Source text from `export const NAME` up to the next top-level
    `export const` (or EOF). Robust to multi-line array values."""
    marker = f"export const {name}"
    start = SRC.find(marker)
    assert start != -1, f"missing export: {name}"
    nxt = SRC.find("export const ", start + len(marker))
    return SRC[start: nxt if nxt != -1 else len(SRC)]


def _strings_in(block):
    """All non-empty quoted literals inside a block, in order."""
    return [s for tup in _QUOTED.findall(block) for s in tup if s.strip()]


# ---------------------------------------------------------------------------
# 1. Every constant exists and carries a non-empty string value.
# ---------------------------------------------------------------------------
def test_all_exports_present_and_non_empty():
    for name in EXPECTED_EXPORTS:
        block = _block(name)
        assert _strings_in(block), (
            f"{name} must export at least one non-empty string value (F3).")


# ---------------------------------------------------------------------------
# 2. The confirm word is exactly "bypass".
# ---------------------------------------------------------------------------
def test_confirm_word_is_exactly_bypass():
    block = _block("BYPASS_CONFIRM_WORD")
    m = re.search(r"BYPASS_CONFIRM_WORD\s*=\s*['\"`]([^'\"`]*)['\"`]", block)
    assert m, "could not parse the BYPASS_CONFIRM_WORD literal."
    assert m.group(1) == "bypass", (
        f"confirm word MUST be exactly 'bypass', got {m.group(1)!r} (F3).")


def test_confirm_instruction_names_the_word():
    instr = " ".join(_strings_in(_block("BYPASS_CONFIRM_INSTRUCTION"))).lower()
    assert "bypass" in instr, (
        "the confirm instruction MUST tell the user to type 'bypass' (F3).")


# ---------------------------------------------------------------------------
# 3. The modal body covers the four contract points. Keyword checks use
#    synonym groups so wording can be revised without the test going brittle.
# ---------------------------------------------------------------------------
def _body_text():
    return " ".join(_strings_in(_block("BYPASS_MODAL_BODY"))).lower()


def _has_any(text, needles):
    return any(n in text for n in needles)


def test_body_names_the_capability_granted():
    body = _body_text()
    # auto-runs code/commands ...
    assert _has_any(body, ["command", "code"]), (
        "body must name that the assistant runs code/commands (F3 point a).")
    # ... that can modify or delete files ...
    assert _has_any(body, ["delete", "modif", "change", "erase"]) and "file" in body, (
        "body must name that those commands can change/delete files (F3 point a).")
    # ... with no per-action approval.
    assert "ask" in body and _has_any(body, ["each", "before", "without", "every"]), (
        "body must name that there is no per-action approval (F3 point a).")


def test_body_names_what_still_holds():
    body = _body_text()
    assert _has_any(body, ["block", "remain"]), (
        "body must name that catastrophic commands stay blocked (F3 point b).")
    assert "security" in body, (
        "body must name that security settings still need approval (F3 point b).")
    assert _has_any(body, ["approval", "approve"]), (
        "body must name that approval is still required for those (F3 point b).")


def test_body_is_honest_about_the_residual_gap():
    body = _body_text()
    assert "terminal" in body, (
        "body must acknowledge real terminal execution (F3 point c).")
    assert _has_any(body, ["outside", "beyond"]), (
        "body must acknowledge reach beyond the workspace (F3 point c).")
    assert _has_any(body, ["workspace", "operating system", "os"]), (
        "body must name the OS/workspace boundary (F3 point c).")


def test_body_names_the_exit():
    body = _body_text()
    assert _has_any(body, ["select", "click"]), (
        "body must name the click/select exit action (F3 point d).")
    assert _has_any(body, ["standard", "default", "safe"]), (
        "body must name returning to the safe default mode (F3 point d).")
    assert _has_any(body, ["back", "return", "immediat", "instant"]), (
        "body must convey the return is immediate (F3 point d).")


# ---------------------------------------------------------------------------
# 4. Badge exit affordance -- aria-label + tooltip name the way out.
# ---------------------------------------------------------------------------
def test_badge_aria_names_the_exit_action():
    aria = " ".join(_strings_in(_block("BYPASS_BADGE_ARIA_LABEL"))).lower()
    assert _has_any(aria, ["turn off", "exit", "leave", "return", "disable"]), (
        "badge aria-label MUST name the one-click exit action (F3).")


def test_badge_tooltip_explains_and_offers_exit():
    tip = " ".join(_strings_in(_block("BYPASS_BADGE_TOOLTIP"))).lower()
    assert "bypass" in tip, "tooltip must say what bypass means (F3)."
    assert _has_any(tip, ["turn it off", "select", "click", "exit"]), (
        "tooltip must offer the way out (F3).")


# ---------------------------------------------------------------------------
# 5. Tone + encoding tripwires.
# ---------------------------------------------------------------------------
def test_module_is_ascii_only():
    try:
        SRC.encode("ascii")
    except UnicodeEncodeError as exc:
        raise AssertionError(f"non-ASCII byte in module (cp1252 hazard): {exc}")


def test_copy_has_no_exclamation_marks():
    copy = " ".join(_strings_in(SRC))  # quoted literals only, not code
    assert "!" not in copy, (
        "tone contract forbids exclamation marks in the copy (F3).")
