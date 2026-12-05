"""phonefolder -- opening a project from the phone picks on the phone.

Plan: docs/PLANS/ide-phone/2026-12-04-phonefolder-opening-a-project-from-the-phone-picks-on-the-phone.md

The server side: the "is this request the PC itself?" decision
(``server.routes.project_folders.from_this_pc``), the switch route that answers
``use-sheet`` instead of opening a window on an unattended PC, the folder
listing the phone's sheet reads, the open route's rules for a path that came
over the network, the reveal routes refused from another device, and the sweep
that fails when a new screen-drawing call appears anywhere in server/ unguarded.

Every handler here is a stand-in shaped like tests/test_keywall.py's: a peer
address, a header dict, a JSON body in and the status and JSON out. Folders are
temp folders; nothing touches the person's disk beyond them.
"""
import ast
import io
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from server.routes import folder_listing as fl, misc, project_folders as pf  # noqa: E402
from server.routes.shared_state import state  # noqa: E402

PC = ("127.0.0.1", 51000)
PHONE = ("100.101.1.2", 51000)


class FakeHandler:
    """A RelayHandler stand-in that captures the JSON answer (tests/test_keywall.py:108)."""

    def __init__(self, client_address=PC, path="/", body=None, headers=None, raw=None):
        if raw is None:
            raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.rfile = io.BytesIO(raw)
        self.headers = {"Content-Length": str(len(raw)), "Host": "127.0.0.1:8080"}
        self.headers.update(headers or {})
        self.wfile = io.BytesIO()
        self.status = None
        self.client_address = client_address
        self.path = path

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


class _Poison(types.ModuleType):
    """A tkinter that fails the test the moment anything reaches for it."""

    def __getattr__(self, name):
        raise AssertionError("tkinter was touched: " + name)


def _poison_tkinter(monkeypatch):
    monkeypatch.setitem(sys.modules, "tkinter", _Poison("tkinter"))
    monkeypatch.setitem(sys.modules, "tkinter.filedialog", _Poison("tkinter.filedialog"))


def _fake_tkinter(monkeypatch, answer):
    calls = []
    tk = types.ModuleType("tkinter")

    class _Tk:
        def withdraw(self):
            pass

        def attributes(self, *_a):
            pass

        def destroy(self):
            pass

    filedialog = types.ModuleType("tkinter.filedialog")

    def askdirectory(**kwargs):
        calls.append(kwargs)
        return answer

    filedialog.askdirectory = askdirectory
    tk.Tk = _Tk
    tk.filedialog = filedialog
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setitem(sys.modules, "tkinter.filedialog", filedialog)
    return calls


def _switch(handler):
    assert misc.handle_post(handler, "/api/project/switch") is True
    return handler


# ---------------------------------------------------------------------------
# item 1 -- the PC decision and the switch route
# ---------------------------------------------------------------------------

def test_switch_from_phone_answers_use_sheet_without_tkinter(monkeypatch):
    _poison_tkinter(monkeypatch)
    monkeypatch.setattr(state, "tkinter_available", True)
    h = _switch(FakeHandler(PHONE))
    assert h.status == 200
    assert h.json() == {"status": "use-sheet"}


def test_switch_via_proxy_header_is_not_pc(monkeypatch):
    _poison_tkinter(monkeypatch)
    monkeypatch.setattr(state, "tkinter_available", True)
    h = _switch(FakeHandler(PC, headers={"X-Forwarded-For": "100.64.0.9"}))
    assert h.status == 200 and h.json() == {"status": "use-sheet"}
    assert pf.from_this_pc(FakeHandler(PC)) is True
    assert pf.from_this_pc(FakeHandler(PC, headers={"X-Forwarded-For": "100.64.0.9"})) is False


def test_proxy_header_names_are_case_insensitive():
    for name in ("x-real-ip", "X-REAL-IP", "Forwarded", "tailscale-user-login",
                 "Tailscale-User-Name", "x-forwarded-host"):
        assert pf.from_this_pc(FakeHandler(PC, headers={name: "1.2.3.4"})) is False, name


def test_proxy_header_present_but_empty_counts():
    assert pf.from_this_pc(FakeHandler(PC, headers={"X-Forwarded-For": ""})) is False


def test_host_header_naming_another_machine_is_not_pc():
    # a raw TCP forwarder (tailscale serve --tcp) delivers to the loopback door
    # with the phone's Host; the PC's own browser names loopback.
    assert pf.from_this_pc(FakeHandler(PC, headers={"Host": "mypc.tailnet.ts.net"})) is False
    assert pf.from_this_pc(FakeHandler(PC, headers={"Host": "localhost:8080"})) is True
    assert pf.from_this_pc(FakeHandler(PC, headers={"Host": "[::1]:8080"})) is True


def test_mapped_loopback_is_pc():
    assert pf.from_this_pc(FakeHandler(("::ffff:127.0.0.1", 51000))) is True
    assert pf.from_this_pc(FakeHandler(("::1", 51000))) is True


def test_unparsable_peer_is_not_pc():
    assert pf.from_this_pc(FakeHandler(("not-an-ip", 51000))) is False
    assert pf.from_this_pc(FakeHandler(())) is False
    no_peer = FakeHandler(PC)
    del no_peer.client_address
    assert pf.from_this_pc(no_peer) is False
    no_headers = FakeHandler(PC)
    no_headers.headers = None
    assert pf.from_this_pc(no_headers) is False

    class _Explodes:
        client_address = PC

        @property
        def headers(self):
            raise RuntimeError("boom")

    assert pf.from_this_pc(_Explodes()) is False


def test_switch_from_pc_keeps_native_dialog(monkeypatch):
    calls = _fake_tkinter(monkeypatch, "")
    monkeypatch.setattr(state, "tkinter_available", True)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(REPO))
    h = _switch(FakeHandler(PC))
    assert h.status == 200 and h.json() == {"status": "cancelled"}
    assert len(calls) == 1 and calls[0]["title"] == "Select Project Folder"


def test_switch_at_pc_without_tkinter_answers_use_sheet(monkeypatch):
    _poison_tkinter(monkeypatch)
    monkeypatch.setattr(state, "tkinter_available", False)
    h = _switch(FakeHandler(PC))
    assert h.status == 200 and h.json() == {"status": "use-sheet"}


# ---------------------------------------------------------------------------
# item 2 -- the folder listing
# ---------------------------------------------------------------------------

WIN = sys.platform == "win32"
GONE = "That folder is gone. Pick another."
NO_ACCESS = "This PC won't let the IDE read that folder."
NOT_FOLDER = "That isn't a folder."
NETWORK = "Network folders can't be opened from another device."
NOT_FULL = "That path isn't a full folder path."
TOO_SLOW = "That folder took too long to answer."


def _folders(path="", hidden=None, filt=None, peer=PHONE, headers=None):
    query = {}
    if path:
        query["path"] = [path]
    if hidden is not None:
        query["hidden"] = [hidden]
    if filt:
        query["filter"] = [filt]
    h = FakeHandler(peer, path="/api/project/folders", headers=headers)
    assert misc.handle_get(h, "/api/project/folders", query) is True
    return h.status, h.json()


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "pick"
    for name in ("beta", "Alpha", "gamma"):
        (root / name).mkdir(parents=True)
    (root / "notes.txt").write_text("a file, never listed", encoding="utf-8")
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(root / "Alpha"))
    return root


def test_folders_lists_only_folders_sorted(tree, tmp_path):
    status, body = _folders(str(tree))
    assert status == 200
    assert [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]
    assert body["folders"][0]["path"] == os.path.join(str(tree), "Alpha")
    assert body["folders"][0]["link"] is False
    assert body["path"] == str(tree)
    assert body["parent"] == str(tree.parent)
    assert body["truncated"] is False
    assert body["active_parent"] == str(tree)
    empty = tmp_path / "empty"
    empty.mkdir()
    status, body = _folders(str(empty))
    assert status == 200 and body["folders"] == []


def test_folders_hides_hidden_unless_asked(tree):
    (tree / ".git").mkdir()
    shown = [f["name"] for f in _folders(str(tree))[1]["folders"]]
    assert ".git" not in shown
    if WIN:
        import ctypes
        (tree / "secret").mkdir()
        assert ctypes.windll.kernel32.SetFileAttributesW(str(tree / "secret"), 0x2)
        assert "secret" not in [f["name"] for f in _folders(str(tree))[1]["folders"]]
    with_hidden = [f["name"] for f in _folders(str(tree), hidden="1")[1]["folders"]]
    assert ".git" in with_hidden
    if WIN:
        assert "secret" in with_hidden


def test_folders_filter_narrows_by_name(tree):
    (tree / "[a]+").mkdir()
    assert [f["name"] for f in _folders(str(tree), filt="AM")[1]["folders"]] == ["gamma"]
    # a plain substring: glob and regex characters are just characters
    assert [f["name"] for f in _folders(str(tree), filt="+")[1]["folders"]] == ["[a]+"]
    assert [f["name"] for f in _folders(str(tree), filt=".")[1]["folders"]] == []


def test_folders_caps_at_500_and_says_truncated(tmp_path, monkeypatch):
    root = tmp_path / "many"
    root.mkdir()
    for index in range(505):
        (root / ("d%04d" % index)).mkdir()
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    status, body = _folders(str(root))
    assert status == 200 and len(body["folders"]) == 500 and body["truncated"] is True
    assert body["folders"][-1]["name"] == "d0499"
    status, body = _folders(str(root), filt="d050")
    assert [f["name"] for f in body["folders"]] == ["d0500", "d0501", "d0502", "d0503", "d0504"]
    assert body["truncated"] is False


def test_folders_gone_path_404(tree):
    assert _folders(str(tree / "nope")) == (404, {"status": "error", "message": GONE})


def test_folders_no_access_403(tree, monkeypatch):
    def denied(_path):
        raise PermissionError("denied")
    monkeypatch.setattr(fl, "_scandir", denied)
    assert _folders(str(tree)) == (403, {"status": "error", "message": NO_ACCESS})


def test_folders_file_path_400(tree):
    assert _folders(str(tree / "notes.txt")) == (400, {"status": "error", "message": NOT_FOLDER})


def test_folders_relative_or_dotdot_400(tree):
    for raw in ("pick", "pick/beta", str(tree / "beta" / ".." / "gamma"), "..",
                "~", "%USERPROFILE%", "$HOME", "\\Windows" if WIN else "./x"):
        assert _folders(raw) == (400, {"status": "error", "message": NOT_FULL}), raw


def test_folders_nul_400(tree):
    assert _folders(str(tree) + "\x00x") == (400, {"status": "error", "message": NOT_FULL})


def test_folders_huge_path_400(tree):
    assert _folders(str(tree) + "\\" + "a" * 32768) == (400, {"status": "error", "message": NOT_FULL})


def test_folders_unc_refused_for_remote(tree):
    for raw in ("\\\\host\\share", "//host/share", "\\\\?\\C:\\", "\\\\.\\pipe", "/\\host\\share"):
        assert _folders(raw) == (400, {"status": "error", "message": NETWORK}), raw


@pytest.mark.skipif(not WIN, reason="drive letters are Windows'")
def test_folders_drive_list_when_empty(monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    status, body = _folders("")
    assert status == 200 and body["path"] == "" and body["parent"] is None and body["at_top"] is True
    names = [f["name"] for f in body["folders"]]
    system = os.environ.get("SystemDrive", "C:").upper() + "\\"
    assert system in names
    assert all(len(n) == 3 and n[1:] == ":\\" for n in names)
    # Up one level from a drive root goes to the list: the root's parent is null
    status, body = _folders(system)
    assert status == 200 and body["parent"] is None and body["at_top"] is False


@pytest.mark.skipif(WIN, reason="the POSIX root")
def test_folders_root_when_empty_off_windows(monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    status, body = _folders("")
    assert status == 200 and body["path"] == "/" and body["parent"] is None


@pytest.mark.skipif(not WIN, reason="drive types are Windows'")
def test_folders_remote_drop_network_drives(monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    system = os.environ.get("SystemDrive", "C:").upper() + "\\"
    monkeypatch.setattr(fl, "_drive_type", lambda root: 4 if root.upper() == system else 3)
    remote = [f["name"] for f in _folders("")[1]["folders"]]
    assert system not in remote
    at_pc = [f["name"] for f in _folders("", peer=PC)[1]["folders"]]
    assert system in at_pc
    # and a path on that drive is a network folder for another device
    assert _folders(system) == (400, {"status": "error", "message": NETWORK})


def test_folders_symlink_listed_with_link_flag(tree):
    target = tree / "beta"
    link = tree / "zlink"
    try:
        if WIN:
            import subprocess
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                  capture_output=True, text=True)
            if done.returncode != 0:
                pytest.skip("no junction here: " + done.stdout + done.stderr)
        else:
            os.symlink(target, link, target_is_directory=True)
    except OSError as exc:
        pytest.skip("no link here: %s" % exc)
    body = _folders(str(tree))[1]
    rows = {f["name"]: f for f in body["folders"]}
    assert rows["zlink"]["link"] is True and rows["beta"]["link"] is False


def test_folders_slow_listing_answers_504(tree, monkeypatch):
    real = fl._scandir

    def slow(path):
        time.sleep(0.6)
        return real(path)
    monkeypatch.setattr(fl, "_scandir", slow)
    monkeypatch.setattr(fl, "LIST_LIMIT_S", 0.2)
    started = time.monotonic()
    assert _folders(str(tree)) == (504, {"status": "error", "message": TOO_SLOW})
    assert time.monotonic() - started < 0.55


def test_folders_entry_error_skipped(tree, monkeypatch):
    real = fl._scandir

    class _Broken:
        name = "broken"
        path = str(tree / "broken")

        def is_dir(self, follow_symlinks=True):
            raise OSError("stat failed")

        def is_symlink(self):
            raise OSError("stat failed")

        def stat(self, follow_symlinks=True):
            raise OSError("stat failed")

    class _Wrap:
        def __init__(self, path):
            self._it = real(path)

        def __enter__(self):
            return iter(list(self._it) + [_Broken()])

        def __exit__(self, *a):
            self._it.close()

    monkeypatch.setattr(fl, "_scandir", _Wrap)
    status, body = _folders(str(tree))
    assert status == 200 and [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]


def test_folder_route_at_pc_allows_unc_shape_rules_still_apply(tree):
    # at the PC a network path is the person's own choice (it may fail as 404);
    # the other rules still hold.
    assert _folders("pick", peer=PC) == (400, {"status": "error", "message": NOT_FULL})
    assert _folders(str(tree), peer=PC)[0] == 200


def test_recent_missing_file_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    h = FakeHandler(PHONE)
    assert misc.handle_get(h, "/api/project/recent", {}) is True
    assert h.status == 200 and h.json() == {"recent_projects": []}


def test_recent_torn_file_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    for torn in ('{"recent_projects": [{"pa', '[1, 2]', '{"recent_projects": "x"}',
                 '{"recent_projects": [7, null, {"path": 3}]}'):
        (tmp_path / "last_opened.json").write_text(torn, encoding="utf-8")
        h = FakeHandler(PHONE)
        misc.handle_get(h, "/api/project/recent", {})
        assert h.status == 200, torn
        assert [e for e in h.json()["recent_projects"] if e.get("exists")] == [], torn


# ---------------------------------------------------------------------------
# item 3 -- open, hardened for a request not from the PC; the route is person-only
# ---------------------------------------------------------------------------

def _open(body=None, peer=PHONE, raw=None, headers=None):
    h = FakeHandler(peer, path="/api/project/open", body=body, raw=raw, headers=headers)
    assert misc.handle_post(h, "/api/project/open") is True
    return h.status, h.json()


@pytest.fixture
def switched(monkeypatch):
    calls = []

    def fake_switch(path):
        calls.append(path)
        return True, "ok"
    monkeypatch.setattr(state, "switch_project", fake_switch)
    return calls


def test_open_invalid_json_400(switched):
    assert _open(raw=b"{not json")[0] == 400
    assert _open(raw=b"[1, 2]")[0] == 400
    assert switched == []


def test_open_unc_refused_for_remote(switched):
    for raw in ("\\\\host\\share", "//host/share", "\\\\?\\C:\\", "\\\\.\\pipe"):
        assert _open({"path": raw}) == (400, {"status": "error", "message": NETWORK}), raw
    assert switched == []


def test_open_relative_refused_for_remote(switched, tree):
    for raw in ("pick", str(tree / "beta" / ".." / "gamma"), "", 7, None, str(tree) + "\x00"):
        assert _open({"path": raw}) == (400, {"status": "error", "message": NOT_FULL}), raw
    assert _open({"path": str(tree / "notes.txt")}) == (400, {"status": "error", "message": NOT_FOLDER})
    assert switched == []


def test_open_gone_between_list_and_open(switched, tree):
    listed = [f["path"] for f in _folders(str(tree))[1]["folders"]]
    victim = listed[1]
    os.rmdir(victim)
    assert _open({"path": victim}) == (404, {"status": "error", "message": GONE})
    assert switched == []
    assert _open({"path": listed[0]}) == (200, {"status": "success", "new_path": listed[0]})
    assert switched == [listed[0]]


def test_open_from_pc_unchanged(switched, tree):
    assert _open({"path": str(tree / "beta")}, peer=PC) == (
        200, {"status": "success", "new_path": str(tree / "beta")})
    assert _open({"path": str(tree / "nope")}, peer=PC) == (
        400, {"status": "error", "message": "Path not found: " + str(tree / "nope")})
    assert switched == [str(tree / "beta")]


def test_folders_route_is_person_only():
    from server.engine_rebuild.confinement import person_only_routes as por
    assert por.PERSON_ONLY_ROUTES["/api/project/folders"] == "lists the PC's folders outside the project"
    assert por.person_only_route_for("/api/project/folders?path=C:/") is not None


# ---------------------------------------------------------------------------
# item 4 -- the sweep: nothing in server/ opens a window on an unattended PC
# ---------------------------------------------------------------------------

REVEAL_WORDS = "Show in folder opens a window on the PC, so it only works at the PC."


@pytest.fixture
def popen_log(monkeypatch):
    import subprocess
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a))
    return calls


@pytest.fixture
def reveal_project(tmp_path, monkeypatch):
    from server.pathguard import is_within
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(state, "is_safe_path", lambda root, p: is_within(root, p))
    return tmp_path


def _files_reveal(peer, headers=None):
    from server.routes import files_explorer
    h = FakeHandler(peer, body={"path": "a.txt"}, headers=headers)
    assert files_explorer.post_files_reveal(h) is True
    return h


def test_files_reveal_refused_from_phone(reveal_project, popen_log):
    for peer, headers in ((PHONE, None), (PC, {"X-Forwarded-For": "100.64.0.9"})):
        h = _files_reveal(peer, headers)
        assert h.status == 409 and h.json() == {"ok": False, "error": REVEAL_WORDS}
    assert popen_log == []


def test_files_reveal_at_pc_still_runs(reveal_project, popen_log):
    h = _files_reveal(PC)
    assert h.status == 200 and h.json()["status"] == "revealed"
    assert len(popen_log) == 1


def _persona_reveal(monkeypatch, peer):
    from server.routes import persona
    target = os.path.join(str(REPO), "SOUL.md")
    monkeypatch.setattr(persona.places, "reveal_target", lambda raw, relay, root: target)
    monkeypatch.setattr(persona, "_project_root", lambda: "")
    h = FakeHandler(peer, body={"path": target})
    assert persona._reveal(h, str(REPO), target) is True
    return h


def test_persona_reveal_refused_from_phone(monkeypatch, popen_log):
    h = _persona_reveal(monkeypatch, PHONE)
    assert h.status == 409 and h.json() == {"ok": False, "error": REVEAL_WORDS}
    assert popen_log == []


def test_persona_reveal_at_pc_still_runs(monkeypatch, popen_log):
    h = _persona_reveal(monkeypatch, PC)
    assert h.status == 200 and h.json()["ok"] is True
    assert len(popen_log) == 1


# fix round 4: Claude Code's sign-in opens a browser on the PC it runs on, so
# another device may not start it (the same wall as the reveal routes).
LOGIN_WORDS = "Signing in to Claude Code opens a browser on the PC, so start it at the PC."


class _FakeLogin:
    """A `claude login` stand-in: prints the auth link, never opens anything."""

    started = []

    def __init__(self, argv, **_kw):
        _FakeLogin.started.append(list(argv))
        self.stdout = io.StringIO("Open https://example.invalid/auth to sign in\n")


@pytest.fixture
def login_route(monkeypatch):
    import subprocess
    from server.routes import claude_code_mgmt
    _FakeLogin.started = []
    found = []
    monkeypatch.setattr(subprocess, "Popen", _FakeLogin)
    monkeypatch.setattr(claude_code_mgmt, "_find_cli", lambda: found.append(1) or "claude")

    def post(peer, headers=None):
        h = FakeHandler(peer, path="/api/claude-code/login", headers=headers)
        assert claude_code_mgmt.handle_post(h, "/api/claude-code/login") is True
        return h
    post.found = found
    return post


def test_claude_login_refused_from_phone(login_route):
    for peer, headers in ((PHONE, None), (PC, {"X-Forwarded-For": "100.64.0.9"}),
                          (("not-an-ip", 1), None)):
        h = login_route(peer, headers)
        assert h.status == 409, peer
        assert h.json() == {"error": LOGIN_WORDS, "pc_only": True}
    assert _FakeLogin.started == [] and login_route.found == []


def test_claude_login_at_pc_still_starts(login_route):
    h = login_route(PC)
    assert h.status == 200
    assert "example.invalid/auth" in h.json()["output"]
    assert _FakeLogin.started == [["claude", "login"]]


# The sweep. A "screen site" is a function in server/ (server/engine/ is closed
# and never reached from the page) that draws on, or waits for, the PC's screen:
#   * tkinter (any import of it), filedialog, messagebox; a bare input( call;
#   * os.startfile, webbrowser.open*;
#   * a process start (Popen, run, call, check_call, check_output, os.system)
#     whose program word is a literal file-manager or opener (explorer, open,
#     xdg-open, start) -- or a call to a same-module function that builds one;
#   * such a builder itself (it returns that literal command);
#   * a process start whose program is not written as a literal (fix round 4).
# Every screen site must be pinned below AND guarded by from_this_pc on its
# path: the function calls it, or every caller of it in its module is guarded.
# A run-time program that never draws on the screen is a NOT_SCREEN row instead.
SWEEP_ROOT = REPO / "server"
PINNED = {
    ("server/routes/project_folders.py", "post_project_switch"),
    ("server/routes/files_explorer.py", "post_files_reveal"),
    ("server/routes/persona.py", "reveal_command"),
    ("server/routes/persona.py", "_launch"),
    # fix round 4: `claude login` opens a browser on the PC
    ("server/routes/claude_code_mgmt.py", "handle_post"),
}
#: Process starts whose program is named at run time (RUNTIME_PROGRAM) and that
#: never draw on or wait for the PC's screen -- each with why. A new one fails
#: test_no_unguarded_screen_route until it is ruled on here or guarded in PINNED.
NOT_SCREEN = {
    ("server/engine_rebuild/tools/stoppable.py", "_popen"):
        "the AI's shell commands, output captured into the chat (permission-checked by "
        "the engine), never a window the IDE opens. Ruled (SUPERVISOR, fix round 5): a "
        "command the AI runs, even one like `start notepad` that opens a window on the "
        "PC, is the person's own act through their AI, not a window the IDE opens on "
        "its own -- out of this wall by design",
    ("server/engine_rebuild/tools/stoppable.py", "_kill_tree"):
        "taskkill /T /F of a command the IDE started, CREATE_NO_WINDOW",
    ("server/engine_rebuild/tools/stoppable.py", "_end_inside"):
        "ends a WSL command inside Linux (wsl.exe kill), CREATE_NO_WINDOW",
    ("server/localvoice/engine.py", "_start"):
        "the PC voice's own Python worker, pipes only, CREATE_NO_WINDOW",
    ("server/localvoice/setup_jobs.py", "_default_run"):
        "the voice setup's pip and venv steps, output captured, CREATE_NO_WINDOW",
    ("server/phonemode_tailscale.py", "_run_cli"):
        "read-only `tailscale ip -4` and `tailscale status --json`, CREATE_NO_WINDOW",
    ("server/routes/claude_code_mgmt.py", "_get_version"):
        "`claude --version`, output captured",
    ("server/routes/misc.py", "_post_server_restart"):
        "relaunches the IDE's own server DETACHED_PROCESS (no console window), "
        "behind the RESTART_SERVER confirmation phrase",
    ("server/routes/terminal.py", "_post_terminal"):
        "the command the person typed in the IDE's terminal, output captured "
        "(capture_output) -- the IDE opens nothing. Ruled (SUPERVISOR, fix round 5): a "
        "command the person types, even one like `start notepad` that opens a window "
        "on the PC, is the person's own act, not a window the IDE opens on its own -- "
        "out of this wall by design",
}
_HEADS = {"explorer", "explorer.exe", "open", "xdg-open", "start"}
_STARTERS = {"Popen", "run", "call", "check_call", "check_output", "system"}
#: fix round 4: a real process start (subprocess.*, a bare Popen, os.system /
#: popen / spawn* / exec*, asyncio's create_subprocess_*) whose program word is
#: not written as a literal. Its program is only known at run time, so it may
#: open a window; every such site is ruled on below -- a screen site in PINNED,
#: or a NOT_SCREEN row saying why it never draws on the PC's screen.
RUNTIME_PROGRAM = "starts a program named at run time"
_SUBPROCESS_STARTERS = {"Popen", "run", "call", "check_call", "check_output"}
_ASYNC_STARTERS = {"create_subprocess_exec", "create_subprocess_shell"}


def _name_of(func):
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _head_literal(node):
    """The literal program word a command expression starts with, or ''."""
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        node = node.elts[0]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value
    elif isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        text = str(node.values[0].value)
    else:
        return ""
    word = text.strip().split(" ", 1)[0].lower() if text.strip() else ""
    return word if word in _HEADS else ""


def _process_program(node):
    """The expression naming the program of a real process start, or None."""
    called = _name_of(node.func)
    base = node.func.value.id if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) else ""
    args = list(node.args)
    if not args:
        args = [k.value for k in node.keywords if k.arg in ("args", "command", "cmd", "program")]
    if (base == "subprocess" and called in _SUBPROCESS_STARTERS) or \
            (isinstance(node.func, ast.Name) and called == "Popen") or \
            (base == "os" and called in ("system", "popen")) or \
            (base == "os" and called.startswith("exec")) or called in _ASYNC_STARTERS:
        return args[0] if args else None
    if base == "os" and called.startswith("spawn"):
        return args[1] if len(args) > 1 else None
    return None


def _literal_program(expr):
    """True when the program word of *expr* is written out in the source."""
    if isinstance(expr, (ast.List, ast.Tuple)):
        expr = expr.elts[0] if expr.elts else None
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return bool(expr.value.strip())
    if isinstance(expr, ast.JoinedStr) and expr.values and isinstance(expr.values[0], ast.Constant):
        head = str(expr.values[0].value)
        # the whole program word is literal only when a space ends it before
        # the first {placeholder}: f"git {x}" is git, f"git{x}" is not known
        return len(expr.values) == 1 or (bool(head.strip()) and head.lstrip() != head.lstrip().split()[0])
    return False


def _functions(tree):
    """(function node, its name) for every def; nested defs belong to their outer def."""
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(node)
        elif isinstance(node, ast.ClassDef):
            out.extend(n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return out


def screen_sites(source):
    """{function name: [why, ...]} for every screen site in one module's source."""
    tree = ast.parse(source)
    funcs = _functions(tree)
    sites = {}

    def builders():
        names = set()
        for fn in funcs:
            for node in ast.walk(fn):
                if isinstance(node, ast.Return) and node.value is not None and _head_literal(node.value):
                    names.add(fn.name)
        return names

    built = builders()
    owner_of = {}
    for fn in funcs:
        for node in ast.walk(fn):
            owner_of.setdefault(id(node), fn.name)
    for node in ast.walk(tree):
        why = ""
        if isinstance(node, ast.Import) and any(a.name.split(".")[0].lower() == "tkinter" for a in node.names):
            why = "imports tkinter"
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0].lower() == "tkinter":
            why = "imports from tkinter"
        elif isinstance(node, (ast.Name, ast.Attribute)) and _name_of(node) in ("filedialog", "messagebox"):
            why = "uses " + _name_of(node)
        elif isinstance(node, ast.Call):
            called = _name_of(node.func)
            base = node.func.value.id if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) else ""
            if isinstance(node.func, ast.Name) and called == "input":
                why = "calls input("
            elif called == "startfile":
                why = "calls startfile"
            elif base == "webbrowser":
                why = "calls webbrowser." + called
            elif called in _STARTERS and node.args:
                first = node.args[0]
                if _head_literal(first):
                    why = "starts " + _head_literal(first)
                elif isinstance(first, ast.Call) and _name_of(first.func) in built:
                    why = "starts what %s builds" % _name_of(first.func)
            if not why:
                program = _process_program(node)
                if program is not None and not _literal_program(program):
                    why = RUNTIME_PROGRAM
        if isinstance(node, ast.Return) and node.value is not None and _head_literal(node.value):
            why = "builds a %s command" % _head_literal(node.value)
        if why:
            sites.setdefault(owner_of.get(id(node), "<module>"), []).append(why)
    return sites, funcs


def _calls_guard(fn):
    return any(isinstance(n, ast.Call) and _name_of(n.func) == "from_this_pc" for n in ast.walk(fn))


def guarded(name, funcs, seen=None):
    """True when *name* calls from_this_pc, or every same-module caller is guarded."""
    seen = set() if seen is None else seen
    if name in seen:
        return False
    seen.add(name)
    by_name = {fn.name: fn for fn in funcs}
    if name in by_name and _calls_guard(by_name[name]):
        return True
    callers = [fn.name for fn in funcs if fn.name != name and any(
        isinstance(n, ast.Call) and _name_of(n.func) == name for n in ast.walk(fn))]
    return bool(callers) and all(guarded(c, funcs, seen) for c in callers)


def _sweep():
    found, unguarded = {}, []
    for path in sorted(SWEEP_ROOT.rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if rel.startswith("server/engine/"):
            continue
        sites, funcs = screen_sites(path.read_text(encoding="utf-8"))
        for name, why in sites.items():
            found[(rel, name)] = why
            if (rel, name) not in NOT_SCREEN and not guarded(name, funcs):
                unguarded.append((rel, name))
    return found, unguarded


def test_no_unguarded_screen_route():
    found, unguarded = _sweep()
    print("sweep hits:", json.dumps({"%s:%s" % k: v for k, v in sorted(found.items())}, indent=1))
    assert not PINNED & set(NOT_SCREEN), "a site is either a screen site or not"
    # a NOT_SCREEN row covers only a run-time program; a literal opener in the
    # same function makes it a screen site again
    loud = {k for k in NOT_SCREEN if k in found and found[k] != [RUNTIME_PROGRAM] * len(found[k])}
    assert loud == set(), "a NOT_SCREEN function also opens a window: %s" % loud
    assert set(found) - PINNED - set(NOT_SCREEN) == set(), \
        "a new screen site, or a program named at run time -- guard it with from_this_pc " \
        "and pin it, or add a NOT_SCREEN row saying why it never draws on the PC's screen"
    assert (PINNED | set(NOT_SCREEN)) - set(found) == set(), "a pinned site is gone -- unpin it"
    assert unguarded == [], "screen sites with no from_this_pc on their path: %s" % unguarded
    # nothing outside its own module reaches the persona launcher around the guard
    for path in SWEEP_ROOT.rglob("*.py"):
        if path.name != "persona.py" and "/server/engine/" not in path.as_posix():
            text = path.read_text(encoding="utf-8")
            assert "reveal_command(" not in text and "persona._launch" not in text, path


def test_sweep_catches_a_new_screen_call():
    # the detector itself, both ways: each kind of site is found, and a guard clears it
    source = (
        "import subprocess, os, webbrowser\n"
        "def a(p):\n    subprocess.Popen(['explorer', p])\n"
        "def b():\n    import tkinter\n"
        "def c():\n    from tkinter import messagebox\n"
        "def d():\n    return input('x')\n"
        "def e(p):\n    os.startfile(p)\n"
        "def f(u):\n    webbrowser.open(u)\n"
        "def g(p):\n    return f'explorer /select,{p}'\n"
        "def h(p):\n    subprocess.run(g(p))\n"
        "def i(p):\n    subprocess.Popen(['git', 'status'])\n"
        "def j(handler, p):\n    if not from_this_pc(handler):\n        return\n    k(p)\n"
        "def k(p):\n    subprocess.call(['xdg-open', p])\n"
    )
    sites, funcs = screen_sites(source)
    assert set(sites) == {"a", "b", "c", "d", "e", "f", "g", "h", "k"}
    assert not guarded("a", funcs) and not guarded("h", funcs)
    assert guarded("k", funcs) and guarded("j", funcs)


def test_sweep_catches_a_variable_program_launch():
    # fix round 4: a process start whose program is not written as a literal
    # (`[cli_path, "login"]`) may open anything, so it is a site the census must
    # rule on; a literal program that is not an opener stays out
    source = (
        "import asyncio, os, subprocess, sys\n"
        "from subprocess import Popen\n"
        "def a(cli):\n    subprocess.Popen([cli, 'login'])\n"
        "def b(cmd):\n    subprocess.run(cmd, check=False)\n"
        "def c():\n    subprocess.run([sys.executable, '-V'])\n"
        "def d(p):\n    Popen(args=[p])\n"
        "def e(p):\n    os.system(p)\n"
        "async def f(p):\n    await asyncio.create_subprocess_exec(p, 'x')\n"
        "def g(p):\n    os.spawnv(os.P_NOWAIT, p, [p])\n"
        "def h(name):\n    subprocess.call(f'{name} --help')\n"
        "def i():\n    subprocess.Popen(['git', 'status'])\n"
        "def j():\n    asyncio.run(main())\n"
        "def k(t):\n    t.run(go)\n"
    )
    sites, _funcs = screen_sites(source)
    assert set(sites) == {"a", "b", "c", "d", "e", "f", "g", "h"}
    assert all(why == [RUNTIME_PROGRAM] for why in sites.values()), sites


# ---------------------------------------------------------------------------
# fix round 1 -- the explorer-like sheet's server side, and the reviews (CQ 1-5)
# ---------------------------------------------------------------------------

def test_list_shows_files_after_folders_with_dates(tree):
    status, body = _folders(str(tree))
    assert status == 200
    assert [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]
    assert [f["name"] for f in body["files"]] == ["notes.txt"]
    assert body["files_truncated"] is False
    assert all(isinstance(r["modified"], float) for r in body["folders"] + body["files"])


def test_list_sorts_by_date_modified_newest_first(tree):
    now = time.time()
    for age, name in ((300, "Alpha"), (100, "beta"), (200, "gamma")):
        os.utime(tree / name, (now - age, now - age))
    body = _folders(str(tree))[1]
    assert [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]
    h = FakeHandler(PHONE, path="/api/project/folders")
    misc.handle_get(h, "/api/project/folders", {"path": [str(tree)], "sort": ["modified"]})
    assert [f["name"] for f in h.json()["folders"]] == ["beta", "gamma", "Alpha"]


def test_files_fill_the_room_the_folders_leave(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    for index in range(3):
        (tmp_path / ("d%d" % index)).mkdir()
    for index in range(4):
        (tmp_path / ("f%d.txt" % index)).write_text("x", encoding="utf-8")
    body = pf.list_folders(str(tmp_path), False, "", remote=True, cap=5)
    assert len(body["folders"]) == 3 and body["truncated"] is False
    assert [f["name"] for f in body["files"]] == ["f0.txt", "f1.txt"] and body["files_truncated"] is True


def test_link_anywhere_in_path_to_a_share_refused_for_remote(tree, switched, monkeypatch):
    # CQ 3: C:\link\sub where link leads to a share -- the WHOLE path is resolved
    inside = str(tree / "beta")
    monkeypatch.setattr(fl, "_realpath", lambda p: "\\\\host\\share\\beta" if os.path.normcase(p) == os.path.normcase(inside) else p)
    assert _folders(inside) == (400, {"status": "error", "message": NETWORK})
    assert _open({"path": inside}) == (400, {"status": "error", "message": NETWORK})
    assert switched == []
    # at the PC the person's own link is theirs to follow
    assert _folders(inside, peer=PC)[0] == 200
    # a long local path the resolver writes as \\?\C:\... is not a network folder
    monkeypatch.setattr(fl, "_realpath", lambda p: "\\\\?\\" + p)
    assert _folders(inside)[0] == 200


@pytest.mark.skipif(not WIN, reason="drive letters are Windows'")
def test_slow_drive_is_not_responding_never_a_504(monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    system = os.environ.get("SystemDrive", "C:").upper() + "\\"
    monkeypatch.setattr(fl, "_list_drive_roots", lambda: [system, "Y:\\"])
    monkeypatch.setattr(fl, "_drive_type", lambda root: 3)
    real = fl._probe_drive

    def probe(root):
        if root == "Y:\\":
            time.sleep(0.8)
        return real(root) if root == system else (True, "")
    monkeypatch.setattr(fl, "_probe_drive", probe)
    monkeypatch.setattr(fl, "LIST_LIMIT_S", 0.3)
    started = time.monotonic()
    status, body = _folders("")
    assert time.monotonic() - started < 0.7
    assert status == 200
    states = {r["name"]: r["state"] for r in body["folders"]}
    assert states == {system: "ok", "Y:\\": "not-responding"}


@pytest.mark.skipif(not WIN, reason="drive letters are Windows'")
def test_drive_not_ready_marked_and_answers_503(monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    free = next(c for c in "QRSTUVWXYZ" if not os.path.isdir(c + ":\\"))
    system = os.environ.get("SystemDrive", "C:").upper() + "\\"
    monkeypatch.setattr(fl, "_list_drive_roots", lambda: [system, free + ":\\"])
    monkeypatch.setattr(fl, "_drive_type", lambda root: 5)      # an empty DVD drive
    body = _folders("")[1]
    assert {r["name"]: r["state"] for r in body["folders"]}[free + ":\\"] == "not-ready"
    assert _folders(free + ":\\") == (503, {"status": "error", "message": pf.NOT_READY})
    assert _folders(free + ":\\x") == (503, {"status": "error", "message": pf.NOT_READY})


def test_a_stuck_drive_holds_one_thread_not_one_per_request(tree, monkeypatch):
    # CQ 4: typing in search on a dead drive must not pile threads on it
    gate = __import__("threading").Event()
    real = fl._scandir

    def stuck(path):
        gate.wait(5)
        return real(path)
    monkeypatch.setattr(fl, "_scandir", stuck)
    monkeypatch.setattr(fl, "LIST_LIMIT_S", 0.15)
    key = fl.drive_key(str(tree))
    try:
        for _ in range(4):
            assert _folders(str(tree))[0] == 504
        alive = [t for t in __import__("threading").enumerate() if t.name == "folder-sheet " + key]
        assert len(alive) == 1, alive
    finally:
        gate.set()
    for t in __import__("threading").enumerate():
        if t.name == "folder-sheet " + key:
            t.join(5)
    monkeypatch.setattr(fl, "LIST_LIMIT_S", 3.0)
    assert _folders(str(tree))[0] == 200       # the drive answers again once it is free


def test_finished_drive_threads_are_not_kept():
    # CQ 4 (round 4): every distinct share or prefix the phone sends added one
    # dead Thread to _held for good; a finished thread now leaves no entry
    keys = ["\\\\pf-host%d\\share" % i for i in range(20)]
    assert fl.run_keyed([(k, lambda: 1) for k in keys], 2.0) == [("ok", 1)] * 20
    assert [k for k in keys if k in fl._held] == []
    for i in range(5):                       # through the route: refused, nothing kept
        status, _body = _folders("\\\\pf-route%d\\share" % i)
        assert status == 400
    assert [k for k in fl._held if "pf-route" in k] == []


def test_busy_drive_is_waited_for_not_called_not_responding(monkeypatch):
    # Fix round 2: the sheet asks for its recent projects and its drives at once,
    # so two requests can wait on one drive. When the thread one was waiting for
    # hands the drive to another request's thread, the waiter must keep waiting
    # inside its limit -- a healthy drive is never "Not responding" (a gone recent
    # project read "Not responding" instead of "Not found" in the browser run).
    threading = __import__("threading")
    monkeypatch.setattr(fl, "_held", {})
    key = "Q:"
    second = threading.Thread(target=time.sleep, args=(0.3,), name="folder-sheet " + key, daemon=True)

    def first_work():
        time.sleep(0.2)
        with fl._held_lock:          # another request takes the drive as this one ends
            fl._held[key] = second
            second.start()
    first = threading.Thread(target=first_work, name="folder-sheet " + key, daemon=True)
    fl._held[key] = first
    first.start()
    answers = fl.run_keyed([(key, lambda: "answered")], 2.0)
    first.join(2)
    second.join(2)
    assert answers == [("ok", "answered")]


def test_recent_slow_entry_not_responding_and_network_untouched(tmp_path, monkeypatch):
    # CQ 5: one sleeping share never holds the Recent list
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    here, gone = tmp_path / "here", tmp_path / "gone"
    here.mkdir()
    slow = "Y:\\sleepy" if WIN else "/sleepy-mount/x"
    entries = [{"path": str(here)}, {"path": str(gone)}, {"path": slow}, {"path": "\\\\nas\\share"}]
    (tmp_path / "last_opened.json").write_text(json.dumps({"recent_projects": entries}), encoding="utf-8")
    touched = []
    real = fl._isdir

    def isdir(p):
        touched.append(p)
        if p == slow:
            time.sleep(0.8)
        return real(p)
    monkeypatch.setattr(fl, "_isdir", isdir)
    monkeypatch.setattr(fl, "LIST_LIMIT_S", 0.3)
    started = time.monotonic()
    h = FakeHandler(PHONE)
    misc.handle_get(h, "/api/project/recent", {})
    assert time.monotonic() - started < 0.7
    got = {e["path"]: (e["exists"], e["state"]) for e in h.json()["recent_projects"]}
    assert got[str(here)] == (True, "ok") and got[str(gone)] == (False, "gone")
    assert got[slow] == (None, "not-responding")
    assert got["\\\\nas\\share"] == (None, "network")
    assert "\\\\nas\\share" not in touched


def test_top_level_carries_quick_access_places(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "get_active_project_root", lambda: "")
    made = {}
    for name in ("Desktop", "Documents"):
        (tmp_path / name).mkdir()
        made[name] = str(tmp_path / name)
    ids = dict(fl._KNOWN)
    monkeypatch.setattr(fl, "_known_folder", lambda guid: {ids["Desktop"]: made["Desktop"],
                                                           ids["Documents"]: "\\\\nas\\docs",
                                                           ids["Downloads"]: str(tmp_path / "nope")}[guid])
    touched = []
    real = fl._isdir

    def isdir(p):
        touched.append(p)
        return False if str(p).startswith("\\\\") else real(p)    # no real share is dialled
    monkeypatch.setattr(fl, "_isdir", isdir)
    body = _folders("")[1]
    assert not any(str(p).startswith("\\\\") for p in touched)    # remote: the share is never touched
    assert [(p["name"], p["path"]) for p in body["places"]] == [("Desktop", made["Desktop"])]
    at_pc = _folders("", peer=PC)[1]["places"]
    assert [p["name"] for p in at_pc] == ["Desktop"]      # the share is gone at the PC too: it does not exist
    status, inner = _folders(made["Desktop"])
    assert status == 200 and inner["places"] == []


def _mkdir(body, peer=PHONE):
    h = FakeHandler(peer, path="/api/project/mkdir", body=body)
    assert misc.handle_post(h, "/api/project/mkdir") is True
    return h.status, h.json()


def test_mkdir_makes_the_folder(tree):
    status, body = _mkdir({"parent": str(tree), "name": "  New project  "})
    assert (status, body["status"], body["name"]) == (200, "success", "New project")
    assert (tree / "New project").is_dir() and body["path"] == str(tree / "New project")


def test_mkdir_refuses_bad_names(tree):
    for name in ("", "   ", ".", "..", "a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b",
                 "ends.", "tab\there", 7, None):
        assert _mkdir({"parent": str(tree), "name": name}) == (400, {"status": "error", "message": fl.BAD_NAME}), name
    for name in ("CON", "nul", "com1", "LPT9.txt", "Aux .md"):
        assert _mkdir({"parent": str(tree), "name": name}) == (400, {"status": "error", "message": fl.RESERVED_NAME}), name
    assert _mkdir({"parent": str(tree), "name": "x" * 256}) == (400, {"status": "error", "message": fl.LONG_NAME})
    assert sorted(p.name for p in tree.iterdir()) == ["Alpha", "beta", "gamma", "notes.txt"]


def test_mkdir_taken_name_409(tree):
    for name in ("beta", "BETA" if WIN else "beta", "notes.txt"):
        assert _mkdir({"parent": str(tree), "name": name}) == (409, {"status": "error", "message": fl.NAME_TAKEN}), name


def test_mkdir_parent_follows_the_open_rules(tree, monkeypatch):
    assert _mkdir({"parent": "\\\\host\\share", "name": "x"}) == (400, {"status": "error", "message": NETWORK})
    assert _mkdir({"parent": "pick", "name": "x"}) == (400, {"status": "error", "message": NOT_FULL})
    assert _mkdir({"parent": str(tree / "nope"), "name": "x"}) == (404, {"status": "error", "message": GONE})
    assert _mkdir({"parent": str(tree / "notes.txt"), "name": "x"}) == (400, {"status": "error", "message": NOT_FOLDER})
    h = FakeHandler(PHONE, path="/api/project/mkdir", raw=b"{torn")
    misc.handle_post(h, "/api/project/mkdir")
    assert h.status == 400

    def denied(_p):
        raise PermissionError("no")
    monkeypatch.setattr(fl, "_mkdir", denied)
    assert _mkdir({"parent": str(tree), "name": "x"}) == (403, {"status": "error", "message": fl.NO_MAKE})


def test_mkdir_route_is_person_only():
    from server.engine_rebuild.confinement import person_only_routes as por
    assert por.person_only_route_for("/api/project/mkdir") is not None


def _write(root, stamp=None, name="saved.txt"):
    from server.routes import files
    headers = {}
    if stamp is not None:
        headers["X-HR-Project-Root"] = __import__("urllib.parse").parse.quote(stamp)
    h = FakeHandler(PC, path="/api/files/write", body={"filename": name, "content": "hi"}, headers=headers)
    assert files.handle_post(h, "/api/files/write") is True
    return h


def test_save_from_a_page_opened_under_another_project_is_refused(tmp_path, monkeypatch):
    # CQ 1: the phone switched the project; the PC's old tab must not write into the new one
    old, new = tmp_path / "old", tmp_path / "new ñ"
    old.mkdir()
    new.mkdir()
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(new))
    from server.pathguard import is_within
    monkeypatch.setattr(state, "is_safe_path", lambda root, p: is_within(root, p))
    from server.core.locks import FileLockManager
    monkeypatch.setattr(state, "file_lock_manager", FileLockManager, raising=False)
    monkeypatch.setattr(state, "memory_available", False, raising=False)
    h = _write(new, stamp=str(old))
    assert h.status == 409
    assert h.json() == {"status": "error", "code": "project-changed", "error": pf.PROJECT_CHANGED,
                        "message": pf.PROJECT_CHANGED}
    assert not (new / "saved.txt").exists()
    # the page opened under the open project saves (the stamp is percent-decoded, case and slashes aside)
    h = _write(new, stamp=str(new).upper() if WIN else str(new))
    assert h.status == 200 and (new / "saved.txt").read_text(encoding="utf-8") == "hi"
    # an older page without the stamp saves as before
    assert _write(new, name="legacy.txt").status == 200


# ---------------------------------------------------------------------------
# fix round 3: fail closed on an unknown drive type; every page write is stamped
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not WIN, reason="drive types are Windows'")
def test_unknown_drive_type_is_a_network_folder_for_another_device(monkeypatch):
    # CQ 3 (round 3): _drive_type throwing must not let a remote path through
    def broken(root):
        raise OSError("GetDriveTypeW failed")
    monkeypatch.setattr(fl, "_drive_type", broken)
    system = os.environ.get("SystemDrive", "C:").upper() + "\\"
    assert _folders(system) == (400, {"status": "error", "message": NETWORK})
    status, _body = _folders(system, peer=PC)       # at the PC the rule does not apply
    assert status == 200


import re  # noqa: E402

_JS = REPO / "js"
# A call whose first argument is a file-route literal: the callee is a name, or
# the house shape ``(window.hrProjectFetch || fetch)``.
_FILE_CALL = re.compile(r"""(\(\s*window\.hrProjectFetch\s*\|\|\s*fetch\s*\)|[\w.$]+)\s*\(\s*['"`](?:/api|\$\{API_BASE\})/files/([\w-]+)""")
_FILE_LITERAL = re.compile(r"""['"`](?:/api|\$\{API_BASE\})/files/([\w-]+)""")


def _post_file_routes():
    """Every POST route under /api/files/, derived from the server's handle_post
    functions -- the routes refused_stale_write guards."""
    verbs = set()
    for name in ("files.py", "files_explorer.py"):
        tree = ast.parse((REPO / "server" / "routes" / name).read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name == "handle_post":
                for node in ast.walk(fn):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                            and node.value.startswith("/api/files/"):
                        verbs.add(node.value[len("/api/files/"):])
    return verbs


def _stamped_wrapper(text, callee):
    """A same-file helper (``function _call(url, init) {...}``) that sends through hrProjectFetch."""
    m = re.search(r"function\s+%s\s*\([^)]*\)\s*\{(.*?)\n\}" % re.escape(callee), text, re.S)
    return bool(m and "hrProjectFetch" in m.group(1))


def _unstamped_file_writes(sources):
    verbs = _post_file_routes()
    bad, seen = [], 0
    for rel, text in sources:
        calls = {}
        for m in _FILE_CALL.finditer(text):
            calls[m.start(2) - len("/api/files/")] = (m.group(1), m.group(2))
        for m in _FILE_LITERAL.finditer(text):
            verb = m.group(1)
            if verb not in verbs:
                continue
            seen += 1
            line = text.count("\n", 0, m.start()) + 1
            callee = None
            for start, (who, v) in calls.items():
                if v == verb and abs(start - m.start()) <= len("${API_BASE}") + 2:
                    callee = who
            if callee is None:
                bad.append("%s:%d %s is not the first argument of a call" % (rel, line, verb))
            elif "hrProjectFetch" not in callee and not _stamped_wrapper(text, callee):
                bad.append("%s:%d %s goes through %s, not hrProjectFetch" % (rel, line, verb, callee))
    return bad, seen


def _js_sources():
    for path in sorted(_JS.rglob("*.js")):
        if path.name.endswith(".min.js"):
            continue
        yield path.relative_to(REPO).as_posix(), path.read_text(encoding="utf-8", errors="replace")


def test_every_page_file_write_goes_through_hrprojectfetch():
    # CQ 4 (round 3): a page opened under another project must never write into
    # this one, so every POST to /api/files/* carries the page's root.
    verbs = _post_file_routes()
    assert {"write", "apply", "patch", "create", "rename", "delete", "copy", "reveal"} <= verbs, verbs
    bad, seen = _unstamped_file_writes(_js_sources())
    assert seen >= 10, seen             # the scan reads the real callers, not nothing
    assert bad == [], "\n".join(bad)


def test_the_file_write_scan_catches_a_plain_fetch():
    plain = ("x.js", "async function s(){ await fetch('/api/files/write', {method:'POST'}); }")
    templ = ("y.js", "const r = await fetch(`${API_BASE}/files/rename`, {});")
    loose = ("z.js", "const url = '/api/files/delete'; fetch(url);")
    good = ("w.js", "await (window.hrProjectFetch || fetch)('/api/files/write', {});\n"
                    "async function _call(url, init) {\n  return (window.hrProjectFetch || fetch)(url, init);\n}\n"
                    "_call('/api/files/delete', {}); fetch('/api/files/read?path=x');")
    assert len(_unstamped_file_writes([plain])[0]) == 1
    assert len(_unstamped_file_writes([templ])[0]) == 1
    assert len(_unstamped_file_writes([loose])[0]) == 1
    assert _unstamped_file_writes([good]) == ([], 2)


# --- fix round 5 (CQ 3): a link to a share is read as text, never followed ---

SHARE = r"\\nas\share\x"


class _LinkEntry:
    """A directory link in a listing whose target (by its text) is a share.
    Following it -- is_dir() or stat() through the link -- is a test failure."""

    def __init__(self, folder, name, followed):
        self.name = name
        self.path = os.path.join(str(folder), name)
        self._followed = followed

    def is_symlink(self):
        return True

    def is_junction(self):
        return False

    def is_dir(self, follow_symlinks=True):
        if follow_symlinks:
            self._followed.append(("is_dir", self.path))
        return not follow_symlinks and False

    def stat(self, follow_symlinks=True):
        if follow_symlinks:
            self._followed.append(("stat", self.path))
            raise OSError("would wait on the share")
        return types.SimpleNamespace(st_file_attributes=0x10, st_mtime=0.0, st_mode=0o120777)


def _listing_with_share_link(tree, monkeypatch):
    real = fl._scandir
    followed = []

    class _Wrap:
        def __init__(self, path):
            self._it = real(path)

        def __enter__(self):
            return iter(list(self._it) + [_LinkEntry(tree, "nas-link", followed)])

        def __exit__(self, *a):
            self._it.close()
    monkeypatch.setattr(fl, "_scandir", _Wrap)
    link = os.path.join(str(tree), "nas-link")
    monkeypatch.setattr(fl, "_islink", lambda p: os.path.normcase(os.path.normpath(p)) == os.path.normcase(link))
    monkeypatch.setattr(fl, "_readlink", lambda p: SHARE)
    return followed


def test_share_link_in_listing_skipped_for_remote_and_never_followed(tree, monkeypatch):
    followed = _listing_with_share_link(tree, monkeypatch)
    status, body = _folders(str(tree))
    assert status == 200
    assert [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]
    assert followed == []


def test_share_link_in_listing_at_pc_is_a_network_link_row_never_followed(tree, monkeypatch):
    followed = _listing_with_share_link(tree, monkeypatch)
    status, body = _folders(str(tree), peer=PC)
    assert status == 200
    rows = {f["name"]: f for f in body["folders"]}
    assert rows["nas-link"]["link"] is True and rows["nas-link"]["network"] is True
    assert rows["nas-link"]["modified"] is None
    assert followed == []


def test_link_text_reads_device_and_relative_spellings(tmp_path, monkeypatch):
    here = str(tmp_path / "l")
    monkeypatch.setattr(fl, "_islink", lambda p: True)
    for text, want in ((r"\\?\UNC\nas\share", r"\\nas\share"), (r"\??\UNC\nas\s", r"\\nas\s"),
                       (r"\\?\C:\work", r"C:\work"), (r"\??\C:\work", r"C:\work")):
        monkeypatch.setattr(fl, "_readlink", lambda p, t=text: t)
        assert fl._link_text(here) == want
    monkeypatch.setattr(fl, "_readlink", lambda p: "sub")
    assert fl._link_text(here) == os.path.join(str(tmp_path), "sub")
    monkeypatch.setattr(fl, "_readlink", lambda p: (_ for _ in ()).throw(OSError("not a link")))
    assert fl._link_text(here) is None
    monkeypatch.setattr(fl, "_islink", lambda p: False)
    assert fl._link_text(here) is None


def test_remote_path_through_a_share_link_refused_without_resolving(tree, switched, monkeypatch):
    inside = os.path.join(str(tree), "beta", "deeper")
    os.makedirs(inside)
    link = os.path.join(str(tree), "beta")
    monkeypatch.setattr(fl, "_islink", lambda p: os.path.normcase(os.path.normpath(p)) == os.path.normcase(link))
    monkeypatch.setattr(fl, "_readlink", lambda p: SHARE)

    def no_resolve(p):
        raise AssertionError("resolved through a share link: " + p)
    monkeypatch.setattr(fl, "_realpath", no_resolve)
    assert _folders(inside) == (400, {"status": "error", "message": NETWORK})
    assert _open({"path": inside}) == (400, {"status": "error", "message": NETWORK})
    assert switched == []


def test_recent_project_behind_a_share_link(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    proj = tmp_path / "proj"
    proj.mkdir()
    (tmp_path / "last_opened.json").write_text(json.dumps({"recent_projects": [{"path": str(proj)}]}),
                                               encoding="utf-8")
    monkeypatch.setattr(fl, "_islink", lambda p: os.path.normcase(os.path.normpath(p)) == os.path.normcase(str(proj)))
    monkeypatch.setattr(fl, "_readlink", lambda p: SHARE)
    touched, keys = [], []
    monkeypatch.setattr(fl, "_isdir", lambda p: touched.append(p) or True)
    real_run = fl.run_keyed

    def run_keyed(jobs, limit_s):
        keys.extend(k for k, _w in jobs)
        return real_run(jobs, limit_s)
    monkeypatch.setattr(fl, "run_keyed", run_keyed)
    h = FakeHandler(PHONE)
    misc.handle_get(h, "/api/project/recent", {})
    assert [(e["exists"], e["state"]) for e in h.json()["recent_projects"]] == [(None, "network")]
    assert touched == []
    # at the PC it is probed, but on the share's own slot -- never the local drive's
    del keys[:]
    h = FakeHandler(PC)
    misc.handle_get(h, "/api/project/recent", {})
    assert [(e["exists"], e["state"]) for e in h.json()["recent_projects"]] == [(True, "ok")]
    assert touched == [str(proj)]
    assert keys == [fl.drive_key(str(proj)), fl.drive_key(SHARE)]
    assert fl.drive_key(SHARE) != fl.drive_key(str(proj))


# --- fold round (CQ 3, CQ 4 of run 6) ---

def test_listing_through_a_share_link_at_pc_runs_in_the_shares_slot(tree, monkeypatch):
    # CQ 3: a sleeping share must hold its own slot, never the local drive's
    inside = os.path.join(str(tree), "beta", "deeper")
    os.makedirs(inside)
    link = os.path.join(str(tree), "beta")
    monkeypatch.setattr(fl, "_islink", lambda p: os.path.normcase(os.path.normpath(p)) == os.path.normcase(link))
    monkeypatch.setattr(fl, "_readlink", lambda p: SHARE)
    keys = []
    real_run = fl.run_keyed

    def run_keyed(jobs, limit_s):
        keys.extend(k for k, _w in jobs)
        return real_run(jobs, limit_s)
    monkeypatch.setattr(fl, "run_keyed", run_keyed)
    status, body = _folders(inside, peer=PC)
    assert status == 200 and body["path"] == os.path.normpath(inside)
    assert keys[-1] == fl.drive_key(SHARE) != fl.drive_key(inside)
    # a plain folder at the PC stays in its own drive's slot
    del keys[:]
    assert _folders(str(tree), peer=PC)[0] == 200
    assert keys and set(keys) == {fl.drive_key(str(tree))}


def _chain(monkeypatch, links):
    """``links``: {link path: its own text}; every other path is not a link."""
    norm = {os.path.normcase(os.path.normpath(k)): v for k, v in links.items()}
    monkeypatch.setattr(fl, "_islink", lambda p: os.path.normcase(os.path.normpath(p)) in norm)
    monkeypatch.setattr(fl, "_readlink", lambda p: norm[os.path.normcase(os.path.normpath(p))])


def test_link_to_a_link_to_a_share_is_read_link_by_link(tree, switched, monkeypatch):
    # CQ 4: a local link to a second local link to a share is caught from the links' text
    hop1, hop2 = os.path.join(str(tree), "beta"), os.path.join(str(tree), "gamma")
    _chain(monkeypatch, {hop1: hop2, hop2: SHARE})
    assert fl.network_link_target(os.path.join(hop1, "deeper")) == SHARE

    def no_resolve(p):
        raise AssertionError("resolved through a share link: " + p)
    monkeypatch.setattr(fl, "_realpath", no_resolve)
    assert _folders(os.path.join(hop1, "deeper")) == (400, {"status": "error", "message": NETWORK})
    assert switched == []


def test_listing_skips_a_link_to_a_link_to_a_share_for_remote_and_never_follows(tree, monkeypatch):
    followed = _listing_with_share_link(tree, monkeypatch)
    link, hop2 = os.path.join(str(tree), "nas-link"), os.path.join(str(tree), "hop2")
    _chain(monkeypatch, {link: hop2, hop2: SHARE})
    status, body = _folders(str(tree))
    assert status == 200 and [f["name"] for f in body["folders"]] == ["Alpha", "beta", "gamma"]
    status, body = _folders(str(tree), peer=PC)
    rows = {f["name"]: f for f in body["folders"]}
    assert rows["nas-link"]["network"] is True and rows["nas-link"]["modified"] is None
    assert followed == []


def test_link_chain_past_eight_is_never_followed_and_a_loop_ends(tree, monkeypatch):
    hops = [os.path.join(str(tree), "hop%d" % i) for i in range(10)]
    _chain(monkeypatch, {hops[i]: hops[i + 1] for i in range(9)})
    # nine local links deep: in doubt, never followed (the limit fails closed)
    assert fl.network_link_target(os.path.join(hops[0], "x")) is not None
    # eight deep is read to its end: a local folder, not a network place
    _chain(monkeypatch, {hops[i]: hops[i + 1] for i in range(8)})
    assert fl.network_link_target(os.path.join(hops[0], "x")) is None
    # a link that leads back to itself never reaches a share: no answer, no hang
    loop = os.path.join(str(tree), "loop")
    _chain(monkeypatch, {loop: loop})
    assert fl.network_link_target(os.path.join(loop, "x")) is None
