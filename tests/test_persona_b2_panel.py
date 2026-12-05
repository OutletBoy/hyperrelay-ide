"""persona b2 -- the Persona part of the panel, Open in the IDE's editor, where the files
live, and the move notice; driven in the real page.

Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
("Part b2 -- the panel, built from a-a4" and its Inputs table: every cell the table
names is a test here, under the cell's name).

WHAT IS REAL. The actual server (server.py with b1's /api/persona routes and b2's
/api/persona/file) runs on a port this PC hands out, in a fresh user-data folder under
the temp directory, with a persona home of its own (HYPERRELAY_PERSONA_HOME, a temp
folder): nothing here reads or writes the person's own ~/HyperRelay or relay folder.
The page is the real index.html and the real Monaco editor. A fetch spy records what
the page sends; a test that needs a failure stubs that one route for that one test.
Show in folder is never sent for real (it would open a window on the person's
screen): the one test that presses it stubs it.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, REPO)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)
SHOTS = os.path.join(REPO, ".playwright-mcp", "persona-b2")
PS_FIRST = ("A persona gives your AI a name, a character and its own notes. "
            "It is a folder of text files you own.")
ROLE_WORDS = "The job it does in a chat or a loop."

AGENTS = [
    {"id": "claude-a", "name": "Claude", "provider": "anthropic", "model": "claude-opus-5-5",
     "enabled": True, "role_id": "default", "parameters": {"reasoning_effort": "medium"}},
    {"id": "gem-b", "name": "Gemini", "provider": "google", "model": "gemini-3-pro",
     "enabled": True, "role_id": "default", "parameters": {}},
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
os.chdir(os.environ["HR_PB2_USERDATA"])
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(repo, "server.py"), run_name="__main__")
'''

SPY = r"""
(function () {
  if (window.__mkpSpy) { window.__mkpCalls = []; window.__mkpStubs = []; return true; }
  window.__mkpSpy = true; window.__mkpCalls = []; window.__mkpStubs = []; window.__pageErrors = [];
  window.addEventListener('error', function (e) { window.__pageErrors.push(String(e.message)); });
  window.addEventListener('unhandledrejection', function (e) { window.__pageErrors.push(String(e.reason)); });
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
  return true;
})()
"""


class _Server(harness.Server):
    def __init__(self, project_root, userdata):
        super().__init__(project_root)
        self.userdata = userdata

    def start(self, timeout=180.0):
        env = dict(os.environ, HR_PB2_USERDATA=self.userdata)
        env.pop("HYPERRELAY_PERSONA_HOME", None)   # the harness gives this server its own home
        return self._launch("hr-pb2-srv-", _LAUNCHER, env=env, timeout=timeout)


MARKER = '{\n  "id": "7d0c5f2e-0000-4000-8000-000000000001",\n  "name": "team-project"\n}'


def _make_project(tmp):
    """A project as the IDE leaves one: its .hyperrelay marker FILE (server/workspace.py),
    and a shared-with-the-team personality in its .hyperrelay-shared folder."""
    root = os.path.join(tmp, "team-project")
    os.makedirs(os.path.join(root, ".hyperrelay-shared", "personalities"))
    with open(os.path.join(root, ".hyperrelay"), "w", encoding="utf-8", newline="") as fh:
        fh.write(MARKER)
    with open(os.path.join(root, "hello.py"), "w", encoding="utf-8") as fh:
        fh.write("print('hello')\n")
    with open(os.path.join(root, ".hyperrelay-shared", "personalities", "team-voice.md"), "w", encoding="utf-8") as fh:
        fh.write("---\nname: Team voice\n---\n\nShort and kind, the team's own.\n")
    return root


@pytest.fixture(scope="module")
def world():
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    tmp = tempfile.mkdtemp(prefix="hr-pb2-")
    userdata = os.path.join(tmp, "userdata")
    relay = os.path.join(userdata, "relay")
    os.makedirs(relay)
    project = _make_project(tmp)
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as fh:
        json.dump({"last_project": project}, fh)
    with open(os.path.join(relay, "roster.json"), "w", encoding="utf-8") as fh:
        json.dump({"agents": AGENTS, "active_agent_id": "claude-a"}, fh)
    srv = _Server(project, userdata)
    srv.start()
    try:
        yield {"server": srv, "relay": relay, "tmp": tmp, "project": project, "home": srv.persona_home}
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def browser(world):
    with Chrome() as chrome:
        yield chrome


# --------------------------------------------------------------------------- helpers

def _js(value):
    return json.dumps(value)


def _api(world, method, path, body=None):
    """The person's own request to the server (never as the AI)."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(world["server"].url.rstrip("/") + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return json.loads(err.read().decode("utf-8"))


def _fresh(world):
    """No personas, no library files, no bindings, no move journal; the home as made."""
    home = world["home"]
    os.makedirs(home, exist_ok=True)
    for name in os.listdir(home):
        path = os.path.join(home, name)
        shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.remove(path)
    folder = os.path.join(world["relay"], "persona")
    shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(os.path.join(world["project"], ".hyperrelay-shared", "personas"), ignore_errors=True)
    shutil.rmtree(os.path.join(world["project"], ".git"), ignore_errors=True)


def _persona(world, name, bind=None, copy_from=None):
    made = _api(world, "POST", "/api/persona/personas", {"name": name, "copy_from": copy_from})
    assert made.get("ok"), made
    if bind:
        assert _api(world, "POST", "/api/persona/bind", {"agent_id": bind, "persona": made["persona"]["id"]})["ok"]
    return made["persona"]


def _role(world, agent_id, role_id):
    r = _api(world, "POST", "/api/agents/manage", {"action": "update_role", "agent_id": agent_id, "role_id": role_id})
    assert r.get("success", r.get("ok")) is not False, r


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _theme(browser, scheme):
    browser.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})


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


def _load(browser, world, size=DESKTOP, scheme="dark", role="default", keep_words=False):
    """The page, fresh; Claude's role is *role* (set before the page reads the roster).
    *keep_words*: a reload of the same tab, keeping the unsaved words it holds."""
    _role(world, "claude-a", role)
    if not keep_words:
        _forget_words(browser, world["server"].url)
    _theme(browser, scheme)
    harness.load_at(browser, world["server"].url, size, mobile=size[0] <= 600)
    browser.wait_for("window.PhoneShell !== undefined && window.MakeupPanel !== undefined", timeout=60)
    browser.wait_for("document.querySelectorAll('.file-explorer [data-path]').length > 0", timeout=60)
    browser.wait_for("Array.isArray(window._cachedAgents) && window._cachedAgents.length >= 2", timeout=30)
    assert browser.eval(SPY) is True
    browser.eval("localStorage.setItem('hr-phone-sheet-hint', 'done')")
    return browser


def _q(sel):
    return "document.querySelector(%s)" % _js(sel)


def _has(browser, sel):
    return browser.eval("%s !== null" % _q(sel))


def _wait(browser, sel, timeout=15):
    browser.wait_for("%s !== null" % _q(sel), timeout=timeout)


def _text(browser, sel):
    return browser.eval("(function(){var n=%s;return n ? n.textContent.replace(/\\s+/g,' ').trim() : null;})()"
                        % _q(sel))


def _click(browser, sel):
    browser.eval("(function(){var n=%s;if(!n) throw new Error('missing ' + %s);n.click();return true;})()"
                 % (_q(sel), _js(sel)))


def _type(browser, sel, value):
    browser.eval("""(function(){var n=%s; n.focus(); n.value=%s;
      n.dispatchEvent(new Event('input', {bubbles: true})); return true;})()""" % (_q(sel), _js(value)))


def _choose(browser, sel, value):
    browser.eval("""(function(){var n=%s; n.value=%s;
      n.dispatchEvent(new Event('change', {bubbles: true})); return true;})()""" % (_q(sel), _js(value)))


def _stub(browser, match, status, body, method=None):
    browser.eval("window.__mkpStubs.push({match: %s, status: %d, body: %s, method: %s})"
                 % (_js(match), status, _js(body), _js(method)))


def _unstub(browser):
    browser.eval("window.__mkpStubs = []")


def _calls(browser, match, method=None):
    calls = browser.eval("window.__mkpCalls") or []
    return [c for c in calls if match in c["url"] and (method is None or c["method"] == method)]


def _pick_agent(browser, agent_id):
    browser.eval("window.switchTarget(%s)" % _js(agent_id))
    browser.wait_for("window.activeAgentId === %s" % _js(agent_id), timeout=10)


def _new_chat(browser, name):
    browser.eval("window.createNewChat(%s)" % _js(name))
    browser.wait_for("typeof window.currentChat === 'string' && window.currentChat.indexOf(%s) === 0"
                     % _js(name.split(" ")[0]), timeout=15)


def _open_chip(browser, agent_id="claude-a"):
    _pick_agent(browser, agent_id)
    browser.wait_for("(function(){var c=document.getElementById('makeup-chip');return c && !c.hidden;})()", timeout=15)
    browser.eval("window.MakeupPanel.close && window.MakeupPanel.close()")
    browser.eval("document.getElementById('makeup-chip').click()")
    _wait(browser, '#makeup-popover [data-mkp][data-ready="1"]')


def _persona_tab(browser):
    _click(browser, '[data-mkp] [data-mkp-tab="who"]')
    _wait(browser, '[data-mkp-pane="who"]:not([hidden]) [data-pp][data-pp-ready="1"]')


def _row(part):
    return '[data-pp] [data-pp-part="%s"]' % part


def _bar(browser):
    return _text(browser, "#persona-file-bar:not([hidden])") or ""


def _model_text(browser):
    return browser.eval("window.editorInstance && window.editorInstance.getModel() "
                        "? window.editorInstance.getModel().getValue() : null")


def _open_part(browser, part):
    _click(browser, _row(part) + " [data-pp-open]")
    browser.wait_for("(function(){var t=document.getElementById('active-tab-name');"
                     "return t && /\\.md$/i.test(t.getAttribute('data-full-path') || '');})()", timeout=90)


def _edit(browser, text):
    """Words typed into the editor (an edit the editor's own undo knows)."""
    browser.eval("""(function(){var e=window.editorInstance, m=e.getModel();
      e.executeEdits('test', [{range: m.getFullModelRange(), text: %s}]); return true;})()""" % _js(text))


def _open_places(browser):
    browser.eval("window.settingsModal.open({section: 'agent-identity', settingId: 'advanced.persona-places'})")
    _wait(browser, '[data-setting-id="advanced.persona-places"] [data-pl][data-pl-ready="1"]', timeout=25)


def _close_settings(browser):
    browser.eval("window.settingsModal.close && window.settingsModal.close()")


def _journal(world, journal):
    _write(os.path.join(world["relay"], "persona", "migration.json"), json.dumps(journal))


def _done_journal(world, at="2026-12-03T20:58:00Z"):
    return {"version": 2, "state": "done", "stage": "done", "at": at, "home": world["home"],
            "backup": "backup-2026-12-03", "moved": 3, "items": [], "renamed": [],
            "words": "Moved 3 files to %s. A backup is in backup-2026-12-03." % world["home"]}


# ------------------------------------------------------------------- the Persona part

def test_pb2_first_visit(world, browser):
    """No persona yet: the first-visit sentence and two buttons; a persona the person
    has is offered as "Use one you have"."""
    _fresh(world)
    _load(browser, world)
    _new_chat(browser, "first chat")
    _open_chip(browser)
    _persona_tab(browser)
    assert PS_FIRST in _text(browser, "[data-pp-first]")
    assert _text(browser, "[data-pp-first] [data-pp-new]") == "New persona"
    assert _text(browser, "[data-pp-first] [data-pp-use-folder]") == "Use an existing folder"
    assert not _has(browser, "[data-pp-first] [data-pp-use]")
    _persona(world, "Banyan")
    _open_chip(browser)
    _persona_tab(browser)
    assert "Banyan" in _text(browser, "[data-pp-first] [data-pp-use]")
    _choose(browser, "[data-pp-first] [data-pp-use]", "banyan")
    _wait(browser, '[data-pp-row="persona"] [data-pp-pick]')
    assert _api(world, "GET", "/api/persona/personas")["personas"][0]["used_by"] == ["claude-a"]


def test_pb2_needs_repair(world, browser):
    """A persona whose persona.json is torn: its row says so, with Repair; its files untouched."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "I am Banyan.\n")
    _write(os.path.join(p["folder"], "persona.json"), "{not json")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    said = _text(browser, '[data-pp-row="persona"] [data-pp-problem]')
    assert "couldn't be read" in said and "Your files are safe" in said, said
    assert _has(browser, '[data-pp-row="persona"] [data-pp-repair]')
    assert _read(soul) == "I am Banyan.\n"
    assert _read(os.path.join(p["folder"], "persona.json")) == "{not json"
    assert not [c for c in _calls(browser, "/api/persona/", "POST")]


def test_pb2_many_personas(world, browser):
    """Thirty personas: the picker searches."""
    _fresh(world)
    for i in range(1, 31):
        _persona(world, "Persona %02d" % i, bind="claude-a" if i == 1 else None)
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    assert _has(browser, '[data-pp-row="persona"] [data-pp-find]')
    _type(browser, '[data-pp-row="persona"] [data-pp-find]', "persona 27")
    shown = browser.eval("""Array.prototype.filter.call(document.querySelectorAll(
      '[data-pp-row="persona"] [data-pp-pick] option[data-pp-opt]'), function(o){return !o.hidden && !o.disabled;})
      .map(function(o){return o.textContent;})""")
    assert shown == ["Persona 27"], shown
    assert "1 of 30" in _text(browser, '[data-pp-row="persona"] [data-pp-found]')


def test_pb2_source_gone(world, browser):
    """A part shared with a persona that was deleted: "Make it its own" offered, no write."""
    _fresh(world)
    _persona(world, "Banyan")
    _write(os.path.join(world["home"], "personas", "banyan", "SOUL.md"), "Banyan's soul.\n")
    _persona(world, "Scout", bind="claude-a")
    assert _api(world, "POST", "/api/persona/personas/scout/part",
                {"part": "soul", "source": "shared", "with": "banyan"})["ok"]
    assert _api(world, "POST", "/api/persona/personas/banyan/delete", {})["ok"]
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    gone = _text(browser, _row("soul") + " [data-pp-gone]")
    assert "Banyan" in gone and "gone" in gone, gone
    assert _text(browser, _row("soul") + " [data-pp-own]") == "Make it its own"
    assert not _calls(browser, "/api/persona/", "POST")
    assert not _calls(browser, "/api/persona/file", "POST")


def test_pb2_reads_fresh(world, browser):
    """The panel open while the persona changed elsewhere: the next read shows it."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    assert _text(browser, '[data-pp-pick] option:checked') == "Banyan"
    assert _api(world, "POST", "/api/persona/personas/banyan/rename", {"name": "Old Banyan"})["ok"]
    _click(browser, '[data-mkp] [data-mkp-tab="model"]')
    _persona_tab(browser)
    browser.wait_for("%s && %s.textContent === 'Old Banyan'" % (_q('[data-pp-pick] option:checked'),
                                                                 _q('[data-pp-pick] option:checked')), timeout=10)


def test_pb2_shared_row(world, browser):
    """A shared part says "Shared with <name>" on its row."""
    _fresh(world)
    _persona(world, "Banyan")
    _persona(world, "Scout", bind="claude-a")
    assert _api(world, "POST", "/api/persona/personas/scout/part",
                {"part": "dreams", "source": "shared", "with": "banyan"})["ok"]
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    assert "Shared with Banyan" in _text(browser, _row("dreams"))
    assert browser.eval("%s.value" % _q(_row("dreams") + " [data-pp-src]")) == "shared:banyan"
    assert _has(browser, _row("dreams") + " [data-pp-own]")


def test_pb2_route_error(world, browser):
    """A route error: the row says so, nothing lost, Try again reads again."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world)
    _stub(browser, "/api/persona/personas", 500, {"ok": False, "error": "Something went wrong reading or saving "
                                                   "your personas. Nothing was changed."}, "GET")
    _open_chip(browser)
    _persona_tab(browser)
    said = _text(browser, "[data-pp] [data-pp-error]")
    assert "could not be read just now" in said and "Nothing was changed" in said, said
    assert _has(browser, '[data-mkp-pane="who"] [data-mkp-layer="prompt"]')
    _unstub(browser)
    _click(browser, "[data-pp] [data-pp-retry]")
    _wait(browser, '[data-pp-row="persona"] [data-pp-pick]')
    assert _text(browser, '[data-pp-pick] option:checked') == "Banyan"


def test_pb2_rename(world, browser):
    """"Persona" everywhere a person reads it, never "Who it is"."""
    _fresh(world)
    _load(browser, world)
    _new_chat(browser, "rename chat")
    _pick_agent(browser, "claude-a")
    chip = _text(browser, "#makeup-chip")
    assert chip == "Persona", chip
    assert "Who it is" not in browser.eval("document.getElementById('makeup-chip').outerHTML")
    _open_chip(browser)
    assert _text(browser, '[data-mkp-tab="who"]').startswith("Persona")
    assert "persona" in _text(browser, "#makeup-popover .mkp-pop-title").lower()
    assert "Who it is" not in browser.eval("document.body.innerText")
    browser.eval("window.MakeupPanel.close()")
    for rel in ("TUTORIAL.md", os.path.join("skills", "hyperrelay-tutorial", "SKILL-rebuild.md"),
                os.path.join("docs", "LLM_HYPERRELAY_USE_GUIDE", "selectors", "makeup-panel.md")):
        assert "Who it is" not in _read(os.path.join(REPO, rel)), rel
    _load(browser, world, PHONE)
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    assert _text(browser, '[data-mkp-acc="who"]').startswith("Persona")
    assert "Who it is" not in browser.eval("document.body.innerText")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


# ------------------------------------------------------------------------------ Open

def test_pb2_open_missing(world, browser):
    """A part with no file: Open makes it empty and opens it in the editor, revealed in
    the Files panel under the Personas root."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    dreams = os.path.join(p["folder"], "DREAMS.md")
    assert not os.path.exists(dreams)
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "dreams")
    assert os.path.isfile(dreams) and _read(dreams) == ""
    assert _text(browser, "#active-tab-name") == "DREAMS.md"
    assert _model_text(browser) == ""
    row = '#persona-roots [data-persona-path=%s]' % _js(os.path.realpath(dreams))
    _wait(browser, row)
    assert browser.eval("%s.getAttribute('aria-selected')" % _q(row)) == "true"
    assert "Personas" in _text(browser, '#persona-roots [data-persona-root="home"]')
    assert not [c for c in _calls(browser, "/api/files/") if os.path.basename(dreams) in c["url"]]


def test_pb2_open_big(world, browser):
    """A 1 MB file opens."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    big = ("## A long entry\n" + "x" * 63 + "\n") * (1024 * 1024 // 80)
    _write(os.path.join(p["folder"], "SOUL.md"), big)
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    browser.wait_for("window.editorInstance.getModel().getValueLength() === %d" % len(big), timeout=30)


def test_pb2_builtin_read_only(world, browser):
    """A built-in role opens read only, said above the editor, with Duplicate to edit."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world, role="supervisor")
    _open_chip(browser)
    _persona_tab(browser)
    assert _has(browser, _row("role") + ' [data-pp-badge="builtin"]')
    _open_part(browser, "role")
    browser.wait_for("%s !== null" % _q("#persona-file-bar:not([hidden])"), timeout=15)
    assert "Built-in role -- read only" in _bar(browser)
    assert browser.eval("window.editorInstance.getOption(monaco.editor.EditorOption.readOnly)") is True
    assert _text(browser, "#persona-file-bar [data-pf-dup]") == "Duplicate to edit"
    path = browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')")
    before = _read(path)
    browser.eval("window.saveCurrentFile()")
    time.sleep(0.5)
    assert _read(path) == before
    assert not _calls(browser, "/api/persona/file", "POST")
    assert not _calls(browser, "/api/files/write", "POST")


def test_pb2_outside_change(world, browser):
    """Changed outside while unsaved: the editor's outside-change bar; Reload takes the disk's."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "First words.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    _edit(browser, "My unsaved words.\n")
    time.sleep(0.05)
    _write(soul, "Changed outside.\n")
    browser.wait_for("%s !== null" % _q('#persona-file-bar[data-k="changed"]:not([hidden])'), timeout=15)
    assert "changed outside" in _bar(browser).lower()
    assert _model_text(browser) == "My unsaved words.\n"
    _click(browser, "#persona-file-bar [data-pf-reload]")
    browser.wait_for("window.editorInstance.getModel().getValue() === 'Changed outside.\\n'", timeout=10)


def test_pb2_copy_suffix(world, browser):
    """"(my copy)" taken: Duplicate to edit makes "(my copy 2)", opens it editable and
    offers to use it."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    first = _api(world, "POST", "/api/persona/roles/supervisor/duplicate", {})
    assert first["ok"] and first["entry"]["name"] == "Supervisor (my copy)", first
    _load(browser, world, role="supervisor")
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "role")
    _wait(browser, "#persona-file-bar [data-pf-dup]")
    _click(browser, "#persona-file-bar [data-pf-dup]")
    browser.wait_for("(document.getElementById('active-tab-name').getAttribute('data-full-path') || '')"
                     ".indexOf('my-copy-2') !== -1", timeout=20)
    assert "Supervisor (my copy 2)" in _bar(browser)
    assert browser.eval("window.editorInstance.getOption(monaco.editor.EditorOption.readOnly)") is False
    # fix1 F4 (SUPERVISOR 2026-12-04 02:38): the button says what it does -- the role is
    # the model's, in every chat with it -- and the bar keeps an Undo
    assert _text(browser, "#persona-file-bar [data-pf-use]") == "Use it for Claude"
    _click(browser, "#persona-file-bar [data-pf-use]")
    browser.wait_for("(window._cachedAgents || []).some(function(a){return a.id === 'claude-a' "
                     "&& a.role_id === 'supervisor-my-copy-2';})", timeout=10)
    agent = [a for a in _api(world, "GET", "/api/agents?include_disabled=true")["agents"] if a["id"] == "claude-a"][0]
    assert agent["role_id"] == "supervisor-my-copy-2", agent.get("role_id")
    _wait(browser, '#persona-file-bar[data-k="used"] [data-pf-undo-use]')
    assert "Supervisor (my copy 2) is Claude's role now, in every chat with Claude." in _bar(browser), _bar(browser)
    _click(browser, "#persona-file-bar [data-pf-undo-use]")
    browser.wait_for("(window._cachedAgents || []).some(function(a){return a.id === 'claude-a' "
                     "&& a.role_id === 'supervisor';})", timeout=10)
    agent = [a for a in _api(world, "GET", "/api/agents?include_disabled=true")["agents"] if a["id"] == "claude-a"][0]
    assert agent["role_id"] == "supervisor", agent.get("role_id")
    _wait(browser, '#persona-file-bar[data-k="copy"] [data-pf-use]')


def test_pb2_save_refused(world, browser):
    """A save refused: "Not saved" with Retry, the words kept in the editor."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "Before.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    _edit(browser, "Words worth keeping.\n")
    _stub(browser, "/api/persona/file", 500, {"ok": False, "error": "Not saved: the disk refused the write. "
                                              "Your words are still in the editor."}, "POST")
    browser.eval("window.saveCurrentFile()")
    browser.wait_for("%s !== null" % _q('#persona-file-bar[data-k="refused"]:not([hidden])'), timeout=10)
    assert "Not saved" in _bar(browser)
    assert _model_text(browser) == "Words worth keeping.\n"
    assert _read(soul) == "Before.\n"
    _unstub(browser)
    _click(browser, "#persona-file-bar [data-pf-retry]")
    browser.wait_for("%s === null" % _q('#persona-file-bar[data-k="refused"]:not([hidden])'), timeout=10)
    assert _read(soul) == "Words worth keeping.\n"
    # the save carried the stamp as read, a string (a number that size loses digits in JS)
    sent = _calls(browser, "/api/persona/file", "POST")[-1]["body"]["base_mtime_ns"]
    assert isinstance(sent, str) and sent.isdigit(), sent


def test_pb2_refused_then_changed(world, browser):
    """A refused save, then the file changes outside: Try again shows the outside-change
    bar (Reload from disk / Keep these words), not the stale "Not saved"."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "Before.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    _edit(browser, "Mine.\n")
    _stub(browser, "/api/persona/file", 500, {"ok": False, "error": "Not saved: the disk refused the write."}, "POST")
    browser.eval("window.saveCurrentFile()")
    _wait(browser, '#persona-file-bar[data-k="refused"]:not([hidden])')
    _unstub(browser)
    st = os.stat(soul)
    _write(soul, "Theirs.\n")
    os.utime(soul, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))
    _click(browser, "#persona-file-bar [data-pf-retry]")
    _wait(browser, '#persona-file-bar[data-k="changed"]:not([hidden])')
    assert _has(browser, "#persona-file-bar [data-pf-reload]") and _has(browser, "#persona-file-bar [data-pf-keep]")
    assert _read(soul) == "Theirs.\n" and _model_text(browser) == "Mine.\n"


# ------------------------------------------------- fix1 F3: unsaved words survive a reload

UNSAVED = "Not saved yet"


def _errors(browser):
    return browser.eval("window.__pageErrors || []")


def _draft_stored(browser, path):
    return browser.eval("(function(){var k=window.PersonaFiles.draftKey(%s);var v=sessionStorage.getItem(k);"
                        "return v ? JSON.parse(v).text : null;})()" % _js(path))


def _soul_row_unsaved(browser):
    return _text(browser, _row("soul") + " [data-pp-unsaved]")


def test_pb2_draft_survives_reload(world, browser):
    """Unsaved words in a persona file survive a page reload: kept in sessionStorage by
    path with the file's stamp, restored on Open; the Soul row says "Not saved yet" (the
    Dreams row does not); Save writes them and the row stops saying it. The file moved
    on since: the changed bar with the person's words. A second tab keeps its own words:
    both say "Not saved yet" and neither takes the other's."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "Saved words.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    assert not _has(browser, "[data-pp] [data-pp-unsaved]")      # nothing stored: nothing said
    _open_part(browser, "soul")
    real = browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')")
    _edit(browser, "Unsaved words.\n")
    browser.wait_for("(function(){var v=sessionStorage.getItem(window.PersonaFiles.draftKey(%s));"
                     "return !!v && JSON.parse(v).text === 'Unsaved words.\\n';})()" % _js(real), timeout=10)
    _load(browser, world, keep_words=True)                          # the reload
    _open_chip(browser)
    _persona_tab(browser)
    assert _soul_row_unsaved(browser) == UNSAVED
    assert not _has(browser, _row("dreams") + " [data-pp-unsaved]")
    _open_part(browser, "soul")
    browser.wait_for("window.editorInstance.getModel().getValue() === 'Unsaved words.\\n'", timeout=15)
    assert not browser.eval("document.getElementById('file-modified').classList.contains('hidden')")
    assert not _has(browser, '#persona-file-bar[data-k="changed"]:not([hidden])')
    assert _read(soul) == "Saved words.\n"
    browser.eval("window.saveCurrentFile()")
    browser.wait_for("document.getElementById('file-modified').classList.contains('hidden')", timeout=10)
    assert _read(soul) == "Unsaved words.\n" and _draft_stored(browser, real) is None
    _open_chip(browser)
    _persona_tab(browser)
    assert not _has(browser, "[data-pp] [data-pp-unsaved]")
    # the file moved on since the words were kept: the changed bar, the words still here
    _open_part(browser, "soul")
    _edit(browser, "Mine again.\n")
    browser.wait_for("(function(){var v=sessionStorage.getItem(window.PersonaFiles.draftKey(%s));"
                     "return !!v && JSON.parse(v).text === 'Mine again.\\n';})()" % _js(real), timeout=10)
    st = os.stat(soul)
    _write(soul, "Theirs.\n")
    os.utime(soul, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))
    _load(browser, world, keep_words=True)
    _open_chip(browser)
    _persona_tab(browser)
    assert _soul_row_unsaved(browser) == UNSAVED
    _open_part(browser, "soul")
    _wait(browser, '#persona-file-bar[data-k="changed"]:not([hidden])')
    assert _model_text(browser) == "Mine again.\n" and _read(soul) == "Theirs.\n"
    # a second tab of the page: its own words, its own "Not saved yet"; the first keeps its own
    with Chrome() as other:
        _load(other, world)
        _open_chip(other)
        _persona_tab(other)
        assert not _has(other, "[data-pp] [data-pp-unsaved]")
        _open_part(other, "soul")
        _edit(other, "Tab two.\n")
        _open_chip(other)
        _persona_tab(other)
        assert _soul_row_unsaved(other) == UNSAVED
        other.wait_for("(function(){var v=sessionStorage.getItem(window.PersonaFiles.draftKey(%s));"
                       "return !!v && JSON.parse(v).text === 'Tab two.\\n';})()" % _js(real), timeout=10)
        assert _errors(other) == []
    assert _draft_stored(browser, real) == "Mine again.\n"
    _open_chip(browser)
    _persona_tab(browser)
    assert _soul_row_unsaved(browser) == UNSAVED
    assert _errors(browser) == []


def test_pb2_draft_torn(world, browser):
    """A torn stored draft is dropped: the file is shown as it is on disk, the row says
    nothing, the page throws nothing."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "On disk.\n")
    _load(browser, world)
    real = os.path.realpath(soul)
    browser.eval("sessionStorage.setItem(window.PersonaFiles.draftKey(%s), '{\"text\": \"half')" % _js(real))
    _load(browser, world, keep_words=True)
    _open_chip(browser)
    _persona_tab(browser)
    assert not _has(browser, "[data-pp] [data-pp-unsaved]")
    _open_part(browser, "soul")
    browser.wait_for("window.editorInstance.getModel().getValue() === 'On disk.\\n'", timeout=15)
    assert browser.eval("sessionStorage.getItem(window.PersonaFiles.draftKey(%s))" % _js(real)) is None
    assert browser.eval("document.getElementById('file-modified').classList.contains('hidden')")
    assert _errors(browser) == []


def test_pb2_draft_storage_refused(world, browser):
    """Storage refused (full, or turned off): the words stay in the editor and the row
    still says "Not saved yet" for this page; nothing throws."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "On disk.\n")
    _load(browser, world)
    browser.eval("Storage.prototype.setItem = function () { throw new DOMException('full', 'QuotaExceededError'); }")
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    _edit(browser, "Kept in the editor.\n")
    browser.eval("window.dispatchEvent(new Event('pagehide'))")
    _open_chip(browser)
    _persona_tab(browser)
    assert _soul_row_unsaved(browser) == UNSAVED
    assert _model_text(browser) == "Kept in the editor.\n" and _read(soul) == "On disk.\n"
    assert _errors(browser) == []


def test_pb2_folder_gone_bar(world, browser):
    """fix1 F5: the persona is kept with the project while its soul is open with unsaved
    words: the bar says where the file went with "Open it there", never "Save puts it
    back"; Save while it is gone writes nothing and keeps the bar; Open it there opens the
    file at its new place carrying the words, and Save writes them there."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    soul = os.path.join(p["folder"], "SOUL.md")
    _write(soul, "Before.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _open_part(browser, "soul")
    _edit(browser, "Mine.\n")
    kept = _api(world, "POST", "/api/persona/personas/banyan/keep", {})
    assert kept.get("ok"), kept
    _wait(browser, '#persona-file-bar[data-k="gone"]:not([hidden]) [data-pf-there]', timeout=20)
    said = _bar(browser)
    assert "Banyan is now kept with team-project, so this file moved there." in said, said
    assert "Save puts it back" not in said
    assert _text(browser, "#persona-file-bar [data-pf-there]") == "Open it there"
    browser.eval("window.saveCurrentFile()")
    time.sleep(0.3)   # a save would answer within the poll; the bar must not turn to "Not saved"
    assert _has(browser, '#persona-file-bar[data-k="gone"]:not([hidden])')
    assert not [c for c in _calls(browser, "/api/persona/file", "POST")]
    _click(browser, "#persona-file-bar [data-pf-there]")
    there = os.path.join(world["project"], ".hyperrelay-shared", "personas", "banyan", "SOUL.md")
    browser.wait_for("(document.getElementById('active-tab-name').getAttribute('data-full-path') || '')"
                     ".toLowerCase().indexOf('.hyperrelay-shared') !== -1", timeout=15)
    assert _model_text(browser) == "Mine.\n"
    assert not browser.eval("document.getElementById('file-modified').classList.contains('hidden')")
    browser.eval("window.saveCurrentFile()")
    assert _until(lambda: _read(there) == "Mine.\n"), _read(there)
    assert _errors(browser) == []


# ------------------------------------------------- fix1 F2 and F6: the personality's buttons

def _until(fn, timeout=10.0):
    """Poll a condition on disk every 50 ms up to *timeout*; the last value on failure."""
    end = time.time() + timeout
    while True:
        got = fn()
        if got or time.time() > end:
            return got
        time.sleep(0.05)


def test_pb2_lock_button(world, browser):
    """fix1 F2: one click locks a personality of the person's own (the file's front-matter
    line, written through the library save), with an Undo toast; Unlock takes the line
    away; the words never change."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    f = os.path.join(world["home"], "personalities", "calm.md")
    text = "---\nname: Calm\ntags: quiet\n---\n\nSlow and kind.\n"
    _write(f, text)
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    pers = _row("personality")
    browser.wait_for("%s !== null" % _q(pers + ' [data-pp-pers] option[value="calm"]'), timeout=15)
    _choose(browser, pers + " [data-pp-pers]", "calm")
    _wait(browser, pers + ' [data-pp-pers-lock="calm"]')
    assert _text(browser, pers + " [data-pp-pers-lock]") == "Lock"
    assert not _has(browser, pers + " [data-pp-locked]")
    _click(browser, pers + " [data-pp-pers-lock]")
    assert _until(lambda: "locked: true" in _read(f)), _read(f)
    assert _read(f) == "---\nname: Calm\ntags: quiet\nlocked: true\n---\n\nSlow and kind.\n"
    browser.wait_for("(function(){var b=%s;return b && b.textContent.trim() === 'Unlock';})()"
                     % _q(pers + " [data-pp-pers-lock]"), timeout=10)
    assert "Locked" in _text(browser, pers + " [data-pp-locked]")
    said = _text(browser, "[data-mkp-toast] [data-mkp-toast-text]")
    assert said == "Calm locked: it cannot be edited or deleted until you unlock it.", said
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    assert _until(lambda: _read(f) == text), _read(f)
    browser.wait_for("(function(){var b=%s;return b && b.textContent.trim() === 'Lock';})()"
                     % _q(pers + " [data-pp-pers-lock]"), timeout=10)
    # Lock, then Unlock: the line comes and goes, nothing else moves
    _click(browser, pers + " [data-pp-pers-lock]")
    assert _until(lambda: "locked: true" in _read(f))
    browser.wait_for("(function(){var b=%s;return b && b.textContent.trim() === 'Unlock';})()"
                     % _q(pers + " [data-pp-pers-lock]"), timeout=10)
    _click(browser, pers + " [data-pp-pers-lock]")
    assert _until(lambda: _read(f) == text), _read(f)
    browser.wait_for("(function(){var n=%s;return !!n && n.textContent.trim() === 'Calm unlocked.';})()"
                     % _q("[data-mkp-toast] [data-mkp-toast-text]"), timeout=10)
    lock_posts = [c for c in _calls(browser, "/api/persona/personalities/calm", "POST")]
    assert [c["body"] for c in lock_posts] == [{"locked": True}, {"locked": False}, {"locked": True}, {"locked": False}]
    assert _errors(browser) == []


def test_pb2_project_personality_no_delete(world, browser):
    """fix1 F6: a personality from the project's own folder (the team's) shows no Delete
    and no Lock: it is the project's file, changed in the project; the person's own shows both."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _write(os.path.join(world["home"], "personalities", "mine.md"), "---\nname: Mine\n---\n\nMine.\n")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    pers = _row("personality")
    browser.wait_for("%s !== null" % _q(pers + ' [data-pp-pers] option[value="team-voice"]'), timeout=15)
    _choose(browser, pers + " [data-pp-pers]", "team-voice")
    _wait(browser, pers + ' [data-pp-badge="project"]')
    assert not _has(browser, pers + " [data-pp-pers-delete]")
    assert not _has(browser, pers + " [data-pp-pers-lock]")
    _choose(browser, pers + " [data-pp-pers]", "mine")
    _wait(browser, pers + ' [data-pp-pers-delete="mine"]')
    assert _has(browser, pers + ' [data-pp-pers-lock="mine"]')


# -------------------------------------------------------------------------- the Role row

def test_pb2_role_left_model(world, browser):
    """The Role row is gone from the Model part (desktop, phone, Settings) and sits in Persona."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world)
    _new_chat(browser, "role chat")
    _open_chip(browser)
    browser.wait_for("%s !== null" % _q('#makeup-popover [data-mkp-pane="model"] .mch-row'), timeout=15)
    assert not _has(browser, '#makeup-popover [data-mkp-pane="model"] .mch-row-role')
    _persona_tab(browser)
    assert _has(browser, _row("role") + " [data-pp-role]")
    browser.eval("window.MakeupPanel.close()")
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelector('[data-card-edit-view=\"claude-a\"]') !== null", timeout=20)
    browser.eval("window.MakeupPanel.openSettingsDoor('claude-a')")
    _wait(browser, '[data-card-edit-view="claude-a"][open] [data-mkp][data-ready="1"]')
    assert not _has(browser, '[data-card-edit-view="claude-a"] [data-mkp-pane="model"] .mch-row-role')
    _close_settings(browser)
    _load(browser, world, PHONE)
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    browser.wait_for("%s !== null" % _q("#hr-sheet-body .mch-row, #hr-sheet-body [data-hr-model]"), timeout=15)
    assert not _has(browser, "#hr-sheet-body .mch-row-role")
    assert not _has(browser, "#hr-sheet-body [data-hr-role]")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def _phone_role(browser, world, role_id):
    _choose(browser, "#hr-sheet-body " + _row("role") + " [data-pp-role]", role_id)
    browser.wait_for("(window._cachedAgents || []).some(function(a){return a.id === 'claude-a' && a.role_id === %s;})"
                     % _js(role_id), timeout=10)
    agent = [a for a in _api(world, "GET", "/api/agents?include_disabled=true")["agents"] if a["id"] == "claude-a"][0]
    assert agent["role_id"] == role_id, agent.get("role_id")
    _stub(browser, "/api/engine-rebuild/chat", 200, {}, "POST")
    browser.eval("""(async function(){var a=(window._cachedAgents||[]).filter(function(x){return x.id==='claude-a';})[0];
      var mod = await import('/js/services/rebuild_stream_client.js');
      try { await mod.rebuildStreamClient.sendMessage('probe', [], {chat: window.currentChat || 'default.json',
        agent_id: 'claude-a', role_id: a.role_id}); } catch (e) {}
      return true;})()""")
    _unstub(browser)
    return _calls(browser, "/api/engine-rebuild/chat", "POST")[-1]["body"]


def test_pb2_phone_role_both_ways(world, browser):
    """Moved from test_pf2_phonelayout_model (the Role row left the Model sheet): on a
    phone, the sheet's Persona part picks the role, both ways, and the next message
    carries it."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _role(world, "claude-a", "default")
    _load(browser, world, PHONE)
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    _click(browser, '#hr-sheet-body [data-mkp-acc="who"]')
    _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
    _wait(browser, '#hr-sheet-body ' + _row("role") + " [data-pp-role]")
    # persona c2b: in a chat a pick is the chat's own; "Save to this profile" makes it the model's
    if _has(browser, '#hr-sheet-body [data-mkp-scope-pick="profile"]'):
        _click(browser, '#hr-sheet-body [data-mkp-scope-pick="profile"]')
        browser.wait_for("%s.getAttribute('data-scope') === 'profile'" % _q('#hr-sheet-body [data-mkp]'), timeout=10)
    first = _phone_role(browser, world, "supervisor")
    assert first and first.get("role_id") == "supervisor", first
    second = _phone_role(browser, world, "default")
    assert second and second.get("role_id") == "default", second
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def test_pb2_role_words(world, browser):
    """The Role row says "the job it does"; no role says so plainly."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    said = _text(browser, _row("role"))
    assert ROLE_WORDS in said and "No role -- the AI has no set job." in said, said
    names = browser.eval("Array.prototype.map.call(%s.options, function(o){return o.textContent;})"
                         % _q(_row("role") + " [data-pp-role]"))
    # the role files (persona c2b: the list Settings > Roles shows, role_catalogue.py): the
    # built-in Reviewer is the one the prompt reads (role_text reads the files first), so
    # roles.json's old "reviewer" (Code Reviewer) is not offered under the same id
    for built in ("Supervisor", "Worker", "Helper", "Reviewer"):
        assert built in names, names
    assert "Code Reviewer" not in names, names


# ------------------------------------------------------------------- where files live

def test_pb2_home_missing(world, browser):
    """The home missing: named, with Choose another; nothing is made in its place."""
    _fresh(world)
    gone = os.path.join(world["tmp"], "moved-away-home")
    assert _api(world, "POST", "/api/persona/home", {"folder": gone})["ok"]
    shutil.rmtree(gone)
    try:
        _load(browser, world)
        _open_places(browser)
        said = _text(browser, "[data-pl] [data-pl-gone]")
        assert "HyperRelay cannot find" in said and gone in said, said
        assert _text(browser, "[data-pl] [data-pl-gone] [data-pl-choose]") == "Choose another"
        assert not os.path.exists(gone)
        _close_settings(browser)
    finally:
        assert _api(world, "POST", "/api/persona/home", {"folder": world["home"]})["ok"]


def test_pb2_project_badge(world, browser):
    """A project file: its row says "This project", in the panel and on the places page."""
    _fresh(world)
    _persona(world, "Banyan", bind="claude-a")
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    _choose(browser, _row("personality") + " [data-pp-pers]", "team-voice")
    _wait(browser, _row("personality") + ' [data-pp-badge="project"]')
    assert _text(browser, _row("personality") + ' [data-pp-badge="project"]') == "This project"
    browser.eval("window.MakeupPanel.close()")
    _open_places(browser)
    assert "This project" in _text(browser, '[data-pl-row="project"]')
    _close_settings(browser)


def test_pb2_home_moved(world, browser):
    """The home moved in Settings: every path shown is the new one."""
    _fresh(world)
    moved = os.path.join(world["tmp"], "new-home")
    os.makedirs(moved, exist_ok=True)
    try:
        _load(browser, world)
        _open_places(browser)
        _click(browser, "[data-pl] [data-pl-change]")
        _type(browser, "[data-pl] [data-pl-path]", moved)
        _click(browser, "[data-pl] [data-pl-use]")
        browser.wait_for("%s.textContent.indexOf(%s) !== -1" % (_q('[data-pl-row="personas"] code'), _js(moved)),
                         timeout=15)
        for row in ("home", "personas", "personalities", "roles", "prompts"):
            assert _text(browser, '[data-pl-row="%s"] code' % row).startswith(moved), row
        _close_settings(browser)
    finally:
        assert _api(world, "POST", "/api/persona/home", {"folder": world["home"]})["ok"]


LOGO = r"""(function(){
  var l=document.getElementById('explorer-corner-logo'), r=document.getElementById('persona-roots'),
      t=document.getElementById('file-tree');
  if (!l || !r || !t) return null;
  var lr=l.getBoundingClientRect(), rr=r.getBoundingClientRect(), tr=t.getBoundingClientRect();
  var content=0; for (var i=0;i<t.children.length;i++) content+=t.children[i].offsetHeight||0;
  var listBottom=Math.min(tr.bottom, tr.top+content-t.scrollTop);
  return {covers: lr.height>0 && (lr.bottom > rr.top + 1 || lr.top < listBottom), faded: l.style.opacity === '0.08',
          shown: l.style.opacity === '1', h: lr.height, rootsScroll: r.scrollHeight > r.clientHeight + 1,
          rootsInView: rr.bottom <= window.innerHeight + 1};
})()"""


def test_pb2_logo_clear_of_roots(world, browser):
    """fix1 F9: the explorer's corner logo never covers the Personas and Built-in roles
    roots: with room it sits above them, shown; when the roots (or the list) reach it, it
    fades, as it does for the file list. A long Personas tree scrolls in its own box and
    stays on screen."""
    _fresh(world)
    for n in range(30):
        _persona(world, "Persona %02d" % n)
    _load(browser, world)
    _wait(browser, '#persona-roots [data-persona-root="home"]')
    browser.wait_for("(function(){var s=%s;return !!s && s.h > 0 && !s.covers && s.shown;})()" % LOGO, timeout=10)
    # the Personas root opened, then its personas folder: thirty rows
    _click(browser, '#persona-roots [data-persona-root="home"]')
    browser.wait_for("Array.prototype.some.call(document.querySelectorAll('#persona-roots .pr-row[data-kind=\"folder\"]'),"
                     "function(n){return n.textContent.trim() === 'personas';})", timeout=15)
    browser.eval("Array.prototype.filter.call(document.querySelectorAll('#persona-roots .pr-row[data-kind=\"folder\"]'),"
                 "function(n){return n.textContent.trim() === 'personas';})[0].click()")
    browser.wait_for("document.querySelectorAll('#persona-roots .pr-row').length >= 30", timeout=15)
    browser.wait_for("(function(){var s=%s;return !!s && (!s.covers || s.faded);})()" % LOGO, timeout=10)
    state = browser.eval(LOGO)
    assert state["rootsScroll"] and state["rootsInView"], state
    # a short window: no room above the roots, so the logo fades
    harness.load_at(browser, world["server"].url, (1280, 420), mobile=False)
    browser.wait_for("window.PersonaRoots !== undefined", timeout=60)
    _wait(browser, '#persona-roots [data-persona-root="home"]')
    _click(browser, '#persona-roots [data-persona-root="home"]')
    browser.wait_for("document.querySelectorAll('#persona-roots .pr-row').length >= 3", timeout=15)
    browser.wait_for("(function(){var s=%s;return !!s && s.h > 0 && (!s.covers || s.faded);})()" % LOGO, timeout=10)
    assert browser.eval(LOGO)["rootsInView"]


def test_pb2_reveal_fails(world, browser):
    """Show in folder fails: the words and the path, no crash."""
    _fresh(world)
    _load(browser, world)
    _open_places(browser)
    words = "The file manager couldn't be opened. The file is at %s." % world["home"]
    _stub(browser, "/api/persona/reveal", 500, {"ok": False, "error": words, "path": world["home"]}, "POST")
    _click(browser, '[data-pl-row="home"] [data-pl-reveal]')
    _wait(browser, '[data-pl-row="home"] [data-pl-error]')
    assert _text(browser, '[data-pl-row="home"] [data-pl-error]') == words
    assert browser.eval("window.__pageErrors") == []
    _close_settings(browser)


def test_pb2_places_words(world, browser):
    """"Where your personas live", each place with Open, Show in folder and Copy path."""
    _fresh(world)
    _load(browser, world)
    _open_places(browser)
    assert _text(browser, "[data-pl] h3") == "Where your personas live"
    names = {"home": "Your HyperRelay folder", "personas": "Personas", "personalities": "Personalities",
             "roles": "Your roles", "prompts": "Prompts", "project": "This project",
             "builtin": "Built-in roles"}
    for row, name in names.items():
        sel = '[data-pl-row="%s"]' % row
        assert name in _text(browser, sel), row
        for act, word in (("open", "Open"), ("reveal", "Show in folder"), ("copy", "Copy path")):
            assert _text(browser, sel + " [data-pl-%s]" % act) == word, (row, act)
    assert "read only" in _text(browser, '[data-pl-row="builtin"]')
    _close_settings(browser)


# ------------------------------------------------------------------------ the move notice

def test_pb2_no_move_no_notice(world, browser):
    """No move happened: no notice -- even with a home and a backup named in the journal
    (b2 cont2: only `moved` decides, so its guard is the one tested)."""
    _fresh(world)
    journal = dict(_done_journal(world, at="2026-12-04T01:00:00Z"), moved=0,   # an `at` no test dismissed
                   words="Nothing to move -- there were no souls, dreams, personalities or roles yet.")
    _journal(world, journal)
    _load(browser, world)
    # the page's own check, awaited: it answers no move to show, and draws nothing
    assert browser.eval("window.PersonaMoveNotice.check()") is None
    assert not _has(browser, "[data-pm]")


def test_pb2_move_notice_words(world, browser):
    """"Your personas now live in <home>. A backup is in <backup>." with Undo."""
    _fresh(world)
    _journal(world, _done_journal(world, at="2026-12-03T21:00:00Z"))
    _load(browser, world)
    _wait(browser, "[data-pm]")
    said = _text(browser, "[data-pm]")
    want = "Your personas now live in %s. A backup is in %s." % (
        world["home"], os.path.join(world["home"], "backup-2026-12-03"))
    assert want in said, said
    assert _text(browser, "[data-pm] [data-pm-undo]") == "Undo"
    _click(browser, "[data-pm] [data-pm-close]")


def test_pb2_unbound_profile_named(world, browser):
    """A profile left bound to a missing persona: the notice names it."""
    _fresh(world)
    _journal(world, _done_journal(world, at="2026-12-03T21:10:00Z"))
    _write(os.path.join(world["relay"], "persona", "settings.json"),
           json.dumps({"home": "", "profiles": {"claude-a": "ghost"}}))
    _load(browser, world)
    _wait(browser, "[data-pm] [data-pm-lost]")
    said = _text(browser, "[data-pm] [data-pm-lost]")
    assert "Claude" in said and "ghost" in said, said
    _click(browser, "[data-pm] [data-pm-close]")


def test_pb2_notice_once(world, browser):
    """Shown once: never again after it is dismissed."""
    _fresh(world)
    _journal(world, _done_journal(world, at="2026-12-03T21:20:00Z"))
    _load(browser, world)
    _wait(browser, "[data-pm]")
    _click(browser, "[data-pm] [data-pm-close]")
    browser.wait_for("%s === null" % _q("[data-pm]"), timeout=5)
    _load(browser, world)
    time.sleep(1.5)
    assert not _has(browser, "[data-pm]")


def _notice_checked(browser):
    """Run the notice's own check to its end: 'shown' or 'none' (a condition, not a clock)."""
    browser.eval("window.__pmDone = null; window.PersonaMoveNotice.check().then(function (m) {"
                 "window.__pmDone = m ? 'shown' : 'none'; }, function () { window.__pmDone = 'error'; })")
    browser.wait_for("window.__pmDone !== null", timeout=15)
    return browser.eval("window.__pmDone")


def test_pb2_notice_once_every_device(world, browser):
    """fix1 F7: a dismissal is kept with the person's persona settings on the server, so
    another device (no local memory of it) does not show the notice again; a dismissal
    kept only on this device before the fix is carried to the server, not shown again."""
    _fresh(world)
    at = "2026-12-03T21:40:00Z"
    _journal(world, _done_journal(world, at=at))
    _load(browser, world)
    _wait(browser, "[data-pm]")
    _click(browser, "[data-pm] [data-pm-close]")
    assert _until(lambda: _api(world, "GET", "/api/persona/move").get("seen") == at), _api(world, "GET", "/api/persona/move")
    browser.eval("localStorage.removeItem('hr-persona-move-seen')")          # another device
    _load(browser, world)
    assert _notice_checked(browser) == "none" and not _has(browser, "[data-pm]")
    # dismissed on this device before the fix: carried to the server, not shown
    _fresh(world)
    at2 = "2026-12-03T21:41:00Z"
    _journal(world, _done_journal(world, at=at2))
    browser.eval("localStorage.setItem('hr-persona-move-seen', %s)" % _js(at2))
    _load(browser, world)
    assert _notice_checked(browser) == "none" and not _has(browser, "[data-pm]")
    assert _until(lambda: _api(world, "GET", "/api/persona/move").get("seen") == at2)
    # a new move: shown again
    _journal(world, _done_journal(world, at="2026-12-03T21:42:00Z"))
    _load(browser, world)
    _wait(browser, "[data-pm]")


def test_pb2_move_undo_fails(world, browser):
    """Undo of the move fails: the words, the notice stays."""
    _fresh(world)
    _journal(world, _done_journal(world, at="2026-12-03T21:30:00Z"))
    _load(browser, world)
    _wait(browser, "[data-pm]")
    _stub(browser, "/api/persona/move/undo", 500, {"ok": False, "error": "Something went wrong reading or "
                                                   "saving your personas. Nothing was changed."}, "POST")
    _click(browser, "[data-pm] [data-pm-undo]")
    _wait(browser, "[data-pm] [data-pm-error]")
    said = _text(browser, "[data-pm] [data-pm-error]")
    assert "could not be undone" in said and "Nothing was changed" in said, said
    _click(browser, "[data-pm] [data-pm-close]")


# ------------------------------------------------------- Keep this persona with <project>

def _keep_flow(browser, world, pid="banyan"):
    """Settings > Agent identity: pick, Keep this persona with <project>, read the warning."""
    _open_places(browser)
    _wait(browser, "[data-pl] [data-pl-keep] [data-pl-keep-start]")
    _choose(browser, "[data-pl-keep-pick]", pid)
    _click(browser, "[data-pl-keep] [data-pl-keep-start]")
    _wait(browser, "[data-pl-keep] [data-pl-keep-warn]")
    return _text(browser, "[data-pl-keep] [data-pl-keep-warn]")


def test_pb2_keep_words(world, browser):
    """"Its diary goes with <project>'s git" before it acts, then the words with Undo;
    Undo puts it back in the HyperRelay folder."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    _write(os.path.join(p["folder"], "SOUL.md"), "I am Banyan.\n")
    os.makedirs(os.path.join(world["project"], ".git"))
    _load(browser, world)
    warn = _keep_flow(browser, world)
    assert "Its diary goes with team-project's git" in warn, warn
    assert os.path.isdir(p["folder"])                     # nothing moved before Keep it there
    _click(browser, "[data-pl-keep] [data-pl-keep-yes]")
    _wait(browser, "[data-pl-keep] [data-pl-keep-done] [data-pl-keep-undo]")
    done = _text(browser, "[data-pl-keep] [data-pl-keep-done]")
    assert "Banyan now lives in team-project" in done and "goes with team-project's git" in done, done
    kept = os.path.join(world["project"], ".hyperrelay-shared", "personas", "banyan")
    assert _read(os.path.join(kept, "SOUL.md")) == "I am Banyan.\n"
    assert not os.path.exists(p["folder"])
    _click(browser, "[data-pl-keep] [data-pl-keep-undo]")
    browser.wait_for("%s !== null && %s.textContent.indexOf('back in your HyperRelay folder') !== -1"
                     % (_q("[data-pl-keep-done]"), _q("[data-pl-keep-done]")), timeout=15)
    assert _read(os.path.join(p["folder"], "SOUL.md")) == "I am Banyan.\n"
    assert not os.path.exists(kept)
    _close_settings(browser)


def test_pb2_keep_with_project(world, browser):
    """Kept: the places page lists it with "This project" and Move it back; the panel
    says so on the persona row; the chat still reads its soul from the project."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    _write(os.path.join(p["folder"], "SOUL.md"), "Kept words.\n")
    _load(browser, world)
    warn = _keep_flow(browser, world)
    assert "team-project has no git, so its diary is not versioned" in warn, warn
    _click(browser, "[data-pl-keep] [data-pl-keep-yes]")
    _wait(browser, '[data-pl-kept="banyan"] [data-pl-badge="project"]')
    assert _text(browser, '[data-pl-kept="banyan"] [data-pl-unkeep]') == "Move it back to your HyperRelay folder"
    _close_settings(browser)
    _open_chip(browser)
    _persona_tab(browser)
    _wait(browser, '[data-pp-row="persona"] [data-pp-kept] [data-pp-badge="project"]')
    assert ".hyperrelay-shared" in _text(browser, _row("soul") + " .pp-path")
    assert _api(world, "GET", "/api/makeup/claude-a/doc/soul").get("text") == "Kept words.\n"
    # Open the kept soul: the persona editor owns it and saves into the project's copy
    kept_soul = os.path.join(world["project"], ".hyperrelay-shared", "personas", "banyan", "SOUL.md")
    _open_part(browser, "soul")
    assert _model_text(browser) == "Kept words.\n"
    # a kept file not opened yet (the Files panel's click) is the persona editor's too
    browser.wait_for("window.PersonaFiles.owns(%s)" % _js(kept_soul.replace("SOUL.md", "DREAMS.md")), timeout=10)
    _edit(browser, "Edited in the project.\n")
    browser.eval("window.saveCurrentFile()")
    deadline = time.time() + 10
    while _read(kept_soul) != "Edited in the project.\n" and time.time() < deadline:
        time.sleep(0.1)
    assert _read(kept_soul) == "Edited in the project.\n"
    browser.eval("window.MakeupPanel.close()")
    with open(os.path.join(world["project"], ".hyperrelay"), encoding="utf-8", newline="") as fh:
        assert fh.read() == MARKER                         # the workspace marker, untouched


def test_pb2_kept_elsewhere_owned(world, browser):
    """A persona kept with ANOTHER project than the one open: the places' kept_folders
    make its files the persona editor's -- read and saved through the persona route,
    never the project file routes (which refuse a path outside the open project)."""
    from server.engine_rebuild.persona import places
    _fresh(world)
    other = os.path.join(world["tmp"], "other-project")
    soul = os.path.join(other, ".hyperrelay-shared", "personas", "oak", "SOUL.md")
    os.makedirs(os.path.dirname(soul), exist_ok=True)
    _write(soul, "Oak's words.\n")
    places.update_settings(world["relay"], lambda d: d.setdefault("kept", {}).__setitem__(
        "oak", {"project": other, "moved": True}))
    _load(browser, world)
    browser.wait_for("((window.PersonaFiles.places() || {}).kept_folders || []).length === 1", timeout=15)
    browser.eval("window.openFileInEditor(%s)" % _js(soul))   # the Files panel's open
    browser.wait_for("window.editorInstance.getModel() && window.editorInstance.getModel().getValue() === %s"
                     % _js("Oak's words.\n"), timeout=15)
    _edit(browser, "Oak, edited.\n")
    browser.eval("window.saveCurrentFile()")
    deadline = time.time() + 10
    while _read(soul) != "Oak, edited.\n" and time.time() < deadline:
        time.sleep(0.1)
    assert _read(soul) == "Oak, edited.\n"
    assert _calls(browser, "/api/persona/file", "POST")
    shutil.rmtree(other, ignore_errors=True)
    places.update_settings(world["relay"], lambda d: d.get("kept", {}).pop("oak", None))


def test_pb2_keep_no_project(world, browser):
    """No project open: the choice is not offered (and the route refuses)."""
    from server.engine_rebuild.persona import keep
    from server.engine_rebuild.persona.places import PersonaRefused
    _fresh(world)
    _persona(world, "Banyan")
    _load(browser, world)
    places = _api(world, "GET", "/api/persona/places")["places"]
    places.update(project="", project_name="", project_exists=False, project_git=False)
    _stub(browser, "/api/persona/places", 200, {"ok": True, "places": places}, "GET")
    _open_places(browser)
    assert _has(browser, "[data-pl-keep][data-pl-keep-none]")
    assert not _has(browser, "[data-pl-keep-start]")
    _close_settings(browser)
    with pytest.raises(PersonaRefused) as no:
        keep.keep(world["relay"], "banyan", None)
    assert str(no.value) == keep.NO_PROJECT


@pytest.fixture
def kenv(tmp_path, monkeypatch):
    """A relay folder, a home and a project with the workspace marker file."""
    from types import SimpleNamespace
    from server.engine_rebuild.persona import places, store
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".hyperrelay").write_text(MARKER, encoding="utf-8", newline="")
    banyan = store.create_persona(str(relay), "Banyan")
    (Path(banyan["folder"]) / "SOUL.md").write_bytes(b"I am Banyan.\n")
    (Path(banyan["folder"]) / "diary" / "2026-12-04.md").write_bytes(b"Today.\n")
    places.bind(str(relay), "claude-a", "banyan")
    return SimpleNamespace(relay=str(relay), home=home, project=str(project), banyan=Path(banyan["folder"]))


def _tree(folder):
    out = {}
    for root, _dirs, names in os.walk(folder):
        for n in names:
            p = os.path.join(root, n)
            out[os.path.relpath(p, folder)] = _read(p)
    return out


def test_pb2_keep_marker_file(kenv):
    """A FILE named .hyperrelay-shared where the folder belongs: refused, that file, the
    workspace marker and the home's persona untouched. The marker alone never blocks."""
    from server.engine_rebuild.persona import keep, places
    from server.engine_rebuild.persona.places import PersonaRefused
    before = _tree(kenv.banyan)
    blocker = Path(kenv.project) / ".hyperrelay-shared"
    blocker.write_text("not a folder", encoding="utf-8")
    with pytest.raises(PersonaRefused) as no:
        keep.keep(kenv.relay, "banyan", kenv.project)
    assert "a file named .hyperrelay-shared" in str(no.value) and "nothing was moved" in str(no.value)
    assert blocker.read_text(encoding="utf-8") == "not a folder"
    assert _tree(kenv.banyan) == before and places.kept_record(kenv.relay, "banyan") is None
    assert places.folder_paths(kenv.relay, kenv.project)["project_blocked"] is True
    blocker.unlink()
    keep.keep(kenv.relay, "banyan", kenv.project)
    assert (Path(kenv.project) / ".hyperrelay").read_text(encoding="utf-8") == MARKER
    # the editor learns the kept folder from any project (none open here)
    assert places.folder_paths(kenv.relay, None)["kept_folders"] == [
        str(Path(kenv.project) / ".hyperrelay-shared" / "personas" / "banyan")]


def test_pb2_keep_no_git(kenv):
    """A project with no git: kept, and the words say the diary is not versioned; the
    diary, the soul and the binding go with it; the makeup reader follows."""
    from server.engine_rebuild.makeup import store as mstore
    from server.engine_rebuild.persona import keep, store
    got = keep.keep(kenv.relay, "banyan", kenv.project)
    assert got["git"] is False and "has no git, so its diary is not versioned" in got["words"], got["words"]
    kept = Path(kenv.project) / ".hyperrelay-shared" / "personas" / "banyan"
    assert _tree(kept)["diary" + os.sep + "2026-12-04.md"] == "Today.\n"
    assert not kenv.banyan.exists()
    assert any(p.name.endswith("-banyan") for p in (kenv.home / "personas" / ".trash").iterdir())
    assert store.get_persona(kenv.relay, "banyan")["kept_with"] == kenv.project
    assert mstore.read_doc(kenv.relay, "claude-a", "soul") == "I am Banyan.\n"
    mstore.write_doc(kenv.relay, "claude-a", "soul", "Written in the project.\n")
    assert (kept / "SOUL.md").read_text(encoding="utf-8") == "Written in the project.\n"
    assert store.lost_bindings(kenv.relay) == []
    (Path(kenv.project) / ".git").mkdir()
    assert "goes with proj's git" in keep.kept_words("Banyan", kenv.project, keep.has_git(kenv.project))


def test_pb2_keep_twice(kenv):
    """Already kept there: said, and no second copy is made."""
    from server.engine_rebuild.persona import keep
    from server.engine_rebuild.persona.places import PersonaRefused
    keep.keep(kenv.relay, "banyan", kenv.project)
    with pytest.raises(PersonaRefused) as no:
        keep.keep(kenv.relay, "banyan", kenv.project)
    assert str(no.value) == "Banyan is already kept with proj. Nothing was copied again."
    personas = Path(kenv.project) / ".hyperrelay-shared" / "personas"
    assert sorted(p.name for p in personas.iterdir()) == ["banyan"]


def test_pb2_keep_name_taken(world, browser):
    """The project already has its own banyan: the project's wins -- the Persona row
    carries the "This project" badge (fix1 F8) -- nothing is overwritten, the home's
    stays; Undo only stops using it, and the badge goes."""
    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    home_banyan = p["folder"]
    _write(os.path.join(home_banyan, "SOUL.md"), "I am Banyan.\n")
    theirs = Path(world["project"]) / ".hyperrelay-shared" / "personas" / "banyan"
    theirs.mkdir(parents=True)
    (theirs / "SOUL.md").write_text("The team's Banyan.\n", encoding="utf-8")
    home_before = _tree(home_banyan)
    got = _api(world, "POST", "/api/persona/personas/banyan/keep", {})
    assert got.get("ok") and got["taken"] is True and "already has its own Banyan" in got["words"], got
    assert (theirs / "SOUL.md").read_text(encoding="utf-8") == "The team's Banyan.\n"
    assert _tree(home_banyan) == home_before
    listed = _api(world, "GET", "/api/persona/personas")["personas"]
    assert [(x["id"], os.path.normcase(x["kept_with"])) for x in listed] == [("banyan", os.path.normcase(world["project"]))]
    _load(browser, world)
    _open_chip(browser)
    _persona_tab(browser)
    badge = '[data-pp-row="persona"] [data-pp-kept] [data-pp-badge="project"]'
    _wait(browser, badge)
    assert _text(browser, badge) == "This project"
    back = _api(world, "POST", "/api/persona/personas/banyan/unkeep", {})
    assert back.get("ok") and "was not touched" in back["words"], back
    assert (theirs / "SOUL.md").read_text(encoding="utf-8") == "The team's Banyan.\n"
    assert os.path.normcase(_api(world, "GET", "/api/persona/personas/banyan")["persona"]["folder"]) == os.path.normcase(home_banyan)
    _open_chip(browser)
    _persona_tab(browser)
    assert not _has(browser, badge)


def test_pb2_keep_part_way(kenv, monkeypatch):
    """The copy stops part way: nothing half-written is left in the project, the home's
    folder is as it was, nothing is recorded."""
    from server.engine_rebuild.persona import keep, places
    from server.engine_rebuild.persona.places import PersonaRefused
    before = _tree(kenv.banyan)
    real = shutil.copytree

    def half(src, dst, *a, **k):
        os.makedirs(dst)
        shutil.copy2(os.path.join(src, "SOUL.md"), os.path.join(dst, "SOUL.md"))
        raise OSError("disk full")
    monkeypatch.setattr(keep.shutil, "copytree", half)
    with pytest.raises(PersonaRefused) as no:
        keep.keep(kenv.relay, "banyan", kenv.project)
    assert "could not be copied into proj, so nothing was moved" in str(no.value)
    assert not (Path(kenv.project) / ".hyperrelay-shared").exists()
    assert _tree(kenv.banyan) == before and places.kept_record(kenv.relay, "banyan") is None
    monkeypatch.setattr(keep.shutil, "copytree", real)
    keep.keep(kenv.relay, "banyan", kenv.project)
    monkeypatch.setattr(keep.shutil, "copytree", half)     # Undo stopped part way: it stays kept
    with pytest.raises(PersonaRefused) as no:
        keep.unkeep(kenv.relay, "banyan")
    assert "stays in proj" in str(no.value)
    assert not kenv.banyan.exists() and places.kept_record(kenv.relay, "banyan") is not None
    assert not [p for p in (kenv.home / "personas").iterdir() if p.name.startswith(".keep-")]


def test_pb2_keep_shares_and_guards(kenv):
    """A shared part either way is refused before anything moves; a kept persona is not
    renamed, deleted or shared, and its id is not given to a new persona."""
    from server.engine_rebuild.persona import keep, parts, store
    from server.engine_rebuild.persona.places import PersonaRefused
    store.create_persona(kenv.relay, "Scout")
    parts.set_part(kenv.relay, "scout", "dreams", "shared", "banyan")
    with pytest.raises(PersonaRefused) as no:
        keep.keep(kenv.relay, "banyan", kenv.project)
    assert str(no.value).startswith("Scout shares Banyan's dreams.")
    with pytest.raises(PersonaRefused) as no:
        keep.keep(kenv.relay, "scout", kenv.project)
    assert str(no.value).startswith("Scout's dreams are shared with Banyan. Make them its own first")
    parts.make_own(kenv.relay, "scout", "dreams")
    keep.keep(kenv.relay, "banyan", kenv.project)
    for act in (lambda: store.rename_persona(kenv.relay, "banyan", "Big Banyan"),
                lambda: store.delete_persona(kenv.relay, "banyan"),
                lambda: parts.set_part(kenv.relay, "scout", "soul", "shared", "banyan")):
        with pytest.raises(PersonaRefused) as no:
            act()
        assert "kept with" in str(no.value) or "kept with a project" in str(no.value), str(no.value)
    with pytest.raises(PersonaRefused) as no:
        store.create_persona(kenv.relay, "Banyan")
    assert "Banyan (2)" in str(no.value)
    assert keep.unkeep(kenv.relay, "banyan")["words"] == "Banyan is back in your HyperRelay folder."
    with pytest.raises(PersonaRefused) as no:
        keep.unkeep(kenv.relay, "banyan")
    assert str(no.value) == keep.NOT_KEPT


# ------------------------------------------------------------------------- the server side

class _Handler:
    """Just enough of an HTTP handler for the route functions (as test_persona_b1.py)."""
    def __init__(self, path, body=None):
        import io
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        self.rfile = io.BytesIO(data)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _route(kenv, monkeypatch, verb, path, body=None):
    from server import routes
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "relay_dir", kenv.relay)
    monkeypatch.setattr(state, "get_active_project_root", lambda: kenv.project, raising=False)
    h = _Handler(path, body)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post}[verb](h)
    assert handled, path
    return h


def test_pb2_folder_gone_says_where(kenv):
    """fix1 F5: a persona file whose whole folder is gone says where it went, never
    "Save puts it back": kept with a project -> the file's new path there; moved back
    home -> the home's path; deleted -> the trash and Undo, nothing to open; a file
    deleted alone (its folder still there) is the plain "gone" (Save puts it back)."""
    from server.engine_rebuild.persona import files, keep, store
    soul = kenv.banyan / "SOUL.md"
    alone = files.stat_file(kenv.relay, str(soul))
    assert alone["exists"] is True and "folder_gone" not in alone
    (kenv.banyan / "DREAMS.md").write_bytes(b"x")
    (kenv.banyan / "DREAMS.md").unlink()
    only_file = files.stat_file(kenv.relay, str(kenv.banyan / "DREAMS.md"))
    assert only_file["exists"] is False and only_file.get("folder_gone") is False
    keep.keep(kenv.relay, "banyan", kenv.project)
    kept = Path(kenv.project) / ".hyperrelay-shared" / "personas" / "banyan" / "SOUL.md"
    got = files.stat_file(kenv.relay, str(soul))
    assert got["exists"] is False and got["folder_gone"] is True
    assert os.path.normcase(got["moved_to"]) == os.path.normcase(str(kept)) and got["how"] == "kept"
    assert got["words"] == ("Banyan is now kept with proj, so this file moved there. Open it there to keep "
                            "editing; your words here are not saved yet."), got["words"]
    keep.unkeep(kenv.relay, "banyan")
    back = files.stat_file(kenv.relay, str(kept), kenv.project)   # the open project, as the route sends
    assert back["folder_gone"] is True and back["how"] == "home"
    assert os.path.normcase(back["moved_to"]) == os.path.normcase(str(soul))
    assert "moved back to your HyperRelay folder" in back["words"]
    store.delete_persona(kenv.relay, "banyan")
    gone = files.stat_file(kenv.relay, str(soul))
    assert gone["folder_gone"] is True and gone["how"] == "deleted" and gone["moved_to"] == ""
    assert gone["words"] == ("Banyan was deleted, so this file is in the trash in your HyperRelay folder. "
                             "Undo the delete in the Persona panel, then save; your words here are not saved yet."), gone["words"]
    stray = files.stat_file(kenv.relay, str(kenv.home / "personalities" / "gone" / "x.md"))
    assert stray["folder_gone"] is True and stray["how"] == "" and stray["moved_to"] == ""
    assert "Save cannot put it back" in stray["words"] and "Save puts it back" not in stray["words"]


def test_pb2_route_bound(kenv, monkeypatch):
    """GET personas?agent_id= adds the profile's persona as ``bound`` (None when it has
    none); without agent_id there is no ``bound``."""
    h = _route(kenv, monkeypatch, "GET", "/api/persona/personas?agent_id=claude-a")
    assert h.status == 200 and h.reply()["bound"] == "banyan"
    h = _route(kenv, monkeypatch, "GET", "/api/persona/personas?agent_id=gem-b")
    assert h.reply()["bound"] is None
    assert "bound" not in _route(kenv, monkeypatch, "GET", "/api/persona/personas").reply()


def test_pb2_route_file_folder(kenv, monkeypatch):
    """A folder through the file route: its .md pages newest first and its folders by
    name, never its dot folders or other files (the Files panel's Personas rows)."""
    diary = kenv.banyan / "diary"
    (diary / "2026-12-01.md").write_bytes(b"old")
    os.utime(diary / "2026-12-01.md", (1_000_000, 1_000_000))
    (diary / "notes.txt").write_bytes(b"not a page")
    (diary / "May").mkdir()
    (diary / ".hidden").mkdir()
    h = _route(kenv, monkeypatch, "GET", "/api/persona/file?path=" + urllib.parse.quote(str(diary)))
    got = h.reply()
    assert h.status == 200 and got["folder"] is True
    assert [p["name"] for p in got["pages"]] == ["2026-12-04.md", "2026-12-01.md"]
    assert [f["name"] for f in got["folders"]] == ["May"]
    h = _route(kenv, monkeypatch, "GET", "/api/persona/file?path=" + urllib.parse.quote(str(kenv.home / "personas")))
    assert [f["name"] for f in h.reply()["folders"]] == ["banyan"]          # never .trash
    gone = kenv.banyan / "DREAMS.md"
    h = _route(kenv, monkeypatch, "GET", "/api/persona/file?meta=1&path=" + urllib.parse.quote(str(gone)))
    assert h.reply()["exists"] is False


def test_pb2_file_route_walls(kenv, monkeypatch):
    """The file route is the person's only: walled from the AI's tools (its row) and a
    save sent as the AI is refused, the file untouched; a stale save answers 409."""
    from server.engine_rebuild.confinement.person_only_routes import person_only_route_for
    assert person_only_route_for("/api/persona/file") == "/api/persona/file"
    assert person_only_route_for("/api/persona/file?path=x") == "/api/persona/file"
    soul = kenv.banyan / "SOUL.md"
    h = _route(kenv, monkeypatch, "POST", "/api/persona/file", {"path": str(soul), "text": "AI words", "actor": "ai"})
    assert h.status == 403 and soul.read_bytes() == b"I am Banyan.\n"
    h = _route(kenv, monkeypatch, "POST", "/api/persona/file?actor=ai", {"path": str(soul), "text": "AI words"})
    assert h.status == 403 and soul.read_bytes() == b"I am Banyan.\n"
    h = _route(kenv, monkeypatch, "POST", "/api/persona/file", {"path": str(soul), "text": "new", "base_mtime_ns": 1})
    assert h.status == 409 and h.reply()["changed"] is True and h.reply()["mtime_ns"] == soul.stat().st_mtime_ns
    assert h.reply()["stamp"] == str(soul.stat().st_mtime_ns)
    builtin = Path(__import__("server.engine_rebuild.persona.places", fromlist=["x"]).BUILTIN_ROLES_DIR) / "worker.md"
    h = _route(kenv, monkeypatch, "POST", "/api/persona/file", {"path": str(builtin), "text": "x"})
    assert h.status == 403 and "read only" in h.reply()["error"]
    h = _route(kenv, monkeypatch, "POST", "/api/persona/personas/banyan/keep", {})
    assert h.status == 200 and h.reply()["taken"] is False
    h = _route(kenv, monkeypatch, "POST", "/api/persona/personas/banyan/keep", {"actor": "ai"})
    assert h.status == 403
    h = _route(kenv, monkeypatch, "POST", "/api/persona/personas/banyan/unkeep", {})
    assert h.status == 200 and soul.read_bytes() == b"I am Banyan.\n"


def test_pb2_file_route_confined(tmp_path, monkeypatch):
    """The editor's read and save reach only the persona places: a built-in role is never
    written, a path outside is refused, a stale save answers Changed."""
    from server.engine_rebuild.persona import files, places
    from server.engine_rebuild.persona.places import PersonaRefused
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    (home / "personas" / "banyan").mkdir(parents=True)
    soul = home / "personas" / "banyan" / "SOUL.md"
    soul.write_bytes(b"hi\n")
    got = files.read_file(str(relay), str(soul))
    assert got["text"] == "hi\n" and got["read_only"] is False
    saved = files.write_file(str(relay), str(soul), "new\n", got["mtime_ns"])
    assert soul.read_text(encoding="utf-8") == "new\n" and saved["mtime_ns"]
    with pytest.raises(files.Changed):
        files.write_file(str(relay), str(soul), "stale\n", got["mtime_ns"])
    assert soul.read_text(encoding="utf-8") == "new\n"
    # the stamp is the exact mtime_ns as a string; a browser's double of the number is not
    big = 1796371906671976100   # a real 100 ns NTFS stamp no double holds exactly
    os.utime(soul, ns=(big, big))
    if soul.stat().st_mtime_ns == big:   # the filesystem kept it to the nanosecond
        got = files.read_file(str(relay), str(soul))
        assert got["stamp"] == str(big) == files.stat_file(str(relay), str(soul))["stamp"]
        with pytest.raises(files.Changed):
            files.write_file(str(relay), str(soul), "rounded\n", int(float(big)))
        assert files.write_file(str(relay), str(soul), "exact\n", got["stamp"])["stamp"].isdigit()
        assert soul.read_text(encoding="utf-8") == "exact\n"
    builtin = places.BUILTIN_ROLES_DIR / "reviewer.md"
    assert files.read_file(str(relay), str(builtin))["read_only"] is True
    with pytest.raises(PersonaRefused) as no:
        files.write_file(str(relay), str(builtin), "x")
    assert "read only" in str(no.value)
    outside = tmp_path / "elsewhere.md"
    outside.write_text("secret", encoding="utf-8")
    for bad in (str(outside), str(home / "personas" / "banyan" / "persona.json"), "relative.md"):
        with pytest.raises(PersonaRefused):
            files.write_file(str(relay), bad, "x")
    with pytest.raises(PersonaRefused):
        files.read_file(str(relay), str(outside))
    assert outside.read_text(encoding="utf-8") == "secret"


def test_pb2_save_other_drive_refused(tmp_path, monkeypatch):
    """fix1 F1: a save name carrying a drive or a ':' never leaves the persona places
    through the join (``<folder>\\D:x.md`` would land on another drive; ``x:y.md`` in a
    stream of x): refused in words before any write, nothing written anywhere; an
    ordinary name in the same folder still saves."""
    from server.engine_rebuild.persona import files, places
    from server.engine_rebuild.persona.places import PersonaRefused
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    folder = home / "personas" / "banyan"
    folder.mkdir(parents=True)
    other = "Q:" if os.name == "nt" else ""
    before = sorted(p.name for p in folder.iterdir())
    for name in (other + "x.md", "x:y.md", "SOUL.md:evil.md"):
        if not name:
            continue
        with pytest.raises(PersonaRefused) as no:
            files.write_file(str(relay), str(folder) + os.sep + name, "escaped\n")
        assert str(no.value) == files.BAD_NAME == "Not saved: that name cannot be used.", (name, str(no.value))
    assert sorted(p.name for p in folder.iterdir()) == before
    assert not list(tmp_path.rglob("*y.md")) and not (tmp_path / "x.md").exists()
    # the joined path's folder must be the checked folder (the second wall, alone)
    assert files._inside_folder(str(folder), str(folder / "ok.md")) is True
    assert files._inside_folder(str(folder), str(tmp_path / "ok.md")) is False
    assert files._inside_folder(str(folder), "Q:ok.md") is False
    files.write_file(str(relay), str(folder / "ok.md"), "fine\n")
    assert (folder / "ok.md").read_text(encoding="utf-8") == "fine\n"


def test_pb2_file_route_locked_personality(tmp_path, monkeypatch):
    """A locked personality changes only its lock line through the editor's save."""
    from server.engine_rebuild.persona import files, places
    from server.engine_rebuild.persona.places import PersonaRefused
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    (home / "personalities").mkdir(parents=True)
    f = home / "personalities" / "calm.md"
    locked = "---\nname: Calm\nlocked: true\n---\n\nSlow and kind.\n"
    f.write_text(locked, encoding="utf-8")
    with pytest.raises(PersonaRefused) as no:
        files.write_file(str(relay), str(f), locked.replace("Slow", "Fast"))
    assert "locked" in str(no.value)
    files.write_file(str(relay), str(f), "---\nname: Calm\n---\n\nSlow and kind.\n")
    assert "locked" not in f.read_text(encoding="utf-8")


def test_pb2_delete_locked_personality(tmp_path, monkeypatch):
    """b2 cont2 (the old panel's lock): the list says a personality is locked, and Delete
    is refused in words while it is, the file untouched; unlocked, Delete works."""
    from server.engine_rebuild.persona import library, places
    from server.engine_rebuild.persona.places import PersonaRefused
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    (home / "personalities").mkdir(parents=True)
    f = home / "personalities" / "calm.md"
    locked = "---\nname: Calm\nlocked: true\n---\n\nSlow and kind.\n"
    f.write_text(locked, encoding="utf-8")
    (home / "personalities" / "loud.md").write_text("---\nname: Loud\n---\n\nLoud.\n", encoding="utf-8")
    got = {e["id"]: e for e in library.list_entries(str(relay), "personalities")}
    assert got["calm"]["locked"] is True and got["loud"]["locked"] is False
    assert all("locked" not in e for e in library.list_entries(str(relay), "roles"))
    with pytest.raises(PersonaRefused) as no:
        library.delete_entry(str(relay), "personalities", "calm")
    assert "locked" in str(no.value) and f.read_text(encoding="utf-8") == locked
    f.write_text("---\nname: Calm\n---\n\nSlow and kind.\n", encoding="utf-8")
    undo = library.delete_entry(str(relay), "personalities", "calm")
    assert not f.exists() and undo["kind"] == "delete_entry"
    library.undo_delete_entry(str(relay), "personalities", undo["trash"])
    assert f.exists()


def test_pb2_lock_line_only(tmp_path, monkeypatch):
    """fix1 F2 (the server half): a save that sends only the lock switch changes only the
    front-matter ``locked`` line -- the name, the description, any other line the person
    wrote and the words stay byte for byte; a file never written is refused, nothing made."""
    from server.engine_rebuild.persona import library, places
    from server.engine_rebuild.persona.places import PersonaRefused
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    (home / "personalities").mkdir(parents=True)
    f = home / "personalities" / "calm.md"
    before = "---\nname: Calm\ndescription: Slow\ntags: quiet, kind\n---\n\nSlow and kind.\n\nTwo lines.\n"
    f.write_text(before, encoding="utf-8", newline="")
    got = library.save_entry(str(relay), "personalities", {"locked": True}, eid="calm")
    assert got["locked"] is True
    locked = f.read_text(encoding="utf-8")
    assert locked == "---\nname: Calm\ndescription: Slow\ntags: quiet, kind\nlocked: true\n---\n\nSlow and kind.\n\nTwo lines.\n", locked
    with pytest.raises(PersonaRefused):          # locked: the words are not saved
        library.save_entry(str(relay), "personalities", {"name": "Calm", "text": "Fast."}, eid="calm")
    library.save_entry(str(relay), "personalities", {"locked": False}, eid="calm")
    assert f.read_text(encoding="utf-8") == before
    with pytest.raises(PersonaRefused) as no:
        library.save_entry(str(relay), "personalities", {"locked": True}, eid="never")
    assert str(no.value) == library.NO_SUCH_ENTRY and not (home / "personalities" / "never.md").exists()


def test_pb2_prompt_readers_follow_the_library(tmp_path, monkeypatch):
    """The personality and role prompt readers read the persona library, so Open's edits
    reach the prompt; roles.json keeps its own ids; "no role" is never a file."""
    from types import SimpleNamespace
    from server.engine_rebuild.makeup import sections
    from server.engine_rebuild.persona import places
    from server.engine_rebuild import dynamic_registry
    relay = tmp_path / "relay"
    relay.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    (home / "personalities").mkdir(parents=True)
    (home / "personalities" / "calm.md").write_text("---\nname: Calm\n---\n\nSlow and kind.\n", encoding="utf-8")
    (home / "roles").mkdir()
    (home / "roles" / "tester.md").write_text("Run the checks.\n", encoding="utf-8")
    (home / "roles" / "default.md").write_text("Never read.\n", encoding="utf-8")
    (relay / "roles.json").write_text(json.dumps({"coder": {"system_instruction": "Write code."}}), encoding="utf-8")
    entry = sections._personality(SimpleNamespace(relay_dir=str(relay), project_root=None), "calm")
    assert entry["name"] == "Calm" and entry["text"].strip() == "Slow and kind." and entry["enabled"]

    def role(rid):
        ctx = SimpleNamespace(role_id=rid, makeup=None, relay_dir=str(relay), project_root=None)
        return dynamic_registry._build_agent_role(ctx)
    assert role("tester") == "Run the checks."
    assert role("coder") == "Write code."
    assert "supervisor" in role("supervisor").lower()
    assert role("default") is None
    assert role("nothing-here") is None


# ---------------------------------------------------------------------------- the pictures

@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_pb2_shots(world, browser, scheme):
    """The Persona part, the read-only role in the editor, Settings > Agent identity (the
    places and Keep this persona with <project>) and the move notice, at 1280 and 390 px,
    light and dark (.playwright-mcp/persona-b2/). Each shot is paired with a DOM read of
    what it shows."""
    os.makedirs(SHOTS, exist_ok=True)

    def shot(name):
        browser.screenshot(os.path.join(SHOTS, "%s-%s.png" % (name, scheme)))

    def notice(minute):
        _journal(world, _done_journal(world, at="2026-12-03T2%s:%s:00Z" % (minute, "00" if scheme == "dark" else "30")))

    def keep_in_view():
        _wait(browser, "[data-pl] [data-pl-keep]")
        browser.eval("%s.scrollIntoView({block: 'start'})" % _q("[data-pl] [data-pl-keep]"))
        assert "Keep" in _text(browser, "[data-pl] [data-pl-keep]")

    _fresh(world)
    _persona(world, "Banyan")
    _write(os.path.join(world["home"], "personas", "banyan", "SOUL.md"), "## Who I am\nCalm, curious, kind.\n")
    _persona(world, "Scout", bind="claude-a")
    _api(world, "POST", "/api/persona/personas/scout/part", {"part": "dreams", "source": "shared", "with": "banyan"})
    _role(world, "claude-a", "supervisor")
    notice("2")
    _load(browser, world, DESKTOP, scheme)
    _wait(browser, "[data-pm]")
    assert "Your personas now live in" in _text(browser, "[data-pm]")
    shot("desktop-move-notice")
    _click(browser, "[data-pm] [data-pm-close]")
    _role(world, "claude-a", "supervisor")
    _open_chip(browser)
    _persona_tab(browser)
    assert _text(browser, '[data-mkp-tab="who"]').startswith("Persona")
    shot("desktop-persona")
    _open_part(browser, "role")
    _wait(browser, "#persona-file-bar [data-pf-dup]")
    browser.eval("window.MakeupPanel.close()")
    assert "Built-in role -- read only" in _bar(browser)
    shot("desktop-editor-builtin-role")
    _open_places(browser)
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q('[data-setting-id="advanced.persona-places"]'))
    shot("desktop-settings-places")
    keep_in_view()
    shot("desktop-settings-keep")
    _close_settings(browser)
    notice("3")
    _load(browser, world, PHONE, scheme, role="supervisor")
    _wait(browser, "[data-pm]")
    assert "Your personas now live in" in _text(browser, "[data-pm]")
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    shot("phone-move-notice")
    _click(browser, "[data-pm] [data-pm-close]")
    _pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    _click(browser, '[data-mkp-acc="who"]')
    _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
    shot("phone-persona")
    assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
    small = browser.eval("""(function(){var out=[];document.querySelectorAll('#hr-sheet-body [data-pp] button,'
      + '#hr-sheet-body [data-pp] select').forEach(function(b){if(b.offsetParent===null) return;
      var r=b.getBoundingClientRect(); if(r.height<44) out.push((b.textContent||b.getAttribute('aria-label')||'')
      .trim().slice(0, 30) + ' ' + Math.round(r.height));});return out;})()""")
    assert small == [], small
    assert not _has(browser, "#hr-sheet-body [data-pp] [data-pp-reveal]")
    # the built-in role from the phone: the phone's Files editor, read only, Duplicate to edit
    _click(browser, '#hr-sheet-body [data-pp-part="role"] [data-pp-open]')
    _wait(browser, "#persona-file-bar [data-pf-dup]", timeout=30)
    assert "Built-in role -- read only" in _bar(browser)
    assert browser.eval("window.editorInstance.getOption(monaco.editor.EditorOption.readOnly)") is True
    shot("phone-editor-builtin-role")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    _open_places(browser)
    shot("phone-settings-places")
    keep_in_view()
    shot("phone-settings-keep")
    _close_settings(browser)


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_pb2_fix1_shots(world, browser, scheme):
    """fix1: the Persona part with the Lock button and "Not saved yet", and the Files
    panel with the Personas roots clear of the logo, at 1280 and 390 px, light and dark
    (.playwright-mcp/persona-b2/fix1-*). Each shot is paired with a DOM read of what it shows."""
    os.makedirs(SHOTS, exist_ok=True)

    def shot(name):
        browser.screenshot(os.path.join(SHOTS, "fix1-%s-%s.png" % (name, scheme)))

    def logo_ok():
        state = browser.eval(LOGO)
        return state is None or state["h"] == 0 or not state["covers"] or state["faded"]

    _fresh(world)
    p = _persona(world, "Banyan", bind="claude-a")
    _write(os.path.join(p["folder"], "SOUL.md"), "## Who I am\nCalm, curious, kind.\n")
    _write(os.path.join(world["home"], "personalities", "calm.md"), "---\nname: Calm\n---\n\nSlow and kind.\n")
    for size, tag in ((DESKTOP, "desktop"), (PHONE, "phone")):
        _load(browser, world, size, scheme)
        browser.eval("sessionStorage.clear()")
        if tag == "desktop":
            _open_chip(browser)
            _persona_tab(browser)
            root = ""
        else:
            _pick_agent(browser, "claude-a")
            browser.eval("document.getElementById('hr-bar-model').click()")
            _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
            _click(browser, '[data-mkp-acc="who"]')
            _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
            root = "#hr-sheet-body "
        pers = root + _row("personality")
        browser.wait_for("%s !== null" % _q(pers + ' [data-pp-pers] option[value="calm"]'), timeout=15)
        _choose(browser, pers + " [data-pp-pers]", "calm")
        _wait(browser, pers + ' [data-pp-pers-lock="calm"]')
        # unsaved words in the soul, kept over a reload
        _click(browser, root + _row("soul") + " [data-pp-open]")
        browser.wait_for("(function(){var t=document.getElementById('active-tab-name');"
                         "return t && /SOUL\.md$/i.test(t.getAttribute('data-full-path') || '');})()", timeout=60)
        real = browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')")
        _edit(browser, "## Who I am\nCalm, curious, kind -- and learning.\n")
        browser.wait_for("sessionStorage.getItem(window.PersonaFiles.draftKey(%s)) !== null" % _js(real), timeout=10)
        _load(browser, world, size, scheme, keep_words=True)
        if tag == "desktop":
            _open_chip(browser)
            _persona_tab(browser)
        else:
            _pick_agent(browser, "claude-a")
            browser.eval("document.getElementById('hr-bar-model').click()")
            _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
            _click(browser, '[data-mkp-acc="who"]')
            _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
        assert _text(browser, root + _row("soul") + " [data-pp-unsaved]") == UNSAVED
        assert _text(browser, pers + " [data-pp-pers-lock]") == "Lock"
        browser.eval("%s.scrollIntoView({block: 'start'})" % _q(root + _row("soul")))
        shot(tag + "-persona-unsaved")
        browser.eval("%s.scrollIntoView({block: 'center'})" % _q(pers))
        shot(tag + "-persona-lock")
        if tag == "phone":
            assert browser.eval("document.documentElement.scrollWidth <= window.innerWidth + 1")
            browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
            browser.eval("window.PhoneShell.show('files')")
        else:
            browser.eval("window.MakeupPanel.close()")
        _wait(browser, '#persona-roots [data-persona-root="home"]')
        _click(browser, '#persona-roots [data-persona-root="home"]')
        browser.wait_for("document.querySelectorAll('#persona-roots .pr-row').length >= 2", timeout=15)
        browser.wait_for("(function(){var s=%s;return !s || s.h === 0 || !s.covers || s.faded;})()" % LOGO, timeout=10)
        assert logo_ok()
        shot(tag + "-files-roots")
        browser.eval("sessionStorage.clear()")
