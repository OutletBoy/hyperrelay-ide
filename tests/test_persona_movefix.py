"""persona-movefix -- the move notice never covers the chat box; a test server never
writes the person's move record.

Every cell of the plan's "Inputs and their classes (persona-movefix)" table is a test
here under the name the cell gives (docs/PLANS/ide-chat-experience/
2026-12-02-persona-redesign-the-who-it-is-panel.md, section persona-movefix), plus the
edge cases hunted beyond it. Every test builds its own relay folder and persona home in
temp folders: the tree's own relay/ and the person's ~/HyperRelay are never read or
touched.

1. A test server never runs the move against a relay folder it did not make: the
   harness starts every server with HYPERRELAY_PERSONA_MOVE=off, the start hook in
   server/background_services.py reads it, and tests/conftest.py sets it for every
   other test server a test process starts.
2. The record names its home: a done (or stopped) record whose home is not today's
   persona home is "not this home's move"; the next start re-runs the move into today's
   home in adopt mode, nothing duplicated.
3. The notice sits at the top of the chat pane, in the page's flow: it covers no
   control at 1280 or 390, and keeps Undo and Dismiss.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, REPO)

import lib_phone_shell_harness as harness   # noqa: E402
from server.engine_rebuild.persona import migrate, places   # noqa: E402
from server.engine_rebuild.persona.places import PersonaRefused   # noqa: E402
from server.engine_rebuild.persona.store import PART_FILES   # noqa: E402

SWITCH = "HYPERRELAY_PERSONA_MOVE"
PHONE = (390, 844)
DESKTOP = (1280, 800)
SHOTS = os.path.join(REPO, ".playwright-mcp", "persona-movefix")


# ===========================================================================
# 2. The record names its home (migrate.py, no server)
# ===========================================================================

@pytest.fixture
def env(tmp_path, monkeypatch):
    """A temp relay folder holding today's old files, and today's persona home B."""
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setattr(places, "default_home", lambda: tmp_path / "default-home")
    (relay / "makeup" / "mk-01").mkdir(parents=True)
    (relay / "makeup" / "mk-01" / "soul.md").write_text("Calm and steady.", encoding="utf-8")
    (relay / "makeup" / "mk-01" / "dreams.md").write_text("A great IDE.", encoding="utf-8")
    (relay / "personalities.json").write_text(json.dumps({"version": 1, "personalities": [
        {"id": "patient-teacher", "name": "Patient teacher", "description": "Step by step.",
         "text": "Explain slowly.", "enabled": True, "locked": False}]}), encoding="utf-8")
    (relay / "roles.json").write_text(json.dumps({
        "default": {"name": "Default (No Role)", "system_instruction": ""},
        "game_developer": {"name": "Game developer", "system_instruction": "You build games."}}),
        encoding="utf-8")
    home = tmp_path / "home"
    places.set_home(str(relay), str(home))
    return SimpleNamespace(tmp=tmp_path, relay=str(relay), home=home, other=tmp_path / "temp-home")


PROFILES = {"mk-01": "Banyan"}


def _leak(env):
    """The person's move ran into today's home B; then a test server, sharing the relay
    folder with a throwaway home A, wrote its own record naming A (the found leak)."""
    first = migrate.run(env.relay, PROFILES)
    assert first["state"] == "done" and first["home"] == str(env.home)
    os.remove(migrate._journal_path(env.relay))
    places.set_home(env.relay, str(env.other))
    leaked = migrate.run(env.relay, PROFILES)
    assert leaked["state"] == "done" and leaked["home"] == str(env.other)
    places.set_home(env.relay, str(env.home))        # today's home is the person's again


def _tree(home: Path) -> list[str]:
    """Every persona folder and library file in *home* (backups and the trash aside)."""
    out = []
    for sub in ("personas", "personalities", "roles"):
        folder = home / sub
        if folder.is_dir():
            out += sorted(f"{sub}/{p.name}" for p in folder.iterdir())
    return out


def test_pmf_no_record_runs(env):
    """No record: the move runs as today, into today's home, and the record names it."""
    assert migrate.status(env.relay) == {"state": "not_started"}
    journal = migrate.run(env.relay, PROFILES)
    assert journal["state"] == "done" and journal["home"] == str(env.home)
    assert (env.home / "personas" / "banyan" / PART_FILES["soul"]).read_text(encoding="utf-8") == "Calm and steady."
    assert migrate.status(env.relay)["home"] == str(env.home)


def test_pmf_torn_as_before(env):
    """A torn record: today's rule -- kept aside, the move re-planned from the old store."""
    path = migrate._journal_path(env.relay)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"state": "do', encoding="utf-8")
    assert migrate.status(env.relay) == {"state": "torn"}
    journal = migrate.run(env.relay, PROFILES)
    assert journal["state"] == "done" and journal["adopt"] is True and journal["home"] == str(env.home)
    assert list(path.parent.glob("migration.json.torn-*"))


def test_pmf_other_home_readopts(env):
    """A record whose home is another folder: re-run into today's home in adopt mode --
    what is already there and the same is kept, nothing duplicated; the record names
    today's home, and the other record is kept aside (nothing lost)."""
    _leak(env)
    before = _tree(env.home)
    assert migrate.status(env.relay)["state"] == "other_home"
    journal = migrate.run(env.relay, PROFILES)
    assert journal["state"] == "done" and journal["home"] == str(env.home) and journal["adopt"] is True
    assert _tree(env.home) == before, "the re-run duplicated what was already there"
    assert not journal["renamed"]
    assert places.bound_persona(env.relay, "mk-01") == "banyan"
    assert migrate.status(env.relay)["home"] == str(env.home)
    assert list(migrate._journal_path(env.relay).parent.glob("migration.json.other-home-*"))
    assert migrate.run(env.relay, PROFILES) == journal                 # a second start: once


def test_pmf_deleted_home_readopts(env):
    """A record for a deleted temp folder: never drives the notice or Undo, never makes
    that folder again, and the next start re-runs into today's home."""
    _leak(env)
    shutil.rmtree(env.other)
    seen = migrate.status(env.relay)
    assert seen["state"] != "done" and "home" not in seen              # the notice reads only done
    with pytest.raises(PersonaRefused) as caught:
        migrate.undo(env.relay)
    assert str(caught.value) == migrate.NOT_DONE_WORDS
    assert not env.other.exists()
    journal = migrate.run(env.relay, PROFILES)
    assert journal["state"] == "done" and journal["home"] == str(env.home)
    assert not env.other.exists()
    assert "banyan-2" not in str(_tree(env.home))


def test_pmf_rerun_resumes(env, monkeypatch):
    """The re-run into today's home stopped part way: the next start finishes it there."""
    _leak(env)
    before = _tree(env.home)
    count = {"n": 0}

    def stop(item):
        count["n"] += 1
        if count["n"] == 2:
            raise OSError("power cut")
    monkeypatch.setattr(migrate, "_after_item", stop)
    stopped = migrate.run(env.relay, PROFILES)
    assert stopped["state"] == "running" and stopped["home"] == str(env.home)
    monkeypatch.setattr(migrate, "_after_item", None)
    done = migrate.run(env.relay, PROFILES)
    assert done["state"] == "done" and done["home"] == str(env.home)
    assert _tree(env.home) == before


def test_pmf_readopt_keeps_edited_persona(env):
    """Hunted: the person's persona was written since the move (the AI's dreams). The
    re-run keeps it as it is and never makes a "Banyan (2)" beside it."""
    _leak(env)
    dreams = env.home / "personas" / "banyan" / PART_FILES["dreams"]
    dreams.write_text("Dreamt since the move.", encoding="utf-8")
    before = _tree(env.home)
    journal = migrate.run(env.relay, PROFILES)
    assert journal["state"] == "done" and journal["home"] == str(env.home)
    assert _tree(env.home) == before and not journal["renamed"]
    assert dreams.read_text(encoding="utf-8") == "Dreamt since the move."
    assert places.bound_persona(env.relay, "mk-01") == "banyan"


def test_pmf_undone_kept_across_homes(env):
    """Hunted: an Undo is the person's choice and holds in any home -- a record that says
    undone is never re-run into another home unless asked."""
    places.set_home(env.relay, str(env.other))
    migrate.run(env.relay, PROFILES)
    migrate.undo(env.relay)
    places.set_home(env.relay, str(env.home))
    assert migrate.status(env.relay)["state"] == "undone"
    assert migrate.run(env.relay, PROFILES)["state"] == "undone"
    assert _tree(env.home) == []


def test_pmf_dry_run_other_home(env):
    """Hunted: the dry run of a record for another home says what the re-run would do,
    in adopt mode (nothing already there counted twice), writing nothing."""
    _leak(env)
    plan = migrate.plan(env.relay, PROFILES)
    assert plan["state"] == "would_move" and plan["home"] == str(env.home)
    assert not any("banyan-2" in f["to"] for f in plan["files"])
    assert migrate.status(env.relay)["state"] == "other_home"


def test_pmf_notice_names_real_home(env):
    """What the notice reads after the re-run names the person's real home, never the
    temp folder the leaked record named."""
    _leak(env)
    shutil.rmtree(env.other)
    migrate.run(env.relay, PROFILES)
    move = migrate.status(env.relay)
    assert move["state"] == "done" and move["home"] == str(env.home)
    assert str(env.other) not in json.dumps(move)
    assert str(env.home) in move["words"]


# ===========================================================================
# 1. A test server never runs the move (the start hook and the harness)
# ===========================================================================

def _start_hook(tmp_path, monkeypatch):
    from server import background_services as bg
    monkeypatch.setattr(bg, "start_search_and_music", lambda *a, **k: None)
    monkeypatch.setattr(bg, "start_skill_ecosystem", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(migrate, "run", lambda relay, profiles: calls.append(relay))
    bg.start_after_listen(str(tmp_path), str(tmp_path), str(tmp_path), str(tmp_path),
                          agent_manager=lambda _relay: None, model_list_timer=False,
                          persona_move=True).join(30)
    return calls


def test_pmf_start_hook_switch_off(tmp_path, monkeypatch):
    """The start hook reads the switch: off, no move even for the real server's call."""
    monkeypatch.setenv(SWITCH, "off")
    assert _start_hook(tmp_path, monkeypatch) == []


def test_pmf_start_hook_switch_absent(tmp_path, monkeypatch):
    """The other way: no switch (the person's own IDE), the move runs at start."""
    monkeypatch.delenv(SWITCH, raising=False)
    assert _start_hook(tmp_path, monkeypatch) == [str(tmp_path)]


def test_pmf_harness_env_switch(monkeypatch):
    """The harness hands every server it starts the switch, whatever env it was given."""
    seen = {}

    class Stop(Exception):
        pass

    def popen(argv, **options):
        seen.update(options["env"])
        raise Stop()
    monkeypatch.setattr(harness.owned_process, "popen", popen)
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    srv = harness.Server(REPO)
    with pytest.raises(Stop):
        srv._launch("hr-pmf-env-", "pass", env=env)
    srv.log.close()
    os.remove(srv.log_path)
    if getattr(srv, "persona_home", ""):
        harness.remove_tree(srv.persona_home)
    assert seen.get(SWITCH) == "off"


def test_pmf_every_test_process_switched_off():
    """tests/conftest.py: every server any test starts inherits the switch, harness or not."""
    assert os.environ.get(SWITCH) == "off"


# ===========================================================================
# The real server and the real page
# ===========================================================================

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
os.chdir(os.environ["HR_PMF_USERDATA"])
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(repo, "server.py"), run_name="__main__")
'''


class _Server(harness.Server):
    def __init__(self, project_root, userdata):
        super().__init__(project_root)
        self.userdata = userdata

    def start(self, timeout=180.0):
        env = dict(os.environ, HR_PMF_USERDATA=self.userdata)
        env.pop("HYPERRELAY_PERSONA_HOME", None)   # the harness gives this server its own home
        env.pop(SWITCH, None)                      # the harness alone must switch the move off
        return self._launch("hr-pmf-srv-", _LAUNCHER, env=env, timeout=timeout)


@pytest.fixture(scope="module")
def world():
    tmp = tempfile.mkdtemp(prefix="hr-pmf-")
    userdata = os.path.join(tmp, "userdata")
    relay = os.path.join(userdata, "relay")
    # today's old files: a move at start WOULD have something to do
    os.makedirs(os.path.join(relay, "makeup", "mk-01"))
    with open(os.path.join(relay, "makeup", "mk-01", "soul.md"), "w", encoding="utf-8") as fh:
        fh.write("Calm and steady.")
    project = harness.make_project()
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as fh:
        json.dump({"last_project": project}, fh)
    srv = _Server(project, userdata)
    srv.start()
    try:
        yield {"server": srv, "relay": relay, "tmp": tmp, "home": srv.persona_home}
    finally:
        srv.stop()
        harness.cleanup_project(project)
        shutil.rmtree(tmp, ignore_errors=True)


def _journal_file(world):
    return os.path.join(world["relay"], "persona", "migration.json")


def _until(fn, timeout=30.0):
    end = time.time() + timeout
    while True:
        got = fn()
        if got or time.time() > end:
            return got
        time.sleep(0.1)


def test_pmf_harness_never_moves(world):
    """A server the harness starts never runs the move: its relay folder holds a soul to
    move, yet after the start hook has run there is no record and nothing in its home."""
    srv = world["server"]

    def settled():
        with open(srv.log_path, encoding="utf-8", errors="replace") as fh:
            return "Persona move off" in fh.read() or os.path.exists(_journal_file(world))
    assert _until(settled, 60), srv.tail()
    assert not os.path.exists(_journal_file(world)), "the test server ran the move"
    assert not os.path.isdir(os.path.join(world["home"], "personas")) or \
        not os.listdir(os.path.join(world["home"], "personas"))


def _chrome():
    from cdp.driver import Chrome, find_chrome
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    return Chrome()


# One browser per width, never resized: a page loaded right after a phone-to-desktop
# switch can boot at the old size and stall (tests/lib_phone_shell_harness.py load_at);
# it did once here (test_pmf_dismiss_survives_reload, 90 s with no IDE), so no test
# here switches a page's size at all.
@pytest.fixture(scope="module")
def desk(world):
    with _chrome() as chrome:
        yield chrome


@pytest.fixture(scope="module")
def phone(world):
    with _chrome() as chrome:
        yield chrome


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _fresh(world, home=""):
    """No record and today's home as given (blank: the server's own throwaway home)."""
    try:
        os.remove(_journal_file(world))
    except FileNotFoundError:
        pass
    _write(os.path.join(world["relay"], "persona", "settings.json"),
           json.dumps({"version": 1, "home": home, "profiles": {}}))


def _done(world, at, home=None, backup="backup-2026-12-04"):
    home = world["home"] if home is None else home
    _write(_journal_file(world), json.dumps({
        "version": 2, "state": "done", "stage": "done", "at": at, "home": home,
        "backup": backup, "moved": 2, "items": [], "renamed": [],
        "words": "Moved 2 files to %s. A backup is in %s." % (home, backup)}))


def _load(browser, world, size):
    phone = size[0] <= 600
    harness.load_at(browser, world["server"].url, size, mobile=phone)
    browser.wait_for("window.PersonaMoveNotice !== undefined && document.getElementById('prompt-input') !== null",
                     timeout=90)
    if phone:
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'"
                         " && document.getElementById('hr-phone-tools-btn') !== null", timeout=45)


def _checked(browser):
    """Run the notice's own check to its end: 'shown' or 'none' (a condition, not a clock)."""
    browser.eval("window.__pmDone = null; window.PersonaMoveNotice.check().then(function (m) {"
                 "window.__pmDone = m ? 'shown' : 'none'; }, function () { window.__pmDone = 'error'; })")
    browser.wait_for("window.__pmDone !== null", timeout=20)
    return browser.eval("window.__pmDone")


def _has(browser, sel):
    return browser.eval("document.querySelector(%s) !== null" % json.dumps(sel))


# Every control a person can reach, found with the notice hidden (visibility keeps the
# layout as it is), then hit-tested again with it shown: a control whose centre now
# lands on the notice is covered by it.
_COVERED = r"""
(function () {
  var box = document.querySelector('[data-pm]');
  var sel = 'button, input, select, textarea, a[href], [role="button"], [contenteditable="true"]';
  function inPm(n) { return !!n && !!box && box.contains(n); }
  function hits(n, x, y) { var h = document.elementFromPoint(x, y); return !!h && (h === n || n.contains(h)); }
  box.style.visibility = 'hidden';
  var reach = [];
  document.querySelectorAll(sel).forEach(function (n) {
    if (inPm(n)) return;
    var r = n.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return;
    var x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return;
    if (hits(n, x, y)) reach.push({n: n, x: x, y: y});
  });
  box.style.visibility = '';
  var covered = [];
  reach.forEach(function (c) {
    if (inPm(document.elementFromPoint(c.x, c.y)))
      covered.push(c.n.id || c.n.getAttribute('aria-label') || String(c.n.className) || c.n.tagName);
  });
  return JSON.stringify({reachable: reach.length, covered: covered});
})()
"""


def _covered(browser):
    return json.loads(browser.eval(_COVERED))


def _centre_hit(browser, sel):
    """What a finger or pointer at the centre of *sel* lands on: 'self', 'notice' or other."""
    return browser.eval("""(function(sel){var n=document.querySelector(sel); if(!n) return 'missing';
      var r=n.getBoundingClientRect(), h=document.elementFromPoint(r.left+r.width/2, r.top+r.height/2);
      if (h && (h===n || n.contains(h))) return 'self';
      var pm=document.querySelector('[data-pm]');
      return pm && h && pm.contains(h) ? 'notice' : (h ? (h.id || String(h.className) || h.tagName) : 'nothing');
    })(%s)""" % json.dumps(sel))


def _press(browser, sel, phone):
    """A real press on the control's centre -- only if a press there lands on it."""
    box = json.loads(browser.eval("""(function(sel){var r=document.querySelector(sel).getBoundingClientRect();
      return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2});})(%s)""" % json.dumps(sel)))
    assert _centre_hit(browser, sel) == "self", sel
    if phone:
        browser.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [box]})
        browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    else:
        for kind in ("mousePressed", "mouseReleased"):
            browser.send("Input.dispatchMouseEvent", {"type": kind, "x": box["x"], "y": box["y"],
                                                      "button": "left", "clickCount": 1})


def _assert_clear(browser, size, shot):
    _assert_notice_seen(browser)
    got = _covered(browser)
    assert got["reachable"] > 3, got
    assert got["covered"] == [], "the notice covers %s at %d wide" % (got["covered"], size[0])
    assert _centre_hit(browser, "#prompt-input") == "self", "the chat box at %d" % size[0]
    for sel in ("[data-pm] [data-pm-undo]", "[data-pm] [data-pm-close]"):
        assert _centre_hit(browser, sel) == "self", "%s at %d" % (sel, size[0])
    browser.screenshot(os.path.join(SHOTS, shot))


def _assert_notice_seen(browser):
    """The notice is on the screen, whole, inside the window."""
    rect = json.loads(browser.eval("""(function(){var r=document.querySelector('[data-pm]').getBoundingClientRect();
      return JSON.stringify({l: r.left, r: r.right, t: r.top, b: r.bottom, w: innerWidth, h: innerHeight});})()"""))
    assert rect["l"] >= 0 and rect["r"] <= rect["w"] and rect["t"] >= 0 and rect["b"] <= rect["h"], rect
    assert rect["r"] - rect["l"] > 100 and rect["b"] - rect["t"] > 20, rect


def test_pmf_no_notice_without_move(world, desk):
    """No move to show: no notice."""
    browser = desk
    _fresh(world)
    _load(browser, world, DESKTOP)
    assert _checked(browser) == "none"
    assert not _has(browser, "[data-pm]")


def test_pmf_other_home_no_notice(world, desk):
    """Hunted (the found symptom): a done record naming a deleted temp home shows no
    notice and offers no Undo -- it is not this home's move."""
    browser = desk
    _fresh(world)
    gone = os.path.join(world["tmp"], "hr-persona-home-gone")
    _done(world, "2026-12-04T09:20:00Z", home=gone)
    _load(browser, world, DESKTOP)
    assert _checked(browser) == "none"
    assert not _has(browser, "[data-pm]")
    assert not os.path.exists(gone)


def test_pmf_notice_clear_desktop(world, desk):
    """1280 wide: the notice is not over the chat box or any control; Undo and Dismiss
    are there and reachable."""
    browser = desk
    _fresh(world)
    _done(world, "2026-12-04T10:30:00Z")
    _load(browser, world, DESKTOP)
    browser.wait_for("document.querySelector('[data-pm]') !== null", timeout=20)
    _assert_clear(browser, DESKTOP, "notice-1280.png")
    said = browser.eval("document.querySelector('[data-pm] [data-pm-words]').textContent")
    assert said.startswith("Your personas now live in %s." % world["home"]), said


def test_pmf_notice_clear_phone(world, phone):
    """390 wide: not over the chat box or the tools button, nor any other control."""
    browser = phone
    _fresh(world)
    _done(world, "2026-12-04T10:31:00Z")
    _load(browser, world, PHONE)
    browser.wait_for("document.querySelector('[data-pm]') !== null", timeout=20)
    assert _centre_hit(browser, "#hr-phone-tools-btn") == "self", "the tools button at 390"
    _assert_clear(browser, PHONE, "notice-390.png")


def test_pmf_long_path_wraps(world, phone):
    """A long folder path: wraps inside the notice, the notice no wider than the screen,
    nothing covered -- at the narrowest width."""
    browser = phone
    long_home = os.path.join(world["tmp"], *["a-persona-home-with-a-long-folder-name-%d" % i for i in range(4)])
    os.makedirs(long_home)
    _fresh(world, home=long_home)
    _done(world, "2026-12-04T10:32:00Z", home=long_home)
    try:
        _load(browser, world, PHONE)
        browser.wait_for("document.querySelector('[data-pm]') !== null", timeout=20)
        wide = json.loads(browser.eval("""(function(){var n=document.querySelector('[data-pm]'),
          w=n.querySelector('[data-pm-words]');
          return JSON.stringify({sw: n.scrollWidth, cw: n.clientWidth, lines: w.getClientRects().length,
            h: w.getBoundingClientRect().height, text: w.textContent});})()"""))
        assert long_home in wide["text"]
        assert wide["sw"] <= wide["cw"] + 1, wide
        assert wide["h"] > 40, wide                      # more than one line: it wrapped
        _assert_clear(browser, PHONE, "notice-390-long-path.png")
    finally:
        _fresh(world)


def test_pmf_dismiss_survives_reload(world, desk):
    """Dismissed (a real press on Dismiss): never shown again after a reload."""
    browser = desk
    at = "2026-12-04T10:33:00Z"
    _fresh(world)
    _done(world, at)
    _load(browser, world, DESKTOP)
    browser.wait_for("document.querySelector('[data-pm]') !== null", timeout=20)
    _press(browser, "[data-pm] [data-pm-close]", phone=False)
    browser.wait_for("document.querySelector('[data-pm]') === null", timeout=10)

    def seen():
        with open(os.path.join(world["relay"], "persona", "settings.json"), encoding="utf-8") as fh:
            return at in fh.read()
    assert _until(seen, 10)
    _load(browser, world, DESKTOP)
    assert _checked(browser) == "none"
    assert not _has(browser, "[data-pm]")


def test_pmf_undo_fails_words(world, phone):
    """Undo failing (a real refusal: the record lists nothing to undo): the error is said
    in the notice, the notice stays, Undo can be pressed again."""
    browser = phone
    _fresh(world)
    _done(world, "2026-12-04T10:34:00Z")
    _load(browser, world, PHONE)
    browser.wait_for("document.querySelector('[data-pm]') !== null", timeout=20)
    _press(browser, "[data-pm] [data-pm-undo]", phone=True)
    browser.wait_for("(function(){var e=document.querySelector('[data-pm] [data-pm-error]');"
                     "return e && !e.hidden;})()", timeout=15)
    said = browser.eval("document.querySelector('[data-pm] [data-pm-error]').textContent")
    assert said == "The move could not be undone just now. " + migrate.NOT_DONE_WORDS, said
    assert _has(browser, "[data-pm]")
    assert browser.eval("document.querySelector('[data-pm] [data-pm-undo]').disabled") is False
    _assert_clear(browser, PHONE, "notice-390-undo-failed.png")
