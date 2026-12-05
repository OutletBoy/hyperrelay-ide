"""pathguard: no file route reaches outside the project.

Plan: docs/PLANS/done/ide-phone/2026-09-23-pathguard-no-file-route-reaches-outside-the-project.md

Three parts, matching the plan's decisions:

* D1 -- ``server.pathguard.is_within`` at its edges (and its lexical twin).
* D4 -- every file route family, driven through its REAL handler function with
  a fake request object, in both polarities: an inside path is served, and each
  escape shape (``..``, a sibling folder whose name starts with the project's
  name, a junction pointing outside, another drive) is refused with the
  route's existing status and wording.
* D3 -- a guard over ``server/`` that fails when a new path is compared by
  string prefix. It carries its own positive and negative controls, so a
  scanner that silently matches nothing cannot pass.

Every file this test touches lives under pytest's ``tmp_path``.
"""
import ast
import io
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

from server import file_context
from server.routes import files as files_mod
from server.routes import terminal as terminal_mod
from server.routes.shared_state import state

REPO = pathlib.Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"


# ---------------------------------------------------------------------------
# The world: a project, a sibling whose name starts with the project's name,
# an outside folder, and (where the OS allows it) a junction inside the
# project pointing at the outside folder.
# ---------------------------------------------------------------------------

def _other_drive(path):
    """A drive letter that is not the one ``path`` lives on (Windows only)."""
    here = os.path.splitdrive(str(path))[0].upper()
    for letter in "QRSTUVWXYZ":
        if f"{letter}:" != here:
            return f"{letter}:"
    raise AssertionError("no spare drive letter")  # pragma: no cover


def _make_junction(link, target):
    """``mklink /J`` inside the temp dir. Returns None, or the reason it failed."""
    if not WINDOWS:
        try:
            os.symlink(target, link, target_is_directory=True)
            return None
        except OSError as e:  # pragma: no cover
            return f"symlink refused: {e}"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isdir(link):
        return f"mklink /J refused: rc={r.returncode} {r.stdout.strip()} {r.stderr.strip()}"
    return None


class World:
    def __init__(self, base):
        self.base = base
        self.root = base / "proj"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "sub" / "file.txt").write_text("inside-content", encoding="utf-8")
        (self.root / "inside.txt").write_text("inside-top", encoding="utf-8")
        self.sibling = base / "proj-old"
        self.sibling.mkdir()
        (self.sibling / "secret.txt").write_text("SIBLING-SECRET", encoding="utf-8")
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("OUTSIDE-SECRET", encoding="utf-8")
        self.junction_error = _make_junction(self.root / "jn", self.outside)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from server.core.locks import FileLockManager
    from server.patch_engine import PatchEngine

    w = World(tmp_path)
    root = str(w.root)
    # Wire the shared state the way server.py does, with the REAL check.
    monkeypatch.setattr(state, "get_active_project_root", lambda: root, raising=False)
    monkeypatch.setattr(state, "project_root", root, raising=False)
    monkeypatch.setattr(state, "is_safe_path", file_context.is_safe_path, raising=False)
    monkeypatch.setattr(state, "file_lock_manager", FileLockManager, raising=False)
    monkeypatch.setattr(state, "patch_engine", PatchEngine, raising=False)
    monkeypatch.setattr(state, "memory_available", False, raising=False)
    monkeypatch.setattr(state, "session_memory", None, raising=False)
    monkeypatch.setattr(state, "active_terminal_cwd", root, raising=False)
    # Reveal must never open a real Explorer window from a test.
    opened = []
    monkeypatch.setattr(files_mod.subprocess, "Popen", lambda *a, **k: opened.append(a))
    w.opened = opened
    return w


def test_server_wires_the_shared_check_from_file_context():
    """The routes call ``state.is_safe_path``; server.py must hand them the
    file_context function these tests exercise, or the tests prove nothing."""
    src = (REPO / "server.py").read_text(encoding="utf-8")
    assert "from server.file_context import build_file_context, get_file_tree, is_safe_path" in src
    assert "is_safe_path=is_safe_path," in src


# ---------------------------------------------------------------------------
# A fake request object: just enough of BaseHTTPRequestHandler for a handler.
# ---------------------------------------------------------------------------

class FakeHandler:
    def __init__(self, body=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None
        self.path = "/"
        self.client_address = ("127.0.0.1", 51000)   # the person at the PC (phonefolder)

    def send_response(self, status):
        self.status = status

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def call_get(fn, path):
    h = FakeHandler()
    fn(h, {"path": [path]})
    return h.status, h.json()


def call_post(fn, body):
    h = FakeHandler(body)
    fn(h)
    return h.status, h.json()


# ---------------------------------------------------------------------------
# Escape shapes. Each yields a request path relative to the project root.
# ---------------------------------------------------------------------------

ESCAPES = ["dotdot", "sibling", "junction", "drive"]


def escape_path(w, kind, leaf="secret.txt"):
    if kind == "dotdot":
        return f"../outside/{leaf}"
    if kind == "sibling":
        return f"../proj-old/{leaf}"
    if kind == "junction":
        if w.junction_error:
            pytest.skip(f"junction case not runnable here: {w.junction_error}")
        return f"jn/{leaf}"
    if kind == "drive":
        if not WINDOWS:
            pytest.skip("drive letters exist only on Windows")
        return f"{_other_drive(w.base)}\\elsewhere\\{leaf}"
    raise AssertionError(kind)


def escape_dir(w, kind):
    return os.path.dirname(escape_path(w, kind)) or escape_path(w, kind)


# ---------------------------------------------------------------------------
# D4 -- GET /api/files/read
# ---------------------------------------------------------------------------

READ_DENIED = "Access denied: Path outside project"


def test_read_inside_is_served(world):
    status, body = call_get(files_mod._get_files_read, "sub/file.txt")
    assert status == 200
    assert body["content"] == "inside-content"


@pytest.mark.skipif(not WINDOWS, reason="case-insensitive file system")
def test_read_inside_in_mixed_case_is_served(world):
    status, body = call_get(files_mod._get_files_read, "SUB/File.TXT")
    assert status == 200
    assert body["content"] == "inside-content"


@pytest.mark.parametrize("kind", ESCAPES)
def test_read_escape_is_refused(world, kind):
    status, body = call_get(files_mod._get_files_read, escape_path(world, kind))
    assert (status, body.get("error")) == (403, READ_DENIED), body.get("content")


# ---------------------------------------------------------------------------
# D4 -- GET /api/files/meta (its refusal is a per-entry access_denied)
# ---------------------------------------------------------------------------

def test_meta_inside_is_served(world):
    status, body = call_get(files_mod._get_files_meta, "sub/file.txt")
    assert status == 200
    assert body["files"][0]["exists"] is True


@pytest.mark.parametrize("kind", ESCAPES)
def test_meta_escape_is_refused(world, kind):
    status, body = call_get(files_mod._get_files_meta, escape_path(world, kind))
    assert status == 200
    entry = body["files"][0]
    assert entry.get("error") == "access_denied", entry
    assert "size" not in entry


# ---------------------------------------------------------------------------
# D4 -- the write-side POST routes. Each row: handler, body builder, the
# route's existing 403 wording, and what an inside request must do.
# ---------------------------------------------------------------------------

WRITE_ROUTES = {
    "write": (files_mod._post_files_write,
              lambda p: {"filename": p, "content": "PWNED"},
              "Access denied - path outside project"),
    "apply": (files_mod._post_files_apply,
              lambda p: {"filepath": p, "content": "PWNED"},
              "Access denied \u2014 path outside project root"),
    "patch": (files_mod._post_files_patch,
              lambda p: {"path": p, "search": "SECRET", "replace": "PWNED"},
              "Access denied - path outside project"),
    "delete": (files_mod._post_files_delete,
               lambda p: {"path": p},
               "Access denied: Cannot delete files outside project"),
    "reveal": (files_mod._post_files_reveal,
               lambda p: {"path": p},
               "Access denied: Cannot reveal files outside project"),
    "create": (files_mod._post_files_create,
               lambda p: {"path": p},
               "Access denied: Cannot create outside project"),
    "rename-from": (files_mod._post_files_rename,
                    lambda p: {"old_path": p, "new_path": "moved.txt"},
                    "Access denied: Cannot rename outside project"),
    "rename-to": (files_mod._post_files_rename,
                  lambda p: {"old_path": "inside.txt", "new_path": p},
                  "Access denied: Cannot rename outside project"),
}


def _outside_state(w):
    return {p: p.read_text(encoding="utf-8")
            for p in (w.sibling / "secret.txt", w.outside / "secret.txt")}


@pytest.mark.parametrize("route", sorted(WRITE_ROUTES))
@pytest.mark.parametrize("kind", ESCAPES)
def test_write_route_escape_is_refused(world, route, kind):
    fn, body_for, wording = WRITE_ROUTES[route]
    # create and rename-to target a NEW name, so a leak would make a file.
    leaf = "new.txt" if route in ("create", "rename-to") else "secret.txt"
    before = _outside_state(world)
    status, body = call_post(fn, body_for(escape_path(world, kind, leaf)))
    assert (status, body.get("error")) == (403, wording), body
    assert _outside_state(world) == before
    assert not (world.sibling / "new.txt").exists()
    assert not (world.outside / "new.txt").exists()
    assert (world.root / "inside.txt").exists()
    assert world.opened == []


def test_write_inside_writes(world):
    status, _ = call_post(files_mod._post_files_write, {"filename": "sub/file.txt", "content": "new"})
    assert status == 200
    assert (world.root / "sub" / "file.txt").read_text(encoding="utf-8") == "new"


def test_apply_inside_writes(world):
    status, _ = call_post(files_mod._post_files_apply, {"filepath": "sub/new.txt", "content": "x"})
    assert status == 200
    assert (world.root / "sub" / "new.txt").read_text(encoding="utf-8") == "x"


def test_patch_inside_patches(world):
    status, _ = call_post(files_mod._post_files_patch,
                          {"path": "sub/file.txt", "search": "inside", "replace": "patched"})
    assert status == 200
    assert (world.root / "sub" / "file.txt").read_text(encoding="utf-8") == "patched-content"


def test_delete_inside_deletes(world):
    # permanent: a plain delete now goes to the Recycle Bin, or answers 409
    # and deletes nothing where the bin is off (explorerpro-1); containment is
    # what this file proves, and the permanent path reaches the same check.
    status, _ = call_post(files_mod._post_files_delete, {"path": "inside.txt", "permanent": True})
    assert status == 200
    assert not (world.root / "inside.txt").exists()


def test_reveal_inside_opens(world):
    status, _ = call_post(files_mod._post_files_reveal, {"path": "sub/file.txt"})
    assert status == 200
    assert len(world.opened) == 1


def test_create_inside_creates(world):
    status, _ = call_post(files_mod._post_files_create, {"path": "sub/made.txt"})
    assert status == 200
    assert (world.root / "sub" / "made.txt").exists()


def test_rename_inside_renames(world):
    status, _ = call_post(files_mod._post_files_rename, {"old_path": "inside.txt", "new_path": "sub/moved.txt"})
    assert status == 200
    assert (world.root / "sub" / "moved.txt").exists()


@pytest.mark.skipif(not WINDOWS, reason="case-insensitive file system")
def test_write_inside_in_mixed_case_writes(world):
    status, _ = call_post(files_mod._post_files_write, {"filename": "SUB/FILE.TXT", "content": "cased"})
    assert status == 200
    assert (world.root / "sub" / "file.txt").read_text(encoding="utf-8") == "cased"


@pytest.mark.parametrize("target", [".", "./", "sub/.."])
def test_delete_of_the_project_folder_itself_is_refused(world, target):
    """``is_safe_path(root, root)`` is true, so ``{"path": "."}`` reached
    ``shutil.rmtree(project_root)``. Deleting the project from the phone is
    never the person's intent; the folder itself is refused."""
    status, reply = call_post(files_mod._post_files_delete, {"path": target})
    assert status == 403, reply
    assert (world.root / "inside.txt").exists()


def test_rename_of_the_project_folder_itself_is_refused(world):
    status, reply = call_post(files_mod._post_files_rename, {"old_path": ".", "new_path": "sub/proj"})
    assert status == 403, reply
    assert (world.root / "inside.txt").exists()


# ---------------------------------------------------------------------------
# D4 -- the terminal's sticky ``cd``
# ---------------------------------------------------------------------------

CD_DENIED = "\u274c Error: Access denied - cannot navigate outside project root"


def test_terminal_cd_inside_moves(world):
    status, body = call_post(terminal_mod._post_terminal, {"command": "cd sub"})
    assert status == 200, body
    assert os.path.normcase(state.active_terminal_cwd) == os.path.normcase(str(world.root / "sub"))


@pytest.mark.parametrize("kind", ESCAPES)
def test_terminal_cd_escape_is_refused(world, kind):
    status, body = call_post(terminal_mod._post_terminal, {"command": f"cd {escape_dir(world, kind)}"})
    assert (status, body.get("output")) == (403, CD_DENIED), body
    assert state.active_terminal_cwd == str(world.root)


# ---------------------------------------------------------------------------
# D1 -- the containment function at its edges
# ---------------------------------------------------------------------------

def _pg():
    from server import pathguard
    return pathguard


def test_is_within_inside_and_the_root_itself(world):
    pg = _pg()
    assert pg.is_within(world.root, world.root)
    assert pg.is_within(world.root, world.root / "sub" / "file.txt")
    assert pg.is_within(world.root, world.root / "not-yet" / "made.txt")
    assert pg.is_within(str(world.root) + os.sep, world.root / "inside.txt")


def test_is_within_refuses_the_sibling_prefix_folder(world):
    pg = _pg()
    assert not pg.is_within(world.root, world.sibling / "secret.txt")
    assert not pg.is_within(world.root, world.sibling)
    assert not pg.is_within(world.root, str(world.root) + "-old")


def test_is_within_refuses_dotdot(world):
    pg = _pg()
    assert not pg.is_within(world.root, os.path.join(str(world.root), "..", "outside", "secret.txt"))
    assert not pg.is_within(world.root, world.base)


def test_is_within_refuses_a_junction_pointing_outside(world):
    if world.junction_error:
        pytest.skip(world.junction_error)
    pg = _pg()
    assert not pg.is_within(world.root, world.root / "jn" / "secret.txt")
    assert not pg.is_within(world.root, world.root / "jn")


@pytest.mark.skipif(not WINDOWS, reason="drives and UNC paths are Windows shapes")
def test_is_within_refuses_other_drives_and_unc(world):
    pg = _pg()
    assert not pg.is_within(world.root, _other_drive(world.base) + "\\x\\y.txt")
    assert not pg.is_within(world.root, r"\\server\share\x.txt")
    assert not pg.is_within(r"\\server\share", world.root)


@pytest.mark.skipif(not WINDOWS, reason="case-insensitive file system")
def test_is_within_folds_case_on_windows(world):
    pg = _pg()
    assert pg.is_within(str(world.root).upper(), str(world.root / "sub" / "file.txt").lower())
    assert not pg.is_within(str(world.root).upper(), str(world.sibling).lower())


@pytest.mark.parametrize("bad", [None, "", "\0x"])
def test_is_within_never_says_yes_to_a_broken_input(world, bad):
    pg = _pg()
    assert not pg.is_within(bad, world.root / "inside.txt")
    assert not pg.is_within(world.root, bad)


def test_is_within_on_a_drive_root(world):
    pg = _pg()
    anchor = pathlib.Path(world.root).anchor  # "C:\\" or "/"
    assert pg.is_within(anchor, world.root)


def test_lexical_twin_folds_and_splits_by_component_without_resolving(world):
    pg = _pg()
    assert pg.is_within_lexical(world.root, world.root / "sub" / "file.txt")
    assert pg.is_within_lexical(world.root, world.root)
    assert not pg.is_within_lexical(world.root, world.sibling / "secret.txt")
    assert not pg.is_within_lexical(world.root, str(world.root) + "/../outside")
    assert not pg.is_within_lexical("", world.root)
    if not world.junction_error:
        # Lexical by design: the junction is a name inside the tree.
        assert pg.is_within_lexical(world.root, world.root / "jn" / "secret.txt")
    if WINDOWS:
        assert pg.is_within_lexical(str(world.root).upper(), str(world.root / "sub").lower())


def test_is_safe_path_is_the_d1_function(world):
    """Old callers are fixed at once: ``is_safe_path`` answers exactly as D1."""
    assert not file_context.is_safe_path(str(world.root), str(world.sibling / "secret.txt"))
    assert file_context.is_safe_path(str(world.root), str(world.root / "inside.txt"))


# ---------------------------------------------------------------------------
# may_be_within -- the deny-side answer: "outside" only when every step said so
# ---------------------------------------------------------------------------

def _loopback(path):
    """``\\\\localhost\\C$\\...`` for a local drive path, or None when the share is absent."""
    drive, rest = os.path.splitdrive(str(path))
    if not WINDOWS or len(drive) != 2:
        return None
    unc = "\\\\localhost\\" + drive[0] + "$" + rest
    return unc if os.path.exists(unc) else None


def test_may_be_within_inside_root_and_outside(world):
    pg = _pg()
    assert pg.may_be_within(world.root, world.root)
    assert pg.may_be_within(world.root, world.root / "sub" / "file.txt")
    assert pg.may_be_within(world.root, os.path.join(str(world.base), "outside", "..", "proj", "sub"))
    # the neighbours: outside folders, the sibling prefix folder, and the root's own parent
    assert not pg.may_be_within(world.root, world.sibling)
    assert not pg.may_be_within(world.root, world.outside / "secret.txt")
    assert not pg.may_be_within(world.root, world.base)
    assert not pg.may_be_within(world.root, str(world.root) + "-old")


def test_may_be_within_a_link_into_the_root(world, tmp_path):
    link = tmp_path / "looks-outside"
    try:   # not _make_junction: the world fixture has stood a fake Popen in by now
        if WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(world.root / "sub"), str(link))
        else:
            os.symlink(world.root / "sub", link, target_is_directory=True)
    except OSError as e:
        pytest.skip(f"cannot make a directory link here: {e}")
    pg = _pg()
    assert pg.may_be_within(world.root, link)
    assert pg.may_be_within(world.root, link / "file.txt")
    if not world.junction_error:   # a link inside the root that leads out is outside
        assert not pg.may_be_within(world.root, world.root / "jn")


@pytest.mark.skipif(not WINDOWS, reason="the \\\\?\\ prefix is a Windows spelling")
def test_may_be_within_the_long_path_prefix(world):
    pg = _pg()
    spelled = "\\\\?\\" + str(world.root / "sub")
    assert not pg.is_within(world.root, spelled)      # the allow side cannot compare it ...
    assert pg.may_be_within(world.root, spelled)      # ... the deny side refuses it
    assert pg.may_be_within("\\\\?\\" + str(world.root), world.root / "sub")
    assert not pg.may_be_within(world.root, "\\\\?\\" + str(world.outside))


@pytest.mark.skipif(not WINDOWS, reason="UNC shares are a Windows spelling")
def test_may_be_within_the_loopback_admin_share(world):
    spelled = _loopback(world.root / "sub")
    if spelled is None:
        pytest.skip("the loopback admin share is absent on this machine")
    pg = _pg()
    assert not pg.is_within(world.root, spelled)
    assert pg.may_be_within(world.root, spelled)
    assert not pg.may_be_within(world.root, _loopback(world.outside))


@pytest.mark.skipif(not WINDOWS, reason="the \\\\?\\ prefix is a Windows spelling")
def test_may_be_within_a_root_or_path_not_made_yet(world):
    pg = _pg()
    missing_root = world.base / "wall-not-made"
    # the same tree spelled two ways, nothing made yet: judged by the nearest real folder
    assert pg.may_be_within("\\\\?\\" + str(missing_root), missing_root / "sub")
    assert pg.may_be_within(missing_root, "\\\\?\\" + str(missing_root / "sub"))
    assert pg.may_be_within(world.root, "\\\\?\\" + str(world.root / "not-yet" / "x.txt"))
    # the neighbours: a real folder, and a path not made yet, elsewhere
    assert not pg.may_be_within("\\\\?\\" + str(missing_root), world.outside)
    assert not pg.may_be_within(missing_root, "\\\\?\\" + str(world.base / "wall-not-made-2"))


@pytest.mark.skipif(not WINDOWS, reason="drive letters are a Windows shape")
def test_may_be_within_a_root_on_a_drive_that_is_not_there(world):
    gone = next((f"{c}:" for c in "QRSTUVWXYZ" if not os.path.exists(f"{c}:\\")), None)
    if gone is None:
        pytest.skip("every spare drive letter is in use")
    pg = _pg()
    assert not pg.may_be_within(gone + "\\wall", world.outside)     # a real folder: outside
    assert pg.may_be_within(gone + "\\wall", "\\\\?\\" + gone + "\\wall\\sub")   # nothing real: unclear


def test_may_be_within_a_volume_without_file_ids_is_true(world, monkeypatch):
    """Where a file system gives no file id, identity cannot be judged on that volume."""
    pg = _pg()
    spelled = ("\\\\?\\" + str(world.outside)) if WINDOWS else str(world.outside)
    assert not pg.may_be_within(world.root, spelled)                 # the neighbour
    real_stat = os.stat
    root_key = os.path.normcase(str(world.root))

    def no_ids(p, *a, **k):
        st = real_stat(p, *a, **k)
        if os.path.normcase(str(p)) == root_key:
            return st
        return os.stat_result((st.st_mode, 0, st.st_dev) + tuple(st)[3:])

    monkeypatch.setattr(pg.os, "stat", no_ids)
    assert pg.may_be_within(world.root, spelled)


@pytest.mark.parametrize("bad", [None, "", "\0x"])
def test_may_be_within_cannot_judge_is_true(world, bad):
    pg = _pg()
    assert pg.may_be_within(bad, world.root / "inside.txt")
    assert pg.may_be_within(world.root, bad)


def test_may_be_within_a_stat_that_fails_is_true(world, monkeypatch):
    pg = _pg()
    spelled = ("\\\\?\\" + str(world.outside)) if WINDOWS else str(world.outside)
    assert not pg.may_be_within(world.root, spelled)
    real_stat = os.stat

    def refusing(p, *a, **k):
        if os.path.normcase(str(p)).endswith(os.path.normcase(os.sep + "outside")):
            raise PermissionError(13, "denied")
        return real_stat(p, *a, **k)

    monkeypatch.setattr(pg.os, "stat", refusing)
    assert pg.may_be_within(world.root, spelled)

    def not_found_but_there(p, *a, **k):   # a stat that says "missing" about a path that is there
        if os.path.normcase(str(p)).endswith(os.path.normcase(os.sep + "outside")):
            raise FileNotFoundError(2, "not found")
        return real_stat(p, *a, **k)

    monkeypatch.setattr(pg.os, "stat", not_found_but_there)
    assert os.path.lexists(spelled)
    assert pg.may_be_within(world.root, spelled)

    def broken_realpath(p, *a, **k):
        raise OSError("cannot resolve")

    monkeypatch.setattr(pg.os.path, "realpath", broken_realpath)
    assert pg.may_be_within(world.root, world.outside)


# ---------------------------------------------------------------------------
# D3 -- no path is compared by string prefix anywhere in server/
# ---------------------------------------------------------------------------

# A startswith() call whose source mentions any of these is treated as a
# filesystem-path comparison.
PATH_SHAPE = re.compile(
    r"root|dir|folder|cwd|workspace|realpath|abspath|normpath|normcase|resolve\(|"
    r"os\.sep|os\.path|full_path|abs_path|fpath|\bbase|\bpath\b|_path\b|file|"
    r"candidate|_str\b",
    re.I,
)

# The Stable engine is frozen (CLAUDE.md sec-16) and dormant; its sites are
# listed in the pathguard handback. server/pathguard.py is the one home.
EXEMPT_PREFIXES = ("server/engine/",)
EXEMPT_FILES = {"server/pathguard.py"}

# (file, call source) -> why it is not a filesystem containment check.
ALLOW = {
    ("server/origin_guard.py", "path.startswith(API_PREFIX)"): "URL path",
    ("server/key_vault.py", "os.path.commonpath([root, mine])"):
        "whole-component containment of two realpath+normcase folders, both ways (vault vs project); the module is "
        "standard library only (the loop loads it by path), so it cannot import server.pathguard (postland 2026-11-22)",
    ("server/routes/__init__.py", "path.startswith(prefix)"): "URL path routing",
    ("server/routes/engine_rebuild_agent_capabilities.py", "path.startswith(_PREFIX)"): "URL path",
    ("server/routes/identity.py", "path.startswith(f'{PROFILES_PREFIX}/')"): "URL path",
    ("server/routes/identity.py", "path.startswith(f'{IMPORT_PREFIX}/')"): "URL path",
    ("server/engine_rebuild/confinement/protected_integrity.py", "cur.startswith(base)"):
        "file CONTENT prefix (append-only audit)",
    ("server/engine_rebuild/nested_interpreter.py", "'file'.startswith(name)"): "flag abbreviation",
}


def _is_literal(node):
    if isinstance(node, ast.Constant):
        return True
    return isinstance(node, ast.Tuple) and all(isinstance(e, ast.Constant) for e in node.elts)


def scan_source(text):
    """Every forbidden path-comparison shape in ``text``: (line, source)."""
    hits = []
    for n in ast.walk(ast.parse(text)):
        if not isinstance(n, ast.Call):
            continue
        func = n.func
        if isinstance(func, ast.Attribute) and func.attr == "startswith" and n.args \
                and not _is_literal(n.args[0]):
            src = ast.unparse(n)
            if PATH_SHAPE.search(src):
                hits.append((n.lineno, src))
        elif isinstance(func, ast.Attribute) and func.attr in ("commonprefix", "commonpath"):
            hits.append((n.lineno, ast.unparse(n)))
    return hits


def scan_server():
    files = [p for p in sorted((REPO / "server").rglob("*.py"))
             if "__pycache__" not in p.parts]
    out = []
    for p in files:
        rel = p.relative_to(REPO).as_posix()
        if rel in EXEMPT_FILES or rel.startswith(EXEMPT_PREFIXES):
            continue
        for line, src in scan_source(p.read_text(encoding="utf-8")):
            out.append((rel, line, src))
    return files, out


def test_guard_scanner_flags_the_bug_shapes():
    """Positive control: the scanner is sensitive to every shape it forbids."""
    bad = [
        "ok = full_path.startswith(project_root)",
        "ok = os.path.realpath(p).startswith(os.path.realpath(basedir))",
        "ok = str(resolved).startswith(str(self.project_root))",
        "ok = candidate.startswith(prefix + os.sep)",
        "ok = os.path.commonprefix([a, b]) == a",
        "ok = os.path.commonpath([a, b]) == a",
    ]
    for line in bad:
        assert scan_source(line), line


def test_guard_scanner_passes_non_path_shapes():
    """Negative control: literals and non-path prefixes are not flagged."""
    good = [
        "ok = model_id.startswith(_VERTEX_PREFIX)",
        "ok = name.startswith('.')",
        "ok = line.startswith(('#', '//'))",
        "ok = is_within(root, path)",
    ]
    for line in good:
        assert not scan_source(line), line


@pytest.mark.gate
def test_no_path_is_compared_by_string_prefix_in_server():
    files, hits = scan_server()
    assert len(files) > 100, f"scanner saw only {len(files)} files under server/"
    unexplained = [h for h in hits if (h[0], h[2]) not in ALLOW]
    assert not unexplained, (
        "Compare paths with server.pathguard.is_within (or is_within_lexical), "
        "never by string prefix:\n" + "\n".join(f"{f}:{ln}: {s}" for f, ln, s in unexplained))


@pytest.mark.gate
def test_guard_allow_list_has_no_stale_entries():
    _, hits = scan_server()
    seen = {(f, s) for f, _, s in hits}
    stale = [k for k in ALLOW if k not in seen]
    assert not stale, f"allow-list entries no longer present: {stale}"
