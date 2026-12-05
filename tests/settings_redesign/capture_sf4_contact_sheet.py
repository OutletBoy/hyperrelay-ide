"""Regenerate the sf-4 contact sheet: the Routines settings section (id `loop`)
at 1280 (desktop) and 390x844 (phone), plus the desktop search box answering
"cron", against the real server on an ephemeral port (never 8080).

Run: py tests/settings_redesign/capture_sf4_contact_sheet.py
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

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "sf-4-evidence")
SID = "loop"
LABEL = "Routines"
LAYOUTS = [("desktop-1280", "1280", (1280, 800), False),
           ("phone-390x844", "390x844", (390, 844), True)]

SEARCH = """(function(q){
  var box = document.querySelector('#settings-modal #settings-search');
  if (!box) return 'no search box';
  box.value = q;
  box.dispatchEvent(new Event('input', {bubbles: true}));
  return 'ok';
})(%s)"""


def open_desktop(browser):
    browser.eval("window.settingsModal.open({section: %s})" % json.dumps(SID))
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=%s][aria-selected=\"true\"]') !== null"
        % json.dumps(SID), timeout=20)


def open_phone(browser):
    browser.eval("window.PhoneShell.openSheet('settings'); window.SettingsPhoneSheet.showLevelB(%s)"
                 % json.dumps(SID))
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)


def shoot(browser, name):
    time.sleep(1.0)
    browser.screenshot(os.path.join(OUT, name))
    return name


def capture(browser, server):
    tiles = []
    for layout, words, size, mobile in LAYOUTS:
        harness.load_at(browser, server.url, size, mobile=mobile)
        if mobile:
            browser.wait_for("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                             timeout=45)
            browser.wait_for("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45)
        else:
            browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                             timeout=45)
        browser.set_viewport(size[0], size[1], mobile=mobile, scale_factor=1)
        if mobile:
            open_phone(browser)
        else:
            open_desktop(browser)
        tiles.append(("%s at %s" % (LABEL, words), shoot(browser, "routines--%s.png" % layout)))
        if not mobile:
            if browser.eval(SEARCH % json.dumps("cron")) == "ok":
                tiles.append(("%s at %s, search 'cron'" % (LABEL, words),
                              shoot(browser, "routines--%s--search-cron.png" % layout)))
            browser.eval("window.settingsModal.close()")
    return tiles


def write_sheet(tiles):
    rows = "\n".join(
        '  <figure><img src="%s" alt="%s"><figcaption>%s -- %s</figcaption></figure>'
        % (html.escape(f), html.escape(c), html.escape(c), html.escape(f)) for c, f in tiles)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>sf-4 contact sheet</title>
<style>body{background:#18181b;color:#e4e4e7;font:13px system-ui;margin:24px}
figure{display:inline-block;vertical-align:top;margin:0 16px 24px 0}
img{max-width:640px;max-height:720px;border:1px solid #3f3f46;display:block}
figcaption{margin-top:6px;color:#a1a1aa}</style></head><body>
<h1>sf-4: the Routines settings section (was Loop) -- 1280 and 390x844</h1>
<p>Captured %s by tests/settings_redesign/capture_sf4_contact_sheet.py against the real
server on an ephemeral port.</p>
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
        print("%-50s %s %d" % (cap, name, os.path.getsize(os.path.join(OUT, name))))
    print("tiles=%d" % len(tiles))


if __name__ == "__main__":
    main()
