"""settingslift S7 captures: Chats, Compaction, Speech, Appearance, Sound and
Keyboard shortcuts, in the order a beginner meets them.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s7.py
Writes PNGs and walk.txt into docs/superpowers/handbacks/2026-09-24-settingslift-s7-OPUS-1/captures/.

At 1280x800 and 390x844, real clicks / taps (Playwright mouse / touchscreen)
on a real server (its own port) press every control S7 names and write what
happened. One stand-in, named in the walk: the cleanup scan answer, so a
fresh test project has something to clean (the delete goes to the real
server, which re-derives the list itself). Each section frame is set beside
its mockup-v2 AFTER frame (Sound and Keyboard shortcuts beside Appearance,
where the mockup drew them before the LA split them out).
Helpers and the privacy guard come from capture_settingslift_s2.py.
"""
import json
import os
import pathlib
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import capture_settingslift_s2 as cap  # noqa: E402
from capture_settingslift_s2 import (  # noqa: E402
    DESKTOP, PHONE, PRIVATE, REPO, click, harness, leaks, open_desktop, row, say,
    sync_playwright, tap, wait_state,
)

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-24-settingslift-s7-OPUS-1", "captures")
cap.OUT = OUT  # shot() and sheet() write here
MOCK = pathlib.Path(REPO, "docs", "superpowers", "audits", "2026-09-22", "settingslift",
                    "mockup-v2.html").as_uri()
DLG = "document.querySelector('#modal-root [data-set-dialog]')"

FAKE_SCAN = """(function(){
  if (!window.__capScanReal) window.__capScanReal = window.fetch.bind(window);
  window.__capPosts = [];
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var m = String((init && init.method) || 'GET').toUpperCase();
    if (m === 'GET' && u.indexOf('/api/cleanup/scan') !== -1) {
      return Promise.resolve(new Response(JSON.stringify({
        checkpoints: {total: 5, orphaned: 3}, sidecars: {count: 2}}),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    if (m === 'POST' && u.indexOf('/api/cleanup/execute') !== -1) window.__capPosts.push(init.body);
    return window.__capScanReal(input, init);
  };
  return 1;
})()"""


def btn(sid):
    return "%s.querySelector('.hr-setting-control button')" % row(sid)


def said(page, sid):
    return page.evaluate("(function(){var r=%s; var n=r && r.querySelector('[data-action-result]');"
                         " return n && !n.hidden ? n.textContent.trim() : null;})()" % row(sid))


def wait_said(page, sid, prefix=""):
    page.wait_for_function("(function(){var r=%s; var n=r && r.querySelector('[data-action-result]');"
                           " return n && !n.hidden && n.textContent.indexOf(%s) !== -1;})()"
                           % (row(sid), json.dumps(prefix)), timeout=20000)
    say("  -> row says: %s" % said(page, sid))


def parked_line(page, sid):
    return page.evaluate("""(function(){var r=%s; if(!r) return 'no row';
      var p=r.querySelector('[data-setting-status] .hr-set-pill');
      var c=[].slice.call(r.querySelectorAll('.hr-setting-control button, .hr-setting-control select, .hr-setting-control input'));
      return 'pill=' + JSON.stringify(p ? p.textContent.trim() : null) + ' controls=' + c.length
        + ' live=' + c.filter(function(n){return !n.disabled;}).length;})()""" % row(sid))


def press_parked(page, sid, press):
    """A Coming soon control: pressed for real, and nothing may happen."""
    before = page.evaluate("JSON.stringify(window.__capPosts || [])")
    target = "%s.querySelector('.hr-setting-control button, .hr-setting-control select')" % row(sid)
    press(page, target, "%s (Coming soon)" % sid)
    page.wait_for_timeout(250)
    after = page.evaluate("JSON.stringify(window.__capPosts || [])")
    say("  -> %s; dialog=%s; requests changed=%s" % (parked_line(page, sid),
        page.evaluate("%s !== null" % DLG), before != after))


def open_phone_s7(page, url, section):
    """The phone path with real taps; a section with no value rows loads nothing."""
    page.goto(url)
    page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                           timeout=45000)
    page.wait_for_function("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45000)
    tap(page, "document.getElementById('hr-bar-settings')", "the Settings bar button")
    page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
    if section is None:
        page.wait_for_timeout(400)
        return
    tap(page, "document.querySelector('#hr-sheet-body button[data-settings-section=%s]')" % json.dumps(section),
        "the %s section" % section)
    page.wait_for_function("document.querySelector('[data-phone-level=\"b\"]') !== null", timeout=10000)
    page.wait_for_function("window.SettingsSave && (window.SettingsSave.isPrimed() || !document.querySelector("
                           "'[data-phone-level=\"b\"] [data-setting-kind=\"row\"]'))", timeout=20000)
    page.wait_for_timeout(400)


def open_desk(page, url, section):
    open_desktop(page, url, section)


def top(page):
    page.evaluate("(function(){var a=document.querySelectorAll('.hr-settings-content, [data-phone-scroll],"
                  " #hr-sheet-body'); for(var i=0;i<a.length;i++){a[i].scrollTop=0;}})()")
    page.wait_for_timeout(150)


# ---------------------------------------------------------------- the walks

def chats_walk(page, url, tag, press, opener):
    say("-- Chats (%s)" % tag)
    opener(page, url, "chat-history")
    page.wait_for_function("(function(){var r=%s; var f=r && r.querySelector('[data-chats-folder]');"
                           " return f && f.textContent && f.textContent.indexOf('Finding') === -1;})()"
                           % row("chat-history.location"), timeout=15000)
    say("  nav/title: %s" % page.evaluate(
        "(function(){var t=document.querySelector('[data-section-id=\"chat-history\"]');"
        " var s=[].filter.call(document.querySelectorAll('[data-section-intro]'), function(n){"
        "return n.getClientRects().length;})[0]; return JSON.stringify([t ? t.textContent.trim() : null,"
        " s ? s.textContent.trim() : null]);})()"))
    say("  where saved: folder=%s count=%s" % (
        page.evaluate("%s.querySelector('[data-chats-folder]').textContent" % row("chat-history.location")),
        page.evaluate("%s.querySelector('[data-chats-count]').textContent" % row("chat-history.location"))))
    top(page)
    first = cap.shot(page, "%s-01-chats" % tag)
    press(page, btn("chat-history.location"), "Copy path")
    wait_said(page, "chat-history.location", "Copied")
    if tag == "d":
        with page.expect_download(timeout=20000) as info:
            press(page, btn("chat-history.export"), "Download")
        say("  -> download: %s" % info.value.suggested_filename)
    else:
        press(page, btn("chat-history.export"), "Download")
    wait_said(page, "chat-history.export", "Downloaded")
    cap.shot(page, "%s-02-chats-downloaded" % tag)
    press(page, btn("chat-history.storage-cleanup"), "Clean up (fresh project)")
    wait_said(page, "chat-history.storage-cleanup", "Nothing")
    cap.shot(page, "%s-03-chats-nothing-to-clean" % tag)
    say("  stand-in: the cleanup scan answers 3 leftover checkpoints and 2 old undo copies")
    page.evaluate(FAKE_SCAN)
    press(page, btn("chat-history.storage-cleanup"), "Clean up (with leftovers)")
    page.wait_for_function("%s !== null" % DLG, timeout=10000)
    page.wait_for_timeout(350)
    say("  -> dialog: %s" % page.evaluate("%s.innerText.replace(/\\s+/g, ' ').trim()" % DLG))
    say("  -> focus on: %s" % page.evaluate("document.activeElement && document.activeElement.textContent.trim()"))
    cap.shot(page, "%s-04-chats-cleanup-asks" % tag)
    press(page, "%s.querySelector('[data-dialog-cancel]')" % DLG, "Keep them")
    page.wait_for_function("%s === null" % DLG, timeout=10000)
    say("  -> delete requests after Keep them: %d" % page.evaluate("window.__capPosts.length"))
    press(page, btn("chat-history.storage-cleanup"), "Clean up (again)")
    page.wait_for_function("%s !== null" % DLG, timeout=10000)
    press(page, "%s.querySelector('[data-dialog-confirm]')" % DLG, "Clean up (confirm)")
    page.wait_for_function("%s === null" % DLG, timeout=15000)
    say("  -> delete requests: %s" % page.evaluate("JSON.stringify(window.__capPosts)"))
    wait_said(page, "chat-history.storage-cleanup", "Cleaned up")
    for sid in ("chat-history.import", "chat-history.auto-delete", "chat-history.auto-titles"):
        press_parked(page, sid, press)
    cap.shot(page, "%s-05-chats-coming-soon" % tag)
    return first


def compaction_walk(page, url, tag, press, opener):
    say("-- Compaction (%s)" % tag)
    opener(page, url, "compaction")
    say("  notice: %s" % page.evaluate("(function(){var n=[].filter.call(document.querySelectorAll("
                                       "'[data-group-notice]'), function(x){return x.getClientRects().length;})[0];"
                                       " return n ? n.textContent.trim() : null;})()"))
    press_parked(page, "compaction.auto", press)
    top(page)
    first = cap.shot(page, "%s-06-compaction" % tag)
    fold = ("(function(){var a=document.querySelectorAll('[data-more-toggle=\"compaction\"]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length) return a[i];} return null;})()")
    press(page, fold, "More options (compaction)")
    say("  -> fold open=%s rows inside=%s" % (
        page.evaluate("%s.getAttribute('aria-expanded')" % fold),
        page.evaluate("%s.__foldBody.querySelectorAll('[data-setting-id]').length" % fold)))
    cap.shot(page, "%s-07-compaction-more-open" % tag)
    return first


def speech_walk(page, url, tag, press, opener):
    say("-- Speech (%s)" % tag)
    opener(page, url, "speech")
    shown = page.evaluate("JSON.stringify(['speech.speed','speech.pitch','speech.volume'].map(function(i){"
                          "var a=document.querySelectorAll('[data-setting-id=\"'+i+'\"]'); var r=null;"
                          "for(var k=0;k<a.length;k++){if(a[k].getClientRects().length){r=a[k];break;}}"
                          "var n=r&&r.querySelector('[data-slider-value]'); return n?n.textContent:null;}))")
    say("  printed values: %s" % shown)
    top(page)
    first = cap.shot(page, "%s-08-speech" % tag)
    press(page, btn("speech.preview"), "Play sample")
    page.wait_for_timeout(300)
    say("  -> page errors so far: %d" % len(cap.page_errors))
    slider = "%s.querySelector('input[type=range]')" % row("speech.speed")
    press(page, slider, "the Speed slider")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(200)
    wait_state(page, "speech.speed", "saved")
    say("  -> speed printed=%s aria-valuetext=%s saved rate=%s" % (
        page.evaluate("%s.querySelector('[data-slider-value]').textContent" % row("speech.speed")),
        page.evaluate("%s.getAttribute('aria-valuetext')" % slider),
        page.evaluate("JSON.parse(localStorage.getItem('hr.readAloud.settings') || '{}').rate")))
    cap.shot(page, "%s-09-speech-speed-moved" % tag)
    press(page, "%s.querySelector('[data-row-reset]')" % row("speech.speed"), "Reset (speed)")
    page.wait_for_function("%s.querySelector('[data-slider-value]').textContent === '1.0x'" % row("speech.speed"),
                           timeout=10000)
    say("  -> speed printed after Reset: %s" % page.evaluate(
        "%s.querySelector('[data-slider-value]').textContent" % row("speech.speed")))
    sw = "%s.querySelector('[role=switch]')" % row("speech.read-thinking")
    press(page, sw, "Read the thinking aloud")
    wait_state(page, "speech.read-thinking", "saved")
    say("  -> saved where: %s" % page.evaluate(
        "%s.querySelector('[data-saved-where]').textContent.trim()" % row("speech.read-thinking")))
    press(page, sw, "Read the thinking aloud (back)")
    wait_state(page, "speech.read-thinking", "saved")
    return first


def appearance_walk(page, url, tag, press, opener):
    say("-- Appearance (%s)" % tag)
    opener(page, url, "appearance")
    for sid in ("appearance.theme", "appearance.accent", "appearance.text-size",
                "appearance.density", "appearance.code-font"):
        press_parked(page, sid, press)
    top(page)
    return cap.shot(page, "%s-10-appearance" % tag)


def sound_walk(page, url, tag, press, opener):
    say("-- Sound & notifications (%s)" % tag)
    opener(page, url, "sound")
    sid = "appearance.audio-notifications"
    sw = "%s.querySelector('[role=switch]')" % row(sid)
    before = page.evaluate("localStorage.getItem('audioNotificationsEnabled')")
    press(page, sw, "Play a sound when a reply is ready")
    wait_state(page, sid, "saved")
    say("  -> stored %s -> %s; saved where: %s" % (before, page.evaluate(
        "localStorage.getItem('audioNotificationsEnabled')"), page.evaluate(
        "%s.querySelector('[data-saved-where]').textContent.trim()" % row(sid))))
    top(page)
    shot = cap.shot(page, "%s-11-sound-saved" % tag)
    press(page, sw, "Play a sound (back on)")
    wait_state(page, sid, "saved")
    return shot


def shortcuts_walk(page, url, tag, press, opener):
    say("-- Keyboard shortcuts (%s)" % tag)
    opener(page, url, "shortcuts")
    count = page.evaluate("[].filter.call(document.querySelectorAll('[data-shortcut]'), function(n){"
                          "return n.getClientRects().length;}).length")
    say("  shortcuts listed: %d (registered, not hidden: %d)" % (count, page.evaluate(
        "window.ShortcutManager.getAll().filter(function(d){return !d.hidden;}).length")))
    top(page)
    first = cap.shot(page, "%s-12-shortcuts" % tag)
    box = ("(function(){var a=document.querySelectorAll('[data-shortcut-search]');"
           "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length) return a[i];} return null;})()")
    names = ("JSON.stringify([].filter.call(document.querySelectorAll('[data-shortcut]'), function(n){"
             "return n.getClientRects().length;}).map(function(n){"
             "return n.querySelector('[data-shortcut-name]').textContent;}))")
    for i, (words, label) in enumerate((("send", "words"), ("ctrl+l", "keys"), ("zzqq", "no-match"))):
        press(page, box, "the shortcut search")
        page.keyboard.press("Control+A")
        page.keyboard.type(words)
        page.wait_for_timeout(250)
        say("  typed %r -> %s" % (words, page.evaluate(names)))
        cap.shot(page, "%s-%02d-shortcuts-%s" % (tag, 13 + i, label))
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    say("  Esc -> box=%r listed=%d settings open=%s" % (
        page.evaluate("%s.value" % box), len(json.loads(page.evaluate(names))),
        page.evaluate("!document.getElementById('settings-modal').classList.contains('hidden')"
                      " || document.body.getAttribute('data-sheet') === 'settings'")))
    return first


def memory_moved(page, url, tag, opener):
    say("-- Agent identity: Memory and learning (%s)" % tag)
    opener(page, url, "agent-identity")
    grp = ("(function(){var a=document.querySelectorAll('[data-settings-group=\"memory-learning\"]');"
           "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length) return a[i];} return null;})()")
    page.evaluate("%s.scrollIntoView({block:'start'})" % grp)
    say("  rows there: %s" % page.evaluate("JSON.stringify([].map.call(%s.querySelectorAll('[data-setting-id]'),"
                                           " function(r){return r.getAttribute('data-setting-id');}))" % grp))
    # The Dreams panel lower in this section prints a full home-folder path
    # (not S7's; reported in the handback), so the page-wide guard withholds a
    # full frame. This frame is the group alone, guarded on the group's text.
    name = "%s-18-memory-moved-to-agent-identity" % tag
    text = page.evaluate("%s.innerText.toLowerCase()" % grp)
    if [w for w in PRIVATE if w.lower() in text]:
        cap.withheld.append(name)
        say("WITHHELD %s (private text in the group)" % name)
        return None
    path = os.path.join(OUT, name + ".png")
    page.evaluate_handle(grp).as_element().screenshot(path=path)
    say("frame %s (the Memory and learning group only)" % name)
    return path


# ---------------------------------------------------------------- frames

MOCK_SECTIONS = ("chat-history", "compaction", "speech", "appearance")


def mock_frames(browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(MOCK)
    out = {}
    for sid in MOCK_SECTIONS:
        frames = page.query_selector_all("#%s .frame" % sid)
        for i, kind in enumerate(("d", "p")):
            path = os.path.join(OUT, "_mock-%s-%s.png" % (sid, kind))
            frames[i].scroll_into_view_if_needed()
            frames[i].screenshot(path=path)
            out[(sid, kind)] = path
    page.close()
    return out


def run(browser, url, tag, press, opener, ctx_opts):
    ctx = browser.new_context(**ctx_opts)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    page = ctx.new_page()
    native = []
    page.on("dialog", lambda d: (native.append("%s %s: %s" % (tag, d.type, d.message)), d.dismiss()))
    page.on("pageerror", lambda e: cap.page_errors.append("%s: %s" % (tag, e)))
    got = {}
    if tag == "p":
        say("-- Level A (p): the section list")
        opener(page, url, None)
        say("  sections: %s" % page.evaluate(
            "JSON.stringify([].map.call(document.querySelectorAll('#hr-sheet-body button[data-settings-section]'),"
            " function(b){return b.getAttribute('data-settings-section');}))"))
        cap.shot(page, "p-00-section-list")
    got["chat-history"] = chats_walk(page, url, tag, press, opener)
    got["compaction"] = compaction_walk(page, url, tag, press, opener)
    got["speech"] = speech_walk(page, url, tag, press, opener)
    got["appearance"] = appearance_walk(page, url, tag, press, opener)
    got["sound"] = sound_walk(page, url, tag, press, opener)
    got["shortcuts"] = shortcuts_walk(page, url, tag, press, opener)
    memory_moved(page, url, tag, opener)
    ctx.close()
    return got, native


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
            mocks = mock_frames(browser)
            probe = browser.new_page()
            probe.goto(server.url)
            if PRIVATE:
                probe.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                               "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(probe), "privacy guard did not see planted text"
                say("privacy guard: positive control fired on planted text")
            probe.close()
            say("== computer 1280x800 ==")
            d_got, d_native = run(browser, server.url, "d", click, open_desk,
                                  {"viewport": DESKTOP, "device_scale_factor": 1, "accept_downloads": True})
            say("== phone 390x844 ==")
            p_got, p_native = run(browser, server.url, "p", tap, open_phone_s7,
                                  {"viewport": PHONE, "device_scale_factor": 2, "is_mobile": True,
                                   "has_touch": True, "accept_downloads": True})
            native = d_native + p_native
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    pairs = {"chat-history": "chat-history", "compaction": "compaction", "speech": "speech",
             "appearance": "appearance", "sound": "appearance", "shortcuts": "appearance"}
    for tag, got in (("d", d_got), ("p", p_got)):
        for sid, mock in pairs.items():
            if got.get(sid):
                cap.sheet(got[sid], mocks[(mock, tag)], "%s-%s-beside-mockup" % (tag, sid))
    say("browser dialogs raised: %d %s" % (len(native), json.dumps(native)))
    say("page errors: %d %s" % (len(cap.page_errors), json.dumps(cap.page_errors)))
    say("withheld frames: %d %s" % (len(cap.withheld), json.dumps(cap.withheld)))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S7 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(cap.walk) + "\n")
    return 1 if (cap.page_errors or cap.withheld or native) else 0


if __name__ == "__main__":
    sys.exit(main())
