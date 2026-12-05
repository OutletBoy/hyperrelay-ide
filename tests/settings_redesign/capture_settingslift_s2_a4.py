"""settingslift S2 attempt 4 captures: only the screens addendum 5 changed.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s2_a4.py
Writes a4-*.png and walk-a4.txt into
docs/superpowers/handbacks/2026-09-23-settingslift-s2-OPUS-4/.

At 1280x800 and 390x844, with real clicks / taps on a real server:
  1. three quick presses of Enable rules (a customizations row, N1); every
     customizations answer is held back 700 ms in the page so the presses
     overlap: the switch, the pill and the server must agree afterwards;
  2. the Context usage panel (coming soon, never held a value): "Coming soon.".
Helpers and the privacy guard come from capture_settingslift_s2.py.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import capture_settingslift_s2 as cap  # noqa: E402
from capture_settingslift_s2 import (  # noqa: E402
    DESKTOP, OUT, PHONE, PRIVATE, click, harness, leaks, open_desktop, open_phone,
    row, say, shot, state_line, sync_playwright, tap, wait_state,
)

RULES = "behaviour.rules-enabled"
USAGE = "compaction.context-usage"


def slow_customizations(page):
    """Hold every /api/customizations answer 700 ms so quick presses overlap."""
    page.evaluate("""(function(){
      if (!window.__a4Real) window.__a4Real = window.fetch.bind(window);
      window.fetch = function (input, init) {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        var p = window.__a4Real(input, init);
        if (u.indexOf('/api/customizations') === -1) return p;
        return p.then(function (r) { return new Promise(function (ok) { setTimeout(function () { ok(r); }, 700); }); });
      };})()""")


def server_rules(page):
    return page.evaluate("(window.__a4Real||fetch)('/api/customizations').then(function(r){return r.json();})"
                         ".then(function(b){return b.customizations && b.customizations.rules"
                         " ? b.customizations.rules.enabled : null;})")


def reveal(page, sid, press):
    """Open the More options fold holding the row, if it is folded away."""
    if page.evaluate("%s !== null" % row(sid)):
        return
    fold = ("(function(){var r=document.querySelectorAll('[data-setting-id=%s]');"
            "for(var i=0;i<r.length;i++){var d=r[i].closest('details');"
            "if(d&&d.parentElement&&d.parentElement.getClientRects().length)return d.querySelector('summary');}"
            "return null;})()" % json.dumps(sid))
    if page.evaluate("%s !== null" % fold):
        press(page, fold, "the fold holding %s" % sid)
    page.wait_for_function("%s !== null" % row(sid), timeout=10000)


def three_quick_presses(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    reveal(page, RULES, press)
    slow_customizations(page)
    sw = "%s.querySelector('[role=switch]')" % row(RULES)
    before = page.evaluate("%s.getAttribute('aria-checked')" % sw)
    for n in ("1st", "2nd", "3rd"):
        press(page, sw, "Enable rules switch (%s press, while the first is on its way)" % n)
    wait_state(page, RULES, "saved")
    page.wait_for_timeout(2500)
    after = page.evaluate("%s.getAttribute('aria-checked')" % sw)
    held = server_rules(page)
    say("  -> switch %s -> %s; server rules.enabled=%s; %s" % (before, after, json.dumps(held),
                                                              state_line(page, RULES)))
    page.evaluate("%s.scrollIntoView({block:'center'})" % row(RULES))
    shot(page, "a4-%s-01-three-quick-presses" % tag, row(RULES))


def coming_soon_panel(page, url, tag, press, opener):
    opener(page, url, "compaction")
    page.wait_for_function("%s !== null" % row(USAGE), timeout=10000)
    text = page.evaluate("%s.innerText" % row(USAGE))
    live = page.evaluate("[].filter.call(%s.querySelectorAll('button,input,select,textarea'),"
                         "function(n){return !n.disabled;}).length" % row(USAGE))
    say("  -> Context usage panel: %s; controls that can write: %s" % (json.dumps(text), live))
    page.evaluate("%s.scrollIntoView({block:'center'})" % row(USAGE))
    shot(page, "a4-%s-02-coming-soon-panel" % tag, row(USAGE))


def main():
    os.makedirs(OUT, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    server.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            dctx = browser.new_context(viewport=DESKTOP, device_scale_factor=1)
            page = dctx.new_page()
            page.on("dialog", lambda d: d.accept())
            page.on("pageerror", lambda e: cap.page_errors.append("desktop: %s" % e))
            page.goto(server.url)
            if PRIVATE:
                page.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                              "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(page), "privacy guard did not see planted text"
                page.evaluate("document.getElementById('cap-plant').remove()")
                say("privacy guard: positive control fired on planted text")
            say("== computer 1280x800 ==")
            three_quick_presses(page, server.url, "d", click, open_desktop)
            coming_soon_panel(page, server.url, "d", click, open_desktop)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("dialog", lambda d: d.accept())
            page.on("pageerror", lambda e: cap.page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            three_quick_presses(page, server.url, "p", tap, open_phone)
            coming_soon_panel(page, server.url, "p", tap, open_phone)
            pctx.close()
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    say("page errors: %d %s" % (len(cap.page_errors), json.dumps(cap.page_errors)))
    say("withheld frames: %d %s" % (len(cap.withheld), json.dumps(cap.withheld)))
    with open(os.path.join(OUT, "walk-a4.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S2 attempt 4 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(cap.walk) + "\n")
    return 1 if (cap.page_errors or cap.withheld) else 0


if __name__ == "__main__":
    sys.exit(main())
