"""dashboardux slice 1 -- IDE Loop sheet hosts the same dashboard page."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as ide  # noqa: E402
import lib_dashboard_phone_harness as dash  # noqa: E402

PHONE = (390, 844)

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


@pytest.fixture(scope="module")
def ide_server():
    project = ide.make_project()
    previous = ide.point_workspace_at(project)
    instance = ide.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        ide.restore_workspace(previous)
        ide.cleanup_project(project)


@pytest.fixture(scope="module")
def dash_server():
    html = dash.render_live_html()
    instance = dash.Server(html)
    instance.start()
    try:
        yield instance
    finally:
        instance.stop()


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def test_the_loop_sheet_hosts_the_dashboard(browser, ide_server, dash_server):
    source = open(os.path.join(ide.REPO_ROOT, "js", "components", "phone-shell.js"),
                  encoding="utf-8").read()
    assert "hr-bar-dashboard" in source and "hr-sheet-body" in source, (
        "phonelayout slice 1 has not landed -- #hr-bar-dashboard / "
        "#hr-sheet-body are the fill point; this slice does not build a second IDE bar"
    )
    browser.set_viewport(PHONE[0], PHONE[1], mobile=True)
    browser.navigate(ide_server.url)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for("window.PhoneDashHost !== undefined", timeout=45)
    browser.eval("window.PhoneDashHost.setSrc(%s)" % json.dumps(dash_server.url))
    browser.eval("document.getElementById('hr-bar-dashboard').click()")
    browser.wait_for("document.body.getAttribute('data-sheet')==='dashboard'", timeout=10)
    src = browser.eval("document.getElementById('hr-dash-frame').getAttribute('src')")
    assert src and "embed=sheet" in src
    parent = browser.eval(
        "document.getElementById('hr-dash-frame').parentNode.id")
    assert parent == "hr-sheet-body"


def test_the_loop_sheet_without_a_loop_url_does_not_invent_one(browser, ide_server):
    source = open(os.path.join(ide.REPO_ROOT, "js", "components", "phone-shell.js"),
                  encoding="utf-8").read()
    assert "hr-bar-dashboard" in source and "hr-sheet-body" in source, (
        "phonelayout slice 1 has not landed -- #hr-bar-dashboard / "
        "#hr-sheet-body are the fill point; this slice does not build a second IDE bar"
    )
    browser.set_viewport(PHONE[0], PHONE[1], mobile=True)
    browser.navigate(ide_server.url)
    browser.wait_for("window.PhoneDashHost !== undefined", timeout=45)
    browser.eval("window.PhoneDashHost.setSrc('')")
    browser.eval("document.getElementById('hr-bar-dashboard').click()")
    assert browser.eval("document.getElementById('hr-dash-frame')") is None
    text = browser.eval("document.getElementById('hr-dash-missing').textContent")
    assert "Loop code" in text
