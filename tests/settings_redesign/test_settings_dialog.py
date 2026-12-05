"""settingslift S3 -- the C8 dialog, in a real browser against the real server.

Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md C8 and
"## Revision 2" (C8 pictured: danger theme, "Keep it" focused first, bottom
sheet on the phone). Plan:
docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md (S3).

What this file proves:

- no browser dialog (confirm / alert / prompt) is left in any file a Settings
  page can reach -- a scan whose file set is printed and is derived from
  what Settings mounts, with a positive control that the scan can see one;
- the Settings dialog traps focus, Esc cancels and runs nothing (and never
  closes Settings behind it), and the confirm button runs its action exactly
  once, holding while it runs;
- a danger dialog names the thing and what is lost, or refuses to open;
- the form theme focuses its first field, says what is wrong, and submits
  on Enter;
- the phone form is a bottom sheet with full-width 44 px buttons;
- carried in (settingssave ruling 4, S2 gate read): Esc after a Memories Add
  still closes Settings, and the old panels' notice no longer covers the
  phone Settings title.

Every click and key here is real input (CDP Input events). Page scripts only
READ state, record calls, or stand in for a server answer on the one request
under test.
"""
import glob
import json
import os
import re
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402
# the real-input helpers S2 built and hardened (rowflake); reused, not copied
from test_row_states import (  # noqa: E402
    DESKTOP, PHONE, TERMINAL, SWITCH,
    click, tap, key, open_desktop, open_phone, row_js, st, wait_save,
)

# ------------------------------------------------------------------ the scan

# The files a Settings page can reach: the redesigned shell and its surfaces,
# every legacy panel module they mount (settings-surfaces.js calls into
# settings-tabs/), the Settings container, the MCP store panel and the
# storage-cleanup helpers. test_the_scanned_files_cover_every_mounted_panel
# derives this from settings-surfaces.js so a new panel cannot hide outside it.
SCAN_GLOBS = [
    "js/components/settings/*.js",
    "js/components/settings-tabs/**/*.js",
]
SCAN_FILES = [
    "js/components/settings-modal.js",
    "js/ui/mcp-marketplace.js",
    "js/utils/ui-utilities.js",
]
# a call or a reference to the browser's own dialog, in every spelling that
# reaches it: confirm(...), window.confirm(...), window.alert = / aliasing,
# window['prompt'](...)
DIALOG_CALL = re.compile(r"(?<![\w$.])(?:window\s*\.\s*)?(confirm|alert|prompt)\s*\(")
DIALOG_REF = re.compile(r"window\s*\.\s*(confirm|alert|prompt)\b|\[\s*['\"](confirm|alert|prompt)['\"]\s*\]")
DEFINITION = re.compile(r"function\s+(confirm|alert|prompt)\s*\(")


def scanned_files():
    files = set()
    for pattern in SCAN_GLOBS:
        files.update(glob.glob(os.path.join(REPO, pattern), recursive=True))
    files.update(os.path.join(REPO, f) for f in SCAN_FILES)
    return sorted(os.path.normpath(f) for f in files)


def dialogs_in(text):
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        clean = DEFINITION.sub("", line)
        if DIALOG_CALL.search(clean) or DIALOG_REF.search(clean):
            hits.append((number, line.strip()))
    return hits


def rel(path):
    return os.path.relpath(path, REPO).replace("\\", "/")


def test_the_scan_sees_every_spelling_of_a_browser_dialog():
    """Positive control: the scan that must come back empty can see one."""
    caught = [
        "if (!confirm('Delete this memory?')) return;",
        "var ok = window.confirm('Delete this key?');",
        "alert('Error: ' + e.message);",
        "else alert (msg)",
        "var name = prompt('Name?');",
        "var ask = window.confirm; ask('x');",
        "window['alert']('x');",
    ]
    ignored = [
        "actions.confirm();",
        "SettingsDialog.confirm({ title: 'x' });",
        "function confirm(opts) {",
        "this._confirm(x);",
        "onconfirm(e);",
    ]
    for line in caught:
        assert dialogs_in(line), "the scan missed: %s" % line
    for line in ignored:
        assert not dialogs_in(line), "the scan flagged a non-dialog: %s" % line


def test_no_browser_dialog_is_reachable_from_settings():
    files = scanned_files()
    must_scan = ["js/components/settings/api-keys-surface.js", "js/components/settings/settings-shell.js",
                 "js/components/settings/settings-phone-sheet.js",
                 "js/components/settings-tabs/memories-learning-editor.js",
                 "js/components/settings-tabs/skills-quarantine.js",
                 "js/components/settings-tabs/customizations/sections/knowledge-section.js",
                 "js/components/settings-modal.js", "js/ui/mcp-marketplace.js", "js/utils/ui-utilities.js"]
    names = [rel(f) for f in files]
    for need in must_scan:
        assert need in names, "the scan does not read %s" % need
    hits = []
    lines = 0
    for path in files:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        lines += text.count("\n")
        hits.extend("%s:%d  %s" % (rel(path), n, line) for n, line in dialogs_in(text))
    print("scanned %d files (%d lines) a Settings page can reach: %d browser dialogs"
          % (len(files), lines, len(hits)))
    for hit in hits:
        print("  " + hit)
    assert len(files) >= 60, "the file set shrank to %d; the glob is wrong" % len(files)
    assert hits == [], "%d browser dialogs left in Settings:\n%s" % (len(hits), "\n".join(hits))


def test_the_scanned_files_cover_every_mounted_panel():
    """Every window.<renderer> settings-surfaces.js mounts is defined in a
    scanned file, so the scan's file set follows what Settings mounts."""
    surfaces = os.path.join(REPO, "js/components/settings/settings-surfaces.js")
    with open(surfaces, "r", encoding="utf-8") as handle:
        names = sorted(set(re.findall(r"window\.([A-Za-z_]\w*)", handle.read())) - {"SettingsSurfaces"})
    scanned = set(scanned_files())
    every_js = [os.path.normpath(p) for p in glob.glob(os.path.join(REPO, "js/**/*.js"), recursive=True)]
    missing = []
    for name in names:
        define = re.compile(r"window\.%s\s*=|(?:function|class)\s+%s\b" % (name, name))
        homes = []
        for path in every_js:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                if define.search(handle.read()):
                    homes.append(path)
        if not homes or not any(h in scanned for h in homes):
            missing.append("%s (defined in %s)" % (name, [rel(h) for h in homes] or "nowhere"))
    print("settings-surfaces.js mounts %d window names; all defined in scanned files: %s"
          % (len(names), not missing))
    assert len(names) >= 20, names
    assert not missing, "mounted outside the scan: %s" % missing


# ------------------------------------------------------------------ browser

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


DLG = "document.querySelector('#modal-root [data-set-dialog]')"
CANCEL = "%s.querySelector('[data-dialog-cancel]')" % DLG
CONFIRM = "%s.querySelector('[data-dialog-confirm]')" % DLG

# Records every browser dialog the page asks for and answers "no", so an old
# code path that still calls one is seen, and cannot act.
NATIVE_SPY = """(function(){
  window.__s3Native = [];
  ['confirm','alert','prompt'].forEach(function(k){
    window[k] = function(msg){ window.__s3Native.push(k + ': ' + msg); return k === 'prompt' ? null : false; };
  });
  return 1;
})()"""


def spy_native(browser):
    browser.eval(NATIVE_SPY)


def native_calls(browser):
    return json.loads(browser.eval("JSON.stringify(window.__s3Native || [])"))


def dialog(browser):
    raw = browser.eval("""(function(){var d=%s; if(!d) return null;
      var a=document.activeElement, t=document.getElementById(d.getAttribute('aria-labelledby'));
      var q=function(s){var n=d.querySelector(s); return n ? n.textContent.trim() : null;};
      var c=d.querySelector('[data-dialog-confirm]'), x=d.querySelector('[data-dialog-cancel]');
      return JSON.stringify({theme: d.getAttribute('data-set-dialog'), role: d.getAttribute('role'),
        modal: d.getAttribute('aria-modal'), busy: d.getAttribute('aria-busy'),
        title: t ? t.textContent.trim() : null, eyebrow: q('.modal-eyebrow'),
        message: q('.modal-decl'), consequence: q('[data-dialog-consequence]'),
        error: (function(){var e=d.querySelector('[data-dialog-error]'); return e && !e.hidden ? e.textContent.trim() : null;})(),
        errorRole: (function(){var e=d.querySelector('[data-dialog-error]'); return e ? e.getAttribute('role') : null;})(),
        hint: q('.modal-shortcut'), confirm: c ? c.textContent.trim() : null,
        confirmDisabled: c ? c.disabled : null, cancel: x ? x.textContent.trim() : null,
        focus: a === c ? 'confirm' : a === x ? 'cancel' : (d.contains(a) ? (a.getAttribute('data-dialog-field') || a.tagName) : 'outside')});
    })()""" % DLG)
    return json.loads(raw) if raw else None


def wait_dialog(browser, timeout=8):
    try:
        browser.wait_for("%s !== null" % DLG, timeout=timeout)
    except Exception:
        raise AssertionError("no Settings dialog opened; browser dialogs asked for: %s" % native_calls(browser))
    # measure the dialog where it rests, not mid-way through its entrance
    browser.wait_for("(function(){var d=%s; return !!d && (!d.getAnimations ||"
                     " d.getAnimations().every(function(a){return a.playState !== 'running';}));})()" % DLG,
                     timeout=timeout)
    return dialog(browser)


def wait_no_dialog(browser, timeout=8):
    browser.wait_for("%s === null" % DLG, timeout=timeout)


def settings_open(browser):
    return browser.eval("!document.getElementById('settings-modal').classList.contains('hidden')")


def esc(browser):
    key(browser, "Escape", "Escape", 27)


def tab(browser, shift=False):
    mods = 8 if shift else 0
    for kind in ("keyDown", "keyUp"):
        browser.send("Input.dispatchKeyEvent", {"type": kind, "key": "Tab", "code": "Tab",
                                                "windowsVirtualKeyCode": 9, "modifiers": mods})


def enter(browser):
    key(browser, "Enter", "Enter", 13, text="\r")


def visible(selector):
    return ("(function(){var a=document.querySelectorAll(%s);"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
            % json.dumps(selector))


def open_keys_fold(browser):
    """persona-d2: the key list sits in the "API keys and providers" fold,
    closed by default; open it the way a person does (a real click)."""
    toggle = visible("[data-keys-fold-toggle]")
    browser.wait_for("%s !== null" % toggle, timeout=20)
    if not browser.eval("%s.parentNode.open === true" % toggle):
        click(browser, toggle)
    browser.wait_for("%s.parentNode.open === true" % toggle, timeout=5)


def modified(browser, sid):
    return (st(browser, sid) or {}).get("modified")


def make_changed(browser, sid, press):
    """Put a row off its default through its own switch, the way a person does."""
    if modified(browser, sid) == "1":
        return
    press(browser, SWITCH(sid))
    wait_save(browser, sid, "saved")
    browser.wait_for("%s.getAttribute('data-modified') === '1'" % row_js(sid), timeout=10)


def assert_focus_stays_inside(browser, presses=7):
    for shift in (False, True):
        for i in range(presses):
            tab(browser, shift)
            where = browser.eval("(function(){var d=%s; return d && d.contains(document.activeElement)"
                                 " && document.activeElement !== d;})()" % DLG)
            assert where, "Tab %d (shift=%s) left the dialog; focus is on %s" % (
                i + 1, shift, browser.eval("document.activeElement && document.activeElement.outerHTML.slice(0,80)"))


# ---------------------------------------------------------- desktop: Reset


def test_reset_section_asks_in_the_dialog_and_escape_runs_nothing(browser, server):
    open_desktop(browser, server, "behaviour")
    spy_native(browser)
    make_changed(browser, TERMINAL, click)
    reset = visible('[data-reset-section="behaviour"]')
    click(browser, reset)
    d = wait_dialog(browser)
    assert d["theme"] == "danger" and d["role"] == "dialog" and d["modal"] == "true", d
    assert "Behaviour" in d["title"], d
    assert d["eyebrow"] and "cannot be undone" in d["eyebrow"].lower(), d
    assert d["consequence"] and "default" in d["consequence"].lower(), d
    assert d["focus"] == "cancel", "a stray Enter must not reset: focus on %s" % d["focus"]
    assert_focus_stays_inside(browser)
    esc(browser)
    wait_no_dialog(browser)
    assert settings_open(browser), "Esc on the dialog closed Settings too"
    assert modified(browser, TERMINAL) == "1", "Esc ran the reset"
    assert browser.eval("document.activeElement === %s" % reset), "focus did not return to Reset section"
    # now say yes
    click(browser, reset)
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s.getAttribute('data-modified') !== '1'" % row_js(TERMINAL), timeout=15)
    assert settings_open(browser)
    assert native_calls(browser) == [], native_calls(browser)


# ------------------------------------------------ the component's contract

OPEN_COUNTED = """(function(){
  window.__s3Count = 0; window.__s3Result = 'pending'; window.__s3Fail = %d;
  window.SettingsDialog.confirm({
    danger: true, title: 'Remove the Work key?',
    consequence: 'Claude Opus and Claude Sonnet use this key. They stop working until you add a new Anthropic key.',
    confirmLabel: 'Remove key', busyLabel: 'Removing...',
    action: function () {
      window.__s3Count += 1;
      var n = window.__s3Count;
      return new Promise(function (res, rej) {
        window.__s3Release = function () {
          if (n <= window.__s3Fail) rej(new Error('The server refused the change.')); else res();
        };
      });
    }
  }).then(function (v) { window.__s3Result = v; }, function (e) { window.__s3Result = 'threw: ' + e.message; });
  return 1;
})()"""


def open_counted(browser, fail_times=0):
    browser.eval(OPEN_COUNTED % fail_times)
    return wait_dialog(browser)


def test_confirm_runs_its_action_once_and_holds_while_it_runs(browser, server):
    open_desktop(browser, server, "model-providers")
    open_counted(browser)
    box = json.loads(browser.eval("JSON.stringify(%s.getBoundingClientRect())" % CONFIRM))
    click(browser, CONFIRM)
    # a second press on the same spot while the first is running
    for kind in ("mousePressed", "mouseReleased"):
        browser.send("Input.dispatchMouseEvent", {"type": kind, "x": box["x"] + box["width"] / 2,
                                                  "y": box["y"] + box["height"] / 2, "button": "left",
                                                  "clickCount": 1})
    d = dialog(browser)
    assert d["busy"] == "true" and d["confirmDisabled"] is True, d
    assert d["confirm"] == "Removing...", d
    assert d["cancel"] is None, "Cancel must leave while the action runs: %s" % d
    esc(browser)
    assert dialog(browser) is not None, "Esc closed the dialog while the action was running"
    browser.eval("window.__s3Release(); 1")
    wait_no_dialog(browser)
    browser.wait_for("window.__s3Result !== 'pending'", timeout=5)
    assert browser.eval("window.__s3Count") == 1, "the action ran %s times" % browser.eval("window.__s3Count")
    assert browser.eval("window.__s3Result") is True
    assert settings_open(browser)


def test_a_failed_action_keeps_the_dialog_with_the_reason_and_retry(browser, server):
    open_desktop(browser, server, "model-providers")
    open_counted(browser, fail_times=1)
    click(browser, CONFIRM)
    browser.eval("window.__s3Release(); 1")
    browser.wait_for("(function(){var e=%s.querySelector('[data-dialog-error]'); return e && !e.hidden;})()" % DLG,
                     timeout=5)
    d = dialog(browser)
    assert "The server refused the change." in d["error"] and d["errorRole"] == "alert", d
    assert d["confirm"] == "Retry" and d["confirmDisabled"] is False and d["cancel"], d
    assert d["busy"] == "false", d
    click(browser, CONFIRM)
    browser.eval("window.__s3Release(); 1")
    wait_no_dialog(browser)
    assert browser.eval("window.__s3Count") == 2
    assert browser.eval("window.__s3Result") is True


def test_escape_cancels_runs_nothing_and_leaves_settings_open(browser, server):
    open_desktop(browser, server, "model-providers")
    open_counted(browser)
    esc(browser)
    wait_no_dialog(browser)
    browser.wait_for("window.__s3Result !== 'pending'", timeout=5)
    assert browser.eval("window.__s3Count") == 0
    assert browser.eval("window.__s3Result") is False
    assert settings_open(browser), "Esc on the dialog closed Settings"


def test_a_danger_dialog_must_name_what_is_lost(browser, server):
    open_desktop(browser, server, "model-providers")
    said = browser.eval("""window.SettingsDialog.confirm({danger: true, title: 'Remove it?', confirmLabel: 'Remove'})
        .then(function(){return 'opened';}, function(e){return 'refused: ' + e.message;})""")
    assert said.startswith("refused"), said
    assert browser.eval("%s === null" % DLG), "a danger dialog opened without saying what is lost"
    # the other polarity: with the consequence it opens
    browser.eval("window.SettingsDialog.confirm({danger: true, title: 'Remove it?', confirmLabel: 'Remove',"
                 " consequence: 'The test item is deleted.'}); 1")
    d = wait_dialog(browser)
    assert d["consequence"] == "The test item is deleted.", d
    esc(browser)
    wait_no_dialog(browser)


def test_the_form_dialog_focuses_its_field_validates_and_submits_on_enter(browser, server):
    open_desktop(browser, server, "model-providers")
    browser.eval("""(function(){ window.__s3Form = 'pending';
      window.SettingsDialog.form({title: 'Name this key', message: 'A name helps when you have more than one key.',
        fields: [{name: 'name', label: 'Name', required: true}], confirmLabel: 'Save name'})
        .then(function(v){ window.__s3Form = v; });
      return 1; })()""")
    d = wait_dialog(browser)
    assert d["theme"] == "form" and d["focus"] == "name", d
    enter(browser)
    field = "%s.querySelector('[data-dialog-field=\"name\"]')" % DLG
    browser.wait_for("%s.getAttribute('aria-invalid') === 'true'" % field, timeout=5)
    err = browser.eval("(function(){var f=%s; var m=document.getElementById(f.getAttribute('aria-describedby')"
                       ".split(' ').pop()); return m ? m.textContent : null;})()" % field)
    assert err and "name" in err.lower(), err
    assert dialog(browser) is not None
    browser.send("Input.insertText", {"text": "Work"})
    enter(browser)
    wait_no_dialog(browser)
    assert json.loads(browser.eval("JSON.stringify(window.__s3Form)")) == {"name": "Work"}


# --------------------------------------------------- desktop: key delete

FAKE_KEYS = """(function(){
  if (!window.__s3Real) window.__s3Real = window.fetch.bind(window);
  window.__s3Deletes = [];
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var m = String((init && init.method) || 'GET').toUpperCase();
    var reply = function (body) { return Promise.resolve(new Response(JSON.stringify(body),
      {status: 200, headers: {'Content-Type': 'application/json'}})); };
    if (m === 'GET' && u.indexOf('/api/agents/keys') !== -1) {
      return reply({keys: [{id: 'k-test', provider: 'anthropic', name: 'Work', key_preview: 'sk-ant-...4f2a',
        agent_ids: ['t-opus', 't-sonnet'], agent_names: ['Claude Opus', 'Claude Sonnet']}]});
    }
    if (m === 'POST' && u.indexOf('/api/agents/keys/remove') !== -1) {
      window.__s3Deletes.push(init.body);
      return reply({ok: true});
    }
    return window.__s3Real(input, init);
  };
  return 1;
})()"""


def test_deleting_a_key_asks_in_the_dialog_naming_the_key_and_its_models(browser, server):
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined", timeout=45)
    browser.eval(FAKE_KEYS)
    spy_native(browser)
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    open_keys_fold(browser)
    menu = visible("[data-key-menu]")
    delete = visible("[data-key-remove]")
    browser.wait_for("%s !== null" % menu, timeout=20)
    click(browser, menu)
    browser.wait_for("%s !== null" % delete, timeout=5)
    click(browser, delete)
    d = wait_dialog(browser)
    assert d["theme"] == "danger" and "Work" in d["title"], d
    assert "Claude Opus" in d["consequence"] and "Claude Sonnet" in d["consequence"], d
    assert d["focus"] == "cancel", d
    esc(browser)
    wait_no_dialog(browser)
    assert json.loads(browser.eval("JSON.stringify(window.__s3Deletes)")) == [], "Esc deleted the key"
    click(browser, menu)
    browser.wait_for("%s !== null" % delete, timeout=5)
    click(browser, delete)
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    sent = json.loads(browser.eval("JSON.stringify(window.__s3Deletes)"))
    assert len(sent) == 1 and json.loads(sent[0]) == {"id": "k-test"}, sent
    assert native_calls(browser) == [], native_calls(browser)
    browser.eval("window.fetch = window.__s3Real; 1")


def _press(browser, x, y, count):
    for kind in ("mousePressed", "mouseReleased"):
        browser.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left",
                                                  "clickCount": count})


def test_a_double_click_on_delete_does_not_cancel_the_dialog_it_opened(browser, server):
    """Addendum 1 item 2: the second click of a double-click lands on the
    backdrop the first click just put there; it must not cancel the question.
    Other polarity: a backdrop click after the pause still cancels."""
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined", timeout=45)
    browser.eval(FAKE_KEYS)
    spy_native(browser)
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    open_keys_fold(browser)
    menu = visible("[data-key-menu]")
    delete = visible("[data-key-remove]")
    browser.wait_for("%s !== null" % menu, timeout=20)
    assert browser.eval("window.SettingsDialog.timing.scrimGraceMs") == 300
    browser.eval("%s.scrollIntoView({block: 'center'}); 1" % menu)
    time.sleep(0.3)
    click(browser, menu)
    browser.wait_for("%s !== null" % delete, timeout=5)
    browser.eval("%s.scrollIntoView({block: 'center'}); 1" % delete)
    time.sleep(0.4)
    box = json.loads(browser.eval("JSON.stringify(%s.getBoundingClientRect())" % delete))
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    browser.eval("""(function(){ window.__s3Clicks = [];
      window.addEventListener('click', function (e) { window.__s3Clicks.push({on: String(e.target.className),
        count: e.detail, at: e.timeStamp}); }, true); return 1; })()""")
    _press(browser, x, y, 1)   # a real double-click: two presses, back to back, same spot
    _press(browser, x, y, 2)
    browser.wait_for("window.__s3Clicks.length >= 2", timeout=3)
    clicks = json.loads(browser.eval("JSON.stringify(window.__s3Clicks)"))
    print("double-click: %s" % clicks)
    assert "is-danger" in clicks[0]["on"] and "modal-scrim" in clicks[1]["on"],         "the second click did not land on the backdrop: %s" % clicks
    assert clicks[1]["count"] == 2, "not a double-click: %s" % clicks
    time.sleep(0.4)
    d = dialog(browser)
    assert d is not None, "the double-click's second click cancelled the dialog"
    assert d["focus"] == "cancel", "the ignored click moved focus out of Keep it: %s" % d["focus"]
    assert json.loads(browser.eval("JSON.stringify(window.__s3Deletes)")) == []
    # after the pause the backdrop cancels as before, and still deletes nothing
    _press(browser, x, y, 1)
    wait_no_dialog(browser)
    assert json.loads(browser.eval("JSON.stringify(window.__s3Deletes)")) == [], "the backdrop deleted the key"
    assert native_calls(browser) == [], native_calls(browser)
    browser.eval("window.fetch = window.__s3Real; 1")


SLOW_NOTE = "This is taking too long. You can close this; the change may still finish."
SLOW = "(function(){var s=%s.querySelector('[data-dialog-slow]'); return s && !s.hidden ? s.textContent.trim() : null;})()" % DLG


def test_an_action_that_never_settles_lets_the_person_out_after_a_while(browser, server):
    """Addendum 1 item 3: 20 s busy brings Cancel back, lets Esc close, and says
    so. The wait is shortened through SettingsDialog.timing (default read
    first); before it passes, the old hold stands (other polarity)."""
    open_desktop(browser, server, "model-providers")
    timing = "window.SettingsDialog.timing"
    assert browser.eval("%s.slowAfterMs" % timing) == 20000
    browser.eval("%s.slowAfterMs = 1500; 1" % timing)
    try:
        # Esc way out, and a late failure afterwards touches nothing
        open_counted(browser, fail_times=1)
        click(browser, CONFIRM)
        d = dialog(browser)
        assert d["busy"] == "true" and d["cancel"] is None and browser.eval(SLOW) is None, d
        esc(browser)
        assert dialog(browser) is not None, "Esc closed the dialog before the wait was up"
        browser.wait_for("%s !== null" % SLOW, timeout=5)
        d = dialog(browser)
        assert browser.eval(SLOW) == SLOW_NOTE, browser.eval(SLOW)
        assert d["cancel"] == "Close" and d["confirmDisabled"] is True, d
        assert d["hint"] == "Esc closes", "the footer still says %r" % d["hint"]
        esc(browser)
        wait_no_dialog(browser)
        browser.wait_for("window.__s3Result !== 'pending'", timeout=5)
        assert browser.eval("window.__s3Result") is False
        assert settings_open(browser), "Esc on the slow dialog closed Settings"
        # the next dialog must not be touched when the old action fails late
        browser.eval("window.SettingsDialog.confirm({title: 'Next question?', confirmLabel: 'Yes'}); 1")
        wait_dialog(browser)
        browser.eval("window.__s3Release(); 1")
        time.sleep(0.3)
        d = dialog(browser)
        assert d and d["title"] == "Next question?" and d["busy"] is None and d["error"] is None, d
        esc(browser)
        wait_no_dialog(browser)
        # the Close button way out
        open_counted(browser)
        click(browser, CONFIRM)
        browser.wait_for("%s !== null" % SLOW, timeout=5)
        click(browser, CANCEL)
        wait_no_dialog(browser)
        browser.wait_for("window.__s3Result !== 'pending'", timeout=5)
        assert browser.eval("window.__s3Result") is False and browser.eval("window.__s3Count") == 1
        browser.eval("window.__s3Release(); 1")
    finally:
        browser.eval("%s.slowAfterMs = 20000; 1" % timing)


# ------------------------------- ruling 4: Esc after Memories Add, and delete

MEMORY = "S3 dialog test memory"


def test_escape_after_memories_add_closes_settings_and_a_dialog_esc_does_not(browser, server):
    # settingslift S7 (LA, 2026-09-23): Memories moved from Chats to Agent identity.
    open_desktop(browser, server, "agent-identity")
    spy_native(browser)
    field = visible("#p17-new-text")
    browser.wait_for("%s !== null" % field, timeout=20)
    click(browser, field)
    browser.send("Input.insertText", {"text": MEMORY})
    click(browser, "%s.parentNode.querySelector('button')" % field)
    browser.wait_for("document.getElementById('p17-memories-list') &&"
                     " document.getElementById('p17-memories-list').textContent.indexOf(%s) !== -1"
                     % json.dumps(MEMORY), timeout=15)
    esc(browser)
    try:
        browser.wait_for("document.getElementById('settings-modal').classList.contains('hidden')", timeout=5)
    except Exception:
        raise AssertionError("Esc after Memories Add did not close Settings; focus is on %s" % browser.eval(
            "document.activeElement && document.activeElement.tagName"))
    # reopen: deleting that memory asks in the dialog; its Esc leaves Settings open
    browser.eval("window.settingsModal.open({section: 'agent-identity'})")
    trash = ("(function(){var l=document.getElementById('p17-memories-list'); if(!l) return null;"
             "var b=l.querySelectorAll('button'); for(var i=0;i<b.length;i++){"
             "if((b[i].getAttribute('onclick')||'').indexOf('p17DeleteMemoryItem')!==-1 && b[i].getClientRects().length)"
             "return b[i];} return null;})()")
    browser.wait_for("%s !== null" % trash, timeout=15)
    click(browser, trash)
    d = wait_dialog(browser)
    assert d["theme"] == "danger" and MEMORY in (d["title"] + " " + (d["message"] or "")), d
    # Undo brings a memory back, so the dialog must not also say it cannot be undone
    assert "undo" in d["consequence"].lower() and "cannot be undone" not in d["eyebrow"].lower(), d
    esc(browser)
    wait_no_dialog(browser)
    assert settings_open(browser), "Esc on the delete dialog closed Settings"
    assert MEMORY in browser.eval("document.getElementById('p17-memories-list').textContent"), "Esc deleted it"
    click(browser, trash)
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("document.getElementById('p17-memories-list').textContent.indexOf(%s) === -1"
                     % json.dumps(MEMORY), timeout=15)
    assert native_calls(browser) == [], native_calls(browser)


# ------------------------------------------------------------------ phone


def test_phone_reset_is_a_bottom_sheet_and_keep_it_runs_nothing(browser, server):
    open_phone(browser, server, "behaviour")
    spy_native(browser)
    make_changed(browser, TERMINAL, tap)
    reset = visible('[data-reset-section="behaviour"]')
    tap(browser, reset)
    d = wait_dialog(browser)
    assert d["theme"] == "danger" and d["focus"] == "cancel", d
    geo = json.loads(browser.eval("""(function(){var d=%s, r=d.getBoundingClientRect();
      var b=[].map.call(d.querySelectorAll('[data-dialog-actions] button'), function(n){
        var q=n.getBoundingClientRect(); return {w:q.width, h:q.height, top:q.top};});
      return JSON.stringify({left:r.left, right:r.right, bottom:r.bottom, top:r.top, w:innerWidth, h:innerHeight,
        buttons:b});})()""" % DLG))
    assert abs(geo["bottom"] - geo["h"]) <= 1 and geo["left"] <= 0.5 and abs(geo["right"] - geo["w"]) <= 1, geo
    assert len(geo["buttons"]) == 2 and all(b["h"] >= 44 for b in geo["buttons"]), geo
    assert all(b["w"] >= geo["w"] - 40 for b in geo["buttons"]), "buttons are not full width: %s" % geo
    assert geo["buttons"][0]["top"] != geo["buttons"][1]["top"], "buttons are not stacked: %s" % geo
    tap(browser, CANCEL)
    wait_no_dialog(browser)
    assert modified(browser, TERMINAL) == "1", "Keep it ran the reset"
    assert browser.eval("document.querySelector('[data-phone-level=\"b\"]') !== null"), "left the section"
    tap(browser, reset)
    wait_dialog(browser)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s.getAttribute('data-modified') !== '1'" % row_js(TERMINAL), timeout=15)
    assert native_calls(browser) == [], native_calls(browser)


def test_phone_escape_on_the_dialog_keeps_the_section_open(browser, server):
    open_phone(browser, server, "behaviour")
    browser.eval("window.SettingsDialog.confirm({title: 'Undo the last memory change?',"
                 " confirmLabel: 'Undo change'}); 1")
    wait_dialog(browser)
    esc(browser)
    wait_no_dialog(browser)
    assert browser.eval("document.querySelector('[data-phone-level=\"b\"]') !== null"), \
        "Esc on the dialog also backed out of the section"
    assert browser.eval("document.body.getAttribute('data-sheet') === 'settings'"), "Esc closed Settings"


def test_phone_panel_notice_does_not_cover_the_settings_title(browser, server):
    open_phone(browser, server, "behaviour")
    card = "document.querySelector('[data-surface-card=\"behaviour.rules\"]')"
    browser.wait_for("%s !== null && %s.querySelector('#cust-rules-text') !== null" % (card, card), timeout=15)
    browser.eval("""(function(){ window.__s3Notes = [];
      new MutationObserver(function(){
        ['p16-toast','settings-undo-toast'].forEach(function(id){ var t=document.getElementById(id);
          if (!t) return; var r=t.getBoundingClientRect();
          window.__s3Notes.push({id:id, text:t.textContent, top:r.top, bottom:r.bottom, left:r.left, right:r.right}); });
      }).observe(document.body, {childList:true, subtree:true});
      return 1; })()""")
    tap(browser, "%s.querySelector('[data-surface-save]')" % card)
    browser.wait_for("window.__s3Notes.some(function(n){return /Saved/.test(n.text);})", timeout=15)
    notes = json.loads(browser.eval("JSON.stringify(window.__s3Notes)"))
    heads = json.loads(browser.eval("""JSON.stringify(['#hr-sheet-title', '.hr-sheet-close', '#hr-sheet-close',
        '.hr-settings-phone-back'].map(function(s){ var n=document.querySelector(s);
        if(!n || !n.getClientRects().length) return null; var r=n.getBoundingClientRect();
        return {sel:s, top:r.top, bottom:r.bottom, left:r.left, right:r.right}; }).filter(Boolean))"""))
    assert heads, "found no phone Settings title to measure against"

    def overlaps(a, b):
        return a["left"] < b["right"] and b["left"] < a["right"] and a["top"] < b["bottom"] and b["top"] < a["bottom"]
    covering = [(n["id"], h["sel"]) for n in notes for h in heads if overlaps(n, h)]
    assert not covering, "the notice covers the Settings title: %s (notes %s)" % (covering, notes)
