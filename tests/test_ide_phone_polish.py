"""PF-1 phonelayout-polish -- nothing clips at 390x844.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf1-phonelayout-polish-nothing-clips-at-390x844.md

Playwright is not installed on this machine (ModuleNotFoundError this turn).
Assertions run against tools/cdp/driver.py at 390x844 with touch, same as
tests/test_ide_phone_sheets.py.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)

# The five modes the plan names, plus the one-line descriptions the catalogue
# already ships. Talk-group rows also render; these five are the ones the LA
# saw overflowing.
MODE_ROWS = (
    ("Planning", "Reads and drafts an implementation plan; writes no code."),
    ("Ask First", "Proposes every edit and command for your approval."),
    ("Auto-Edit", "Edits apply automatically; commands and customizations still ask."),
    ("Full Auto", "Edits and commands run automatically; dangerous actions still ask."),
    ("Bypass", "Runs without stopping for approvals; catastrophic actions stay blocked."),
)

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _load(browser, server, size, mobile=True):
    expect_phone = size[0] <= 600 or (mobile and size[0] <= 900)
    harness.load_at(browser, server.url, size, mobile=mobile)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    if expect_phone:
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'", timeout=45)
    browser.wait_for("document.getElementById('mode-select') !== null", timeout=45)
    return browser


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()" % json.dumps(selector)
    )
    return json.loads(raw) if raw else None


def _displayed(browser, selector):
    return browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "if(!n) return false;"
        "var s=getComputedStyle(n);"
        "return s.display!=='none' && s.visibility!=='hidden' && s.opacity!=='0'"
        " && !n.hidden;})()"
        % json.dumps(selector)
    )


@pytest.fixture
def phone(browser, server):
    # Always reload. Skipping when innerWidth is already 390 races the
    # 1280 desktop tests that share this module-scoped Chrome: isPhone()
    # and the stylesheet can disagree for a frame, and chips read as visible.
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    return browser


def _open_mode_picker(browser):
    browser.eval("document.getElementById('mode-select').click()")


# ---------------------------------------------------------------------------
# Decision 1 -- Mode picker becomes a phone sheet
# ---------------------------------------------------------------------------

def test_mode_select_opens_a_mode_sheet_at_390x844(phone, browser):
    _open_mode_picker(browser)
    browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
    assert browser.eval("document.body.getAttribute('data-sheet')") == "mode"
    assert _displayed(browser, "#hr-phone-sheet")
    assert browser.eval("document.getElementById('hr-sheet-title').textContent") == "Mode"


def test_mode_control_hub_popover_is_not_shown_on_phone(phone, browser):
    """Negative for the phone operand of (phone -> sheet, else popover)."""
    _open_mode_picker(browser)
    browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
    assert not _displayed(browser, "#mode-control-hub")
    hidden = browser.eval(
        "(function(){var n=document.getElementById('mode-control-hub');"
        "return !n || n.hidden || getComputedStyle(n).display==='none';})()"
    )
    assert hidden


def test_mode_sheet_lists_each_mode_with_its_description(phone, browser):
    _open_mode_picker(browser)
    browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
    text = browser.eval("document.getElementById('hr-sheet-body').innerText")
    for name, subtitle in MODE_ROWS:
        assert name in text, "mode %r missing from the Mode sheet" % name
        assert subtitle in text, "description for %r missing" % name
    assert "Heartbeat" not in text


def test_mode_sheet_footer_is_the_active_llm_line(phone, browser):
    _open_mode_picker(browser)
    browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
    footer = browser.eval(
        "(function(){var n=document.getElementById('hr-sheet-footer');"
        "return n ? n.textContent : '';})()"
    )
    assert footer, "Mode sheet has no #hr-sheet-footer"
    assert "Active LLM" in footer or "ACTIVE LLM" in footer.upper()


def test_desktop_mode_picker_stays_a_popover_at_1280(browser, server):
    """Negative for the desktop operand of (phone -> sheet, else popover)."""
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    _open_mode_picker(browser)
    browser.wait_for(
        "(function(){var n=document.getElementById('mode-control-hub');"
        "if(!n || n.hidden) return false;"
        "var s=getComputedStyle(n);"
        "return s.display!=='none' && s.visibility!=='hidden';})()",
        timeout=10,
    )
    assert browser.eval("document.body.getAttribute('data-sheet')") != "mode"
    assert not _displayed(browser, "#hr-phone-sheet")


def _open_model_sheet(browser):
    browser.eval("document.getElementById('hr-bar-model').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'model'", timeout=10)


# ---------------------------------------------------------------------------
# Decision 2 -- Thinking / Temperature / Role move into the Model sheet
# ---------------------------------------------------------------------------

def test_model_sheet_hosts_thinking_temperature_role(phone, browser):
    _open_model_sheet(browser)
    assert _displayed(browser, "#hr-phone-sheet")
    assert browser.eval("document.getElementById('hr-sheet-title').textContent") == "Model"
    browser.wait_for("document.getElementById('hr-sheet-llm') !== null", timeout=10)
    browser.wait_for(
        "document.querySelector('#hr-sheet-llm .mch-row-thinking,"
        "#hr-sheet-llm .mch-row-temperature,#hr-sheet-llm .mch-row-role,"
        "#hr-sheet-llm .mch-llm-placeholder,#hr-sheet-llm .mch-row-loading') !== null",
        timeout=20,
    )
    host = browser.eval(
        "document.getElementById('hr-sheet-llm').closest('#hr-phone-sheet') !== null"
    )
    assert host, "LLM controls must live inside #hr-phone-sheet, not the composer"


def test_mode_sheet_does_not_host_thinking_temperature_role(phone, browser):
    """Negative: moving the strip into Model must not leave a copy on Mode."""
    _open_mode_picker(browser)
    browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
    found = browser.eval(
        "document.querySelector('#hr-phone-sheet .mch-row-thinking,"
        "#hr-phone-sheet .mch-row-temperature,#hr-phone-sheet .mch-row-role') !== null"
    )
    assert not found


def test_composer_on_phone_keeps_attach_text_send(phone, browser):
    assert _displayed(browser, ".composer-input .attach")
    assert _displayed(browser, "#prompt-input")
    assert _displayed(browser, "#send-btn")


def test_mode_select_stays_visible_on_phone(phone, browser):
    """Negative for the :not(#mode-select) operand of the composer-controls hide."""
    assert _displayed(browser, "#mode-select")


def test_composer_chips_are_hidden_on_phone(phone, browser):
    """Negative: removing the .composer-chips hide leaves the tree/file chips on the bar."""
    browser.wait_for(
        "(function(){var n=document.querySelector('.composer-chips');"
        "return !n || getComputedStyle(n).display==='none';})()",
        timeout=10,
    )
    assert not _displayed(browser, ".composer-chips")


def test_composer_hint_is_hidden_on_phone(phone, browser):
    """Negative: removing the .composer-hint hide leaves the hint on the bar."""
    browser.wait_for(
        "(function(){var n=document.querySelector('.composer-hint');"
        "return !n || getComputedStyle(n).display==='none';})()",
        timeout=10,
    )
    assert not _displayed(browser, ".composer-hint")


def test_composer_relay_and_model_selectors_are_hidden_on_phone(phone, browser):
    """Negative: the strip's selectors leave the composer with the chips."""
    assert not _displayed(browser, "#target-selector")
    assert not _displayed(browser, "#chat-model-selector")


def test_composer_strip_stays_visible_at_1280(browser, server):
    """Negative for the desktop operand of (phone hides strip, else composer keeps it)."""
    _load(browser, server, DESKTOP, mobile=False)
    assert _displayed(browser, ".composer-controls")
    assert _displayed(browser, ".composer-chips")
    assert _displayed(browser, "#target-selector")


# ---------------------------------------------------------------------------
# Done-test -- every sheet/popover at 390x844 stays inside the viewport
# and off the phone bar. Two tests so each AND operand can fail alone.
# ---------------------------------------------------------------------------

SHEETS = ("closed", "files", "dashboard", "settings", "model", "mode")


def _open_state(browser, which):
    if which == "closed":
        browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
        return
    if which == "mode":
        _open_mode_picker(browser)
        browser.wait_for("document.body.getAttribute('data-sheet') === 'mode'", timeout=10)
        return
    button = {
        "files": "hr-bar-files",
        "dashboard": "hr-bar-dashboard",
        "settings": "hr-bar-settings",
        "model": "hr-bar-model",
    }[which]
    browser.eval("document.getElementById(%s).click()" % json.dumps(button))
    browser.wait_for("document.body.getAttribute('data-sheet') === %s" % json.dumps(which), timeout=10)
    if which == "files":
        browser.wait_for(
            "(function(){var ex=document.querySelector('.file-explorer');"
            "var bar=document.getElementById('hr-phone-bar');"
            "if(!ex||!bar) return false;"
            "var er=ex.getBoundingClientRect(), br=bar.getBoundingClientRect();"
            "return Math.abs(er.bottom - br.top) <= 3;})()",
            timeout=10,
        )


def _surface_boxes(browser):
    """The sheets/popovers this slice opens, plus composer and chat head.

    Off-canvas desktop furniture (orchestra, autopilot, a translated-away
    Files explorer) is not a popover we opened and is not in this list.
    """
    raw = browser.eval(
        """(function(){
          var sheet = document.body.getAttribute('data-sheet') || '';
          var sels = ['.composer', '.chat-head', '#hr-phone-sheet',
                      '#mode-control-hub', '[role="dialog"]'];
          if (sheet === 'files') { sels.push('.file-explorer'); }
          var seen = [];
          var out = [];
          sels.forEach(function (sel) {
            document.querySelectorAll(sel).forEach(function (n) {
              if (seen.indexOf(n) >= 0) return;
              seen.push(n);
              var s = getComputedStyle(n);
              if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return;
              if (n.hidden) return;
              var r = n.getBoundingClientRect();
              if (r.width < 1 || r.height < 1) return;
              out.push({
                tag: n.tagName,
                id: n.id || '',
                cls: String(n.className || '').slice(0, 80),
                left: r.left, top: r.top, right: r.right, bottom: r.bottom
              });
            });
          });
          return JSON.stringify(out);
        })()"""
    )
    return json.loads(raw)


def _fmt(box):
    return "%s#%s.%s @ l=%.1f t=%.1f r=%.1f b=%.1f" % (
        box["tag"], box["id"], box["cls"],
        box["left"], box["top"], box["right"], box["bottom"],
    )


def test_no_element_exceeds_the_viewport_when_every_sheet_is_open(phone, browser):
    vw, vh = PHONE
    offenders = []
    for which in SHEETS:
        _open_state(browser, which)
        for box in _surface_boxes(browser):
            if (box["left"] < -1 or box["top"] < -1
                    or box["right"] > vw + 1 or box["bottom"] > vh + 1):
                offenders.append("%s: %s" % (which, _fmt(box)))
    assert offenders == [], "opened surfaces overflowed the 390x844 viewport:\n  " + "\n  ".join(offenders)


def test_nothing_intersects_the_phone_bar_when_every_sheet_is_open(phone, browser):
    offenders = []
    for which in SHEETS:
        _open_state(browser, which)
        bar = _rect(browser, "#hr-phone-bar")
        assert bar is not None
        for box in _surface_boxes(browser):
            if box["id"] in ("hr-phone-bar", "hr-phone-scrim"):
                continue
            hits = not (
                box["right"] <= bar["left"] + 1
                or box["left"] >= bar["right"] - 1
                or box["bottom"] <= bar["top"] + 3
                or box["top"] >= bar["bottom"] - 1
            )
            if hits:
                offenders.append("%s: %s" % (which, _fmt(box)))
    assert offenders == [], "opened surfaces intersected #hr-phone-bar:\n  " + "\n  ".join(offenders)
