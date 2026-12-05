"""settingslift S2 -- the Settings row in a real browser against the real server.

Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md C3, C4, C5, C9,
C11, C13, C15 and "## Revision 2". Plan:
docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md (S2).

Every state a row can be in is checked twice: what a sighted person sees (the
row's state attribute and the words in its status pill) and what a screen
reader is given (the text of the shared live region, or the control's
accessible description read from Chrome's own accessibility tree).

The network is held or refused only for the saving and error states, and
only for the one request under test; every other save in this file goes
through the production writer and is read back from the server.
"""
import glob
import json
import os
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)
# The sample live config switch these checks press (the terminal switch is
# parked since settingslift S6 review B2; the name TERMINAL is kept for importers).
TERMINAL = "behaviour.tool-ceiling-enabled"
REFUSAL = "The test refused this change."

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


# ------------------------------------------------------------------ helpers

NET = """(function(url, mode){
  if (!window.__rsReal) window.__rsReal = window.fetch.bind(window);
  window.__rsMode = mode ? {url: url, mode: mode} : null;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var m = window.__rsMode;
    var post = init && String(init.method || 'GET').toUpperCase() === 'POST';
    if (m && post && u.indexOf(m.url) !== -1) {
      if (m.mode === 'fail') {
        return Promise.resolve(new Response(JSON.stringify({message: %s}),
          {status: 400, headers: {'Content-Type': 'application/json'}}));
      }
      if (m.mode === 'hold') {
        return new Promise(function (res, rej) {
          window.__rsRelease = function () { window.__rsReal(input, init).then(res, rej); };
        });
      }
    }
    return window.__rsReal(input, init);
  };
  return true;
})""" % json.dumps(REFUSAL)


def net(browser, url=None, mode=None):
    browser.eval("%s(%s, %s)" % (NET, json.dumps(url), json.dumps(mode)))


def open_desktop(browser, server, section):
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    # set_viewport(mobile=True) leaves mouse-to-touch on; a desktop click then hangs
    browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                     timeout=45)
    browser.eval("window.settingsModal.open({section: %s})" % json.dumps(section))
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=%s][aria-selected=\"true\"]') !== null"
        % json.dumps(section), timeout=20)
    # the stores are primed on open; a row repaints once they arrive
    browser.wait_for("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20)


def open_phone(browser, server, section):
    harness.load_at(browser, server.url, PHONE, mobile=True)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45)
    browser.eval("document.getElementById('hr-bar-settings').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=10)
    browser.eval("document.querySelector('#hr-sheet-body button[data-settings-section=%s]').click()"
                 % json.dumps(section))
    browser.wait_for("document.querySelector('[data-phone-level=\"b\"]') !== null",
                     timeout=10)
    browser.wait_for("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20)


def row_js(setting_id):
    return ("(function(){var all=document.querySelectorAll('[data-setting-id=%s]');"
            "for(var i=0;i<all.length;i++){if(all[i].getClientRects().length)return all[i];}"
            "return all[0]||null;})()" % json.dumps(setting_id))


def state(browser, setting_id):
    return browser.eval(
        """(function(){var r=%s; if(!r) return null;
          var pill=r.querySelector('[data-setting-status] .hr-set-pill[data-tone]:not([data-tone="tag"])');
          var live=r.closest('.hr-settings-phone') ? r.closest('.hr-settings-phone').querySelector('[data-set-live]')
                   : document.getElementById('set-live');
          var err=r.querySelector('.hr-setting-error');
          return JSON.stringify({
            save: r.getAttribute('data-save-state'),
            rowState: r.getAttribute('data-row-state'),
            modified: r.getAttribute('data-modified'),
            pill: pill ? pill.textContent.trim() : null,
            tone: pill ? pill.getAttribute('data-tone') : null,
            glyph: pill ? !!pill.querySelector('i[aria-hidden="true"]') : false,
            changed: !!r.querySelector('[data-setting-changed]'),
            reset: !!r.querySelector('[data-row-reset]'),
            live: live ? live.textContent : null,
            liveMode: live ? live.getAttribute('aria-live') : null,
            error: err && !err.hidden ? err.textContent : null,
            retry: !!(err && !err.hidden && err.querySelector('button[data-setting-retry]'))
          });})()""" % row_js(setting_id))


def st(browser, setting_id):
    raw = state(browser, setting_id)
    return json.loads(raw) if raw else None


AIM = """(function(){var n=%s; var r=n.getBoundingClientRect();
  var x=r.left+r.width/2, y=r.top+r.height/2, hit=document.elementFromPoint(x,y);
  var d=function(e){return e?(e.tagName.toLowerCase()+(e.id?'#'+e.id:'')
    +(e.className&&typeof e.className==='string'?'.'+e.className.trim().split(/\\s+/).join('.'):'')):null;};
  return JSON.stringify({x:x, y:y, on: !!hit && (hit===n || n.contains(hit)), hit: d(hit),
    top: r.top, bottom: r.bottom, h: innerHeight});})()"""

SCROLL_IF_OFF = ("(function(){var n=%s; var r=n.getBoundingClientRect();"
                 "if(r.top<0||r.bottom>innerHeight)n.scrollIntoView({block:'center'}); return 1;})()")


def aim(browser, selector_js, pointer=None):
    """Scroll the target into view and wait until two readings of its centre
    agree and that point hits it (a scroll or layout still settling cannot
    send the input to a neighbour).

    When the point is on screen but something else is on top of it, a person
    moves the mouse off and scrolls the thing clear, and so does this. The
    case it exists for is the "Saved" toast (settings-undo.js showToast()):
    it sits at the bottom of the window, over the lowest rows, and it HOLDS
    ITSELF OPEN while the pointer is over it (its mouseenter/mouseleave
    hold()/release()). The previous click leaves the pointer parked on the
    switch it pressed; the toast then appears under that parked pointer, so
    without a move it never times out and the switch under it can never be
    clicked again (rowflake attempt 3, reproduced under load: "the input
    point is not over its target" at y=762 of an 800 px window for the whole
    25 s budget). `pointer` is the (x, y) to move the mouse to; None on the
    phone, where there is no pointer to park.
    """
    box, last, cleared = None, None, False
    deadline = time.time() + 5.0
    while time.time() < deadline:
        browser.eval(SCROLL_IF_OFF % selector_js)
        box = json.loads(browser.eval(AIM % selector_js))
        if box["on"] and last and abs(box["x"] - last["x"]) < 0.5 and abs(box["y"] - last["y"]) < 0.5:
            return box
        if not box["on"] and not cleared and 0 <= box["top"] and box["bottom"] <= box["h"]:
            if pointer is not None:
                browser.send("Input.dispatchMouseEvent",
                             {"type": "mouseMoved", "x": pointer[0], "y": pointer[1]})
            browser.eval("(function(){%s.scrollIntoView({block:'center'}); return 1;})()" % selector_js)
            cleared = True
        last = box
        time.sleep(0.08)
    raise AssertionError("the input point is not over its target: %s" % box)


# Where a desktop pointer is parked when something covers its target: the
# window's top-left corner, the app's title bar, which nothing in these tests
# aims at and which no toast or dialog is drawn over.
PARK = (2, 2)

# The page-side half of the one-click rule; see `_dispatch_once`.
FIRE_ARM = """(function(){
  var n = %s, x = %s, y = %s;
  var hit = document.elementFromPoint(x, y);
  if (!(hit && (hit === n || n.contains(hit)))) return JSON.stringify({armed: false});
  var s = window.__rsFire;
  if (!s) {
    s = window.__rsFire = {node: n, clicks: 0, log: [], kinds:
      ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'touchstart', 'touchend', 'click']};
    s.guard = function (e) {
      // the page's own el.click() (a panel Save pressing its inner Save) is not input
      if (!e.isTrusted) { s.log.push(e.type + ':by-page'); return; }
      var on = !!e.target && e.target.nodeType === 1 && (e.target === s.node || s.node.contains(e.target));
      if (e.type === 'click' && on && s.clicks === 0) { s.clicks = 1; s.log.push('click:target'); return; }
      if (e.type !== 'click' && on) { s.log.push(e.type + ':target'); return; }
      s.log.push(e.type + (on ? ':second-click-dropped' : ':missed:' + (e.target && e.target.tagName)));
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    s.kinds.forEach(function (k) {
      window.addEventListener(k, s.guard, {capture: true, passive: false});
    });
    s.off = function () {
      s.kinds.forEach(function (k) { window.removeEventListener(k, s.guard, {capture: true}); });
      if (window.__rsFire === s) window.__rsFire = null;
    };
  }
  s.node = n;
  s.log.push('fire');
  return JSON.stringify({armed: true});
})()"""

FIRE_READ = "(function(){var s=window.__rsFire; return s ? JSON.stringify({clicks: s.clicks, log: s.log}) : null;})()"
FIRE_OFF = "(function(){if (window.__rsFire) window.__rsFire.off(); return 1;})()"


def _fire_log(record):
    """Append one dispatch's record to $ROWFLAKE_FIRE_LOG, if set -- the
    per-dispatch fire count the rowflake proof reads; off by default."""
    path = os.environ.get("ROWFLAKE_FIRE_LOG")
    if path:
        record["test"] = os.environ.get("PYTEST_CURRENT_TEST", "?")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")


def _dispatch_once(browser, selector_js, fire, pointer=None, settle=2.0):
    """Send ONE real input to the target, and let exactly one click reach it.

    A click is not idempotent -- a switch that saved flips back on a second
    one -- so a dispatch that reached its target is never sent again. What
    decides "reached" is Chrome's own hit test at the moment the event was
    delivered, read from the event itself, never a guess from timing:
    `FIRE_ARM` puts a capture listener on the window for the press, release
    and click events, and

    - the FIRST click whose target is the aimed element (or inside it) goes
      through untouched and is counted;
    - any press, release or click that landed on something else -- a
      neighbour the layout slid under the point between aim() and the
      event -- is stopped before the page sees it (preventDefault +
      stopImmediatePropagation), so a miss changes nothing;
    - a second click on the target in the same dispatch is stopped too;
    - events the page makes itself (isTrusted false -- the panel card's
      Save calls el.click() on the panel's inner Save,
      js/components/settings/settings-shelf.js clickMatching()) are the
      page's own behaviour, not the test's input, and always pass.

    So a re-fire happens only when no click reached the target, and it is
    safe then because the page has seen nothing but the aimed element's own
    press or release (no settings code listens to those; checked with grep
    of js/components/settings for mousedown/pointerdown/touchstart). Even a
    click from an earlier tap arriving late, after a re-fire, cannot double:
    the listener lets one click through per dispatch, whichever comes first.

    The listener is armed in the same JS turn as a last elementFromPoint of
    the aimed point; if that point is not on the target, nothing is sent
    and the attempt starts over from aim().

    A mouse press/release is acknowledged by Chrome only once the page has
    dispatched it, click included, so its outcome is readable at once; a
    touch tap's click comes from Chrome's gesture recogniser after the
    touchend, so the read waits `settle` seconds for it. No longer sleep is
    the cure for anything here: after the click is through, the caller waits
    for the page's own effect (wait_save, the fold's aria-expanded) with its
    own deadline and fails with what the row shows.

    rowflake D1 (2026-09-23), the record this replaces. Attempt 1 re-read the
    point AFTER firing and fired again if it had moved -- but the save moves
    the row itself, so it fired a second time on its own effect (2-4 fires a
    dispatch, measured). Attempt 2 fired again when no DOM mutation or focus
    change was seen within 1.5 s; under load (three copies of this file plus
    CPU burners) that re-fired a switch whose first click was merely slow
    (fires at 0.52 s and 2.68 s in one dispatch), and it also passed clicks
    that never reached the target, because a press alone focuses the switch
    and a repaint mutates the row -- "the fold never opened" and "the row
    never reached saved" with the guard reporting success. Both come from
    inferring the outcome; this reads it.
    """
    deadline = time.time() + 25.0
    record = {"sel": selector_js[-60:], "fires": 0}
    last = None
    try:
        while time.time() < deadline:
            try:
                box = aim(browser, selector_js, pointer)
            except AssertionError as err:
                last = str(err)
                continue
            armed = json.loads(browser.eval(FIRE_ARM % (selector_js, box["x"], box["y"])))
            if not armed["armed"]:
                last = "the point moved off the target just before the input was sent"
                continue
            fire(box)
            record["fires"] += 1
            wait_until = time.time() + settle
            record["reads"] = 0
            while True:
                seen = json.loads(browser.eval(FIRE_READ) or "null")
                record["reads"] += 1
                if seen and seen["clicks"]:
                    # after a re-fire, hold the guard until every tap sent has
                    # produced its click (or `settle` passes), so a late one is
                    # still stopped rather than let through once it is off
                    while (record["fires"] > 1 and time.time() < wait_until
                           and sum(1 for e in seen["log"] if e.startswith("click:")) < record["fires"]):
                        time.sleep(0.05)
                        seen = json.loads(browser.eval(FIRE_READ))
                    record["log"] = seen["log"]
                    return
                if time.time() > wait_until:
                    break
                time.sleep(0.05)
            last = "no click reached the target; the page saw only %s" % (seen and seen["log"])
        raise AssertionError("the input never reached its target in 25s: %s" % last)
    finally:
        record.setdefault("log", None)
        record["last"] = last
        browser.eval(FIRE_OFF)
        _fire_log(record)


def click(browser, selector_js):
    """A real mouse click at the element's centre (CDP Input), not el.click().

    The point is re-measured until two readings agree and the element is what
    that point hits, and the click is let through to that element once and
    only once; see `_dispatch_once`.
    """
    def fire(box):
        for kind in ("mousePressed", "mouseReleased"):
            browser.send("Input.dispatchMouseEvent",
                         {"type": kind, "x": box["x"], "y": box["y"], "button": "left", "clickCount": 1})
    _dispatch_once(browser, selector_js, fire, pointer=PARK)


def tap(browser, selector_js):
    """A real touch tap (CDP Input touch events) -- the phone page's own
    input, let through to its target once; see `_dispatch_once`.
    """
    def fire(box):
        point = [{"x": box["x"], "y": box["y"]}]
        browser.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point})
        browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    _dispatch_once(browser, selector_js, fire, settle=8.0)


def key(browser, name, code, vk, text=None):
    down = {"type": "keyDown", "key": name, "code": code, "windowsVirtualKeyCode": vk}
    if text:
        down["text"] = text
    browser.send("Input.dispatchKeyEvent", down)
    browser.send("Input.dispatchKeyEvent",
                 {"type": "keyUp", "key": name, "code": code, "windowsVirtualKeyCode": vk})


def ax_description(browser, selector_js):
    """The description Chrome hands a screen reader for this node."""
    browser.eval("(function(){var n=%s; n.setAttribute('data-ax-probe','1'); return 1;})()" % selector_js)
    doc = browser.send("DOM.getDocument", {"depth": 0})
    found = browser.send("DOM.querySelector",
                         {"nodeId": doc["root"]["nodeId"], "selector": "[data-ax-probe='1']"})
    tree = browser.send("Accessibility.getPartialAXTree",
                        {"nodeId": found["nodeId"], "fetchRelatives": False})
    browser.eval("document.querySelector('[data-ax-probe]').removeAttribute('data-ax-probe')")
    node = tree["nodes"][0]
    name = (node.get("name") or {}).get("value", "")
    desc = (node.get("description") or {}).get("value", "")
    return name, desc


def server_get(browser, url):
    return json.loads(browser.eval(
        "window.__rsReal ? window.__rsReal(%s).then(function(r){return r.text();})"
        " : fetch(%s).then(function(r){return r.text();})" % (json.dumps(url), json.dumps(url))))


def dig(blob, dotted):
    for part in dotted.split("."):
        if not isinstance(blob, dict):
            return None
        blob = blob.get(part)
    return blob


def wait_save(browser, sid, want, timeout=15):
    """Wait for a save outcome; on a timeout say what the row actually shows."""
    try:
        browser.wait_for("%s.getAttribute('data-save-state') === %s" % (row_js(sid), json.dumps(want)),
                         timeout=timeout)
    except Exception:
        raise AssertionError("%s never reached %r; the row shows %s" % (sid, want, st(browser, sid)))


SWITCH = lambda sid: "%s.querySelector('[role=switch]')" % row_js(sid)  # noqa: E731


TOAST_WATCH_ARM = """(function(hold){
  window.__rsToastLog = [];
  if (window.__rsToastMountObs) window.__rsToastMountObs.disconnect();
  window.__rsToastMountObs = new MutationObserver(function(){
    var bar = document.getElementById('settings-undo-toast');
    if (!bar) return;
    if (hold && !bar.__rsHeld) {
      // the toast's own hold (settings-undo.js showToast(): focusin -> hold());
      // this callback runs as a microtask after the mount, before its timer
      bar.__rsHeld = true;
      bar.dispatchEvent(new FocusEvent('focusin'));
    }
    var t = bar.querySelector('.hr-settings-undo-text');
    if (!t) return;
    var text = t.textContent;
    var last = window.__rsToastLog[window.__rsToastLog.length - 1];
    if (last && last.text === text) return;  // a later mutation of the same toast
    var b = bar.querySelector('.hr-settings-undo-btn');
    var entry = {text: text};
    if (b) {
      var tr = t.getBoundingClientRect(), br = b.getBoundingClientRect(), c = getComputedStyle(b);
      entry.geo = {gap: br.left - tr.right, tag: b.tagName, h: br.height,
        cursor: c.cursor, pad: parseFloat(c.paddingLeft), label: b.getAttribute('aria-label')};
    }
    window.__rsToastLog.push(entry);
  });
  window.__rsToastMountObs.observe(document.body, {childList: true, subtree: true});
  return true;
})(%s)"""


def arm_toast_watch(browser, hold=False):
    """Arm BEFORE the action that triggers a toast (`#settings-undo-toast`
    auto-dismisses on its own fixed timer -- TOAST_MS/UNDONE_MS in
    settings-undo.js), so a later check cannot find it already gone even
    though it genuinely showed (universal-browser-driving-craft sec 5, the
    toast problem -- observer-first, read the transient's content at mount).
    ``window.__rsToastLog`` latches every distinct toast text, with its
    geometry read from the live DOM at the instant of mount (before anything
    can remove it), so a slow poll still learns the truth.

    `hold=True` is for a test that must ACT on the toast, or read it live,
    after it showed -- press its Undo, measure it on screen, or fail a save
    while it is up. The toast removes itself TOAST_MS (5 s) after it mounts,
    and under load the host's own reads can take longer than that (rowflake
    attempt 4: "Cannot read properties of null (reading
    'getBoundingClientRect')" 0.4 s after toast_seen, one run in 52 under
    three concurrent copies of this file). A person keeps it up by resting
    the pointer or focus on it; hold does the same through the toast's own
    focusin -> hold() the moment it mounts, so its timer never starts
    counting. Nothing else about the toast changes: a newer toast or a
    failed save (dismissToast) still removes it, and the next page load
    drops it."""
    browser.eval(TOAST_WATCH_ARM % ("true" if hold else "false"))


def toast_seen(browser, text=None, timeout=10):
    """Wait for a toast whose text is `text` (or any toast, if None) to have
    been logged by `arm_toast_watch`, and return its captured entry (with
    `geo` when the toast carried an Undo button)."""
    if text is None:
        browser.wait_for("window.__rsToastLog && window.__rsToastLog.length > 0", timeout=timeout)
    else:
        browser.wait_for(
            "window.__rsToastLog && window.__rsToastLog.some(function(e){return e.text === %s;})"
            % json.dumps(text), timeout=timeout)
    log = json.loads(browser.eval("JSON.stringify(window.__rsToastLog||[])"))
    if text is None:
        return log[-1] if log else None
    for entry in log:
        if entry["text"] == text:
            return entry
    return None


# ------------------------------------------------ C4/C5: the save states

def test_saving_then_saved_is_shown_and_announced(browser, server):
    open_desktop(browser, server, "behaviour")
    before = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL))
    net(browser, "/api/config/key", "hold")
    click(browser, SWITCH(TERMINAL))
    wait_save(browser, TERMINAL, "saving", timeout=5)
    s = st(browser, TERMINAL)
    assert s["pill"] == "Saving", s
    assert s["tone"] == "busy", s
    assert s["liveMode"] == "polite", s
    assert "Saving Limit tool use per turn" in s["live"], s
    browser.eval("window.__rsRelease()")
    wait_save(browser, TERMINAL, "saved", timeout=10)
    s = st(browser, TERMINAL)
    assert s["pill"] == "Saved" and s["tone"] == "ok" and s["glyph"], s
    assert s["live"] == "Saved: Limit tool use per turn.", s
    net(browser)
    cfg = server_get(browser, "/api/config")
    assert dig(cfg, "feature_flags.agentic_max_ticks_enabled") is (before != "true"), cfg.get("feature_flags")


def test_error_is_shown_in_words_announced_and_retryable(browser, server):
    open_desktop(browser, server, "behaviour")
    # a real save first, so a "saved" toast is on screen when the next one fails
    arm_toast_watch(browser, hold=True)
    click(browser, SWITCH(TERMINAL))
    wait_save(browser, TERMINAL, "saved", timeout=10)
    toast_seen(browser)
    before = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL))
    net(browser, "/api/config/key", "fail")
    click(browser, SWITCH(TERMINAL))
    wait_save(browser, TERMINAL, "error", timeout=10)
    assert browser.eval("document.getElementById('settings-undo-toast')") is None, \
        "a 'saved' toast still shows beside a failed save"
    s = st(browser, TERMINAL)
    assert s["pill"] == "Not saved" and s["tone"] == "err" and s["glyph"], s
    assert s["error"] and "Not saved: " + REFUSAL in s["error"], s
    assert s["retry"], "no Retry button on the error line: %s" % s
    assert s["live"] == "Not saved: Limit tool use per turn. " + REFUSAL, s
    assert browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL)) == before
    _, desc = ax_description(browser, SWITCH(TERMINAL))
    assert REFUSAL in desc, "the switch does not carry the reason: %r" % desc
    assert "Retry" not in desc, "the Retry button's name is read as part of the reason: %r" % desc
    net(browser)
    click(browser, "%s.querySelector('button[data-setting-retry]')" % row_js(TERMINAL))
    wait_save(browser, TERMINAL, "saved", timeout=10)
    assert browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL)) != before
    assert st(browser, TERMINAL)["error"] is None


def test_disabled_row_says_why_on_screen_and_to_a_screen_reader(browser, server):
    # settingslift S6 (ruling 7) gave every shipped dropdown a list, so no row
    # on this server is "Not available" any more. A dropdown with nothing to
    # list is drawn here by the page's own row module, inside the open panel,
    # so the look and the screen-reader text are still the real ones.
    open_desktop(browser, server, "model-providers")
    sid = "test.listless"
    browser.eval(
        "(async function(){var m=await import('/js/components/settings/settings-row.js');"
        "var g=document.querySelector('#settings-modal:not(.hidden) [data-settings-group]');"
        "var h=document.createElement('div'); g.appendChild(h);"
        "m.renderRow(h,{id:'%s',kind:'row',section:'model-providers',label:'Listless',"
        "description:'A dropdown with no list.',control:{type:'select',options:null},"
        "save:{store:'config',path:'test.no_list',debounceMs:0}},{}); return true;})()" % sid)
    browser.wait_for("%s !== null" % row_js(sid), timeout=10)
    s = st(browser, sid)
    assert s["rowState"] == "disabled", s
    assert s["pill"] == "Not available" and s["tone"] == "off", s
    ctl = "%s.querySelector('select')" % row_js(sid)
    assert browser.eval("%s.disabled" % ctl) is True
    _, desc = ax_description(browser, ctl)
    assert "Not available" in desc, desc


def test_coming_soon_row_looks_and_is_disabled(browser, server):
    open_desktop(browser, server, "loop")
    sid = "loop.planner-weekdays"
    browser.wait_for("%s !== null" % row_js(sid), timeout=10)
    s = st(browser, sid)
    assert s["rowState"] == "later", s
    assert s["pill"] == "Coming soon" and s["tone"] == "later" and s["glyph"], s
    btn = "%s.querySelector('.hr-setting-control button')" % row_js(sid)
    look = json.loads(browser.eval(
        "(function(){var b=%s; var c=getComputedStyle(b);"
        "return JSON.stringify({disabled:b.disabled, opacity:Number(c.opacity), cursor:c.cursor});})()" % btn))
    assert look["disabled"] is True, look
    assert look["opacity"] <= 0.6 and look["cursor"] == "not-allowed", look
    _, desc = ax_description(browser, btn)
    assert "Coming soon" in desc, desc
    # a live action button in another section keeps full strength (the control)
    browser.eval("window.settingsModal.open({section: 'speech'})")
    live_btn = "%s.querySelector('.hr-setting-control button')" % row_js("speech.preview")
    browser.wait_for("%s !== null" % live_btn, timeout=10)
    live = json.loads(browser.eval(
        "(function(){var c=getComputedStyle(%s); return JSON.stringify({o:Number(c.opacity),cur:c.cursor});})()"
        % live_btn))
    assert live["o"] == 1 and live["cur"] == "pointer", live


# --------------------------------------------------- C15 More options

FOLD = ("document.querySelector('#settings-modal:not(.hidden) "
        "[data-settings-group=\"overseer\"] [data-more-toggle]')")
FOLD_ROW = row_js("behaviour.overseer-fallback")


def _fold(browser):
    return json.loads(browser.eval(
        "(function(){var t=%s, r=%s; return JSON.stringify({exp:t.getAttribute('aria-expanded'),"
        "text:t.textContent, rowShown: r.getClientRects().length > 0});})()" % (FOLD, FOLD_ROW)))


def test_more_options_folds_by_mouse_and_keyboard(browser, server):
    open_desktop(browser, server, "behaviour")
    f = _fold(browser)
    assert f["exp"] == "false" and "More options" in f["text"] and not f["rowShown"], f
    # The count is the rows in the fold; S6 made the review reasons and the
    # always-on protections rows there, so the number comes from the server.
    inside = browser.eval("%s.closest('[data-settings-group]').querySelectorAll("
                          "'[data-more-body] [data-setting-id]').length" % FOLD)
    assert inside >= 8 and ("%d more settings" % inside) in f["text"], (inside, f)
    assert browser.eval("%s.tagName" % FOLD) == "BUTTON"
    click(browser, FOLD)
    f = _fold(browser)
    assert f["exp"] == "true" and "Fewer options" in f["text"] and f["rowShown"], f
    browser.eval("%s.focus()" % FOLD)
    key(browser, "Enter", "Enter", 13, "\r")
    f = _fold(browser)
    assert f["exp"] == "false" and not f["rowShown"], f
    key(browser, " ", "Space", 32, " ")
    f = _fold(browser)
    assert f["exp"] == "true" and f["rowShown"], f


def test_search_reaches_a_setting_inside_the_fold(browser, server):
    open_desktop(browser, server, "behaviour")
    assert not _fold(browser)["rowShown"]
    browser.eval("(function(){var i=document.querySelector('#settings-modal .hr-settings-search');"
                 "i.value='fallback reviewer'; i.dispatchEvent(new Event('input',{bubbles:true}));})()")
    browser.wait_for("%s.getClientRects().length > 0" % FOLD_ROW, timeout=5)


# ------------------------------------------------ C4 per-row Reset

def test_row_reset_restores_the_default_and_says_so(browser, server):
    open_desktop(browser, server, "behaviour")
    if browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL)) != "true":
        click(browser, SWITCH(TERMINAL))
        wait_save(browser, TERMINAL, "saved", timeout=10)
    s = st(browser, TERMINAL)
    assert s["modified"] == "1" and s["changed"] and s["reset"], s
    name, _ = ax_description(browser, "%s.querySelector('[data-row-reset]')" % row_js(TERMINAL))
    assert name == "Reset Limit tool use per turn to its default", name
    arm_toast_watch(browser)
    click(browser, "%s.querySelector('[data-row-reset]')" % row_js(TERMINAL))
    browser.wait_for("%s.getAttribute('aria-checked') === 'false'" % SWITCH(TERMINAL), timeout=10)
    wait_save(browser, TERMINAL, "saved", timeout=10)
    s = st(browser, TERMINAL)
    assert s["modified"] is None and not s["changed"] and not s["reset"], s
    assert s["live"] == "Reset to default: Limit tool use per turn.", s
    toast_seen(browser, text="Limit tool use per turn reset to default.")
    assert dig(server_get(browser, "/api/config"), "feature_flags.agentic_max_ticks_enabled") is False


# ------------------------------------------- addendum 1 (a)-(d): the four fixes

def test_a_toast_text_and_undo_are_apart_and_undo_is_a_button(browser, server):
    open_desktop(browser, server, "behaviour")
    before = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL))
    arm_toast_watch(browser, hold=True)  # its Undo is pressed below
    click(browser, SWITCH(TERMINAL))
    wait_save(browser, TERMINAL, "saved")
    assert dig(server_get(browser, "/api/config"), "feature_flags.agentic_max_ticks_enabled") is (before != "true")
    geo = toast_seen(browser)["geo"]
    assert geo["gap"] >= 8, "text and Undo touch: %s" % geo
    assert geo["tag"] == "BUTTON" and geo["cursor"] == "pointer" and geo["h"] >= 28 and geo["pad"] >= 8, geo
    assert geo["label"] and geo["label"].startswith("Undo"), geo
    click(browser, "document.querySelector('#settings-undo-toast .hr-settings-undo-btn')")
    toast_seen(browser, text="Undone.")
    # Undo put the value back: on the switch and on the server
    browser.wait_for("%s.getAttribute('aria-checked') === %s" % (SWITCH(TERMINAL), json.dumps(before)),
                     timeout=10)
    assert dig(server_get(browser, "/api/config"), "feature_flags.agentic_max_ticks_enabled") is (before == "true")


def test_b_phone_toggle_sits_beside_its_label(browser, server):
    open_phone(browser, server, "behaviour")
    geo = json.loads(browser.eval(
        """(function(){var r=%s; var l=r.querySelector('.hr-setting-label').getBoundingClientRect();
          var s=r.querySelector('[role=switch]').getBoundingClientRect();
          var row=r.getBoundingClientRect();
          return JSON.stringify({labelTop:l.top, labelBottom:l.bottom, labelRight:l.right,
            swTop:s.top, swLeft:s.left, swRight:s.right, rowRight:row.right, swH:s.height});})()""" % row_js(TERMINAL)))
    assert geo["swTop"] < geo["labelBottom"], "the switch dropped under the label: %s" % geo
    assert geo["swLeft"] > geo["labelRight"], geo
    assert geo["rowRight"] - geo["swRight"] < 40, geo


def test_b_phone_section_tiles_stay_small(browser, server):
    open_phone(browser, server, "behaviour")
    browser.eval("document.querySelector('#hr-sheet-body .hr-settings-phone-back').click()")
    browser.wait_for("document.querySelectorAll('#hr-sheet-body .hr-settings-phone-cell').length > 0", timeout=10)
    hs = json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call(document.querySelectorAll('#hr-sheet-body .hr-settings-phone-cell'),"
        "function(n){return n.getBoundingClientRect().height;}))"))
    assert hs and all(44 <= h <= 60 for h in hs), hs


def test_d_no_browser_helper_sits_in_the_test_glob():
    """`node --test tests/settings_redesign/*.js` runs every file; a helper that
    only works inside a page must not be one of them."""
    offenders = []
    for path in sorted(glob.glob(os.path.join(HERE, "*.js"))):
        done = subprocess.run(["node", path], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)
        if done.returncode != 0 and not os.path.basename(path).startswith("test_"):
            offenders.append("%s exit %d" % (os.path.basename(path), done.returncode))
    assert offenders == [], offenders
    assert os.path.isfile(os.path.join(HERE, "browser-helpers", "sf1c-fake-roster.js"))


# ----------------------------- addendum 2 (1): Saved proved on the real writers

def _toggle_and_read_back(browser, server, section, sid, url, path):
    open_desktop(browser, server, section)
    browser.wait_for("%s !== null" % SWITCH(sid), timeout=10)
    was = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(sid)) == "true"
    click(browser, SWITCH(sid))
    wait_save(browser, sid, "saved", timeout=15)
    got = dig(server_get(browser, url), path)
    click(browser, SWITCH(sid))  # put it back
    browser.wait_for("%s.getAttribute('aria-checked') === %s" % (SWITCH(sid), json.dumps("true" if was else "false")),
                     timeout=15)
    return was, got


def test_config_store_saves_for_real(browser, server):
    was, got = _toggle_and_read_back(browser, server, "behaviour", TERMINAL, "/api/config",
                                     "feature_flags.agentic_max_ticks_enabled")
    assert got is (not was)


def test_customizations_store_saves_for_real(browser, server):
    was, got = _toggle_and_read_back(browser, server, "behaviour", "behaviour.rules-enabled",
                                     "/api/customizations", "customizations.rules.enabled")
    assert got is (not was)


def test_rag_store_saves_for_real(browser, server):
    was, got = _toggle_and_read_back(browser, server, "integrations", "advanced.rag-enabled",
                                     "/api/config", "rag.enabled")
    assert got is (not was)


def test_a3_store_saves_for_real(browser, server):
    # settingslift S6: "How strict" is a pair of buttons (mockup v2), a radio
    # group -- the chosen button is the one tab stop, and an arrow key picks.
    open_desktop(browser, server, "behaviour")
    sid = "behaviour.overseer-sensitivity"
    grp = "%s.querySelector('[role=radiogroup]')" % row_js(sid)
    chosen = "%s.querySelector('[role=radio][aria-checked=true]')" % grp
    assert browser.eval("%s.getAttribute('aria-label')" % grp) == "How strict"
    assert browser.eval("%s.querySelectorAll('[role=radio]').length" % grp) == 2
    assert browser.eval("%s.querySelectorAll('[tabindex=\"0\"]').length" % grp) == 1
    was = browser.eval("%s.getAttribute('data-value')" % chosen)
    want = "strict" if was != "strict" else "standard"
    aim(browser, chosen)
    browser.eval("%s.focus(); 1" % chosen)
    if want == "strict":
        key(browser, "ArrowRight", "ArrowRight", 39)
    else:
        key(browser, "ArrowLeft", "ArrowLeft", 37)
    wait_save(browser, sid, "saved", timeout=15)
    assert browser.eval("%s.getAttribute('data-value')" % chosen) == want
    assert browser.eval("document.activeElement.getAttribute('data-value')") == want, "focus did not follow the pick"
    assert server_get(browser, "/api/engine-rebuild/a3-config").get("sensitivity") == want
    # put it back with a mouse click on the other button, and prove that write too
    click(browser, "%s.querySelector('[role=radio][data-value=%s]')" % (grp, was))
    browser.wait_for("%s.getAttribute('data-value') === %s" % (chosen, json.dumps(was)), timeout=10)
    deadline = time.time() + 10
    while server_get(browser, "/api/engine-rebuild/a3-config").get("sensitivity") != was and time.time() < deadline:
        time.sleep(0.2)
    assert server_get(browser, "/api/engine-rebuild/a3-config").get("sensitivity") == was


def test_timeouts_store_saves_for_real(browser, server):
    open_desktop(browser, server, "advanced")
    rows = server_get(browser, "/api/engine-rebuild/tool-timeouts")["timeouts"]
    key_name = rows[0]["key"]
    want = 77 if rows[0].get("seconds") != 77 else 78
    ok = browser.eval(
        "(async function(){var R=window.SettingsRegistry; var d=R.deriveTimeoutSettings(%s)[0];"
        "await window.SettingsSave.writeDescriptor(d, %d); return true;})()" % (json.dumps(rows[:1]), want))
    assert ok is True
    after = server_get(browser, "/api/engine-rebuild/tool-timeouts")["timeouts"]
    assert [r["seconds"] for r in after if r["key"] == key_name] == [want]


def test_local_and_readaloud_stores_survive_a_reload(browser, server):
    # settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    open_desktop(browser, server, "sound")
    snd = "appearance.audio-notifications"
    was_snd = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(snd)) == "true"
    click(browser, SWITCH(snd))
    wait_save(browser, snd, "saved", timeout=10)
    browser.eval("window.settingsModal.open({section: 'speech'})")
    rt = "speech.read-tools"
    browser.wait_for("%s !== null" % SWITCH(rt), timeout=10)
    was_rt = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(rt)) == "true"
    click(browser, SWITCH(rt))
    wait_save(browser, rt, "saved", timeout=10)
    open_desktop(browser, server, "sound")  # a fresh page load
    assert (browser.eval("%s.getAttribute('aria-checked')" % SWITCH(snd)) == "true") is (not was_snd)
    browser.eval("window.settingsModal.open({section: 'speech'})")
    browser.wait_for("%s !== null" % SWITCH(rt), timeout=10)
    assert (browser.eval("%s.getAttribute('aria-checked')" % SWITCH(rt)) == "true") is (not was_rt)
    click(browser, SWITCH(rt))
    browser.eval("window.settingsModal.open({section: 'sound'})")
    click(browser, SWITCH(snd))


# ----------------------------- addendum 2 (2): section Reset skips parked rows

def test_section_reset_never_writes_a_coming_soon_row(browser, server):
    open_desktop(browser, server, "loop")
    for section in ("loop", "compaction"):
        # the section must carry parked rows WITH defaults, or this test proves nothing
        parked = json.loads(browser.eval(
            "JSON.stringify(window.SettingsRegistry.getSettingsForSection(%s)"
            ".filter(function(s){return s.kind==='row' && s.comingSoon && s.defaultValue!=null;})"
            ".map(function(s){return s.id;}))" % json.dumps(section)))
        assert len(parked) >= 3, (section, parked)
        got = json.loads(browser.eval(
            "JSON.stringify(window.SettingsRegistry.getResettableSettings(%s)"
            ".filter(function(s){return s.comingSoon || s.comingLater;}).map(function(s){return s.id;}))"
            % json.dumps(section)))
        assert got == [], (section, got)


def test_a_phone_toast_sits_fully_on_screen(browser, server):
    open_phone(browser, server, "behaviour")
    arm_toast_watch(browser, hold=True)  # measured live below
    tap(browser, SWITCH(TERMINAL))
    wait_save(browser, TERMINAL, "saved")
    toast_seen(browser)
    # past its arrival: the fade has finished, so the box is where it rests
    browser.wait_for("document.getElementById('settings-undo-toast').getAnimations()"
                     ".every(function(a){return a.playState === 'finished';})", timeout=10)
    r = json.loads(browser.eval(
        "JSON.stringify(document.getElementById('settings-undo-toast').getBoundingClientRect())"))
    assert r["left"] >= 0 and r["right"] <= PHONE[0], "the phone toast runs off the screen: %s" % r
    # its arrival must not slide it from the centre (the desktop entry does)
    anim = browser.eval("getComputedStyle(document.getElementById('settings-undo-toast')).animationName")
    assert anim == "hr-set-toast-fade", anim
    tap(browser, SWITCH(TERMINAL))  # put it back
    wait_save(browser, TERMINAL, "saved")


# ------------------- addendum 3: a panel card's Save never claims "Saved." early

TOAST_LOG = """(function(){
  window.__rsToasts = [];
  if (window.__rsToastObs) window.__rsToastObs.disconnect();
  window.__rsToastObs = new MutationObserver(function(){
    var t = document.getElementById('settings-undo-toast');
    if (t) { var s = t.textContent; if (window.__rsToasts[window.__rsToasts.length-1] !== s) window.__rsToasts.push(s); }
  });
  window.__rsToastObs.observe(document.body, {childList: true, subtree: true, characterData: true});
  return 1;
})()"""


def test_a_panel_save_that_fails_shows_its_error_and_no_saved_toast(browser, server):
    open_desktop(browser, server, "behaviour")
    card = "document.querySelector('[data-surface-card=\"behaviour.rules\"]')"
    browser.wait_for("%s !== null && %s.querySelector('#cust-rules-text') !== null" % (card, card), timeout=15)
    browser.eval(TOAST_LOG)  # armed before the click: a toast cannot slip past
    net(browser, "/api/customizations", "fail")
    try:
        click(browser, "%s.querySelector('[data-surface-save]')" % card)
        # the panel's own answer, from its own save, after the refusal came back;
        # while Settings is open it speaks in the Settings toast (S3: the old
        # corner toast covered the phone Settings title)
        browser.wait_for("(document.getElementById('settings-undo-toast')||{}).textContent &&"
                         " document.getElementById('settings-undo-toast').textContent.indexOf('Save failed') !== -1",
                         timeout=15)
        panel_said = browser.eval("document.getElementById('settings-undo-toast').textContent")
        toasts = json.loads(browser.eval("JSON.stringify(window.__rsToasts)"))
    finally:
        net(browser)
        browser.eval("window.__rsToastObs && window.__rsToastObs.disconnect(); 1")
    assert REFUSAL in panel_said, panel_said
    assert not any("Saved" in t for t in toasts), "the card said Saved over a failed save: %s" % toasts


# ------------------------------- C9: a number out of range is kept, not saved

CEILING = "behaviour.tool-ceiling"


def test_c9_out_of_range_number_is_kept_said_and_not_saved(browser, server):
    open_desktop(browser, server, "behaviour")
    num = "%s.querySelector('input[type=number]')" % row_js(CEILING)
    if not browser.eval("%s.getClientRects().length > 0" % row_js(CEILING)):
        # inside a More options fold: open it the way a person does
        click(browser, "%s.closest('[data-settings-group]').querySelector('[data-more-toggle]')" % row_js(CEILING))
    before = dig(server_get(browser, "/api/config"), "feature_flags.agentic_max_ticks")
    shown = browser.eval("%s.value" % num)
    click(browser, num)
    browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "a", "code": "KeyA",
                                            "windowsVirtualKeyCode": 65, "modifiers": 2})
    browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "a", "code": "KeyA",
                                            "windowsVirtualKeyCode": 65, "modifiers": 2})
    browser.send("Input.insertText", {"text": "999"})
    key(browser, "Tab", "Tab", 9)  # leaving the field commits it (change fires on blur)
    wait_save(browser, CEILING, "error", timeout=10)
    s = st(browser, CEILING)
    ask = "Enter a whole number from 1 to 200."
    assert s["pill"] == "Not saved" and s["tone"] == "err" and s["glyph"], s
    assert s["error"] and ask in s["error"], s
    assert s["live"] and ask in s["live"] and "Step limit" in s["live"], s
    assert browser.eval("%s.getAttribute('aria-invalid')" % num) == "true"
    assert browser.eval("%s.value" % num) == "999", "the typed value was not kept"
    _, desc = ax_description(browser, num)
    assert ask in desc, "a screen reader is not told what to type: %r" % desc
    assert dig(server_get(browser, "/api/config"), "feature_flags.agentic_max_ticks") == before
    # Esc in the field puts the saved value back
    browser.eval("%s.focus(); 1" % num)
    key(browser, "Escape", "Escape", 27)
    assert browser.eval("%s.value" % num) == shown
    assert browser.eval("%s.getAttribute('aria-invalid')" % num) is None
    assert browser.eval("document.querySelector('#settings-modal:not(.hidden)') !== null"), \
        "Esc in the number field closed Settings"


# ------------- the phone "Not saved" reason reads as a sentence, not a column

def test_phone_not_saved_reason_uses_the_row_width(browser, server):
    open_phone(browser, server, "behaviour")
    if browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL)) != "true":
        # a changed row, as in the capture: its Reset sits beside the switch
        tap(browser, SWITCH(TERMINAL))
        wait_save(browser, TERMINAL, "saved")
    browser.wait_for("%s.querySelector('[data-row-reset]') !== null" % row_js(TERMINAL), timeout=10)
    was = browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL))
    net(browser, "/api/config/key", "fail")
    try:
        tap(browser, SWITCH(TERMINAL))
        wait_save(browser, TERMINAL, "error")
        geo = json.loads(browser.eval(
            """(function(){var r=%s, t=r.querySelector('.hr-setting-error-text'),
              b=r.querySelector('button[data-setting-retry]'), c=r.querySelector('.hr-setting-copy');
              var tr=t.getBoundingClientRect(), br=b.getBoundingClientRect(), cr=c.getBoundingClientRect();
              var lh=parseFloat(getComputedStyle(t).lineHeight);
              return JSON.stringify({textW: tr.width, copyW: cr.width, lines: Math.round(tr.height/lh),
                retryH: br.height, retryIn: br.right <= cr.right + 0.5 && br.left >= cr.left - 0.5});})()"""
            % row_js(TERMINAL)))
    finally:
        net(browser)
    # the reason takes the copy column's width (Retry does not squeeze it)
    assert geo["textW"] >= 0.8 * geo["copyW"] - 24, geo
    assert geo["lines"] <= 2, geo
    assert geo["retryH"] >= 44 and geo["retryIn"], geo
    assert browser.eval("%s.getAttribute('aria-checked')" % SWITCH(TERMINAL)) == was
    tap(browser, "%s.querySelector('[data-row-reset]')" % row_js(TERMINAL))  # put it back
    browser.wait_for("%s.getAttribute('aria-checked') === 'false'" % SWITCH(TERMINAL), timeout=15)
    wait_save(browser, TERMINAL, "saved")
