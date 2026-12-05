"""settings-phone -- Settings sheet at 390x844. Dispatch test 5 and REACHED cells.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf3b-settings-organized-finished-and-working-on-phone.md
Spec section 7. Nothing under #hr-phone-bar. Speech is reachable.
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
SECTION_IDS = (
    "model-providers",
    "behaviour",
    "chat-history",
    "compaction",
    "speech",
    "appearance",
    "sound",       # settingslift S7: split from Appearance
    "shortcuts",   # settingslift S7: split from Appearance
    "loop",
    "integrations",
    "agent-identity",
    "usage-cost",
    "advanced",
)
SPEECH_IDS = (
    "speech.voice",
    "speech.speed",
    "speech.pitch",
    "speech.volume",
    "speech.preview",
    "speech.read-thinking",
    "speech.read-tools",
    "speech.copy-log",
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


def _load(browser, server):
    harness.load_at(browser, server.url, PHONE, mobile=True)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for(
        "typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'",
        timeout=45,
    )
    return browser


@pytest.fixture
def phone(browser, server):
    _load(browser, server)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    return browser


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()" % json.dumps(selector)
    )
    return json.loads(raw) if raw else None


def _open_settings(browser):
    browser.eval("document.getElementById('hr-bar-settings').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=10)
    browser.wait_for(
        "document.querySelectorAll('#hr-sheet-body [data-settings-section]').length > 0",
        timeout=10,
    )


def _boxes_in_sheet(browser):
    """Surfaces that can paint over the bar: the sheet itself and the undo toast.

    Scrolled rows inside #hr-sheet-body report layout rects that extend past
    the clip; PF-1's gate measures the opened surface, not every descendant.
    """
    raw = browser.eval(
        """(function(){
          var bar = document.getElementById('hr-phone-bar');
          var sels = ['#hr-phone-sheet', '#settings-undo-toast',
                      '#hr-settings-phone-search', '.hr-settings-phone-back'];
          var out = [];
          sels.forEach(function (sel) {
            document.querySelectorAll(sel).forEach(function (n) {
              var s = getComputedStyle(n);
              if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return;
              var r = n.getBoundingClientRect();
              if (r.width < 1 || r.height < 1) return;
              out.push({
                id: n.id || '',
                attr: sel,
                top: r.top, bottom: r.bottom, left: r.left, right: r.right
              });
            });
          });
          return JSON.stringify({
            bar: bar ? bar.getBoundingClientRect() : null,
            boxes: out
          });
        })()"""
    )
    return json.loads(raw)


def _offenders_under_bar(payload):
    bar = payload["bar"]
    offenders = []
    for box in payload["boxes"]:
        hits = not (
            box["right"] <= bar["left"] + 1
            or box["left"] >= bar["right"] - 1
            or box["bottom"] <= bar["top"] + 3
            or box["top"] >= bar["bottom"] - 1
        )
        if hits:
            offenders.append("%s %s b=%.1f bar.top=%.1f" % (
                box["id"], box["attr"], box["bottom"], bar["top"]))
    return offenders


def test_level_a_lists_every_section_at_390x844(phone, browser):
    """Dispatch 1, REACHED: tapping Settings paints every catalog section."""
    _open_settings(browser)
    ids = json.loads(browser.eval(
        """(function(){
          var nodes = document.querySelectorAll('#hr-sheet-body [data-settings-section]');
          return JSON.stringify(Array.prototype.map.call(nodes, function (n) {
            return n.getAttribute('data-settings-section');
          }));
        })()"""
    ))
    for sid in SECTION_IDS:
        assert sid in ids, "Level A at 390x844 is missing section %s; got %s" % (sid, ids)


def test_speech_eight_controls_reachable_at_390x844(phone, browser):
    """Mandatory cell, REACHED: Speech's eight controls render on the phone."""
    _open_settings(browser)
    browser.eval(
        "document.querySelector('#hr-sheet-body [data-settings-section=\"speech\"]').click()"
    )
    browser.wait_for(
        "document.querySelector('[data-setting-id=\"speech.speed\"]') !== null",
        timeout=10,
    )
    for sid in SPEECH_IDS:
        assert browser.eval(
            "document.querySelector('[data-setting-id=%s]') !== null" % json.dumps(sid)
        ), "Speech control missing at 390x844: %s" % sid
        disabled = browser.eval(
            """(function(){
              var row = document.querySelector('[data-setting-id=%s]');
              var ctl = row && (row.querySelector('[role="switch"]')
                || row.querySelector('input') || row.querySelector('select')
                || row.querySelector('button'));
              return !ctl || ctl.disabled;
            })()""" % json.dumps(sid)
        )
        assert not disabled, "Speech control not interactive at 390x844: %s" % sid


def test_5_no_element_renders_under_the_phone_bar_at_390x844(phone, browser):
    """Dispatch 5: nothing in the Settings sheet sits under #hr-phone-bar."""
    _open_settings(browser)
    a_off = _offenders_under_bar(_boxes_in_sheet(browser))
    assert a_off == [], "Level A sat under #hr-phone-bar:\n  " + "\n  ".join(a_off)
    browser.eval(
        "document.querySelector('#hr-sheet-body [data-settings-section=\"speech\"]').click()"
    )
    browser.wait_for(
        "document.querySelector('[data-setting-id=\"speech.speed\"]') !== null",
        timeout=10,
    )
    b_off = _offenders_under_bar(_boxes_in_sheet(browser))
    assert b_off == [], "Level B sat under #hr-phone-bar:\n  " + "\n  ".join(b_off)
    bar = _rect(browser, "#hr-phone-bar")
    assert bar is not None
    sheet = _rect(browser, "#hr-phone-sheet")
    assert sheet is not None
    assert sheet["bottom"] <= bar["top"] + 3, "sheet bottom %s vs bar top %s" % (
        sheet["bottom"], bar["top"])


VISIBLE_HEIGHTS = """(function(sel){
  var out = [];
  document.querySelectorAll(sel).forEach(function (n) {
    var s = getComputedStyle(n);
    if (s.display === 'none' || s.visibility === 'hidden') return;
    var r = n.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return;
    out.push(Math.round(r.height * 10) / 10);
  });
  return JSON.stringify(out);
})(%s)"""


def _heights(browser, selector):
    return json.loads(browser.eval(VISIBLE_HEIGHTS % json.dumps(selector)))


def test_s1_settings_sheet_starts_at_the_top_with_no_strip(phone, browser):
    """settingslift S1 done-test: the phone Settings sheet is full height.

    Its top is the top of the screen (no strip of dead IDE above it), its
    bottom still sits on the bottom bar, the "tap outside" hint is not shown
    on a sheet that has no outside, and the section tiles are small (the LA,
    2026-09-23) while every tap target stays at least 44 px.
    """
    _open_settings(browser)
    try:
        browser.wait_for(
            "Math.abs(document.getElementById('hr-phone-sheet').getBoundingClientRect().top) < 0.5",
            timeout=5,
        )
    except Exception:
        pass
    sheet = _rect(browser, "#hr-phone-sheet")
    bar = _rect(browser, "#hr-phone-bar")
    assert abs(sheet["top"]) < 0.5, "a %.1f px strip shows above the Settings sheet" % sheet["top"]
    assert sheet["bottom"] <= bar["top"] + 3, (sheet, bar)
    assert _heights(browser, "#hr-sheet-hint") == [], "the tap-outside hint shows on a full sheet"
    cells = _heights(browser, "#hr-sheet-body .hr-settings-phone-cell")
    assert len(cells) == len(SECTION_IDS), cells
    assert all(44 <= h <= 60 for h in cells), "section tiles are not 44-60 px: %s" % cells
    for sel in ("#hr-settings-phone-search", "#hr-sheet-close"):
        got = _heights(browser, sel)
        assert got and min(got) >= 44, "%s is under 44 px: %s" % (sel, got)


def test_5_neg_a_box_under_the_bar_fails_the_clip_operand(phone, browser):
    """Hard-rule 8: the clip check fails when a planted box sits under the bar."""
    _open_settings(browser)
    payload = json.loads(browser.eval(
        """(function(){
          var bar = document.getElementById('hr-phone-bar').getBoundingClientRect();
          var planted = {id:'planted', attr:'', top: bar.top + 4, bottom: bar.bottom - 4,
                         left: bar.left + 4, right: bar.right - 4};
          return JSON.stringify({bar: bar, boxes: [planted]});
        })()"""
    ))
    offenders = _offenders_under_bar(payload)
    assert len(offenders) >= 1, "negative: a planted under-bar box must fail the clip check"
