"""sf-2 in a real browser against the real server (PF-3c decisions 3 and 8).

Done-test 2: the Compaction shortcut beside the context meter opens Settings >
Compaction -- the desktop modal at 1280, the phone sheet's level B at 390x844.
The click is the product, not a unit mock.

Done-test 3, live half: the Tailscale guide renders in the real Settings, and
the name it shows is found in NO file afterwards -- not the repo, not the
project, not HyperRelay's runtime dir, not the browser's own profile (where
localStorage lives). The probe carries a positive control in the same run.
"""
import json
import os
import sys
import time
import uuid

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)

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


CLICK_VISIBLE_SHORTCUT = """(function(){
  var nodes = document.querySelectorAll('[data-compaction-shortcut]');
  for (var i = 0; i < nodes.length; i++) {
    var n = nodes[i];
    var s = getComputedStyle(n);
    if (s.display === 'none' || s.visibility === 'hidden') continue;
    var r = n.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    if (r.right > window.innerWidth || r.bottom > window.innerHeight) continue;
    var hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (!hit || (hit !== n && !n.contains(hit))) continue;
    n.click();
    return n.id || 'unnamed';
  }
  return null;
})()"""


def _meter_beside(browser, button_id):
    """The shortcut sits next to a VISIBLE token meter, in the same row."""
    return browser.eval(
        """(function(){
          var b = document.getElementById(%s);
          var row = b && b.parentNode;
          var meter = row && row.querySelector('.token-budget');
          if (!meter) { row = row && row.parentNode; meter = row && row.querySelector('.token-budget'); }
          if (!meter) return 'no meter';
          var mr = meter.getBoundingClientRect(), br = b.getBoundingClientRect();
          if (mr.width < 1) return 'meter hidden';
          var gap = br.left - mr.right;
          var sameRow = Math.abs((mr.top + mr.height / 2) - (br.top + br.height / 2)) < 12;
          return (sameRow && gap >= 0 && gap < 48) ? 'ok' : ('gap=' + gap + ' sameRow=' + sameRow);
        })()""" % json.dumps(button_id)
    )


def test_shortcut_opens_compaction_at_1280(browser, server):
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                     timeout=45)
    clicked = browser.eval(CLICK_VISIBLE_SHORTCUT)
    assert clicked == "chip-compaction-settings", clicked
    assert _meter_beside(browser, clicked) == "ok"
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=\"compaction\"][aria-selected=\"true\"]') !== null",
        timeout=20,
    )
    shown = browser.eval(
        "(function(){var n=document.querySelector('[data-settings-section=\"compaction\"]');"
        "return n ? getComputedStyle(n).display : 'missing';})()"
    )
    assert shown not in ("none", "missing"), shown


def test_shortcut_opens_compaction_on_the_phone_sheet(browser, server):
    harness.load_at(browser, server.url, PHONE, mobile=True)
    browser.wait_for("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                     timeout=45)
    browser.wait_for("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45)
    clicked = browser.eval(CLICK_VISIBLE_SHORTCUT)
    assert clicked == "chat-head-compaction-settings", clicked
    assert _meter_beside(browser, clicked) == "ok"
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)
    browser.wait_for(
        "document.querySelector('#hr-sheet-body [data-setting-id=\"compaction.auto\"]') !== null",
        timeout=15,
    )
    back = browser.eval(
        "(function(){var b=document.querySelector('#hr-sheet-body [aria-label=\"All settings\"]');"
        "return b ? b.textContent : '';})()"
    )
    assert "Compaction" in (back or ""), back
    # Level B of Compaction, not level A with a search hit.
    assert browser.eval(
        "document.querySelector('#hr-sheet-body [data-settings-section]') === null"
    )


MEASURE_EVERY_SECTION = """(function(){
  var out = [];
  var tabs = document.querySelectorAll('#settings-modal [data-section-id]');
  for (var i = 0; i < tabs.length; i++) {
    tabs[i].click();
    var r = document.querySelector('#settings-modal .hr-settings-panel').getBoundingClientRect();
    out.push([tabs[i].getAttribute('data-section-id'),
              Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10]);
  }
  return JSON.stringify(out);
})()"""


def test_s1_frame_is_one_size_for_every_section_at_1280(browser, server):
    """settingslift S1 done-test: the Settings frame never changes size.

    Every section in the catalog (js/components/settings/settings-catalog.js,
    read from the page -- never a hard-coded count: the 11 this test once
    named went stale -- the catalog lists 13 -- nightlyred 2026-10-09)
    is shown by a click on its nav item, and the
    frame is measured each time; then the whole walk runs again, after the
    lazy surfaces have had their first pass to load and grow. Both walks must
    read one size, and that size is the token size: min(1040, 100vw - 64) by
    min(720, 100vh - 64), which at 1280x800 is 1040 x 720.
    """
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                     timeout=45)
    browser.eval("window.settingsModal.open()")
    catalog = json.loads(browser.eval("JSON.stringify(window.SettingsCatalog.SECTION_IDS)"))
    assert len(catalog) >= 11, catalog
    browser.wait_for(
        "document.querySelectorAll('#settings-modal:not(.hidden) [data-section-id]').length === %d"
        % len(catalog),
        timeout=20,
    )
    # The frame arrives with the July modal motion (scale 0.96 -> 1); a
    # measurement taken mid-arrival reads the animation, not the frame.
    browser.wait_for(
        "document.querySelector('#settings-modal .hr-settings-panel').getAnimations().length === 0",
        timeout=10,
    )
    first = json.loads(browser.eval(MEASURE_EVERY_SECTION))
    second = json.loads(browser.eval(MEASURE_EVERY_SECTION))
    assert [s for s, _w, _h in first] == catalog, (first, catalog)
    assert [s for s, _w, _h in second] == catalog, (second, catalog)
    sizes = {(w, h) for _, w, h in first + second}
    assert sizes == {(1040, 720)}, "frame size moved between sections: %s / %s" % (first, second)
    accent = browser.eval(
        "getComputedStyle(document.documentElement).getPropertyValue('--set-accent').trim()"
    )
    assert accent.lower() == "#8b5cf6", accent
    browser.eval("window.settingsModal.close()")


def _files_containing(needle, roots):
    low = needle.lower().encode("ascii")
    wide = needle.lower().encode("utf-16-le")
    hits, scanned = [], 0
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", "__pycache__")]
            for name in filenames:
                full = os.path.join(dirpath, name)
                try:
                    with open(full, "rb") as handle:
                        data = handle.read().lower()
                except OSError:
                    continue
                scanned += 1
                if low in data or wide in data:
                    hits.append(full)
    return hits, scanned


def _runtime_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "hyperrelay")


def test_tailscale_name_is_rendered_and_never_written(browser, server):
    token = "sf2live" + uuid.uuid4().hex[:10]
    name = token + ".tail0000.ts.net"
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                     timeout=45)
    # The machine's real Tailscale state is not the subject; a known name is.
    browser.eval(
        """(function(){
          var real = window.fetch.bind(window);
          var body = {on: true, locked_by_launcher: false, wifi_url: '',
            anywhere_url: 'http://%s:8765/?k=NOTSHOWN',
            tailscale: {installed: true, ready: true, name: '%s', address: '100.64.3.4',
                        source: 'cli', name_source: 'cli'}};
          window.fetch = function(url, opts){
            if (String(url).indexOf('/api/phonemode') === 0) {
              return Promise.resolve(new Response(JSON.stringify(body),
                {status: 200, headers: {'Content-Type': 'application/json'}}));
            }
            return real(url, opts);
          };
        })()""" % (name, name)
    )
    browser.eval("window.settingsModal.open({section: 'integrations'})")
    browser.wait_for(
        "(function(){var n=document.querySelector('#settings-modal [data-tailscale-value=\"name\"]');"
        "return !!n && n.textContent === %s;})()" % json.dumps(name),
        timeout=20,
    )
    steps = browser.eval("document.querySelectorAll('#settings-modal [data-tailscale-step]').length")
    assert steps == 5  # qrstep folded 'enter the phone key' into step 5
    browser.eval("document.querySelector('#settings-modal [data-tailscale-copy=\"name\"]').click()")
    browser.eval("window.settingsModal.close()")

    # Positive control FIRST, written AFTER the name was rendered and copied:
    # the browser commits localStorage lazily and rate-limits commits, so the
    # negative scan below only means something once a later write is proven
    # on disk -- anything the page stored before it has been committed too.
    control = "sf2ctl" + uuid.uuid4().hex[:10]
    browser.eval("localStorage.setItem('sf2-probe-control', %s)" % json.dumps(control))
    deadline = time.time() + 120
    found = []
    while time.time() < deadline and not found:
        time.sleep(1.0)
        found, _ = _files_containing(control, [browser.profile])
    assert found, "probe is blind: a localStorage write never reached the profile on disk"

    roots = [REPO, server.project_root, _runtime_dir(), browser.profile]
    hits, scanned = _files_containing(token, roots)
    browser.eval("localStorage.removeItem('sf2-probe-control')")
    assert scanned > 100, scanned
    assert hits == [], hits
