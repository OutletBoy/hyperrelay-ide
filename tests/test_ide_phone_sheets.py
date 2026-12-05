"""phonelayout slice 1 -- chat-first bar and sheets at 390x844.

Plan: docs/PLANS/done/ide-phone/2026-09-18-phonelayout-slice1-the-chat-first-bottom-bar-and-sheets.md
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)
TAP_MIN = 44
SHEET_CLOSE_PX = 80
ITEMS = (
    ("hr-bar-files", "Files"),
    ("hr-bar-dashboard", "Loop"),
    ("hr-bar-settings", "Settings"),
    ("hr-bar-model", "Model"),
)
# Every sheet the bar can open, with the id of the handle that drags it shut
# and the id of the button that closes it without any gesture at all. Files is
# the CSS-rehomed .file-explorer and carries its own pair; the other three
# share #hr-phone-sheet.
SHEETS = (
    ("hr-bar-settings", "settings", "#hr-sheet-handle", "#hr-sheet-close"),
    ("hr-bar-dashboard", "dashboard", "#hr-sheet-handle", "#hr-sheet-close"),
    ("hr-bar-model", "model", "#hr-sheet-handle", "#hr-sheet-close"),
    ("hr-bar-files", "files", "#hr-files-sheet-handle", "#hr-files-sheet-close"),
)
HINT_KEY = "hr-phone-sheet-hint"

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
        browser.wait_for(
            "typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'",
            timeout=45,
        )
    browser.wait_for("document.querySelectorAll('.file-explorer [data-path]').length > 0", timeout=45)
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
        "return s.display!=='none' && s.visibility!=='hidden' && s.opacity!=='0';})()"
        % json.dumps(selector)
    )


@pytest.fixture
def phone(browser, server):
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    # The way-out hint is a once-per-browser thing and this browser is reused
    # for the whole module. Start every test with it already dismissed so it
    # is not sitting in the sheet changing heights; the one test that is ABOUT
    # the hint clears this itself.
    browser.eval("localStorage.setItem(%s, 'done')" % json.dumps(HINT_KEY))
    return browser


def test_the_phone_bar_exists_at_390x844(phone, browser):
    assert _displayed(browser, "#hr-phone-bar")
    bar = _rect(browser, "#hr-phone-bar")
    inner = browser.eval("window.innerHeight")
    assert abs(bar["bottom"] - inner) <= 1, "bar bottom %s vs visible %s" % (bar["bottom"], inner)
    assert browser.eval("document.getElementById('hr-bar-chat')") is None
    assert browser.eval("document.getElementById('hr-bar-viewer')") is None
    for button_id, label in ITEMS:
        node = _rect(browser, "#" + button_id)
        assert node is not None, "%s missing" % button_id
        assert node["height"] >= TAP_MIN - 1, "%s is %s px tall" % (button_id, node["height"])
        text = browser.eval(
            "document.querySelector('#%s .hr-bar-label').textContent" % button_id)
        assert text == label, "%s label %r" % (button_id, text)


def _open(browser, button_id):
    browser.eval("document.getElementById(%s).click()" % json.dumps(button_id))
    browser.wait_for("document.body.hasAttribute('data-sheet')", timeout=10)


def test_files_opens_its_sheet(phone, browser):
    _open(browser, "hr-bar-files")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "files"
    browser.wait_for(
        "document.querySelector('.file-explorer').getBoundingClientRect().top < %d"
        % (PHONE[1] - 56),
        timeout=10,
    )
    explorer = _rect(browser, ".file-explorer")
    assert explorer["left"] >= -1 and explorer["width"] > 100
    assert explorer["top"] < PHONE[1] - 56


def test_loop_opens_its_sheet(phone, browser):
    _open(browser, "hr-bar-dashboard")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "dashboard"
    assert _displayed(browser, "#hr-phone-sheet")
    assert browser.eval("document.getElementById('hr-sheet-title').textContent") == "Loop"


def test_settings_opens_its_sheet(phone, browser):
    _open(browser, "hr-bar-settings")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "settings"
    assert browser.eval("document.getElementById('hr-sheet-title').textContent") == "Settings"


def test_model_opens_its_sheet(phone, browser):
    _open(browser, "hr-bar-model")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "model"
    assert browser.eval("document.getElementById('hr-sheet-title').textContent") == "Model"


def test_the_composer_stays_above_the_bar(phone, browser):
    composer = _rect(browser, ".composer")
    bar = _rect(browser, "#hr-phone-bar")
    assert composer["bottom"] <= bar["top"] + 1


def _grip(browser, selector):
    """Where a thumb would land on this drag surface, in viewport pixels."""
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "if(!n) return null;var r=n.getBoundingClientRect();"
        "if(!r.width || !r.height) return null;"
        "return JSON.stringify({x:r.left+r.width/2,y:r.top+Math.min(12,r.height/2)});})()"
        % json.dumps(selector)
    )
    assert raw, "no drag surface for %s" % selector
    return json.loads(raw)


def _drag(browser, selector, dy, steps=10, settle=0.02, start=None):
    """Drag through the browser own input pipeline. This is the whole point.

    >>> A dispatchEvent DRAG CANNOT FAIL, AND THAT IS WHY THIS FILE STOPPED
        USING IT. <<< A synthetic PointerEvent is handed straight to the
        listener. It never meets touch-action, no scroller can ever claim it,
        and no pointercancel can ever be produced -- so the old test passed
        whether or not a finger could close the sheet, and it did pass, for
        four rounds, while the sheets were shut on a real phone.

    Input.dispatchTouchEvent goes in as a real touch: Chrome hit-tests it,
    its gesture recogniser sees it, touch-action governs whether a scroller
    is allowed to take it, and a taken drag cancels the pointer exactly as it
    does on the device. MEASURED 2026-09-22 on this machine: the same 80px
    drag on #hr-sheet-handle produced pointercancel at +16px and left the
    sheet open before this slice, and ran through to pointerup and closed it
    after. test_without_touch_action_a_real_drag_cannot_close keeps that
    difference measurable.
    """
    point = start or _grip(browser, selector)
    x, y = point["x"], point["y"]
    browser.send("Input.dispatchTouchEvent", {
        "type": "touchStart",
        "touchPoints": [{"x": x, "y": y, "id": 1}],
    })
    time.sleep(settle)
    for step in range(1, steps + 1):
        browser.send("Input.dispatchTouchEvent", {
            "type": "touchMove",
            "touchPoints": [{"x": x, "y": y + (dy * step) / float(steps), "id": 1}],
        })
        time.sleep(settle)
    browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    time.sleep(0.15)


def _key(browser, key, code, vk):
    """A real key, down and up, through the same input pipeline as the touch."""
    for kind in ("rawKeyDown", "keyUp"):
        browser.send("Input.dispatchKeyEvent", {
            "type": kind, "key": key, "code": code,
            "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
        })
    time.sleep(0.1)


def _open_sheets_closed(browser):
    return not browser.eval("document.body.hasAttribute('data-sheet')")


def _settle(browser, handle):
    """Wait out the slide-up before measuring where the handle is.

    Files is the .file-explorer, which arrives on a 180ms transform. Reading
    its rect mid-flight aims the touch at where the handle WAS.
    """
    browser.wait_for(
        "(function(){var n=document.querySelector(%s);if(!n) return false;"
        "var r=n.getBoundingClientRect();"
        "return r.height > 0 && r.top > 0 && r.top < window.innerHeight - 120;})()"
        % json.dumps(handle),
        timeout=10,
    )
    time.sleep(0.25)


def _open_settled(browser, button_id, handle):
    _open(browser, button_id)
    _settle(browser, handle)


def test_a_sheet_closes_on_tap_outside(phone, browser):
    """The one way out that has always worked. Every sheet, not just settings."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        assert browser.eval("document.body.getAttribute('data-sheet')") == name
        browser.eval("document.getElementById('hr-phone-scrim').click()")
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)
    assert not _displayed(browser, "#hr-phone-sheet")


def test_tap_on_the_sheet_does_not_close(phone, browser):
    _open(browser, "hr-bar-settings")
    browser.eval("document.getElementById('hr-sheet-title').click()")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "settings"


def test_a_real_swipe_down_closes_every_sheet(phone, browser):
    """A REAL touch drag on the handle, on all four sheets.

    This is the test the LA report is about. It drives Input.dispatchTouchEvent
    and so it is subject to everything a finger is subject to.
    """
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        _drag(browser, handle, SHEET_CLOSE_PX)
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)


def test_without_touch_action_a_real_drag_cannot_close(phone, browser):
    """THE NEGATIVE ARM. Take the rule away and the guard above must go RED.

    Two things are controlled here at once. It proves the fix is what makes
    the drag work -- and it proves this suite is still driving REAL input,
    because a synthetic dispatchEvent drag closes the sheet with or without
    touch-action and would sail through. If this test ever fails, the swipe
    guard above has stopped being able to fail.
    """
    for button_id, name, handle, _close in SHEETS:
        browser.eval(
            "(function(){var s=document.getElementById('neg-arm')"
            " || document.createElement('style');"
            "s.id='neg-arm';s.textContent=%s+'{touch-action:auto !important}';"
            "document.head.appendChild(s);return true;})()"
            % json.dumps(handle)
        )
        try:
            _open_settled(browser, button_id, handle)
            _drag(browser, handle, SHEET_CLOSE_PX)
            assert browser.eval("document.body.getAttribute('data-sheet')") == name, (
                "%s closed on a real drag with touch-action forced back to auto. "
                "Either this drag is no longer real input, or something other "
                "than the gesture closed the sheet -- either way the swipe "
                "guard has stopped measuring the fix." % name
            )
        finally:
            browser.eval(
                "(function(){var s=document.getElementById('neg-arm');"
                "if(s) s.remove();return true;})()"
            )
            browser.eval("window.PhoneShell.closeSheet()")
            time.sleep(0.2)


def test_a_short_real_swipe_down_does_not_close(phone, browser):
    """40px is a fumble, not a dismissal. Ported to the real input path."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        _drag(browser, handle, 40)
        assert browser.eval("document.body.getAttribute('data-sheet')") == name
        browser.eval("window.PhoneShell.closeSheet()")
        time.sleep(0.2)


# ---------------------------------------------------------------- motion
#
# Plan: docs/PLANS/ide-phone/
#       2026-09-22-sheetmotion-the-sheet-must-follow-the-finger-and-animate-closed.md
#
# The LA, on the phone, after the swipe started working: "there is no
# animation, it looks bad, one second its open the next its closed". These
# cases measure the sheet's POSITION, frame by frame, through the same real
# touch pipeline as the swipe guard above -- never a dispatchEvent.

def _sheet_root(name):
    """The element that actually moves: Files is .file-explorer, the rest share one."""
    return ".file-explorer" if name == "files" else "#hr-phone-sheet"


def _ty(browser, selector):
    """The sheet's computed vertical offset in px, read off its transform matrix."""
    return browser.eval(
        "(function(){var n=document.querySelector(%s);if(!n) return null;"
        "return new DOMMatrixReadOnly(getComputedStyle(n).transform).m42;})()"
        % json.dumps(selector)
    )


def _touch_down_and_hold(browser, selector, dy, steps=12, settle=0.02):
    """A real finger that goes down, moves dy, and STAYS down. Returns the start."""
    point = _grip(browser, selector)
    x, y = point["x"], point["y"]
    browser.send("Input.dispatchTouchEvent", {
        "type": "touchStart", "touchPoints": [{"x": x, "y": y, "id": 1}],
    })
    time.sleep(settle)
    for step in range(1, steps + 1):
        browser.send("Input.dispatchTouchEvent", {
            "type": "touchMove",
            "touchPoints": [{"x": x, "y": y + (dy * step) / float(steps), "id": 1}],
        })
        time.sleep(settle)
    return point


def _touch_up(browser):
    browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def _start_frames(browser, selector):
    """Record the sheet's offset, its height, the open state and the scrim, every frame."""
    browser.eval(
        "(function(){var sel=%s;window.__frames=[];window.__framesOn=true;"
        "function tick(){var n=document.querySelector(sel);"
        "var s=document.getElementById('hr-phone-scrim');"
        "window.__frames.push({"
        "ty:n?new DOMMatrixReadOnly(getComputedStyle(n).transform).m42:null,"
        "h:n?n.offsetHeight:0,"
        "open:document.body.hasAttribute('data-sheet'),"
        "scrim:s?parseFloat(getComputedStyle(s).opacity):null});"
        "if(window.__framesOn) requestAnimationFrame(tick);}"
        "requestAnimationFrame(tick);return true;})()" % json.dumps(selector)
    )


def _stop_frames(browser):
    browser.eval("window.__framesOn=false")
    time.sleep(0.05)
    return json.loads(browser.eval("JSON.stringify(window.__frames)"))


def _assert_slid_off_then_closed(frames, name, how):
    """Every close looks the same: the sheet travels, reaches off-screen, THEN closes."""
    open_frames = [f for f in frames if f["open"] and f["h"]]
    assert open_frames, "%s (%s): no frame was recorded while the sheet was open" % (name, how)
    height = max(f["h"] for f in open_frames)
    furthest = max(f["ty"] for f in open_frames)
    assert furthest >= 0.85 * height, (
        "%s (%s): the sheet closed while it was still on screen -- furthest "
        "offset before the open state flipped was %.1fpx of a %dpx sheet. "
        "It vanished instead of sliding away." % (name, how, furthest, height)
    )
    travelling = [f for f in open_frames if 0.1 * height < f["ty"] < 0.85 * height]
    assert travelling, (
        "%s (%s): no frame caught the sheet between 10%% and 85%% of the way "
        "down -- it jumped, it did not animate. Offsets while open: %s"
        % (name, how, [round(f["ty"], 1) for f in open_frames])
    )
    assert not frames[-1]["open"], "%s (%s): the sheet never closed" % (name, how)


def test_mid_drag_the_sheet_follows_the_finger(phone, browser):
    """D1 + D3: with the finger still down, the sheet is where the finger is,
    and the dimmed backdrop has lightened in proportion."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        root = _sheet_root(name)
        _touch_down_and_hold(browser, handle, 60)
        time.sleep(0.1)
        try:
            ty = _ty(browser, root)
            scrim = browser.eval(
                "parseFloat(getComputedStyle(document.getElementById('hr-phone-scrim')).opacity)")
            assert abs(ty - 60) <= 8, (
                "%s: 60px into a real drag the sheet sits at translateY(%.1fpx); "
                "it is not following the finger" % (name, ty)
            )
            assert scrim < 0.99, (
                "%s: 60px into a drag the backdrop is still at opacity %.3f; "
                "it does not follow the sheet" % (name, scrim)
            )
        finally:
            _touch_up(browser)
            time.sleep(0.3)
            browser.eval("window.PhoneShell.closeSheet()")
            time.sleep(0.2)


def test_a_release_past_the_threshold_slides_off_then_closes(phone, browser):
    """D2: the release decides, then animates. The open state flips only once
    the sheet has left the screen, and not a frame before."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        _start_frames(browser, _sheet_root(name))
        _drag(browser, handle, SHEET_CLOSE_PX)
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)
        time.sleep(0.1)
        _assert_slid_off_then_closed(_stop_frames(browser), name, "swipe")


def test_a_short_release_springs_back_and_stays_open(phone, browser):
    """D2, the other branch: a 40px pull followed the finger, and on release
    the sheet goes back to rest and stays open."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        root = _sheet_root(name)
        _start_frames(browser, root)
        _drag(browser, handle, 40)
        browser.wait_for(
            "Math.abs(new DOMMatrixReadOnly(getComputedStyle("
            "document.querySelector(%s)).transform).m42) < 0.5" % json.dumps(root),
            timeout=5,
        )
        time.sleep(0.1)
        frames = _stop_frames(browser)
        assert browser.eval("document.body.getAttribute('data-sheet')") == name
        followed = max(f["ty"] for f in frames)
        assert followed >= 30, (
            "%s: a 40px pull never moved the sheet further than %.1fpx; "
            "there was nothing to spring back from" % (name, followed)
        )
        assert browser.eval(
            "document.querySelector(%s).style.transform" % json.dumps(root)) == "", (
            "%s: the sheet was left with an inline transform after it settled" % name
        )
        browser.eval("window.PhoneShell.closeSheet()")
        time.sleep(0.2)


def test_every_other_way_out_uses_the_same_slide(phone, browser):
    """D3: the close button, Escape and a tap on the dimmed area close with
    the same slide as the swipe, so every close looks the same."""
    ways = (
        ("close button", lambda b, close: b.eval(
            "document.querySelector(%s).click()" % json.dumps(close))),
        ("Escape", lambda b, close: _key(b, "Escape", "Escape", 27)),
        ("tap outside", lambda b, close: b.eval(
            "document.getElementById('hr-phone-scrim').click()")),
    )
    for button_id, name, handle, close in SHEETS:
        for how, act in ways:
            _open_settled(browser, button_id, handle)
            _start_frames(browser, _sheet_root(name))
            act(browser, close)
            browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)
            time.sleep(0.1)
            _assert_slid_off_then_closed(_stop_frames(browser), name, how)


def test_a_scroll_inside_the_body_scrolls_and_does_not_close(phone, browser):
    """The other polarity: the body must still scroll, and a scroll is not a close.

    The file tree is pre-scrolled so a downward drag has somewhere to go.
    """
    _open_settled(browser, "hr-bar-files", "#hr-files-sheet-handle")
    browser.eval(
        "(function(){var t=document.getElementById('file-tree');"
        "if(!t) return false;"
        "if(!document.getElementById('scroll-filler')){"
        "var f=document.createElement('div');f.id='scroll-filler';"
        "f.style.height='1200px';t.appendChild(f);}"
        "t.scrollTop=400;return t.scrollTop;})()"
    )
    before = browser.eval("document.getElementById('file-tree').scrollTop")
    assert before > 0, "the file tree did not take a scroll position to drag from"
    _drag(browser, "#file-tree", 120, steps=12)
    after = browser.eval("document.getElementById('file-tree').scrollTop")
    assert browser.eval("document.body.getAttribute('data-sheet')") == "files", (
        "a scroll inside the sheet body closed the sheet"
    )
    assert after < before, (
        "the sheet body did not scroll under a real drag (%s -> %s); "
        "touch-action has been taken away from the scroller" % (before, after)
    )


def test_the_close_button_closes_every_sheet(phone, browser):
    """The way out that depends on no gesture at all, and it is visible."""
    for button_id, name, handle, close in SHEETS:
        _open_settled(browser, button_id, handle)
        assert _displayed(browser, close), "%s has no visible close control" % name
        box = _rect(browser, close)
        assert box["height"] >= TAP_MIN - 1 and box["width"] >= TAP_MIN - 1, (
            "%s close control is %sx%s, under the %spx thumb target"
            % (name, box["width"], box["height"], TAP_MIN)
        )
        assert browser.eval(
            "document.querySelector(%s).getAttribute('aria-label')" % json.dumps(close)
        ), "%s close control has no accessible name" % name
        browser.eval("document.querySelector(%s).click()" % json.dumps(close))
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)


def test_the_handle_is_an_announced_keyboard_control(phone, browser):
    """It looks draggable, so it is a control, so it has a role, a name and a key."""
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        role = browser.eval(
            "document.querySelector(%s).getAttribute('role')" % json.dumps(handle))
        label = browser.eval(
            "document.querySelector(%s).getAttribute('aria-label')" % json.dumps(handle))
        tabindex = browser.eval(
            "document.querySelector(%s).getAttribute('tabindex')" % json.dumps(handle))
        hidden = browser.eval(
            "document.querySelector(%s).getAttribute('aria-hidden')" % json.dumps(handle))
        assert role == "button", "%s handle role is %r" % (name, role)
        assert label, "%s handle has no accessible name" % name
        assert tabindex == "0", "%s handle is not reachable by keyboard" % name
        assert hidden != "true", "%s handle is announced to nobody" % name
        browser.eval("document.querySelector(%s).focus()" % json.dumps(handle))
        assert browser.eval(
            "document.activeElement === document.querySelector(%s)" % json.dumps(handle)
        ), "%s handle did not take focus" % name
        _key(browser, "Enter", "Enter", 13)
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)


def test_escape_closes_every_sheet(phone, browser):
    for button_id, name, handle, _close in SHEETS:
        _open_settled(browser, button_id, handle)
        _key(browser, "Escape", "Escape", 27)
        browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)


def test_the_way_out_is_said_once_and_stays_dismissed(phone, browser):
    """A courtesy, not a banner: it shows until it is dismissed, then never.

    Settings fills the whole phone screen (settingslift s1, settings.css), so
    it has no outside to tap and never says so -- the hint is shown on the
    sheets that do have one (model, dashboard)."""
    browser.eval("localStorage.removeItem(%s)" % json.dumps(HINT_KEY))
    _open_settled(browser, "hr-bar-model", "#hr-sheet-handle")
    assert _displayed(browser, "#hr-sheet-hint"), "the first sheet said nothing"
    text = browser.eval("document.getElementById('hr-sheet-hint').textContent")
    assert "outside" in text.lower(), "the hint does not name the way out: %r" % text

    # the full-screen Settings sheet has no outside: no hint there, undismissed or not
    browser.eval("window.PhoneShell.closeSheet()")
    _open_settled(browser, "hr-bar-settings", "#hr-sheet-handle")
    assert not _displayed(browser, "#hr-sheet-hint"), "Settings has no outside to tap"

    # undismissed, it is still there on the next sheet that has an outside
    browser.eval("window.PhoneShell.closeSheet()")
    _open_settled(browser, "hr-bar-dashboard", "#hr-sheet-handle")
    assert _displayed(browser, "#hr-sheet-hint")

    browser.eval("document.getElementById('hr-sheet-hint-ok').click()")
    time.sleep(0.2)
    assert not _displayed(browser, "#hr-sheet-hint")
    assert browser.eval("localStorage.getItem(%s)" % json.dumps(HINT_KEY)) == "done"

    browser.eval("window.PhoneShell.closeSheet()")
    _open_settled(browser, "hr-bar-model", "#hr-sheet-handle")
    assert not _displayed(browser, "#hr-sheet-hint"), "the hint came back after dismissal"


def test_tapping_the_open_item_closes(phone, browser):
    _open(browser, "hr-bar-files")
    browser.eval("document.getElementById('hr-bar-files').click()")
    browser.wait_for("!document.body.hasAttribute('data-sheet')", timeout=10)


def test_desktop_at_1280_has_no_phone_bar(browser, server):
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert not _displayed(browser, "#hr-phone-bar")
    assert not _displayed(browser, "#hr-phone-sheet")
    rail = _rect(browser, ".activity-rail")
    assert rail and rail["width"] > 0
    harness.assert_explorer_is_desktop_column(browser)
