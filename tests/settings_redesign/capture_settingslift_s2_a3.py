"""settingslift S2 attempt 3 captures: only the screens addendum 4 changed.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s2_a3.py
Writes a3-*.png and walk-a3.txt into
docs/superpowers/handbacks/2026-09-23-settingslift-s2-OPUS-4/.

At 1280x800 and 390x844, with real clicks / taps on a real server:
  1. two quick presses of one switch (B1): the switch, pill and server agree;
  2. a speech slider dragged by the mouse (B1, computer only): one save;
  3. Reset section on Behaviour with one row refused (B6);
  4. a panel card with no revert of its own shows no Revert (B3);
  5. the parked legacy summarizer panel, paused (B4).
Helpers and the privacy guard (a frame holding this computer's user or
machine name is withheld) come from capture_settingslift_s2.py.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import capture_settingslift_s2 as cap  # noqa: E402
from capture_settingslift_s2 import (  # noqa: E402
    DESKTOP, OUT, PHONE, PRIVATE, TERMINAL, click, harness, leaks, open_desktop, open_phone,
    row, say, shot, state_line, sync_playwright, tap, wait_state,
)

CEILING = "behaviour.tool-ceiling"
REFUSED = "The ceiling is locked by this capture."


def server_cfg(page):
    return page.evaluate("(window.__a3Real||fetch)('/api/config').then(function(r){return r.json();})")


def refuse_path(page, dotted):
    """Refuse only the /api/config/key write whose body names `dotted`."""
    page.evaluate("""(function(p, msg){
      if (!window.__a3Real) window.__a3Real = window.fetch.bind(window);
      window.fetch = function (input, init) {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        var body = init && init.body ? String(init.body) : '';
        if (p && u.indexOf('/api/config/key') !== -1 && body.indexOf('"' + p + '"') !== -1) {
          return Promise.resolve(new Response(JSON.stringify({message: msg}),
            {status: 400, headers: {'Content-Type': 'application/json'}}));
        }
        return window.__a3Real(input, init);
      };})(%s, %s)""" % (json.dumps(dotted), json.dumps(REFUSED)))


def two_quick_presses(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    sw = "%s.querySelector('[role=switch]')" % row(TERMINAL)
    before = page.evaluate("%s.getAttribute('aria-checked')" % sw)
    press(page, sw, "Enable Terminal Tool switch (1st press)")
    press(page, sw, "Enable Terminal Tool switch (2nd press, at once)")
    wait_state(page, TERMINAL, "saved")
    page.wait_for_timeout(800)
    after = page.evaluate("%s.getAttribute('aria-checked')" % sw)
    server = (server_cfg(page).get("tools") or {}).get("terminal_enabled")
    say("  -> switch %s -> %s; server tools.terminal_enabled = %s; %s"
        % (before, after, json.dumps(server), state_line(page, TERMINAL)))
    shot(page, "a3-%s-01-two-quick-presses" % tag, "%s" % row(TERMINAL))


def slider_drag(page, url):
    open_desktop(page, url, "speech")
    sid = "speech.speed"
    page.evaluate("""(function(){var R=window.ReadAloudSettings; window.__a3Sets=0;
      if (R && R.set && !R.__a3) { var s=R.set; R.set=function(){window.__a3Sets++; return s.apply(R, arguments);}; R.__a3=1; }
      return 1;})()""")
    rng = "%s.querySelector('input[type=range]')" % row(sid)
    box = page.evaluate("(function(){var n=%s; n.scrollIntoView({block:'center'});"
                        "var r=n.getBoundingClientRect(); return {l:r.left, w:r.width, y:r.top+r.height/2};})()" % rng)
    page.mouse.move(box["l"] + box["w"] * 0.33, box["y"])
    page.mouse.down()
    for i in range(1, 11):
        page.mouse.move(box["l"] + box["w"] * (0.33 + 0.04 * i), box["y"])
        page.wait_for_timeout(30)
    page.mouse.up()
    wait_state(page, sid, "saved")
    page.wait_for_timeout(500)
    sets = page.evaluate("window.__a3Sets")
    value = page.evaluate("%s.value" % rng)
    say("drag: Speed slider, 10 moves then release -> %s save(s) to the voice settings, value %s; %s"
        % (sets, value, state_line(page, sid)))
    shot(page, "a3-d-02-slider-saved-once", row(sid))
    press_back = "%s.querySelector('[data-row-reset]')" % row(sid)
    if page.evaluate("%s !== null" % press_back):
        click(page, press_back, "Speed's Reset (put it back)")
        wait_state(page, sid, "saved")


def reset_section(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    sw = "%s.querySelector('[role=switch]')" % row(TERMINAL)
    if page.evaluate("%s.getAttribute('aria-checked')" % sw) != "true":
        press(page, sw, "Enable Terminal Tool on (a changed row)")
        wait_state(page, TERMINAL, "saved")
    refuse_path(page, "feature_flags.agentic_max_ticks")
    # the switch's own "saved" toast must not be read as the reset's answer
    page.wait_for_function("document.querySelector('#settings-undo-toast') === null", timeout=15000)
    btn = ("(function(){var a=document.querySelectorAll('[data-reset-section=\"behaviour\"]');"
           "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()")
    press(page, btn, "Reset section (Behaviour), confirmed; the ceiling write refused")
    page.wait_for_function("(function(){var t=document.querySelector('#settings-undo-toast .hr-settings-undo-text');"
                           "return !!t && /defaults|not reset/.test(t.textContent);})()", timeout=30000)
    toast = page.evaluate("document.querySelector('#settings-undo-toast .hr-settings-undo-text').textContent")
    say("  -> toast: %s" % json.dumps(toast))
    say("  -> terminal row: %s" % state_line(page, TERMINAL))
    say("  -> server tools.terminal_enabled = %s"
        % json.dumps((server_cfg(page).get("tools") or {}).get("terminal_enabled")))
    ceiling = ("(function(){var a=document.querySelectorAll('[data-setting-id=%s]');return a[0]||null;})()"
               % json.dumps(CEILING))
    fold = "%s.closest('[data-settings-group]').querySelector('[data-more-toggle]')" % ceiling
    if not page.evaluate("%s.getClientRects().length > 0" % ceiling):
        press(page, fold, "More options (to see the refused row)")
    say("  -> ceiling row: %s" % state_line(page, CEILING))
    shot(page, "a3-%s-03-reset-section-toast" % tag)
    page.evaluate("%s.scrollIntoView({block:'center'})" % ceiling)
    shot(page, "a3-%s-03-reset-section-refused-row" % tag, ceiling)
    refuse_path(page, None)


def panel_revert(page, url, tag, opener):
    opener(page, url, "behaviour")
    page.wait_for_timeout(1200)  # panels fetch their own data
    cards = page.evaluate("""JSON.stringify([].map.call(document.querySelectorAll('[data-surface-card]'),
      function(c){var r=c.querySelector('[data-surface-revert]');
        return c.getAttribute('data-surface-card') + (r && !r.hidden ? ' Revert shown' : ' no Revert');}))""")
    say("panel cards on Behaviour: %s" % cards)
    card = ("(function(){var a=document.querySelectorAll('[data-surface-card=\"behaviour.rules\"]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()")
    page.evaluate("%s.scrollIntoView({block:'center'})" % card)
    shot(page, "a3-%s-04-panel-card-no-own-revert" % tag, card)


def paused_panel(page, url, tag, press, opener):
    opener(page, url, "compaction")
    shelf = ("(function(){var a=document.querySelectorAll('[data-coming-later] summary');"
             "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()")
    press(page, shelf, "the Coming later shelf")
    target = ("(function(){var a=document.querySelectorAll('[data-setting-id=\"chat-history.summarizer\"]');"
              "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()")
    page.wait_for_function("%s !== null" % target, timeout=10000)
    live = page.evaluate("[].filter.call(%s.querySelectorAll('button,input,select,textarea'),"
                         "function(n){return !n.disabled;}).length" % target)
    text = page.evaluate("%s.innerText" % target)
    say("  -> summarizer panel: %s; controls that can write: %s" % (json.dumps(text), live))
    page.evaluate("%s.scrollIntoView({block:'center'})" % target)
    shot(page, "a3-%s-05-parked-panel-paused" % tag, target)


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
            two_quick_presses(page, server.url, "d", click, open_desktop)
            slider_drag(page, server.url)
            reset_section(page, server.url, "d", click, open_desktop)
            panel_revert(page, server.url, "d", open_desktop)
            paused_panel(page, server.url, "d", click, open_desktop)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("dialog", lambda d: d.accept())
            page.on("pageerror", lambda e: cap.page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            two_quick_presses(page, server.url, "p", tap, open_phone)
            reset_section(page, server.url, "p", tap, open_phone)
            panel_revert(page, server.url, "p", open_phone)
            paused_panel(page, server.url, "p", tap, open_phone)
            pctx.close()
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    say("page errors: %d %s" % (len(cap.page_errors), json.dumps(cap.page_errors)))
    say("withheld frames: %d %s" % (len(cap.withheld), json.dumps(cap.withheld)))
    with open(os.path.join(OUT, "walk-a3.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S2 attempt 3 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(cap.walk) + "\n")
    return 1 if (cap.page_errors or cap.withheld) else 0


if __name__ == "__main__":
    sys.exit(main())
