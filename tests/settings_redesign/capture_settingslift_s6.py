"""settingslift S6 captures: Behaviour, Advanced and the Storage row, walked in beginner order.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s6.py
Writes docs/superpowers/handbacks/2026-09-24-settingslift-s6-OPUS-2/: PNG frames at
1280x800 and 390x844, side-by-side sheets against the mockup-v2 AFTER frames, a
sha256 manifest, and walk.txt (every real click and what the page said back).

Order: the section a beginner opens first (Behaviour), the big safety switch and
its typed-words dialog (cancelled), the review reasons in More options (one off
through its warning, then back on), the parked terminal switch (Coming soon),
the tool options, the one Save on the rules card; then Advanced -- a time limit
set to No limit and back, the two starter kits (each through the Settings
dialog that asks before it overwrites); then the Old chat files row in Chat
history, and its delete asking in the Settings dialog (kept); then the three
sections beside the mockup.

Real server on an ephemeral port (tests/lib_phone_shell_harness.py) in a
throwaway project; real Chromium through Playwright; real mouse clicks and taps.
A frame whose visible text holds this computer's user or machine name is
WITHHELD, never written; the guard is proved to fire by a planted positive
control at the start.
"""
import hashlib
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

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-24-settingslift-s6-OPUS-2")
MOCK = pathlib.Path(REPO, "docs", "superpowers", "audits", "2026-09-22", "settingslift",
                    "mockup-v2.html").as_uri()
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
SECTIONS = ("behaviour", "advanced", "chat-history")
OVERSEER = "behaviour.overseer-enabled"
TERMINAL = "behaviour.terminal-tool"
SCAN_PROVIDER = "behaviour.skill-scan-provider"
RULES = "behaviour.rules"
CLEANUP = "chat-history.storage-cleanup"
PRIVATE = [v for v in (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")) if v and len(v) > 2]

walk = []
withheld = []
page_errors = []
failed_loads = []


def say(line):
    walk.append(line)
    print(line)


def row(sid):
    return ("(function(){var a=document.querySelectorAll('[data-setting-id=%s]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return a[0]||null;})()"
            % json.dumps(sid))


def first_visible(selector):
    return ("(function(){var a=document.querySelectorAll(%s);"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
            % json.dumps(selector))


def leaks(page):
    text = page.evaluate("document.body.innerText").lower()
    return [p for p in PRIVATE if p.lower() in text]


def shot(page, name):
    page.wait_for_timeout(300)
    if leaks(page):
        withheld.append(name)
        say("WITHHELD %s (private text on screen)" % name)
        return None
    path = os.path.join(OUT, name + ".png")
    page.screenshot(path=path)
    say("frame %s" % name)
    return path


def state_line(page, sid):
    return page.evaluate(
        """(function(){var r=%s; if(!r) return 'no row';
          var p=[].map.call(r.querySelectorAll('[data-setting-status] .hr-set-pill'), function(n){return n.textContent.trim();});
          var live=r.closest('.hr-settings-phone') ? r.closest('.hr-settings-phone').querySelector('[data-set-live]')
                   : document.getElementById('set-live');
          var e=r.querySelector('.hr-setting-error');
          return 'save-state=' + r.getAttribute('data-save-state') + ' pills=' + JSON.stringify(p)
            + ' live=' + JSON.stringify(live ? live.textContent : null)
            + ' error=' + JSON.stringify(e && !e.hidden ? e.textContent : null);})()""" % row(sid))


def _point(page, js):
    return page.evaluate("(function(){var n=%s; n.scrollIntoView({block:'center'});"
                         "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2};})()" % js)


def click(page, js, what):
    box = _point(page, js)
    page.mouse.click(box["x"], box["y"])
    say("click: %s at (%d,%d)" % (what, box["x"], box["y"]))


def tap(page, js, what):
    box = _point(page, js)
    page.touchscreen.tap(box["x"], box["y"])
    say("tap: %s at (%d,%d)" % (what, box["x"], box["y"]))


def settled(page, sid, timeout=15000):
    page.wait_for_function("(function(){var r=%s; var s=r && r.getAttribute('data-save-state');"
                           " return s && s !== 'saving';})()" % row(sid), timeout=timeout)
    say("  -> " + state_line(page, sid))


def open_desktop(page, url, section=None):
    page.goto(url)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined", timeout=45000)
    page.evaluate("window.settingsModal.open(%s)" % (json.dumps({"section": section}) if section else ""))
    page.wait_for_function("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20000)
    page.wait_for_timeout(500)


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
        page.wait_for_function("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20000)
    page.wait_for_timeout(600)


DLG = "document.querySelector('#modal-root [data-set-dialog]')"


def dialog_answer(page, press, which, name):
    """The S3 Settings dialog is open: say what it asks, then press one of its
    buttons ('confirm' or 'cancel') the way a person does."""
    page.wait_for_function("%s !== null" % DLG, timeout=10000)
    page.wait_for_timeout(400)
    said = page.evaluate("""(function(){var d=%s;
      var t=document.getElementById(d.getAttribute('aria-labelledby'));
      var q=function(s){var n=d.querySelector(s); return n ? n.textContent.trim() : null;};
      return {title: t ? t.textContent.trim() : null, lost: q('[data-dialog-consequence]'),
              yes: q('[data-dialog-confirm]'), no: q('[data-dialog-cancel]')};})()""" % DLG)
    say("  dialog asks %s -- %s [%s | %s]" % (json.dumps(said["title"]), json.dumps(said["lost"]),
                                              said["no"], said["yes"]))
    return said


def dialog_press(page, press, which, name):
    press(page, "%s.querySelector('[data-dialog-%s]')" % (DLG, which), name)
    page.wait_for_function("%s === null" % DLG, timeout=20000)


def fold(group):
    return first_visible('[data-more-toggle="%s"]' % group)


def open_fold(page, press, group):
    t = fold(group)
    if page.evaluate("%s.getAttribute('aria-expanded')" % t) != "true":
        press(page, t, "More options in the %s group" % group)
        page.wait_for_function("%s.getAttribute('aria-expanded') === 'true'" % t, timeout=5000)


def behaviour_walk(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    shot(page, "%s-01-behaviour-first-open" % tag)
    # the big switch: OFF asks for the typed words; Cancel keeps it on
    sw = "%s.querySelector('[role=switch]')" % row(OVERSEER)
    say("  overseer switch aria-checked=%s" % page.evaluate("%s.getAttribute('aria-checked')" % sw))
    press(page, sw, "Double-check risky actions (turn off)")
    page.wait_for_selector("#a3dm-input", timeout=5000)
    say("  -> dialog: %s" % json.dumps(page.evaluate("document.getElementById('a3dm-title').textContent")))
    shot(page, "%s-02-overseer-off-asks-for-the-words" % tag)
    press(page, "document.querySelector('.a3dm-btn-cancel')", "the dialog's Cancel")
    settled(page, OVERSEER)
    say("  overseer switch aria-checked=%s" % page.evaluate("%s.getAttribute('aria-checked')" % sw))
    shot(page, "%s-03-overseer-kept-on" % tag)
    # How strict: two buttons (mockup v2), a pick saves; then back as it was
    strict_row = row("behaviour.overseer-sensitivity")
    was = page.evaluate("%s.querySelector('[role=radio][aria-checked=true]').getAttribute('data-value')" % strict_row)
    other = "strict" if was == "standard" else "standard"
    press(page, "%s.querySelector('[role=radio][data-value=%s]')" % (strict_row, other), "How strict: " + other)
    settled(page, "behaviour.overseer-sensitivity")
    shot(page, "%s-03b-how-strict-picked" % tag)
    press(page, "%s.querySelector('[role=radio][data-value=%s]')" % (strict_row, was), "How strict: " + was + " (back as it was)")
    settled(page, "behaviour.overseer-sensitivity")
    # the review reasons live in the Safety review fold
    open_fold(page, press, "overseer")
    reason = first_visible("[data-security-class-row]")
    sid = page.evaluate("%s.getAttribute('data-setting-id')" % reason)
    count = page.evaluate("document.querySelectorAll('[data-security-class-row]').length")
    say("  review reasons drawn as rows: %d (first %s)" % (count, sid))
    page.evaluate("%s.scrollIntoView({block:'center'})" % reason)
    shot(page, "%s-04-safety-more-options" % tag)
    rsw = "%s.querySelector('[role=switch]')" % row(sid)
    press(page, rsw, "the first review reason (turn off)")
    page.wait_for_selector("[data-sec-warn-overlay]", timeout=5000)
    shot(page, "%s-05-reason-off-warns" % tag)
    press(page, "document.querySelector('[data-sec-warn-action=confirm]')", "the warning's Switch this reason off")
    settled(page, sid)
    shot(page, "%s-06-reason-off-saved" % tag)
    page.wait_for_timeout(1200)
    press(page, rsw, "the same reason (back on; on asks nothing)")
    settled(page, sid)
    a3 = page.evaluate("fetch('/api/engine-rebuild/a3-config').then(function(r){return r.json();})")
    say("  -> server disabled_classes now %s" % json.dumps(a3.get("disabled_classes")))
    # tools
    # review B2: the terminal switch is parked (only the Stable engine reads it)
    tsw = "%s.querySelector('[role=switch]')" % row(TERMINAL)
    page.evaluate("%s.scrollIntoView({block:'center'})" % row(TERMINAL))
    say("  terminal row: %s, switch disabled=%s, says %s" % (
        state_line(page, TERMINAL), page.evaluate("%s.disabled" % tsw),
        json.dumps(page.evaluate("%s.querySelector('.hr-setting-copy').textContent.trim()" % row(TERMINAL)))))
    shot(page, "%s-07-terminal-parked" % tag)
    open_fold(page, press, "tools")
    sel = "%s.querySelector('select')" % row(SCAN_PROVIDER)
    opts = page.evaluate("[].map.call(%s.options, function(o){return o.textContent;})" % sel)
    say("  skill checker offers %s" % json.dumps(opts))
    page.evaluate("%s.scrollIntoView({block:'center'})" % row(SCAN_PROVIDER))
    shot(page, "%s-08-tool-options" % tag)
    if len(opts) > 1:
        values = page.evaluate("[].map.call(%s.options, function(o){return o.value;})" % sel)
        press(page, sel, "the Skill checker dropdown")
        page.evaluate("(function(s,v){s.value=v; s.dispatchEvent(new Event('change',{bubbles:true}));})(%s,%s)"
                      % (sel, json.dumps(values[1])))
        say("  picked %s" % json.dumps(opts[1]))
        settled(page, SCAN_PROVIDER)
    # rules card: one Save, owned by the card
    page.evaluate("%s.scrollIntoView({block:'center'})" % row(RULES))
    saves = page.evaluate("(function(){var r=%s; return [].filter.call(r.querySelectorAll('button'), function(b){"
                          "return b.getClientRects().length && /save/i.test(b.textContent);}).map(function(b){"
                          "return b.textContent.trim();});})()" % row(RULES))
    say("  project rules card: visible save buttons %s" % json.dumps(saves))
    shot(page, "%s-09-rules-one-save" % tag)


def advanced_walk(page, url, tag, press, opener):
    opener(page, url, "advanced")
    shot(page, "%s-10-advanced-first-open" % tag)
    nl = first_visible("[data-timeout-nolimit]")
    sid = page.evaluate("%s.closest('[data-setting-id]').getAttribute('data-setting-id')" % nl)
    num = "%s.querySelector('input[type=number]')" % row(sid)
    say("  %s before: number=%s nolimit=%s" % (sid, page.evaluate("%s.value" % num),
                                              page.evaluate("%s.getAttribute('aria-checked')" % nl)))
    press(page, nl, "No limit for %s" % sid)
    settled(page, sid)
    say("  number now %s, disabled=%s" % (json.dumps(page.evaluate("%s.value" % num)),
                                          page.evaluate("%s.disabled" % num)))
    shot(page, "%s-11-time-limit-no-limit" % tag)
    page.wait_for_timeout(1200)
    press(page, nl, "No limit for %s (off again)" % sid)
    settled(page, sid)
    say("  number now %s" % json.dumps(page.evaluate("%s.value" % num)))
    for sid, btn, name in (("advanced.preset-pinpals", "[data-preset-apply]", "Workflow preset Apply"),
                           ("advanced.preset-skills", "[data-preset-copy]", "Bundled skills Copy skills")):
        press(page, "%s.querySelector('%s')" % (row(sid), btn), name)
        dialog_answer(page, press, "confirm", name)
        if sid == "advanced.preset-pinpals":
            shot(page, "%s-12a-starter-kit-asks-first" % tag)
        dialog_press(page, press, "confirm", "the dialog's " + ("Overwrite pinpals.md" if sid.endswith("pinpals")
                                                                 else "Replace the folder"))
        page.wait_for_function("(function(){var r=%s.querySelector('[data-preset-result]');"
                               " return r && r.textContent.trim();})()" % row(sid), timeout=20000)
        say("  -> %s says %s" % (sid, json.dumps(
            page.evaluate("%s.querySelector('[data-preset-result]').textContent" % row(sid)))))
    page.evaluate("%s.scrollIntoView({block:'center'})" % row("advanced.preset-pinpals"))
    shot(page, "%s-12-starter-kits-applied" % tag)


def storage_walk(page, url, tag, press, opener):
    opener(page, url, "chat-history")
    press(page, "%s.querySelector('[data-cleanup-scan]')" % row(CLEANUP), "Scan for leftovers")
    page.wait_for_function("(function(){var r=%s.querySelector('[data-cleanup-result]');"
                           " return r && r.textContent.trim();})()" % row(CLEANUP), timeout=20000)
    say("  -> %s" % json.dumps(page.evaluate("%s.querySelector('[data-cleanup-result]').textContent" % row(CLEANUP))))
    shot(page, "%s-13-old-chat-files-scanned" % tag)
    # A fresh project has nothing to delete, so this scan's answer is the
    # walk's own (two leftover checkpoints, one old revert backup) -- the one
    # answered response in this walk; the delete is kept, so nothing is sent.
    page.route("**/api/cleanup/scan", lambda r: r.fulfill(status=200, content_type="application/json",
               body=json.dumps({"checkpoints": {"orphaned": 2}, "sidecars": {"count": 1, "storage_bytes": 2048}})))
    press(page, "%s.querySelector('[data-cleanup-scan]')" % row(CLEANUP), "Scan again (answered by the walk)")
    page.wait_for_function("!%s.querySelector('[data-cleanup-delete=sidecars]').hidden" % row(CLEANUP), timeout=20000)
    press(page, "%s.querySelector('[data-cleanup-delete=sidecars]')" % row(CLEANUP), "Delete old backups")
    dialog_answer(page, press, "cancel", "Delete old backups")
    shot(page, "%s-14-delete-asks-first" % tag)
    dialog_press(page, press, "cancel", "the dialog's Keep them")
    page.unroute("**/api/cleanup/scan")
    say("  -> kept; the row still says %s" % json.dumps(
        page.evaluate("%s.querySelector('[data-cleanup-result]').textContent" % row(CLEANUP))))


def mock_frames(browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(MOCK)
    out = {}
    for sid in SECTIONS:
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
    img.save(os.path.join(OUT, name + ".png"))
    say("sheet %s" % name)


def sections(page, url, tag, opener, mocks):
    for sid in SECTIONS:
        opener(page, url, sid)
        path = shot(page, "%s-20-%s" % (tag, sid))
        if path:
            sheet(path, mocks[(sid, tag)], "%s-20-%s-beside-mockup" % (tag, sid))


def watch(page, tag):
    page.on("pageerror", lambda e: page_errors.append("%s: %s" % (tag, e)))
    page.on("response", lambda r: failed_loads.append("%s http %d %s %s" % (
        tag, r.status, r.request.method, r.url.split("?")[0].split("//", 1)[-1].split("/", 1)[-1]))
        if r.status >= 400 else None)

    def dialog(d):
        # No browser box should open any more (S3); one that does is a defect.
        say("  BROWSER BOX (defect): %s -> dismissed" % json.dumps(d.message.replace("\n", " ")))
        page_errors.append("%s: browser box %s" % (tag, d.message[:80]))
        d.dismiss()
    page.on("dialog", dialog)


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
            watch(page, "desktop")
            page.goto(server.url)
            if PRIVATE:
                page.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                              "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(page), "privacy guard did not see planted text"
                page.evaluate("document.getElementById('cap-plant').remove()")
                say("privacy guard: positive control fired on planted text")
            say("== computer 1280x800 ==")
            behaviour_walk(page, server.url, "d", click, open_desktop)
            advanced_walk(page, server.url, "d", click, open_desktop)
            storage_walk(page, server.url, "d", click, open_desktop)
            sections(page, server.url, "d", open_desktop, mocks)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            watch(page, "phone")
            say("== phone 390x844 ==")
            behaviour_walk(page, server.url, "p", tap, open_phone)
            advanced_walk(page, server.url, "p", tap, open_phone)
            storage_walk(page, server.url, "p", tap, open_phone)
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
    say("failed loads (status >= 400): %d %s" % (len(failed_loads), json.dumps(sorted(set(failed_loads)))))
    say("withheld frames: %d %s" % (len(withheld), json.dumps(withheld)))
    lines = []
    for path in sorted(pathlib.Path(OUT).glob("*.png")):
        lines.append("%s  %s" % (hashlib.sha256(path.read_bytes()).hexdigest(), path.name))
    manifest = "\n".join(lines) + "\n"
    with open(os.path.join(OUT, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(manifest)
    say("frames: %d; manifest sha256 %s" % (len(lines), hashlib.sha256(manifest.encode("utf-8")).hexdigest()))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S6 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(walk) + "\n")
    return 1 if (page_errors or withheld) else 0


if __name__ == "__main__":
    sys.exit(main())
