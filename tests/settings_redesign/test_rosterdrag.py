"""rosterdrag -- dragging a model card in Settings reorders the list, everywhere.

Plan: docs/PLANS/ide-phone/2026-09-26-rosterdrag-dragging-a-model-card-reorders-the-list.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-26-rosterdrag-implement.md

The LA (2026-09-26): "the drag and drop feature for the model API keys in the
settings doesn't work, I can't rearrange them to my liking."

What was measured on the code before this slice (verification scripts, same
day): the card did move inside Settings, but
  * the model list the rest of the IDE reads (/api/agents -- the chat's model
    picker, the phone's model sheet) came back in FILE order, so the order a
    person set never reached the place they pick models;
  * nothing moved out of the way while dragging -- no sign of where the card
    would land;
  * the save was one request per model, each re-saving that model's whole
    settings through a per-provider whitelist, so a reorder silently dropped
    a setting the whitelist did not know ("pick the role automatically").

Server half: plain pytest over server/agent_roster_order.py in a temp folder.
Browser half: the REAL server, its user data (relay/roster.json) in a temp
folder of its own -- local keyless models, no key of any kind -- on a port the
PC picks, real headless Chromium, real mouse and touch input. Nothing here
reads or writes this tree's relay/ folder.

Run: py -m pytest tests/settings_redesign/test_rosterdrag.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, REPO)

from server import agent_roster_order as ro  # noqa: E402
from server.agent_manager import AgentManager  # noqa: E402


# ===================================================================
# Server: one save, only the order, last save wins
# ===================================================================

def _manager(tmp_path, agents):
    relay = tmp_path / "relay"
    relay.mkdir(exist_ok=True)
    (relay / "roster.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")
    return AgentManager(str(relay))


def _agent(i, provider="anthropic", params=None):
    return {"id": "a%d" % i, "name": "A%d" % i, "provider": provider, "model": "m",
            "api_key": "", "enabled": True, "parameters": dict(params or {})}


def _disk(manager):
    with open(manager.roster_path, encoding="utf-8") as handle:
        return json.load(handle)["agents"]


def test_one_save_keeps_the_order_across_a_restart(tmp_path):
    m = _manager(tmp_path, [_agent(i) for i in range(4)])
    ok, (order, seq) = ro.apply_order(m, ["a2", "a0", "a1", "a3"])
    assert ok and order == ["a2", "a0", "a1", "a3"] and seq > 0
    # a new process reading the file (a restart) sees the same order, both ways
    again = AgentManager(m.relay_dir)
    listed = ro.sort_agents(again.list_agents(include_disabled=True))
    assert [a["id"] for a in listed] == ["a2", "a0", "a1", "a3"]
    assert [a["id"] for a in _disk(again)] == ["a2", "a0", "a1", "a3"]
    assert [a["parameters"]["roster_order"] for a in _disk(again)] == [0, 1, 2, 3]


def test_a_reorder_keeps_every_other_saved_setting(tmp_path):
    """Both polarities: the old path (a per-model update carrying the whole
    parameters object) loses the automatic-role setting on an Anthropic
    model; the reorder route leaves it alone."""
    m = _manager(tmp_path, [_agent(i) for i in range(3)])
    assert m.update_agent_role("a1", "__auto__")[0]
    kept = {a["id"]: a["parameters"] for a in m.list_agents(include_disabled=True)}
    assert kept["a1"] == {"role_selection_mode": "auto"}

    ok, _ = ro.apply_order(m, ["a1", "a0", "a2"])
    assert ok
    a1 = [a for a in _disk(m) if a["id"] == "a1"][0]
    assert a1["parameters"] == {"role_selection_mode": "auto", "roster_order": 0}

    # the negative control: the path the page used before this slice
    old = dict(a1["parameters"])
    m.update_agent("a1", {"parameters": old})
    assert "role_selection_mode" not in [a for a in _disk(m) if a["id"] == "a1"][0]["parameters"]


def test_a_model_added_or_removed_elsewhere_meanwhile(tmp_path):
    """The page sends the order it saw; another window deleted a2 and added
    a9 since. a2 is dropped, a9 keeps its place after its neighbour."""
    m = _manager(tmp_path, [_agent(0), _agent(1), _agent(3), _agent(9)])
    ok, (order, _seq) = ro.apply_order(m, ["a3", "a0", "a1", "a2"])
    assert ok
    assert order == ["a3", "a9", "a0", "a1"]
    assert [a["id"] for a in _disk(m)] == order


def test_an_order_naming_no_model_that_exists_saves_nothing(tmp_path):
    m = _manager(tmp_path, [_agent(0), _agent(1)])
    before = _disk(m)
    ok, reason = ro.apply_order(m, ["gone-1", "gone-2"])
    assert ok is False and "exist" in reason
    assert _disk(m) == before


def test_records_without_an_id_or_with_a_repeated_id_are_never_dropped(tmp_path):
    odd = {"name": "no id", "provider": "ollama"}
    twin = _agent(0)
    twin["name"] = "second a0"
    m = _manager(tmp_path, [_agent(0), odd, _agent(1), twin])
    ok, (order, _seq) = ro.apply_order(m, ["a1", "a0"])
    assert ok and order == ["a1", "a0"]
    names = [a.get("name") for a in _disk(m)]
    assert names == ["A1", "A0", "no id", "second a0"]


def test_the_order_a_page_sends_is_checked():
    assert ro.clean_order(["a", "b", "a"]) == (["a", "b"], "")
    for bad in (None, "a,b", {"a": 1}, [], ["a", 3], ["a", ""]):
        ids, reason = ro.clean_order(bad)
        assert ids is None and reason, bad
    assert ro.clean_order(["x"] * (ro.MAX_IDS + 1))[0] is None


def test_a_bad_saved_position_is_treated_as_no_position():
    agents = [{"id": "t", "parameters": {"roster_order": True}},
              {"id": "n", "parameters": {"roster_order": float("nan")}},
              {"id": "s", "parameters": {"roster_order": "1"}},
              {"id": "z", "parameters": {"roster_order": 0}},
              {"id": "p", "parameters": None}]
    assert [a["id"] for a in ro.sort_agents(agents)] == ["z", "t", "n", "s", "p"]


def test_a_save_that_cannot_reach_the_disk_says_so(tmp_path, monkeypatch):
    m = _manager(tmp_path, [_agent(i) for i in range(3)])
    before = _disk(m)

    def refuse(src, dst):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(ro.os, "replace", refuse)
    monkeypatch.setattr(ro.time, "sleep", lambda s: None)
    ok, reason = ro.apply_order(m, ["a2", "a1", "a0"])
    assert ok is False and "could not be written" in reason and "Access is denied" in reason
    assert _disk(m) == before
    # this process went back to the disk's order too
    assert [a["id"] for a in m._roster["agents"]] == ["a0", "a1", "a2"]
    assert not [n for n in os.listdir(m.relay_dir) if n.endswith(".tmp")]


def test_a_brief_windows_sharing_refusal_is_retried(tmp_path, monkeypatch):
    m = _manager(tmp_path, [_agent(i) for i in range(2)])
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(ro.os, "replace", flaky)
    ok, _ = ro.apply_order(m, ["a1", "a0"])
    assert ok and len(calls) == 3
    assert [a["id"] for a in _disk(m)] == ["a1", "a0"]


def test_two_saves_at_once_the_later_wins_whole(tmp_path):
    m = _manager(tmp_path, [_agent(i) for i in range(6)])
    orders = [["a%d" % i for i in range(6)], ["a%d" % i for i in reversed(range(6))]]
    results = []

    def save(order):
        results.append(ro.apply_order(AgentManager(m.relay_dir), order))
    threads = [threading.Thread(target=save, args=(o,)) for o in orders * 5]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(ok for ok, _ in results)
    seqs = [r[1][1] for r in results]
    assert len(set(seqs)) == len(seqs), "every save gets its own number"
    newest = max(results, key=lambda r: r[1][1])[1][0]
    assert [a["id"] for a in _disk(m)] == newest, "the disk holds the newest save, whole"


# ===================================================================
# Browser: the real server, a temp home, real input
# ===================================================================

sync_api = pytest.importorskip("playwright.sync_api")
import lib_phone_shell_harness as harness  # noqa: E402

DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}

_LAUNCH = '''
import os, sys, webbrowser, runpy
sys.path.insert(0, %r)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(%r, run_name="__main__")
''' % (REPO, os.path.join(REPO, "server.py"))


class _HomeServer(harness.Server):
    """The real server with its working folder -- where relay/ lives -- set to
    a temp home, so the roster it reads and writes is this test's own."""

    def __init__(self, project_root, home):
        super().__init__(project_root)
        self.home = home

    def start(self, timeout=180.0):
        handle, self.log_path = tempfile.mkstemp(prefix="hr-rosterdrag-srv-", suffix=".log")
        os.close(handle)
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc, self._job = harness.owned_process.popen(
            [sys.executable, "-c", _LAUNCH], cwd=self.home, stdout=self.log, stderr=subprocess.STDOUT)
        harness.owned_process.track(self)
        self.port = self._await_port(timeout)
        return self


def _seed(home, n, prefix="m"):
    agents = [{"id": "%s%d" % (prefix, i), "name": "Model %d" % i, "provider": "ollama",
               "model": "llama3.3", "api_key": "", "enabled": True,
               "parameters": {"temperature": 0.5}} for i in range(n)]
    with open(os.path.join(home, "relay", "roster.json"), "w", encoding="utf-8") as handle:
        json.dump({"agents": agents, "active_agent_id": None}, handle)
    return [a["id"] for a in agents]


class _Rig:
    def __init__(self):
        self.home = tempfile.mkdtemp(prefix="hr-rosterdrag-home-")
        os.makedirs(os.path.join(self.home, "relay"))
        self.project = harness.make_project()
        with open(os.path.join(self.home, "relay", "last_opened.json"), "w", encoding="utf-8") as handle:
            json.dump({"last_project": self.project}, handle)
        _seed(self.home, 5)
        self.server = _HomeServer(self.project, self.home).start()

    @property
    def url(self):
        return self.server.url

    def restart(self):
        self.server.stop()
        self.server = _HomeServer(self.project, self.home).start()

    def api(self, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url.rstrip("/") + path, data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def listed(self):
        return [a["id"] for a in self.api("/api/agents?include_disabled=true")["agents"]]

    def close(self):
        self.server.stop()
        harness.cleanup_project(self.project)
        harness.remove_tree(self.home)


@pytest.fixture(scope="module")
def rig():
    r = _Rig()
    try:
        yield r
    finally:
        r.close()


@pytest.fixture(scope="module")
def chromium():
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # no bundled Chromium on this machine
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


def _open(chromium, rig, n=5, viewport=DESKTOP, seed=True):
    if seed:
        _seed(rig.home, n)
    phone = viewport["width"] <= 600
    # no service worker: a phone page's fetches would go through it, out of
    # sight of the page's request log below (page.saves)
    ctx = chromium.new_context(viewport=viewport, has_touch=phone, is_mobile=phone,
                               service_workers="block")
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.saves = []
    page.on("request", lambda r: page.saves.append(json.loads(r.post_data))
            if r.method == "POST" and "/api/agents/reorder" in r.url else None)
    page.goto(rig.url, timeout=180000)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                           timeout=120000)
    if phone:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=60000)
        page.evaluate("window.PhoneShell.openSheet('settings');"
                      " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    page.wait_for_function("document.querySelectorAll('[data-roster-card]').length === %d" % n,
                           timeout=60000)
    # the whole list in the middle of the view, clear of the auto-scroll edges
    page.evaluate("document.querySelector('.hr-roster-list').scrollIntoView({block: 'center'})")
    time.sleep(0.4)
    return page


def _close(page):
    ctx = page.context
    page.close()
    ctx.close()


def _order(page):
    return page.evaluate("Array.from(document.querySelectorAll('[data-roster-card]'))"
                         ".map(function(c){return c.getAttribute('data-roster-card');})")


def _picker(page):
    return page.evaluate("Array.from(document.querySelectorAll('#target-selector option'))"
                         ".map(function(o){return o.value;}).filter(function(v){return v.indexOf('__')!==0;})")


def _box(page, selector):
    loc = page.locator(selector).first
    box = loc.bounding_box()
    assert box is not None, selector + " is not on screen"
    return box


def _grip(card):
    return '[data-roster-card="%s"] .hr-roster-grip' % card


def _press_and_lift(page, card):
    g = _box(page, _grip(card))
    x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y + 8, steps=2)
    return x, y


def _target_y(page, target, where):
    b = _box(page, '[data-roster-card="%s"]' % target)
    return b["y"] + b["height"] * (0.25 if where == "before" else 0.75)


def _drag(page, card, target, where="before", release=True):
    x, _y = _press_and_lift(page, card)
    page.mouse.move(x, _target_y(page, target, where), steps=10)
    time.sleep(0.25)
    if release:
        page.mouse.up()


def _wait_saved(page, count=1):
    page.wait_for_function("document.querySelector('#settings-undo-toast') !== null", timeout=20000)
    deadline = time.time() + 20
    while len(page.saves) < count and time.time() < deadline:
        time.sleep(0.1)
    time.sleep(0.3)


def _toast(page):
    return page.evaluate("(function(){var t=document.querySelector('#settings-undo-toast');"
                         "return t ? t.textContent.trim() : null;})()")


# ---- the reproduction: drag, then read the order back the way the IDE does

def test_a_dragged_card_moves_and_every_list_reads_the_new_order(chromium, rig):
    """RED before this slice: /api/agents -- what the chat's model picker and
    the phone's model sheet read -- still answered in file order after the
    drag, and nothing moved out of the way mid-drag."""
    page = _open(chromium, rig)
    try:
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        m0_top = _box(page, '[data-roster-card="m0"]')["y"]
        _drag(page, "m3", "m0", "before", release=False)
        # mid-drag: the others make room, and the page knows where it lands
        mid = page.evaluate("({to: document.querySelector('.hr-roster-list').getAttribute('data-sort-to'),"
                            " lifted: document.querySelector('[data-roster-card=\"m3\"]').getAttribute('data-dragging'),"
                            " shifted: Array.from(document.querySelectorAll('[data-shift]'))"
                            ".map(function(c){return c.getAttribute('data-roster-card')+':'+c.getAttribute('data-shift');})})")
        assert mid["lifted"] == "1" and mid["to"] == "0", mid
        assert sorted(mid["shifted"]) == ["m0:down", "m1:down", "m2:down"], mid
        time.sleep(0.3)  # the 150 ms slide
        assert _box(page, '[data-roster-card="m0"]')["y"] > m0_top + 20, "m0 did not move out of the way"
        page.mouse.up()
        _wait_saved(page)

        want = ["m3", "m0", "m1", "m2", "m4"]
        assert _order(page) == want
        assert len(page.saves) == 1 and page.saves[0]["order"] == want, page.saves
        assert rig.listed() == want, "the model list the IDE reads is not in the new order"
        page.wait_for_function("(function(w){var o=Array.from(document.querySelectorAll('#target-selector option'))"
                               ".map(function(x){return x.value;}).filter(function(v){return v.indexOf('__')!==0;});"
                               "return o.join()===w.join();})(%s)" % json.dumps(want), timeout=20000)
        assert _picker(page) == want, "the chat's model picker did not follow"
        assert _toast(page).startswith("Moved Model 3.")
        assert page.locator("#settings-undo-toast .hr-settings-undo-btn").count() == 1
        assert page.errors == []
    finally:
        _close(page)

    # a reload, then a restart of the server: the order holds
    page = _open(chromium, rig, seed=False)
    try:
        assert _order(page) == ["m3", "m0", "m1", "m2", "m4"]
    finally:
        _close(page)
    rig.restart()
    page = _open(chromium, rig, seed=False)
    try:
        assert _order(page) == ["m3", "m0", "m1", "m2", "m4"]
        assert _picker(page) == ["m3", "m0", "m1", "m2", "m4"]
    finally:
        _close(page)


def test_dragging_down_lands_after_the_target(chromium, rig):
    page = _open(chromium, rig)
    try:
        _drag(page, "m0", "m2", "after")
        _wait_saved(page)
        assert _order(page) == ["m1", "m2", "m0", "m3", "m4"]
        assert rig.listed() == ["m1", "m2", "m0", "m3", "m4"]
    finally:
        _close(page)


# ---- the drops that must save nothing

def test_a_drop_in_the_same_place_saves_nothing(chromium, rig):
    page = _open(chromium, rig)
    try:
        x, y = _press_and_lift(page, "m2")
        page.mouse.move(x, y + 3, steps=2)
        page.mouse.up()
        time.sleep(1.0)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelectorAll('[data-dragging],[data-shift],[data-sorting]').length") == 0
    finally:
        _close(page)


def test_a_drop_outside_the_list_puts_the_card_back(chromium, rig):
    page = _open(chromium, rig)
    try:
        lst = _box(page, ".hr-roster-list")
        x, _y = _press_and_lift(page, "m1")
        page.mouse.move(x, _target_y(page, "m3", "after"), steps=6)
        page.mouse.move(lst["x"] + lst["width"] + 150, _target_y(page, "m3", "after"), steps=6)
        page.mouse.up()
        time.sleep(1.0)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelector('[data-roster-card=\"m1\"]').style.transform") == ""
    finally:
        _close(page)


def test_escape_mid_drag_puts_the_card_back(chromium, rig):
    page = _open(chromium, rig)
    try:
        _drag(page, "m4", "m0", "before", release=False)
        page.keyboard.press("Escape")
        page.mouse.up()
        time.sleep(1.0)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelectorAll('[data-sorting]').length") == 0
        # the Settings window is still open: Escape went to the drag, not the window
        assert page.locator("[data-roster-card]").count() == 5
    finally:
        _close(page)


# ---- Undo, failure, keys

def test_undo_puts_the_old_order_back_and_saves_it(chromium, rig):
    page = _open(chromium, rig)
    try:
        _drag(page, "m2", "m0", "before")
        _wait_saved(page)
        assert rig.listed() == ["m2", "m0", "m1", "m3", "m4"]
        page.locator("#settings-undo-toast .hr-settings-undo-btn").click()
        page.wait_for_function("document.querySelector('#settings-undo-toast') &&"
                               " document.querySelector('#settings-undo-toast').textContent.indexOf('put back') >= 0",
                               timeout=20000)
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert rig.listed() == ["m0", "m1", "m2", "m3", "m4"]
        assert len(page.saves) == 2
    finally:
        _close(page)


@pytest.mark.parametrize("failure", ["server", "offline"])
def test_a_save_that_fails_puts_the_list_back_and_says_why(chromium, rig, failure):
    page = _open(chromium, rig)
    try:
        if failure == "server":
            page.route("**/api/agents/reorder", lambda route: route.fulfill(
                status=500, content_type="application/json",
                body=json.dumps({"ok": False, "error": "The order could not be written to disk (disk full)."})))
        else:
            page.route("**/api/agents/reorder", lambda route: route.abort())
        _drag(page, "m3", "m0", "before")
        page.wait_for_function("document.querySelector('#settings-undo-toast') !== null", timeout=20000)
        time.sleep(0.3)
        text = _toast(page)
        assert "did not save" in text and "back as it was" in text, text
        assert ("disk full" in text) if failure == "server" else ("could not be reached" in text), text
        assert page.locator("#settings-undo-toast .hr-settings-undo-btn").count() == 0
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert rig.listed() == ["m0", "m1", "m2", "m3", "m4"]
    finally:
        _close(page)


def test_alt_arrows_move_a_card_and_plain_arrows_do_not(chromium, rig):
    page = _open(chromium, rig)
    try:
        page.focus(_grip("m1"))
        page.keyboard.press("ArrowDown")
        time.sleep(0.8)
        assert page.saves == [] and _order(page)[1] == "m1"
        page.keyboard.press("Alt+ArrowDown")
        _wait_saved(page)
        assert _order(page) == ["m0", "m2", "m1", "m3", "m4"]
        assert _toast(page).startswith("Moved Model 1 down.")
        # the focus stays on the moved card's grip, so the next press moves it again
        assert page.evaluate("document.activeElement.closest('[data-roster-card]').getAttribute('data-roster-card')") == "m1"
        page.keyboard.press("Alt+ArrowUp")
        _wait_saved(page, 2)
        page.keyboard.press("Alt+ArrowUp")
        _wait_saved(page, 3)
        assert _order(page) == ["m1", "m0", "m2", "m3", "m4"]
        # at the top there is nowhere to go: nothing is saved
        page.keyboard.press("Alt+ArrowUp")
        time.sleep(0.8)
        assert len(page.saves) == 3
        assert rig.listed() == ["m1", "m0", "m2", "m3", "m4"]
    finally:
        _close(page)


# ---- the list's other states

def test_dragging_while_a_card_menu_is_open(chromium, rig):
    page = _open(chromium, rig)
    try:
        page.locator('[data-roster-card="m2"] [data-card-menu]').click()
        assert page.locator('[data-roster-card="m2"] [data-card-menu-list]').is_visible()
        _drag(page, "m4", "m1", "before")
        _wait_saved(page)
        assert not page.locator('[data-roster-card="m2"] [data-card-menu-list]').is_visible()
        assert _order(page) == ["m0", "m4", "m1", "m2", "m3"]
    finally:
        _close(page)


def test_a_list_of_one_has_nothing_to_reorder(chromium, rig):
    page = _open(chromium, rig, n=1)
    try:
        assert page.get_attribute(_grip("m0"), "aria-disabled") == "true"
        x, y = _press_and_lift(page, "m0")
        page.mouse.move(x, y + 60, steps=4)
        page.mouse.up()
        page.focus(_grip("m0"))
        page.keyboard.press("Alt+ArrowDown")
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0"]
        assert page.evaluate("document.querySelectorAll('[data-sorting]').length") == 0
    finally:
        _close(page)


def test_a_list_of_thirty_scrolls_near_the_edge(chromium, rig):
    page = _open(chromium, rig, n=30)
    try:
        page.locator("[data-roster-show-all]").click()
        page.wait_for_function("Array.from(document.querySelectorAll('[data-roster-card]'))"
                               ".every(function(c){return !c.hidden;})", timeout=10000)
        info = page.evaluate("""(function(){
            var n = document.querySelector('.hr-roster-list').parentElement;
            while (n && !(/(auto|scroll)/.test(getComputedStyle(n).overflowY) && n.scrollHeight > n.clientHeight + 1)) n = n.parentElement;
            n.setAttribute('data-test-scroller', '1');
            var r = n.getBoundingClientRect();
            return {top: n.scrollTop, bottom: Math.min(r.bottom, innerHeight)};
        })()""")
        # the first card at the top of the pane (settingslift S4 puts API keys
        # above the models, so scrollTop 0 no longer shows the first card)
        page.evaluate("document.querySelector('[data-roster-card=\"m0\"]').scrollIntoView({block: 'start'})")
        time.sleep(0.3)
        start = page.evaluate("document.querySelector('[data-test-scroller]').scrollTop")
        x, _y = _press_and_lift(page, "m0")
        page.mouse.move(x, info["bottom"] - 8, steps=12)
        time.sleep(2.0)   # held at the edge: the panel keeps scrolling
        scrolled = page.evaluate("document.querySelector('[data-test-scroller]').scrollTop") - start
        assert scrolled > 200, "the panel did not scroll under a card held at its edge (%s)" % scrolled
        page.mouse.up()
        _wait_saved(page)
        where = _order(page).index("m0")
        assert where > 8, "the card only reached place %d" % where
        assert rig.listed().index("m0") == where
    finally:
        _close(page)


# ---- two windows

def _wait_order(page, want, timeout=30):
    page.wait_for_function("(function(w){return Array.from(document.querySelectorAll('[data-roster-card]'))"
                           ".map(function(c){return c.getAttribute('data-roster-card');}).join()===w.join();})(%s)"
                           % json.dumps(want), timeout=timeout * 1000)


def test_two_windows_follow_each_other_and_the_last_save_wins(chromium, rig):
    a = _open(chromium, rig)
    b = _open(chromium, rig, seed=False, viewport=PHONE)
    try:
        time.sleep(3.0)  # each page subscribes to the server's live events ~2 s after load
        _drag(a, "m4", "m0", "before")
        _wait_saved(a)
        _wait_order(b, ["m4", "m0", "m1", "m2", "m3"])   # the phone follows, no reload
        # now the phone reorders: the PC follows, and that save is the one kept.
        # (Aimed mid-list: a finger held at the panel's top edge scrolls it.)
        t = _box(b, _grip("m3"))
        cdp = b.context.new_cdp_session(b)
        x, y = t["x"] + t["width"] / 2, t["y"] + t["height"] / 2
        ty = _target_y(b, "m0", "before")
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        for i in range(1, 13):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove",
                     "touchPoints": [{"x": x, "y": y + (ty - y) * i / 12}]})
            time.sleep(0.02)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        _wait_saved(b)
        assert len(b.saves) == 1 and len(a.saves) == 1
        want = ["m4", "m3", "m0", "m1", "m2"]
        _wait_order(a, want)
        assert rig.listed() == want
        assert a.errors == [] and b.errors == []
    finally:
        _close(a)
        _close(b)


def test_an_order_from_another_window_waits_while_a_model_is_being_edited(chromium, rig):
    page = _open(chromium, rig)
    try:
        time.sleep(3.0)
        page.locator('[data-roster-card="m1"] [data-card-open]').click()
        page.wait_for_function("document.querySelector('[data-card-edit-view=\"m1\"]') &&"
                               " document.querySelector('[data-card-edit-view=\"m1\"]').open", timeout=20000)
        rig.api("/api/agents/reorder", {"order": ["m1", "m4", "m0", "m2", "m3"], "origin": "test"})
        time.sleep(2.0)
        # the edit window is still open, and the list waited
        assert page.evaluate("document.querySelector('[data-card-edit-view=\"m1\"]').open") is True
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        # the person closes the edit window: the waiting order comes in
        page.locator('[data-card-edit-view="m1"] .hr-roster-btn[data-edit-cancel]').click()
        _wait_order(page, ["m1", "m4", "m0", "m2", "m3"])
    finally:
        _close(page)


def test_a_model_added_and_one_removed_in_another_window_mid_drag(chromium, rig):
    page = _open(chromium, rig)
    try:
        x, _y = _press_and_lift(page, "m2")
        page.mouse.move(x, _target_y(page, "m0", "before"), steps=6)
        # meanwhile, elsewhere
        assert rig.api("/api/agents/manage", {"action": "delete", "agent_id": "m4"})["status"] == "success"
        added = {"id": "m-new", "name": "Model new", "provider": "ollama", "model": "llama3.3",
                 "api_key": "", "enabled": True, "parameters": {}}
        assert rig.api("/api/agents/manage", {"action": "add", "agent": added})["status"] == "success"
        time.sleep(0.2)
        page.mouse.up()
        want = ["m2", "m0", "m1", "m3", "m-new"]
        _wait_order(page, want)
        assert rig.listed() == want
        assert page.errors == []
    finally:
        _close(page)


# ---- the phone: a long-press lifts the card

def _touch(cdp, kind, x=None, y=None):
    points = [] if kind in ("touchEnd", "touchCancel") else [{"x": x, "y": y}]
    cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})


def test_phone_long_press_on_the_grip_lifts_and_moves_the_card(chromium, rig):
    page = _open(chromium, rig, viewport=PHONE)
    try:
        cdp = page.context.new_cdp_session(page)
        page.locator(_grip("m0")).scroll_into_view_if_needed()
        g = _box(page, _grip("m0"))
        assert g["width"] >= 44 and g["height"] >= 44
        x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2

        # a tap does nothing
        _touch(cdp, "touchStart", x, y)
        _touch(cdp, "touchEnd")
        time.sleep(0.6)
        assert page.saves == []

        # press and hold: the card lifts without moving the finger
        page.locator(_grip("m3")).scroll_into_view_if_needed()
        g = _box(page, _grip("m3"))
        x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
        _touch(cdp, "touchStart", x, y)
        time.sleep(0.5)
        assert page.get_attribute('[data-roster-card="m3"]', "data-dragging") == "1", "a long-press did not lift"
        ty = _target_y(page, "m1", "before")
        for i in range(1, 11):
            _touch(cdp, "touchMove", x, y + (ty - y) * i / 10)
            time.sleep(0.03)
        assert page.get_attribute('[data-roster-card="m1"]', "data-shift") == "down"
        _touch(cdp, "touchEnd")
        _wait_saved(page)
        assert _order(page) == ["m0", "m3", "m1", "m2", "m4"]
        assert rig.listed() == ["m0", "m3", "m1", "m2", "m4"]
        assert page.errors == []
    finally:
        _close(page)


# ---- nightlyred (2026-10-09): drop ONTO a card, by mouse and by finger
#
# The user walks model-cards-drag-reorder (computer, flaky) and
# model-cards-finger-reorder-phone (phone, broken) press the first card's grip
# and let go on the MIDDLE of the third card. The card landed second: a card
# was counted as passed only once the lifted card's centre was strictly below
# its centre, so a drop dead on the target fell one place short. A card now
# lands where the card it is held over is (the nearest card centre -- the rule
# the big sortable lists use). Each test reads the order back from the page,
# the saved list and the page again after a reload.

def _centre(page, selector):
    b = _box(page, selector)
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def _reload_order(chromium, rig, viewport):
    page = _open(chromium, rig, seed=False, viewport=viewport)
    try:
        return _order(page)
    finally:
        _close(page)


def test_a_mouse_drop_on_the_middle_of_the_third_card_lands_third(chromium, rig):
    page = _open(chromium, rig)
    try:
        sx, sy = _centre(page, _grip("m0"))
        _tx, ty = _centre(page, '[data-roster-card="m2"]')
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(sx, ty, steps=12)
        time.sleep(0.2)
        page.mouse.up()
        _wait_saved(page)
        want = ["m1", "m2", "m0", "m3", "m4"]
        assert _order(page) == want
        assert page.saves[-1]["order"] == want and rig.listed() == want
        assert page.errors == []
    finally:
        _close(page)
    assert _reload_order(chromium, rig, DESKTOP) == want


def _finger_slide(cdp, x, y, ty, steps=12, end="touchEnd"):
    _touch(cdp, "touchStart", x, y)
    for i in range(1, steps + 1):
        _touch(cdp, "touchMove", x, y + (ty - y) * i / float(steps))
        time.sleep(0.03)
    if end:
        _touch(cdp, end)


def _phone_ready(chromium, rig, n=5):
    page = _open(chromium, rig, n=n, viewport=PHONE)
    cdp = page.context.new_cdp_session(page)
    return page, cdp


def test_a_finger_slide_onto_the_middle_of_the_third_card_lands_third(chromium, rig):
    """The phone walk's own gesture: no long-press wait, a slide from the
    first grip to the middle of the third card, a lift."""
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m0"))
        _tx, ty = _centre(page, '[data-roster-card="m2"]')
        _finger_slide(cdp, x, y, ty)
        _wait_saved(page)
        want = ["m1", "m2", "m0", "m3", "m4"]
        assert _order(page) == want
        assert page.saves[-1]["order"] == want and rig.listed() == want
        assert page.errors == []
    finally:
        _close(page)
    assert _reload_order(chromium, rig, PHONE) == want


def test_a_finger_slide_up_onto_the_middle_of_the_first_card_lands_first(chromium, rig):
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m3"))
        _tx, ty = _centre(page, '[data-roster-card="m0"]')
        _finger_slide(cdp, x, y, ty)
        _wait_saved(page)
        assert _order(page) == ["m3", "m0", "m1", "m2", "m4"]
        assert rig.listed() == ["m3", "m0", "m1", "m2", "m4"]
    finally:
        _close(page)


def test_a_finger_slide_too_short_to_be_a_move_does_nothing(chromium, rig):
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m1"))
        _finger_slide(cdp, x, y, y + 3, steps=2)     # under the 6 px slide, lifted at once
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelectorAll('[data-dragging],[data-shift],[data-sorting]').length") == 0
    finally:
        _close(page)


def test_a_cancelled_touch_puts_the_card_back(chromium, rig):
    """The phone takes the touch away mid-slide (a call, a system gesture):
    pointercancel, and the card goes back with nothing saved."""
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m0"))
        _tx, ty = _centre(page, '[data-roster-card="m3"]')
        _finger_slide(cdp, x, y, ty, end="touchCancel")
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelectorAll('[data-dragging],[data-shift],[data-sorting]').length") == 0
    finally:
        _close(page)


def test_the_panel_scrolling_mid_slide_still_lands_on_the_card_under_the_finger(chromium, rig):
    """The panel scrolls between the lift and the drop (momentum, a sheet
    settling): the card lands on the card under the finger at the drop."""
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m0"))
        _touch(cdp, "touchStart", x, y)
        _touch(cdp, "touchMove", x, y + 12)
        time.sleep(0.05)
        assert page.get_attribute('[data-roster-card="m0"]', "data-dragging") == "1"
        page.evaluate("""(function(){
            var n = document.querySelector('.hr-roster-list').parentElement;
            while (n && !(/(auto|scroll)/.test(getComputedStyle(n).overflowY) && n.scrollHeight > n.clientHeight + 1)) n = n.parentElement;
            (n || document.scrollingElement).scrollTop += 40;
        })()""")
        time.sleep(0.2)
        # measured AFTER the scroll, the way the finger sees it now (the
        # target is not moved by the drag: it sits below the lifted card's path)
        _tx, ty = _centre(page, '[data-roster-card="m3"]')
        for i in range(1, 9):
            _touch(cdp, "touchMove", x, y + 12 + (ty - y - 12) * i / 8.0)
            time.sleep(0.03)
        _touch(cdp, "touchEnd")
        _wait_saved(page)
        assert _order(page) == ["m1", "m2", "m3", "m0", "m4"]
        assert rig.listed() == ["m1", "m2", "m3", "m0", "m4"]
    finally:
        _close(page)


def test_a_finger_drop_back_on_its_own_card_saves_nothing(chromium, rig):
    page, cdp = _phone_ready(chromium, rig)
    try:
        x, y = _centre(page, _grip("m2"))
        _touch(cdp, "touchStart", x, y)
        for dy in (10, 25, 40, 25, 10, 0):
            _touch(cdp, "touchMove", x, y + dy)
            time.sleep(0.03)
        _touch(cdp, "touchEnd")
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert page.evaluate("document.querySelectorAll('[data-dragging],[data-shift],[data-sorting]').length") == 0
    finally:
        _close(page)


def test_a_phone_list_of_one_has_nothing_to_reorder(chromium, rig):
    page, cdp = _phone_ready(chromium, rig, n=1)
    try:
        assert page.get_attribute(_grip("m0"), "aria-disabled") == "true"
        x, y = _centre(page, _grip("m0"))
        _finger_slide(cdp, x, y, y + 80)
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0"]
        assert page.evaluate("document.querySelectorAll('[data-sorting]').length") == 0
    finally:
        _close(page)


# ===================================================================
# persona-b2s (2026-12-03): visible Move up / Move down and Undo
# Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
#       (Part b2, "persona-b2s", and its table "Inputs and their classes (part b2s)")
# Each test is one cell of that table, under the name the cell gives.
# ===================================================================

def _mv(card, way):
    return '[data-roster-card="%s"] [data-card-move="%s"]' % (card, way)


def _mv_state(page):
    """{card: [up aria-disabled, down aria-disabled]} for every card, in order."""
    return page.evaluate("""Array.from(document.querySelectorAll('[data-roster-card]')).map(function(c){
        function off(w){var b=c.querySelector('[data-card-move="'+w+'"]');
            return b ? b.getAttribute('aria-disabled') === 'true' : null;}
        return [c.getAttribute('data-roster-card'), off('up'), off('down')];})""")


def _said(page):
    return page.evaluate("(function(){var s=document.querySelector('[data-roster-say]');"
                         "return s ? s.textContent.trim() : null;})()")


def test_b2s_one_seat(chromium, rig):
    page = _open(chromium, rig, n=1)
    try:
        assert _mv_state(page) == [["m0", True, True]]
        assert page.get_attribute(_mv("m0", "up"), "title") == "Add another model to reorder the list"
        page.locator(_mv("m0", "up")).click(force=True)
        page.locator(_mv("m0", "down")).click(force=True)
        time.sleep(0.8)
        assert page.saves == [] and _order(page) == ["m0"]
        assert page.errors == []
    finally:
        _close(page)


def test_b2s_twenty(chromium, rig):
    page = _open(chromium, rig, n=20)
    try:
        # the list shows its first eight; the eighth card's Move down is not
        # "at the bottom" -- twelve more are below it
        assert page.get_attribute(_mv("m7", "down"), "aria-disabled") != "true"
        page.locator(_mv("m7", "down")).click()
        _wait_saved(page)
        want = ["m%d" % i for i in range(7)] + ["m8", "m7"] + ["m%d" % i for i in range(9, 20)]
        assert _order(page) == want and rig.listed() == want
        # the moved card is not hidden under "Show all": the whole list shows
        assert page.locator('[data-roster-card="m7"]').is_visible()
        assert page.evaluate("Array.from(document.querySelectorAll('[data-roster-card]'))"
                             ".every(function(c){return !c.hidden;})")
        state = _mv_state(page)
        assert len(state) == 20 and all(up is not None and down is not None for _c, up, down in state)
        assert state[0][1] is True and state[-1][2] is True
        assert [s for s in state[1:] if s[1]] == [] and [s for s in state[:-1] if s[2]] == []
        assert page.errors == []
    finally:
        _close(page)


def test_b2s_ends(chromium, rig):
    page = _open(chromium, rig)
    try:
        assert _mv_state(page)[0] == ["m0", True, False]
        assert _mv_state(page)[-1] == ["m4", False, True]
        assert page.get_attribute(_mv("m0", "up"), "title") == "Already at the top"
        assert page.get_attribute(_mv("m4", "down"), "title") == "Already at the bottom"
        dim = page.evaluate("parseFloat(getComputedStyle(document.querySelector('%s')).opacity)" % _mv("m0", "up"))
        lit = page.evaluate("parseFloat(getComputedStyle(document.querySelector('%s')).opacity)" % _mv("m1", "up"))
        assert dim < 0.6 <= lit, (dim, lit)
        # pressed anyway (aria-disabled, so Playwright needs force): nothing
        # moves, nothing saves, and it is said
        page.locator(_mv("m0", "up")).click(force=True)
        time.sleep(0.6)
        assert page.saves == [] and _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert _said(page) == "Model 0 is already at the top."
        page.locator(_mv("m4", "down")).click(force=True)
        time.sleep(0.3)
        assert _said(page) == "Model 4 is already at the bottom."
        # by keyboard: Tab to Model 1's Move up, Enter; it reaches the top, so its
        # Move up dims and the focus goes to its Move down
        page.focus(_mv("m1", "up"))
        page.keyboard.press("Enter")
        _wait_saved(page)
        assert _order(page) == ["m1", "m0", "m2", "m3", "m4"]
        assert _mv_state(page)[:2] == [["m1", True, False], ["m0", False, False]]
        assert page.evaluate("document.activeElement.getAttribute('data-card-move')") == "down"
        assert page.evaluate("document.activeElement.closest('[data-roster-card]')"
                             ".getAttribute('data-roster-card')") == "m1"
        assert len(page.saves) == 1
        assert page.errors == []
    finally:
        _close(page)


def test_b2s_undo(chromium, rig):
    page = _open(chromium, rig)
    try:
        page.locator(_mv("m2", "up")).click()
        _wait_saved(page)
        assert _order(page) == ["m0", "m2", "m1", "m3", "m4"]
        assert rig.listed() == ["m0", "m2", "m1", "m3", "m4"]
        page.locator("#settings-undo-toast .hr-settings-undo-btn").click()
        page.wait_for_function("document.querySelector('#settings-undo-toast') &&"
                               " document.querySelector('#settings-undo-toast').textContent.indexOf('put back') >= 0",
                               timeout=20000)
        _wait_saved(page, 2)
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert rig.listed() == ["m0", "m1", "m2", "m3", "m4"]
        assert len(page.saves) == 2
        # the buttons follow the order put back
        assert _mv_state(page)[0] == ["m0", True, False]
    finally:
        _close(page)


def test_b2s_drag_and_button(chromium, rig):
    """A drag, then a button press before the drag's save has answered: both
    saves go in turn, and the order saved last is the one on the screen."""
    page = _open(chromium, rig)
    try:
        _drag(page, "m3", "m0", "before")
        page.locator(_mv("m0", "down")).click()
        _wait_saved(page, 2)
        want = ["m3", "m1", "m0", "m2", "m4"]
        assert _order(page) == want
        assert len(page.saves) == 2 and page.saves[-1]["order"] == want
        assert rig.listed() == want
        assert _mv_state(page)[0] == ["m3", True, False]
        assert page.errors == []
    finally:
        _close(page)


def test_b2s_save_fails(chromium, rig):
    page = _open(chromium, rig)
    try:
        page.route("**/api/agents/reorder", lambda route: route.fulfill(
            status=500, content_type="application/json",
            body=json.dumps({"ok": False, "error": "The order could not be written to disk (disk full)."})))
        page.locator(_mv("m3", "up")).click()
        page.wait_for_function("document.querySelector('#settings-undo-toast') !== null", timeout=20000)
        time.sleep(0.3)
        text = _toast(page)
        assert "did not save" in text and "back as it was" in text and "disk full" in text, text
        assert page.locator("#settings-undo-toast .hr-settings-undo-btn").count() == 0
        assert _order(page) == ["m0", "m1", "m2", "m3", "m4"]
        assert rig.listed() == ["m0", "m1", "m2", "m3", "m4"]
        assert _mv_state(page)[3] == ["m3", False, False] and _mv_state(page)[4] == ["m4", False, True]
        # the keyboard stays where it was: the next press moves the same card
        assert page.evaluate("document.activeElement.closest('[data-roster-card]')"
                             ".getAttribute('data-roster-card')") == "m3"
    finally:
        _close(page)


def test_b2s_words(chromium, rig):
    page = _open(chromium, rig)
    try:
        page.locator(_mv("m1", "up")).click()
        _wait_saved(page)
        assert _toast(page) == "Moved Model 1 up. Model 1 is first in the chat's model list now.Undo"
        assert page.locator("#settings-undo-toast .hr-settings-undo-btn").count() == 1
        page.locator(_mv("m3", "down")).click()
        _wait_saved(page, 2)
        # the first model did not change: no second sentence
        assert _toast(page) == "Moved Model 3 down.Undo"
        assert page.get_attribute(_mv("m2", "up"), "aria-label") == "Move Model 2 up"
        assert page.get_attribute(_mv("m2", "down"), "aria-label") == "Move Model 2 down"
        assert page.get_attribute(_mv("m2", "up"), "title") == "Move up"
    finally:
        _close(page)


def test_b2s_phone_buttons_are_thumb_sized_and_tap(chromium, rig):
    page = _open(chromium, rig, viewport=PHONE)
    try:
        for sel in (_mv("m2", "up"), _mv("m2", "down")):
            b = _box(page, sel)
            assert b["width"] >= 44 and b["height"] >= 44, (sel, b)
        # nothing on the row is pushed off the side of the phone
        assert page.evaluate("(function(){var l=document.querySelector('.hr-roster-list');"
                             "return l.scrollWidth <= l.clientWidth + 1;})()")
        page.locator(_mv("m2", "up")).tap()
        _wait_saved(page)
        assert _order(page) == ["m0", "m2", "m1", "m3", "m4"]
        assert rig.listed() == ["m0", "m2", "m1", "m3", "m4"]
        assert page.errors == []
    finally:
        _close(page)
