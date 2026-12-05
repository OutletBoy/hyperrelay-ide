"""droppath -- a file is linked where it lives, not copied.

Plan: docs/PLANS/done/ide-phone/2026-09-22-droppath-a-file-is-linked-where-it-lives-not-copied.md

D1 a typed or pasted full path becomes a mention chip of the real file (the
   SERVER checks it exists; a missing one stays text).
D2 a dropped file already in the open project links to that file; nothing is saved.
D3 a copy is kept only for a file from outside the project; its hover says so,
   and over 10 MB the drop is refused with the advice to paste the path.
D4 deleting a chat deletes its copies; a copy no chat names is removed after
   30 days, on the timer the server already runs (the stats saver).
D5 (REMOVED by phoneparity, 2026-09-23 -- the LA: "phone mode should have no
   restrictions"): an outside path works from the phone exactly as from the
   PC. The tests below that used to pin the refusal now pin that parity.

Both polarities in every case. The browser half is a real Chromium against the
real server: pastes are real Ctrl+V keypresses, typing is real keys, drops are
browser-level drags carrying real files (DevTools Input.dispatchDragEvent),
and the chat is deleted with the real Delete chat button.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * the clipboard is filled with navigator.clipboard.writeText before the real
    Ctrl+V -- the part a person does in another program;
  * window.showToast is wrapped to RECORD its message while still calling
    through, so a toast that fades is read from the DOM path, not raced;
  * the chat that gets deleted is created and opened through the page's own
    chat API (the same calls the chat list makes), then deleted by the button;
  * one computer cannot be two devices, so the "phone" server rewrites the
    peer address at the socket (socketserver.BaseRequestHandler) to
    203.0.113.7, a documentation address that is never this PC's. The same
    rewrite, at the same layer, is how tests/test_phonekey_link.py stands a
    phone up. Everything above the socket -- the check, the routes, the page --
    is the real code.

Run: py -m pytest tests/test_droppath.py -v
Evidence: set HR_DROPPATH_EVIDENCE to a folder to keep the screenshots.
"""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

from server import chat_attachment_cleanup as cleanup  # noqa: E402
from server import droppath  # noqa: E402
from server import outbound_stats  # noqa: E402
from server.routes import chat as chat_route  # noqa: E402
from server.routes import chat_attachments as ca  # noqa: E402

PHONE_PEER = "203.0.113.7"          # TEST-NET-3: never an address of this PC
EVIDENCE = os.environ.get("HR_DROPPATH_EVIDENCE")
DAY = 24 * 60 * 60


def _outside_file(tmp_path, name="plan.md", body="outside-marker-5d1\n"):
    folder = tmp_path / "outside"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text(body, encoding="utf-8")
    return str(path)


def _project(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "hello.py").write_bytes(b"print('hello')\n")
    return str(root)


# ================================================================ D1 server

def test_d1_a_real_full_path_is_found(tmp_path):
    path = _outside_file(tmp_path)
    got = droppath.check_path(path, _project(tmp_path))
    assert got["ok"] is True and got["exists"] is True, got
    assert got["link"] == os.path.normpath(path)
    assert got["label"] == "plan.md"
    assert got["inside"] is False


def test_d1_a_missing_full_path_is_not_found(tmp_path):
    missing = os.path.join(str(tmp_path), "nowhere", "plan.md")
    got = droppath.check_path(missing, _project(tmp_path))
    assert got["ok"] is True and got["exists"] is False, got


def test_d1_a_folder_is_not_a_file(tmp_path):
    got = droppath.check_path(str(tmp_path), _project(tmp_path))
    assert got["exists"] is False, got


@pytest.mark.parametrize("wrap", ['"%s"', "'%s'", "@%s", "  %s  "])
def test_d1_quotes_a_leading_at_and_spaces_are_understood(tmp_path, wrap):
    path = _outside_file(tmp_path, name="my plan.md")
    got = droppath.check_path(wrap % path, _project(tmp_path))
    assert got["exists"] is True and got["label"] == "my plan.md", got


def test_d1_a_doubled_slash_like_the_la_typed_still_resolves(tmp_path):
    path = _outside_file(tmp_path)
    doubled = path.replace(os.sep, "//", 1)
    got = droppath.check_path(doubled, _project(tmp_path))
    assert got["exists"] is True and got["link"] == os.path.normpath(path), got


def test_d1_a_relative_path_is_not_a_full_path(tmp_path):
    got = droppath.check_path("notes/plan.md", _project(tmp_path))
    assert got["ok"] is False and "full path" in got["error"], got


def test_d1_a_full_path_inside_the_project_links_as_a_project_path(tmp_path):
    root = _project(tmp_path)
    got = droppath.check_path(os.path.join(root, "src", "hello.py"), root)
    assert got["exists"] is True and got["inside"] is True
    assert got["link"] == "src/hello.py", got


# ================================================================ D2 / D3 server

def test_d2_a_project_duplicate_is_found_by_name_size_and_content(tmp_path):
    root = _project(tmp_path)
    assert droppath.find_project_duplicate(root, "hello.py", b"print('hello')\n") == "src/hello.py"


def test_d2_same_name_different_content_is_not_a_duplicate(tmp_path):
    root = _project(tmp_path)
    assert droppath.find_project_duplicate(root, "hello.py", b"print('HELLO')\n") is None


def test_d2_a_copy_already_in_the_attachments_folder_never_counts(tmp_path):
    root = _project(tmp_path)
    ca.save_dropped_file(root, "notes.txt", b"n")
    assert droppath.find_project_duplicate(root, "notes.txt", b"n") is None


def test_d3_over_ten_mb_says_to_paste_the_path():
    msg = droppath.too_big_to_copy(12 * 1024 * 1024 + 300 * 1024)
    assert msg == "Too big to copy (12.3 MB). Paste its path instead to link it."


def test_d3_the_server_refuses_an_oversize_copy_with_the_same_advice(tmp_path):
    with pytest.raises(ValueError) as err:
        ca.save_dropped_file(_project(tmp_path), "big.bin", b"x" * (ca.MAX_DROP_BYTES + 1))
    assert "Paste its path instead" in str(err.value)


# ================================================================ D4 server

def _chats(tmp_path, **chats):
    folder = tmp_path / "chats"
    folder.mkdir(exist_ok=True)
    for name, text in chats.items():
        (folder / (name + ".json")).write_text(
            json.dumps([{"role": "user", "content": text}]), encoding="utf-8")
    return str(folder)


def _copy(root, name, age_days=0):
    rel = ca.save_dropped_file(root, name, b"copy of " + name.encode())
    full = os.path.join(root, *rel.split("/"))
    if age_days:
        then = time.time() - age_days * DAY
        os.utime(full, (then, then))
    return full


def test_d4_deleting_a_chat_removes_the_copies_only_it_named(tmp_path):
    root = _project(tmp_path)
    mine = _copy(root, "mine.txt")
    shared = _copy(root, "shared.txt")
    chats = _chats(tmp_path, other="see @.pinpals/chat-attachments/shared.txt")
    deleted_text = json.dumps([{"role": "user", "content":
                                "@.pinpals/chat-attachments/mine.txt and "
                                "@.pinpals/chat-attachments/shared.txt"}])
    removed = cleanup.remove_copies_of_deleted_chat(deleted_text, root, chats)
    assert removed == 1
    assert not os.path.exists(mine), "the deleted chat's copy is still there"
    assert os.path.exists(shared), "a copy another chat still names was removed"


def test_d4_a_deleted_chats_sync_journal_does_not_keep_its_copy(tmp_path):
    """The chat store keeps <chat>.chatsync.json beside each chat, and deleting
    a chat leaves it behind; it is a log, not a chat, so it names nothing."""
    root = _project(tmp_path)
    mine = _copy(root, "mine.txt")
    chats = _chats(tmp_path)
    with open(os.path.join(chats, "gone.chatsync.json"), "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"events": [{"content": "@.pinpals/chat-attachments/mine.txt"}]}))
    assert cleanup.remove_copies_of_deleted_chat("@.pinpals/chat-attachments/mine.txt", root, chats) == 1
    assert not os.path.exists(mine)


def test_d4_the_cleanup_and_the_save_route_name_the_same_folder():
    assert cleanup.ATTACH_PARTS == ca.ATTACH_PARTS


def test_d4_a_name_in_a_chat_cannot_reach_outside_the_folder(tmp_path):
    root = _project(tmp_path)
    victim = os.path.join(root, "src", "hello.py")
    text = "@.pinpals/chat-attachments/../../src/hello.py"
    assert cleanup.remove_copies_of_deleted_chat(text, root, _chats(tmp_path)) == 0
    assert os.path.exists(victim)


def test_d4_the_sweep_removes_old_copies_no_chat_names_and_keeps_the_rest(tmp_path):
    root = _project(tmp_path)
    old_orphan = _copy(root, "old-orphan.txt", age_days=31)
    old_named = _copy(root, "old-named.txt", age_days=31)
    new_orphan = _copy(root, "new-orphan.txt", age_days=2)
    chats = _chats(tmp_path, a="@.pinpals/chat-attachments/old-named.txt")
    assert cleanup.sweep_stale_copies(root, chats) == 1
    assert not os.path.exists(old_orphan)
    assert os.path.exists(old_named), "a copy a chat still names was swept"
    assert os.path.exists(new_orphan), "a copy younger than 30 days was swept"


def test_d4_the_sweep_rides_the_stats_timer_and_starts_no_thread(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(outbound_stats, "_PERIODIC", [])
    monkeypatch.setattr(outbound_stats, "save_outbound_stats_to_disk", lambda force=False: None)
    before = threading.active_count()
    outbound_stats.add_periodic(lambda: calls.append(1))
    assert threading.active_count() == before, "registering the sweep started a thread"
    outbound_stats._tick()
    assert calls == [1], "one tick of the stats timer did not run the sweep"


def test_d4_the_sweep_runs_once_then_waits_its_interval(monkeypatch, tmp_path):
    root = _project(tmp_path)
    ran = []
    monkeypatch.setattr(cleanup, "_last_sweep", {"at": None})
    monkeypatch.setattr(cleanup, "_active", lambda: (root, _chats(tmp_path)))
    monkeypatch.setattr(cleanup, "sweep_stale_copies", lambda r, c, now=None: ran.append(now) or 0)
    cleanup.sweep_if_due(now=1000.0)
    cleanup.sweep_if_due(now=1000.0 + 60)
    cleanup.sweep_if_due(now=1000.0 + cleanup.SWEEP_EVERY_SEC + 1)
    assert len(ran) == 2, ran


def test_d4_the_server_registers_the_sweep_on_the_stats_timer():
    with open(os.path.join(REPO, "server.py"), encoding="utf-8") as handle:
        text = handle.read()
    assert "add_periodic(chat_attachment_cleanup.sweep_if_due)" in text


# ================================================================ D5 server, real sockets

def _serve(route_module, peer=None):
    """A real HTTP server on an ephemeral loopback port; ``peer`` rewrites the
    caller's address the way tests/test_phonekey_link.py::_as_seen_from does."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            if peer:
                self.client_address = (peer, 50123)

        def do_POST(self):
            if not route_module.handle_post(self, self.path):
                self.send_error(404)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def _post(httpd, path, body):
    url = "http://127.0.0.1:%d%s" % (httpd.server_address[1], path)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


@pytest.fixture
def routed(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(ca, "get_active_project_root", lambda: root)
    servers = []

    def make(module, peer=None):
        httpd = _serve(module, peer)
        servers.append(httpd)
        return httpd

    yield root, make
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


def test_d5_this_computer_may_link_an_outside_path(tmp_path, routed):
    _root, make = routed
    path = _outside_file(tmp_path)
    status, body = _post(make(ca), "/api/chat-attachments/check-path", {"path": path})
    assert status == 200 and body["exists"] is True, body


def test_d5_the_phone_links_an_outside_path_exactly_as_this_computer_does(tmp_path, routed):
    _root, make = routed
    path = _outside_file(tmp_path)
    pc = _post(make(ca), "/api/chat-attachments/check-path", {"path": path})
    phone = _post(make(ca, PHONE_PEER), "/api/chat-attachments/check-path", {"path": path})
    assert phone == pc, (phone, pc)
    assert phone[0] == 200 and phone[1]["exists"] is True and phone[1]["inside"] is False


def test_d5_a_missing_path_from_the_phone_stays_text_as_on_the_pc(tmp_path, routed):
    _root, make = routed
    status, body = _post(make(ca, PHONE_PEER), "/api/chat-attachments/check-path",
                         {"path": os.path.join(str(tmp_path), "no", "such.md")})
    assert status == 200 and body["exists"] is False, body


def test_d5_the_phone_may_link_a_path_inside_the_project(routed):
    root, make = routed
    status, body = _post(make(ca, PHONE_PEER), "/api/chat-attachments/check-path",
                         {"path": os.path.join(root, "src", "hello.py")})
    assert status == 200 and body["link"] == "src/hello.py", body


# ================================================================ browser walk

sync_api = None


def _playwright():
    global sync_api
    sync_api = pytest.importorskip("playwright.sync_api")
    return sync_api


import lib_phone_shell_harness as harness  # noqa: E402

_PHONE_LAUNCHER = '''
import os, sys, webbrowser, runpy, socketserver
sys.path.insert(0, os.getcwd())
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
_orig = socketserver.BaseRequestHandler.__init__
def _as_phone(self, request, client_address, server):
    _orig(self, request, ("%s", client_address[1]), server)
socketserver.BaseRequestHandler.__init__ = _as_phone
sys.argv = ["server.py", "--port", "0"]
runpy.run_path("server.py", run_name="__main__")
''' % PHONE_PEER


class _PhoneServer(harness.Server):
    """The real server, every request arriving from PHONE_PEER."""

    def start(self, timeout=180.0):
        return self._launch("hr-droppath-phone-", _PHONE_LAUNCHER, timeout=timeout)


DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
BIG_BYTES = 10 * 1024 * 1024 + 512 * 1024      # 10.5 MB


@pytest.fixture(scope="module")
def world():
    """Two real servers on one project: this computer, and the phone address."""
    _playwright()
    project = harness.make_project()
    folder = os.path.join(project, ".pinpals", "chat-attachments")
    os.makedirs(folder)
    # D4 timer proof, planted before start: one copy 31 days old that no chat
    # names (the server's own timer must remove it) and one 2 days old (kept).
    for name, age in (("stale-orphan.txt", 31), ("fresh-orphan.txt", 2)):
        full = os.path.join(folder, name)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(name)
        then = time.time() - age * DAY
        os.utime(full, (then, then))
    outside = tempfile.mkdtemp(prefix="hr-droppath-out-")
    previous = harness.point_workspace_at(project)
    local, phone = harness.Server(project), _PhoneServer(project)
    try:
        local.start()
        phone.start()
        yield {"project": project, "outside": outside, "local": local, "phone": phone}
    finally:
        for srv in (local, phone):
            srv.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
        shutil.rmtree(outside, ignore_errors=True)


@pytest.fixture(scope="module")
def chromium():
    api = _playwright()
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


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


def _open(chromium, srv, viewport):
    ctx = chromium.new_context(viewport=viewport, permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(srv.url)
    page.wait_for_function(
        "document.getElementById('prompt-input') !== null"
        " && typeof window.insertImageAtCursor === 'function'"
        " && typeof window.setComposerText === 'function'",
        timeout=90000,
    )
    if viewport["width"] <= 600:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
    page.evaluate(_TOASTS_JS)
    page.__errors = errors
    return page


def _close(page):
    ctx = page.context
    page.close()
    ctx.close()


def _shot(page, name):
    if EVIDENCE:
        os.makedirs(EVIDENCE, exist_ok=True)
        page.screenshot(path=os.path.join(EVIDENCE, name))


def _paste(page, text):
    """Fill the clipboard (the other program's half), then a real Ctrl+V."""
    page.evaluate("t => navigator.clipboard.writeText(t)", text)
    page.locator("#prompt-input").click()
    page.keyboard.press("End")
    page.keyboard.press("Control+V")


def _chips(page):
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('#prompt-input .at-mention')).map(function (m) {
               return {file: m.getAttribute('data-file'), text: m.textContent,
                       title: m.getAttribute('title'), pending: m.hasAttribute('data-pending'),
                       editable: m.getAttribute('contenteditable')}; })"""
    )


def _settled(page, count, timeout=10000):
    page.wait_for_function(
        """n => document.querySelectorAll('#prompt-input .at-mention:not([data-pending])').length === n
               && document.querySelectorAll('#prompt-input .at-mention[data-pending]').length === 0""",
        arg=count, timeout=timeout,
    )


def _file_drag(page, path, x, y):
    cdp = page.context.new_cdp_session(page)
    data = {"items": [], "files": [path], "dragOperationsMask": 1}
    try:
        for kind in ("dragEnter", "dragOver", "dragOver", "drop"):
            cdp.send("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": data})
            time.sleep(0.05)
    finally:
        cdp.detach()


def _composer_center(page):
    box = page.locator("#prompt-input").bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _copies(world):
    folder = os.path.join(world["project"], ".pinpals", "chat-attachments")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def _write_outside(world, name, data):
    path = os.path.join(world["outside"], name)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


# ---- walked in order, the way a person would

def test_walk_01_a_pasted_path_becomes_a_chip_and_the_message_carries_it(chromium, world):
    path = _write_outside(world, "plan.md", b"# plan\n")
    page = _open(chromium, world["local"], DESKTOP)
    try:
        page.locator("#prompt-input").click()
        page.keyboard.type("read ")
        _paste(page, path)
        _settled(page, 1)
        chip = _chips(page)[0]
        assert chip["file"] == os.path.normpath(path), chip
        assert chip["text"] == "@plan.md" and chip["title"] == os.path.normpath(path), chip
        assert chip["editable"] == "false"
        sent = page.evaluate("window.getComposerText()")
        assert sent.strip() == "read @" + os.path.normpath(path), sent
        page.locator("#prompt-input .at-mention").first.hover()
        _shot(page, "01-desktop-pasted-path-became-a-chip.png")
        assert page.__errors == [], page.__errors
    finally:
        _close(page)


def test_walk_02_a_pasted_path_that_does_not_exist_stays_text(chromium, world):
    missing = os.path.join(world["outside"], "not-here", "gone.md")
    page = _open(chromium, world["local"], DESKTOP)
    try:
        page.locator("#prompt-input").click()
        with page.expect_response(lambda r: "/api/chat-attachments/check-path" in r.url) as resp:
            _paste(page, missing)
        assert resp.value.status == 200 and resp.value.json()["exists"] is False
        page.wait_for_function("document.querySelectorAll('#prompt-input .at-mention').length === 0")
        assert page.evaluate("window.getComposerText()").strip() == missing
        _shot(page, "02-desktop-missing-path-stays-text.png")
    finally:
        _close(page)


def test_walk_03_a_typed_path_becomes_a_chip_when_the_word_ends(chromium, world):
    path = _write_outside(world, "typed.md", b"typed\n")
    page = _open(chromium, world["local"], DESKTOP)
    try:
        page.locator("#prompt-input").click()
        page.keyboard.type(path)
        time.sleep(0.3)
        assert _chips(page) == [], "the chip appeared before the word was finished"
        page.keyboard.type(" then more")
        _settled(page, 1)
        assert _chips(page)[0]["file"] == os.path.normpath(path)
        text = page.evaluate("window.getComposerText()")
        assert text.replace(" ", " ").endswith("@%s then more" % os.path.normpath(path)), text
        _shot(page, "03-desktop-typed-path-became-a-chip.png")
    finally:
        _close(page)


def test_walk_04_a_dropped_project_duplicate_links_and_saves_nothing(chromium, world):
    dup = _write_outside(world, harness.FIXTURE_FILE, harness.FIXTURE_BYTES.encode())
    before = _copies(world)
    page = _open(chromium, world["local"], DESKTOP)
    try:
        _file_drag(page, dup, *_composer_center(page))
        _settled(page, 1)
        chip = _chips(page)[0]
        assert chip["file"] == harness.FIXTURE_FILE, chip
        assert "no copy" in chip["title"].lower(), chip
        assert _copies(world) == before, "a copy was saved for a file already in the project"
        page.locator("#prompt-input .at-mention").first.hover()
        _shot(page, "04-desktop-project-duplicate-linked.png")
    finally:
        _close(page)


def test_walk_05_an_outside_drop_is_copied_and_the_hover_says_so(chromium, world):
    path = _write_outside(world, harness.FIXTURE_FILE, b"# same name, other content\n")
    page = _open(chromium, world["local"], DESKTOP)
    try:
        before = _copies(world)
        _file_drag(page, path, *_composer_center(page))
        _settled(page, 1)
        chip = _chips(page)[0]
        assert chip["file"].startswith(".pinpals/chat-attachments/"), chip
        assert chip["title"] == "Copied into this chat -- to link the original instead, paste its path"
        after = _copies(world)
        assert len(after) == len(before) + 1, (before, after)
        page.locator("#prompt-input .at-mention").first.hover()
        _shot(page, "05-desktop-outside-drop-copied-hover.png")
    finally:
        _close(page)


def test_walk_06_over_ten_mb_is_refused_with_the_advice(chromium, world):
    path = _write_outside(world, "huge.bin", b"\0" * BIG_BYTES)
    page = _open(chromium, world["local"], DESKTOP)
    try:
        before = _copies(world)
        _file_drag(page, path, *_composer_center(page))
        page.wait_for_function("window.__toasts.length > 0", timeout=5000)
        toasts = page.evaluate("window.__toasts")
        assert toasts[-1]["msg"] == "Too big to copy (10.5 MB). Paste its path instead to link it.", toasts
        assert _chips(page) == [] and _copies(world) == before
        _shot(page, "06-desktop-over-ten-mb-refused.png")
    finally:
        _close(page)


def test_walk_07_deleting_the_chat_deletes_its_copies(chromium, world):
    keep_path = _write_outside(world, "kept-elsewhere.txt", b"kept\n")
    gone_path = _write_outside(world, "only-this-chat.txt", b"gone\n")
    page = _open(chromium, world["local"], DESKTOP)
    other = None
    try:
        page.on("dialog", lambda d: d.accept())
        # Two copies dropped in; the message is sent from what the composer holds.
        for path in (keep_path, gone_path):
            _file_drag(page, path, *_composer_center(page))
        _settled(page, 2)
        text = page.evaluate("window.getComposerText()")
        copies = [c["file"] for c in _chips(page)]
        names = [c.split("/")[-1] for c in copies]
        created = page.evaluate(
            """async () => { var r = await fetch('/api/chats', {method: 'POST',
                   headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: 'droppath-walk'})});
               return (await r.json()).file; }""")
        other = page.evaluate(
            """async () => { var r = await fetch('/api/chats', {method: 'POST',
                   headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: 'droppath-other'})});
               return (await r.json()).file; }""")
        for chat, message in ((created, text), (other, "still using @" + copies[0])):
            status = page.evaluate(
                """a => fetch('/api/send', {method: 'POST', headers: {'Content-Type': 'application/json'},
                       body: JSON.stringify({message: a[1], chat: a[0], target: 'droppath-test'})})
                       .then(function (r) { return r.status; })""", [chat, message])
            assert status == 200, (chat, status)
        page.evaluate("n => window.HyperRelayApp.switchChat(n)", created)
        page.wait_for_function("n => window.currentChat === n", arg=created, timeout=10000)
        with page.expect_response(lambda r: "/api/chats/delete" in r.url) as resp:
            page.get_by_role("button", name="Delete chat").click()
        body = resp.value.json()
        assert body["status"] == "deleted" and body["copies_removed"] == 1, body
        left = _copies(world)
        assert names[1] not in left, "the deleted chat's own copy is still on disk"
        assert names[0] in left, "a copy the other chat names was deleted"
        _shot(page, "07-desktop-chat-deleted-copies-gone.png")
    finally:
        if other:
            page.evaluate("""n => fetch('/api/chats/delete', {method: 'POST',
                headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: n})})""", other)
        _close(page)


def test_walk_08_the_stats_timer_swept_the_month_old_copy(world):
    deadline = time.time() + 30
    while time.time() < deadline and "stale-orphan.txt" in _copies(world):
        time.sleep(0.25)
    left = _copies(world)
    assert "stale-orphan.txt" not in left, "the 31-day-old copy no chat names is still there"
    assert "fresh-orphan.txt" in left, "a 2-day-old copy was swept"


def test_walk_09_the_phone_links_an_outside_path_as_the_pc_does(chromium, world):
    """phoneparity (2026-09-23): until then this pinned a refusal and a toast."""
    path = _write_outside(world, "phone-outside.md", b"linked from the phone\n")
    page = _open(chromium, world["phone"], PHONE)
    try:
        page.locator("#prompt-input").click()
        with page.expect_response(lambda r: "/api/chat-attachments/check-path" in r.url) as resp:
            _paste(page, path)
        assert resp.value.status == 200
        _settled(page, 1)
        assert _chips(page)[0]["file"] == os.path.normpath(path)
        _shot(page, "09-phone-outside-path-linked.png")
    finally:
        _close(page)


def test_walk_10_the_phone_may_still_link_a_project_file_by_full_path(chromium, world):
    inside = os.path.join(world["project"], harness.FIXTURE_FILE)
    page = _open(chromium, world["phone"], PHONE)
    try:
        page.locator("#prompt-input").click()
        _paste(page, inside)
        _settled(page, 1)
        assert _chips(page)[0]["file"] == harness.FIXTURE_FILE
        _shot(page, "10-phone-project-path-linked.png")
    finally:
        _close(page)


def test_walk_11_a_phone_send_naming_an_outside_file_is_sent(chromium, world):
    """The real Send button, on the phone, with an outside mention typed by hand.
    phoneparity (2026-09-23): until then this pinned a refusal that kept the
    draft; the send now goes as it does on the PC.

    SAFETY NET, disclosed: the stream route is aborted in the browser, so the
    send never reaches a model (no metered traffic). What is measured is the
    server's answer to /api/send, which is where the refusal used to be.
    """
    path = _write_outside(world, "phone-draft.md", b"draft\n")
    page = _open(chromium, world["phone"], PHONE)
    streamed = []
    page.route("**/api/engine-rebuild/**", lambda route: (streamed.append(route.request.url), route.abort()))
    try:
        target = page.evaluate("document.getElementById('target-selector').value")
        if target == "__none__":
            pytest.skip("no model is selected on this machine, so Send never posts")
        page.locator("#prompt-input").click()
        page.keyboard.type("please read @%s" % path)
        with page.expect_response(lambda r: r.url.endswith("/api/send")) as resp:
            page.locator("#send-btn").click()
        assert resp.value.status != 403, resp.value.status
        body = resp.value.text()
        assert "outside_path_refused" not in body, body[:300]
        _shot(page, "11-phone-send-outside-mention-sent.png")
    finally:
        _close(page)
