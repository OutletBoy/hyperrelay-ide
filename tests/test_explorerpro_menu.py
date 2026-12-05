"""explorerpro-1 -- the explorer's right-click menu, naming in place, and a
delete that goes to the Recycle Bin or asks first.

Plan:     docs/PLANS/ide-phone/2026-09-23-explorerpro-the-file-explorer-works-like-a-real-ides.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-explorerpro-1-implement.md
D0 table: docs/superpowers/handbacks/2026-09-23-explorerpro-1/d0-table.md

Two halves, both polarities throughout.

SERVER HALF -- the real route handlers driven with a fake request object, the
real Windows shell call, on files under pytest's ``tmp_path`` only:
  * the path handed to SHFileOperationW is full, unprefixed, double-NUL ended;
  * a delete the Recycle Bin cannot take ASKS (409) and deletes nothing;
  * a reply never says "recycled" unless the bin really holds the item;
  * permanent delete, junction targets kept, a file held open is kept;
  * rename / create never overwrite; paste-copy names the copy like VS Code.

BROWSER HALF -- a real Chromium against the real server (ephemeral port, never
8080) on a throwaway project in the temp dir. Right-clicks are real right
clicks, keys are real keys, the menu items and modal buttons are clicked.

DISCLOSED SUBSTITUTIONS (browser-driving craft, section 3):
  * window.showToast is wrapped to RECORD its message while still calling
    through, so a toast that fades is read, not raced;
  * the clipboard is READ with navigator.clipboard.readText after Copy Path;
  * one server launch patches ``server.recycle_bin.recycle_policy`` to answer
    "the bin can take it" while a flag file exists. It is the ONLY way to
    show the Recycle Bin wording on a PC whose bin is turned off (this one:
    C: has NukeOnDelete=1, see the D0 table). Everything below the policy
    answer -- the shell call, the check that the bin really grew, the page --
    is the real code. With the flag absent the server answers from the
    machine's own settings.

This machine's Recycle Bin decides which tests can run: the restore tests
need a drive whose bin is ON and are skipped (with the reason printed) where
it is off.

Run: py -m pytest tests/test_explorerpro_menu.py -v
Evidence: set HR_EXPLORERPRO_EVIDENCE to a folder to keep the screenshots.
"""
import ast
import glob
import io
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

from server import file_context  # noqa: E402
try:
    from server import recycle_bin  # noqa: E402
except ImportError:  # before the build: the tests that need it FAIL, none skip
    recycle_bin = None
from server.routes import files as files_mod  # noqa: E402
from server.routes.shared_state import state  # noqa: E402

WINDOWS = sys.platform == "win32"
EVIDENCE = os.environ.get("HR_EXPLORERPRO_EVIDENCE")
needs_windows = pytest.mark.skipif(not WINDOWS, reason="the Recycle Bin call is Windows-only")
BS = "\\"
LONG_PREFIX = BS + BS + "?" + BS


# ============================================================ the world

def _make_junction(link, target):
    if not WINDOWS:
        os.symlink(target, link, target_is_directory=True)
        return None
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isdir(link):
        return "mklink /J refused: rc=%s %s %s" % (r.returncode, r.stdout.strip(), r.stderr.strip())
    return None


class World:
    def __init__(self, base):
        self.base = base
        self.root = base / "proj"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "sub" / "file.txt").write_text("inside-content", encoding="utf-8")
        (self.root / "inside.txt").write_text("inside-top", encoding="utf-8")
        (self.root / "a.txt").write_text("AAA", encoding="utf-8")
        (self.root / "b.txt").write_text("BBB", encoding="utf-8")
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("OUTSIDE-SECRET", encoding="utf-8")
        self.sibling = base / "proj-old"
        self.sibling.mkdir()
        (self.sibling / "secret.txt").write_text("SIBLING-SECRET", encoding="utf-8")

    def secret_intact(self):
        return (self.outside / "secret.txt").read_text(encoding="utf-8") == "OUTSIDE-SECRET"


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    root = str(w.root)
    monkeypatch.setattr(state, "get_active_project_root", lambda: root, raising=False)
    monkeypatch.setattr(state, "project_root", root, raising=False)
    monkeypatch.setattr(state, "is_safe_path", file_context.is_safe_path, raising=False)
    # Record every path handed to the shell, and call through to the real call.
    calls = []
    real = recycle_bin._shell_delete

    def recording(path, recycle):
        calls.append((path, recycle))
        return real(path, recycle)

    monkeypatch.setattr(recycle_bin, "_shell_delete", recording)
    w.calls = calls
    return w


def force_policy(monkeypatch, can, reason="forced by the test"):
    monkeypatch.setattr(recycle_bin, "recycle_policy",
                        lambda path, size_bytes=None: (can, "" if can else reason))


class FakeHandler:
    def __init__(self, body=None, path="/"):
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None
        self.path = path

    def send_response(self, status):
        self.status = status

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def post(route, body):
    h = FakeHandler(body)
    assert files_mod.handle_post(h, route) is True, "route %s is not wired" % route
    return h.status, h.json()


def get(route, **query):
    h = FakeHandler(path=route)
    assert files_mod.handle_get(h, route, {k: [v] for k, v in query.items()}) is True, \
        "route %s is not wired" % route
    return h.status, h.json()


# ---- the Recycle Bin, read directly (test side; product uses its own check)

def _sid():
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "whoami.exe")
    out = subprocess.run([exe, "/user", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    return out.strip().split(",")[-1].strip('"')


def bin_entries_for(original):
    """($I, $R) pairs in this user's Recycle Bin whose original path is ``original``."""
    folder = os.path.join(os.path.splitdrive(str(original))[0] + os.sep, "$Recycle.Bin", _sid())
    # Positive control: a probe reading the wrong folder would answer "not in
    # the bin" for everything, which is also the answer a test may expect.
    assert os.path.isdir(folder), "no Recycle Bin folder for this user at %s" % folder
    found = []
    for info in glob.glob(os.path.join(folder, "$I*")):
        try:
            with open(info, "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        version = struct.unpack_from("<q", data, 0)[0]
        if version == 2:
            count = struct.unpack_from("<i", data, 24)[0]
            name = data[28:28 + 2 * count].decode("utf-16-le").rstrip("\0")
        else:
            name = data[24:24 + 520].decode("utf-16-le").split("\0")[0]
        if os.path.normcase(name) == os.path.normcase(str(original)):
            found.append((info, os.path.join(folder, "$R" + os.path.basename(info)[2:])))
    return found


def restore_from_bin(original):
    """Put a recycled item back where it was: the $R payload moves home and
    its $I record is removed -- the two things Explorer's Restore does."""
    entries = bin_entries_for(original)
    assert entries, "nothing in the Recycle Bin came from %s" % original
    info, payload = entries[-1]
    os.replace(payload, str(original))
    os.remove(info)


def purge_from_bin(original):
    for info, payload in bin_entries_for(original):
        if os.path.isdir(payload):
            shutil.rmtree(payload, ignore_errors=True)
        elif os.path.exists(payload):
            os.remove(payload)
        os.remove(info)


def this_pc_can_recycle(path):
    return WINDOWS and recycle_bin.recycle_policy(str(path))[0]


# ============================================================ the shell call

def test_shell_path_strips_the_long_path_prefix():
    assert recycle_bin.shell_path(LONG_PREFIX + r"C:\work\proj\a.txt") == r"C:\work\proj\a.txt"
    assert recycle_bin.shell_path(LONG_PREFIX + r"UNC\server\share\a.txt") == r"\\server\share\a.txt"


def test_shell_path_keeps_a_plain_full_path():
    assert recycle_bin.shell_path(r"C:\work\proj\sub\..\a.txt") == r"C:\work\proj\a.txt"


@pytest.mark.parametrize("bad", ["a.txt", r"sub\a.txt", "", r"\no-drive\a.txt", "C:a.txt", "a\0b"])
def test_shell_path_refuses_anything_but_a_full_path(bad):
    """A relative path makes FOF_ALLOWUNDO a no-op: Windows deletes it for good."""
    with pytest.raises(ValueError):
        recycle_bin.shell_path(bad)


def test_the_recycle_operation_is_delete_with_undo_and_no_windows_ui():
    op, buf = recycle_bin.build_operation(r"C:\work\proj\a.txt", recycle=True)
    assert op.wFunc == recycle_bin.FO_DELETE == 3
    assert op.fFlags == recycle_bin.FOF_ALLOWUNDO | recycle_bin.FOF_NO_UI
    assert recycle_bin.FOF_ALLOWUNDO == 0x40
    assert recycle_bin.FOF_NO_UI == 0x4 | 0x10 | 0x200 | 0x400
    assert op.pTo is None


def test_the_permanent_operation_has_no_undo_flag():
    op, _ = recycle_bin.build_operation(r"C:\work\proj\a.txt", recycle=False)
    assert op.fFlags & recycle_bin.FOF_ALLOWUNDO == 0
    assert op.fFlags == recycle_bin.FOF_NO_UI


def test_the_source_is_the_full_path_ended_by_two_nuls():
    path = r"C:\work\proj\a.txt"
    _, buf = recycle_bin.build_operation(path, recycle=True)
    raw = buf[:len(path) + 2]
    assert raw == path + "\0\0"


def test_build_operation_refuses_a_relative_path():
    with pytest.raises(ValueError):
        recycle_bin.build_operation("a.txt", recycle=True)


# ============================================================ the policy

def _settings(monkeypatch, *, drive_type=3, nuke=False, max_mb=10000, forbidden=False):
    monkeypatch.setattr(recycle_bin, "_drive_type", lambda root: drive_type)
    monkeypatch.setattr(recycle_bin, "_volume_settings", lambda root: {"nuke": nuke, "max_mb": max_mb})
    monkeypatch.setattr(recycle_bin, "_policy_forbids_recycling", lambda: forbidden)


@needs_windows
def test_a_fixed_drive_with_the_bin_on_can_recycle(tmp_path, monkeypatch):
    _settings(monkeypatch)
    assert recycle_bin.recycle_policy(str(tmp_path), 10) == (True, "")


@needs_windows
def test_a_drive_whose_bin_is_turned_off_cannot_recycle(tmp_path, monkeypatch):
    _settings(monkeypatch, nuke=True)
    ok, reason = recycle_bin.recycle_policy(str(tmp_path), 10)
    assert ok is False and "turned off" in reason, reason


@needs_windows
@pytest.mark.parametrize("drive_type,word", [(4, "network"), (2, "removable")])
def test_a_network_or_removable_drive_cannot_recycle(tmp_path, monkeypatch, drive_type, word):
    _settings(monkeypatch, drive_type=drive_type)
    ok, reason = recycle_bin.recycle_policy(str(tmp_path), 10)
    assert ok is False and word in reason, reason


@needs_windows
def test_an_item_bigger_than_the_bin_cannot_recycle(tmp_path, monkeypatch):
    _settings(monkeypatch, max_mb=1)
    ok, reason = recycle_bin.recycle_policy(str(tmp_path), 2 * 1024 * 1024)
    assert ok is False and "bigger" in reason, reason
    ok, _ = recycle_bin.recycle_policy(str(tmp_path), 512 * 1024)
    assert ok is True


@needs_windows
def test_the_windows_policy_switch_turns_recycling_off(tmp_path, monkeypatch):
    _settings(monkeypatch, forbidden=True)
    ok, reason = recycle_bin.recycle_policy(str(tmp_path), 10)
    assert ok is False and "policy" in reason, reason


@needs_windows
def test_this_pcs_own_answer_for_the_temp_drive_is_explained(tmp_path):
    ok, reason = recycle_bin.recycle_policy(str(tmp_path), 10)
    assert (ok and reason == "") or (not ok and len(reason) > 20), (ok, reason)


# ============================================================ POST /api/files/delete

@needs_windows
def test_delete_asks_instead_of_deleting_when_the_bin_cannot_take_it(world, monkeypatch):
    force_policy(monkeypatch, False, "The Recycle Bin is turned off for drive C: on this computer.")
    status, reply = post("/api/files/delete", {"path": "inside.txt"})
    assert status == 409, reply
    assert reply["code"] == "not_recycled"
    assert reply["can_delete_permanently"] is True
    assert "turned off" in reply["reason"]
    assert (world.root / "inside.txt").read_text(encoding="utf-8") == "inside-top"
    assert world.calls == []


@needs_windows
def test_delete_on_this_pc_matches_this_pcs_recycle_bin(world):
    target = world.root / "inside.txt"
    status, reply = post("/api/files/delete", {"path": "inside.txt"})
    if this_pc_can_recycle(target):
        try:
            assert status == 200 and reply["recycled"] is True, reply
            assert not target.exists()
            assert bin_entries_for(target)
        finally:
            purge_from_bin(target)
    else:
        assert status == 409 and reply["code"] == "not_recycled", reply
        assert target.read_text(encoding="utf-8") == "inside-top"


@needs_windows
def test_a_recycled_file_can_be_restored_from_the_bin(world):
    target = world.root / "sub" / "file.txt"
    if not this_pc_can_recycle(target):
        pytest.skip("the Recycle Bin is off for this drive here: %s"
                    % recycle_bin.recycle_policy(str(target))[1])
    status, reply = post("/api/files/delete", {"path": "sub/file.txt"})
    assert status == 200 and reply["recycled"] is True, reply
    assert not target.exists()
    restore_from_bin(target)
    assert target.read_text(encoding="utf-8") == "inside-content"


@needs_windows
def test_a_reply_never_says_recycled_unless_the_bin_holds_it(world, monkeypatch):
    """The policy answer is forced to yes. Where the bin is really on, the file
    lands there and the reply says so; where it is really off (this PC), Windows
    removes it for good -- and the reply must say THAT, not "recycled"."""
    force_policy(monkeypatch, True)
    target = world.root / "a.txt"
    try:
        status, reply = post("/api/files/delete", {"path": "a.txt"})
        assert status == 200, reply
        assert not target.exists()
        in_bin = bool(bin_entries_for(target))
        assert reply["recycled"] is in_bin, (reply, in_bin)
        if not in_bin:
            assert "permanently" in (reply.get("warning") or ""), reply
    finally:
        purge_from_bin(target)


@needs_windows
def test_permanent_delete_removes_a_file_and_leaves_no_backup(world):
    status, reply = post("/api/files/delete", {"path": "inside.txt", "permanent": True})
    assert status == 200 and reply["recycled"] is False, reply
    assert not (world.root / "inside.txt").exists()
    assert not (world.root / "inside.txt.deleted.bak").exists()
    assert world.calls and world.calls[-1][1] is False


@needs_windows
def test_permanent_delete_of_a_folder_keeps_a_junction_target_outside_it(world):
    folder = world.root / "withlink"
    folder.mkdir()
    (folder / "own.txt").write_text("own", encoding="utf-8")
    err = _make_junction(folder / "jn", world.outside)
    if err:
        pytest.skip(err)
    status, reply = post("/api/files/delete", {"path": "withlink", "permanent": True})
    assert status == 200, reply
    assert not folder.exists()
    assert world.secret_intact()


@needs_windows
def test_recycling_a_folder_keeps_a_junction_target_outside_it(world, monkeypatch):
    force_policy(monkeypatch, True)
    folder = world.root / "withlink2"
    folder.mkdir()
    (folder / "own.txt").write_text("own", encoding="utf-8")
    err = _make_junction(folder / "jn", world.outside)
    if err:
        pytest.skip(err)
    try:
        status, reply = post("/api/files/delete", {"path": "withlink2"})
        assert status == 200, reply
        assert not folder.exists()
        assert world.secret_intact()
    finally:
        purge_from_bin(folder)
    assert world.secret_intact()


@needs_windows
@pytest.mark.parametrize("permanent", [True, False])
def test_deleting_a_junction_removes_the_link_and_keeps_its_target(world, monkeypatch, permanent):
    force_policy(monkeypatch, True)
    data = world.root / "data"
    data.mkdir()
    (data / "keep.txt").write_text("KEEP", encoding="utf-8")
    link = world.root / "link"
    err = _make_junction(link, data)
    if err:
        pytest.skip(err)
    try:
        status, reply = post("/api/files/delete", {"path": "link", "permanent": permanent})
        assert status == 200, reply
        assert not os.path.lexists(link)
        assert (data / "keep.txt").read_text(encoding="utf-8") == "KEEP"
    finally:
        purge_from_bin(link)


@needs_windows
def test_a_file_held_open_elsewhere_is_kept_and_the_reply_says_why(world):
    target = world.root / "busy.txt"
    target.write_text("busy", encoding="utf-8")
    handle = open(target, "a", encoding="utf-8")
    try:
        status, reply = post("/api/files/delete", {"path": "busy.txt", "permanent": True})
    finally:
        handle.close()
    assert status == 409, reply
    assert reply["code"] == "in_use"
    assert "open" in reply["error"]
    assert target.read_text(encoding="utf-8") == "busy"


@needs_windows
def test_every_delete_hands_windows_the_full_checked_path(world):
    status, _ = post("/api/files/delete", {"path": "sub/../sub/file.txt", "permanent": True})
    assert status == 200
    assert world.calls == [(str(world.root / "sub" / "file.txt"), False)]
    path = world.calls[0][0]
    assert os.path.isabs(path) and not path.startswith(LONG_PREFIX)


@needs_windows
def test_a_long_path_is_handed_over_without_the_prefix(world):
    deep = LONG_PREFIX + str(world.root)
    parts = ["d" * 30] * 9
    for part in parts:
        deep = deep + os.sep + part
        os.mkdir(deep)
    leaf = deep + os.sep + "x.txt"
    with open(leaf, "w", encoding="utf-8") as handle:
        handle.write("x")
    rel = "/".join(parts) + "/x.txt"
    assert len(str(world.root)) + len(rel) > 260
    status, reply = post("/api/files/delete", {"path": rel, "permanent": True})
    assert world.calls, reply
    handed = world.calls[-1][0]
    assert not handed.startswith(LONG_PREFIX) and os.path.isabs(handed), handed
    # Either Windows deleted it and said so, or it refused and the file is kept.
    if status == 200:
        assert not os.path.exists(leaf)
    else:
        assert os.path.exists(leaf) and reply.get("error"), reply


@needs_windows
@pytest.mark.parametrize("permanent", [True, False])
@pytest.mark.parametrize("escape", ["../outside/secret.txt", "../proj-old/secret.txt", "..", "."])
def test_delete_escapes_are_refused_before_windows_is_called(world, permanent, escape):
    status, reply = post("/api/files/delete", {"path": escape, "permanent": permanent})
    assert status == 403, reply
    assert world.calls == []
    assert world.secret_intact()
    assert (world.sibling / "secret.txt").exists()
    assert (world.root / "inside.txt").exists()


@needs_windows
def test_delete_through_a_junction_that_leaves_the_project_is_refused(world):
    err = _make_junction(world.root / "jn", world.outside)
    if err:
        pytest.skip(err)
    for body in ({"path": "jn/secret.txt"}, {"path": "jn", "permanent": True}):
        status, reply = post("/api/files/delete", body)
        assert status == 403, reply
    assert world.calls == []
    assert world.secret_intact()


def test_delete_of_a_missing_item_is_404(world):
    status, reply = post("/api/files/delete", {"path": "nope.txt", "permanent": True})
    assert status == 404, reply


def test_the_delete_route_no_longer_removes_files_itself():
    """Every delete goes through recycle_bin: no rmtree / os.remove / unlink /
    rmdir left in the delete route (the dispatch's addendum point 6)."""
    from server.routes import files_explorer
    banned = {"rmtree", "remove", "unlink", "rmdir", "removedirs"}
    checked = 0
    for module in (files_mod, files_explorer):
        tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and "delete" in fn.name:
                checked += 1
                for node in ast.walk(fn):
                    if isinstance(node, ast.Attribute) and node.attr in banned:
                        raise AssertionError("%s.%s calls %s" % (module.__name__, fn.name, node.attr))
    assert checked >= 1


def test_the_old_delete_name_still_answers_for_existing_callers():
    """tests/test_pathguard.py and older code call files._post_files_delete."""
    assert callable(files_mod._post_files_delete)


# ============================================================ GET /api/files/delete-info

@needs_windows
def test_delete_info_counts_files_and_folders_without_entering_a_junction(world, monkeypatch):
    force_policy(monkeypatch, True)
    folder = world.root / "tree"
    (folder / "x" / "y").mkdir(parents=True)
    for rel in ("one.txt", "x/two.txt", "x/y/three.txt"):
        (folder / rel).write_text(rel, encoding="utf-8")
    err = _make_junction(folder / "jn", world.outside)
    if err:
        pytest.skip(err)
    status, info = get("/api/files/delete-info", path="tree")
    assert status == 200, info
    assert info["is_folder"] is True and info["name"] == "tree"
    assert (info["files"], info["folders"], info["links"]) == (3, 2, 1), info
    assert info["can_recycle"] is True and info["reason"] == ""


def test_delete_info_for_a_file(world, monkeypatch):
    force_policy(monkeypatch, False, "The Recycle Bin is turned off for drive C: on this computer.")
    status, info = get("/api/files/delete-info", path="sub/file.txt")
    assert status == 200, info
    assert info["is_folder"] is False and info["name"] == "file.txt"
    assert info["can_recycle"] is False and "turned off" in info["reason"]


@pytest.mark.parametrize("escape,code", [("../outside/secret.txt", 403), (".", 403), ("nope.txt", 404)])
def test_delete_info_refuses_what_delete_refuses(world, escape, code):
    status, _ = get("/api/files/delete-info", path=escape)
    assert status == code


def test_files_root_names_the_open_project(world):
    status, reply = get("/api/files/root")
    assert status == 200
    assert reply["root"] == str(world.root) and reply["sep"] == os.sep


# ============================================================ rename / create never overwrite

def test_rename_onto_an_existing_name_is_refused_and_both_survive(world):
    status, reply = post("/api/files/rename", {"old_path": "a.txt", "new_path": "b.txt"})
    assert status == 409 and reply["code"] == "exists", reply
    assert (world.root / "a.txt").read_text(encoding="utf-8") == "AAA"
    assert (world.root / "b.txt").read_text(encoding="utf-8") == "BBB"


def test_rename_to_a_free_name_still_renames(world):
    status, reply = post("/api/files/rename", {"old_path": "a.txt", "new_path": "c.txt"})
    assert status == 200, reply
    assert (world.root / "c.txt").read_text(encoding="utf-8") == "AAA"


@pytest.mark.skipif(not WINDOWS, reason="case-insensitive file system")
def test_rename_changing_only_letter_case_is_allowed(world):
    status, reply = post("/api/files/rename", {"old_path": "a.txt", "new_path": "A.txt"})
    assert status == 200, reply
    assert "A.txt" in os.listdir(world.root)


def test_a_folder_cannot_be_moved_into_itself(world):
    status, reply = post("/api/files/rename", {"old_path": "sub", "new_path": "sub/inner/sub"})
    assert status == 400, reply
    assert (world.root / "sub" / "file.txt").exists()


def test_create_over_an_existing_file_is_refused_and_keeps_its_bytes(world):
    status, reply = post("/api/files/create", {"path": "a.txt", "is_folder": False})
    assert status == 409 and reply["code"] == "exists", reply
    assert (world.root / "a.txt").read_text(encoding="utf-8") == "AAA"


def test_create_over_an_existing_folder_is_refused(world):
    status, reply = post("/api/files/create", {"path": "sub", "is_folder": True})
    assert status == 409 and reply["code"] == "exists", reply


def test_create_of_a_new_name_still_creates(world):
    status, _ = post("/api/files/create", {"path": "sub/made.txt", "is_folder": False})
    assert status == 200
    assert (world.root / "sub" / "made.txt").exists()


# ============================================================ POST /api/files/copy (paste)

def test_paste_copy_beside_the_original_names_it_like_vs_code(world):
    status, reply = post("/api/files/copy", {"src": "a.txt", "dest_dir": ""})
    assert status == 200 and reply["path"] == "a copy.txt", reply
    status, reply = post("/api/files/copy", {"src": "a.txt", "dest_dir": ""})
    assert status == 200 and reply["path"] == "a copy 2.txt", reply
    assert (world.root / "a copy 2.txt").read_text(encoding="utf-8") == "AAA"
    assert (world.root / "a.txt").read_text(encoding="utf-8") == "AAA"


def test_paste_copy_into_another_folder_keeps_the_name_when_free(world):
    status, reply = post("/api/files/copy", {"src": "a.txt", "dest_dir": "sub"})
    assert status == 200 and reply["path"] == "sub/a.txt", reply
    status, reply = post("/api/files/copy", {"src": "a.txt", "dest_dir": "sub"})
    assert reply["path"] == "sub/a copy.txt", reply


def test_paste_copy_of_a_folder_copies_its_contents(world):
    status, reply = post("/api/files/copy", {"src": "sub", "dest_dir": ""})
    assert status == 200 and reply["path"] == "sub copy", reply
    assert (world.root / "sub copy" / "file.txt").read_text(encoding="utf-8") == "inside-content"


def test_a_folder_cannot_be_pasted_into_itself(world):
    status, reply = post("/api/files/copy", {"src": "sub", "dest_dir": "sub"})
    assert status == 400, reply
    assert sorted(os.listdir(world.root / "sub")) == ["file.txt"]


def test_copying_a_folder_does_not_follow_a_junction_out(world):
    folder = world.root / "haslink"
    folder.mkdir()
    (folder / "own.txt").write_text("own", encoding="utf-8")
    err = _make_junction(folder / "jn", world.outside)
    if err:
        pytest.skip(err)
    status, reply = post("/api/files/copy", {"src": "haslink", "dest_dir": ""})
    assert status == 200, reply
    copied = world.root / "haslink copy"
    assert (copied / "own.txt").exists()
    assert not (copied / "jn" / "secret.txt").exists()


@pytest.mark.parametrize("body", [
    {"src": "../outside/secret.txt", "dest_dir": ""},
    {"src": "a.txt", "dest_dir": "../outside"},
    {"src": ".", "dest_dir": "sub"},
])
def test_paste_copy_escapes_are_refused(world, body):
    status, reply = post("/api/files/copy", body)
    assert status == 403, reply
    assert sorted(os.listdir(world.outside)) == ["secret.txt"]


# ================================================================== BROWSER

def _playwright():
    return pytest.importorskip("playwright.sync_api")


import lib_phone_shell_harness as harness  # noqa: E402

_LAUNCHER = '''
import os, sys, webbrowser, runpy
sys.path.insert(0, os.getcwd())
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
try:
    from server import recycle_bin
except ImportError:  # before the build there is nothing to patch
    recycle_bin = None
if recycle_bin is not None:
    _real = recycle_bin.recycle_policy
    _flag = os.environ["HR_EXPLORERPRO_FORCE_BIN_FLAG"]
    def _policy(path, size_bytes=None):
        if os.path.exists(_flag):
            return True, ""
        return _real(path, size_bytes)
    recycle_bin.recycle_policy = _policy
sys.argv = ["server.py", "--port", "0"]
runpy.run_path("server.py", run_name="__main__")
'''


class _Server(harness.Server):
    def __init__(self, project_root, flag):
        super().__init__(project_root)
        self.flag = flag

    def start(self, timeout=180.0):
        env = dict(os.environ, HR_EXPLORERPRO_FORCE_BIN_FLAG=self.flag)
        return self._launch("hr-explorerpro-srv-", _LAUNCHER, env=env, timeout=timeout)


PROJECT_FILES = {
    "src/app.py": "print('app')\n",
    "src/utils/helpers.js": "export const x = 1;\n",
    "docs/readme.md": "# readme\n",
    "docs/guide/one.md": "one\n",
    "docs/guide/two.md": "two\n",
    "notes.txt": "NOTES\n",
    "keep.txt": "KEEP\n",
    "clash.txt": "CLASH\n",
    "fresh.txt": "FRESH\n",
    "copyme.txt": "COPYME\n",
    "moveme.txt": "MOVEME\n",
    "src/moveme.txt": "ALREADY-THERE\n",
    "gone.txt": "GONE\n",
    "binme.txt": "BINME\n",
    "a&amp;b.txt": "AMP\n",
    "olddir/x.txt": "x\n",
    "olddir/y/z.txt": "z\n",
}


@pytest.fixture(scope="module")
def site():
    _playwright()
    project = harness.make_project()
    for rel, body in PROJECT_FILES.items():
        path = os.path.join(project, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
    flag = os.path.join(tempfile.mkdtemp(prefix="hr-explorerpro-flag-"), "force-bin")
    previous = harness.point_workspace_at(project)
    srv = _Server(project, flag)
    try:
        srv.start()
        yield {"project": project, "srv": srv, "flag": flag}
    finally:
        srv.stop()
        harness.restore_workspace(previous)
        for rel in PROJECT_FILES:
            purge_from_bin(os.path.join(project, *rel.split("/")))
        harness.cleanup_project(project)
        shutil.rmtree(os.path.dirname(flag), ignore_errors=True)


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


@pytest.fixture(scope="module")
def page(site):
    api = _playwright()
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
        pg.wait_for_selector('#file-tree [data-path="notes.txt"]', timeout=90000)
        pg.wait_for_function("typeof window.insertDroppedItems === 'function'", timeout=30000)
        pg.evaluate(_TOASTS_JS)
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
        pg.screenshot(path=os.path.join(EVIDENCE, name))


def row(pg, rel):
    return pg.locator('#file-tree [data-path="%s"]' % rel)


def menu_items(pg):
    return pg.evaluate("""() => Array.from(document.querySelectorAll('#context-menu [role=menuitem]'))
        .map(i => [i.dataset.action,
                   i.querySelector('.exp-menu-label').textContent,
                   (i.querySelector('.exp-menu-key') || {textContent: ''}).textContent])""")


def open_menu_on(pg, rel):
    row(pg, rel).first.click(button="right")
    pg.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")


def open_menu_on_empty(pg):
    box = pg.locator("#file-tree").bounding_box()
    pg.mouse.click(box["x"] + 100, box["y"] + box["height"] - 12, button="right")
    pg.wait_for_selector("#context-menu:not(.hidden) [role=menuitem]")


def choose(pg, label):
    pg.get_by_role("menuitem", name=label, exact=True).click()


def close_menu(pg):
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#context-menu", state="hidden")


def toasts(pg):
    return pg.evaluate("window.__toasts.map(t => t.msg)")


def wait_toast(pg, needle, start):
    pg.wait_for_function(
        "([n, s]) => window.__toasts.slice(s).some(t => t.msg.indexOf(n) !== -1)",
        arg=[needle, start], timeout=15000)


def select(pg, rel):
    """A plain click on a row selects it and gives the explorer the focus."""
    row(pg, rel).first.click()
    pg.wait_for_function(
        "r => { const el = document.querySelector('#file-tree [data-path=\"' + r + '\"]');"
        " return el && el.classList.contains('is-selected')"
        " && document.getElementById('file-tree').contains(document.activeElement); }",
        arg=rel, timeout=10000)


def expand(pg, rel):
    if row(pg, rel).first.get_attribute("data-expanded") != "true":
        row(pg, rel).first.click()
    pg.wait_for_function(
        "r => document.querySelector('#file-tree [data-path=\"' + r + '\"]')"
        ".getAttribute('data-expanded') === 'true'", arg=rel, timeout=10000)


def inline_input(pg):
    return pg.locator("#file-tree input.exp-inline-input")


def modal(pg):
    return pg.locator(".modal[role=dialog]")


FILE_MENU = [
    ["open", "Open", "Enter"],
    ["add_to_chat", "Add to Chat", ""],
    ["reveal", "Reveal in File Explorer", "Shift+Alt+R"],
    ["cut", "Cut", "Ctrl+X"],
    ["copy", "Copy", "Ctrl+C"],
    ["copy_path", "Copy Path", "Shift+Alt+C"],
    ["copy_rel_path", "Copy Relative Path", "Ctrl+Shift+Alt+C"],
    ["rename", "Rename...", "F2"],
    ["delete", "Delete", "Delete"],
]
FOLDER_MENU = [
    ["new_file", "New File...", ""],
    ["new_folder", "New Folder...", ""],
    ["reveal", "Reveal in File Explorer", "Shift+Alt+R"],
    ["cut", "Cut", "Ctrl+X"],
    ["copy", "Copy", "Ctrl+C"],
    ["paste", "Paste", "Ctrl+V"],
    ["copy_path", "Copy Path", "Shift+Alt+C"],
    ["copy_rel_path", "Copy Relative Path", "Ctrl+Shift+Alt+C"],
    ["rename", "Rename...", "F2"],
    ["delete", "Delete", "Delete"],
]
EMPTY_MENU = [
    ["new_file", "New File...", ""],
    ["new_folder", "New Folder...", ""],
    ["paste", "Paste", "Ctrl+V"],
    ["refresh", "Refresh", ""],
    ["collapse_all", "Collapse All", ""],
]


def test_walk_01_right_click_a_file_shows_the_file_menu(page):
    open_menu_on(page, "notes.txt")
    assert page.get_attribute("#context-menu", "data-target-kind") == "file"
    assert menu_items(page) == FILE_MENU
    shot(page, "01-right-click-a-file.png")
    close_menu(page)


def test_walk_02_right_click_a_folder_shows_the_folder_menu(page):
    open_menu_on(page, "src")
    assert page.get_attribute("#context-menu", "data-target-kind") == "folder"
    assert menu_items(page) == FOLDER_MENU
    # Nothing has been cut or copied yet, so Paste is shown but not offered.
    assert page.get_by_role("menuitem", name="Paste", exact=True).get_attribute("aria-disabled") == "true"
    shot(page, "02-right-click-a-folder.png")
    close_menu(page)


def test_walk_03_right_click_empty_space_shows_the_empty_menu(page):
    open_menu_on_empty(page)
    assert page.get_attribute("#context-menu", "data-target-kind") == "empty"
    assert menu_items(page) == EMPTY_MENU
    labels = [item[1] for item in menu_items(page)]
    assert "Delete" not in labels and "Rename..." not in labels and "Duplicate" not in labels
    shot(page, "03-right-click-empty-space.png")
    close_menu(page)


def test_walk_04_copy_path_is_the_full_path_and_relative_is_not(page, site):
    # The wait is on the app's own "copied" toast, raised after the clipboard
    # write resolves. (An async predicate would be a Promise: always truthy.)
    expand(page, "src")
    start = len(toasts(page))
    open_menu_on(page, "src/app.py")
    choose(page, "Copy Path")
    wait_toast(page, "Copied the path of 'app.py'", start)
    full = page.evaluate("navigator.clipboard.readText()")
    assert full == disk(site, "src/app.py"), full
    start = len(toasts(page))
    open_menu_on(page, "src/app.py")
    choose(page, "Copy Relative Path")
    wait_toast(page, "Copied the relative path of 'app.py'", start)
    rel = page.evaluate("navigator.clipboard.readText()")
    assert rel == os.path.join("src", "app.py"), rel
    assert not os.path.isabs(rel)
    shot(page, "04-copy-relative-path.png")


def test_walk_05_new_file_is_named_in_place_and_opens(page, site):
    before = len(page.dialogs)
    open_menu_on(page, "src")
    choose(page, "New File...")
    box = inline_input(page)
    box.wait_for()
    # The name box sits INSIDE the folder it will land in.
    assert page.evaluate("""() => {
        const input = document.querySelector('#file-tree input.exp-inline-input');
        return input.closest('[data-children-of="src"]') !== null; }""")
    shot(page, "05a-new-file-named-in-place.png")
    box.type("made.py")
    box.press("Enter")
    row(page, "src/made.py").wait_for()
    assert os.path.isfile(disk(site, "src/made.py"))
    assert len(page.dialogs) == before, page.dialogs
    page.wait_for_selector('#active-tab-name[data-full-path="src/made.py"]', state="attached", timeout=15000)
    shot(page, "05b-new-file-created-and-opened.png")


def test_walk_06_esc_cancels_a_new_file(page, site):
    open_menu_on(page, "src")
    choose(page, "New File...")
    inline_input(page).wait_for()
    inline_input(page).type("never.py")
    inline_input(page).press("Escape")
    inline_input(page).wait_for(state="detached")
    assert not os.path.exists(disk(site, "src/never.py"))
    assert row(page, "src/never.py").count() == 0


def test_walk_07_a_new_name_that_exists_is_said_in_place(page, site):
    open_menu_on_empty(page)
    choose(page, "New File...")
    inline_input(page).wait_for()
    inline_input(page).type("clash.txt")
    msg = page.locator("#file-tree .exp-inline-msg")
    msg.wait_for()
    assert "already exists" in msg.inner_text()
    assert inline_input(page).get_attribute("aria-invalid") == "true"
    inline_input(page).press("Enter")
    # Still editing; nothing written over the existing file.
    assert inline_input(page).count() == 1
    assert read(site, "clash.txt") == "CLASH\n"
    shot(page, "07-new-name-clash-said-in-place.png")
    inline_input(page).press("Escape")
    inline_input(page).wait_for(state="detached")


def test_walk_08_f2_renames_in_place(page, site):
    select(page, "fresh.txt")
    page.keyboard.press("F2")
    box = inline_input(page)
    box.wait_for()
    assert box.input_value() == "fresh.txt"
    # Like VS Code, the name is selected without its extension.
    assert page.evaluate("""() => { const i = document.querySelector('#file-tree input.exp-inline-input');
        return [i.selectionStart, i.selectionEnd]; }""") == [0, 5]
    shot(page, "08a-f2-rename-in-place.png")
    page.keyboard.type("renamed")
    page.keyboard.press("Enter")
    row(page, "renamed.txt").wait_for()
    assert read(site, "renamed.txt") == "FRESH\n"
    assert not os.path.exists(disk(site, "fresh.txt"))
    shot(page, "08b-renamed.png")


def test_walk_09_rename_esc_cancels_and_a_clash_is_said_in_place(page, site):
    open_menu_on(page, "keep.txt")
    choose(page, "Rename...")
    inline_input(page).wait_for()
    inline_input(page).fill("other.txt")
    inline_input(page).press("Escape")
    inline_input(page).wait_for(state="detached")
    assert read(site, "keep.txt") == "KEEP\n" and not os.path.exists(disk(site, "other.txt"))
    open_menu_on(page, "keep.txt")
    choose(page, "Rename...")
    inline_input(page).wait_for()
    inline_input(page).fill("notes.txt")
    msg = page.locator("#file-tree .exp-inline-msg")
    msg.wait_for()
    assert "already exists" in msg.inner_text()
    inline_input(page).press("Enter")
    assert inline_input(page).count() == 1
    assert read(site, "keep.txt") == "KEEP\n" and read(site, "notes.txt") == "NOTES\n"
    shot(page, "09-rename-clash-said-in-place.png")
    inline_input(page).press("Escape")
    inline_input(page).wait_for(state="detached")


def test_walk_10_copy_then_paste_makes_a_copy(page, site):
    open_menu_on(page, "copyme.txt")
    choose(page, "Copy")
    open_menu_on(page, "docs")
    assert page.get_by_role("menuitem", name="Paste", exact=True).get_attribute("aria-disabled") != "true"
    choose(page, "Paste")
    row(page, "docs/copyme.txt").wait_for(state="attached")
    assert read(site, "docs/copyme.txt") == "COPYME\n"
    # The keyboard does the same: Ctrl+C on the file, Ctrl+V on its folder.
    select(page, "copyme.txt")
    page.keyboard.press("Control+C")
    select(page, "docs")
    page.keyboard.press("Control+V")
    row(page, "docs/copyme copy.txt").wait_for(state="attached")
    assert read(site, "docs/copyme copy.txt") == "COPYME\n"
    assert read(site, "copyme.txt") == "COPYME\n"
    shot(page, "10-copy-then-paste.png")


def test_walk_11_cut_then_paste_moves_and_never_overwrites(page, site):
    start = len(toasts(page))
    open_menu_on(page, "moveme.txt")
    choose(page, "Cut")
    assert "is-cut" in row(page, "moveme.txt").get_attribute("class")
    open_menu_on(page, "src")
    choose(page, "Paste")
    wait_toast(page, "already exists", start)
    assert read(site, "moveme.txt") == "MOVEME\n"
    assert read(site, "src/moveme.txt") == "ALREADY-THERE\n"
    open_menu_on(page, "docs")
    choose(page, "Paste")
    row(page, "docs/moveme.txt").wait_for(state="attached")
    assert read(site, "docs/moveme.txt") == "MOVEME\n"
    assert not os.path.exists(disk(site, "moveme.txt"))
    shot(page, "11-cut-then-paste-moved.png")


def test_walk_12_add_to_chat_puts_a_mention_in_the_composer(page):
    open_menu_on(page, "notes.txt")
    choose(page, "Add to Chat")
    page.wait_for_selector('#prompt-input [data-file="notes.txt"]', timeout=10000)
    shot(page, "12-added-to-chat.png")


def test_walk_13_delete_on_this_pc_asks_the_right_question(page, site):
    """No forcing: the server answers from this PC's own Recycle Bin setting."""
    target = disk(site, "gone.txt")
    can = this_pc_can_recycle(target)
    select(page, "gone.txt")
    page.keyboard.press("Delete")
    modal(page).wait_for()
    text = modal(page).inner_text()
    assert "gone.txt" in text
    shot(page, "13a-delete-asks.png")
    # Cancel first: nothing happens.
    page.get_by_role("button", name="Cancel", exact=True).click()
    modal(page).wait_for(state="detached")
    assert read(site, "gone.txt") == "GONE\n"
    select(page, "gone.txt")
    page.keyboard.press("Delete")
    modal(page).wait_for()
    if can:
        assert "Recycle Bin" in text and "cannot be undone" not in text
        page.get_by_role("button", name="Move to Recycle Bin", exact=True).click()
        row(page, "gone.txt").wait_for(state="detached")
        restore_from_bin(target)
        assert read(site, "gone.txt") == "GONE\n"
    else:
        assert "can't go to the Recycle Bin" in text and "permanently" in text, text
        page.get_by_role("button", name="Delete Permanently", exact=True).click()
        row(page, "gone.txt").wait_for(state="detached")
        assert not os.path.exists(target)
    shot(page, "13b-after-delete.png")


def test_walk_14_delete_when_the_bin_can_take_it_says_restorable(page, site):
    open(site["flag"], "w").close()
    try:
        start = len(toasts(page))
        open_menu_on(page, "binme.txt")
        choose(page, "Delete")
        modal(page).wait_for()
        text = modal(page).inner_text()
        assert "Delete 'binme.txt'?" in text, text
        assert "restore it from the Recycle Bin" in text
        assert "cannot be undone" not in text
        shot(page, "14a-delete-to-recycle-bin-confirm.png")
        page.get_by_role("button", name="Move to Recycle Bin", exact=True).click()
        row(page, "binme.txt").wait_for(state="detached")
        target = disk(site, "binme.txt")
        if bin_entries_for(target):
            wait_toast(page, "Recycle Bin", start)
            restore_from_bin(target)
            assert read(site, "binme.txt") == "BINME\n"
        else:
            # This PC: Windows removed it for good; the page must say so.
            wait_toast(page, "permanently", start)
        shot(page, "14b-after-recycle.png")
    finally:
        os.remove(site["flag"])


def test_walk_15_shift_delete_is_permanent_and_says_so(page, site):
    expand(page, "olddir")
    select(page, "olddir")
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    text = modal(page).inner_text()
    assert "Permanently delete 'olddir'?" in text, text
    assert "cannot be undone" in text
    assert "2 files" in text, text
    shot(page, "15-shift-delete-permanent.png")
    page.get_by_role("button", name="Cancel", exact=True).click()
    modal(page).wait_for(state="detached")
    assert os.path.isdir(disk(site, "olddir"))
    select(page, "olddir")
    page.keyboard.press("Shift+Delete")
    modal(page).wait_for()
    page.get_by_role("button", name="Delete Permanently", exact=True).click()
    row(page, "olddir").wait_for(state="detached")
    assert not os.path.exists(disk(site, "olddir"))
    assert bin_entries_for(disk(site, "olddir")) == []


def test_walk_16_keys_act_only_when_the_explorer_has_focus(page, site):
    select(page, "keep.txt")
    page.locator("#prompt-input").click()
    page.keyboard.press("Delete")
    page.keyboard.press("Shift+Delete")
    page.keyboard.press("F2")
    assert modal(page).count() == 0
    assert inline_input(page).count() == 0
    assert read(site, "keep.txt") == "KEEP\n"


def test_walk_17_refresh_and_collapse_all(page, site):
    with open(disk(site, "appeared.txt"), "w", encoding="utf-8") as handle:
        handle.write("new\n")
    assert row(page, "appeared.txt").count() == 0
    open_menu_on_empty(page)
    choose(page, "Refresh")
    row(page, "appeared.txt").wait_for(state="attached")
    expand(page, "src")
    expand(page, "docs")
    open_menu_on_empty(page)
    choose(page, "Collapse All")
    page.wait_for_function("""() => Array.from(document.querySelectorAll('#file-tree [data-kind=folder]'))
        .every(f => f.getAttribute('data-expanded') === 'false')""")
    assert not row(page, "src/app.py").is_visible()
    shot(page, "17-collapse-all.png")


def test_walk_18_a_name_with_markup_is_shown_as_text(page):
    name = page.locator('#file-tree [data-path="a&amp;b.txt"] .exp-file-name').inner_text()
    assert name == "a&amp;b.txt", name


def test_walk_19_no_page_errors_and_no_browser_prompts(page):
    assert page.errors == [], page.errors
    assert page.dialogs == [], page.dialogs
