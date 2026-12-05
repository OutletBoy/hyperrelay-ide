"""dashboardux slice 1 -- one-column phone dashboard shell at 390x844.

Plan: docs/PLANS/done/ide-phone/2026-09-18-dashboardux-slice1-the-one-column-phone-dashboard-shell.md
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_dashboard_phone_harness as harness  # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)
TAP_MIN = 44
SHEET_CLOSE_PX = 80

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


@pytest.fixture(scope="module")
def server():
    html = harness.render_live_html()
    instance = harness.Server(html)
    instance.start()
    try:
        yield instance
    finally:
        instance.stop()


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _load(browser, url, size, mobile=True, query=""):
    browser.set_viewport(size[0], size[1], mobile=mobile)
    browser.navigate(url + query)
    browser.wait_for("document.querySelector('.page')", timeout=45)
    return browser


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()"
        % json.dumps(selector)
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
    _load(browser, server.url, PHONE)
    return browser


def test_the_standalone_page_is_one_column_at_390x844(phone, browser):
    assert browser.eval("document.documentElement.getAttribute('data-dash-shell')") == "phone"
    assert _displayed(browser, "#hr-dash-bar")
    bar = _rect(browser, "#hr-dash-bar")
    inner = browser.eval("window.innerHeight")
    assert abs(bar["bottom"] - inner) <= 1, "bar bottom %s vs visible %s" % (bar["bottom"], inner)
    # VIEW_DEFAULT is CHATS; .mcstrip and .cols live in the LOOP view.
    # The geometric proof only holds on the view that actually paints them.
    browser.eval("document.getElementById('hr-dash-bar-loop').click()")
    cols = browser.eval(
        """(function(){
          var c=document.querySelector('.cols');
          if(!c || c.children.length<2) return JSON.stringify({ok:true, reason:'no-cols'});
          var a=c.children[0].getBoundingClientRect();
          var b=c.children[1].getBoundingClientRect();
          return JSON.stringify({ok: b.top >= a.bottom - 1, a:a, b:b});
        })()"""
    )
    stacked = json.loads(cols)
    assert stacked["ok"], stacked
    strip = _rect(browser, ".mcstrip")
    assert (strip["bottom"] - strip["top"]) > 56, "strip still a single clipped row: %s" % strip


def test_the_standalone_bar_has_chat_and_loop(phone, browser):
    for button_id, label, view in (
        ("hr-dash-bar-chats", "Chat", "chats"),
        ("hr-dash-bar-loop", "Loop", "loop"),
    ):
        node = _rect(browser, "#" + button_id)
        assert node is not None, "%s missing" % button_id
        assert node["height"] >= TAP_MIN - 1, "%s is %s px tall" % (button_id, node["height"])
        text = browser.eval(
            "document.querySelector('#%s .hr-dash-bar-label').textContent" % button_id)
        assert text == label, "%s label %r" % (button_id, text)
    browser.eval("document.getElementById('hr-dash-bar-loop').click()")
    assert browser.eval("document.documentElement.getAttribute('data-active-view')") == "loop"
    assert _displayed(browser, "#view-loop")
    browser.eval("document.getElementById('hr-dash-bar-chats').click()")
    assert browser.eval("document.documentElement.getAttribute('data-active-view')") == "chats"
    assert _displayed(browser, "#view-chats")


def test_the_top_viewswitch_is_hidden_on_phone(phone, browser):
    assert browser.eval("document.querySelector('.viewswitch')") is not None
    assert not _displayed(browser, ".viewswitch")


def test_a_panel_collapses_on_its_title(phone, browser):
    assert browser.eval("document.querySelector('section.panel')") is not None
    browser.eval(
        "document.querySelector('section.panel .hr-dash-fold').click()"
    )
    assert browser.eval(
        "document.querySelector('section.panel').getAttribute('data-collapsed')"
    ) == "true"
    assert browser.eval(
        "document.querySelector('section.panel .hr-dash-fold').textContent"
    ) == "Show"


def test_a_collapsed_panel_opens_on_its_title(phone, browser):
    browser.eval("document.querySelector('section.panel .hr-dash-fold').click()")
    browser.eval("document.querySelector('section.panel .hr-dash-fold').click()")
    assert browser.eval(
        "document.querySelector('section.panel').getAttribute('data-collapsed')"
    ) in (None, "")
    assert browser.eval(
        "document.querySelector('section.panel .hr-dash-fold').textContent"
    ) == "Hide"


def test_tapping_a_copy_control_does_not_collapse(phone, browser):
    exists = browser.eval("!!document.querySelector('section.panel .copy')")
    assert exists, (
        "fixture page has no section.panel .copy -- "
        "copy_command in dashboard_render.py (around line 222) is how "
        "that control is minted; this operand cannot skip"
    )
    browser.eval("document.querySelector('section.panel .copy').click()")
    assert browser.eval(
        "document.querySelector('section.panel').getAttribute('data-collapsed')"
    ) in (None, "")


def test_collapse_state_survives_a_live_morph(phone, browser):
    key = browser.eval(
        "document.querySelector('section.panel[data-live-region]')"
        ".getAttribute('data-live-region')"
    )
    assert key, "fixture has no panel() card with data-live-region"
    browser.eval(
        "document.querySelector('section.panel[data-live-region] .hr-dash-fold').click()"
    )
    browser.eval(
        "document.querySelector('section.panel[data-live-region]').dispatchEvent("
        "new Event('hr-dash-remorph', {bubbles:true}))"
    )
    sel = "[data-live-region=%s]" % json.dumps(key)
    assert browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? n.getAttribute('data-collapsed') : null;})()"
        % json.dumps(sel)
    ) == "true"


def _open_drawer(browser):
    browser.eval("document.documentElement.classList.add('sp-open')")
    browser.wait_for("document.documentElement.classList.contains('sp-open')", timeout=5)


def _drag(browser, selector, dy):
    browser.eval(
        """(function(sel, dy){
          var n = document.querySelector(sel);
          var r = n.getBoundingClientRect();
          var x = r.left + r.width/2;
          var y = r.top + Math.min(12, r.height/2);
          function fire(type, cy) {
            n.dispatchEvent(new PointerEvent(type, {
              bubbles: true, cancelable: true, clientX: x, clientY: cy,
              pointerId: 1, pointerType: 'touch'
            }));
          }
          fire('pointerdown', y);
          fire('pointermove', y + dy);
          fire('pointerup', y + dy);
        })(%s, %d)""" % (json.dumps(selector), dy)
    )


def test_the_drawer_closes_on_tap_outside(phone, browser):
    _open_drawer(browser)
    assert browser.eval(
        "getComputedStyle(document.querySelector('.sp-scrim')).pointerEvents"
    ) == "auto"
    browser.eval("document.querySelector('.sp-scrim').click()")
    browser.wait_for("!document.documentElement.classList.contains('sp-open')", timeout=10)


def test_tap_on_the_drawer_does_not_close(phone, browser):
    _open_drawer(browser)
    browser.eval("document.querySelector('.sp-bar').click()")
    assert browser.eval("document.documentElement.classList.contains('sp-open')")


def test_the_drawer_closes_on_swipe_down(phone, browser):
    _open_drawer(browser)
    _drag(browser, ".sp-drawer", SHEET_CLOSE_PX)
    browser.wait_for("!document.documentElement.classList.contains('sp-open')", timeout=10)


def test_a_short_swipe_down_does_not_close(phone, browser):
    _open_drawer(browser)
    _drag(browser, ".sp-drawer", 40)
    assert browser.eval("document.documentElement.classList.contains('sp-open')")


def test_embed_mode_hides_the_page_bar(browser, server):
    _load(browser, server.url, PHONE, query="?embed=sheet")
    assert browser.eval("document.documentElement.getAttribute('data-dash-embed')") == "sheet"
    assert not _displayed(browser, "#hr-dash-bar")
    assert _displayed(browser, ".viewswitch")


def test_desktop_at_1280_is_unchanged_by_this_slice(browser, server):
    _load(browser, server.url, DESKTOP, mobile=False)
    assert browser.eval("document.documentElement.getAttribute('data-dash-shell')") in (None, "")
    assert not _displayed(browser, "#hr-dash-bar")
    assert _displayed(browser, ".viewswitch")
    browser.eval("document.getElementById('view-btn-loop').click()")
    geometry = browser.eval(
        """(function(){
          var c=document.querySelector('.cols');
          if(!c || c.children.length<2) return JSON.stringify({ok:true, reason:'no-cols'});
          var a=c.children[0].getBoundingClientRect();
          var b=c.children[1].getBoundingClientRect();
          return JSON.stringify({ok: b.left > a.left + 40, a:a, b:b});
        })()"""
    )
    assert json.loads(geometry)["ok"], geometry
    strip = _rect(browser, ".mcstrip")
    assert (strip["bottom"] - strip["top"]) <= 57
