"""settingslift S3 captures: the one Settings dialog, in the order a beginner meets it.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s3.py
Writes PNGs and walk.txt into docs/superpowers/handbacks/2026-09-24-settingslift-s3-OPUS-1/captures/.

At 1280x800 and 390x844, real clicks / taps on a real server (its own port):
  computer: Reset section asks -> Esc keeps it -> Reset runs; Delete key asks
  (fake key "Work", no real key) -> Keep key sends nothing -> a refused delete
  stays in the dialog with Retry -> Retry deletes once; Memories Add then Esc
  closes Settings; deleting that memory names it; the form dialog.
  phone: Reset section as a bottom sheet, Keep settings; Delete key; a panel
  notice sits below the Settings title.
Each dialog frame is also set beside its mockup-v2 C8 picture.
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
    DESKTOP, PHONE, PRIVATE, REPO, click, harness, leaks, open_desktop, open_phone,
    row, say, sync_playwright, tap, wait_state,
)

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-24-settingslift-s3-OPUS-1", "captures")
cap.OUT = OUT  # shot() and sheet() write here
MOCK = pathlib.Path(REPO, "docs", "superpowers", "audits", "2026-09-22", "settingslift",
                    "mockup-v2.html").as_uri()
TERMINAL = "behaviour.terminal-tool"
DLG = "document.querySelector('#modal-root [data-set-dialog]')"
CONFIRM = "%s.querySelector('[data-dialog-confirm]')" % DLG
CANCEL = "%s.querySelector('[data-dialog-cancel]')" % DLG
MEMORY = "Prefer short answers"

FAKE_KEYS = """(function(){
  if (!window.__capKeysReal) window.__capKeysReal = window.fetch.bind(window);
  window.__capDeletes = []; window.__capFail = false;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var m = String((init && init.method) || 'GET').toUpperCase();
    var reply = function (status, body) { return Promise.resolve(new Response(JSON.stringify(body),
      {status: status, headers: {'Content-Type': 'application/json'}})); };
    if (m === 'GET' && u.indexOf('/api/agents/keys') !== -1) {
      return reply(200, {keys: [{id: 'k-demo', provider: 'anthropic', name: 'Work', key_preview: 'sk-ant-...4f2a',
        agent_ids: ['d-opus', 'd-sonnet'], agent_names: ['Claude Opus', 'Claude Sonnet']}]});
    }
    if (m === 'POST' && u.indexOf('/api/agents/delete-key') !== -1) {
      window.__capDeletes.push(init.body);
      if (window.__capFail) return reply(500, {error: 'The key file is in use. Close other HyperRelay windows and try again.'});
      return reply(200, {ok: true});
    }
    return window.__capKeysReal(input, init);
  };
  return 1;
})()"""


def shot(page, name, element_js=None):
    page.wait_for_function("(function(){var d=%s; return !d || !d.getAnimations ||"
                           " d.getAnimations().every(function(a){return a.playState !== 'running';});})()" % DLG,
                           timeout=5000)
    return cap.shot(page, name, element_js)


def dialog_line(page):
    return page.evaluate("""(function(){var d=%s; if(!d) return 'no dialog';
      var q=function(s){var n=d.querySelector(s); return n && !n.hidden ? n.textContent.trim() : null;};
      var f=document.activeElement;
      return 'theme=' + d.getAttribute('data-set-dialog') + ' eyebrow=' + JSON.stringify(q('.modal-eyebrow'))
        + ' title=' + JSON.stringify(q('.modal-title')) + ' consequence=' + JSON.stringify(q('[data-dialog-consequence]'))
        + ' error=' + JSON.stringify(q('[data-dialog-error]'))
        + ' buttons=' + JSON.stringify([].map.call(d.querySelectorAll('[data-dialog-actions] button'),
            function(b){return b.textContent.trim();}))
        + ' focus=' + JSON.stringify(f && f.textContent ? f.textContent.trim().slice(0, 30) : f && f.tagName);})()""" % DLG)


def wait_dialog(page):
    page.wait_for_function("%s !== null" % DLG, timeout=10000)
    say("  -> dialog: %s" % dialog_line(page))


def wait_closed(page):
    page.wait_for_function("%s === null" % DLG, timeout=10000)


def modified(page, sid):
    return page.evaluate("(function(){var r=%s; return r ? r.getAttribute('data-modified') : null;})()" % row(sid))


def make_changed(page, sid, press):
    if modified(page, sid) == "1":
        return
    press(page, "%s.querySelector('[role=switch]')" % row(sid), "the %s switch (to change it)" % sid)
    wait_state(page, sid, "saved")
    page.wait_for_function("%s.getAttribute('data-modified') === '1'" % row(sid), timeout=10000)


def visible(selector):
    return ("(function(){var a=document.querySelectorAll(%s); for(var i=0;i<a.length;i++)"
            "{if(a[i].getClientRects().length) return a[i];} return null;})()" % json.dumps(selector))


HIT = ("(function(){var n=%s; n.scrollIntoView({block:'center'}); var q=n.getBoundingClientRect();"
       "var h=document.elementFromPoint(q.left+q.width/2, q.top+q.height/2);"
       "return n.contains(h) ? 'the button' : (h ? (h.id || h.className || h.tagName) : 'nothing');})()")


def reset_walk(page, url, tag, press, opener):
    opener(page, url, "behaviour")
    make_changed(page, TERMINAL, press)
    reset = visible('[data-reset-section="behaviour"]')
    hit = page.evaluate(HIT % reset)
    say("  -> what sits on Reset section right after the save: %s" % hit)
    if hit != "the button":
        # the Saved toast lands over it on the phone; a person waits it out
        page.wait_for_function("document.getElementById('settings-undo-toast') === null", timeout=15000)
        say("  -> waited for the Saved toast to leave; now: %s" % page.evaluate(HIT % reset))
    press(page, reset, "Reset section")
    wait_dialog(page)
    first = shot(page, "%s-01-reset-section-asks" % tag)
    page.keyboard.press("Escape")
    wait_closed(page)
    say("  -> key Escape: dialog closed; Settings open=%s; terminal row modified=%s" % (
        page.evaluate("!document.getElementById('settings-modal').classList.contains('hidden') ||"
                      " document.body.getAttribute('data-sheet') === 'settings'"), modified(page, TERMINAL)))
    press(page, reset, "Reset section (again)")
    wait_dialog(page)
    press(page, CONFIRM, "the red Reset section button")
    wait_closed(page)
    page.wait_for_function("%s.getAttribute('data-modified') !== '1'" % row(TERMINAL), timeout=10000)
    toast = page.evaluate("(function(){var t=document.querySelector('#settings-undo-toast .hr-settings-undo-text');"
                          " return t ? t.textContent : null;})()")
    say("  -> reset ran: terminal row modified=%s; toast=%s" % (modified(page, TERMINAL), json.dumps(toast)))
    shot(page, "%s-02-reset-done" % tag)
    return first


def key_walk(page, url, tag, press, opener, full):
    page.goto(url)
    page.evaluate(FAKE_KEYS)
    # open on the same page so the fake key list stays in place
    if opener is open_desktop:
        page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                               timeout=45000)
        page.evaluate(FAKE_KEYS)
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    else:
        page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell')"
                               " === 'phone'", timeout=45000)
        page.evaluate(FAKE_KEYS)
        page.evaluate("document.getElementById('hr-bar-settings').click()")
        page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
        page.evaluate("document.querySelector('#hr-sheet-body button[data-settings-section=\"model-providers\"]')"
                      ".click()")
    delete = visible("[data-key-delete]")
    page.wait_for_function("%s !== null" % delete, timeout=20000)
    press(page, delete, "Delete on the Work key")
    wait_dialog(page)
    first = shot(page, "%s-03-delete-key-asks" % tag)
    press(page, CANCEL, "Keep key")
    wait_closed(page)
    say("  -> Keep key: delete requests sent=%d" % page.evaluate("window.__capDeletes.length"))
    if not full:
        return first
    page.evaluate("window.__capFail = true")
    press(page, delete, "Delete on the Work key (the server will refuse)")
    wait_dialog(page)
    press(page, CONFIRM, "Delete key")
    page.wait_for_function("%s.querySelector('[data-dialog-error]') && !%s.querySelector('[data-dialog-error]')"
                           ".hidden" % (DLG, DLG), timeout=10000)
    say("  -> refused: %s" % dialog_line(page))
    shot(page, "%s-04-delete-refused-retry" % tag)
    page.evaluate("window.__capFail = false")
    press(page, CONFIRM, "Retry")
    wait_closed(page)
    toast = page.evaluate("(function(){var t=document.querySelector('#settings-undo-toast .hr-settings-undo-text');"
                          " return t ? t.textContent : null;})()")
    say("  -> Retry: delete requests sent=%d (1 refused + 1 ok); toast=%s" % (
        page.evaluate("window.__capDeletes.length"), json.dumps(toast)))
    shot(page, "%s-05-key-deleted" % tag)
    return first


def memory_walk(page, url, tag, press):
    open_desktop(page, url, "chat-history")
    field = visible("#p17-new-text")
    page.wait_for_function("%s !== null" % field, timeout=20000)
    press(page, field, "the new-memory box")
    page.keyboard.insert_text(MEMORY)
    press(page, "%s.parentNode.querySelector('button')" % field, "Add memory")
    page.wait_for_function("document.getElementById('p17-memories-list').textContent.indexOf(%s) !== -1"
                           % json.dumps(MEMORY), timeout=15000)
    page.keyboard.press("Escape")
    page.wait_for_function("document.getElementById('settings-modal').classList.contains('hidden')", timeout=5000)
    say("  -> key Escape after Add: Settings closed=%s" % page.evaluate(
        "document.getElementById('settings-modal').classList.contains('hidden')"))
    page.evaluate("window.settingsModal.open({section: 'chat-history'})")
    trash = ("(function(){var l=document.getElementById('p17-memories-list'); if(!l) return null;"
             "var b=l.querySelectorAll('button'); for(var i=0;i<b.length;i++){"
             "if((b[i].getAttribute('onclick')||'').indexOf('p17DeleteMemoryItem')!==-1) return b[i];} return null;})()")
    page.wait_for_function("%s !== null" % trash, timeout=15000)
    press(page, trash, "the memory's Delete button")
    wait_dialog(page)
    shot(page, "%s-06-delete-memory-names-it" % tag)
    press(page, CONFIRM, "Delete memory")
    wait_closed(page)
    page.wait_for_function("document.getElementById('p17-memories-list').textContent.indexOf(%s) === -1"
                           % json.dumps(MEMORY), timeout=15000)
    say("  -> deleted: memory still listed=%s" % page.evaluate(
        "document.getElementById('p17-memories-list').textContent.indexOf(%s) !== -1" % json.dumps(MEMORY)))


def form_walk(page, url, tag, press):
    open_desktop(page, url, "model-providers")
    page.evaluate("""(function(){ window.__capForm = 'pending';
      window.SettingsDialog.form({title: 'Name this key', message: 'A name helps when you have more than one key.',
        fields: [{name: 'name', label: 'Name', required: true, hint: 'For example Work or Personal.'}],
        confirmLabel: 'Save name'}).then(function(v){ window.__capForm = v; });
      return 1; })()""")
    wait_dialog(page)
    press(page, CONFIRM, "Save name (with the box empty)")
    page.wait_for_function("%s.querySelector('[aria-invalid=true]') !== null" % DLG, timeout=5000)
    say("  -> empty: %s" % page.evaluate("%s.querySelector('.hr-set-dialog-field-error').textContent" % DLG))
    first = shot(page, "%s-07-form-says-what-is-missing" % tag)
    page.keyboard.insert_text("Work")
    page.keyboard.press("Enter")
    wait_closed(page)
    say("  -> key Enter: form returned %s" % json.dumps(page.evaluate("window.__capForm")))
    return first


def notice_walk(page, url, tag, press):
    open_phone(page, url, "behaviour")
    card = "document.querySelector('[data-surface-card=\"behaviour.rules\"]')"
    page.wait_for_function("%s !== null && %s.querySelector('#cust-rules-text') !== null" % (card, card),
                           timeout=15000)
    press(page, "%s.querySelector('[data-surface-save]')" % card, "Save on the Rules card")
    page.wait_for_function("document.getElementById('settings-undo-toast') !== null", timeout=15000)
    say("  -> notice: %s; old corner toast present=%s; title top..bottom=%s" % (
        json.dumps(page.evaluate("document.getElementById('settings-undo-toast').textContent")),
        page.evaluate("document.getElementById('p16-toast') !== null"),
        page.evaluate("(function(){var r=document.getElementById('hr-sheet-title').getBoundingClientRect();"
                      " return Math.round(r.top) + '..' + Math.round(r.bottom);})()")))
    shot(page, "%s-05-panel-notice-below-title" % tag)


def mock_frames(browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(MOCK)
    figs = page.evaluate_handle("[].map.call(document.querySelectorAll('.dlg'), function(d){"
                                "return d.closest('figure') || d.parentNode;})")
    out = {}
    for i, name in enumerate(("add-key-form", "remove-key-danger")):
        el = figs.get_property(str(i)).as_element()
        el.scroll_into_view_if_needed()
        path = os.path.join(OUT, "_mock-c8-%s.png" % name)
        el.screenshot(path=path)
        out[name] = path
    page.close()
    return out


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
            native = []
            page.on("dialog", lambda d: (native.append("desktop %s: %s" % (d.type, d.message)), d.dismiss()))
            page.on("pageerror", lambda e: cap.page_errors.append("desktop: %s" % e))
            page.goto(server.url)
            if PRIVATE:
                page.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                              "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(page), "privacy guard did not see planted text"
                page.evaluate("document.getElementById('cap-plant').remove()")
                say("privacy guard: positive control fired on planted text")
            say("== computer 1280x800 ==")
            reset_walk(page, server.url, "d", click, open_desktop)
            d_key = key_walk(page, server.url, "d", click, open_desktop, full=True)
            memory_walk(page, server.url, "d", click)
            d_form = form_walk(page, server.url, "d", click)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("dialog", lambda d: (native.append("phone %s: %s" % (d.type, d.message)), d.dismiss()))
            page.on("pageerror", lambda e: cap.page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            p_reset = reset_walk(page, server.url, "p", tap, open_phone)
            p_key = key_walk(page, server.url, "p", tap, open_phone, full=False)
            notice_walk(page, server.url, "p", tap)
            pctx.close()
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    for ours, mock, name in ((d_key, "remove-key-danger", "d-03-delete-key-beside-mockup"),
                             (d_form, "add-key-form", "d-07-form-beside-mockup"),
                             (p_key, "remove-key-danger", "p-03-delete-key-beside-mockup"),
                             (p_reset, "remove-key-danger", "p-01-reset-beside-mockup")):
        if ours:
            cap.sheet(ours, mocks[mock], name)
    say("browser dialogs raised: %d %s" % (len(native), json.dumps(native)))
    say("page errors: %d %s" % (len(cap.page_errors), json.dumps(cap.page_errors)))
    say("withheld frames: %d %s" % (len(cap.withheld), json.dumps(cap.withheld)))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S3 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(cap.walk) + "\n")
    return 1 if (cap.page_errors or cap.withheld or native) else 0


if __name__ == "__main__":
    sys.exit(main())
