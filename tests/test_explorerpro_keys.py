"""explorerpro-2 -- the explorer's selection and keyboard, and the rule that a
dialog for something that cannot be undone opens with the focus on Cancel.

Plan:     docs/PLANS/ide-phone/2026-09-23-explorerpro-the-file-explorer-works-like-a-real-ides.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-explorerpro-2-implement.md
D0 table: docs/superpowers/handbacks/2026-09-23-explorerpro-1/d0-table.md
          (rows 2, 10, 18 and 21 are this slice's scope)

A real Chromium against the real server (ephemeral port, never 8080) on a
throwaway project in the temp dir. Clicks are real clicks (with real Ctrl and
Shift held), keys are real key presses, dialog buttons are pressed or clicked
the way a person would. Both polarities throughout: every "this moves" has a
"this does not" beside it.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * window.showToast is wrapped to RECORD its message while still calling
    through (the same wrap test_explorerpro_menu.py uses);
  * one server launch answers "the Recycle Bin can take it" while a flag file
    exists (test_explorerpro_menu.py's launcher, reused), because this PC's
    bin is off for drive C: and the restorable wording can not be shown
    otherwise. With the flag absent the server answers from the machine;
  * tests 22-26 answer ONE item's delete / move request with a failure, or
    drop it as a lost connection would (the
    server cannot be made to fail on cue); every other request reaches the
    real server, and test 23 turns its other item's recycle into a real
    permanent delete, because this PC's bin is off;
  * test_keys_19 records navigator.clipboard.writeText instead of writing
    the PC's clipboard, and answers POST /api/files/reveal itself so no real
    Explorer window opens (the key press and the request are real).

Run: py -m pytest tests/test_explorerpro_keys.py -v
Evidence: set HR_EXPLORERPRO_EVIDENCE to a folder to keep the screenshots.
"""

import json
import os
import re
import shutil
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import lib_phone_shell_harness as harness  # noqa: E402
import test_explorerpro_menu as menu_t  # noqa: E402

EVIDENCE = os.environ.get("HR_EXPLORERPRO_EVIDENCE")
COMPONENTS = os.path.join(REPO, "js", "components")
NEW_MODULES = ["explorer-selection.js", "explorer-keys.js"]


# ============================================================ source checks

def _src(name):
    with open(os.path.join(COMPONENTS, name), encoding="utf-8") as handle:
        return handle.read()


@pytest.mark.parametrize("name", NEW_MODULES)
def test_each_new_module_is_imported_by_the_explorer(name):
    assert os.path.isfile(os.path.join(COMPONENTS, name)), name + " is missing"
    assert re.search(r"from '\./" + re.escape(name) + "'", _src("file-explorer.js")), \
        name + " is not imported by file-explorer.js (an orphan file)"


@pytest.mark.parametrize("name", NEW_MODULES)
def test_new_modules_build_no_markup_strings(name):
    assert "innerHTML" not in _src(name)


def test_the_explorer_stays_under_the_hard_size_ceiling():
    for name in ["file-explorer.js"] + NEW_MODULES:
        lines = _src(name).count("\n")
        assert lines < 1000, (name, lines)


# ================================================================== BROWSER

PROJECT_FILES = {
    "alpha.txt": "ALPHA\n",
    "beta.txt": "BETA\n",
    "gamma.txt": "GAMMA\n",
    "rabbit.txt": "RABBIT\n",
    "readme.md": "README\n",
    "robot.txt": "ROBOT\n",
    "src/app.py": "print('app')\n",
    "src/util.py": "print('util')\n",
    "docs/guide.md": "guide\n",
    # Part-way failures (tests 22-24). Inside docs, which the other tests
    # only ever see closed, so no row position elsewhere moves.
    "docs/fa.txt": "FA\n",
    "docs/fb.txt": "FB\n",
    "docs/ma.txt": "MA\n",
    "docs/mb.txt": "MB\n",
    "docs/ra.txt": "RA\n",
    "docs/rb.txt": "RB\n",
    "dest/existing.txt": "EXISTING\n",
    "dest/beta.txt": "ALREADY-THERE\n",
    "multi/one.txt": "ONE\n",
    "multi/two.txt": "TWO\n",
    "multi/three.txt": "THREE\n",
    "pair/p1.txt": "P1\n",
    "pair/p2.txt": "P2\n",
    "hold/h1.txt": "H1\n",
    "hold/h2.txt": "H2\n",
}


@pytest.fixture(scope="module")
def site():
    menu_t._playwright()
    project = harness.make_project()
    for rel, body in PROJECT_FILES.items():
        path = os.path.join(project, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
    flag = os.path.join(tempfile.mkdtemp(prefix="hr-explorerpro2-flag-"), "force-bin")
    previous = harness.point_workspace_at(project)
    srv = menu_t._Server(project, flag)
    try:
        srv.start()
        yield {"project": project, "srv": srv, "flag": flag}
    finally:
        srv.stop()
        harness.restore_workspace(previous)
        for rel in PROJECT_FILES:
            menu_t.purge_from_bin(os.path.join(project, *rel.split("/")))
        harness.cleanup_project(project)
        shutil.rmtree(os.path.dirname(flag), ignore_errors=True)


@pytest.fixture(scope="module")
def page(site):
    api = menu_t._playwright()
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # pragma: no cover
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800},
                                  permissions=["clipboard-read", "clipboard-write"])
        pg = ctx.new_page()
        errors, dialogs = [], []
        pg.on("pageerror", lambda exc: errors.append(str(exc)))

        def on_dialog(d):
            dialogs.append((d.type, d.message))
            d.dismiss()

        pg.on("dialog", on_dialog)
        pg.goto(site["srv"].url)
        pg.wait_for_selector('#file-tree [data-path="alpha.txt"]', timeout=90000)
        pg.wait_for_function("typeof window.insertDroppedItems === 'function'", timeout=30000)
        pg.evaluate(menu_t._TOASTS_JS)
        pg.errors, pg.dialogs = errors, dialogs
        yield pg
        browser.close()


def disk(site, rel):
    return os.path.join(site["project"], *rel.split("/"))


def read(site, rel):
    with open(disk(site, rel), encoding="utf-8") as handle:
        return handle.read()


def shot(pg, name):
    if EVIDENCE:
        os.makedirs(EVIDENCE, exist_ok=True)
        # A row's 180ms hover/choose fade must finish, or the picture shows a
        # half-drawn row (the first walk caught exactly that).
        # Only the tree's and the dialog's own fades count (the page may hold
        # a pulse that never ends).
        pg.wait_for_function("""() => document.getAnimations().filter(a => {
            const t = a.effect && a.effect.target;
            return t && t.closest && t.closest('#file-tree, #modal-root'); }).length === 0""", timeout=5000)
        pg.screenshot(path=os.path.join(EVIDENCE, name))


def row(pg, rel):
    return pg.locator('#file-tree [data-path="%s"]' % rel).first


def focused(pg):
    """The path of the row that holds the keyboard focus, or None."""
    return pg.evaluate("""() => {
        const a = document.activeElement;
        const r = a && a.closest ? a.closest('#file-tree [data-path]') : null;
        return r ? r.dataset.path : null; }""")


def selected(pg):
    """What the tree says is selected (aria-selected), in screen order."""
    return pg.evaluate("""() => Array.from(document.querySelectorAll('#file-tree [data-path]'))
        .filter(r => r.getAttribute('aria-selected') === 'true').map(r => r.dataset.path)""")


def drawn(pg):
    """What the tree DRAWS as selected; must always match selected()."""
    return pg.evaluate("""() => Array.from(document.querySelectorAll('#file-tree .is-selected'))
        .map(r => r.dataset.path)""")


def wait_focus(pg, rel):
    try:
        pg.wait_for_function(
            """r => { const a = document.activeElement;
                     const el = a && a.closest ? a.closest('#file-tree [data-path]') : null;
                     return el && el.dataset.path === r; }""", arg=rel, timeout=10000)
    except Exception:
        where = pg.evaluate("""() => { const a = document.activeElement;
            return a ? a.tagName + '#' + a.id + '.' + a.className + ' ' + (a.getAttribute('data-path') || '') : null; }""")
        raise AssertionError("focus should be on %r; it is on %s" % (rel, where))


def wait_selected(pg, rels):
    pg.wait_for_function(
        """want => JSON.stringify(Array.from(document.querySelectorAll('#file-tree [data-path]'))
            .filter(r => r.getAttribute('aria-selected') === 'true').map(r => r.dataset.path))
            === JSON.stringify(want)""", arg=rels, timeout=10000)


def click(pg, rel, *mods):
    row(pg, rel).click(modifiers=list(mods))


def collapse_everything(pg):
    # A person collapses each open folder by clicking it; do the same.
    while True:
        open_rows = pg.locator('#file-tree [data-kind=folder][data-expanded="true"]')
        if open_rows.count() == 0:
            break
        open_rows.last.click()


def open_file(pg):
    return pg.get_attribute("#active-tab-name", "data-full-path")


def modal(pg):
    return pg.locator(".modal[role=dialog]")


def active_testid(pg):
    return pg.evaluate("document.activeElement && document.activeElement.getAttribute('data-testid')")


def toasts(pg):
    return pg.evaluate("window.__toasts.map(t => t.msg)")


def wait_toast(pg, needle, start):
    pg.wait_for_function(
        "([n, s]) => window.__toasts.slice(s).some(t => t.msg.indexOf(n) !== -1)",
        arg=[needle, start], timeout=15000)


# Folders first, then files, by name -- including the harness's own two files.
ROOT_ORDER = ["dest", "docs", "hold", "multi", "pair", "src",
              "alpha.txt", "beta.txt", harness.BIG_FILE, "gamma.txt", harness.FIXTURE_FILE,
              "rabbit.txt", "readme.md", "robot.txt"]


# ------------------------------------------------------------ accessibility

def test_keys_01_the_tree_is_a_tree_with_one_tab_stop(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    wait_focus(page, "alpha.txt")
    info = page.evaluate("""() => {
        const t = document.getElementById('file-tree');
        const rows = Array.from(t.querySelectorAll('[data-path]'));
        return {
            role: t.getAttribute('role'),
            multi: t.getAttribute('aria-multiselectable'),
            treeTab: t.getAttribute('tabindex'),
            roles: Array.from(new Set(rows.map(r => r.getAttribute('role')))),
            tabStops: rows.filter(r => r.getAttribute('tabindex') === '0').map(r => r.dataset.path),
            folder: ['aria-expanded', 'aria-level', 'aria-selected'].map(
                a => t.querySelector('[data-path="src"]').getAttribute(a)),
            nested: t.querySelector('[data-path="src/app.py"]').getAttribute('aria-level'),
            fileExpanded: t.querySelector('[data-path="alpha.txt"]').hasAttribute('aria-expanded'),
        }; }""")
    assert info["role"] == "tree", info
    assert info["multi"] == "true", info
    assert info["roles"] == ["treeitem"], info
    # ONE roving tab stop, and it is the row with the focus; the tree box itself
    # is not a second stop.
    assert info["tabStops"] == ["alpha.txt"], info
    assert info["treeTab"] != "0", info
    assert info["folder"] == ["false", "1", "false"], info
    assert info["nested"] == "2", info
    assert info["fileExpanded"] is False, info
    # Tab leaves the tree in one press (the rows are not a string of stops) ...
    page.keyboard.press("Tab")
    assert focused(page) is None
    # ... and Tab from the control just before the tree (the header's Refresh
    # button, clicked for real: the tree is drawn again) comes back to the
    # same row.
    page.locator('button[aria-label="Refresh file tree"]').click()
    page.keyboard.press("Tab")
    wait_focus(page, "alpha.txt")


def test_keys_02_expanding_says_so_to_a_screen_reader(page):
    collapse_everything(page)
    click(page, "src")
    page.wait_for_function(
        "() => document.querySelector('#file-tree [data-path=\"src\"]').getAttribute('aria-expanded') === 'true'")
    click(page, "src")
    page.wait_for_function(
        "() => document.querySelector('#file-tree [data-path=\"src\"]').getAttribute('aria-expanded') === 'false'")


# ------------------------------------------------------------ mouse selection

def test_keys_03_click_selects_one_ctrl_click_toggles(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    wait_selected(page, ["alpha.txt"])
    page.wait_for_selector('#active-tab-name[data-full-path="alpha.txt"]', state="attached", timeout=15000)
    click(page, "gamma.txt", "Control")
    wait_selected(page, ["alpha.txt", "gamma.txt"])
    assert focused(page) == "gamma.txt"
    # Ctrl-click chooses; it does not open.
    assert open_file(page) == "alpha.txt"
    click(page, "rabbit.txt", "Control")
    wait_selected(page, ["alpha.txt", "gamma.txt", "rabbit.txt"])
    assert drawn(page) == selected(page)
    shot(page, "k03-ctrl-click-three.png")
    click(page, "alpha.txt", "Control")
    wait_selected(page, ["gamma.txt", "rabbit.txt"])
    # A plain click goes back to one.
    click(page, "beta.txt")
    wait_selected(page, ["beta.txt"])
    assert drawn(page) == ["beta.txt"]


def test_keys_04_shift_click_selects_the_range_on_screen(page):
    collapse_everything(page)
    click(page, "src")          # open src; its two files are now on screen
    click(page, "src/util.py")
    click(page, "beta.txt", "Shift")
    wait_selected(page, ["src/util.py", "alpha.txt", "beta.txt"])
    shot(page, "k04-shift-click-range.png")
    # Backwards, over a CLOSED folder: its hidden file is not taken.
    click(page, "alpha.txt")
    click(page, "docs", "Shift")
    wait_selected(page, ["docs", "hold", "multi", "pair", "src", "src/app.py", "src/util.py", "alpha.txt"])
    assert "docs/guide.md" not in selected(page)
    # Shift-click on a folder chose it; it did not open it.
    assert row(page, "docs").get_attribute("aria-expanded") == "false"


# ------------------------------------------------------------ keys

def test_keys_05_arrows_home_end_move_the_focus(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    page.keyboard.press("ArrowDown")
    wait_focus(page, "beta.txt")
    wait_selected(page, ["beta.txt"])
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    wait_focus(page, "src")
    wait_selected(page, ["src"])
    page.keyboard.press("Home")
    wait_focus(page, "dest")
    page.keyboard.press("ArrowUp")          # already at the top: stays
    wait_focus(page, "dest")
    page.keyboard.press("End")
    wait_focus(page, "robot.txt")
    page.keyboard.press("ArrowDown")        # already at the bottom: stays
    wait_focus(page, "robot.txt")
    # Shift+arrow grows the selection.
    page.keyboard.press("Shift+ArrowUp")
    page.keyboard.press("Shift+ArrowUp")
    wait_selected(page, ["rabbit.txt", "readme.md", "robot.txt"])
    shot(page, "k05-shift-arrows.png")


def test_keys_06_right_opens_and_steps_in_left_closes_and_steps_out(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    page.keyboard.press("Home")
    for _ in range(ROOT_ORDER.index("src")):
        page.keyboard.press("ArrowDown")
    wait_focus(page, "src")
    page.keyboard.press("ArrowRight")       # closed folder: opens
    page.wait_for_function(
        "() => document.querySelector('#file-tree [data-path=\"src\"]').getAttribute('aria-expanded') === 'true'")
    assert focused(page) == "src"
    page.keyboard.press("ArrowRight")       # open folder: steps in
    wait_focus(page, "src/app.py")
    page.keyboard.press("ArrowRight")       # a file: nothing
    wait_focus(page, "src/app.py")
    page.keyboard.press("ArrowDown")
    wait_focus(page, "src/util.py")
    page.keyboard.press("ArrowLeft")        # a file: steps to its folder
    wait_focus(page, "src")
    assert row(page, "src").get_attribute("aria-expanded") == "true"
    page.keyboard.press("ArrowLeft")        # open folder: closes
    page.wait_for_function(
        "() => document.querySelector('#file-tree [data-path=\"src\"]').getAttribute('aria-expanded') === 'false'")
    assert focused(page) == "src"
    page.keyboard.press("ArrowDown")        # the closed folder's files are skipped
    wait_focus(page, "alpha.txt")


def test_keys_07_enter_opens_the_focused_file(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    for _ in range(ROOT_ORDER.index("gamma.txt") - ROOT_ORDER.index("alpha.txt")):
        page.keyboard.press("ArrowDown")
    wait_focus(page, "gamma.txt")
    assert open_file(page) != "gamma.txt"
    page.keyboard.press("Enter")
    page.wait_for_selector('#active-tab-name[data-full-path="gamma.txt"]', state="attached", timeout=15000)
    # Enter from the tree opened the file; the focus stays in the tree.
    wait_focus(page, "gamma.txt")


def test_keys_08_type_to_find_jumps_to_a_name(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    page.keyboard.press("r")
    wait_focus(page, "rabbit.txt")
    page.keyboard.press("r")                # the same letter again: the next one
    wait_focus(page, "readme.md")
    page.keyboard.press("r")
    wait_focus(page, "robot.txt")
    page.keyboard.press("r")                # and round to the first again
    wait_focus(page, "rabbit.txt")
    click(page, "alpha.txt")                # a click starts a fresh search
    page.keyboard.type("ro")
    wait_focus(page, "robot.txt")
    wait_selected(page, ["robot.txt"])
    click(page, "alpha.txt")
    page.keyboard.press("q")                # nothing starts with q: stays
    wait_focus(page, "alpha.txt")
    shot(page, "k08-type-to-find.png")


def test_keys_09_typing_in_the_chat_box_never_moves_the_tree(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    box = page.locator("#prompt-input")
    box.click()
    page.keyboard.type("rr")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Control+a")
    assert selected(page) == ["alpha.txt"]
    for _ in range(3):
        page.keyboard.press("Backspace")


def test_keys_10_ctrl_a_selects_everything_on_screen(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    page.keyboard.press("Control+a")
    wait_selected(page, ROOT_ORDER)
    assert drawn(page) == ROOT_ORDER
    shot(page, "k10-ctrl-a.png")
    page.keyboard.press("Escape")           # Escape goes back to the one in focus
    wait_selected(page, ["alpha.txt"])


def test_keys_11_keys_inside_a_rename_box_edit_the_name(page, site):
    collapse_everything(page)
    click(page, "gamma.txt")
    page.keyboard.press("F2")
    box = page.locator("#file-tree input.exp-inline-input")
    box.wait_for()
    page.keyboard.press("Control+a")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Home")
    assert selected(page) == ["gamma.txt"]
    assert box.evaluate("b => [b.selectionStart, b.selectionEnd]") == [0, 0]
    page.keyboard.press("Escape")
    box.wait_for(state="detached")
    wait_focus(page, "gamma.txt")
    assert read(site, "gamma.txt") == "GAMMA\n"


# ------------------------------------------------------------ actions on a selection

def test_keys_12_copy_and_paste_a_selection(page, site):
    collapse_everything(page)
    click(page, "alpha.txt")
    click(page, "gamma.txt", "Control")
    page.keyboard.press("Control+c")
    click(page, "dest")
    page.keyboard.press("Control+v")
    row(page, "dest/alpha.txt").wait_for(state="attached")
    row(page, "dest/gamma.txt").wait_for(state="attached")
    assert read(site, "dest/alpha.txt") == "ALPHA\n"
    assert read(site, "dest/gamma.txt") == "GAMMA\n"
    assert read(site, "alpha.txt") == "ALPHA\n"
    assert read(site, "gamma.txt") == "GAMMA\n"
    # What was pasted is what is selected now.
    wait_selected(page, ["dest/alpha.txt", "dest/gamma.txt"])
    shot(page, "k12-copy-paste-two.png")


def test_keys_13_cut_and_paste_a_selection_never_overwrites(page, site):
    collapse_everything(page)
    click(page, "beta.txt")
    click(page, "rabbit.txt", "Control")
    page.keyboard.press("Control+x")
    assert "is-cut" in row(page, "beta.txt").get_attribute("class")
    assert "is-cut" in row(page, "rabbit.txt").get_attribute("class")
    click(page, "dest")
    start = len(toasts(page))
    page.keyboard.press("Control+v")
    row(page, "dest/rabbit.txt").wait_for(state="attached")
    wait_toast(page, "already exists", start)
    # rabbit moved; beta clashed with dest/beta.txt and stayed where it was.
    assert read(site, "dest/rabbit.txt") == "RABBIT\n"
    assert not os.path.exists(disk(site, "rabbit.txt"))
    assert read(site, "beta.txt") == "BETA\n"
    assert read(site, "dest/beta.txt") == "ALREADY-THERE\n"
    # ONE message says both outcomes: toasts share one corner, so a second
    # toast would cover the first and the clash would go unread.
    said = toasts(page)[start:]
    assert len(said) == 1, said
    assert "rabbit.txt" in said[0] and "beta.txt" in said[0], said
    # The item that could not move is still cut, ready to paste elsewhere.
    assert "is-cut" in row(page, "beta.txt").get_attribute("class")
    shot(page, "k13-cut-paste-one-clash.png")


def test_keys_14_add_to_chat_adds_every_selected_file(page):
    collapse_everything(page)
    click(page, "alpha.txt")
    click(page, "gamma.txt", "Control")
    row(page, "gamma.txt").click(button="right")
    page.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")
    # Right-click inside the selection keeps it.
    assert selected(page) == ["alpha.txt", "gamma.txt"]
    page.get_by_role("menuitem", name="Add to Chat", exact=True).click()
    page.wait_for_selector('#prompt-input [data-file="alpha.txt"]', timeout=10000)
    page.wait_for_selector('#prompt-input [data-file="gamma.txt"]', timeout=10000)
    # Right-click OUTSIDE the selection starts a new one.
    row(page, "robot.txt").click(button="right")
    page.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")
    assert selected(page) == ["robot.txt"]
    page.keyboard.press("Escape")
    page.wait_for_selector("#context-menu", state="hidden")


def test_keys_15_deleting_a_selection_names_the_count_and_enter_cancels(page, site):
    """This PC's bin is off, so this is the permanent question: Enter must not delete."""
    collapse_everything(page)
    click(page, "multi")
    click(page, "multi/one.txt")
    click(page, "multi/two.txt", "Control")
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    text = modal(page).inner_text()
    assert "2 files" in text, text
    assert "one.txt" in text and "two.txt" in text, text
    assert "cannot be undone" in text, text
    assert active_testid(page) == "explorer-delete-cancel"
    shot(page, "k15a-delete-two-cancel-has-focus.png")
    page.keyboard.press("Enter")            # Enter presses Cancel
    modal(page).wait_for(state="detached")
    assert read(site, "multi/one.txt") == "ONE\n"
    assert read(site, "multi/two.txt") == "TWO\n"
    wait_selected(page, ["multi/one.txt", "multi/two.txt"])
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    start = len(toasts(page))
    page.get_by_role("button", name="Delete Permanently", exact=True).click()
    row(page, "multi/one.txt").wait_for(state="detached")
    row(page, "multi/two.txt").wait_for(state="detached")
    wait_toast(page, "2 items", start)
    # The explorer says the delete ONCE. one.txt is open in the editor (the
    # plain click opened it), and the editor's own 2 s disk check may add its
    # "deleted on disk" warning in this window or after it -- that one is the
    # editor's (editor-pane.js), not the delete's, so it is not counted.
    said = [t for t in toasts(page)[start:] if "deleted on disk" not in t]
    assert len(said) == 1, toasts(page)[start:]
    assert not os.path.exists(disk(site, "multi/one.txt"))
    assert not os.path.exists(disk(site, "multi/two.txt"))
    assert read(site, "multi/three.txt") == "THREE\n"
    shot(page, "k15b-two-deleted-third-kept.png")


def test_keys_16_a_permanent_question_opens_on_cancel_and_esc_cancels(page, site):
    collapse_everything(page)
    click(page, "readme.md")
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    assert active_testid(page) == "explorer-delete-cancel"
    page.keyboard.press("Enter")
    modal(page).wait_for(state="detached")
    assert read(site, "readme.md") == "README\n"
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    page.keyboard.press("Escape")
    modal(page).wait_for(state="detached")
    assert read(site, "readme.md") == "README\n"
    # The Delete key on THIS PC asks the permanent question too (bin off).
    if not menu_t.this_pc_can_recycle(disk(site, "readme.md")):
        page.keyboard.press("Delete")
        modal(page).wait_for()
        assert active_testid(page) == "explorer-delete-cancel"
        page.keyboard.press("Enter")
        modal(page).wait_for(state="detached")
        assert read(site, "readme.md") == "README\n"
    wait_focus(page, "readme.md")


def test_keys_17_a_restorable_delete_opens_on_its_own_button(page, site):
    """The other polarity: moving to the Recycle Bin can be undone, so the
    dialog opens on its Move to Recycle Bin button, as VS Code's does."""
    open(site["flag"], "w").close()
    try:
        collapse_everything(page)
        click(page, "pair")
        click(page, "pair/p1.txt")
        click(page, "pair/p2.txt", "Shift")
        page.keyboard.press("Delete")
        modal(page).wait_for()
        text = modal(page).inner_text()
        assert "2 files" in text, text
        assert "Recycle Bin" in text and "cannot be undone" not in text, text
        assert active_testid(page) == "explorer-delete-confirm"
        shot(page, "k17-delete-two-to-recycle-bin.png")
        page.get_by_role("button", name="Cancel", exact=True).click()
        modal(page).wait_for(state="detached")
        assert read(site, "pair/p1.txt") == "P1\n"
        assert read(site, "pair/p2.txt") == "P2\n"
    finally:
        os.remove(site["flag"])


def test_keys_18_closing_a_folder_drops_its_hidden_files_from_the_selection(page, site):
    collapse_everything(page)
    click(page, "hold")
    click(page, "hold/h1.txt")
    click(page, "alpha.txt", "Control")
    click(page, "hold", "Control")          # focus onto the folder (chosen) ...
    click(page, "hold", "Control")          # ... and un-chosen again: focus stays there
    wait_focus(page, "hold")
    wait_selected(page, ["hold/h1.txt", "alpha.txt"])
    page.keyboard.press("ArrowLeft")        # close the folder the focus is on
    page.wait_for_function(
        "() => document.querySelector('#file-tree [data-path=\"hold\"]').getAttribute('aria-expanded') === 'false'")
    # The file that went out of sight is no longer chosen, so nothing done to
    # "the selection" can reach a file the person cannot see.
    wait_selected(page, ["alpha.txt"])
    assert drawn(page) == ["alpha.txt"]
    wait_focus(page, "hold")
    assert read(site, "hold/h1.txt") == "H1\n"


def test_keys_19_every_shortcut_the_menu_shows_is_wired(page):
    """D0 row 18: each label drawn beside a menu item names a chord the key
    handler answers -- read from the one table both use."""
    chords = page.evaluate("""async () => {
        const m = await import('/js/components/explorer-actions.js');
        return m.EXPLORER_ACTIONS.filter(a => a.keys).map(a => [a.id, m.keyLabel(a.keys)]); }""")
    ids = sorted(c[0] for c in chords)
    # Every chord in the table is PRESSED by a test. A chord added to the
    # table without a test that presses it turns this red.
    pressed_elsewhere = {
        "open": "test_keys_07", "rename": "test_keys_11", "delete": "test_keys_15",
        "delete_permanent": "test_keys_16", "cut": "test_keys_13", "copy": "test_keys_12",
        "paste": "test_keys_12", "select_all": "test_keys_10",
    }
    pressed_here = {"copy_path": "Shift+Alt+KeyC", "copy_rel_path": "Control+Shift+Alt+KeyC",
                    "reveal": "Shift+Alt+KeyR"}
    assert ids == sorted(set(pressed_elsewhere) | set(pressed_here)), chords

    # Record the clipboard instead of writing the real one, and answer the
    # reveal request here so no real Explorer window opens on the PC.
    page.evaluate("""() => { window.__clip = [];
        Object.defineProperty(navigator.clipboard, 'writeText', { configurable: true,
            value: (t) => { window.__clip.push(t); return Promise.resolve(); } }); }""")
    revealed = []

    def _answer(route):
        revealed.append(json.loads(route.request.post_data or "{}").get("path"))
        route.fulfill(status=200, content_type="application/json", body='{"success": true}')

    page.route("**/api/files/reveal", _answer)
    try:
        collapse_everything(page)
        click(page, "alpha.txt")
        wait_focus(page, "alpha.txt")
        page.keyboard.press(pressed_here["copy_path"])
        page.wait_for_function("() => window.__clip.length === 1", timeout=10000)
        page.keyboard.press(pressed_here["copy_rel_path"])
        page.wait_for_function("() => window.__clip.length === 2", timeout=10000)
        full, rel = page.evaluate("window.__clip")
        assert rel == "alpha.txt", rel
        assert full.endswith(os.sep + "alpha.txt") and os.path.isabs(full), full
        page.keyboard.press(pressed_here["reveal"])
        for _ in range(50):
            if revealed:
                break
            page.wait_for_timeout(100)
        assert revealed == ["alpha.txt"], revealed
    finally:
        page.unroute("**/api/files/reveal")


def test_keys_21_after_the_menu_and_a_redraw_the_keys_carry_on(page, site):
    """The menu gives the focus back to the ROW, and drawing the tree again
    (Refresh) keeps it there, so the next arrow key works from where it was."""
    collapse_everything(page)
    click(page, "alpha.txt")
    row(page, "alpha.txt").click(button="right")
    page.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")
    page.keyboard.press("Escape")
    page.wait_for_selector("#context-menu", state="hidden")
    wait_focus(page, "alpha.txt")
    box = page.locator("#file-tree").bounding_box()
    page.mouse.click(box["x"] + 100, box["y"] + box["height"] - 12, button="right")
    page.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")
    page.get_by_role("menuitem", name="Refresh", exact=True).click()
    page.wait_for_selector("#context-menu", state="hidden")
    wait_focus(page, "alpha.txt")
    page.keyboard.press("ArrowDown")
    wait_focus(page, "beta.txt")
    wait_selected(page, ["beta.txt"])


# ------------------------------------------------------------ part-way failures

def _json_body(route):
    return json.loads(route.request.post_data or "{}")


def _open_docs(page):
    collapse_everything(page)
    click(page, "docs")
    row(page, "docs/guide.md").wait_for()


def test_keys_22_a_delete_that_fails_part_way_says_so_once_and_keeps_the_rest(page, site):
    """One of two files cannot be deleted (in use). The other goes; the one
    that failed stays on disk and in the tree; ONE message says both."""
    def _answer(route):
        if _json_body(route).get("path") == "docs/fb.txt":
            route.fulfill(status=500, content_type="application/json",
                          body='{"error": "it is in use by another program"}')
        else:
            route.continue_()

    page.route("**/api/files/delete", _answer)
    try:
        _open_docs(page)
        click(page, "docs/fb.txt")
        click(page, "docs/fa.txt", "Control")
        page.keyboard.press("Shift+Delete")
        modal(page).wait_for()
        start = len(toasts(page))
        page.get_by_role("button", name="Delete Permanently", exact=True).click()
        row(page, "docs/fa.txt").wait_for(state="detached")
        wait_toast(page, "Could not delete 1 of 2", start)
        said = toasts(page)[start:]
        assert len(said) == 1, said
        assert "Deleted 1 item permanently" in said[0], said
        assert "fb.txt" in said[0] and "in use by another program" in said[0], said
        assert not os.path.exists(disk(site, "docs/fa.txt"))
        assert read(site, "docs/fb.txt") == "FB\n"
        row(page, "docs/fb.txt").wait_for()
    finally:
        page.unroute("**/api/files/delete")


def test_keys_23_a_bin_that_refuses_part_way_asks_again_opening_on_cancel(page, site):
    """The bin could take both a moment ago; now it refuses one. The second
    question cannot be undone, so it opens on Cancel and Enter keeps the file."""
    def _answer(route):
        body = _json_body(route)
        if body.get("path") == "docs/rb.txt" and not body.get("permanent"):
            route.fulfill(status=409, content_type="application/json",
                          body='{"code": "not_recycled", "error": "the Recycle Bin is full"}')
        elif body.get("path") == "docs/ra.txt":
            body["permanent"] = True
            route.continue_(post_data=json.dumps(body))
        else:
            route.continue_()

    open(site["flag"], "w").close()
    page.route("**/api/files/delete", _answer)
    try:
        _open_docs(page)
        click(page, "docs/rb.txt")
        click(page, "docs/ra.txt", "Control")
        page.keyboard.press("Delete")
        modal(page).wait_for()
        assert "Recycle Bin" in modal(page).inner_text()
        assert active_testid(page) == "explorer-delete-confirm"
        start = len(toasts(page))
        page.keyboard.press("Enter")                 # Move to Recycle Bin
        page.wait_for_function("""() => { const m = document.querySelector('.modal[role=dialog]');
            return m && m.innerText.indexOf("can't go to the Recycle Bin") !== -1; }""", timeout=15000)
        text = modal(page).inner_text()
        assert "rb.txt" in text and "cannot be undone" in text, text
        assert "ra.txt" not in text, text
        assert active_testid(page) == "explorer-delete-cancel"
        page.keyboard.press("Enter")                 # presses Cancel
        modal(page).wait_for(state="detached")
        wait_toast(page, "Deleted 1 item permanently", start)
        assert len(toasts(page)[start:]) == 1, toasts(page)[start:]
        assert not os.path.exists(disk(site, "docs/ra.txt"))
        assert read(site, "docs/rb.txt") == "RB\n"
    finally:
        page.unroute("**/api/files/delete")
        os.remove(site["flag"])


def test_keys_24_a_move_that_fails_part_way_keeps_the_failed_item_cut(page, site):
    """Cut two, paste; one move fails. The other lands; the failed one stays
    where it was, still cut, so the person can paste it again; ONE message."""
    def _answer(route):
        if _json_body(route).get("old_path") == "docs/mb.txt":
            route.fulfill(status=500, content_type="application/json",
                          body='{"error": "access is denied"}')
        else:
            route.continue_()

    page.route("**/api/files/rename", _answer)
    try:
        _open_docs(page)
        click(page, "docs/mb.txt")
        click(page, "docs/ma.txt", "Control")
        page.keyboard.press("Control+x")
        click(page, "pair")
        start = len(toasts(page))
        page.keyboard.press("Control+v")
        wait_toast(page, "Could not move", start)
        said = toasts(page)[start:]
        assert len(said) == 1, said
        assert "Moved 'ma.txt'" in said[0] and "'mb.txt': access is denied" in said[0], said
        assert read(site, "pair/ma.txt") == "MA\n"
        assert not os.path.exists(disk(site, "docs/ma.txt"))
        assert read(site, "docs/mb.txt") == "MB\n"
        assert "is-cut" in row(page, "docs/mb.txt").get_attribute("class")
        page.keyboard.press("Escape")                # cancel the cut
        page.wait_for_function("""() => !document.querySelector('#file-tree [data-path="docs/mb.txt"]')
            .classList.contains('is-cut')""", timeout=10000)
    finally:
        page.unroute("**/api/files/rename")


def test_keys_25_a_lost_connection_mid_delete_is_said_not_swallowed(page, site):
    """The connection drops for one of two deletes. The other still goes;
    ONE message names the one that could not be reached; nothing is thrown."""
    def _answer(route):
        if _json_body(route).get("path") == "docs/rb.txt":
            route.abort("connectionreset")
        else:
            route.continue_()

    errors_before = len(page.errors)
    page.route("**/api/files/delete", _answer)
    try:
        _open_docs(page)
        click(page, "docs/rb.txt")
        click(page, "docs/fb.txt", "Control")
        page.keyboard.press("Shift+Delete")
        modal(page).wait_for()
        start = len(toasts(page))
        page.get_by_role("button", name="Delete Permanently", exact=True).click()
        wait_toast(page, "Could not delete 1 of 2", start)
        said = toasts(page)[start:]
        assert len(said) == 1, said
        assert "rb.txt" in said[0] and "could not reach the server" in said[0], said
        assert "Deleted 1 item permanently" in said[0], said
        row(page, "docs/fb.txt").wait_for(state="detached")
        assert not os.path.exists(disk(site, "docs/fb.txt"))
        assert read(site, "docs/rb.txt") == "RB\n"
        assert page.errors[errors_before:] == [], page.errors[errors_before:]
    finally:
        page.unroute("**/api/files/delete")


def test_keys_26_a_lost_connection_on_a_move_or_a_single_delete_is_said(page, site):
    """A move whose request never arrives stays cut and is named; a single
    delete whose check never arrives asks nothing and deletes nothing."""
    page.route("**/api/files/rename", lambda route: route.abort("connectionreset"))
    page.route("**/api/files/delete-info*", lambda route: route.abort("connectionreset"))
    errors_before = len(page.errors)
    try:
        _open_docs(page)
        click(page, "docs/mb.txt")
        page.keyboard.press("Control+x")
        click(page, "pair")
        start = len(toasts(page))
        page.keyboard.press("Control+v")
        wait_toast(page, "Could not move", start)
        said = toasts(page)[start:]
        assert len(said) == 1 and "'mb.txt': could not reach the server" in said[0], said
        assert read(site, "docs/mb.txt") == "MB\n"
        assert "is-cut" in row(page, "docs/mb.txt").get_attribute("class")
        page.keyboard.press("Escape")                # cancel the cut

        click(page, "docs/guide.md")
        start = len(toasts(page))
        page.keyboard.press("Delete")
        wait_toast(page, "could not reach the server", start)
        assert modal(page).count() == 0
        assert read(site, "docs/guide.md") == "guide\n"
        assert page.errors[errors_before:] == [], page.errors[errors_before:]
    finally:
        page.unroute("**/api/files/rename")
        page.unroute("**/api/files/delete-info*")


def test_keys_27_a_chosen_file_deleted_elsewhere_leaves_the_selection(page, site):
    """Another program (or device) deletes a chosen, focused file. After the
    tree refreshes, it is no longer chosen, and the focus falls back to its
    folder -- so no key can act on a file that is gone."""
    _open_docs(page)
    click(page, "docs/mb.txt")
    click(page, "docs/rb.txt", "Control")
    wait_selected(page, ["docs/mb.txt", "docs/rb.txt"])
    os.remove(disk(site, "docs/rb.txt"))                 # deleted elsewhere
    page.get_by_role("button", name="Refresh file tree").click()
    row(page, "docs/rb.txt").wait_for(state="detached")
    wait_selected(page, ["docs/mb.txt"])
    assert drawn(page) == ["docs/mb.txt"]
    stops = page.evaluate("""() => Array.from(document.querySelectorAll('#file-tree [data-path]'))
        .filter(r => r.getAttribute('tabindex') === '0').map(r => r.dataset.path)""")
    assert stops == ["docs"], stops
    assert page.evaluate("document.querySelector('#file-tree .is-focused').dataset.path") == "docs"
    # A new file with the old name is a new file: it comes back NOT chosen,
    # so no key acts on something the person never picked.
    with open(disk(site, "docs/rb.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("NEW RB\n")
    page.get_by_role("button", name="Refresh file tree").click()
    row(page, "docs/rb.txt").wait_for()
    assert selected(page) == ["docs/mb.txt"], selected(page)


def test_keys_28_a_huge_selection_lists_ten_names_and_counts_the_rest(page, site):
    """Ctrl+A on the whole top level, then Delete: the question names ten and
    counts the rest, so it never grows past the screen. Esc deletes nothing."""
    collapse_everything(page)
    click(page, "alpha.txt")
    # Earlier tests moved files about; read the top level as it is now.
    shown = page.evaluate("""() => Array.from(document.querySelectorAll('#file-tree [data-path]'))
        .filter(r => r.offsetParent !== null).map(r => r.dataset.path)""")
    assert len(shown) > 10, shown
    page.keyboard.press("Control+a")
    wait_selected(page, shown)
    page.keyboard.press("Delete")
    modal(page).wait_for()
    items = modal(page).locator("ul.exp-delete-list li").all_inner_texts()
    assert len(items) == 11, items
    assert items[:10] == shown[:10], items
    assert items[10] == "and %d more" % (len(shown) - 10), items
    assert "%d items" % len(shown) in modal(page).inner_text()
    page.keyboard.press("Escape")
    modal(page).wait_for(state="detached")
    for rel in shown:
        assert os.path.exists(disk(site, rel)), rel


def test_keys_20_no_page_errors_and_no_browser_prompts(page):
    assert page.errors == [], page.errors
    assert page.dialogs == [], page.dialogs
