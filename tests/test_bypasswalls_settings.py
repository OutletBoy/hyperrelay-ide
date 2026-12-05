"""bypasswalls -- 'What still stops in bypass mode' in live Settings (desktop + phone).

Plan: docs/PLANS/ide-product/2026-11-18-bypasswalls-the-person-can-see-what-bypass-still-stops.md
Every test runs in headless Chrome against the real local test server on an ephemeral port.
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)
A3_URL = "/api/engine-rebuild/a3-config"

pytestmark = pytest.mark.skipif(
    find_chrome() is None, reason="no Chromium-family browser on this machine"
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


def _load_desktop(browser, server):
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.wait_for(
        "window.SettingsShell !== undefined && window.settingsModal !== undefined",
        timeout=45,
    )


def _load_phone(browser, server):
    harness.load_at(browser, server.url, PHONE, mobile=True)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for(
        "typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'",
        timeout=45,
    )
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")


def _open_desktop_behaviour(browser):
    browser.eval("window.settingsModal.open({ section: 'behaviour' })")
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) "
        "[data-section-id=\"behaviour\"][aria-selected=\"true\"]') !== null",
        timeout=10,
    )
    browser.wait_for(
        "document.querySelector('#settings-modal [data-settings-section=\"behaviour\"] "
        "[data-settings-group=\"bypass-walls\"]') !== null",
        timeout=10,
    )


def _close_desktop_settings(browser):
    browser.eval(
        "(function(){ var b = document.querySelector('#settings-modal .hr-settings-close');"
        " if (b) b.click(); else if (window.settingsModal) window.settingsModal.close(); })()"
    )
    browser.wait_for(
        "document.querySelector('#settings-modal.hidden') !== null",
        timeout=10,
    )


def _wait_bypass_settled(browser, root_sel):
    browser.wait_for(
        "(function(){"
        " var root = document.querySelector(%s);"
        " if (!root) return false;"
        " var g = root.querySelector('[data-settings-group=\"bypass-walls\"]');"
        " if (!g) return false;"
        " return g.querySelector('[data-security-bypass-wall]') !== null"
        "     || g.querySelector('[data-security-bypass-error]') !== null;"
        "})()" % json.dumps(root_sel),
        timeout=15,
    )


def _read_bypass_group(browser, root_sel):
    raw = browser.eval(
        "(function(){"
        " var root = document.querySelector(%s);"
        " var g = root && root.querySelector('[data-settings-group=\"bypass-walls\"]');"
        " if (!g) return null;"
        " var title = g.querySelector('.hr-settings-group-title');"
        " var walls = Array.prototype.map.call("
        "   g.querySelectorAll('[data-security-bypass-wall]'),"
        "   function(el){"
        "     var lbl = el.querySelector('.hr-setting-label') || el;"
        "     var help = el.querySelector('.hr-setting-help');"
        "     return {"
        "       id: el.getAttribute('data-security-bypass-wall') || '',"
        "       label: (lbl.textContent || '').trim(),"
        "       description: help ? (help.textContent || '').trim() : '',"
        "       text: (el.textContent || '').trim()"
        "     };"
        "   }"
        " );"
        " var err = g.querySelector('[data-security-bypass-error]');"
        " var switches = g.querySelectorAll('input[type=\"checkbox\"], [role=\"switch\"]').length;"
        " var emptyPanel = g.textContent.indexOf('This panel has nothing to show yet.') !== -1;"
        " return JSON.stringify({"
        "   title: title ? title.textContent.trim() : '',"
        "   walls: walls,"
        "   errorText: err ? err.textContent.trim() : null,"
        "   switches: switches,"
        "   emptyPanel: emptyPanel,"
        "   text: g.textContent.trim()"
        " });"
        "})()" % json.dumps(root_sel)
    )
    return json.loads(raw) if raw else None


def _install_a3_mock(browser, mode, payload=None, status=200):
    """Intercept /api/engine-rebuild/a3-config in-page while passing other routes through."""
    browser.eval(
        "(function(){"
        " if (!window.__bwRealFetch) window.__bwRealFetch = window.fetch.bind(window);"
        " window.__bwFetchCount = 0;"
        " var mode = %s;"
        " var payload = %s;"
        " var status = %d;"
        " window.fetch = function(input, init){"
        "   var url = typeof input === 'string' ? input : (input && input.url) || '';"
        "   if (url.indexOf(%s) !== -1) {"
        "     window.__bwFetchCount += 1;"
        "     if (mode === 'reject') return Promise.reject(new Error('network down'));"
        "     return Promise.resolve(new Response(JSON.stringify(payload), {"
        "       status: status,"
        "       headers: { 'Content-Type': 'application/json' }"
        "     }));"
        "   }"
        "   return window.__bwRealFetch(input, init);"
        " };"
        "})()" % (json.dumps(mode), json.dumps(payload), status, json.dumps(A3_URL))
    )


def _restore_fetch(browser):
    browser.eval(
        "(function(){ if (window.__bwRealFetch) {"
        " window.fetch = window.__bwRealFetch; delete window.__bwRealFetch;"
        "} })()"
    )


def test_bypass_group_lists_every_wall(browser, server):
    _load_desktop(browser, server)
    live = json.loads(browser.eval(
        "fetch(%s, {cache: 'no-store'}).then(function(r){ return r.text(); })"
        % json.dumps(A3_URL)
    ))
    server_walls = live.get("bypass_walls") or []
    assert len(server_walls) >= 4, "server a3-config must return bypass_walls"

    _open_desktop_behaviour(browser)
    _wait_bypass_settled(browser, "#settings-modal")
    got = _read_bypass_group(browser, "#settings-modal")
    assert got is not None
    assert got["title"] == "What still stops in bypass mode"
    assert got["errorText"] is None
    assert got["switches"] == 0
    assert got["emptyPanel"] is False
    assert [w["id"] for w in got["walls"]] == [w["id"] for w in server_walls]
    for rendered, expected in zip(got["walls"], server_walls):
        assert expected["label"] in rendered["text"]
        assert expected["description"] in rendered["text"]

    # Group placement: right after Safety review (overseer), before Tools and limits (tools).
    order = json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call("
        " document.querySelectorAll('#settings-modal [data-settings-section=\"behaviour\"] [data-settings-group]'),"
        " function(n){ return n.getAttribute('data-settings-group'); }))"
    ))
    assert order.index("overseer") < order.index("bypass-walls") < order.index("tools"), order

    # Huge payload: 30 walls all render cleanly and the pane scrolls without horizontal overflow.
    thirty = [
        {"id": "wall_%02d" % i, "label": "Wall %d" % i, "description": "Stops action %d." % i}
        for i in range(1, 31)
    ]
    try:
        _close_desktop_settings(browser)
        _install_a3_mock(browser, "json", {"bypass_walls": thirty, "bypass_honest_limit": "Thirty walls."})
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got30 = _read_bypass_group(browser, "#settings-modal")
        assert len(got30["walls"]) == 30
        assert got30["walls"][0]["label"] == "Wall 1"
        assert got30["walls"][-1]["label"] == "Wall 30"
        scroll = json.loads(browser.eval(
            "(function(){ var p = document.getElementById('settings-pane');"
            " return JSON.stringify({sh: p.scrollHeight, ch: p.clientHeight, sw: p.scrollWidth, cw: p.clientWidth}); })()"
        ))
        assert scroll["sh"] > scroll["ch"], scroll
        assert scroll["sw"] <= scroll["cw"] + 2, scroll
    finally:
        _restore_fetch(browser)
        _close_desktop_settings(browser)


@pytest.mark.parametrize(
    "case_name,mode,payload,status",
    [
        ("missing_key", "json", {}, 200),
        ("empty_list", "json", {"bypass_walls": []}, 200),
        ("server_500", "json", {"error": "boom"}, 500),
        ("fetch_reject", "reject", None, 0),
    ],
)
def test_bypass_group_shows_the_error_line_when_the_list_is_missing(
    browser, server, case_name, mode, payload, status
):
    _load_desktop(browser, server)
    try:
        _install_a3_mock(browser, mode, payload=payload, status=status)
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got = _read_bypass_group(browser, "#settings-modal")
        assert got is not None, case_name
        assert got["walls"] == [], case_name
        assert got["errorText"] and "could not load" in got["errorText"].lower(), (case_name, got)
        assert got["emptyPanel"] is False, case_name
    finally:
        _restore_fetch(browser)
        _close_desktop_settings(browser)


def test_bypass_group_skips_stray_items(browser, server):
    _load_desktop(browser, server)
    try:
        # Non-list string -> error line.
        _install_a3_mock(browser, "json", {"bypass_walls": "x"})
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got_str = _read_bypass_group(browser, "#settings-modal")
        assert got_str["walls"] == []
        assert got_str["errorText"] and "could not load" in got_str["errorText"].lower()
        _close_desktop_settings(browser)

        # Only stray items -> error line.
        _install_a3_mock(browser, "json", {"bypass_walls": [None, 7, {}, "x"]})
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got_stray = _read_bypass_group(browser, "#settings-modal")
        assert got_stray["walls"] == []
        assert got_stray["errorText"] and "could not load" in got_stray["errorText"].lower()
        _close_desktop_settings(browser)

        # Mixed stray + valid -> skips stray items, renders valid wall without error.
        _install_a3_mock(
            browser,
            "json",
            {
                "bypass_walls": [
                    None,
                    7,
                    {},
                    "x",
                    {"id": "secrets_wall", "label": "Secret files", "description": "Never exposed."},
                ]
            },
        )
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got_mixed = _read_bypass_group(browser, "#settings-modal")
        assert got_mixed["errorText"] is None
        assert [w["id"] for w in got_mixed["walls"]] == ["secrets_wall"]
        assert "Secret files" in got_mixed["walls"][0]["text"]
    finally:
        _restore_fetch(browser)
        _close_desktop_settings(browser)


def test_bypass_group_refetches_on_reopen(browser, server):
    _load_desktop(browser, server)
    try:
        _install_a3_mock(
            browser,
            "json",
            {"bypass_walls": [{"id": "v1_wall", "label": "First list wall", "description": "V1."}]},
        )
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got1 = _read_bypass_group(browser, "#settings-modal")
        assert [w["id"] for w in got1["walls"]] == ["v1_wall"]
        _close_desktop_settings(browser)

        _install_a3_mock(
            browser,
            "json",
            {"bypass_walls": [{"id": "v2_wall", "label": "Second list wall", "description": "V2."}]},
        )
        _open_desktop_behaviour(browser)
        _wait_bypass_settled(browser, "#settings-modal")
        got2 = _read_bypass_group(browser, "#settings-modal")
        assert [w["id"] for w in got2["walls"]] == ["v2_wall"]
        assert browser.eval("window.__bwFetchCount") >= 1
    finally:
        _restore_fetch(browser)
        _close_desktop_settings(browser)


def test_bypass_group_renders_the_same_on_both_widths(browser, server):
    # Desktop 1280x800
    _load_desktop(browser, server)
    browser.eval("window.settingsModal.open({ tab: 'bypass' })")
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) "
        "[data-section-id=\"behaviour\"][aria-selected=\"true\"]') !== null",
        timeout=10,
    )
    _wait_bypass_settled(browser, "#settings-modal")
    desk = _read_bypass_group(browser, "#settings-modal")
    assert desk is not None and desk["errorText"] is None and len(desk["walls"]) >= 4

    # Desktop search finds the bypass group.
    browser.eval(
        "(function(){ var i = document.getElementById('settings-search');"
        " i.value = 'bypass'; i.dispatchEvent(new Event('input', {bubbles: true})); })()"
    )
    browser.wait_for(
        "document.querySelector('#settings-modal [data-setting-id=\"behaviour.bypass-walls\"]') !== null"
        " && getComputedStyle(document.querySelector('#settings-modal [data-setting-id=\"behaviour.bypass-walls\"]')).display !== 'none'",
        timeout=10,
    )
    _close_desktop_settings(browser)

    # Phone 390x844
    _load_phone(browser, server)
    browser.eval("document.getElementById('hr-bar-settings').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=10)
    browser.wait_for(
        "document.querySelectorAll('#hr-sheet-body [data-settings-section]').length > 0",
        timeout=10,
    )

    # Phone search finds the bypass group.
    browser.eval(
        "(function(){ var i = document.getElementById('hr-settings-phone-search');"
        " i.value = 'bypass'; i.dispatchEvent(new Event('input', {bubbles: true}));"
        " i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); })()"
    )
    browser.wait_for(
        "document.querySelector('#hr-sheet-body [data-search-hit=\"behaviour.bypass-walls\"]') !== null",
        timeout=10,
    )
    browser.eval(
        "document.querySelector('#hr-sheet-body [data-search-hit=\"behaviour.bypass-walls\"]').click()"
    )
    _wait_bypass_settled(browser, "#hr-sheet-body")
    phone = _read_bypass_group(browser, "#hr-sheet-body")
    assert phone is not None
    assert phone["title"] == desk["title"]
    assert phone["errorText"] is None
    assert [w["id"] for w in phone["walls"]] == [w["id"] for w in desk["walls"]]
    assert [w["label"] for w in phone["walls"]] == [w["label"] for w in desk["walls"]]

    overflow = json.loads(browser.eval(
        "(function(){ var s = document.querySelector('#hr-sheet-body [data-phone-scroll]') || document.getElementById('hr-sheet-body');"
        " return JSON.stringify({sw: s.scrollWidth, cw: s.clientWidth}); })()"
    ))
    assert overflow["sw"] <= overflow["cw"] + 2, overflow
