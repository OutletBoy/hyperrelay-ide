"""The Over Time and Autopilot slide-out panels, now built by
js/components/slide-out-panels.js instead of index.html markup (nightlyred-phone).

A person opens each panel, sees its header and empty state, and closes it with
the panel's own Close button -- a real pointer press, hit-tested by Chrome. The
desktop and the phone are both walked; a reload builds them once, never twice.

Guide: docs/Master-Project-Guide/rebuild/frontend/index-html.md
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

PANELS = (
    # id, opener, header text, empty-state text, the ids its owner fills
    ("orchestra-panel", "openOrchestraPanel", "Over Time", "No Over Time session.",
     ("orchestra-status-badge", "orchestra-panel-content", "overtime-approve-toggle")),
    ("autopilot-panel", "toggleAutopilotPanel", "Autopilot", "No autopilot tasks",
     ("autopilot-queue-count", "autopilot-task-list", "autopilot-detail")),
)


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


def _load(browser, server, size, mobile):
    harness.load_at(browser, server.url, size, mobile=mobile)
    browser.wait_for("typeof window.toggleAutopilotPanel === 'function'"
                     " && typeof window.openOrchestraPanel === 'function'", timeout=45)


def _closed(browser, panel_id):
    return browser.eval("document.getElementById(%s).classList.contains('translate-x-full')"
                        % json.dumps(panel_id))


def _settled_on_screen(browser, panel_id):
    # the slide is a 300 ms transform: wait until the panel's right edge is inside the window
    browser.wait_for(
        "(function(){var r=document.getElementById(%s).getBoundingClientRect();"
        "return r.right <= innerWidth + 1 && r.left < innerWidth;})()" % json.dumps(panel_id),
        timeout=5)


def _press(browser, selector, mobile):
    """A finger tap (phone) or a pointer press (desktop) at the element's centre,
    which must be the element itself: a covered button fails as it would for a
    person (the floating toolbar covered Close before slide-out-panels.css)."""
    box = json.loads(browser.eval(
        "(function(){var e=document.querySelector(%s);if(!e) return 'null';"
        "var r=e.getBoundingClientRect();var cx=r.left+r.width/2, cy=r.top+r.height/2;"
        "var hit=document.elementFromPoint(cx, cy);"
        "return JSON.stringify({x:cx,y:cy,under:!!hit && (hit===e || e.contains(hit)),"
        "hit: hit && ((hit.closest('[id]') || {}).id || hit.tagName)});})()"
        % json.dumps(selector)))
    assert box and box["under"], "%s is not the thing under its own centre: %r" % (selector, box)
    if mobile:
        browser.send("Input.dispatchTouchEvent", {"type": "touchStart",
                                                  "touchPoints": [{"x": box["x"], "y": box["y"], "id": 1}]})
        browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        return
    for kind in ("mousePressed", "mouseReleased"):
        browser.send("Input.dispatchMouseEvent", {"type": kind, "x": box["x"], "y": box["y"],
                                                  "button": "left", "clickCount": 1})


def _walk(browser, mobile):
    for panel_id, opener, title, empty, filled in PANELS:
        assert browser.eval("document.querySelectorAll('#%s').length" % panel_id) == 1, panel_id
        for child in filled:
            assert browser.eval("!!document.querySelector('#%s #%s')" % (panel_id, child)), child
        assert _closed(browser, panel_id), "%s starts open" % panel_id
        text = browser.eval("document.getElementById(%s).textContent" % json.dumps(panel_id))
        assert title in text and empty in text, text[:200]

        browser.eval("window.%s()" % opener)
        browser.wait_for("!document.getElementById(%s).classList.contains('translate-x-full')"
                         % json.dumps(panel_id), timeout=5)
        _settled_on_screen(browser, panel_id)
        if not mobile:   # the toolbar stays usable above an open panel
            assert browser.eval(
                "(function(){var e=document.getElementById('ide-tb-settings');if(!e) return true;"
                "var r=e.getBoundingClientRect();var h=document.elementFromPoint(r.left+r.width/2,"
                "r.top+r.height/2);return !!h && (h===e || e.contains(h));})()"), "toolbar covered"
        _press(browser, "#%s button[title='Close']" % panel_id, mobile)
        browser.wait_for("document.getElementById(%s).classList.contains('translate-x-full')"
                         % json.dumps(panel_id), timeout=5)


def test_the_panels_sit_where_the_markup_was(browser, server):
    _load(browser, server, DESKTOP, mobile=False)
    order = browser.eval(
        "(function(){var ids=[];var n=document.getElementById('settings-modal');"
        "while(n && (n=n.nextElementSibling)){ids.push(n.id); if(n.id==='bypass-consent-root') break;}"
        "return JSON.stringify(ids);})()")
    assert json.loads(order) == ["orchestra-panel", "autopilot-panel", "bypass-consent-root"], order


def test_open_and_close_each_panel_on_the_desktop(browser, server):
    _load(browser, server, DESKTOP, mobile=False)
    _walk(browser, mobile=False)


def test_open_and_close_each_panel_on_the_phone(browser, server):
    _load(browser, server, PHONE, mobile=True)
    _walk(browser, mobile=True)


def test_a_reload_builds_each_panel_once_and_a_second_mount_adds_nothing(browser, server):
    _load(browser, server, DESKTOP, mobile=False)
    browser.navigate(server.url)
    _load(browser, server, DESKTOP, mobile=False)
    counts = browser.eval(
        "(async function(){var m=await import('/js/components/slide-out-panels.js');"
        "m.mountSlideOutPanels(document);"
        "return JSON.stringify([document.querySelectorAll('#orchestra-panel').length,"
        "document.querySelectorAll('#autopilot-panel').length]);})()")
    assert json.loads(counts) == [1, 1], counts
