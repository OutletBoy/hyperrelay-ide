"""aimakeup b2 -- the make-up panel, driven in the real page.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Part b2 -- the panel" and its Inputs table; every test the table names is here).

WHAT IS REAL. The actual server (server.py, every route b1 built) runs on a port this
PC hands out, in a fresh user-data folder under the temp directory -- its own relay
folder with a roster of four profiles, a prompts library and a chat -- so nothing
here reads or writes the person's own relay folder. The page is the real index.html.
A fetch spy records what the page sends and passes it through; a test that needs a
failure (a 503, a failed save) stubs that one route for that one test.

The doors: the chip beside the chat's model (desktop, a popover), the phone's Model
sheet (390 x 844, a one-open accordion) and Settings > Your models > Edit (the same
component, the profile's scope). The seat door is the same component opened with
the seat scope (MakeupPanel.open({door: 'seat'})).
"""
import json
import re
import os
import shutil
import sys
import tempfile

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

PHONE = (390, 844)
DESKTOP = (1280, 800)
SHOTS = "C:/tmp/aimakeup-b2-shots"
ALONE_WARN = ("Your prompt replaces HyperRelay's. The AI loses HyperRelay's instructions on how to use its "
              "tools and work safely; the safety checks on what it may do stay on.")
PROMPT_GONE = ("The prompt this make-up picked has been removed, so none of yours is used. "
               "Pick another or add one.")
LIB_BAD = "The personality library could not be read just now. Nothing was changed; try again."
PROMPTS_DAMAGED = ("Your saved prompts could not be read because their file is damaged. Nothing was "
                   "changed; the next prompt you save starts a new list and keeps the damaged file "
                   "beside it.")

OLD_DREAMS_PATH = "C:\\Users\\someone\\.pinpals\\identity\\shared\\DREAMS.md"
OLD_DREAMS = {"ok": True, "dreams_markdown": "# Dreams\n\nShip the phone app.\nLearn the loop.\n",
              "hash": "h1", "storage_path": OLD_DREAMS_PATH, "audit_available": False,
              "requires_v2_prompt": True, "dreams_enabled": True, "compiled": {}}

CLAUDE_MAKEUP = {
    "prompt": {"mode": "add", "preset": "classic", "prompt_id": "house"},
    "soul": {"on": True}, "dreams": {"on": True},
    "personality": {"on": False, "id": "patient-teacher"}, "role": {"on": True},
}
AGENTS = [
    {"id": "claude-a", "name": "Claude", "provider": "anthropic", "model": "claude-opus-5-5",
     "enabled": True, "role_id": "default",
     "parameters": {"reasoning_effort": "medium", "makeup": CLAUDE_MAKEUP}},
    {"id": "gem-b", "name": "Gemini", "provider": "google", "model": "gemini-3-pro",
     "enabled": True, "role_id": "default", "parameters": {}},
    {"id": "gpt-c", "name": "GPT", "provider": "openai", "model": "gpt-5",
     "enabled": True, "role_id": "default",
     "parameters": {"makeup": {"prompt": {"mode": "replace", "prompt_id": "gone-draft"}}}},
    {"id": "legacy-d", "name": "Legacy", "provider": "anthropic", "model": "claude-opus-5-5",
     "enabled": True, "role_id": "default",
     "parameters": {"system_prompt_override": "Always answer in French."}},
]
PROMPTS = [
    {"id": "house", "name": "House rules", "text": "Use British spelling. Never push to main.",
     "source_name": "house-rules.md", "saved_at": "2026-12-01T14:02:00Z"},
    {"id": "short", "name": "Short answers", "text": "Answer in three sentences or fewer.",
     "source_name": "", "saved_at": ""},
]

_LAUNCHER = r'''
import os, sys, tempfile, webbrowser, runpy
repo = os.getcwd()
sys.path.insert(0, repo)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
from server.localvoice import folder as _voice_folder
_no_voices = os.path.join(tempfile.gettempdir(), "hr-test-no-voices-%d" % os.getpid(), "kokoro")
_voice_folder.default_root = lambda: _no_voices
os.chdir(os.environ["HR_MKB2_USERDATA"])
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(repo, "server.py"), run_name="__main__")
'''

SPY = r"""
(function () {
  if (window.__mkpSpy) { window.__mkpCalls = []; window.__mkpStubs = []; return true; }
  window.__mkpSpy = true; window.__mkpCalls = []; window.__mkpStubs = []; window.__mkpReads = 0;
  var real = window.fetch.bind(window);
  window.fetch = function (url, opts) {
    var u = (typeof url === 'string') ? url : ((url && url.url) || String(url));
    var m = (opts && opts.method) || 'GET';
    var b = null;
    try { if (opts && opts.body) b = JSON.parse(opts.body); } catch (e) { b = opts.body; }
    window.__mkpCalls.push({ url: u, method: m, body: b });
    for (var i = 0; i < window.__mkpStubs.length; i++) {
      var s = window.__mkpStubs[i];
      if (u.indexOf(s.match) !== -1 && (!s.method || s.method === m)) {
        return Promise.resolve(new Response(JSON.stringify(s.body),
          { status: s.status, headers: { 'Content-Type': 'application/json' } }));
      }
    }
    return real(url, opts);
  };
  var text = Blob.prototype.text;
  Blob.prototype.text = function () { window.__mkpReads++; return text.apply(this, arguments); };
  var buf = Blob.prototype.arrayBuffer;
  Blob.prototype.arrayBuffer = function () { window.__mkpReads++; return buf.apply(this, arguments); };
  return true;
})()
"""


class _Server(harness.Server):
    def __init__(self, project_root, userdata, persona_home):
        super().__init__(project_root)
        self.userdata = userdata
        self.persona_home = persona_home

    def start(self, timeout=180.0):
        env = dict(os.environ, HR_MKB2_USERDATA=self.userdata, HYPERRELAY_PERSONA_HOME=self.persona_home)
        return self._launch("hr-mkb2-srv-", _LAUNCHER, env=env, timeout=timeout)


def _api(world, method, path, body=None):
    """The person's own request to the server (never as the AI)."""
    import urllib.error
    import urllib.request
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(world["server"].url.rstrip("/") + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return json.loads(err.read().decode("utf-8"))


@pytest.fixture(scope="module")
def world():
    tmp = tempfile.mkdtemp(prefix="hr-mkb2-")
    userdata = os.path.join(tmp, "userdata")
    relay = os.path.join(userdata, "relay")
    os.makedirs(relay)
    project = harness.make_project()
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as fh:
        json.dump({"last_project": project}, fh)
    with open(os.path.join(relay, "roster.json"), "w", encoding="utf-8") as fh:
        json.dump({"agents": AGENTS, "active_agent_id": "claude-a"}, fh)
    with open(os.path.join(relay, "prompts.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "prompts": PROMPTS}, fh)
    diary_ok = os.path.join(tmp, "diary-folder")
    os.makedirs(diary_ok)
    persona_home = os.path.join(tmp, "persona-home")   # never the person's own ~/HyperRelay
    # this module's own home, for its server and for the store calls the tests make here
    home_before = os.environ.get("HYPERRELAY_PERSONA_HOME")
    os.environ["HYPERRELAY_PERSONA_HOME"] = persona_home
    srv = _Server(project, userdata, persona_home)
    srv.start()
    try:
        w = {"server": srv, "relay": relay, "tmp": tmp, "diary": diary_ok, "project": project}
        # persona b2: soul and dreams are a persona's files, so Claude has one (Sage);
        # Gemini, GPT and Legacy have none, as a model starts
        made = _api(w, "POST", "/api/persona/personas", {"name": "Sage"})
        assert made.get("ok"), made
        assert _api(w, "POST", "/api/persona/bind", {"agent_id": "claude-a", "persona": made["persona"]["id"]})["ok"]
        yield w
    finally:
        srv.stop()
        if home_before is None:
            os.environ.pop("HYPERRELAY_PERSONA_HOME", None)
        else:
            os.environ["HYPERRELAY_PERSONA_HOME"] = home_before
        harness.cleanup_project(project)
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


# --------------------------------------------------------------------------- helpers

def _js(value):
    return json.dumps(value)


def _theme(browser, scheme):
    browser.send("Emulation.setEmulatedMedia",
                 {"features": [{"name": "prefers-color-scheme", "value": scheme}]})


def _reset(browser):
    """Every profile back to its seed, through the person's own save route."""
    browser.eval("""(async function () {
      var seed = %s;
      for (var i = 0; i < seed.length; i++) {
        await fetch('/api/agents/manage', { method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ action: 'update', agent_id: seed[i].id,
            agent: { parameters: seed[i].parameters } }) });
      }
      return true; })()""" % _js(AGENTS))


def _forget_words(browser, url):
    """A clean tab for each test: the page keeps a persona file's unsaved words for the tab
    (persona fix1 F3), so the words one test left would come back in the next. Leave the
    page first (its pagehide keeps what was pending), then forget them on the same origin."""
    try:
        href = browser.eval("String(location.href || '')")
    except Exception:
        return
    base = url.rstrip("/")
    if not href.startswith(base):
        return
    browser.navigate(base + "/api/config")
    browser.wait_for("location.pathname === '/api/config' && document.readyState === 'complete'", timeout=15)
    browser.eval("sessionStorage.clear()")


def _load(browser, world, size=DESKTOP, scheme="dark"):
    mobile = size[0] <= 600
    _forget_words(browser, world["server"].url)
    _theme(browser, scheme)
    harness.load_at(browser, world["server"].url, size, mobile=mobile)
    browser.wait_for("window.PhoneShell !== undefined && window.MakeupPanel !== undefined", timeout=45)
    browser.wait_for("document.querySelectorAll('.file-explorer [data-path]').length > 0", timeout=45)
    browser.wait_for("Array.isArray(window._cachedAgents) && window._cachedAgents.length >= 4", timeout=30)
    _reset(browser)
    assert browser.eval(SPY) is True
    # a file picker the page opens is held by the test, never shown: the test hands
    # the file over itself (_pick_file), as the picker would
    browser.send("Page.setInterceptFileChooserDialog", {"enabled": True})
    browser.eval("localStorage.setItem('hr-phone-sheet-hint', 'done')")
    return browser


def _new_chat(browser, name):
    browser.eval("window.createNewChat(%s)" % _js(name))
    browser.wait_for("typeof window.currentChat === 'string' && window.currentChat.indexOf(%s) === 0"
                     % _js(name.split(" ")[0]), timeout=15)
    return browser.eval("window.currentChat")


def _pick_agent(browser, agent_id):
    browser.eval("window.switchTarget(%s)" % _js(agent_id))
    browser.wait_for("window.activeAgentId === %s" % _js(agent_id), timeout=10)


def _open_chip(browser, agent_id="claude-a"):
    _pick_agent(browser, agent_id)
    browser.wait_for("(function(){var c=document.getElementById('makeup-chip');"
                     "return c && !c.hidden;})()", timeout=15)
    browser.eval("document.getElementById('makeup-chip').click()")
    browser.wait_for("document.querySelector('#makeup-popover [data-mkp][data-ready=\"1\"]') !== null",
                     timeout=15)


def _who(browser):
    browser.eval("document.querySelector('[data-mkp] [data-mkp-tab=\"who\"]').click()")
    browser.wait_for("document.querySelector('[data-mkp] [data-mkp-pane=\"who\"]:not([hidden]) "
                     "[data-mkp-layer=\"prompt\"]') !== null", timeout=10)


def _q(sel):
    return "document.querySelector(%s)" % _js(sel)


def _text(browser, sel):
    return browser.eval("(function(){var n=%s;return n ? n.textContent.replace(/\\s+/g,' ').trim() : null;})()"
                        % _q(sel))


def _click(browser, sel):
    browser.eval("(function(){var n=%s;if(!n) throw new Error('missing ' + %s);n.click();})()"
                 % (_q(sel), _js(sel)))


def _open_layer(browser, layer):
    sel = '[data-mkp-layer="%s"] [data-mkp-edit]' % layer
    if browser.eval("%s.getAttribute('aria-expanded')" % _q(sel)) != "true":
        _click(browser, sel)
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="%s"] [data-mkp-body]:not([hidden])' % layer),
                     timeout=10)


def _type(browser, sel, value):
    browser.eval("""(function(){var n=%s; n.focus(); n.value=%s;
      n.dispatchEvent(new Event('input', {bubbles: true})); return true;})()""" % (_q(sel), _js(value)))


def _calls(browser, match, method=None):
    calls = browser.eval("window.__mkpCalls") or []
    return [c for c in calls if match in c["url"] and (method is None or c["method"] == method)]


def _agent(browser, agent_id):
    return browser.eval("""(async function(){var r = await fetch('/api/agents?include_disabled=true');
      var d = await r.json(); return (d.agents || []).filter(function(a){return a.id === %s;})[0];})()"""
                        % _js(agent_id))


def _stub(browser, match, status, body, method=None):
    browser.eval("window.__mkpStubs.push({match: %s, status: %d, body: %s, method: %s})"
                 % (_js(match), status, _js(body), _js(method)))


def _pick_file(browser, name, content=None, size=None, mime="text/markdown"):
    """The file the person picked, handed to the import input the way the picker does."""
    browser.eval("""(function(){
      var input = document.querySelector('[data-mkp-import-input]');
      var parts = %s !== null ? [%s] : [new Uint8Array(%s)];
      var f = new File(parts, %s, {type: %s});
      var dt = new DataTransfer(); dt.items.add(f); input.files = dt.files;
      input.dispatchEvent(new Event('change', {bubbles: true})); return true;})()"""
                 % (_js(content), _js(content), _js(size or 0), _js(name), _js(mime)))


# persona b2: soul, dreams, a personality and a role are files; Open puts one in the IDE's
# editor tab, whose save, undo and outside-change bar (#persona-file-bar) are the person's

def _open_part(browser, part):
    """The row's Open: the file in the editor (the panel closes, as the editor takes over)."""
    _click(browser, '[data-pp] [data-pp-part="%s"] [data-pp-open]' % part)
    browser.wait_for("(function(){var t=document.getElementById('active-tab-name');"
                     "return t && /\\.md$/i.test(t.getAttribute('data-full-path') || '');})()", timeout=90)
    return browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')")


def _edit(browser, text):
    """Words typed into the editor (an edit the editor's own undo knows)."""
    browser.eval("""(function(){var e=window.editorInstance, m=e.getModel();
      e.executeEdits('test', [{range: m.getFullModelRange(), text: %s}]); return true;})()""" % _js(text))


def _model_text(browser):
    return browser.eval("window.editorInstance && window.editorInstance.getModel() "
                        "? window.editorInstance.getModel().getValue() : null")


def _bar(browser, kind):
    sel = '#persona-file-bar[data-k="%s"]:not([hidden])' % kind
    browser.wait_for("%s !== null" % _q(sel), timeout=15)
    return _text(browser, sel)


def _choose(browser, sel, value):
    """A pick in a select, as the person's choice fires it (change)."""
    browser.eval("""(function(){var n=%s; n.value=%s;
      n.dispatchEvent(new Event('change', {bubbles: true})); return true;})()""" % (_q(sel), _js(value)))


def _save_editor(browser):
    """The editor's own save (Ctrl+S's handler), for the file in the editor tab."""
    browser.eval("window.saveCurrentFile()")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


# ------------------------------------------------------------------------ the reading

def test_b2_default_reading(world, browser):
    """No make-up: Classic in use (not picked yet), every layer off but the role; a
    preset name the page does not know reads as no pick, never a blank."""
    _load(browser, world)
    _new_chat(browser, "defaults chat")
    _open_chip(browser, "gem-b")
    # persona b2: the tab is Persona; the count is the same layers' (base instructions, role)
    assert _text(browser, '[data-mkp-tab="who"]') == "Persona \u00b7 2 on"
    _who(browser)
    assert _text(browser, '[data-mkp-layer="prompt"] [data-mkp-sub]') == "Classic, not picked yet"
    # Gemini has no persona: soul and dreams are a persona's files, so their rows are absent
    # (the first-visit sentence stands in their place); personality is off
    browser.wait_for("%s !== null" % _q('[data-pp][data-pp-ready="1"] [data-pp-first]'), timeout=15)
    for layer in ("soul", "dreams"):
        assert browser.eval("%s === null" % _q('[data-mkp-layer="%s"]' % layer)), layer
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(
        '[data-mkp-layer="personality"] [data-mkp-switch]')) == "false"
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(
        '[data-mkp-layer="role"] [data-mkp-switch]')) == "true"
    # a newer server's preset name: still a reading, never a blank row
    browser.eval("window.MakeupPanel.close()")
    _stub(browser, "/api/makeup/gem-b/effective", 200, {
        "ok": True, "agent_id": "gem-b", "chat_file": "", "makeup": {},
        "from": {}, "profile": {"prompt": {"mode": "ours", "preset": "turbo"}}, "chat": {},
        "seat": {"on": False, "makeup": {}}, "differs": False, "prompt_missing": ""})
    _open_chip(browser, "gem-b")
    _who(browser)
    assert _text(browser, '[data-mkp-layer="prompt"] [data-mkp-sub]') == "Classic, not picked yet"


def test_b2_tabs_and_count(world, browser):
    """Desktop: two tabs, Model and Persona (N on); the Model tab holds the model rows."""
    _load(browser, world)
    _new_chat(browser, "tabs chat")
    _open_chip(browser, "claude-a")
    # Claude: our prompt + House rules, soul, dreams, role on; personality off -> 4 on
    assert _text(browser, '[data-mkp-tab="who"]') == "Persona \u00b7 4 on"
    assert browser.eval("%s.getAttribute('aria-selected')" % _q('[data-mkp-tab="model"]')) == "true"
    browser.wait_for("%s !== null" % _q('[data-mkp-pane="model"] [data-mkp-model-rows] .mch-row'), timeout=15)
    _who(browser)
    assert browser.eval("%s.hidden" % _q('[data-mkp-pane="model"]')) is True
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s.textContent.indexOf('3 on') !== -1" % _q('[data-mkp-tab="who"]'), timeout=10)


def test_b2_scope_named(world, browser):
    """The scope line names which scope is edited, in every door."""
    _load(browser, world)
    _new_chat(browser, "scope chat")
    _open_chip(browser, "claude-a")
    assert browser.eval("%s.getAttribute('aria-checked')" % _q('[data-mkp-scope-pick="chat"]')) == "true"
    assert _text(browser, "[data-mkp-editing]").startswith("Editing this chat only.")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    browser.wait_for("%s.textContent.indexOf(\"Editing Claude's defaults.\") !== -1" % _q("[data-mkp-editing]"),
                     timeout=10)
    # the popover's head, which never scrolls away, repeats it
    assert _text(browser, "#makeup-popover [data-mkp-head-scope]") == "Editing Claude's defaults"
    _click(browser, '[data-mkp-scope-pick="chat"]')
    browser.wait_for("%s.textContent === 'Editing this chat only'" % _q("#makeup-popover [data-mkp-head-scope]"),
                     timeout=10)
    browser.eval("window.MakeupPanel.close()")
    _open_settings_door(browser, "claude-a")
    assert _text(browser, "[data-card-edit-view=\"claude-a\"] [data-mkp-editing]").startswith(
        "Editing this: Claude's defaults.")


def test_b2_chat_differs_marked(world, browser):
    """A chat that differs from its profile: the dot on the chip and Back to <entry>'s profile."""
    _load(browser, world)
    chat = _new_chat(browser, "differs chat")
    _open_chip(browser, "claude-a")
    assert browser.eval("document.querySelector('#makeup-chip [data-mkp-dot]').hidden") is True
    _who(browser)
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("!document.querySelector('#makeup-chip [data-mkp-dot]').hidden", timeout=10)
    posts = _calls(browser, "/api/chat-model-choice", "POST")
    assert posts and posts[-1]["body"]["chat"] == chat
    assert posts[-1]["body"]["makeup"] == {"soul": {"on": False}}
    assert "seat_makeup" not in posts[-1]["body"]
    assert _text(browser, "[data-mkp-back]") == "Reset to defaults"
    assert _text(browser, "[data-mkp-own-line]") == "This chat has its own settings: persona parts."
    _click(browser, "[data-mkp-back]")
    browser.wait_for("document.querySelector('#makeup-chip [data-mkp-dot]').hidden", timeout=10)
    assert _calls(browser, "/api/chat-model-choice", "POST")[-1]["body"]["makeup"] is None
    assert browser.eval("%s === null" % _q("[data-mkp-back]"))


def test_b2_undo_toast(world, browser):
    """One change, one toast with Undo; Undo restores the value before that change."""
    _load(browser, world)
    _new_chat(browser, "undo chat")
    _open_chip(browser, "claude-a")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _who(browser)
    _click(browser, '[data-mkp-layer="dreams"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    assert _text(browser, "[data-mkp-toast-text]").startswith("Dreams off. Saved to Claude's defaults")
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["dreams"]["on"] is False
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q(
        '[data-mkp-layer="dreams"] [data-mkp-switch]'), timeout=10)
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["dreams"]["on"] is True
    # the profile save kept every other parameter
    assert _agent(browser, "claude-a")["parameters"]["reasoning_effort"] == "medium"


def test_b2_seat_door_writes_seat(world, browser):
    """The seat door writes seat_override and seat_makeup -- never makeup, never the view."""
    _load(browser, world)
    chat = _new_chat(browser, "seat chat")
    _pick_agent(browser, "claude-a")
    browser.eval("window.MakeupPanel.open({door: 'seat', agentId: 'claude-a', chat: %s})" % _js(chat))
    browser.wait_for("%s !== null" % _q('[data-mkp][data-door="seat"][data-ready="1"]'), timeout=15)
    assert _text(browser, "[data-mkp-seat-switch]").startswith("Override for this seat")
    _click(browser, "[data-mkp-seat-switch]")
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q("[data-mkp-seat-switch]"), timeout=10)
    first = _calls(browser, "/api/chat-model-choice", "POST")[-1]["body"]
    assert first["seat_override"] is True and "makeup" not in first
    _who(browser)
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s.getAttribute('aria-checked') === 'false'" % _q(
        '[data-mkp-layer="soul"] [data-mkp-switch]'), timeout=10)
    body = _calls(browser, "/api/chat-model-choice", "POST")[-1]["body"]
    assert body["chat"] == chat and body["agent_id"] == "claude-a"
    assert body["seat_makeup"] == {"soul": {"on": False}}
    assert "makeup" not in body
    for c in _calls(browser, "/api/chat-model-choice", "POST"):
        assert "makeup" not in c["body"], c
    # the profile never moved
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["soul"]["on"] is True


def test_b2_save_failed_kept(world, browser):
    """A save that fails leaves the old value shown and says so."""
    _load(browser, world)
    _new_chat(browser, "failed chat")
    _open_chip(browser, "claude-a")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _who(browser)
    _stub(browser, "/api/agents/manage", 500, {"ok": False, "error": "The disk said no."}, "POST")
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="soul"] [data-mkp-error]'), timeout=10)
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(
        '[data-mkp-layer="soul"] [data-mkp-switch]')) == "true"
    said = _text(browser, '[data-mkp-layer="soul"] [data-mkp-error]')
    assert said.startswith("Soul could not be saved") and "The disk said no." in said
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["soul"]["on"] is True


def test_b2_soul_limits(world, browser):
    """Empty: adds nothing. 20,000 code points: at the limit. Wide characters count once.
    persona b2: the words are edited in the editor (Open); the row keeps the count, and the
    editor's save refuses past the limit, naming it, the words kept and the file untouched."""
    from server.engine_rebuild.makeup.store import read_doc, write_doc
    write_doc(world["relay"], "claude-a", "soul", "")
    _load(browser, world)
    _new_chat(browser, "limits chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    assert "on, but empty, so it adds nothing yet" in _text(browser, '[data-mkp-layer="soul"] [data-mkp-sub]')
    browser.eval("window.MakeupPanel.close()")
    write_doc(world["relay"], "claude-a", "soul", "s" * 20000)
    _open_chip(browser, "claude-a")
    _who(browser)
    assert "20,000 of 20,000 characters: at the limit, so it takes no more" in \
        _text(browser, '[data-mkp-layer="soul"] [data-mkp-sub]')
    path = _open_part(browser, "soul")
    assert path.endswith("SOUL.md") and _model_text(browser) == "s" * 20000
    # 10,001 emoji: 20,002 UTF-16 units, 10,001 characters -- under the limit, saved
    _edit(browser, "\U0001F600" * 10001)
    _save_editor(browser)
    browser.wait_for("document.getElementById('file-modified').classList.contains('hidden')", timeout=10)
    assert read_doc(world["relay"], "claude-a", "soul") == "\U0001F600" * 10001
    # over the limit: refused, naming the limit; the words stay in the editor, the file as it was
    _edit(browser, "x" * 20001)
    _save_editor(browser)
    said = _bar(browser, "refused")
    assert said.startswith("Not saved") and "20,001" in said and "20,000" in said, said
    assert _model_text(browser) == "x" * 20001
    assert read_doc(world["relay"], "claude-a", "soul") == "\U0001F600" * 10001
    # the row says the same count the AI reads
    _open_chip(browser, "claude-a")
    _who(browser)
    assert "10,001 characters" in _text(browser, '[data-mkp-layer="soul"] [data-mkp-sub]')
    browser.eval("window.MakeupPanel.close()")


def test_b2_ai_edit_meanwhile(world, browser):
    """The AI's edit arriving while the person edits offers both, never overwrites; the
    AI's last edit shows with its Undo. persona b2: the person edits in the editor, so the
    offer is the editor's outside-change bar (Reload from disk / Keep these words)."""
    from server.engine_rebuild.makeup.store import read_doc, write_doc
    write_doc(world["relay"], "claude-a", "dreams", "Get faster at tests.")
    _load(browser, world)
    _new_chat(browser, "meanwhile chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_part(browser, "dreams")
    _edit(browser, "My words for its dreams.")
    write_doc(world["relay"], "claude-a", "dreams", "Get faster at tests. And learn the loop.", by_ai=True)
    said = _bar(browser, "changed")
    assert "changed outside" in said.lower(), said
    # nothing overwritten either way: the AI's words on disk, the person's in the editor
    assert read_doc(world["relay"], "claude-a", "dreams") == "Get faster at tests. And learn the loop."
    assert _model_text(browser) == "My words for its dreams."
    _click(browser, "#persona-file-bar [data-pf-reload]")
    browser.wait_for("window.editorInstance.getModel().getValue() === %s"
                     % _js("Get faster at tests. And learn the loop."), timeout=10)
    # the AI's last edit, with its undo, on the Dreams row
    _open_chip(browser, "claude-a")
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-mkp-ai-edit="dreams"]'), timeout=10)
    assert _text(browser, '[data-mkp-ai-edit="dreams"]').startswith("Claude changed its dreams")
    _click(browser, '[data-mkp-ai-edit="dreams"] [data-mkp-ai-undo]')
    browser.wait_for("%s !== null" % _q("[data-mkp-toast]"), timeout=10)
    assert _text(browser, "[data-mkp-toast-text]").startswith("The AI's last edit was undone.")
    assert read_doc(world["relay"], "claude-a", "dreams") == "Get faster at tests."


def test_b2_import_states(world, browser):
    """Cancel adds nothing; not text and 2 MB are refused BEFORE any read; over 50,000
    code points is refused naming the limit; a good file is saved; Re-import replaces."""
    _load(browser, world)
    _new_chat(browser, "import chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_layer(browser, "prompt")
    posts = lambda: len(_calls(browser, "/api/prompts", "POST"))  # noqa: E731
    start = posts()
    browser.eval("document.querySelector('[data-mkp-import-input]').dispatchEvent(new Event('cancel'))")
    browser.wait_for("%s !== null" % _q("[data-mkp-toast]"), timeout=10)
    assert _text(browser, "[data-mkp-toast-text]") == "Nothing was added."
    _pick_file(browser, "team-handbook.pdf", content="%PDF-1.7 not text", mime="application/pdf")
    browser.wait_for("%s !== null" % _q("[data-mkp-import-error]"), timeout=10)
    assert _text(browser, "[data-mkp-import-error]") == (
        "team-handbook.pdf is not a text file, so nothing was saved. Pick a .md or .txt file.")
    assert browser.eval("window.__mkpReads") == 0
    # a PDF renamed .md: its type says it is not text, refused before the read
    _pick_file(browser, "renamed.md", content="%PDF-1.7 not text", mime="application/pdf")
    browser.wait_for("%s.textContent.indexOf('renamed.md') !== -1" % _q("[data-mkp-import-error]"), timeout=10)
    assert _text(browser, "[data-mkp-import-error]").startswith("renamed.md is not a text file")
    assert browser.eval("window.__mkpReads") == 0
    # binary bytes behind a text name and no type: refused after the read, nothing sent
    browser.eval("""(function(){var input=document.querySelector('[data-mkp-import-input]');
      var f=new File([new Uint8Array([0,1,2,255,254,0,7])],'blob.md',{type:''});
      var dt=new DataTransfer();dt.items.add(f);input.files=dt.files;
      input.dispatchEvent(new Event('change',{bubbles:true}));return true;})()""")
    browser.wait_for("%s.textContent.indexOf('blob.md') !== -1" % _q("[data-mkp-import-error]"), timeout=10)
    assert _text(browser, "[data-mkp-import-error]").startswith("blob.md is not a text file")
    assert posts() == start
    browser.eval("window.__mkpReads = 0")
    _pick_file(browser, "chat-export.md", size=2 * 1024 * 1024)
    browser.wait_for("%s.textContent.indexOf('chat-export.md') !== -1" % _q("[data-mkp-import-error]"), timeout=10)
    assert _text(browser, "[data-mkp-import-error]") == (
        "chat-export.md is 2 MB, far more than a prompt can hold, so nothing was saved. "
        "A prompt holds up to 50,000 characters.")
    assert browser.eval("window.__mkpReads") == 0
    _pick_file(browser, "style-guide.md", content="\u00e9" * 50001)
    browser.wait_for("%s.textContent.indexOf('style-guide.md') !== -1" % _q("[data-mkp-import-error]"), timeout=10)
    assert _text(browser, "[data-mkp-import-error]") == (
        "style-guide.md has 50,001 characters and a prompt holds up to 50,000, so nothing was saved. "
        "Shorten it, then add it again.")
    assert posts() == start
    _pick_file(browser, "team-rules.md", content="Be kind. Write tests first.")
    # the library already holds house-rules.md, so wait for THIS file's line
    browser.wait_for("Array.prototype.some.call(document.querySelectorAll('[data-mkp-src]'),"
                     "function(n){return n.textContent.indexOf('team-rules.md') !== -1;})", timeout=10)
    added = _calls(browser, "/api/prompts", "POST")[-1]["body"]["prompt"]
    assert added == {"text": "Be kind. Write tests first.", "source_name": "team-rules.md", "name": "team-rules"}
    pid = browser.eval("(function(){var n=document.querySelectorAll('[data-mkp-src]');"
                       "for(var i=0;i<n.length;i++){if(n[i].textContent.indexOf('team-rules.md')!==-1)"
                       "return n[i].getAttribute('data-mkp-src');}return null;})()")
    assert pid
    assert "Saved in HyperRelay from team-rules.md" in _text(browser, '[data-mkp-src="%s"]' % pid)
    _click(browser, '[data-mkp-reimport="%s"]' % pid)
    _pick_file(browser, "team-rules.md", content="Be kind. Write tests first. Ship small.")
    browser.wait_for("%s.textContent.indexOf('Re-imported team-rules.md') === 0" % _q("[data-mkp-toast-text]"),
                     timeout=10)
    last = _calls(browser, "/api/prompts/%s" % pid, "POST")[-1]["body"]["prompt"]
    assert last == {"text": "Be kind. Write tests first. Ship small.", "source_name": "team-rules.md"}


def test_b2_alone_warning(world, browser):
    """Alone shows the replace warning in the plan's words (plan line 116, which now reads
    "HyperRelay's instructions" to meet the wording register)."""
    _load(browser, world)
    _new_chat(browser, "alone chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_layer(browser, "prompt")
    assert browser.eval("%s === null" % _q("[data-mkp-alone-warn]"))
    _click(browser, '[data-mkp-how="alone"]')
    browser.wait_for("%s !== null" % _q("[data-mkp-alone-warn]"), timeout=10)
    assert _text(browser, "[data-mkp-alone-warn]") == ALONE_WARN
    body = _calls(browser, "/api/chat-model-choice", "POST")[-1]["body"]
    assert body["makeup"]["prompt"]["mode"] == "replace"
    assert body["makeup"]["prompt"]["prompt_id"] == "house"


def test_b2_alone_empty_refused(world, browser):
    """Alone with nothing of theirs is refused in plain words: never an empty prompt by accident."""
    _load(browser, world)
    _new_chat(browser, "empty alone chat")
    _stub(browser, "/api/prompts", 200, {"ok": True, "limit": 50000, "max_prompts": 200, "prompts": [
        {"id": "house", "name": "House rules", "text": "   ", "source_name": "", "saved_at": ""}]}, "GET")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_layer(browser, "prompt")
    before = len(_calls(browser, "/api/chat-model-choice", "POST"))
    _click(browser, '[data-mkp-how="alone"]')
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="prompt"] [data-mkp-error]'), timeout=10)
    assert _text(browser, '[data-mkp-layer="prompt"] [data-mkp-error]') == (
        "House rules is empty, so it cannot run alone: the AI would get no instructions at all. "
        "Add its words first, or pick Off on purpose.")
    assert len(_calls(browser, "/api/chat-model-choice", "POST")) == before


def test_b2_prompt_gone_said(world, browser):
    """A deleted pick shows the PROMPT_GONE sentence once."""
    _load(browser, world)
    _new_chat(browser, "gone chat")
    _open_chip(browser, "gpt-c")
    _who(browser)
    _open_layer(browser, "prompt")
    count = browser.eval("(function(){var t=document.querySelector('[data-mkp]').textContent;"
                         "return t.split(%s).length - 1;})()" % _js(PROMPT_GONE))
    assert count == 1
    assert _text(browser, "[data-mkp-prompt-gone]") == PROMPT_GONE


def test_b2_library_unreadable(world, browser):
    """A 503 from either library shows its plain sentence on that row; the rest is usable.
    persona b2: the personalities come from /api/persona/personalities (the files); the
    row says the route's sentence with Try again, as the old library row did."""
    made = _api(world, "POST", "/api/persona/personalities", {"name": "Steady Voice", "text": "Calm and even."})
    assert made.get("ok") or "taken" in made.get("error", ""), made
    steady = '[data-mkp-layer="personality"] [data-pp-pers] option[value="steady-voice"]'
    _load(browser, world)
    _new_chat(browser, "unreadable chat")
    _stub(browser, "/api/persona/personalities", 503, {"ok": False, "error": LIB_BAD}, "GET")
    _stub(browser, "/api/prompts", 503, {"ok": False, "error": PROMPTS_DAMAGED}, "GET")
    _open_chip(browser, "claude-a")
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-pp][data-pp-ready="1"]'), timeout=15)
    assert _text(browser, '[data-mkp-layer="personality"] [data-mkp-lib-error]') == LIB_BAD
    assert browser.eval("%s !== null" % _q('[data-mkp-layer="personality"] [data-mkp-lib-retry]'))
    assert browser.eval("%s === null" % _q(steady))
    _open_layer(browser, "prompt")
    assert _text(browser, '[data-mkp-layer="prompt"] [data-mkp-lib-error]') == PROMPTS_DAMAGED
    # the rest is usable: the soul switch still saves
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s.getAttribute('aria-checked') === 'false'" % _q(
        '[data-mkp-layer="soul"] [data-mkp-switch]'), timeout=10)
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q(
        '[data-mkp-layer="soul"] [data-mkp-switch]'), timeout=10)
    # Try again reads the library afresh: the sentence goes, the person's personality is there
    browser.eval("window.__mkpStubs = []")
    _click(browser, '[data-mkp-layer="personality"] [data-mkp-lib-retry]')
    browser.wait_for("%s === null" % _q('[data-mkp-layer="personality"] [data-mkp-lib-error]'), timeout=10)
    browser.wait_for("%s !== null" % _q(steady), timeout=10)


def test_b2_unsaved_kept(world, browser):
    """Closing or switching scope with unsaved words asks, names what is unsaved, and
    keeps the words whatever the answer. persona b2: the panel still edits its prompts in
    place (asked as before); the soul's words are in the editor, which keeps them unsaved
    -- its dirty dot on -- when another file is opened, and shows them again on Open."""
    _load(browser, world)
    _new_chat(browser, "unsaved chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_layer(browser, "prompt")
    _click(browser, '[data-mkp-edit-yours="house"]')
    _type(browser, '[data-mkp-editor="yours:house"] [data-mkp-text]', "Words I have not saved.")
    browser.eval("window.MakeupPanel.requestClose()")
    browser.wait_for("%s !== null" % _q("[data-mkp-ask]"), timeout=10)
    assert _text(browser, "[data-mkp-ask] [data-mkp-ask-title]") == "Unsaved words in House rules"
    _click(browser, "[data-mkp-ask-stay]")
    assert browser.eval("%s !== null" % _q("#makeup-popover [data-mkp]"))
    _click(browser, '[data-mkp-scope-pick="profile"]')
    browser.wait_for("%s !== null" % _q("[data-mkp-ask]"), timeout=10)
    assert "switch" in _text(browser, "[data-mkp-ask]")
    _click(browser, "[data-mkp-ask-stay]")
    browser.eval("window.MakeupPanel.requestClose()")
    browser.wait_for("%s !== null" % _q("[data-mkp-ask-keep]"), timeout=10)
    _click(browser, "[data-mkp-ask-keep]")
    browser.wait_for("%s === null" % _q("#makeup-popover [data-mkp]"), timeout=10)
    _open_chip(browser, "claude-a")
    _who(browser)
    assert "Draft, not saved: House rules" in _text(browser, '[data-mkp-layer="prompt"]')
    _open_layer(browser, "prompt")
    _click(browser, '[data-mkp-edit-yours="house"]')
    assert browser.eval("%s.value" % _q('[data-mkp-editor="yours:house"] [data-mkp-text]')) == "Words I have not saved."
    browser.eval("window.MakeupPanel.close()")   # the instant close keeps drafts
    # the soul in the editor: unsaved words survive opening another file, and come back
    _open_chip(browser, "claude-a")
    _who(browser)
    soul = _open_part(browser, "soul")
    _edit(browser, "Soul words I have not saved.")
    browser.wait_for("!document.getElementById('file-modified').classList.contains('hidden')", timeout=10)
    other = browser.eval("(function(){var n=document.querySelector('.file-explorer [data-path$=\"hello_phone.py\"]');"
                         "return n ? n.getAttribute('data-path') : null;})()")
    assert other, "the project's hello_phone.py is in the Files panel"
    _click(browser, '.file-explorer [data-path$="hello_phone.py"]')
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') !== %s" % _js(soul),
                     timeout=20)
    from server.engine_rebuild.makeup.store import read_doc
    assert read_doc(world["relay"], "claude-a", "soul") != "Soul words I have not saved."
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_part(browser, "soul")
    assert _model_text(browser) == "Soul words I have not saved."
    assert not browser.eval("document.getElementById('file-modified').classList.contains('hidden')")


def test_b2_personality_lock(world, browser):
    """The lock: a locked entry cannot be edited or deleted until unlocked. persona b2
    (SUPERVISOR 2026-12-04 00:37): the lock is the file's own front-matter line
    `locked: true`; the row says so, Delete is refused in words, the editor's save of
    changed words is refused, and saving without the line unlocks it."""
    from server.engine_rebuild.persona import places
    folder = os.path.join(str(places.home(world["relay"])), "personalities")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "held-calm.md")
    locked = "---\nname: Held Calm\nlocked: true\n---\n\nSlow and kind.\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(locked)
    _load(browser, world)
    _new_chat(browser, "lock chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-pp-pers] option[value="held-calm"]'), timeout=15)
    _choose(browser, '[data-mkp-layer="personality"] [data-pp-pers]', "held-calm")
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="personality"] [data-pp-locked]'), timeout=10)
    assert "Locked" in _text(browser, '[data-mkp-layer="personality"] [data-pp-locked]')
    # Delete: asked, then refused in words; the file stays
    _click(browser, '[data-pp-pers-delete="held-calm"]')
    _click(browser, '[data-mkp-layer="personality"] [data-mkp-confirm-yes]')
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="personality"] [data-mkp-error]'), timeout=10)
    assert "is locked" in _text(browser, '[data-mkp-layer="personality"] [data-mkp-error]')
    assert _read(path) == locked
    # the editor: changed words are refused while locked, the words kept
    _open_part(browser, "personality")
    _edit(browser, locked.replace("Slow", "Fast"))
    _save_editor(browser)
    assert "locked" in _bar(browser, "refused")
    assert _read(path) == locked and "Fast and kind." in _model_text(browser)
    # unlocked: the line removed and saved
    _edit(browser, "---\nname: Held Calm\n---\n\nSlow and kind.\n")
    _click(browser, "#persona-file-bar [data-pf-retry]")
    browser.wait_for("%s === null" % _q('#persona-file-bar[data-k="refused"]:not([hidden])'), timeout=10)
    assert "locked" not in _read(path)
    _open_chip(browser, "claude-a")
    _who(browser)
    assert browser.eval("%s === null" % _q('[data-mkp-layer="personality"] [data-pp-locked]'))


def test_b2_role_and_diary(world, browser):
    """Role: switch, current role, Manage roles. Diary: off by default; a folder the
    server refuses is said; a good folder switches it on. persona b2: the Role row is a
    pick ("the job it does") with Manage roles beside it; the Diary row keeps its folder."""
    _load(browser, world)
    _new_chat(browser, "diary chat")
    _open_chip(browser, "claude-a")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-pp][data-pp-ready="1"] [data-mkp-layer="role"]'), timeout=15)
    assert "On" in _text(browser, '[data-mkp-layer="role"] [data-mkp-sub]')
    assert browser.eval("%s !== null" % _q('[data-mkp-layer="role"] [data-pp-role]'))
    assert browser.eval("%s !== null" % _q('[data-mkp-layer="role"] [data-mkp-manage-roles]'))
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(
        '[data-mkp-layer="diary"] [data-mkp-switch]')) == "false"
    _open_layer(browser, "diary")
    _type(browser, "[data-mkp-diary-folder]", "relative/folder")
    _click(browser, "[data-mkp-diary-save]")
    browser.wait_for("%s !== null" % _q('[data-mkp-layer="diary"] [data-mkp-error]'), timeout=10)
    _type(browser, "[data-mkp-diary-folder]", world["diary"])
    _click(browser, "[data-mkp-diary-save]")
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q(
        '[data-mkp-layer="diary"] [data-mkp-switch]'), timeout=10)
    body = _calls(browser, "/api/makeup/diary", "POST")[-1]["body"]
    assert body["agent_id"] == "claude-a" and body["on"] is True
    # Manage roles closes the panel and opens the Roles library where it already lives
    _click(browser, '[data-mkp-layer="role"] [data-mkp-manage-roles]')
    browser.wait_for("document.querySelector('#makeup-popover [data-mkp]') === null", timeout=10)
    browser.wait_for("document.querySelector('[data-setting-id=\"behaviour.roles\"]') !== null", timeout=15)
    browser.eval("window.settingsModal.close && window.settingsModal.close()")


def _open_settings_door(browser, agent_id):
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelector('[data-card-edit-view=%s]') !== null" % _js(agent_id), timeout=20)
    browser.eval("window.MakeupPanel.openSettingsDoor(%s)" % _js(agent_id))
    browser.wait_for("document.querySelector('[data-card-edit-view=%s][open] [data-mkp][data-ready=\"1\"]') "
                     "!== null" % _js(agent_id), timeout=15)


def test_b2_settings_door(world, browser):
    """Settings > Your models > Edit: the same component, the profile's scope, the same tabs."""
    _load(browser, world)
    _open_settings_door(browser, "claude-a")
    view = '[data-card-edit-view="claude-a"]'
    assert browser.eval("%s.getAttribute('data-door')" % _q(view + " [data-mkp]")) == "settings"
    assert browser.eval("%s !== null" % _q(view + ' [data-mkp-pane="model"] [data-edit-model-field]'))
    # the tab's words sit on one line (a wrapped "Persona / 5 on" reads as two controls)
    assert browser.eval("(function(){var r=document.createRange();r.selectNodeContents(%s);"
                        "return r.getClientRects().length;})()" % _q(view + ' [data-mkp-tab="who"]')) == 1
    _click(browser, view + ' [data-mkp-tab="who"]')
    browser.wait_for("%s !== null" % _q(view + ' [data-mkp-pane="who"]:not([hidden]) [data-mkp-layer="soul"]'),
                     timeout=10)
    assert browser.eval("%s.hidden" % _q(view + " [data-edit-save]")) is True
    _click(browser, view + ' [data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["soul"]["on"] is False
    assert not _calls(browser, "/api/chat-model-choice", "POST")


def test_b2_old_editors_point(world, browser):
    """The old Soul and Dreams editors and the Custom instructions knob are gone; each
    leaves a pointer to where the person now looks, and nothing saved is lost."""
    _load(browser, world)
    # fix-1: the project's saved notes keep their editor (renderSoulEditor, restored);
    # the old Dreams editor stays retired
    assert browser.eval("typeof window.renderSoulEditor") == "function"
    assert browser.eval("typeof window.renderDreamsEditor") == "undefined"
    ids = browser.eval("window.RosterKnobs.ROSTER_KNOBS.map(function(k){return k.id;})")
    assert "system_prompt" not in ids
    # the old dreams file lives in the person's home: the test never reads or makes it
    _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
    for kind in ("soul", "dreams"):
        said = browser.eval("""(function(){var c=document.createElement('div');
          window.renderLegacySoulSection && %s; return c.textContent;})()""" % (
            "window.renderLegacySoulSection(c)" if kind == "soul" else "window.renderIdentityDreamsSection(c)"))
        assert "Persona" in said, said
        # said truly per kind: the saved notes are still read; the old dreams file is kept, not read
        assert ("read before every reply" in said) if kind == "soul" else ("no longer read" in said), said
    _open_settings_door(browser, "legacy-d")
    view = '[data-card-edit-view="legacy-d"]'
    assert "Custom instructions moved" in _text(browser, view + " [data-mkp-moved]")
    # the old words still run, and the panel shows them as kept
    _click(browser, view + ' [data-mkp-tab="who"]')
    browser.wait_for("%s !== null" % _q(view + ' [data-mkp-layer="prompt"]'), timeout=10)
    _open_layer(browser, "prompt")
    assert "Always answer in French." in _text(browser, view + " [data-mkp-legacy]")


def test_b2_phone_layout(world, browser):
    """390 x 844: one-open accordion, one close, the title names what is open, no sideways
    page scroll, 44 px targets, a long prompt scrolls inside its editor, and the keyboard
    up keeps the editor's Save visible."""
    _load(browser, world, PHONE)
    _new_chat(browser, "phone chat")
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    browser.wait_for("document.querySelector('#hr-sheet-body [data-mkp][data-ready=\"1\"]') !== null", timeout=20)
    assert _text(browser, "#hr-sheet-title") == "Model"
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q('[data-mkp-acc="model"]')) == "true"
    _click(browser, '[data-mkp-acc="who"]')
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % _q('[data-mkp-acc="who"]'), timeout=10)
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q('[data-mkp-acc="model"]')) == "false"
    assert browser.eval("getComputedStyle(document.getElementById('hr-model-sheet')).display") == "none"
    assert _text(browser, "#hr-sheet-title") == "Persona"
    _open_layer(browser, "prompt")
    assert _text(browser, "#hr-sheet-title") == "Persona: Base instructions"
    # one close: the sheet's own X, no second Close button in the sheet
    closes = browser.eval("""(function(){var n=document.querySelectorAll('#hr-phone-sheet button');var c=0;
      for(var i=0;i<n.length;i++){var t=(n[i].textContent||'').trim();var l=n[i].getAttribute('aria-label')||'';
      if((t==='Close'||/^Close\\b/.test(l)) && n[i].offsetParent!==null) c++;}return c;})()""")
    assert closes == 1
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    small = browser.eval("""(function(){var out=[];document.querySelectorAll('#hr-sheet-body [data-mkp] button,'
      + '#hr-sheet-body [data-mkp] [role=switch]').forEach(function(b){if(b.offsetParent===null) return;
      var r=b.getBoundingClientRect(); if(r.height<44) out.push((b.textContent||b.getAttribute('aria-label')||'').trim()
      + ' ' + Math.round(r.height));});return out;})()""")
    assert small == []
    # a long prompt scrolls inside its editor, never the page sideways
    _click(browser, '[data-mkp-edit-yours="house"]')
    browser.wait_for("%s !== null" % _q('[data-mkp-editor="yours:house"] [data-mkp-text]'), timeout=10)
    _type(browser, '[data-mkp-editor="yours:house"] [data-mkp-text]', "w" * 6000)
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert browser.eval("(function(){var t=%s;return t.scrollHeight > t.clientHeight;})()"
                        % _q('[data-mkp-editor="yours:house"] [data-mkp-text]'))
    # the keyboard up: the visible screen shrinks; the editor and its Save stay in view
    browser.set_viewport(390, 420, mobile=True)
    browser.wait_for("window.innerHeight < 500", timeout=10)
    browser.eval("%s.focus()" % _q('[data-mkp-editor="yours:house"] [data-mkp-text]'))
    browser.wait_for("""(function(){var b=%s;if(!b) return false;var r=b.getBoundingClientRect();
      return r.top >= 0 && r.bottom <= window.innerHeight;})()""" % _q('[data-mkp-editor="yours:house"] [data-mkp-save]'),
                     timeout=10)
    browser.set_viewport(*PHONE, mobile=True)


# ------------------------------------------------------------- fix-1 (the review round)
# Plan "Part b2 fix-1" and its Inputs table: every test it names is below.

def _wait_ms(browser, ms):
    browser.eval("new Promise(function(r){setTimeout(function(){r(true);}, %d);})" % ms)


def _lib(browser):
    return browser.eval("""(async function(){var r = await fetch('/api/personalities');
      var d = await r.json(); return d.personalities || [];})()""")


def _prompts(browser):
    return browser.eval("""(async function(){var r = await fetch('/api/prompts');
      var d = await r.json(); return d.prompts || [];})()""")


def _undo(browser):
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")


def _toast_spy(browser):
    browser.eval("""(function(){ if (window.__toasts) { window.__toasts = []; return true; }
      window.__toasts = []; var t = window.showToast;
      window.showToast = function (m) { window.__toasts.push(String(m)); return t.apply(this, arguments); };
      return true; })()""")


def _write_soul(world, facts):
    from server.engine.storage_paths import soul_write_path
    path = soul_write_path(world["project"])
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "w", encoding="utf-8") as fh:
        json.dump({"version": "1.0", "project": {"name": "Test project", "type": "", "primary_language": ""},
                   "facts": list(facts), "do_not_repeat": [], "preferences": {}}, fh)
    return str(path)


SAVED_NOTES_ROW = '[data-setting-id="advanced.soul"]'
OLD_DREAMS_ROW = '[data-setting-id="advanced.dreams"]'


def _open_setting(browser, setting_id):
    browser.eval("window.settingsModal.open({section: 'agent-identity', settingId: %s})" % _js(setting_id))
    browser.wait_for("%s !== null" % _q('[data-setting-id="%s"]' % setting_id), timeout=20)


def _open_phone_setting(browser, section, setting_id):
    """The phone's Settings: the bar's Settings sheet, then the section, as a tap does."""
    browser.eval("document.getElementById('hr-bar-settings').click()")
    browser.wait_for("document.querySelector('#hr-sheet-body') !== null && window.SettingsPhoneSheet !== undefined",
                     timeout=15)
    browser.eval("window.SettingsPhoneSheet.showLevelB(%s)" % _js(section))
    browser.wait_for("%s !== null" % _q('#hr-sheet-body [data-setting-id="%s"]' % setting_id), timeout=20)
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q('#hr-sheet-body [data-setting-id="%s"]' % setting_id))


def _render_dreams(browser):
    """The dreams pointer drawn into a host of its own, for the states that need a re-read."""
    browser.eval("""(function(){var c=document.getElementById('t-dreams');
      if (!c) { c = document.createElement('div'); c.id = 't-dreams'; document.body.appendChild(c); }
      window.renderIdentityDreamsSection(c); return true;})()""")


def test_b2f_only_404_is_removed(world, browser):
    """Only a 404 says the model was removed; a 500 says it could not be read just now."""
    _load(browser, world)
    _new_chat(browser, "removed chat")
    _stub(browser, "/api/makeup/claude-a/effective", 404,
          {"ok": False, "error": "There is no profile with the id 'claude-a'."}, "GET")
    _open_chip(browser, "claude-a")
    assert "was removed from Your models" in _text(browser, "#makeup-popover [data-mkp]")
    browser.eval("window.MakeupPanel.close()")
    browser.eval("window.__mkpStubs = []")
    _stub(browser, "/api/makeup/claude-a/effective", 500, {"ok": False, "error": "Something broke."}, "GET")
    _open_chip(browser, "claude-a")
    said = _text(browser, "#makeup-popover [data-mkp]")
    assert "removed" not in said, said
    assert "could not be read just now" in _text(browser, "[data-mkp-read-error]")


def test_b2f_read_failed_retry(world, browser):
    """A failed read says so with Try again; a good read clears it; reopening the Settings
    door after a failed open reads again and never says "removed"."""
    _load(browser, world)
    _new_chat(browser, "retry chat")
    _stub(browser, "/api/makeup/claude-a/effective", 503, {"ok": False, "error": "Busy."}, "GET")
    _open_chip(browser, "claude-a")
    assert _text(browser, "[data-mkp-read-error]").startswith("Claude's make-up could not be read just now")
    assert browser.eval("%s === null" % _q('[data-mkp-layer="soul"]'))
    browser.eval("window.__mkpStubs = []")
    _click(browser, "[data-mkp-read-retry]")
    browser.wait_for("%s === null" % _q("[data-mkp-read-error]"), timeout=10)
    # a good read shows the count again (its number is whatever earlier tests left on)
    assert re.match(r"^Persona · \d on$", _text(browser, '[data-mkp-tab="who"]'))
    browser.eval("window.MakeupPanel.close()")
    _stub(browser, "/api/makeup/claude-a/effective", 500, {"ok": False, "error": "Something broke."}, "GET")
    _open_settings_door(browser, "claude-a")
    view = '[data-card-edit-view="claude-a"]'
    assert browser.eval("%s !== null" % _q(view + " [data-mkp-read-error]"))
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    browser.eval("window.__mkpStubs = []")
    _open_settings_door(browser, "claude-a")
    browser.wait_for("%s === null" % _q(view + " [data-mkp-read-error]"), timeout=10)
    assert "removed" not in _text(browser, view + " [data-mkp]")
    _click(browser, view + ' [data-mkp-tab="who"]')
    browser.wait_for("%s !== null" % _q(view + ' [data-mkp-layer="soul"]'), timeout=10)
    browser.eval("window.settingsModal.close && window.settingsModal.close()")


def test_b2f_doc_read_failed(world, browser):
    """A failed soul read never says "empty": it names what could not be read, offers Try
    again, and opens no editor over words it has not read. persona b2: the row says it
    with Try again; Open reads the file afresh, and a failed read opens nothing."""
    from server.engine_rebuild.makeup.store import write_doc
    write_doc(world["relay"], "claude-a", "soul", "I am Claude.")
    _load(browser, world)
    _toast_spy(browser)
    _new_chat(browser, "doc fail chat")
    _stub(browser, "/doc/soul", 500, {"ok": False, "error": "Something broke."}, "GET")
    _open_chip(browser, "claude-a")
    _who(browser)
    sub = _text(browser, '[data-mkp-layer="soul"] [data-mkp-sub]')
    assert "Its soul could not be read just now" in sub and "empty" not in sub, sub
    assert browser.eval("%s !== null" % _q('[data-mkp-doc-retry="soul"]'))
    # Open over a read that fails: nothing opens in the editor, and it says so
    _stub(browser, "/api/persona/file", 500, {"ok": False, "error": "The file could not be read just now."}, "GET")
    _click(browser, '[data-pp] [data-pp-part="soul"] [data-pp-open]')
    browser.wait_for("window.__toasts.some(function(t){return t.indexOf('could not be read just now') !== -1;})",
                     timeout=15)
    assert not browser.eval("/SOUL\\.md$/i.test(document.getElementById('active-tab-name')"
                            ".getAttribute('data-full-path') || '')")
    # Try again: the count is back, and Open shows the words
    browser.eval("window.__mkpStubs = []")
    _click(browser, '[data-mkp-doc-retry="soul"]')
    browser.wait_for("%s.textContent.indexOf('12 characters') !== -1" % _q('[data-mkp-layer="soul"] [data-mkp-sub]'),
                     timeout=10)
    assert browser.eval("%s === null" % _q('[data-mkp-doc-retry="soul"]'))
    _open_part(browser, "soul")
    assert _model_text(browser) == "I am Claude."


def test_b2f_saved_notes_editor(world, browser):
    """The project's saved notes keep their editor, in the row the soul pointer held,
    called Saved notes, with one line saying a model's soul moved and a button to it."""
    _write_soul(world, [])
    _load(browser, world)
    _toast_spy(browser)
    _open_setting(browser, "advanced.soul")
    row = SAVED_NOTES_ROW
    assert "Saved notes" in _text(browser, row)
    moved = _text(browser, row + " [data-saved-notes-moved]")
    assert "Persona" in moved and "soul" in moved, moved
    browser.wait_for("%s !== null" % _q(row + " #soul-new-fact"), timeout=15)
    assert "0 items" in _text(browser, row + " [data-saved-notes-editor]")
    # the person adds a note: saved to the file, shown in place, the line on top kept
    _type(browser, row + " #soul-new-fact", "Deploys on Fridays")
    browser.eval("window.soulAddFact()")
    browser.wait_for("%s.textContent.indexOf('Deploys on Fridays') !== -1" % _q(row + " [data-saved-notes-editor]"),
                     timeout=10)
    assert browser.eval("%s !== null" % _q(row + " [data-saved-notes-moved]"))
    from server.engine.storage_paths import soul_write_path
    with open(str(soul_write_path(world["project"])), encoding="utf-8") as fh:
        assert "Deploys on Fridays" in json.load(fh)["facts"]
    # a failed save keeps the words in the box and says so
    _stub(browser, "/api/soul", 500, {"ok": False, "error": "The disk said no."}, "POST")
    _type(browser, row + " #soul-new-fact", "Second note")
    browser.eval("window.soulAddFact()")
    browser.wait_for("window.__toasts.some(function(t){return t.indexOf('The disk said no.') !== -1;})", timeout=10)
    assert browser.eval("%s.value" % _q(row + " #soul-new-fact")) == "Second note"
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    # the AI wrote meanwhile: the next open shows it
    _write_soul(world, ["Deploys on Fridays", "Uses PostgreSQL"])
    browser.eval("window.__mkpStubs = []")
    _open_setting(browser, "advanced.soul")
    browser.wait_for("%s !== null && %s.textContent.indexOf('Uses PostgreSQL') !== -1"
                     % (_q(row + " [data-saved-notes-editor]"), _q(row + " [data-saved-notes-editor]")), timeout=15)
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    # an unreadable file: the route's sentence
    _stub(browser, "/api/soul", 500, {"ok": False, "error": "soul.json could not be read."}, "GET")
    _open_setting(browser, "advanced.soul")
    browser.wait_for("%s !== null && %s.textContent.indexOf('soul.json could not be read.') !== -1"
                     % (_q(row + " [data-saved-notes-editor]"), _q(row + " [data-saved-notes-editor]")), timeout=15)
    # the button opens Persona: Settings mounts once and one Edit dialog opens (no
    # dialog flashed open in a copy of the roster a re-mount then replaces)
    browser.eval("window.__mkpStubs = []")
    browser.eval("""(function(){ window.__opens = 0; window.__shows = 0;
      if (!window.__openSpy) { window.__openSpy = true; var o = window.settingsModal.open;
        window.settingsModal.open = function () { window.__opens++; return o.apply(this, arguments); };
        var s = HTMLDialogElement.prototype.showModal;
        HTMLDialogElement.prototype.showModal = function () {
          if (this.hasAttribute('data-card-edit-view')) window.__shows++; return s.apply(this, arguments); };
        // Settings' own reads are slower than the models list here, as on a busy disk
        var f = window.fetch;
        window.fetch = function (u) { var p = f.apply(this, arguments);
          return String(u).indexOf('/api/config') === 0
            ? p.then(function (r) { return new Promise(function (ok) { setTimeout(function () { ok(r); }, 1200); }); }) : p; }; }
      return true; })()""")
    _click(browser, row + " [data-saved-notes-open]")
    browser.wait_for("document.querySelector('[data-card-edit-view][open] [data-mkp][data-ready=\"1\"] "
                     "[data-mkp-pane=\"who\"]:not([hidden]) [data-mkp-layer=\"soul\"]') !== null", timeout=20)
    _wait_ms(browser, 500)
    assert browser.eval("[window.__opens, window.__shows]") == [1, 1]
    browser.eval("window.settingsModal.close && window.settingsModal.close()")


def test_b2f_saved_notes_host_gone(world, browser):
    """A note saved while its editor's host left the page (Settings closed or re-mounted
    mid-save) is kept and ends cleanly: no endless re-render search, no thrown error."""
    _write_soul(world, [])
    _load(browser, world)
    said = browser.eval("""(async function(){
      var host = document.createElement('div'); document.body.appendChild(host);
      await window.renderSoulEditor(host);
      var input = document.getElementById('soul-new-fact'); input.value = 'Saved while away';
      var p = window.soulAddFact(); host.remove();
      try { await p; return 'ok'; } catch (e) { return String(e && e.name) + ': ' + String(e && e.message); }
    })()""")
    assert said == "ok", said
    from server.engine.storage_paths import soul_write_path
    with open(str(soul_write_path(world["project"])), encoding="utf-8") as fh:
        assert "Saved while away" in json.load(fh)["facts"]


def test_b2f_saved_notes_phone(world, browser):
    """390 px: many notes scroll inside the editor, never the page sideways."""
    _write_soul(world, ["Note number %d, a fact the AI keeps about this project." % i for i in range(60)])
    _load(browser, world, PHONE)
    _new_chat(browser, "notes phone chat")
    _pick_agent(browser, "claude-a")
    _open_phone_setting(browser, "agent-identity", "advanced.soul")
    row = "#hr-sheet-body " + SAVED_NOTES_ROW
    browser.wait_for("%s !== null" % _q(row + " #soul-new-fact"), timeout=20)
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert browser.eval("""(function(){var n=document.querySelectorAll(%s);
      for (var i=0;i<n.length;i++){var s=getComputedStyle(n[i]);
        if ((s.overflowY==='auto'||s.overflowY==='scroll') && n[i].scrollHeight > n[i].clientHeight) return true;}
      return false;})()""" % _js(row + " [data-saved-notes-editor] *"))
    # the row's button is a 44 px target, and on the phone it opens Persona in the Model
    # sheet (the phone's own door), never the desktop Settings squeezed to 390 px
    assert browser.eval("%s.getBoundingClientRect().height" % _q(row + " [data-saved-notes-open]")) >= 44
    _click(browser, row + " [data-saved-notes-open]")
    browser.wait_for("document.querySelector('#hr-sheet-body [data-mkp][data-ready=\"1\"]') !== null && "
                     "%s.getAttribute('aria-expanded') === 'true' && %s !== null"
                     % (_q('[data-mkp-acc="who"]'), _q('#hr-sheet-body [data-mkp-layer="soul"]')), timeout=20)
    assert browser.eval("document.getElementById('settings-modal').classList.contains('hidden')")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def test_b2f_old_dreams_phone(world, browser):
    """390 px, the phone's Settings sheet: the old dreams pointer has no sideways page
    scroll, its text scrolls inside it, and its controls are 44 px targets."""
    _load(browser, world, PHONE)
    _stub(browser, "/api/dreams", 200, dict(OLD_DREAMS, dreams_markdown="# Dreams\n\n" + "A long hope. " * 400),
          "GET")
    _open_phone_setting(browser, "agent-identity", "advanced.dreams")
    row = "#hr-sheet-body " + OLD_DREAMS_ROW
    browser.wait_for("%s !== null && %s !== null" % (_q(row + " [data-old-dreams-text]"),
                                                     _q(row + " [data-old-dreams-copy]")), timeout=20)
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q(row + " [data-old-dreams-copy]"))
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert browser.eval("(function(){var t=%s;return t.scrollHeight > t.clientHeight;})()"
                        % _q(row + " [data-old-dreams-text]"))
    small = browser.eval("""(function(){var out=[];document.querySelectorAll(%s).forEach(function(b){
      if(b.offsetParent===null) return; var r=b.getBoundingClientRect();
      if(r.height<44) out.push((b.textContent||b.tagName).trim().slice(0,30)+' '+Math.round(r.height));});
      return out;})()""" % _js(row + " button, " + row + " select"))
    assert small == [], small
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def test_b2f_old_dreams_shown(world, browser):
    """The old dreams file is shown read-only, at its true place; no file and an
    unreadable file are each said; long text scrolls inside the pointer."""
    _load(browser, world)
    _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
    _open_setting(browser, "advanced.dreams")
    row = OLD_DREAMS_ROW
    browser.wait_for("%s !== null" % _q(row + " [data-old-dreams-text]"), timeout=15)
    assert "Ship the phone app." in _text(browser, row + " [data-old-dreams-text]")
    assert browser.eval("%s.tagName" % _q(row + " [data-old-dreams-text]")) == "PRE"
    kept = _text(browser, row + ' [data-makeup-moved-kept="dreams"]')
    assert "your home folder" in kept and OLD_DREAMS_PATH in kept and "this project" not in kept, kept
    assert "no longer read" in kept
    assert browser.eval("getComputedStyle(%s).overflowY" % _q(row + " [data-old-dreams-text]")) in ("auto", "scroll")
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    # no file (an empty one): said, and nothing to copy
    browser.eval("window.__mkpStubs = []")
    _stub(browser, "/api/dreams", 200, dict(OLD_DREAMS, dreams_markdown="  \n"), "GET")
    _render_dreams(browser)
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-none]"), timeout=10)
    assert "no words in the old dreams file" in _text(browser, "#t-dreams [data-old-dreams-none]")
    assert browser.eval("%s === null" % _q("#t-dreams [data-old-dreams-copy]"))
    # unreadable: said, with Try again
    browser.eval("window.__mkpStubs = []")
    _stub(browser, "/api/dreams", 500, {"ok": False, "error": "DREAMS.md could not be read."}, "GET")
    _render_dreams(browser)
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-error]"), timeout=10)
    assert _text(browser, "#t-dreams [data-old-dreams-error]").startswith(
        "The old dreams file could not be read just now")
    browser.eval("window.__mkpStubs = []")
    _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
    _click(browser, "#t-dreams [data-old-dreams-retry]")
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-text]"), timeout=10)
    browser.eval("document.getElementById('t-dreams').remove()")


def test_b2f_old_dreams_copy(world, browser):
    """Copy into a model's Dreams: straight in when empty; asks before replacing words
    already there (Replace, Add below, Cancel); a failed copy changes nothing and says so."""
    from server.engine_rebuild.makeup.store import read_doc, write_doc
    write_doc(world["relay"], "claude-a", "dreams", "")
    _load(browser, world)
    _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
    _render_dreams(browser)
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-copy]"), timeout=10)
    browser.wait_for("%s.querySelector('option[value=\"claude-a\"]') !== null" % _q("#t-dreams [data-old-dreams-model]"),
                     timeout=10)
    browser.eval("%s.value = 'claude-a'" % _q("#t-dreams [data-old-dreams-model]"))

    def copy():
        browser.eval("(function(){var s=%s; if (s) s.textContent=''; return true;})()" % _q("#t-dreams [data-old-dreams-said]"))
        _click(browser, "#t-dreams [data-old-dreams-copy]")

    copy()
    browser.wait_for("%s.textContent.indexOf('Copied into') === 0" % _q("#t-dreams [data-old-dreams-said]"), timeout=10)
    assert read_doc(world["relay"], "claude-a", "dreams").strip() == OLD_DREAMS["dreams_markdown"].strip()
    # words already there: asked first, nothing written until the answer
    write_doc(world["relay"], "claude-a", "dreams", "Keep these words.")
    copy()
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-ask]"), timeout=10)
    assert "already has words" in _text(browser, "#t-dreams [data-old-dreams-ask]")
    assert read_doc(world["relay"], "claude-a", "dreams") == "Keep these words."
    _click(browser, "#t-dreams [data-old-dreams-cancel]")
    assert read_doc(world["relay"], "claude-a", "dreams") == "Keep these words."
    copy()
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-add]"), timeout=10)
    _click(browser, "#t-dreams [data-old-dreams-add]")
    browser.wait_for("%s.textContent.indexOf('Copied into') === 0" % _q("#t-dreams [data-old-dreams-said]"), timeout=10)
    both = read_doc(world["relay"], "claude-a", "dreams")
    assert both.startswith("Keep these words.") and "Ship the phone app." in both
    copy()
    browser.wait_for("%s !== null" % _q("#t-dreams [data-old-dreams-replace]"), timeout=10)
    _click(browser, "#t-dreams [data-old-dreams-replace]")
    browser.wait_for("%s.textContent.indexOf('Copied into') === 0" % _q("#t-dreams [data-old-dreams-said]"), timeout=10)
    assert "Keep these words." not in read_doc(world["relay"], "claude-a", "dreams")
    # a failed copy: nothing changes, and it says so
    write_doc(world["relay"], "claude-a", "dreams", "Stay as you are.")
    _stub(browser, "/doc/dreams", 500, {"ok": False, "error": "The disk said no."}, "POST")
    copy()
    _click_when(browser, "#t-dreams [data-old-dreams-replace]")
    browser.wait_for("%s.textContent.indexOf('Nothing was copied') === 0" % _q("#t-dreams [data-old-dreams-said]"),
                     timeout=10)
    assert "The disk said no." in _text(browser, "#t-dreams [data-old-dreams-said]")
    assert read_doc(world["relay"], "claude-a", "dreams") == "Stay as you are."
    browser.eval("document.getElementById('t-dreams').remove()")


def _click_when(browser, sel):
    browser.wait_for("%s !== null" % _q(sel), timeout=10)
    _click(browser, sel)


def test_b2f_undo_keeps_ai_edit(world, browser):
    """Undo of a soul or dreams save restores the words before it -- unless the AI changed
    them meanwhile: then both are offered, as Save does, and nothing is overwritten.
    persona b2: the undo is the editor's own (Ctrl+Z, then save); the offer is its
    outside-change bar, and Keep these words is the person's choice to write over."""
    from server.engine_rebuild.makeup.store import read_doc, write_doc
    write_doc(world["relay"], "claude-a", "dreams", "Before.")
    _load(browser, world)
    _new_chat(browser, "undo doc chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_part(browser, "dreams")
    clean = "document.getElementById('file-modified').classList.contains('hidden')"
    _edit(browser, "Mine now.")
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    assert read_doc(world["relay"], "claude-a", "dreams") == "Mine now."
    browser.eval("window.editorInstance.trigger('keyboard', 'undo', null)")
    assert _model_text(browser) == "Before."
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    assert read_doc(world["relay"], "claude-a", "dreams") == "Before."
    # again, and this time the AI writes after the undo, before its save
    _edit(browser, "Mine now.")
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    browser.eval("window.editorInstance.trigger('keyboard', 'undo', null)")
    assert _model_text(browser) == "Before."
    write_doc(world["relay"], "claude-a", "dreams", "Mine now. And the AI added this.", by_ai=True)
    _save_editor(browser)
    said = _bar(browser, "changed")
    assert "changed outside" in said.lower(), said
    assert read_doc(world["relay"], "claude-a", "dreams") == "Mine now. And the AI added this."
    assert _model_text(browser) == "Before."
    # Keep these words: the person chose; the next save writes them
    _click(browser, "#persona-file-bar [data-pf-keep]")
    _save_editor(browser)
    browser.wait_for("%s === null" % _q('#persona-file-bar[data-k="changed"]:not([hidden])'), timeout=10)
    browser.wait_for(clean, timeout=10)
    assert read_doc(world["relay"], "claude-a", "dreams") == "Before."


def test_b2f_undo_everywhere(world, browser):
    """Personality add, edit and delete, and saving one's own prompt, each undo; each
    toast names what it undoes. persona b2: a personality is a file -- New personality
    makes it and opens it in the editor, the editor's own undo takes an edit back, and
    the row's Delete goes to the trash with an Undo toast that brings it back."""
    from server.engine_rebuild.persona import places
    _load(browser, world)
    _new_chat(browser, "undo all chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-pp][data-pp-ready="1"] [data-pp-pers-new]'), timeout=15)
    # add: made, picked, and open in the editor
    _click(browser, "[data-pp-pers-new]")
    _type(browser, "[data-pp-entry-name]", "Calm Coach")
    _click(browser, "[data-pp-entry-create]")
    browser.wait_for("(document.getElementById('active-tab-name').getAttribute('data-full-path') || '')"
                     ".indexOf('calm-coach.md') !== -1", timeout=20)
    path = os.path.join(str(places.home(world["relay"])), "personalities", "calm-coach.md")
    assert os.path.isfile(path)
    # edit, then the editor's undo, saved: the file as it was
    clean = "document.getElementById('file-modified').classList.contains('hidden')"
    first = _model_text(browser)
    _edit(browser, first + "Speak calmly and briefly.\n")
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    assert "Speak calmly and briefly." in _read(path)
    browser.eval("window.editorInstance.trigger('keyboard', 'undo', null)")
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    assert "Speak calmly and briefly." not in _read(path)
    # delete: asked, done, said with Undo; Undo brings the file back
    _edit(browser, first + "Speak calmly and briefly.\n")
    _save_editor(browser)
    browser.wait_for(clean, timeout=10)
    kept = _read(path)
    _open_chip(browser, "claude-a")
    _who(browser)
    browser.wait_for("%s !== null" % _q('[data-pp-pers-delete="calm-coach"]'), timeout=15)
    _click(browser, '[data-pp-pers-delete="calm-coach"]')
    _click(browser, '[data-mkp-layer="personality"] [data-mkp-confirm-yes]')
    browser.wait_for("%s !== null && %s.textContent.indexOf('Deleted Calm Coach') === 0"
                     % (_q("[data-mkp-toast-text]"), _q("[data-mkp-toast-text]")), timeout=10)
    assert not os.path.exists(path)
    _undo(browser)
    browser.wait_for("%s !== null" % _q('[data-pp-pers] option[value="calm-coach"]'), timeout=10)
    assert _read(path) == kept
    # one's own prompt: an edit, then a new one
    _open_layer(browser, "prompt")
    _click(browser, '[data-mkp-edit-yours="short"]')
    _type(browser, '[data-mkp-editor="yours:short"] [data-mkp-text]', "One sentence.")
    _click(browser, '[data-mkp-editor="yours:short"] [data-mkp-save]')
    browser.wait_for("%s.textContent.indexOf('Saved Short answers') === 0" % _q("[data-mkp-toast-text]"), timeout=10)
    _undo(browser)
    browser.wait_for("%s === null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    _wait_ms(browser, 300)
    assert [p for p in _prompts(browser) if p["id"] == "short"][0]["text"] == "Answer in three sentences or fewer."
    _click(browser, "[data-mkp-new-prompt]")
    _type(browser, '[data-mkp-editor="yours:new"] [data-mkp-name]', "Scratch")
    _type(browser, '[data-mkp-editor="yours:new"] [data-mkp-text]', "Temporary words.")
    _click(browser, '[data-mkp-editor="yours:new"] [data-mkp-save]')
    browser.wait_for("%s.textContent.indexOf('Added Scratch') === 0" % _q("[data-mkp-toast-text]"), timeout=10)
    assert [p for p in _prompts(browser) if p["name"] == "Scratch"]
    _undo(browser)
    browser.wait_for("%s === null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    _wait_ms(browser, 300)
    assert not [p for p in _prompts(browser) if p["name"] == "Scratch"]


def test_b2f_undo_failed_said(world, browser):
    """A failed Undo says so, and what is shown stays true (the switch, the role).
    persona b2: the role is the Role row's pick."""
    _load(browser, world)
    _new_chat(browser, "undo fail chat")
    _open_chip(browser, "claude-a")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _who(browser)
    _click(browser, '[data-mkp-layer="dreams"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    _stub(browser, "/api/agents/manage", 500, {"ok": False, "error": "The disk said no."}, "POST")
    _undo(browser)
    browser.wait_for("%s !== null && %s.textContent.indexOf('could not be undone') !== -1"
                     % (_q("[data-mkp-toast-text]"), _q("[data-mkp-toast-text]")), timeout=10)
    assert "The disk said no." in _text(browser, "[data-mkp-toast-text]")
    assert browser.eval("%s.getAttribute('aria-checked')" % _q('[data-mkp-layer="dreams"] [data-mkp-switch]')) == "false"
    assert _agent(browser, "claude-a")["parameters"]["makeup"]["dreams"]["on"] is False
    # the role: a failed Undo leaves the new role shown, as the server has it
    browser.eval("window.__mkpStubs = []")
    role = '[data-mkp-layer="role"] [data-pp-role]'
    other = browser.eval("(function(){var s=%s;for(var i=0;i<s.options.length;i++){var o=s.options[i];"
                         "if(o.value && o.value!=='default' && o.value!==s.value) return o.value;}return null;})()" % _q(role))
    assert other
    _choose(browser, role, other)
    browser.wait_for("%s !== null && %s.textContent.indexOf('Role: ') === 0"
                     % (_q("[data-mkp-toast-text]"), _q("[data-mkp-toast-text]")), timeout=10)
    browser.wait_for("%s.value === %s" % (_q(role), _js(other)), timeout=10)
    _stub(browser, "/api/agents/manage", 500, {"ok": False, "error": "The disk said no."}, "POST")
    _undo(browser)
    browser.wait_for("%s.textContent.indexOf('could not be undone') !== -1" % _q("[data-mkp-toast-text]"), timeout=10)
    assert browser.eval("%s.value" % _q(role)) == other
    assert _agent(browser, "claude-a")["role_id"] == other
    browser.eval("window.__mkpStubs = []")


def test_b2f_preset_parity():
    """The page's preset ids are the server's PROMPT_PRESET_NAMES, in order (the enforcer
    for the list makeup-panel-model.js keeps)."""
    import re
    sys.path.insert(0, REPO)
    from server.engine_rebuild.makeup.model import PROMPT_PRESET_NAMES
    with open(os.path.join(REPO, "js", "components", "makeup-panel", "makeup-panel-model.js"), encoding="utf-8") as fh:
        src = fh.read()
    start = src.index("var PRESETS = [")
    block = src[start:src.index("];", start)]
    ids = re.findall(r"\[\s*'([a-z_-]+)'\s*,", block)
    assert ids[0] == "off"
    assert ids[1:] == list(PROMPT_PRESET_NAMES)


def test_b2f_profile_save_keeps_preset(world, browser):
    """A stored "no pick" ("" preset) stays "" through a save that did not change the
    preset; picking Classic on purpose makes it a pick."""
    _load(browser, world)
    browser.eval("""(async function(){ await fetch('/api/agents/manage', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({action: 'update', agent_id: 'gem-b',
      agent: {parameters: {makeup: {prompt: {mode: 'add', preset: '', prompt_id: 'short'}}}}})}); return true; })()""")
    _new_chat(browser, "preset chat")
    _open_chip(browser, "gem-b")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _who(browser)
    # persona b2: Gemini has no persona, so no Soul row; the Role switch is the save that
    # does not touch the preset
    browser.wait_for("%s !== null" % _q('[data-pp][data-pp-ready="1"] [data-mkp-layer="role"] [data-mkp-switch]'),
                     timeout=15)
    _click(browser, '[data-mkp-layer="role"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    made = _agent(browser, "gem-b")["parameters"]["makeup"]
    assert made["role"]["on"] is False
    assert made["prompt"]["preset"] == "" and made["prompt"]["prompt_id"] == "short"
    _open_layer(browser, "prompt")
    _click(browser, '[data-mkp-yours="house"]')
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q('[data-mkp-yours="house"]'), timeout=10)
    made = _agent(browser, "gem-b")["parameters"]["makeup"]
    assert made["prompt"]["prompt_id"] == "house" and made["prompt"]["preset"] == ""
    _click(browser, '[data-mkp-stock="classic"]')
    browser.wait_for("%s.textContent.indexOf('Classic picked') === 0" % _q("[data-mkp-toast-text]"), timeout=10)
    assert _agent(browser, "gem-b")["parameters"]["makeup"]["prompt"]["preset"] == "classic"


def test_b2f_switch_double_tap(world, browser):
    """Two quick taps on a switch while its save runs write once."""
    _load(browser, world)
    _new_chat(browser, "double tap chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    before = len(_calls(browser, "/api/chat-model-choice", "POST"))
    browser.eval("(function(){var s=%s; s.click(); s.click(); return true;})()"
                 % _q('[data-mkp-layer="soul"] [data-mkp-switch]'))
    browser.wait_for("%s !== null" % _q("[data-mkp-toast] [data-mkp-undo]"), timeout=10)
    _wait_ms(browser, 600)
    assert len(_calls(browser, "/api/chat-model-choice", "POST")) == before + 1
    assert browser.eval("%s.getAttribute('aria-checked')" % _q('[data-mkp-layer="soul"] [data-mkp-switch]')) == "false"


def test_b2f_back_error_on_model_tab(world, browser):
    """A Back-to-profile failure shows where Back was pressed, on the Model tab too."""
    _load(browser, world)
    _new_chat(browser, "back fail chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _click(browser, '[data-mkp-layer="soul"] [data-mkp-switch]')
    browser.wait_for("%s !== null" % _q("[data-mkp-back]"), timeout=10)
    _click(browser, '[data-mkp-tab="model"]')
    _stub(browser, "/api/chat-model-choice", 500, {"ok": False, "error": "The disk said no."}, "POST")
    _click(browser, "[data-mkp-back]")
    browser.wait_for("%s !== null" % _q("[data-mkp-back-error]"), timeout=10)
    assert browser.eval("%s.offsetParent !== null" % _q("[data-mkp-back-error]"))
    assert "The disk said no." in _text(browser, "[data-mkp-back-error]")
    browser.eval("window.__mkpStubs = []")


def test_b2f_import_utf16_words(world, browser):
    """A UTF-16 file (Notepad's "Unicode"), with or without its byte-order mark, is
    refused with words saying to save it as UTF-8."""
    _load(browser, world)
    _new_chat(browser, "utf16 chat")
    _open_chip(browser, "claude-a")
    _who(browser)
    _open_layer(browser, "prompt")
    start = len(_calls(browser, "/api/prompts", "POST"))
    for name, bom in (("notes.txt", [0xFF, 0xFE]), ("plain16.md", [])):
        data = bom + list("Hi there, be brief.".encode("utf-16-le"))
        browser.eval("""(function(){var input=document.querySelector('[data-mkp-import-input]');
          var f=new File([new Uint8Array(%s)], %s, {type: 'text/plain'});
          var dt=new DataTransfer();dt.items.add(f);input.files=dt.files;
          input.dispatchEvent(new Event('change',{bubbles:true}));return true;})()""" % (_js(data), _js(name)))
        browser.wait_for("%s !== null && %s.textContent.indexOf(%s) === 0"
                         % (_q("[data-mkp-import-error]"), _q("[data-mkp-import-error]"), _js(name)), timeout=10)
        assert _text(browser, "[data-mkp-import-error]") == (
            name + " is saved as UTF-16 (Notepad calls it Unicode), so nothing was saved. "
            "Save it as UTF-8, then add it again.")
    assert len(_calls(browser, "/api/prompts", "POST")) == start


# ------------------------------------------------------------------------ screenshots

@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_b2_screenshots(world, browser, scheme):
    """Both doors, the Saved notes row and the old dreams pointer, at both sizes and both
    themes, for the land-time look (C:/tmp/aimakeup-b2-shots/fix1)."""
    shots = os.path.join(SHOTS, "fix1")
    os.makedirs(shots, exist_ok=True)
    # drafts kept by earlier tests (sessionStorage) would show in the pictures
    browser.eval("try { sessionStorage.removeItem('hr-makeup-drafts'); } catch (e) {} true")
    _write_soul(world, ["Uses PostgreSQL", "Deploys on Fridays", "The team writes tests first"])

    def shot(name):
        browser.screenshot(os.path.join(shots, "%s-%s.png" % (name, scheme)))

    def settings_rows(prefix):
        _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
        _open_setting(browser, "advanced.soul")
        browser.wait_for("%s !== null" % _q(SAVED_NOTES_ROW + " #soul-new-fact"), timeout=20)
        browser.eval("%s.scrollIntoView({block: 'start'})" % _q(SAVED_NOTES_ROW))
        shot(prefix + "-saved-notes")
        browser.eval("window.settingsModal.close && window.settingsModal.close()")
        _open_setting(browser, "advanced.dreams")
        browser.wait_for("%s !== null" % _q(OLD_DREAMS_ROW + " [data-old-dreams-text]"), timeout=20)
        browser.eval("%s.scrollIntoView({block: 'start'})" % _q(OLD_DREAMS_ROW))
        shot(prefix + "-old-dreams")
        browser.eval("window.settingsModal.close && window.settingsModal.close()")

    _load(browser, world, DESKTOP, scheme)
    _new_chat(browser, "shots chat")
    _open_chip(browser, "claude-a")
    shot("desktop-chat-model")
    _who(browser)
    _open_layer(browser, "prompt")
    shot("desktop-chat-who")
    browser.eval("window.MakeupPanel.close()")
    _open_settings_door(browser, "claude-a")
    _click(browser, '[data-card-edit-view="claude-a"] [data-mkp-tab="who"]')
    shot("desktop-settings-who")
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    settings_rows("desktop")
    _load(browser, world, PHONE, scheme)
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    browser.wait_for("document.querySelector('#hr-sheet-body [data-mkp][data-ready=\"1\"]') !== null", timeout=20)
    shot("phone-sheet-model")
    _click(browser, '[data-mkp-acc="who"]')
    _open_layer(browser, "prompt")
    shot("phone-sheet-who")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelector('[data-card-edit-view=\"claude-a\"]') !== null", timeout=20)
    browser.eval("window.MakeupPanel.openSettingsDoor('claude-a')")
    browser.wait_for("document.querySelector('[data-card-edit-view=\"claude-a\"][open] [data-mkp][data-ready=\"1\"]')"
                     " !== null", timeout=15)
    _click(browser, '[data-card-edit-view="claude-a"] [data-mkp-tab="who"]')
    shot("phone-settings-who")
    browser.eval("window.settingsModal.close && window.settingsModal.close()")
    # the phone's Settings is the bar's sheet, as the person opens it
    _stub(browser, "/api/dreams", 200, OLD_DREAMS, "GET")
    _open_phone_setting(browser, "agent-identity", "advanced.soul")
    browser.wait_for("%s !== null" % _q("#hr-sheet-body " + SAVED_NOTES_ROW + " #soul-new-fact"), timeout=20)
    shot("phone-saved-notes")
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q("#hr-sheet-body " + OLD_DREAMS_ROW))
    browser.wait_for("%s !== null" % _q("#hr-sheet-body " + OLD_DREAMS_ROW + " [data-old-dreams-text]"), timeout=20)
    shot("phone-old-dreams")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    assert len([n for n in os.listdir(shots) if n.endswith("-%s.png" % scheme)]) >= 10
