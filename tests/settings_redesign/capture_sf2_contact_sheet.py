"""Regenerate the sf-2 contact sheet: Integrations, Chat & history, Compaction
at 1280 (desktop) and 390x844 (phone), against the real server on an
ephemeral port (never 8080).

Run: py tests/settings_redesign/capture_sf2_contact_sheet.py

The Tailscale guide's status is MOCKED in the page (a fictional name), so no
real Tailscale name of this PC ever reaches a screenshot or a file. Each
section gets a top tile and a tile scrolled to its Coming-later shelf, opened.
"""
import html
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tests"))

from cdp.driver import Chrome  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "sf-2-evidence")
SECTIONS = [("integrations", "Integrations"), ("chat-history", "Chat & history"),
            ("compaction", "Compaction")]
LAYOUTS = [("desktop-1280", (1280, 800), False), ("phone-390x844", (390, 844), True)]
EXAMPLE_NAME = "your-pc.example-tailnet.ts.net"

MOCK = """(function(on){
  var real = window.__sf2RealFetch || window.fetch.bind(window);
  window.__sf2RealFetch = real;
  var body = on ? {on: true, locked_by_launcher: false, wifi_url: '',
      anywhere_url: 'http://%(name)s:8765/?k=NOTSHOWN',
      tailscale: {installed: true, ready: true, name: '%(name)s', address: '100.64.0.9',
                  source: 'cli', name_source: 'cli'}}
    : {on: false, locked_by_launcher: false, wifi_url: '', anywhere_url: '',
      tailscale: {installed: false, ready: false, name: null, address: null,
                  source: null, name_source: null}};
  window.fetch = function(url, opts){
    if (String(url).indexOf('/api/phonemode') === 0) {
      return Promise.resolve(new Response(JSON.stringify(body),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    return real(url, opts);
  };
})(%(on)s)"""

SETTLED = ("(function(){var p=document.querySelectorAll('[data-tailscale-pill]');"
           "if(!p.length) return true;"
           "for(var i=0;i<p.length;i++){if(p[i].getAttribute('data-pill')==='checking') return false;}"
           "return true;})()")

SHOW_SHELF = """(function(){
  var scope = %s;
  var root = document.querySelector(scope) || document;
  var shelf = root.querySelector('[data-coming-later] details');
  if (!shelf) return 'no shelf';
  shelf.setAttribute('open', '');
  shelf.scrollIntoView({block: 'start'});
  return 'ok';
})()"""


def open_desktop(browser, sid):
    browser.eval("window.settingsModal.open({section: %s})" % json.dumps(sid))
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=%s][aria-selected=\"true\"]') !== null"
        % json.dumps(sid), timeout=20)
    return "#settings-modal [data-settings-section=%s]" % json.dumps(sid)


def open_phone(browser, sid):
    browser.eval("window.PhoneShell.openSheet('settings'); window.SettingsPhoneSheet.showLevelB(%s)"
                 % json.dumps(sid))
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)
    return "#hr-sheet-body"


def shoot(browser, name):
    browser.wait_for(SETTLED, timeout=15)
    time.sleep(0.8)
    path = os.path.join(OUT, name)
    browser.screenshot(path)
    return name


def capture(browser, server):
    tiles = []
    for layout, size, mobile in LAYOUTS:
        harness.load_at(browser, server.url, size, mobile=mobile)
        if mobile:
            browser.wait_for("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                             timeout=45)
            browser.wait_for("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45)
        else:
            browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                             timeout=45)
        browser.set_viewport(size[0], size[1], mobile=mobile, scale_factor=1)
        for sid, label in SECTIONS:
            states = [("on", True), ("off", False)] if sid == "integrations" else [("", True)]
            for state, on in states:
                browser.eval(MOCK % {"name": EXAMPLE_NAME, "on": "true" if on else "false"})
                scope = open_phone(browser, sid) if mobile else open_desktop(browser, sid)
                # A reused mount keeps its last read: ask the guide to read again.
                browser.eval("(function(){var b=document.querySelector(%s + ' [data-tailscale-recheck]')"
                             ";if(b) b.click();})()" % json.dumps(scope))
                suffix = ("--mock-" + state) if state else ""
                cap = label + (" (Tailscale status mocked " + state + ")" if state else "")
                if state != "off":
                    tiles.append((cap + ", top", shoot(browser, "%s--%s.png" % (sid, layout))))
                else:
                    tiles.append((cap + ", top", shoot(browser, "%s--%s%s.png" % (sid, layout, suffix))))
                    continue
                if browser.eval(SHOW_SHELF % json.dumps(scope)) == "ok":
                    tiles.append((cap + ", Coming-later shelf opened",
                                  shoot(browser, "%s--%s--shelf.png" % (sid, layout))))
                if not mobile:
                    browser.eval("window.settingsModal.close()")
                else:
                    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    return tiles


def write_sheet(tiles):
    rows = "\n".join(
        '  <figure><img src="%s" alt="%s"><figcaption>%s -- %s</figcaption></figure>'
        % (html.escape(f), html.escape(c), html.escape(c), html.escape(f)) for c, f in tiles)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>sf-2 contact sheet</title>
<style>body{background:#18181b;color:#e4e4e7;font:13px system-ui;margin:24px}
figure{display:inline-block;vertical-align:top;margin:0 16px 24px 0}
img{max-width:640px;max-height:720px;border:1px solid #3f3f46;display:block}
figcaption{margin-top:6px;color:#a1a1aa}</style></head><body>
<h1>sf-2: Integrations, Chat &amp; history, Compaction -- 1280 and 390x844</h1>
<p>Captured %s by tests/settings_redesign/capture_sf2_contact_sheet.py against the real
server on an ephemeral port. The Tailscale status is mocked with a fictional name.</p>
%s
</body></html>
""" % (time.strftime("%Y-%m-%d %H:%M"), rows)
    with open(os.path.join(OUT, "contact-sheet.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)


def main():
    os.makedirs(OUT, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    try:
        server.start()
        with Chrome() as browser:
            tiles = capture(browser, server)
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    write_sheet(tiles)
    for cap, name in tiles:
        print("%-70s %s %d" % (cap, name, os.path.getsize(os.path.join(OUT, name))))
    print("tiles=%d" % len(tiles))


if __name__ == "__main__":
    main()
