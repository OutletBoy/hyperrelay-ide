"""settingslift S3 attempt 2 captures: only what addendum 1 changed.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s3_a2.py
Writes PNGs and walk.txt into
docs/superpowers/handbacks/2026-09-24-settingslift-s3-a2-OPUS-2/captures/.

At 1280x800 and 390x844, real clicks / taps on a real server (its own port),
fake key "Work" (no real key):
  computer: a double-click on Delete keeps the dialog it opened; Delete key
  with a server that never answers -> "Deleting..." -> after the wait, Close
  and the "taking too long" line -> Close leaves Settings open.
  phone: the same slow delete as a bottom sheet.
The 20 s wait is shortened to 2.5 s through SettingsDialog.timing so the walk
is quick; the frames are the same. Each slow frame is set beside the mockup-v2
C8 danger picture. Helpers and the privacy guard come from the S2 / S3 scripts.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import capture_settingslift_s2 as cap  # noqa: E402
import capture_settingslift_s3 as s3  # noqa: E402
from capture_settingslift_s2 import (  # noqa: E402
    DESKTOP, PHONE, REPO, click, harness, say, sync_playwright, tap,
)

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-24-settingslift-s3-a2-OPUS-2", "captures")
cap.OUT = OUT
s3.OUT = OUT
DLG, CONFIRM, CANCEL = s3.DLG, s3.CONFIRM, s3.CANCEL
SLOW = "%s && %s.querySelector('[data-dialog-slow]')" % (DLG, DLG)

# the delete request never answers: the "server that hangs" case
HANG = """(function(){ var inner = window.fetch;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    if (window.__capHang && u.indexOf('/api/agents/delete-key') !== -1) {
      window.__capDeletes.push(init && init.body); return new Promise(function () {});
    }
    return inner(input, init);
  }; return 1; })()"""


def open_keys(page, url, phone):
    page.goto(url)
    if phone:
        page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell')"
                               " === 'phone'", timeout=45000)
    else:
        page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                               timeout=45000)
    page.evaluate(s3.FAKE_KEYS)
    page.evaluate(HANG)
    page.evaluate("window.SettingsDialog.timing.slowAfterMs = 2500; 1")
    if phone:
        page.evaluate("document.getElementById('hr-bar-settings').click()")
        page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
        page.evaluate("document.querySelector('#hr-sheet-body button[data-settings-section=\"model-providers\"]')"
                      ".click()")
    else:
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    delete = s3.visible("[data-key-delete]")
    page.wait_for_function("%s !== null" % delete, timeout=20000)
    return delete


def double_click_walk(page, url):
    delete = open_keys(page, url, phone=False)
    box = page.evaluate("(function(){var n=%s; n.scrollIntoView({block:'end'});"
                        "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2};})()"
                        % delete)
    page.wait_for_timeout(300)
    page.mouse.dblclick(box["x"], box["y"])
    say("double-click: Delete on the Work key at (%d,%d)" % (box["x"], box["y"]))
    page.wait_for_timeout(500)
    under = page.evaluate("(function(){var n=document.elementFromPoint(%f,%f); return n ? n.className : null;})()"
                          % (box["x"], box["y"]))
    say("  -> the spot is now %r; dialog open=%s; %s" % (
        under, page.evaluate("%s !== null" % DLG), s3.dialog_line(page)))
    s3.shot(page, "a2-d-01-double-click-keeps-dialog")
    click(page, CANCEL, "Keep key")
    s3.wait_closed(page)
    say("  -> Keep key: delete requests sent=%d" % page.evaluate("window.__capDeletes.length"))


def slow_walk(page, url, tag, press, phone):
    delete = open_keys(page, url, phone)
    page.evaluate("window.__capHang = true")
    press(page, delete, "Delete on the Work key (the server will never answer)")
    s3.wait_dialog(page)
    press(page, CONFIRM, "Delete key")
    page.wait_for_timeout(400)
    say("  -> running: %s" % s3.dialog_line(page))
    s3.shot(page, "a2-%s-02-deleting" % tag)
    page.wait_for_function("(function(){var s=%s; return !!s && !s.hidden;})()" % SLOW, timeout=10000)
    say("  -> after the wait: %s; line=%s" % (s3.dialog_line(page), json.dumps(
        page.evaluate("(%s).textContent.trim()" % SLOW))))
    first = s3.shot(page, "a2-%s-03-taking-too-long" % tag)
    press(page, CANCEL, "Close")
    s3.wait_closed(page)
    say("  -> Close: dialog gone; Settings still open=%s; delete requests sent=%d" % (
        page.evaluate("document.body.getAttribute('data-sheet') === 'settings'" if phone else
                      "!document.getElementById('settings-modal').classList.contains('hidden')"),
        page.evaluate("window.__capDeletes.length")))
    s3.shot(page, "a2-%s-04-closed" % tag)
    return first


def main():
    os.makedirs(OUT, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    server.start()
    native = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            mocks = s3.mock_frames(browser)
            dctx = browser.new_context(viewport=DESKTOP, device_scale_factor=1)
            page = dctx.new_page()
            page.on("dialog", lambda d: (native.append("desktop %s: %s" % (d.type, d.message)), d.dismiss()))
            page.on("pageerror", lambda e: cap.page_errors.append("desktop: %s" % e))
            say("== computer 1280x800 ==")
            double_click_walk(page, server.url)
            d_slow = slow_walk(page, server.url, "d", click, phone=False)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("dialog", lambda d: (native.append("phone %s: %s" % (d.type, d.message)), d.dismiss()))
            page.on("pageerror", lambda e: cap.page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            p_slow = slow_walk(page, server.url, "p", tap, phone=True)
            pctx.close()
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    for ours, name in ((d_slow, "a2-d-03-taking-too-long-beside-mockup"),
                       (p_slow, "a2-p-03-taking-too-long-beside-mockup")):
        if ours:
            cap.sheet(ours, mocks["remove-key-danger"], name)
    say("browser dialogs raised: %d %s" % (len(native), json.dumps(native)))
    say("page errors: %d %s" % (len(cap.page_errors), json.dumps(cap.page_errors)))
    say("withheld frames: %d %s" % (len(cap.withheld), json.dumps(cap.withheld)))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S3 attempt 2 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(cap.walk) + "\n")
    return 1 if (cap.page_errors or cap.withheld or native) else 0


if __name__ == "__main__":
    sys.exit(main())
