"""settingslift S2 captures: the row states, walked the way a beginner meets them.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s2.py
Writes docs/superpowers/handbacks/2026-09-23-settingslift-s2-OPUS-4/: PNG frames,
side-by-side sheets against the mockup-v2 AFTER frames, and walk.txt (every real
click and what happened).

Order (addendum 2 (4)): the first section a new person opens, a save, a failed
save, a Reset, a Coming soon row -- at 1280x800 and 390x844 -- then More
options, one row in each state, a panel card's Save refused (addendum 3), and
three sections beside the mockup.

Real server on an ephemeral port (tests/lib_phone_shell_harness.py), real
Chromium through Playwright, real mouse clicks. Only the failed save is forced,
by refusing that one request in the page. A frame whose visible text holds this
computer's user or machine name is WITHHELD, never written; the guard is proved
to fire by a planted positive control at the start.
"""
import json
import os
import pathlib
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))

import lib_phone_shell_harness as harness  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-23-settingslift-s2-OPUS-4")
MOCK = pathlib.Path(REPO, "docs", "superpowers", "audits", "2026-09-22", "settingslift",
                    "mockup-v2.html").as_uri()
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
TERMINAL = "behaviour.terminal-tool"
PRIVATE = [v for v in (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")) if v and len(v) > 2]

walk = []
withheld = []
page_errors = []


def say(line):
    walk.append(line)
    print(line)


def row(sid):
    return ("(function(){var a=document.querySelectorAll('[data-setting-id=%s]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
            % json.dumps(sid))


def leaks(page):
    text = page.evaluate("document.body.innerText").lower()
    return [p for p in PRIVATE if p.lower() in text]


def shot(page, name, element_js=None):
    page.wait_for_timeout(300)  # let a toast finish arriving (220 ms)
    hit = leaks(page)
    if hit:
        withheld.append(name)
        say("WITHHELD %s (private text on screen)" % name)
        return None
    path = os.path.join(OUT, name + ".png")
    if element_js:
        handle = page.evaluate_handle(element_js)
        handle.as_element().screenshot(path=path)
    else:
        page.screenshot(path=path)
    say("frame %s" % name)
    return path


def state_line(page, sid):
    return page.evaluate(
        """(function(){var r=%s; if(!r) return 'no row';
          var p=[].map.call(r.querySelectorAll('[data-setting-status] .hr-set-pill'), function(n){return n.textContent.trim();});
          var live=r.closest('.hr-settings-phone') ? r.closest('.hr-settings-phone').querySelector('[data-set-live]')
                   : document.getElementById('set-live');
          var t=document.querySelector('#settings-undo-toast .hr-settings-undo-text');
          var e=r.querySelector('.hr-setting-error');
          return 'save-state=' + r.getAttribute('data-save-state') + ' pills=' + JSON.stringify(p)
            + ' live=' + JSON.stringify(live ? live.textContent : null)
            + ' toast=' + JSON.stringify(t ? t.textContent : null)
            + ' error=' + JSON.stringify(e && !e.hidden ? e.textContent : null);})()""" % row(sid))


def click(page, js, what):
    box = page.evaluate("(function(){var n=%s; n.scrollIntoView({block:'center'});"
                        "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2};})()" % js)
    page.mouse.click(box["x"], box["y"])
    say("click: %s at (%d,%d)" % (what, box["x"], box["y"]))


def tap(page, js, what):
    box = page.evaluate("(function(){var n=%s; n.scrollIntoView({block:'center'});"
                        "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2};})()" % js)
    page.touchscreen.tap(box["x"], box["y"])
    say("tap: %s at (%d,%d)" % (what, box["x"], box["y"]))


def refuse(page, on):
    page.evaluate("""(function(on){
      if (!window.__capReal) window.__capReal = window.fetch.bind(window);
      window.fetch = function (input, init) {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        if (on && init && String(init.method||'').toUpperCase()==='POST' && u.indexOf('/api/config/key')!==-1) {
          return Promise.resolve(new Response(JSON.stringify({message:'The server said no to this change.'}),
            {status:400, headers:{'Content-Type':'application/json'}}));
        }
        return window.__capReal(input, init);
      };})(%s)""" % json.dumps(on))


def open_desktop(page, url, section=None):
    page.goto(url)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined", timeout=45000)
    page.evaluate("window.settingsModal.open(%s)" % (json.dumps({"section": section}) if section else ""))
    page.wait_for_function("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20000)
    page.wait_for_timeout(400)


def open_phone(page, url, section=None):
    page.goto(url)
    page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                           timeout=45000)
    page.wait_for_function("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45000)
    page.evaluate("document.getElementById('hr-bar-settings').click()")
    page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
    if section:
        page.evaluate("document.querySelector('#hr-sheet-body button[data-settings-section=%s]').click()"
                      % json.dumps(section))
        page.wait_for_function("document.querySelector('[data-phone-level=\"b\"]') !== null", timeout=10000)
        # the section list draws no rows, so only a section loads the stores
        page.wait_for_function("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20000)
    page.wait_for_timeout(400)


def wait_state(page, sid, want):
    page.wait_for_function("(function(){var r=%s; return r && r.getAttribute('data-save-state')===%s;})()"
                           % (row(sid), json.dumps(want)), timeout=15000)


def beginner_walk(page, url, tag, press, opener):
    """First open, a save, a failed save, a Reset, a Coming soon row."""
    opener(page, url, None)
    shot(page, "%s-01-first-open" % tag)
    opener(page, url, "behaviour")
    sw = "%s.querySelector('[role=switch]')" % row(TERMINAL)
    if page.evaluate("%s.getAttribute('aria-checked')" % sw) == "true":
        press(page, sw, "Enable Terminal Tool (put it back to off first)")
        wait_state(page, TERMINAL, "saved")
        page.wait_for_timeout(1400)
    press(page, sw, "Enable Terminal Tool switch")
    wait_state(page, TERMINAL, "saved")
    say("  -> " + state_line(page, TERMINAL))
    cfg = page.evaluate("fetch('/api/config').then(function(r){return r.json();})")
    say("  -> server tools.terminal_enabled = %s" % json.dumps((cfg.get("tools") or {}).get("terminal_enabled")))
    shot(page, "%s-02-a-save" % tag)
    refuse(page, True)
    press(page, sw, "Enable Terminal Tool switch, with the save refused")
    wait_state(page, TERMINAL, "error")
    say("  -> " + state_line(page, TERMINAL))
    shot(page, "%s-03-a-failed-save" % tag)
    refuse(page, False)
    page.wait_for_timeout(5200)  # let the toast go, so the next frame shows the Reset alone
    shot(page, "%s-04-a-changed-row-before-reset" % tag)
    press(page, "%s.querySelector('[data-row-reset]')" % row(TERMINAL), "the row's Reset")
    page.wait_for_function("%s.getAttribute('aria-checked') === 'false'" % sw, timeout=15000)
    wait_state(page, TERMINAL, "saved")
    say("  -> " + state_line(page, TERMINAL))
    cfg = page.evaluate("fetch('/api/config').then(function(r){return r.json();})")
    say("  -> server tools.terminal_enabled = %s" % json.dumps((cfg.get("tools") or {}).get("terminal_enabled")))
    shot(page, "%s-05-after-reset" % tag)
    opener(page, url, "loop")
    page.evaluate("%s.scrollIntoView({block:'center'})" % row("loop.planner-weekdays"))
    page.wait_for_timeout(300)
    btn = "%s.querySelector('.hr-setting-control button')" % row("loop.planner-weekdays")
    before = page.evaluate("document.getElementById('settings-undo-toast') ? 1 : 0")
    press(page, btn, "Allowed weekdays (a Coming soon button)")
    page.wait_for_timeout(400)
    look = page.evaluate("(function(){var b=%s,c=getComputedStyle(b);"
                         "return {disabled:b.disabled, opacity:c.opacity, cursor:c.cursor};})()" % btn)
    say("  -> nothing happened: toast before/after %s/%s, button %s"
        % (before, page.evaluate("document.getElementById('settings-undo-toast') ? 1 : 0"), json.dumps(look)))
    shot(page, "%s-06-coming-soon-row" % tag)


def more_and_states(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    fold = "document.querySelector('[data-more-toggle=\"overseer\"]:not([hidden])')" if tag == "d" else \
        "(function(){var a=document.querySelectorAll('[data-more-toggle=\"overseer\"]');" \
        "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
    page.evaluate("%s.scrollIntoView({block:'center'})" % fold)
    page.wait_for_timeout(300)
    shot(page, "%s-07-more-options-folded" % tag)
    press(page, fold, "More options")
    say("  -> aria-expanded=%s text=%s" % (page.evaluate("%s.getAttribute('aria-expanded')" % fold),
                                            json.dumps(page.evaluate("%s.textContent" % fold))))
    page.evaluate("%s.scrollIntoView({block:'start'})" % fold)
    page.wait_for_timeout(300)
    shot(page, "%s-08-more-options-open" % tag)
    # one row in each state
    sw = "%s.querySelector('[role=switch]')" % row(TERMINAL)
    page.evaluate("""(function(){
      if (!window.__capReal) window.__capReal = window.fetch.bind(window);
      window.fetch = function (input, init) {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        if (init && String(init.method||'').toUpperCase()==='POST' && u.indexOf('/api/config/key')!==-1) {
          return new Promise(function (res, rej) { window.__capGo = function(){ window.__capReal(input, init).then(res, rej); }; });
        }
        return window.__capReal(input, init);
      };})()""")
    press(page, sw, "Enable Terminal Tool, with the reply held")
    wait_state(page, TERMINAL, "saving")
    say("  -> " + state_line(page, TERMINAL))
    shot(page, "%s-row-saving" % tag, row(TERMINAL))
    page.evaluate("window.__capGo()")
    wait_state(page, TERMINAL, "saved")
    shot(page, "%s-row-saved-and-changed" % tag, row(TERMINAL))
    page.evaluate("window.fetch = window.__capReal")
    refuse(page, True)
    press(page, sw, "Enable Terminal Tool, refused")
    wait_state(page, TERMINAL, "error")
    shot(page, "%s-row-not-saved" % tag, row(TERMINAL))
    refuse(page, False)
    press(page, "%s.querySelector('button[data-setting-retry]')" % row(TERMINAL), "Retry")
    wait_state(page, TERMINAL, "saved")
    say("  -> " + state_line(page, TERMINAL))
    if page.evaluate("!!%s.querySelector('[data-row-reset]')" % row(TERMINAL)):
        press(page, "%s.querySelector('[data-row-reset]')" % row(TERMINAL), "the row's Reset (tidy up)")
        page.wait_for_function("%s.getAttribute('aria-checked') === 'false'" % sw, timeout=15000)
    opener(page, url, "model-providers")
    page.evaluate("%s.scrollIntoView({block:'center'})" % row("model-providers.web-search-delegate"))
    shot(page, "%s-row-not-available" % tag, row("model-providers.web-search-delegate"))
    opener(page, url, "loop")
    page.evaluate("%s.scrollIntoView({block:'center'})" % row("loop.planner-weekdays"))
    shot(page, "%s-row-coming-soon" % tag, row("loop.planner-weekdays"))


def panel_save_refused(page, url, tag, press, opener):
    """Addendum 3: a panel card's Save, refused -- the panel's own error, no "Saved."."""
    opener(page, url, "behaviour")
    card = ("(function(){var a=document.querySelectorAll('[data-surface-card=\"behaviour.rules\"]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()")
    page.wait_for_function("%s !== null" % card, timeout=15000)
    page.evaluate("""(function(){
      window.__capToasts = [];
      new MutationObserver(function(){ var t=document.getElementById('settings-undo-toast');
        if (t && window.__capToasts.indexOf(t.textContent) === -1) window.__capToasts.push(t.textContent); })
        .observe(document.body, {childList:true, subtree:true, characterData:true});
      if (!window.__capReal) window.__capReal = window.fetch.bind(window);
      window.fetch = function (input, init) {
        var u = typeof input === 'string' ? input : (input && input.url) || '';
        if (init && String(init.method||'').toUpperCase()==='POST' && u.indexOf('/api/customizations')!==-1) {
          return Promise.resolve(new Response(JSON.stringify({message:'The server said no to this change.'}),
            {status:400, headers:{'Content-Type':'application/json'}}));
        }
        return window.__capReal(input, init);
      };})()""")
    press(page, "%s.querySelector('[data-surface-save]')" % card, "the Rules card's Save, with the save refused")
    page.wait_for_function("(document.getElementById('p16-toast')||{}).textContent", timeout=15000)
    say("  -> the panel said %s; settings toasts mounted: %s"
        % (json.dumps(page.evaluate("document.getElementById('p16-toast').textContent")),
           json.dumps(page.evaluate("window.__capToasts"))))
    shot(page, "%s-09-a-panel-save-refused" % tag)
    page.evaluate("window.fetch = window.__capReal")


def mock_frames(browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(MOCK)
    out = {}
    for sid in ("behaviour", "speech", "compaction"):
        frames = page.query_selector_all("#%s .frame" % sid)
        for i, kind in enumerate(("d", "p")):
            path = os.path.join(OUT, "_mock-%s-%s.png" % (sid, kind))
            frames[i].scroll_into_view_if_needed()
            frames[i].screenshot(path=path)
            out[(sid, kind)] = path
    page.close()
    return out


def sheet(ours, mock, name):
    a, b = Image.open(ours), Image.open(mock)
    h = max(a.height, b.height) + 28
    img = Image.new("RGB", (a.width + b.width + 24, h), (24, 24, 27))
    img.paste(a, (0, 28))
    img.paste(b, (a.width + 24, 28))
    d = ImageDraw.Draw(img)
    d.text((8, 8), "BUILT (this run)", fill=(228, 228, 231))
    d.text((a.width + 32, 8), "MOCKUP-V2 AFTER", fill=(228, 228, 231))
    path = os.path.join(OUT, name + ".png")
    img.save(path)
    say("sheet %s" % name)


def sections(page, url, tag, opener, mocks):
    for sid in ("behaviour", "speech", "compaction"):
        opener(page, url, sid)
        path = shot(page, "%s-10-%s" % (tag, sid))
        if path:
            sheet(path, mocks[(sid, tag)], "%s-10-%s-beside-mockup" % (tag, sid))


def main():
    os.makedirs(OUT, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    server.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            mocks = mock_frames(browser)
            dctx = browser.new_context(viewport=DESKTOP, device_scale_factor=1)
            page = dctx.new_page()
            page.on("pageerror", lambda e: page_errors.append("desktop: %s" % e))
            # the privacy guard must be able to fire: plant, check, remove
            page.goto(server.url)
            if PRIVATE:
                page.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                              "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(page), "privacy guard did not see planted text"
                page.evaluate("document.getElementById('cap-plant').remove()")
                say("privacy guard: positive control fired on planted text")
            say("== computer 1280x800 ==")
            beginner_walk(page, server.url, "d", click, open_desktop)
            more_and_states(page, server.url, "d", click, open_desktop)
            panel_save_refused(page, server.url, "d", click, open_desktop)
            sections(page, server.url, "d", open_desktop, mocks)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("pageerror", lambda e: page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            beginner_walk(page, server.url, "p", tap, open_phone)
            more_and_states(page, server.url, "p", tap, open_phone)
            panel_save_refused(page, server.url, "p", tap, open_phone)
            sections(page, server.url, "p", open_phone, mocks)
            pctx.close()
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    for path in pathlib.Path(OUT).glob("_mock-*.png"):
        path.unlink()
    say("page errors: %d %s" % (len(page_errors), json.dumps(page_errors)))
    say("withheld frames: %d %s" % (len(withheld), json.dumps(withheld)))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S2 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(walk) + "\n")
    return 1 if (page_errors or withheld) else 0


if __name__ == "__main__":
    sys.exit(main())
