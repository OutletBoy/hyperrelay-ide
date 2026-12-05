"""phonefolder -- the folder sheet, driven in a real browser at 390 and 1280 wide.

Plan: docs/PLANS/ide-phone/2026-12-04-phonefolder-opening-a-project-from-the-phone-picks-on-the-phone.md
(fix round 1: the sheet looks and works like a file explorer's folder picker).

The real IDE server (tests/lib_phone_shell_harness.py) and a real Chromium. The
page is made "not the PC" the way a proxy makes it: CDP
``Network.setExtraHTTPHeaders`` adds ``X-Forwarded-For`` to every request, so
the server's ``from_this_pc`` answers no and POST /api/project/switch answers
``use-sheet`` -- no window ever opens on this PC. Before any real switch, the
page proves the server sees it as another device (``_assert_not_pc``), so a
broken header can never pop the Windows dialog on the person's screen.

Screenshots go to a temp folder; HR_KEEP_SCREENSHOTS=1 also copies them to
docs/superpowers/handbacks/2026-12-04-phonefolder-{390,390-locations,1280}.png
(the handback's copies), so an ordinary run never changes a tracked file.
"""
import json
import os
import shutil
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESK = (1280, 860)
TAP_MIN = 44
ROW_MIN = 48
NOT_PC = {"X-Forwarded-For": "100.64.0.9"}
KEEP = os.path.join(harness.REPO_ROOT, "docs", "superpowers", "handbacks")
NOT_FULL = "That path isn't a full folder path."
GONE = "That folder is gone. Pick another."
NETWORK = "Network folders can't be opened from another device."

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


# ---------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------

def _write_recent(project, extra=()):
    path = os.path.join(harness.REPO_ROOT, "relay", "last_opened.json")
    entries = [{"path": project, "uuid": "phone-shell-test", "name": os.path.basename(project)}]
    entries += [{"path": p, "uuid": "u-%d" % i, "name": os.path.basename(p)} for i, p in enumerate(extra)]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"last_project": entries[0], "recent_projects": entries}, handle)


@pytest.fixture(scope="module")
def shots():
    folder = tempfile.mkdtemp(prefix="hr-phonefolder-shots-")
    yield folder
    if os.environ.get("HR_KEEP_SCREENSHOTS") == "1":
        for name in os.listdir(folder):
            shutil.copyfile(os.path.join(folder, name), os.path.join(KEEP, name))
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="module")
def world():
    project = harness.make_project()
    pick = os.path.join(project, "pick")
    for name in ("alpha", "beta", "&lt;b&gt;x"):
        os.makedirs(os.path.join(pick, name))
    with open(os.path.join(pick, "readme.txt"), "w", encoding="utf-8") as handle:
        handle.write("a file: shown dimmed, never picked")
    os.makedirs(os.path.join(pick, ".secret"))
    now = time.time()
    for age, name in ((300, "alpha"), (100, "beta"), (200, "&lt;b&gt;x")):
        os.utime(os.path.join(pick, name), (now - age, now - age))
    os.makedirs(os.path.join(project, "empty"))
    for index in range(505):
        os.makedirs(os.path.join(project, "many", "d%04d" % index))
    gone = tempfile.mkdtemp(prefix="hr-phonefolder-gone-")
    os.rmdir(gone)
    previous = harness.point_workspace_at(project)
    _write_recent(project, [gone, project])     # a hand-edited file may repeat a folder
    server = harness.Server(project)
    try:
        server.start()
        yield {"server": server, "project": project, "pick": pick, "gone": gone}
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _load(browser, world, size=PHONE, mobile=True, headers=NOT_PC):
    browser.send("Network.enable")
    browser.send("Network.setExtraHTTPHeaders", {"headers": headers or {}})
    harness.load_at(browser, world["server"].url, size, mobile=mobile)
    browser.wait_for("window.FolderSheet !== undefined && typeof window.switchProject === 'function'", timeout=45)
    browser.wait_for("document.getElementById('project-btn') !== null", timeout=45)
    return browser


def _close_settled(browser):
    """Close the sheet and wait for its history take-back to finish, so it
    never races the next test's navigation (fix round 2)."""
    browser.eval("window.FolderSheet && window.FolderSheet.close()")
    try:
        browser.wait_for("!(history.state && history.state.folderSheet)", timeout=5)
    except Exception:
        pass        # a test that navigated away or reloaded has nothing to take back


@pytest.fixture
def phone(browser, world):
    _load(browser, world)
    yield browser
    _close_settled(browser)


@pytest.fixture
def desk(browser, world):
    _load(browser, world, size=DESK, mobile=False)
    yield browser
    _close_settled(browser)


def _q(sel):
    return "document.querySelector(%s)" % json.dumps(sel)


def _attr_sel(name, value):
    return "[%s=%s]" % (name, json.dumps(value))


def _assert_not_pc(browser):
    """The server sees this page as another device: a relative path gets the
    remote words. (At the PC the same request answers 'Path not found: ...'.)"""
    answer = browser.eval(
        "fetch('/api/project/open',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({path:'relative-probe'})}).then(function(r){return r.json();})")
    assert answer == {"status": "error", "message": NOT_FULL}, answer


def _tap(browser, sel):
    browser.eval("(function(){var n=%s; if(!n) throw new Error('missing %s'); n.click();})()"
                 % (_q(sel), sel.replace("'", "")))


def _key(browser, key, code=None, vk=0, mods=0, text=None):
    for kind in ("keyDown", "keyUp"):
        params = {"type": kind, "key": key, "code": code or key, "windowsVirtualKeyCode": vk,
                  "nativeVirtualKeyCode": vk, "modifiers": mods}
        if text and kind == "keyDown":
            params["text"] = text
        browser.send("Input.dispatchKeyEvent", params)


def _type(browser, sel, value):
    browser.eval("(function(){var f=%s; f.focus(); f.value=''; })()" % _q(sel))
    browser.send("Input.insertText", {"text": value})


def _not_busy(browser):
    browser.wait_for("!%s.hasAttribute('aria-busy')" % _q("#hr-folder-sheet"), timeout=15)


def _open_sheet(browser):
    _assert_not_pc(browser)
    browser.eval("window.__pfSwitch = [];"
                 "if (!window.__pfWrapped) { window.__pfWrapped = true; var o = window.fetch.bind(window);"
                 "window.fetch = function (u, opts) { var p = o(u, opts);"
                 " if (String(u).indexOf('/api/project/switch') !== -1) {"
                 "  p.then(function (r) { r.clone().json().then(function (b) { window.__pfSwitch.push(b); }); }); }"
                 " return p; }; }")
    _tap(browser, "#project-btn")
    browser.wait_for(_q("#hr-folder-sheet") + " && " + _q("#hr-folder-sheet") + ".open", timeout=15)
    browser.wait_for(_q("[data-drive-path]") + " !== null", timeout=15)
    _not_busy(browser)


def _screen(browser):
    return browser.eval(_q("#hr-folder-sheet") + ".getAttribute('data-screen')")


def _where(browser):
    return browser.eval(_q("[data-folder-crumb]") + ".getAttribute('data-path')")


def _wait_where(browser, path):
    browser.wait_for("%s.getAttribute('data-path') === %s" % (_q("[data-folder-crumb]"), json.dumps(path)), timeout=15)
    _not_busy(browser)


def _go(browser, path):
    """Show ``path`` the way a pro does: the path box, then Enter."""
    _tap(browser, "[data-folder-edit-path]")
    browser.wait_for("!%s.hidden" % _q("[data-folder-path-form]"))
    _type(browser, "[data-folder-path-input]", path)
    _key(browser, "Enter", vk=13, text="\r")
    _wait_where(browser, path)


def _phone_at(browser, world, path):
    _open_sheet(browser)
    recent = _attr_sel("data-recent-path", world["project"])
    browser.wait_for(_q(recent) + " !== null", timeout=15)
    _tap(browser, recent)                       # a recent project: its folder view, the project picked
    _wait_where(browser, os.path.dirname(world["project"]))
    if path != os.path.dirname(world["project"]):
        _go(browser, path)


def _texts(browser, sel):
    return browser.eval("Array.prototype.map.call(document.querySelectorAll(%s), function (n) {"
                        " return n.textContent; })" % json.dumps(sel))


def _text(browser, sel):
    return browser.eval("(%s || {}).textContent || ''" % _q(sel))


def _stub(browser, needle, status, body, delay_ms=0):
    browser.eval("window.__pfOrig = window.__pfOrig || window.fetch; window.fetch = function (u, o) {"
                 " if (String(u).indexOf(%s) !== -1) { return new Promise(function (ok) { setTimeout(function () {"
                 " ok(new Response(JSON.stringify(%s), {status: %d, headers: {'Content-Type': 'application/json'}}));"
                 " }, %d); }); } return window.__pfOrig(u, o); };"
                 % (json.dumps(needle), json.dumps(body), status, delay_ms))


def _unstub(browser):
    browser.eval("if (window.__pfOrig) { window.fetch = window.__pfOrig; }")


def _small_targets(browser, minimum):
    return browser.eval(
        "Array.prototype.filter.call(document.querySelectorAll('#hr-folder-sheet button, #hr-folder-sheet input,"
        " #hr-folder-sheet .hr-folder-menu-item'), function (n) {"
        " if (n.closest('[hidden]') || n.getAttribute('aria-hidden') === 'true' || n.type === 'checkbox' || n.type === 'radio') return false;"
        " var r = n.getBoundingClientRect(); return r.width > 0 && r.height < %d; })"
        ".map(function (n) { return n.outerHTML.slice(0, 90); })" % minimum)


# ---------------------------------------------------------------------------
# the phone: Locations first, then the folder view
# ---------------------------------------------------------------------------

def test_phone_opens_in_app_sheet_not_dialog(phone, world):
    _open_sheet(phone)
    assert phone.eval("window.__pfSwitch") == [{"status": "use-sheet"}]
    assert phone.eval(_q("#hr-folder-sheet") + ".open") is True
    assert _text(phone, ".hr-folder-title") == "Open a project"
    assert _screen(phone) == "locations"


def test_recent_first_then_folders(phone, world):
    # the phone's first screen, Locations: Recent projects, Quick access, then the drives
    _open_sheet(phone)
    phone.wait_for(_q("[data-recent-path]") + " !== null", timeout=15)
    headings = _texts(phone, "#hr-folder-sheet .hr-folder-places .hr-folder-heading")
    assert headings == ["Recent projects", "Quick access", "This PC"]
    assert phone.eval("document.querySelectorAll(%s).length" % json.dumps(
        _attr_sel("data-recent-path", world["project"]))) == 1      # one row per folder
    assert phone.eval("document.querySelectorAll('[data-drive-path]').length") >= 1
    assert phone.eval(_q("[data-folder-browse]") + ".getBoundingClientRect().height") == 0


def test_locations_tap_opens_folder_view_and_back_returns(phone, world):
    _open_sheet(phone)
    drive = phone.eval(_q("[data-drive-path]") + ".getAttribute('data-drive-path')")
    _tap(phone, _attr_sel("data-drive-path", drive))
    _wait_where(phone, drive)
    assert _screen(phone) == "folder"
    assert phone.eval(_q("[data-folder-places]") + ".getBoundingClientRect().height") == 0
    _tap(phone, "[data-folder-up]")              # a drive root: the back arrow returns to Locations
    phone.wait_for("%s.getAttribute('data-screen') === 'locations'" % _q("#hr-folder-sheet"))


def test_breadcrumbs_are_tappable_and_the_last_is_bold(phone, world):
    _phone_at(phone, world, world["pick"])
    labels = _texts(phone, "[data-crumb-path]")
    assert labels[0] == "This PC" and labels[-2:] == [os.path.basename(world["project"]), "pick"]
    weight = phone.eval("getComputedStyle(%s).fontWeight" % _q(".hr-folder-crumb.is-here"))
    assert int(weight) >= 600
    _tap(phone, _attr_sel("data-crumb-path", world["project"]))
    _wait_where(phone, world["project"])
    _tap(phone, "[data-folder-up]")
    _wait_where(phone, os.path.dirname(world["project"]))
    # the bar scrolls sideways on the phone; the page never does
    assert phone.eval("document.documentElement.scrollWidth") <= PHONE[0]


def test_path_box_goes_there_and_a_bad_path_keeps_the_box(phone, world):
    _phone_at(phone, world, world["pick"])
    _tap(phone, "[data-folder-crumb-end]")        # the empty end of the bar turns it into a path box
    phone.wait_for("!%s.hidden" % _q("[data-folder-path-form]"))
    assert phone.eval(_q("[data-folder-path-input]") + ".value") == world["pick"]
    _type(phone, "[data-folder-path-input]", os.path.join(world["project"], "nope"))
    _key(phone, "Enter", vk=13, text="\r")
    phone.wait_for("!%s.hidden" % _q("[data-folder-path-error]"))
    assert _text(phone, "[data-folder-path-error]") == "Can't open that folder. " + GONE
    assert phone.eval("!%s.hidden" % _q("[data-folder-path-form]")) is True
    _type(phone, "[data-folder-path-input]", "\\\\nas\\share")
    _key(phone, "Enter", vk=13, text="\r")
    phone.wait_for("%s.textContent.indexOf(%s) !== -1" % (_q("[data-folder-path-error]"), json.dumps(NETWORK)))
    _key(phone, "Escape", vk=27)
    phone.wait_for("%s.hidden" % _q("[data-folder-path-form]"))
    assert phone.eval(_q("#hr-folder-sheet") + ".open") is True     # Escape closed the box, not the sheet
    _go(phone, os.path.join(world["pick"], "beta"))


def test_rows_look_like_a_file_explorer(phone, world):
    _phone_at(phone, world, world["pick"])
    rows = phone.eval(
        "Array.prototype.map.call(document.querySelectorAll('[data-folder-list] .hr-folder-row'), function (n) {"
        " var r = n.getBoundingClientRect(); return {name: n.querySelector('.hr-folder-name').textContent,"
        " kind: n.getAttribute('data-kind'), svg: !!n.querySelector('svg path'), glyph: !!n.querySelector('i'),"
        " date: n.querySelector('.hr-folder-cell-date').textContent, h: r.height,"
        " opacity: parseFloat(getComputedStyle(n).opacity)}; })")
    assert [r["name"] for r in rows] == ["&lt;b&gt;x", "alpha", "beta", "readme.txt"]       # folders, then files
    assert [r["kind"] for r in rows] == ["folder", "folder", "folder", "file"]
    assert all(r["svg"] and not r["glyph"] and r["date"] and r["h"] >= ROW_MIN for r in rows), rows
    assert rows[-1]["opacity"] < 0.75 and rows[0]["opacity"] == 1
    # a file cannot be picked
    _tap(phone, _attr_sel("data-folder-path", os.path.join(world["pick"], "readme.txt")))
    assert _text(phone, "[data-folder-open]") == "Open this folder"


def test_tap_selects_chevron_goes_in(phone, world):
    _phone_at(phone, world, world["pick"])
    alpha = os.path.join(world["pick"], "alpha")
    assert _text(phone, "[data-folder-open]") == "Open this folder"
    _tap(phone, _attr_sel("data-folder-path", alpha))
    assert phone.eval(_q(_attr_sel("data-folder-path", alpha)) + ".getAttribute('aria-pressed')") == "true"
    assert _text(phone, "[data-folder-open]") == "Open alpha"
    assert _where(phone) == world["pick"]          # a tap picks; it does not go in
    _tap(phone, _attr_sel("data-folder-go", alpha))
    _wait_where(phone, alpha)
    assert _text(phone, "[data-folder-open]") == "Open this folder"


def test_sort_by_date_from_the_view_menu(phone, world):
    _phone_at(phone, world, world["pick"])
    _tap(phone, "[data-folder-view]")
    phone.wait_for("!%s.hidden" % _q("[data-folder-view-menu]"))
    _tap(phone, "[data-folder-sort=modified]")
    phone.wait_for("%s.textContent === 'beta'" % _q("[data-folder-list] .hr-folder-name"))
    assert _texts(phone, "[data-folder-list] .hr-folder-row[data-kind=folder] .hr-folder-name") == [
        "beta", "&lt;b&gt;x", "alpha"]
    _tap(phone, "[data-folder-sort=name]")
    phone.wait_for("%s.textContent === '&lt;b&gt;x'" % _q("[data-folder-list] .hr-folder-name"))


def test_hidden_folders_from_the_view_menu(phone, world):
    _phone_at(phone, world, world["pick"])
    assert ".secret" not in _texts(phone, "[data-folder-list] .hr-folder-name")
    _tap(phone, "[data-folder-view]")
    _tap(phone, "[data-folder-hidden]")
    phone.wait_for("Array.prototype.some.call(document.querySelectorAll('[data-folder-list] .hr-folder-name'),"
                   " function (n) { return n.textContent === '.secret'; })")
    _tap(phone, "[data-folder-hidden]")
    phone.wait_for("!Array.prototype.some.call(document.querySelectorAll('[data-folder-list] .hr-folder-name'),"
                   " function (n) { return n.textContent === '.secret'; })")


def test_search_icon_filters_this_folder(phone, world):
    _phone_at(phone, world, os.path.join(world["project"], "many"))
    assert _text(phone, "[data-folder-note]") == "Showing the first 500 folders. Type to filter."
    assert phone.eval("document.querySelectorAll('[data-folder-list] .hr-folder-row').length") == 500
    assert phone.eval(_q("[data-folder-searchbar]") + ".hidden") is True
    _tap(phone, "[data-folder-search-btn]")
    phone.wait_for("!%s.hidden" % _q("[data-folder-searchbar]"))
    _type(phone, "[data-folder-filter]", "d050")
    phone.eval("%s.dispatchEvent(new Event('input'))" % _q("[data-folder-filter]"))
    phone.wait_for("document.querySelectorAll('[data-folder-list] .hr-folder-row').length === 5", timeout=15)
    assert _text(phone, "[data-folder-note]") == ""
    _tap(phone, "[data-folder-search-close]")
    phone.wait_for("document.querySelectorAll('[data-folder-list] .hr-folder-row').length === 500", timeout=15)


def test_new_folder_is_named_in_place(phone, world):
    _phone_at(phone, world, os.path.join(world["project"], "empty"))
    assert "This folder is empty" in _text(phone, "[data-folder-state=empty]")
    _tap(phone, "[data-folder-new]")
    phone.wait_for(_q("[data-folder-new-input]") + " !== null")
    assert phone.eval("document.activeElement === %s" % _q("[data-folder-new-input]")) is True
    _type(phone, "[data-folder-new-input]", "bad:name")
    _key(phone, "Enter", vk=13, text="\r")
    phone.wait_for("!%s.hidden" % _q("[data-folder-new-error]"))
    assert "can't" in _text(phone, "[data-folder-new-error]")
    assert phone.eval(_q("[data-folder-new-input]") + " !== null") is True
    _key(phone, "Escape", vk=27)                    # Escape cancels the new folder, not the sheet
    phone.wait_for(_q("[data-folder-new-input]") + " === null")
    assert phone.eval(_q("#hr-folder-sheet") + ".open") is True
    _tap(phone, "[data-folder-new]")
    phone.wait_for(_q("[data-folder-new-input]") + " !== null")
    _type(phone, "[data-folder-new-input]", "fresh one")
    _key(phone, "Enter", vk=13, text="\r")
    made = os.path.join(world["project"], "empty", "fresh one")
    phone.wait_for(_q(_attr_sel("data-folder-path", made)) + " !== null", timeout=15)
    assert os.path.isdir(made)
    phone.wait_for("%s.textContent === 'Open fresh one'" % _q("[data-folder-open]"))
    os.rmdir(made)


def test_states_loading_empty_no_access_not_ready(phone, world):
    _phone_at(phone, world, world["pick"])
    _stub(phone, "/api/project/folders", 200, {"path": "C:\\x", "parent": "C:\\", "at_top": False, "folders": [],
                                               "files": [], "truncated": False, "places": []}, delay_ms=1500)
    try:
        _tap(phone, _attr_sel("data-folder-go", os.path.join(world["pick"], "alpha")))
        phone.wait_for("document.querySelectorAll('[data-folder-list] .hr-folder-skel').length > 0", timeout=5)
        phone.wait_for(_q("[data-folder-state=empty]") + " !== null", timeout=10)
        for status, kind, title in ((403, "no-access", "You don't have permission to open this folder"),
                                    (503, "not-ready", "This drive isn't ready"),
                                    (504, "slow", "That folder took too long to answer.")):
            words = {403: "This PC won't let the IDE read that folder.", 503: "That drive isn't ready.",
                     504: "That folder took too long to answer."}[status]
            _stub(phone, "/api/project/folders", status, {"status": "error", "message": words})
            _tap(phone, _attr_sel("data-crumb-path", "C:\\x"))      # show the same folder again
            phone.wait_for(_q("[data-folder-state=%s]" % kind) + " !== null", timeout=10)
            assert _text(phone, "[data-folder-state=%s] .hr-folder-state-title" % kind) == title
        assert phone.eval(_q("[data-folder-state=slow] [data-folder-retry]") + " !== null") is True
    finally:
        _unstub(phone)


def test_refusal_shows_words_in_sheet(phone, world):
    _open_sheet(phone)
    gone = _attr_sel("data-recent-path", world["gone"])
    phone.wait_for(_q(gone) + " !== null", timeout=15)
    assert "Not found" in _text(phone, gone)
    _tap(phone, gone)
    phone.wait_for(_q("[data-folder-state=gone]") + " !== null", timeout=15)
    assert _text(phone, "[data-folder-state=gone] .hr-folder-state-title") == GONE
    assert phone.eval(_q("#hr-folder-sheet") + ".open") is True
    # an open refused by the server is said in the sheet, never only in a toast
    _stub(phone, "/api/project/open", 404, {"status": "error", "message": GONE})
    try:
        _tap(phone, "[data-folder-up]")
        _not_busy(phone)
        phone.wait_for("!%s.disabled" % _q("[data-folder-open]"))
        _tap(phone, "[data-folder-open]")
        phone.wait_for("%s.textContent === %s" % (_q("[data-folder-error]"), json.dumps("Couldn't open that folder: " + GONE)))
    finally:
        _unstub(phone)


def test_targets_44px_rows_48_and_no_sideways_scroll_at_390(phone, world, shots):
    _open_sheet(phone)
    small = _small_targets(phone, TAP_MIN)
    assert small == [], small
    assert phone.eval("Array.prototype.every.call(document.querySelectorAll('.hr-folder-place'),"
                      " function (n) { return n.getBoundingClientRect().height >= %d; })" % ROW_MIN)
    phone.screenshot(os.path.join(shots, "2026-12-04-phonefolder-390-locations.png"))
    _phone_at(phone, world, world["pick"])
    _tap(phone, _attr_sel("data-folder-path", os.path.join(world["pick"], "alpha")))
    small = _small_targets(phone, TAP_MIN)
    assert small == [], small
    assert phone.eval("document.documentElement.scrollWidth") <= PHONE[0]
    assert phone.eval("(function(){var d=%s; return d.scrollWidth <= d.clientWidth;})()" % _q("#hr-folder-sheet"))
    assert phone.eval(_q("#hr-folder-sheet") + ".getBoundingClientRect().width") <= PHONE[0]
    phone.screenshot(os.path.join(shots, "2026-12-04-phonefolder-390.png"))


def test_folder_name_is_text_not_html(phone, world):
    _phone_at(phone, world, world["pick"])
    assert "&lt;b&gt;x" in _texts(phone, "[data-folder-list] .hr-folder-name")
    _stub(phone, "/api/project/folders", 200, {
        "path": "C:\\x", "parent": "C:\\", "at_top": False, "active_parent": "", "truncated": False, "places": [],
        "files": [], "folders": [{"name": '<img src=x onerror="window.__pwned=1"><b>B</b>', "path": "C:\\x\\y",
                                  "link": False, "modified": 1}]})
    try:
        _tap(phone, "[data-folder-view]")
        _tap(phone, "[data-folder-hidden]")
        phone.wait_for("(%s || {}).textContent === '<img src=x onerror=\"window.__pwned=1\"><b>B</b>'"
                       % _q("[data-folder-list] .hr-folder-name"), timeout=15)
        assert phone.eval("document.querySelectorAll('[data-folder-list] img, [data-folder-list] b').length") == 0
        assert phone.eval("window.__pwned === undefined")
    finally:
        _unstub(phone)


def test_escape_and_back_close_sheet(phone, world):
    _open_sheet(phone)
    assert phone.eval("history.state && history.state.folderSheet") == 1
    _key(phone, "Escape", vk=27)
    phone.wait_for("!%s.open" % _q("#hr-folder-sheet"), timeout=10)
    phone.wait_for("!(history.state && history.state.folderSheet)", timeout=10)
    _open_sheet(phone)
    phone.eval("history.back()")
    phone.wait_for("!%s.open" % _q("#hr-folder-sheet"), timeout=10)


# Fix round 2: every open pushes exactly one history entry and every close takes
# exactly that entry back, so a person's Back button never needs an extra press.

def _marked(browser):
    return browser.eval("!!(history.state && history.state.folderSheet)")


def _index(browser):
    return browser.eval("navigation.currentEntry.index")


def _closed_at(browser, index):
    browser.wait_for("!%s.open" % _q("#hr-folder-sheet"), timeout=10)
    browser.wait_for("!(history.state && history.state.folderSheet) && navigation.currentEntry.index === %d"
                     % index, timeout=10)


def _reload(browser):
    browser.eval("window.__pfMark = 1; setTimeout(function () { location.reload(); }, 0)")
    browser.wait_for("window.__pfMark === undefined && document.readyState === 'complete'", timeout=30)
    browser.wait_for("window.FolderSheet !== undefined && typeof window.switchProject === 'function'", timeout=45)


def test_reload_with_sheet_open_leaves_no_stale_entry(phone, world):
    # The root cause: a reload keeps an entry's history state, so the sheet's
    # marker outlived the sheet, and the next close landed on it and stayed set.
    _open_sheet(phone)
    assert _marked(phone) is True
    _reload(phone)
    assert _marked(phone) is False
    base = _index(phone)
    _open_sheet(phone)
    assert _index(phone) == base + 1
    _key(phone, "Escape", vk=27)
    _closed_at(phone, base)


def test_every_close_path_takes_back_its_one_entry(phone, world):
    base = _index(phone)
    paths = (
        ("Cancel", lambda: _tap(phone, "[data-folder-cancel]")),
        ("Escape", lambda: _key(phone, "Escape", vk=27)),
        ("Back gesture", lambda: phone.eval("history.back()")),
        ("close()", lambda: phone.eval("window.FolderSheet.close()")),
    )
    for name, close in paths:
        _open_sheet(phone)
        assert _index(phone) == base + 1, name
        close()
        _closed_at(phone, base)
    # moving around inside the sheet (a drive, then the back arrow) pushes nothing
    _open_sheet(phone)
    _tap(phone, "[data-drive-path]")
    phone.wait_for("%s.getAttribute('data-screen') === 'folder'" % _q("#hr-folder-sheet"), timeout=15)
    _not_busy(phone)
    _tap(phone, "[data-folder-up]")
    _not_busy(phone)
    assert _index(phone) == base + 1
    _tap(phone, "[data-folder-cancel]")
    _closed_at(phone, base)
    # a reopen straight after a close replaces, never stacks
    _open_sheet(phone)
    phone.eval("window.FolderSheet.close(); window.FolderSheet.open()")
    phone.wait_for("%s.open && navigation.currentEntry.index === %d" % (_q("#hr-folder-sheet"), base + 1), timeout=10)
    _not_busy(phone)
    assert _marked(phone) is True
    _tap(phone, "[data-folder-cancel]")
    _closed_at(phone, base)
    # the same after a native close (Escape's), whose 'close' event is still queued
    _open_sheet(phone)
    phone.eval("%s.close(); window.FolderSheet.open()" % _q("#hr-folder-sheet"))
    phone.wait_for("%s.open && navigation.currentEntry.index === %d" % (_q("#hr-folder-sheet"), base + 1), timeout=10)
    _not_busy(phone)
    _tap(phone, "[data-folder-cancel]")
    _closed_at(phone, base)
    # Forward into a closed sheet's entry leaves no marker behind for the next close
    phone.eval("history.forward()")
    phone.wait_for("navigation.currentEntry.index === %d" % (base + 1), timeout=10)
    phone.wait_for("!(history.state && history.state.folderSheet)", timeout=10)
    assert phone.eval(_q("#hr-folder-sheet") + ".open") is False


def test_recent_fetch_failure_said(phone, world):
    phone.eval("window.__pfOrig = window.__pfOrig || window.fetch; window.fetch = function (u, o) {"
               " if (String(u).indexOf('/api/project/recent') !== -1) { return Promise.reject(new TypeError('offline')); }"
               " return window.__pfOrig(u, o); };")
    try:
        _open_sheet(phone)
        phone.wait_for("%s.textContent === \"Couldn't load recent projects.\"" % _q("[data-folder-recent-note]"))
        assert phone.eval("document.querySelectorAll('[data-drive-path]').length") > 0
    finally:
        _unstub(phone)


def test_recent_list_capped_at_20(phone, world):
    rows = [{"path": "C:\\r%d" % i, "name": "r%d" % i, "exists": True} for i in range(25)]
    _stub(phone, "/api/project/recent", 200, {"recent_projects": rows})
    try:
        _open_sheet(phone)
        phone.wait_for("document.querySelectorAll('[data-recent-path]').length > 0")
        assert phone.eval("document.querySelectorAll('[data-recent-path]').length") == 20
    finally:
        _unstub(phone)


def test_recent_read_on_each_open(phone, world):
    _open_sheet(phone)
    phone.wait_for(_q("[data-recent-path]") + " !== null")
    assert phone.eval(_q(_attr_sel("data-recent-path", world["pick"]))) is None
    phone.eval("window.FolderSheet.close()")
    _write_recent(world["project"], [world["gone"], world["pick"]])     # the PC opened another meanwhile
    try:
        _open_sheet(phone)
        phone.wait_for(_q(_attr_sel("data-recent-path", world["pick"])) + " !== null", timeout=15)
    finally:
        _write_recent(world["project"], [world["gone"]])


def test_double_tap_sends_one_request(phone, world):
    _assert_not_pc(phone)
    phone.eval("window.__pfCount = 0; window.__pfOrig = window.__pfOrig || window.fetch;"
               "window.fetch = function (u, o) { if (String(u).indexOf('/api/project/switch') !== -1) {"
               " window.__pfCount++; } return window.__pfOrig(u, o); };")
    try:
        assert phone.eval("(function(){var b=%s; b.click(); var held=b.disabled; b.click();"
                          " window.switchProject(); return held;})()" % _q("#project-btn")) is True
        phone.wait_for(_q("#hr-folder-sheet") + " && " + _q("#hr-folder-sheet") + ".open", timeout=15)
        assert phone.eval("window.__pfCount") == 1
        phone.wait_for("!%s.disabled" % _q("#project-btn"))
    finally:
        _unstub(phone)


def test_pc_page_never_sees_sheet(phone, world):
    # The PC's answer is the native dialog's; it is stubbed so nothing opens on this PC.
    _stub(phone, "/api/project/switch", 200, {"status": "cancelled"})
    try:
        phone.eval("window.switchProject()")
        phone.wait_for("!%s.disabled" % _q("#project-btn"))
        assert phone.eval("!!(%s && %s.open)" % (_q("#hr-folder-sheet"), _q("#hr-folder-sheet"))) is False
    finally:
        _unstub(phone)


def test_reveal_hidden_on_phone_shown_at_desk(browser, world):
    probe = ("import('/js/components/explorer-actions.js').then(function (m) {"
             " return m.actionsFor('file').map(function (a) { return a.id; }); })")
    _load(browser, world)
    assert "reveal" not in browser.eval(probe)
    _load(browser, world, size=DESK, mobile=False)
    assert "reveal" in browser.eval(probe)


# ---------------------------------------------------------------------------
# the desktop: a left pane, columns, double-click, the keyboard
# ---------------------------------------------------------------------------

def test_desktop_left_pane_and_columns(desk, world, shots):
    _open_sheet(desk)
    _wait_where(desk, os.path.dirname(world["project"]))       # it starts beside the open project
    rect = desk.eval("(function(){var r=%s.getBoundingClientRect(); return [r.left, r.width];})()" % _q("#hr-folder-sheet"))
    assert 760 <= rect[1] <= 882 and abs(rect[0] - (DESK[0] - rect[1]) / 2) < 4
    pane = desk.eval(_q("[data-folder-places]") + ".getBoundingClientRect().width")
    assert 180 <= pane <= 240
    assert _texts(desk, ".hr-folder-cols .hr-folder-col") == ["Name", "Date modified", "Type"]
    _go(desk, world["pick"])
    types = _texts(desk, "[data-folder-list] .hr-folder-cell-type")
    assert types == ["File folder", "File folder", "File folder", "TXT file"]
    _tap(desk, "[data-sort-col=modified]")
    desk.wait_for("%s.textContent === 'beta'" % _q("[data-folder-list] .hr-folder-name"))
    assert desk.eval(_q("[data-sort-col=modified]") + ".getAttribute('aria-sort')") == "descending"
    _tap(desk, "[data-sort-col=name]")
    desk.wait_for("%s.textContent === '&lt;b&gt;x'" % _q("[data-folder-list] .hr-folder-name"))
    desk.screenshot(os.path.join(shots, "2026-12-04-phonefolder-1280.png"))


def test_desktop_recent_click_picks_double_click_goes_in(desk, world):
    _open_sheet(desk)
    _tap(desk, _attr_sel("data-recent-path", world["project"]))
    _wait_where(desk, os.path.dirname(world["project"]))
    desk.wait_for("%s.textContent === %s" % (_q("[data-folder-open]"), json.dumps("Open " + os.path.basename(world["project"]))))
    _go(desk, world["pick"])
    beta = os.path.join(world["pick"], "beta")
    desk.eval("%s.dispatchEvent(new MouseEvent('dblclick', {bubbles: true}))" % _q(_attr_sel("data-folder-path", beta)))
    _wait_where(desk, beta)
    assert desk.eval(_q("[data-folder-go]")) is None or desk.eval(
        _q(".hr-folder-go") + ".getBoundingClientRect().width") == 0


def test_desktop_keyboard(desk, world):
    _open_sheet(desk)
    _wait_where(desk, os.path.dirname(world["project"]))
    _go(desk, world["pick"])
    desk.eval(_q("[data-folder-list] .hr-folder-row") + ".focus()")
    _key(desk, "ArrowDown", vk=40)
    first, second = (os.path.join(world["pick"], n) for n in ("&lt;b&gt;x", "alpha"))
    desk.wait_for("%s.getAttribute('aria-pressed') === 'true'" % _q(_attr_sel("data-folder-path", second)))
    assert desk.eval("document.activeElement.getAttribute('data-folder-path')") == second
    outline = desk.eval("getComputedStyle(document.activeElement).outlineStyle")
    assert outline != "none"                                   # a visible focus ring
    _key(desk, "ArrowUp", vk=38)
    desk.wait_for("%s.getAttribute('aria-pressed') === 'true'" % _q(_attr_sel("data-folder-path", first)))
    _key(desk, "ArrowDown", vk=40)
    _key(desk, "Enter", vk=13, text="\r")                      # Enter goes into the folder
    _wait_where(desk, second)
    _key(desk, "Backspace", vk=8)                              # Backspace goes up
    _wait_where(desk, world["pick"])
    _key(desk, "ArrowUp", vk=38, mods=1)                       # Alt+Up goes up too
    _wait_where(desk, world["project"])
    _key(desk, "l", code="KeyL", vk=76, mods=2)                # Ctrl+L edits the path
    desk.wait_for("!%s.hidden && document.activeElement === %s" % (
        _q("[data-folder-path-form]"), _q("[data-folder-path-input]")))
    _key(desk, "Escape", vk=27)
    desk.wait_for("%s.hidden" % _q("[data-folder-path-form]"))
    _key(desk, "F4", vk=115)                                   # F4 too
    desk.wait_for("!%s.hidden" % _q("[data-folder-path-form]"))
    _key(desk, "Escape", vk=27)
    desk.wait_for("%s.hidden" % _q("[data-folder-path-form]"))
    _key(desk, "Escape", vk=27)                                # the last Escape closes the sheet
    desk.wait_for("!%s.open" % _q("#hr-folder-sheet"))


def test_light_and_dark_follow_the_ide_theme(desk, world):
    _open_sheet(desk)
    dark = desk.eval("getComputedStyle(%s).backgroundColor" % _q("#hr-folder-sheet"))
    desk.eval("document.documentElement.setAttribute('data-theme', 'light')")
    try:
        light = desk.eval("getComputedStyle(%s).backgroundColor" % _q("#hr-folder-sheet"))
        assert dark != light
        lum = desk.eval("(function(c){var m=c.match(/\\d+/g).map(Number); return (m[0]+m[1]+m[2])/3;})(%s)"
                        % json.dumps(light))
        assert lum > 200
    finally:
        desk.eval("document.documentElement.removeAttribute('data-theme')")


def test_a_page_opened_under_another_project_cannot_save(desk, world):
    # CQ 1: another device switched the project; this page's next save is refused,
    # said with a Reload button, and nothing is written into the new project.
    other = os.path.join(world["project"], "pick", "beta")
    _assert_not_pc(desk)
    switched = desk.eval("fetch('/api/project/open',{method:'POST',headers:{'Content-Type':'application/json'},"
                         "body:JSON.stringify({path:%s})}).then(function(r){return r.json();})" % json.dumps(other))
    assert switched["status"] == "success", switched
    try:
        status = desk.eval("window.hrProjectFetch('/api/files/write', {method: 'POST', headers: {'Content-Type':"
                           " 'application/json'}, body: JSON.stringify({filename: 'stale.txt', content: 'x'})})"
                           ".then(function (r) { return r.status; })")
        assert status == 409
        desk.wait_for(_q("#hr-project-changed") + " !== null && !%s.hidden" % _q("#hr-project-changed"))
        assert _text(desk, ".hr-project-changed-text") == \
            "This project was changed on another device. Reload to keep working."
        assert _text(desk, ".hr-project-changed-reload") == "Reload"
        assert not os.path.exists(os.path.join(other, "stale.txt"))
    finally:
        back = desk.eval("fetch('/api/project/open',{method:'POST',headers:{'Content-Type':'application/json'},"
                         "body:JSON.stringify({path:%s})}).then(function(r){return r.json();})" % json.dumps(world["project"]))
        assert back["status"] == "success", back


# ---------------------------------------------------------------------------
# fix round 3: a stale page never loses the person's unsaved text
# ---------------------------------------------------------------------------

FIX = harness.FIXTURE_FILE
BAR = "#hr-project-changed"
KEPT = "#hr-unsaved-kept"


def _editor_ready(browser):
    browser.wait_for("!!(window.editorInstance && window.monaco && window.hrEditorModels && window.HrStalePage)",
                     timeout=90)


def _open_dirty(browser, text):
    """Open the fixture file and type into it, the way a person does."""
    _editor_ready(browser)
    browser.eval("window.openFileInEditor(%s)" % json.dumps(FIX))
    browser.wait_for("window.currentOpenFile === %s && window.editorInstance.getValue().indexOf('MARKER') !== -1"
                     % json.dumps(FIX), timeout=20)
    browser.eval("window.editorInstance.focus(); window.editorInstance.setPosition({lineNumber: 1, column: 1});")
    browser.send("Input.insertText", {"text": text})
    browser.wait_for("window.getOpenMonacoEntry(%s).dirty === true" % json.dumps(FIX))


def _switch_to(browser, path):
    answer = browser.eval("fetch('/api/project/open',{method:'POST',headers:{'Content-Type':'application/json'},"
                          "body:JSON.stringify({path:%s})}).then(function(r){return r.json();})" % json.dumps(path))
    assert answer["status"] == "success", answer


def _ctrl_s(browser):
    browser.eval("window.editorInstance.focus()")
    _key(browser, "s", code="KeyS", vk=83, mods=2)
    browser.wait_for("%s !== null && !%s.hidden" % (_q(BAR), _q(BAR)), timeout=15)


def _reloaded(browser):
    browser.wait_for("window.__pfMark === undefined && document.readyState === 'complete'", timeout=30)


def _settle(browser, ms=800):
    """Proving a NEGATIVE (no reload happened) needs a moment for one to start."""
    browser.eval("new Promise(function (ok) { setTimeout(ok, %d); })" % ms)


def _fixture_on_disk(world):
    with open(os.path.join(world["project"], FIX), encoding="utf-8") as handle:
        return handle.read()


def _put_fixture_back(world):
    with open(os.path.join(world["project"], FIX), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(harness.FIXTURE_BYTES)


def test_refused_save_keeps_focus_and_typing_never_reloads(desk, world):
    _open_dirty(desk, "# unsaved-a1 ")
    _assert_not_pc(desk)
    _switch_to(desk, world["pick"])                      # another device opened another project
    try:
        desk.eval("window.__pfMark = 1")
        _ctrl_s(desk)                                    # refused: the bar says so
        assert desk.eval(_q(BAR) + ".getAttribute('role')") == "status"
        assert desk.eval(_q(BAR) + ".getAttribute('aria-live')") == "polite"
        assert desk.eval("document.activeElement.classList.contains('hr-project-changed-reload')") is False
        assert desk.eval("window.editorInstance.hasTextFocus()") is True
        _key(desk, " ", code="Space", vk=32, text=" ")   # the person keeps typing
        _key(desk, "Enter", vk=13, text="\r")
        _settle(desk)
        assert desk.eval("window.__pfMark") == 1, "a key typed after the refused save reloaded the page"
        assert "# unsaved-a1" in desk.eval("window.editorInstance.getValue()")
    finally:
        _switch_to(desk, world["project"])


def test_reload_keeps_unsaved_text_and_brings_it_back(desk, world):
    name = os.path.basename(world["project"])
    _open_dirty(desk, "# KEPT-7c1 ")
    _assert_not_pc(desk)
    _switch_to(desk, world["pick"])
    try:
        _ctrl_s(desk)
        desk.eval("window.__pfMark = 1")
        _tap(desk, ".hr-project-changed-reload")
        _reloaded(desk)
        _editor_ready(desk)
        desk.wait_for("%s !== null && !%s.hidden" % (_q(KEPT), _q(KEPT)), timeout=20)
        assert _text(desk, KEPT + " .hr-project-changed-text") == \
            "1 unsaved file from %s is kept in this tab." % name
        assert _text(desk, "[data-kept-open]") == "Open " + name
        keys = desk.eval("Object.keys(sessionStorage).filter(function (k) { return k.indexOf('hr-unsaved-kept:') === 0; })")
        assert len(keys) == 1, keys
        assert desk.eval("Object.keys(localStorage).filter(function (k) { return k.indexOf('hr-unsaved') === 0; })") == []
        assert "KEPT-7c1" not in _fixture_on_disk(world)
        desk.eval("window.__pfMark = 1")
        _tap(desk, "[data-kept-open]")                   # back to the project the text belongs to
        _reloaded(desk)
        _editor_ready(desk)
        desk.wait_for("%s !== null && !%s.hidden && %s.textContent.indexOf('Restored') === 0"
                      % (_q(KEPT), _q(KEPT), _q(KEPT + " .hr-project-changed-text")), timeout=20)
        assert _text(desk, KEPT + " .hr-project-changed-text") == "Restored 1 unsaved file. It is not saved yet:"
        desk.wait_for("window.currentOpenFile === %s && window.editorInstance.getValue().indexOf('# KEPT-7c1') === 0"
                      % json.dumps(FIX), timeout=20)
        assert desk.eval("window.getOpenMonacoEntry(%s).dirty" % json.dumps(FIX)) is True
        assert "KEPT-7c1" not in _fixture_on_disk(world)  # restored as unsaved, never written
        assert desk.eval("Object.keys(sessionStorage).filter(function (k) { return k.indexOf('hr-unsaved-kept:') === 0; })") == []
    finally:
        desk.eval("try { Object.keys(sessionStorage).forEach(function (k) { if (k.indexOf('hr-unsaved-kept:') === 0)"
                  " sessionStorage.removeItem(k); }); } catch (e) {}")
        _switch_to(desk, world["project"])


def test_browser_reload_while_the_bar_shows_keeps_text(desk, world):
    # The person presses F5 instead of the bar's Reload: the text is kept all the same.
    name = os.path.basename(world["project"])
    _open_dirty(desk, "# KEPT-f5 ")
    _assert_not_pc(desk)
    _switch_to(desk, world["pick"])
    try:
        _ctrl_s(desk)
        desk.eval("window.__pfMark = 1; location.reload()")
        _reloaded(desk)
        desk.wait_for("%s !== null && !%s.hidden" % (_q(KEPT), _q(KEPT)), timeout=20)
        assert _text(desk, KEPT + " .hr-project-changed-text") == \
            "1 unsaved file from %s is kept in this tab." % name
        kept = desk.eval("(function () { var k = Object.keys(sessionStorage).filter(function (k) {"
                         " return k.indexOf('hr-unsaved-kept:') === 0; }); return k.length === 1 ?"
                         " JSON.parse(sessionStorage.getItem(k[0])).files : k; })()")
        assert [f["path"] for f in kept] == [FIX] and kept[0]["text"].startswith("# KEPT-f5")
        _tap(desk, "[data-kept-later]")                  # Not now: hidden, still kept
        desk.wait_for(_q(KEPT) + ".hidden")
    finally:
        desk.eval("try { Object.keys(sessionStorage).forEach(function (k) { if (k.indexOf('hr-unsaved-kept:') === 0)"
                  " sessionStorage.removeItem(k); }); } catch (e) {}")
        _switch_to(desk, world["project"])


def test_reload_asks_first_when_the_tab_cannot_keep_text(desk, world):
    _open_dirty(desk, "# unsaved-q2 ")
    _assert_not_pc(desk)
    desk.eval("Storage.prototype.setItem = function () { throw new DOMException('full', 'QuotaExceededError'); }")
    _switch_to(desk, world["pick"])
    try:
        _ctrl_s(desk)
        desk.eval("window.__pfMark = 1")
        _tap(desk, ".hr-project-changed-reload")
        desk.wait_for("%s.textContent.indexOf('Reloading now') === 0" % _q(BAR + " .hr-project-changed-text"))
        assert _text(desk, BAR + " .hr-project-changed-text") == \
            "Reloading now would lose unsaved changes in 1 file. This browser couldn't keep them."
        assert _text(desk, "[data-stale-reload-anyway]") == "Reload anyway"
        assert _text(desk, "[data-stale-keep-editing]") == "Keep editing"
        _settle(desk)
        assert desk.eval("window.__pfMark") == 1           # asked, never reloaded
        _tap(desk, "[data-stale-keep-editing]")
        desk.wait_for("%s.textContent === %s" % (_q(BAR + " .hr-project-changed-text"),
                      json.dumps("This project was changed on another device. Reload to keep working.")))
        assert "# unsaved-q2" in desk.eval("window.editorInstance.getValue()")
        _tap(desk, ".hr-project-changed-reload")
        desk.wait_for(_q("[data-stale-reload-anyway]") + " !== null && !" + _q("[data-stale-reload-anyway]") + ".hidden")
        _tap(desk, "[data-stale-reload-anyway]")          # the person's own choice
        _reloaded(desk)
    finally:
        _switch_to(desk, world["project"])


def test_huge_buffer_over_the_quota_asks_first(desk, world):
    _editor_ready(desk)
    answer = desk.eval(
        "(function () { var m = window.hrEditorModels;"
        " m.set('huge.txt', {path: 'huge.txt', dirty: true, model: {getValue: function () { return 'x'.repeat(12e6); }}});"
        " try { return window.HrStalePage.keep('C:\\\\some\\\\root'); } finally { m.delete('huge.txt'); } })()")
    assert answer == {"ok": False, "count": 1}, answer
    assert desk.eval("Object.keys(sessionStorage).filter(function (k) { return k.indexOf('hr-unsaved-kept:') === 0; })") == []


def test_restore_never_writes_disk_when_the_file_changed_or_went(desk, world):
    _editor_ready(desk)
    root = desk.eval("window.hrPageRoot")
    answer = desk.eval(
        "(function () { var m = window.hrEditorModels; var fake = function (p, t) {"
        " m.set(p, {path: p, dirty: true, model: {getValue: function () { return t; }}}); };"
        " fake(%s, 'KEPT-CHANGED'); fake('gone-note.txt', 'KEPT-GONE');"
        " try { return window.HrStalePage.keep(%s); } finally { m.delete(%s); m.delete('gone-note.txt'); } })()"
        % (json.dumps(FIX), json.dumps(root), json.dumps(FIX)))
    assert answer == {"ok": True, "count": 2}, answer
    with open(os.path.join(world["project"], FIX), "w", encoding="utf-8") as handle:
        handle.write("DISK-CHANGED\n")                   # changed on disk meanwhile
    try:
        desk.eval("window.__pfMark = 1; location.reload()")
        _reloaded(desk)
        _editor_ready(desk)
        desk.wait_for("%s !== null && %s.textContent === %s" % (_q(KEPT + " .hr-project-changed-text"),
                      _q(KEPT + " .hr-project-changed-text"),
                      json.dumps("Restored 2 unsaved files. They are not saved yet:")), timeout=20)
        assert _texts(desk, "[data-kept-file]") == [FIX, "gone-note.txt"]
        assert desk.eval("window.getOpenMonacoEntry(%s).model.getValue()" % json.dumps(FIX)) == "KEPT-CHANGED"
        assert desk.eval("window.getOpenMonacoEntry(%s).dirty" % json.dumps(FIX)) is True
        _tap(desk, _attr_sel("data-kept-file", "gone-note.txt"))
        desk.wait_for("window.currentOpenFile === 'gone-note.txt' && window.editorInstance.getValue() === 'KEPT-GONE'",
                      timeout=15)
        assert desk.eval("window.getOpenMonacoEntry('gone-note.txt').dirty") is True
        assert _fixture_on_disk(world) == "DISK-CHANGED\n"    # never overwritten
        assert not os.path.exists(os.path.join(world["project"], "gone-note.txt"))   # never made
        _tap(desk, "[data-kept-ok]")
        desk.wait_for(_q(KEPT) + ".hidden")
    finally:
        _put_fixture_back(world)


def test_stale_bar_fits_the_phone_and_asks_there_too(phone, world, shots):
    _editor_ready(phone)
    _assert_not_pc(phone)
    phone.eval("window.hrEditorModels.set('phone-note.txt', {path: 'phone-note.txt', dirty: true,"
               " model: {getValue: function () { return 'typed on the phone'; }}});"
               "Storage.prototype.setItem = function () { throw new DOMException('no', 'SecurityError'); }")
    _switch_to(phone, world["pick"])
    try:
        status = phone.eval("window.hrProjectFetch('/api/files/write', {method: 'POST', headers: {'Content-Type':"
                            " 'application/json'}, body: JSON.stringify({filename: 'x.txt', content: 'x'})})"
                            ".then(function (r) { return r.status; })")
        assert status == 409
        phone.wait_for("%s !== null && !%s.hidden" % (_q(BAR), _q(BAR)))
        phone.eval("window.__pfMark = 1")
        _tap(phone, ".hr-project-changed-reload")
        phone.wait_for(_q("[data-stale-reload-anyway]") + " !== null && !" + _q("[data-stale-reload-anyway]") + ".hidden")
        assert phone.eval("document.activeElement.hasAttribute('data-stale-keep-editing')") is True
        small = phone.eval("Array.prototype.filter.call(document.querySelectorAll('#hr-page-bars button'), function (b) {"
                           " var r = b.getBoundingClientRect(); return r.width > 0 && r.height < %d; }).length" % TAP_MIN)
        assert small == 0
        edge = phone.eval("(function(){var r=%s.getBoundingClientRect(); return [r.left, r.right];})()" % _q(BAR))
        assert edge[0] >= 0 and edge[1] <= PHONE[0]
        assert phone.eval("document.documentElement.scrollWidth") <= PHONE[0]
        phone.screenshot(os.path.join(shots, "2026-12-04-phonefolder-stale-390.png"))
        _tap(phone, "[data-stale-keep-editing]")
        assert phone.eval("window.__pfMark") == 1
    finally:
        phone.eval("window.hrEditorModels.delete('phone-note.txt')")
        _switch_to(phone, world["project"])


def test_phone_top_level_failure_says_so_with_try_again(phone, world):
    # CQ 2 (round 3): the phone's first screen never shows empty headings
    _assert_not_pc(phone)
    _stub(phone, "/api/project/folders", 500, {"status": "error", "message": "boom"})
    try:
        _tap(phone, "#project-btn")
        phone.wait_for(_q("#hr-folder-sheet") + " && " + _q("#hr-folder-sheet") + ".open", timeout=15)
        failed = "[data-folder-drives] [data-folder-state]"
        phone.wait_for(_q(failed) + " !== null", timeout=15)
        assert _text(phone, failed + " .hr-folder-state-title") == "Couldn't list that folder."
        assert _text(phone, "[data-folder-drives] [data-folder-retry]") == "Try again"
    finally:
        _unstub(phone)
    _tap(phone, "[data-folder-drives] [data-folder-retry]")
    phone.wait_for(_q("[data-drive-path]") + " !== null", timeout=15)
    assert phone.eval(_q(failed)) is None


LOGIN_WORDS = "Signing in to Claude Code opens a browser on the PC, so start it at the PC."


def test_phone_claude_login_tap_says_why_in_the_form(phone, world):
    # fix round 4: `claude login` opens a browser on the PC, so the phone's tap
    # is refused by the server, and the form says why -- never a silent failure
    _assert_not_pc(phone)          # the refusal must come before any start, so this is first
    # Today's Settings shell draws no Claude Code sign-in; the form that has it
    # (settings-tabs/agent-crud.js) is mounted here from its own renderer, at 390.
    phone.eval("(function () { var host = document.createElement('div'); host.id = 'pf-login-host';"
               " host.style.cssText = 'position:fixed;inset:0;overflow:auto;z-index:99999;background:#111';"
               " host.innerHTML = window.renderAddAgentView(); document.body.appendChild(host);"
               " for (var n = document.getElementById('claude-code-controls-add'); n && n !== host; n = n.parentElement) {"
               " n.classList.remove('hidden'); if (n.style.display === 'none') n.style.display = 'block'; } })()")
    phone.wait_for(_q("#cc-login-btn-add") + " !== null", timeout=15)
    # the status check, answered as "installed, not signed in", shows the Login button
    _stub(phone, "/api/claude-code/status", 200, {"installed": True, "authenticated": False, "version": "test"})
    try:
        phone.eval("window.checkClaudeCodeStatus('add')")
        phone.wait_for("!" + _q("#cc-login-btn-add") + ".classList.contains('hidden')", timeout=15)
    finally:
        _unstub(phone)
    try:
        _tap(phone, "#cc-login-btn-add")
        msg = "#cc-auth-msg-add"
        phone.wait_for("%s.textContent === %s" % (_q(msg), json.dumps(LOGIN_WORDS)), timeout=15)
        assert phone.eval(_q(msg) + ".classList.contains('hidden')") is False
        assert phone.eval(_q("#cc-login-btn-add") + ".disabled") is False      # can be tried at the PC later
        box = phone.eval("(function(){var r=%s.getBoundingClientRect(); return [r.left, r.right, r.width];})()" % _q(msg))
        assert box[2] > 0 and box[0] >= 0 and box[1] <= PHONE[0]
    finally:
        phone.eval("var h = document.getElementById('pf-login-host'); if (h) h.remove();")


#: Every read of the project root fails until the test says the server is back
#: (a server restarting while the page loads); file writes are recorded with
#: the stamp they carried.
_ROOT_DOWN_AT_LOAD = """
(function () {
    var real = window.fetch;
    window.__pfRootFails = 0; window.__pfRootBack = false; window.__pfStamps = [];
    window.fetch = function (input, init) {
        var url = String((input && input.url) || input);
        if (url.indexOf('/api/files/root') !== -1 && !window.__pfRootBack) {
            window.__pfRootFails += 1;
            return Promise.reject(new TypeError('the server is restarting'));
        }
        if (url.indexOf('/api/files/') !== -1 && init && String(init.method).toUpperCase() === 'POST') {
            window.__pfStamps.push([url, new Headers(init.headers || {}).get('X-HR-Project-Root')]);
        }
        return real.apply(this, arguments);
    };
})();
"""


def test_a_root_read_that_failed_at_load_is_read_again_by_the_first_save(desk, world):
    # CQ 3 (round 4): the stamp is never silently off for the page's whole life
    added = desk.send("Page.addScriptToEvaluateOnNewDocument", {"source": _ROOT_DOWN_AT_LOAD})
    try:
        desk.eval("window.__pfMark = 1; location.reload()")
        _reloaded(desk)
        _editor_ready(desk)
        assert desk.eval("window.__pfRootFails") >= 1
        desk.eval("window.__pfRootBack = true")           # the server is back
        _open_dirty(desk, "# stamped-r4 ")
        desk.eval("window.editorInstance.focus()")
        _key(desk, "s", code="KeyS", vk=83, mods=2)       # the person saves
        desk.wait_for("window.getOpenMonacoEntry(%s).dirty === false" % json.dumps(FIX), timeout=15)
        writes = desk.eval("window.__pfStamps")
        assert writes, "the save sent no file write"
        root = desk.eval("fetch('/api/files/root').then(function (r) { return r.json(); })"
                         ".then(function (d) { return encodeURIComponent(d.root); })")
        assert root and {stamp for _url, stamp in writes} == {root}, writes
        assert "# stamped-r4" in _fixture_on_disk(world)
    finally:
        desk.send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": added["identifier"]})
        _put_fixture_back(world)
        desk.eval("location.reload()")
        _reloaded(desk)


# ---------------------------------------------------------------------------
# fix round 5: Open never loses unsaved text, and never opens the folder being left
# ---------------------------------------------------------------------------

ASK = "Reloading now would lose unsaved changes in 1 file. This browser couldn't keep them."
_CLEAR_KEPT = ("try { Object.keys(sessionStorage).forEach(function (k) { if (k.indexOf('hr-unsaved-kept:') === 0)"
               " sessionStorage.removeItem(k); }); } catch (e) {}")
_REFUSE_STORAGE = ("window.__pfSetItem = window.__pfSetItem || Storage.prototype.setItem;"
                   "Storage.prototype.setItem = function () { throw new DOMException('full', 'QuotaExceededError'); };")
_ALLOW_STORAGE = "if (window.__pfSetItem) { Storage.prototype.setItem = window.__pfSetItem; }"
_FAKE_DIRTY = ("window.hrEditorModels.set('note-r5.txt', {path: 'note-r5.txt', dirty: true,"
               " model: {getValue: function () { return 'typed, not saved'; }}});")


def _delay(browser, needle, delay_ms):
    """The real route, answered ``delay_ms`` late (a phone over Tailscale, a slow
    drive); every POST to /api/project/open is recorded in __pfOpenPosts."""
    browser.eval("window.__pfOrig = window.__pfOrig || window.fetch; window.__pfOpenPosts = [];"
                 "window.fetch = function (u, o) { var s = String(u);"
                 " if (s.indexOf('/api/project/open') !== -1) { window.__pfOpenPosts.push(o && o.body); }"
                 " if (s.indexOf(%s) !== -1) { return new Promise(function (ok) { setTimeout(ok, %d); })"
                 ".then(function () { return window.__pfOrig(u, o); }); }"
                 " return window.__pfOrig(u, o); };" % (json.dumps(needle), delay_ms))


def _root(browser):
    root = browser.eval("fetch('/api/files/root').then(function (r) { return r.json(); })")
    return os.path.normcase(os.path.normpath(root["root"]))


def test_open_waits_while_a_folder_loads(phone, world):
    # CQ 2 (run 5): Open during a slow listing opened the folder being left
    _phone_at(phone, world, world["pick"])
    alpha = os.path.join(world["pick"], "alpha")
    beta = os.path.join(world["pick"], "beta")
    _delay(phone, "/api/project/folders", 1500)
    try:
        during = phone.eval(
            "(function () { var q = function (s) { return document.querySelector(s); };"
            " q(%s).click();                                    /* go into alpha */"
            " var out = {open: q('[data-folder-open]').disabled, mk: q('[data-folder-new]').disabled,"
            "  busy: q('#hr-folder-sheet').getAttribute('aria-busy')};"
            " q('[data-folder-open]').click();                  /* a tap while it loads */"
            " var row = q(%s); if (row) { row.click(); }        /* a row of the folder being left */"
            " out.picked = row ? row.getAttribute('aria-pressed') : 'gone';"
            " return out; })()"
            % (json.dumps(_attr_sel("data-folder-go", alpha)), json.dumps(_attr_sel("data-folder-path", beta))))
        assert during["open"] is True and during["mk"] is True and during["busy"] == "true", during
        assert during["picked"] in ("false", "gone"), during
        _wait_where(phone, alpha)
        phone.wait_for("!%s.disabled" % _q("[data-folder-open]"))
        assert _text(phone, "[data-folder-open]") == "Open this folder"
        assert phone.eval(_q("[data-folder-open]") + ".title") == alpha
        assert phone.eval(_q("[data-folder-new]") + ".disabled") is False
        assert phone.eval("window.__pfOpenPosts") == []
    finally:
        _unstub(phone)


def test_open_disabled_after_a_refused_listing(phone, world):
    # CQ 4 (run 5): a folder the IDE could not read is not offered to Open
    _phone_at(phone, world, world["pick"])
    alpha = os.path.join(world["pick"], "alpha")
    for status, kind, words in ((403, "no-access", "This PC won't let the IDE read that folder."),
                                (503, "not-ready", "That drive isn't ready.")):
        _stub(phone, "/api/project/folders", status, {"status": "error", "message": words})
        try:
            first = status == 403
            _tap(phone, _attr_sel("data-folder-go" if first else "data-crumb-path", alpha))
            phone.wait_for(_q("[data-folder-state=%s]" % kind) + " !== null", timeout=10)
            _not_busy(phone)
            assert phone.eval(_q("[data-folder-open]") + ".disabled") is True
            assert phone.eval(_q("[data-folder-new]") + ".disabled") is True
        finally:
            _unstub(phone)
    _tap(phone, _attr_sel("data-crumb-path", alpha))     # listed again, now it answers
    phone.wait_for(_q("[data-folder-state]") + " === null || " + _q("[data-folder-state=empty]") + " !== null",
                   timeout=10)
    phone.wait_for("!%s.disabled" % _q("[data-folder-open]"), timeout=10)


def test_open_from_the_sheet_keeps_unsaved_text(desk, world):
    # CQ 1 (run 5): Open reloaded the page and dropped what the person typed
    name = os.path.basename(world["project"])
    _open_dirty(desk, "# KEPT-sheet ")
    try:
        _open_sheet(desk)
        _go(desk, world["pick"])
        desk.wait_for("!%s.disabled" % _q("[data-folder-open]"))
        desk.eval("window.__pfMark = 1")
        _tap(desk, "[data-folder-open]")
        _reloaded(desk)
        assert _root(desk) == os.path.normcase(world["pick"])
        _editor_ready(desk)
        desk.wait_for("%s !== null && !%s.hidden" % (_q(KEPT), _q(KEPT)), timeout=20)
        assert _text(desk, KEPT + " .hr-project-changed-text") == \
            "1 unsaved file from %s is kept in this tab." % name
        assert "KEPT-sheet" not in _fixture_on_disk(world)
        # this page's own unsaved text, when this tab can't keep it, is asked about first
        desk.eval(_REFUSE_STORAGE + _FAKE_DIRTY + "window.__pfMark = 1")
        _tap(desk, "[data-kept-open]")
        desk.wait_for("%s.textContent === %s" % (_q(KEPT + " .hr-project-changed-text"), json.dumps(ASK)))
        assert _text(desk, "[data-kept-open]") == "Open anyway"
        _settle(desk)
        assert desk.eval("window.__pfMark") == 1 and _root(desk) == os.path.normcase(world["pick"])
        desk.eval(_ALLOW_STORAGE + "window.hrEditorModels.delete('note-r5.txt')")
        _tap(desk, "[data-kept-open]")                    # the person's own choice
        _reloaded(desk)
        _editor_ready(desk)
        desk.wait_for("%s !== null && !%s.hidden && %s.textContent.indexOf('Restored') === 0"
                      % (_q(KEPT), _q(KEPT), _q(KEPT + " .hr-project-changed-text")), timeout=20)
        desk.wait_for("window.currentOpenFile === %s && window.editorInstance.getValue().indexOf('# KEPT-sheet') === 0"
                      % json.dumps(FIX), timeout=20)
        assert desk.eval("window.getOpenMonacoEntry(%s).dirty" % json.dumps(FIX)) is True
        assert "KEPT-sheet" not in _fixture_on_disk(world)
    finally:
        desk.eval(_ALLOW_STORAGE + _CLEAR_KEPT)
        _switch_to(desk, world["project"])


def test_open_from_the_sheet_asks_when_text_cannot_be_kept(phone, world, shots):
    _editor_ready(phone)
    alpha = os.path.join(world["pick"], "alpha")
    try:
        phone.eval(_REFUSE_STORAGE + _FAKE_DIRTY)
        _phone_at(phone, world, world["pick"])
        _tap(phone, _attr_sel("data-folder-go", alpha))
        _wait_where(phone, alpha)
        phone.eval("window.__pfMark = 1")
        _tap(phone, "[data-folder-open]")
        phone.wait_for("!%s.hidden" % _q("[data-folder-ask]"))
        assert _text(phone, "[data-folder-ask-text]") == ASK
        assert _text(phone, "[data-folder-ask-keep]") == "Keep editing"
        assert _text(phone, "[data-folder-ask-anyway]") == "Open anyway"
        assert phone.eval("document.activeElement.hasAttribute('data-folder-ask-keep')") is True
        assert phone.eval(_q("[data-folder-open]") + ".disabled") is True     # one decision at a time
        assert _small_targets(phone, TAP_MIN) == []
        assert phone.eval("document.documentElement.scrollWidth") <= PHONE[0]
        phone.screenshot(os.path.join(shots, "2026-12-04-phonefolder-ask-390.png"))
        _settle(phone)
        assert phone.eval("window.__pfMark") == 1                      # asked, nothing opened
        assert _root(phone) == os.path.normcase(world["project"])
        _tap(phone, "[data-folder-ask-keep]")
        phone.wait_for("!%s.open" % _q("#hr-folder-sheet"))
        assert phone.eval("window.hrEditorModels.get('note-r5.txt').dirty") is True
        _close_settled(phone)
        # Open anyway: the person's own choice
        _phone_at(phone, world, world["pick"])
        _tap(phone, _attr_sel("data-folder-go", alpha))
        _wait_where(phone, alpha)
        _tap(phone, "[data-folder-open]")
        phone.wait_for("!%s.hidden" % _q("[data-folder-ask]"))
        _tap(phone, "[data-folder-ask-anyway]")
        _reloaded(phone)
        assert _root(phone) == os.path.normcase(alpha)
    finally:
        phone.eval(_ALLOW_STORAGE)
        _switch_to(phone, world["project"])


def test_a_refused_open_leaves_nothing_kept_and_the_text_in_place(phone, world):
    # the text is kept before the POST; an open the server refuses puts that back
    _editor_ready(phone)
    try:
        phone.eval(_CLEAR_KEPT + _FAKE_DIRTY)
        _phone_at(phone, world, world["pick"])
        _stub(phone, "/api/project/open", 404, {"status": "error", "message": GONE})
        _tap(phone, "[data-folder-open]")
        phone.wait_for("%s.textContent === %s" % (_q("[data-folder-error]"), json.dumps("Couldn't open that folder: " + GONE)))
        assert phone.eval("Object.keys(sessionStorage).filter(function (k) { return k.indexOf('hr-unsaved-kept:') === 0; })") == []
        assert phone.eval("window.hrEditorModels.get('note-r5.txt').dirty") is True
        assert phone.eval(_q("[data-folder-ask]") + ".hidden") is True
        phone.wait_for("!%s.disabled" % _q("[data-folder-open]"))     # free to pick another
    finally:
        _unstub(phone)
        phone.eval(_CLEAR_KEPT + "window.hrEditorModels.delete('note-r5.txt')")


def test_pc_dialog_open_keeps_unsaved_text(browser, world):
    # the PC's own folder dialog reloads too: the same keep, the same ask
    _load(browser, world, size=DESK, mobile=False, headers={})
    try:
        _open_dirty(browser, "# KEPT-pc ")
        _stub(browser, "/api/project/switch", 200, {"status": "success"})   # the person picked in the dialog
        browser.eval(_REFUSE_STORAGE + "window.__pfMark = 1")
        _tap(browser, "#project-btn")
        browser.wait_for("%s !== null && !%s.hidden" % (_q(BAR), _q(BAR)), timeout=15)
        assert _text(browser, BAR + " .hr-project-changed-text") == \
            "The project folder was switched. Reload to open it."
        _settle(browser)
        assert browser.eval("window.__pfMark") == 1
        assert "# KEPT-pc" in browser.eval("window.editorInstance.getValue()")
        browser.eval(_ALLOW_STORAGE)
        browser.wait_for("!%s.disabled" % _q("#project-btn"))
        _tap(browser, "#project-btn")
        _reloaded(browser)
        _editor_ready(browser)
        browser.wait_for("%s !== null && !%s.hidden && %s.textContent.indexOf('Restored') === 0"
                         % (_q(KEPT), _q(KEPT), _q(KEPT + " .hr-project-changed-text")), timeout=20)
        browser.wait_for("window.editorInstance.getValue().indexOf('# KEPT-pc') === 0", timeout=20)
        assert "KEPT-pc" not in _fixture_on_disk(world)
    finally:
        browser.eval(_ALLOW_STORAGE + _CLEAR_KEPT)
        _close_settled(browser)


def test_open_this_folder_switches_project(phone, world):
    # last: it moves the test server to another project
    _phone_at(phone, world, world["pick"])
    target = os.path.join(world["pick"], "alpha")
    _tap(phone, _attr_sel("data-folder-go", target))
    _wait_where(phone, target)
    phone.eval("window.__pfMark = 1")
    _tap(phone, "[data-folder-open]")
    phone.wait_for("window.__pfMark === undefined && document.readyState === 'complete'", timeout=30)
    root = phone.eval("fetch('/api/files/root').then(function (r) { return r.json(); })")
    assert os.path.normcase(os.path.normpath(root["root"])) == os.path.normcase(target)
    # CQ 7: the entry the sheet pushed was taken back before the reload
    assert phone.eval("!(history.state && history.state.folderSheet)") is True


# --- fold round (CQ 1, CQ 2 of run 6) ---

_KEPT_KEYS = "Object.keys(sessionStorage).filter(function (k) { return k.indexOf('hr-unsaved-kept:') === 0; }).length"


def test_picking_another_folder_clears_the_lose_text_ask(phone, world):
    # CQ 1 (run 6): "Open anyway" opened the folder picked BEFORE the person picked another
    _editor_ready(phone)
    alpha = os.path.join(world["pick"], "alpha")
    beta = os.path.join(world["pick"], "beta")
    asking = "!%s.hidden" % _q("[data-folder-ask]")
    try:
        phone.eval(_REFUSE_STORAGE + _FAKE_DIRTY)
        _phone_at(phone, world, world["pick"])
        _tap(phone, _attr_sel("data-folder-path", alpha))
        _tap(phone, "[data-folder-open]")
        phone.wait_for(asking)
        _tap(phone, _attr_sel("data-folder-path", beta))               # a tap picks another folder
        assert phone.eval(_q("[data-folder-ask]") + ".hidden") is True
        assert _text(phone, "[data-folder-open]") == "Open beta"
        assert phone.eval(_q("[data-folder-open]") + ".disabled") is False
        _tap(phone, "[data-folder-open]")
        phone.wait_for(asking)
        phone.eval(_q(_attr_sel("data-folder-path", beta)) + ".focus()")
        _key(phone, "ArrowUp", vk=38)                                  # the keyboard picks another too
        assert phone.eval(_q("[data-folder-ask]") + ".hidden") is True
        assert _text(phone, "[data-folder-open]") == "Open alpha"
        # "Open anyway" now opens the folder on the button, never the one asked about first
        phone.eval("window.__pfOrig = window.__pfOrig || window.fetch; window.__pfOpenPosts = [];"
                   "window.fetch = function (u, o) { if (String(u).indexOf('/api/project/open') !== -1) {"
                   " window.__pfOpenPosts.push(JSON.parse(o.body).path);"
                   " return Promise.resolve(new Response(JSON.stringify({status: 'error', message: %s}),"
                   " {status: 404, headers: {'Content-Type': 'application/json'}})); }"
                   " return window.__pfOrig(u, o); };" % json.dumps(GONE))
        _tap(phone, "[data-folder-open]")
        phone.wait_for(asking)
        _tap(phone, "[data-folder-ask-anyway]")
        phone.wait_for("%s.textContent === %s" % (_q("[data-folder-error]"), json.dumps("Couldn't open that folder: " + GONE)))
        assert phone.eval("window.__pfOpenPosts") == [alpha]
    finally:
        _unstub(phone)
        phone.eval(_ALLOW_STORAGE + _CLEAR_KEPT + "window.hrEditorModels.delete('note-r5.txt')")


def test_an_earlier_opens_undo_never_drops_a_later_keep(phone, world):
    # CQ 2 (run 6): a slow open that failed after a second open had kept the text
    # deleted that copy, and the second open's reload then lost the text
    _editor_ready(phone)
    try:
        phone.eval(_ALLOW_STORAGE + _CLEAR_KEPT + _FAKE_DIRTY)
        got = phone.eval(
            "window.hrKeepUnsaved().then(function (first) { return window.hrKeepUnsaved().then(function (later) {"
            " first.undo(); var afterFirst = %s;"
            " return {first: first.count, later: later.count, afterFirst: afterFirst}; }); })" % _KEPT_KEYS)
        assert got == {"first": 1, "later": 1, "afterFirst": 1}, got
        # one keep alone is still taken back by its own undo
        phone.eval(_CLEAR_KEPT)
        alone = phone.eval("window.hrKeepUnsaved().then(function (k) { k.undo(); return %s; })" % _KEPT_KEYS)
        assert alone == 0
    finally:
        phone.eval(_ALLOW_STORAGE + _CLEAR_KEPT + "window.hrEditorModels.delete('note-r5.txt')")
