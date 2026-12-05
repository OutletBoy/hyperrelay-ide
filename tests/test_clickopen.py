"""clickopen (chattabs CT-1) -- a click on a file in the chat opens it the
way an IDE does.

Plan:     docs/PLANS/ide-multiwindow/2026-09-23-chattabs-the-ide-feels-like-an-ide.md
          (T6-T9, edge cases 1-4 and 10)
Dispatch: docs/superpowers/dispatch-queue/2026-09-26-clickopen-implement.md

  * a Read opens the file at the lines it read, highlights them, and the
    explorer reveals and selects the file;
  * an Edit or Write opens as a diff of that change ("Open file" shows the
    file itself);
  * a search hit (grep / glob) opens at its line;
  * a file name with a line in the AI's own text is a link.

A real Chromium against the real server (ephemeral port, never 8080, no
browser window opened) on a throwaway project in the temp dir, at desktop
AND phone width. The chat is a real saved conversation the IDE's own history
loader draws; the tool results in it were produced by the real tools
(file_edit's diff envelope, grep, glob) run against the same project.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * GET /api/config is answered with the real server's reply plus
    feature_flags.engine_mode = "rebuild", so the page draws the Rebuild
    engine's tool cards without writing the setting to disk;
  * window.showToast is wrapped to RECORD its message while still calling
    through (the wrap test_explorerpro_menu.py uses).

Run: py -m pytest tests/test_clickopen.py -v
Evidence: set HR_CLICKOPEN_EVIDENCE to a folder to keep screenshots.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import lib_phone_shell_harness as harness  # noqa: E402

EVIDENCE = os.environ.get("HR_CLICKOPEN_EVIDENCE")
COMPONENTS = os.path.join(REPO, "js", "components")
NEW_MODULES = ["open-file-at.js", "search-hits-card.js"]
PROJECT_ID = "clickopen-test"


# ============================================================ source checks

def _src(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as handle:
        return handle.read()


@pytest.mark.parametrize("name", NEW_MODULES)
def test_each_new_module_is_imported_by_the_app(name):
    assert os.path.isfile(os.path.join(COMPONENTS, name)), name + " is missing"
    assert "import './components/" + name + "'" in _src("js", "app.js"), \
        name + " is not imported by js/app.js (an orphan file)"


def test_the_stylesheet_is_linked():
    assert os.path.isfile(os.path.join(COMPONENTS, "open-file-at.css"))
    assert 'href="js/components/open-file-at.css"' in _src("index.html")


@pytest.mark.parametrize("name", NEW_MODULES)
def test_new_modules_stay_under_the_soft_size_line(name):
    lines = _src("js", "components", name).count("\n")
    assert lines < 700, (name, lines)


@pytest.mark.parametrize("rel", [
    ("js", "components", "editor-pane.js"),
    ("js", "components", "tool-result-card.js"),
    ("js", "components", "file-explorer.js"),
    ("js", "ui", "file-references.js"),
])
def test_touched_files_stay_under_the_hard_ceiling(rel):
    lines = _src(*rel).count("\n")
    assert lines < 1000, (rel, lines)


def _js_set(source, name):
    """The quoted names in `const NAME = new Set([...])`."""
    match = re.search(r"const " + name + r" = new Set\(\[(.*?)\]\)", source, re.S)
    assert match, name + " not found"
    return set(re.findall(r"'([a-z_]+)'", match.group(1)))


def test_every_tool_the_card_shows_a_path_for_is_classed_read_or_change():
    """The enforcer for the tool-name sets (ADR-072): a PATH tool the card
    knows and the opener does not would open at the top with no highlight
    and no diff -- silently the old behaviour."""
    trc = _src("js", "components", "tool-result-card.js")
    table = re.search(r"const KEY_PARAM_TABLE = \{(.*?)\n\};", trc, re.S).group(1)
    path_tools = set(re.findall(r"^\s*([a-z_]+): \{ label: 'PATH'", table, re.M))
    search_tools = set(re.findall(r"^\s*([a-z_]+): \{ label: '(?:PATTERN|GLOB)'", table, re.M))
    opener = _src("js", "components", "open-file-at.js")
    reads, changes = _js_set(opener, "READ_TOOLS"), _js_set(opener, "CHANGE_TOOLS")
    assert path_tools and path_tools <= (reads | changes), path_tools - (reads | changes)
    assert not (reads & changes)
    diff_names = set(re.findall(r"toolName === '([a-z_]+)'",
                                trc.split("const isFileEditOrWrite = (", 1)[1].split(");", 1)[0]))
    assert diff_names and diff_names <= changes, diff_names - changes
    hits = _js_set(_src("js", "components", "search-hits-card.js"), "SEARCH_TOOLS")
    assert search_tools and search_tools <= hits, search_tools - hits


# ================================================================== fixture

APP_LINES = ["# app line %d" % n for n in range(1, 31)]
APP_LINES[19] = "MARKER_LINE = 'clickopen-grep-target'"
APP = "\n".join(APP_LINES) + "\n"
UTIL = "".join("// util line %d\n" % n for n in range(1, 11))
SHORT = "one\ntwo\nthree\n"
BEFORE = "".join("line %d\n" % n for n in range(1, 21)).replace("line 8\n", "value = 1\n")
AFTER = BEFORE.replace("value = 1\n", "value = 2\n")
CHANGED_NOW = "something else entirely\n"
CREATED = "# new notes\n\nwritten by the AI\n"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")

PROJECT_FILES = {
    "src/app.py": APP,
    "src/deep/nested/util.js": UTIL,
    "notes/short.txt": SHORT,
    "edited.py": AFTER,
    "reverted.py": BEFORE,
    "changed.py": CHANGED_NOW,
    "written_new.md": CREATED,
    "zz/app.py": "# a second app.py, deeper in the tree\n",
}


def _envelope(old, new, path, operation):
    from server.engine_rebuild.tools.file_diff import compute_unified_diff
    from server.engine_rebuild.tools.file_edit import _wrap_envelope
    diff = compute_unified_diff(old=old, new=new, path=path, operation=operation)
    return _wrap_envelope("ok", diff, "")


def _run_tool(tool_cls, params, project):
    ctx = types.SimpleNamespace(working_dir=project)
    return tool_cls().execute(params, ctx).content


def _history(project, outside_file):
    from server.engine_rebuild.tools.glob_tool import GlobTool
    from server.engine_rebuild.tools.grep_tool import GrepTool
    abs_util = os.path.join(project, "src", "deep", "nested", "util.js")
    calls = [
        ("read_range", "file_read", {"path": "src/app.py", "offset": 10, "limit": 5}, APP),
        ("read_abs", "file_read", {"path": abs_util, "offset": 3, "limit": 2}, UTIL),
        ("read_whole", "file_read", {"path": "notes/short.txt"}, SHORT),
        ("read_past_end", "file_read", {"path": "notes/short.txt", "offset": 40, "limit": 10}, ""),
        ("read_gone", "file_read", {"path": "gone.py"}, "print('gone')\n"),
        ("read_outside", "file_read", {"path": outside_file}, "secret\n"),
        ("read_image", "file_read", {"path": "pics/logo.png"}, "(binary)"),
        ("edit_applied", "file_edit", {"path": "edited.py", "old_str": "value = 1", "new_str": "value = 2"},
         _envelope(BEFORE, AFTER, "edited.py", "edit")),
        ("edit_reverted", "file_edit", {"path": "reverted.py", "old_str": "value = 1", "new_str": "value = 2"},
         _envelope(BEFORE, AFTER, "reverted.py", "edit")),
        ("edit_changed", "file_edit", {"path": "changed.py", "old_str": "value = 1", "new_str": "value = 2"},
         _envelope(BEFORE, AFTER, "changed.py", "edit")),
        ("write_new", "file_write", {"path": "written_new.md", "content": CREATED},
         _envelope("", CREATED, "written_new.md", "write")),
        ("grep1", "grep", {"pattern": "MARKER_LINE", "output_mode": "content"},
         _run_tool(GrepTool, {"pattern": "MARKER_LINE", "output_mode": "content"}, project)),
        ("glob1", "glob", {"pattern": "src/*"}, _run_tool(GlobTool, {"pattern": "src/*"}, project)),
    ]
    parts = [{"type": "text", "text": (
        "I read `src/app.py:5` first, then src/deep/nested/util.js:3 in plain text. "
        "Version 1.2.3 and https://example.com/a.js:9 are not files.\n\n"
        "```\nsrc/app.py:7\n```\n")}]
    for tool_id, name, tool_input, result in calls:
        parts.append({"type": "tool_use", "id": tool_id, "name": name, "input": tool_input})
        parts.append({"type": "tool_result", "tool_use_id": tool_id, "content": result})
    return [
        {"id": "u1", "role": "user", "sender": "User", "message": "Show me around."},
        {"id": "a1", "role": "assistant", "sender": "Claude", "message": "", "content": parts},
    ]


@pytest.fixture(scope="module")
def site():
    pytest.importorskip("playwright.sync_api")
    relay_dir = os.path.join(REPO, "relay")
    had_relay = os.path.isdir(relay_dir)
    project = harness.make_project()
    # server/workspace.py get_project_id reads the key "id"; with any other
    # key the server mints a fresh UUID workspace and the chat below is lost.
    with open(os.path.join(project, ".hyperrelay"), "w", encoding="utf-8") as handle:
        json.dump({"id": PROJECT_ID}, handle)
    for rel, body in PROJECT_FILES.items():
        path = os.path.join(project, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
    os.makedirs(os.path.join(project, "pics"), exist_ok=True)
    with open(os.path.join(project, "pics", "logo.png"), "wb") as handle:
        handle.write(PNG)
    outside_dir = tempfile.mkdtemp(prefix="hr-clickopen-outside-")
    outside_file = os.path.join(outside_dir, "secret.py")
    with open(outside_file, "w", encoding="utf-8") as handle:
        handle.write("secret\n")
    workspace = os.path.join(REPO, "relay", "workspaces", PROJECT_ID)
    had_workspace = os.path.isdir(workspace)
    os.makedirs(os.path.join(workspace, "chats"), exist_ok=True)
    with open(os.path.join(workspace, "chats", "default.json"), "w", encoding="utf-8") as handle:
        json.dump(_history(project, outside_file), handle)
    previous = harness.point_workspace_at(project)
    srv = harness.Server(project)
    try:
        srv.start()
        yield {"project": project, "srv": srv, "outside": outside_file}
    finally:
        srv.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
        shutil.rmtree(outside_dir, ignore_errors=True)
        if not had_relay:
            # a worktree has no relay folder until a server run makes one
            shutil.rmtree(relay_dir, ignore_errors=True)
        elif not had_workspace:
            shutil.rmtree(workspace, ignore_errors=True)


_TOASTS_JS = """
(function () {
    window.__toasts = [];
    var real = window.showToast;
    window.showToast = function (msg, kind) {
        window.__toasts.push({msg: String(msg), kind: kind || ''});
        if (typeof real === 'function') return real.apply(this, arguments);
    };
})()
"""

SIZES = {"desktop": (1280, 800), "phone": (390, 844)}


@pytest.fixture(scope="module", params=["desktop", "phone"])
def pg(site, request):
    from playwright.sync_api import sync_playwright
    phone = request.param == "phone"
    width, height = SIZES[request.param]
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # pragma: no cover
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        ctx = browser.new_context(viewport={"width": width, "height": height},
                                  has_touch=phone, is_mobile=phone)

        def rebuild_config(route):
            if route.request.method != "GET":
                return route.continue_()
            response = route.fetch()
            data = response.json()
            data.setdefault("feature_flags", {})["engine_mode"] = "rebuild"
            return route.fulfill(response=response, json=data)

        ctx.route("**/api/config*", rebuild_config)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(site["srv"].url)
        page.wait_for_selector('#file-tree [data-path="src"]', state="attached", timeout=90000)
        page.wait_for_function("!!(window.editorInstance && window.monaco)", timeout=90000)
        page.wait_for_selector('[data-tool-use-id="glob1"]', state="attached", timeout=90000)
        page.evaluate(_TOASTS_JS)
        page.errors, page.phone, page.kind = errors, phone, request.param
        yield page
        ctx.close()
        browser.close()


# ================================================================== helpers

def to_chat(pg):
    if pg.phone:
        pg.evaluate("window.PhoneShell && window.PhoneShell.show('chat')")


def press(pg, selector):
    to_chat(pg)
    target = pg.locator(selector).first
    target.scroll_into_view_if_needed()
    if pg.phone:
        target.tap()
    else:
        target.click()


def chip(tool_id):
    return '[data-tool-use-id="%s"] [data-trc-path-chip]' % tool_id


def active(pg):
    return pg.evaluate("document.getElementById('active-tab-name').getAttribute('data-full-path') || ''")


def editor_state(pg):
    return pg.evaluate("""() => {
        const ed = window.editorInstance, model = ed.getModel(), sel = ed.getSelection();
        const marks = model.getAllDecorations().filter(d => d.options.className === 'hr-open-range');
        return {
            text: model.getValue(),
            selection: sel ? [sel.startLineNumber, sel.endLineNumber] : null,
            marks: marks.map(d => [d.range.startLineNumber, d.range.endLineNumber]),
            lines: model.getLineCount(),
        };
    }""")


def wait_open(pg, path, timeout=20000):
    pg.wait_for_function(
        "(p) => (document.getElementById('active-tab-name').getAttribute('data-full-path') || '') === p"
        " && window.OpenFileAt && !window.OpenFileAt.busy()", arg=path, timeout=timeout)


def row_state(pg, path):
    return pg.evaluate("""(p) => {
        const row = document.querySelector('#file-tree [data-path="' + CSS.escape(p) + '"]');
        if (!row) return null;
        const parents = [];
        const parts = p.split('/');
        for (let i = 1; i < parts.length; i++) {
            const f = document.querySelector('#file-tree [data-path="' + CSS.escape(parts.slice(0, i).join('/')) + '"]');
            parents.push(f ? f.getAttribute('aria-expanded') : 'missing');
        }
        return {selected: row.getAttribute('aria-selected'), parents: parents,
                shown: row.getClientRects().length > 0};
    }""", path)


def toasts(pg):
    return pg.evaluate("window.__toasts.map(t => t.msg)")


def notice(pg):
    return pg.evaluate("""() => {
        const n = document.getElementById('hr-open-notice');
        return (n && !n.hidden) ? n.textContent.replace(/\\s+/g, ' ').trim() : '';
    }""")


def disk(site, rel):
    with open(os.path.join(site["project"], *rel.split("/")), encoding="utf-8") as handle:
        return handle.read()


def shot(pg, name):
    if EVIDENCE:
        os.makedirs(EVIDENCE, exist_ok=True)
        pg.screenshot(path=os.path.join(EVIDENCE, "%s-%s.png" % (pg.kind, name)))


def after_open(pg):
    if pg.phone:
        assert pg.evaluate("window.PhoneShell.tab()") == "viewer"


def diff_state(pg):
    return pg.evaluate("""() => {
        const box = document.getElementById('monaco-diff-container');
        const d = monaco.editor.getDiffEditors().find(e => box.contains(e.getContainerDomNode()));
        const m = d && d.getModel();
        return {shown: !box.classList.contains('hidden') && !!window.isDiffViewActive,
                original: m ? m.original.getValue() : null,
                modified: m ? m.modified.getValue() : null};
    }""")


def open_plain(pg, site, rel):
    """A known starting point: the file opened the ordinary way."""
    pg.evaluate("(p) => window.openFileInEditor(p)", rel)
    pg.wait_for_function("(p) => document.getElementById('active-tab-name')"
                         ".getAttribute('data-full-path') === p", arg=rel)


# ==================================================================== T6

def test_a_read_opens_at_its_lines_highlights_them_and_selects_the_file(pg, site):
    # the negative first: before the click nothing is highlighted or chosen
    open_plain(pg, site, "notes/short.txt")
    assert editor_state(pg)["marks"] == []
    assert row_state(pg, "src/app.py")["selected"] == "false"

    press(pg, chip("read_range"))
    wait_open(pg, "src/app.py")
    state = editor_state(pg)
    assert state["text"] == disk(site, "src/app.py")
    assert state["selection"] == [10, 14]
    assert state["marks"] == [[10, 14]]
    row = row_state(pg, "src/app.py")
    assert row["selected"] == "true"
    assert row["parents"] == ["true"]
    if not pg.phone:
        assert row["shown"]
    assert "past the end" not in notice(pg)
    after_open(pg)
    shot(pg, "read-range")


def test_a_read_by_full_path_reveals_the_nested_file(pg, site):
    press(pg, chip("read_abs"))
    wait_open(pg, "src/deep/nested/util.js")
    state = editor_state(pg)
    assert state["text"] == disk(site, "src/deep/nested/util.js")
    assert state["marks"] == [[3, 4]]
    row = row_state(pg, "src/deep/nested/util.js")
    assert row["selected"] == "true"
    assert row["parents"] == ["true", "true", "true"]
    assert row_state(pg, "src/app.py")["selected"] == "false"


def test_a_whole_file_read_opens_at_the_top_with_no_highlight(pg, site):
    press(pg, chip("read_range"))
    wait_open(pg, "src/app.py")
    assert editor_state(pg)["marks"] == [[10, 14]]
    press(pg, chip("read_whole"))
    wait_open(pg, "notes/short.txt")
    state = editor_state(pg)
    assert state["text"] == SHORT
    assert state["marks"] == []
    assert row_state(pg, "notes/short.txt")["selected"] == "true"


# ==================================================================== T7

def test_an_edit_opens_as_a_diff_and_open_file_shows_the_file(pg, site):
    open_plain(pg, site, "notes/short.txt")
    assert not diff_state(pg)["shown"]
    press(pg, chip("edit_applied"))
    wait_open(pg, "edited.py")
    diff = diff_state(pg)
    assert diff["shown"]
    assert diff["original"] == BEFORE
    assert diff["modified"] == AFTER
    text = notice(pg)
    assert "change from this edit" in text and "reverted" not in text
    assert row_state(pg, "edited.py")["selected"] == "true"
    after_open(pg)
    shot(pg, "edit-diff")

    pg.locator('#hr-open-notice [data-open-notice-action="open-file"]').click()
    pg.wait_for_function("!window.isDiffViewActive")
    state = editor_state(pg)
    assert state["text"] == AFTER
    assert state["marks"] == [[8, 8]]


def test_the_diff_cards_own_path_opens_the_same_diff(pg, site):
    open_plain(pg, site, "notes/short.txt")
    press(pg, '[data-tool-use-id="edit_applied"] [data-fdc-path-chip]')
    wait_open(pg, "edited.py")
    diff = diff_state(pg)
    assert diff["shown"] and diff["original"] == BEFORE and diff["modified"] == AFTER


def test_a_write_that_made_a_file_opens_as_a_diff_from_empty(pg, site):
    press(pg, chip("write_new"))
    wait_open(pg, "written_new.md")
    diff = diff_state(pg)
    assert diff["shown"]
    assert diff["original"] == ""
    assert diff["modified"] == CREATED


# ==================================================================== T8

def test_a_search_hit_opens_at_its_line(pg, site):
    hit = '[data-tool-use-id="grep1"] .trc-hit[data-open-line="20"]'
    assert pg.locator(hit).count() == 1
    press(pg, hit)
    wait_open(pg, "src/app.py")
    state = editor_state(pg)
    assert state["marks"] == [[20, 20]]
    assert state["selection"] == [20, 20]
    assert row_state(pg, "src/app.py")["selected"] == "true"


def test_a_glob_hit_opens_the_file_and_a_folder_hit_shows_the_folder(pg, site):
    press(pg, '[data-tool-use-id="glob1"] .trc-hit[data-open-path="src/app.py"]')
    wait_open(pg, "src/app.py")
    assert editor_state(pg)["marks"] == []
    press(pg, '[data-tool-use-id="glob1"] .trc-hit[data-open-path="src/deep"]')
    pg.wait_for_function("document.querySelector('#file-tree [data-path=\"src/deep\"]')"
                         ".getAttribute('aria-selected') === 'true'")
    assert active(pg) == "src/app.py"          # a folder opens no tab
    if pg.phone:
        assert pg.evaluate("window.PhoneShell.sheet()") == "files"
        pg.evaluate("window.PhoneShell.closeSheet()")


def test_search_hits_show_their_text_as_text(pg, site):
    hit = pg.locator('[data-tool-use-id="grep1"] .trc-hit').first
    assert "MARKER_LINE" in hit.inner_text()
    assert pg.locator('[data-tool-use-id="grep1"] .trc-hit img').count() == 0


# ==================================================================== T9

def test_a_file_and_line_in_the_ai_text_is_a_link(pg, site):
    link = 'a.file-ref[data-filepath="src/app.py"][data-line="5"]'
    assert pg.locator(link).count() >= 1
    press(pg, link)
    wait_open(pg, "src/app.py")
    assert editor_state(pg)["marks"] == [[5, 5]]
    assert row_state(pg, "src/app.py")["selected"] == "true"

    plain = 'a.file-ref[data-filepath="src/deep/nested/util.js"][data-line="3"]'
    assert pg.locator(plain).count() == 1
    press(pg, plain)
    wait_open(pg, "src/deep/nested/util.js")
    assert editor_state(pg)["marks"] == [[3, 3]]


def test_what_is_not_a_file_is_not_a_link(pg, site):
    refs = pg.evaluate("Array.from(document.querySelectorAll('a.file-ref'))"
                       ".map(a => a.getAttribute('data-filepath'))")
    assert not any("example.com" in r or r == "1.2.3" for r in refs), refs
    assert pg.locator("pre a.file-ref").count() == 0


# ============================================================ edge cases

def test_edge1_a_file_that_is_gone_says_so_and_opens_nothing(pg, site):
    open_plain(pg, site, "src/app.py")
    before = len(toasts(pg))
    press(pg, chip("read_gone"))
    pg.wait_for_function("(n) => window.__toasts.length > n", arg=before)
    assert any("no longer at gone.py" in t for t in toasts(pg)[before:]), toasts(pg)
    pg.wait_for_function("!window.OpenFileAt.busy()")
    assert active(pg) == "src/app.py"
    assert editor_state(pg)["text"] == disk(site, "src/app.py")


def test_edge2_lines_past_the_end_open_at_the_end_and_say_so(pg, site):
    press(pg, chip("read_past_end"))
    wait_open(pg, "notes/short.txt")
    # short.txt has three lines of text (Monaco counts the empty one after
    # the last newline as a fourth); the end is line 3
    assert editor_state(pg)["marks"] == [[3, 3]]
    assert "past the end of short.txt now (it has 3 lines)" in notice(pg)


def test_edge3_a_file_outside_the_project_is_refused(pg, site):
    open_plain(pg, site, "src/app.py")
    before = len(toasts(pg))
    press(pg, chip("read_outside"))
    pg.wait_for_function("(n) => window.__toasts.length > n", arg=before)
    assert any("outside this project" in t for t in toasts(pg)[before:]), toasts(pg)
    pg.wait_for_function("!window.OpenFileAt.busy()")
    assert active(pg) == "src/app.py"


def test_edge4_an_edit_that_was_reverted_opens_and_says_so(pg, site):
    press(pg, chip("edit_reverted"))
    wait_open(pg, "reverted.py")
    diff = diff_state(pg)
    assert diff["shown"]
    assert diff["original"] == BEFORE and diff["modified"] == AFTER
    assert "reverted" in notice(pg)


def test_edge4_an_edit_the_file_has_moved_on_from_shows_the_edit_alone(pg, site):
    press(pg, chip("edit_changed"))
    wait_open(pg, "changed.py")
    diff = diff_state(pg)
    assert diff["shown"]
    assert "value = 1" in diff["original"] and "value = 2" in diff["modified"]
    assert "changed since" in notice(pg)


def test_edge10_an_image_opens_in_the_image_viewer_with_no_highlight(pg, site):
    press(pg, chip("read_image"))
    wait_open(pg, "pics/logo.png")
    assert pg.evaluate("!document.getElementById('image-viewer').classList.contains('hidden')")
    assert pg.evaluate("document.getElementById('monaco-container').classList.contains('hidden')")
    assert row_state(pg, "pics/logo.png")["selected"] == "true"
    press(pg, chip("read_range"))
    wait_open(pg, "src/app.py")
    assert pg.evaluate("document.getElementById('image-viewer').classList.contains('hidden')")


def test_the_newest_click_wins(pg, site):
    to_chat(pg)
    pg.evaluate("""() => {
        document.querySelector('[data-tool-use-id="read_range"] [data-trc-path-chip]').click();
        document.querySelector('[data-tool-use-id="read_abs"] [data-trc-path-chip]').click();
    }""")
    wait_open(pg, "src/deep/nested/util.js")
    pg.wait_for_timeout(600)
    assert active(pg) == "src/deep/nested/util.js"
    assert editor_state(pg)["marks"] == [[3, 4]]
    assert row_state(pg, "src/deep/nested/util.js")["selected"] == "true"


def test_a_bare_name_the_ai_wrote_opens_the_file_it_names(pg, site):
    """`app.py` alone matches two files; the one at the shallower path
    opens and the message says which."""
    result = pg.evaluate("window.OpenFileAt.openAt({path: 'util.js', startLine: 2, endLine: 2})")
    assert result["ok"] and result["path"] == "src/deep/nested/util.js"
    before = len(toasts(pg))
    result = pg.evaluate("window.OpenFileAt.openAt({path: 'app.py', startLine: 1, endLine: 1})")
    assert result["ok"] and result["path"] == "src/app.py"
    assert any("2 files are named app.py" in t for t in toasts(pg)[before:]), toasts(pg)


def test_a_lost_connection_says_so_and_opens_nothing(pg, site):
    open_plain(pg, site, "src/app.py")
    before = len(toasts(pg))
    pg.route("**/api/files/meta*", lambda route: route.abort())
    try:
        result = pg.evaluate("window.OpenFileAt.openAt({path: 'notes/short.txt'})")
    finally:
        pg.unroute("**/api/files/meta*")
    assert not result["ok"] and result["reason"] == "offline"
    assert any("Could not reach the IDE" in t for t in toasts(pg)[before:]), toasts(pg)
    assert active(pg) == "src/app.py"


def test_no_page_errors(pg, site):
    assert pg.errors == []
