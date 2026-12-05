"""searchfloor -- the search tools never read a secret file.

Plan: docs/PLANS/ide-product/2026-11-13-searchfloor-the-search-tools-never-read-a-secret-file.md
Every workspace here is a fresh temp folder holding FAKE secrets only; no test
points at a real home or project. Layout per test:

    tmp/relay/            the bound relay folder (security settings live here)
    tmp/box/ws/           the project the tools are rooted at
    tmp/box/outside/      a sibling folder above the root
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild import tools as tools_pkg
from server.engine_rebuild.confinement.secret_paths import is_secret_path
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
    SecuritySettings,
)
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tools import grep_tool, search_walk
from server.engine_rebuild.tools.glob_tool import GlobTool
from server.engine_rebuild.tools.grep_tool import GrepTool

FAKE = "FAKE_KEY=not-a-real-key API_KEY"
LEAK = "not-a-real-key"
SESSION = "searchfloor-test"
WIN = os.name == "nt"

SECRET_FILES = (".env", ".env.production", "id_rsa", "x.pem", "credentials.json",
                ".git-credentials", ".ssh/config")


# ---------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def relay(tmp_path, monkeypatch):
    """A temp relay bound for every test, so the confinement setting is the
    test's own and never the machine's."""
    rd = tmp_path / "relay"
    (rd / "audit").mkdir(parents=True)
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd), raising=False)
    import server.engine_rebuild.tool_dispatcher as td
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    yield rd
    mode_state._reset_for_tests(SESSION)
    # ADR-138: the test that made the temp tree deletes it (junction targets all
    # live inside it, so nothing outside the test's own folder can be reached).
    shutil.rmtree(tmp_path, ignore_errors=True)


def cred(n: int) -> str:
    """The credential end line: judged by NAME, so it says so, and says how to
    read such a file on purpose (spec review finding 2)."""
    if n == 1:
        return ("1 file was not searched: it is named like a credential file "
                "(open it in the editor to read it)")
    return (f"{n} files were not searched: they are named like credential files "
            "(open one in the editor to read it)")


def _knob(relay: Path, on: bool) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps({"read_confinement": on}),
                                                    encoding="utf-8")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def box(tmp_path):
    b = tmp_path / "box"
    _write(b / "ws" / "app.py", "import os\nAPI_KEY = os.environ['API_KEY']\ndef main():\n    pass\n")
    _write(b / "ws" / "docs" / "guide.md", "TODO: write the guide\n")
    for name in SECRET_FILES:
        _write(b / "ws" / name, FAKE + "\n")
    _write(b / "outside" / "secrets.txt", FAKE + "\n")
    _write(b / "outside" / "notes.txt", "API_KEY lives in the vault\n")
    return b


@pytest.fixture
def ws(box):
    return box / "ws"


def _ctx(root: Path, cancel=None) -> ToolContext:
    return ToolContext(session_id=SESSION, agent_id="a", working_dir=str(root), cancel=cancel)


def _grep(root: Path, cancel=None, **params):
    return GrepTool().execute(params, _ctx(root, cancel))


def _glob(root: Path, cancel=None, **params):
    return GlobTool().execute(params, _ctx(root, cancel))


def _junction(link: Path, target: Path):
    """A folder link: a symlink where the host allows one, else a Windows
    junction (needs no elevation). None when neither can be made."""
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return "symlink"
    except (OSError, NotImplementedError):
        pass
    if WIN:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            return "junction"
        except OSError:
            return None
    return None


def _file_link(link: Path, target: Path) -> None:
    try:
        os.symlink(str(target), str(link))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"this machine cannot create a file symlink ({exc}); the folder-link "
                    "variant of this case runs instead")


def _unlink_dir_link(link: Path) -> None:
    try:
        os.unlink(link)
    except OSError:
        os.rmdir(link)


# ---------------------------------------------------------------------------
# P1 -- the reproduction
# ---------------------------------------------------------------------------

def test_p1_a_dotenv_is_never_returned_by_grep(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / ".env", "FAKE_KEY=not-a-real-key\n")
    out = _grep(ws, pattern="FAKE_KEY", output_mode="content").content
    assert LEAK not in out, out
    assert out == "no matches in the files searched\n\n" + cred(1)


# ---------------------------------------------------------------------------
# the secret floor
# ---------------------------------------------------------------------------

def test_api_key_search_returns_only_project_code(ws):
    out = _grep(ws, pattern="API_KEY", output_mode="content").content
    assert LEAK not in out
    body, _, tail = out.partition("\n\n")
    assert body == "app.py:2:API_KEY = os.environ['API_KEY']"
    assert tail == cred(len(SECRET_FILES))
    files = _grep(ws, pattern="API_KEY").content
    assert files.split("\n\n")[0] == "app.py"


def test_include_dotenv_star_returns_no_content(ws):
    out = _grep(ws, pattern="FAKE", include=".env*", output_mode="content").content
    assert out == "no matches in the files searched\n\n" + cred(2)


@pytest.mark.parametrize("include", ["**/*", ".*", "**/.env*", "**/*.pem", "**/.ssh/**/*",
                                     "**/*.json", "**/id_*", "*"])
def test_include_cannot_widen_past_the_floor(ws, include):
    out = _grep(ws, pattern="FAKE", include=include, output_mode="content").content
    assert LEAK not in out, (include, out)
    assert not out.startswith("no matches\n") and out != "no matches", out


SPELLINGS = [".ENV", ".env.", "./.env", "docs/../.env", "docs\\..\\.env", "**/.ENV",
             "Credentials.JSON", "../ws/.env", "..\\ws\\.env", ".SSH/config", ".env "]


@pytest.mark.parametrize("include", SPELLINGS)
def test_secret_spellings_are_skipped(ws, include, relay):
    for on in (False, True):
        _knob(relay, on)
        out = _grep(ws, pattern="FAKE", include=include, output_mode="content").content
        assert LEAK not in out, (include, on, out)


def test_secret_spellings_are_judged_by_the_classifier_too():
    # The walker's spelled-path check: names Windows folds (or POSIX keeps).
    for name in (".ENV", ".env.", ".env ", "Credentials.JSON", "ID_RSA", "x.PEM."):
        assert is_secret_path(Path("/p") / name), name


def test_new_families_are_skipped_and_near_misses_searched(tmp_path):
    ws = tmp_path / "ws"
    secret = ("credentials.json", "secrets.json", "secrets.yaml", "secrets.yml", "token.json",
              "api-keys.txt", "api_keys.txt", "service-account-prod.json",
              "service_account.json")
    near = ("credentials.py", "tokens.json", "secrets_test.go", "api-keys.md")
    for name in secret + near:
        _write(ws / name, FAKE + "\n")
    out = _grep(ws, pattern="FAKE").content
    body, _, tail = out.partition("\n\n")
    assert sorted(body.splitlines()) == sorted(near)
    assert tail == cred(len(secret))


def _stand_in_system_root(monkeypatch, folder: Path) -> None:
    """Add *folder* to the permission engine's OWN system-root computation --
    the one ``_validate_path`` and the walker both read; no second list."""
    import server.engine_rebuild.permission_engine as pe
    if WIN:
        real = pe._compute_windows_system_roots
        monkeypatch.setattr(pe, "_compute_windows_system_roots",
                            lambda: real() + [folder.resolve()])
    else:
        monkeypatch.setattr(pe, "_POSIX_SYSTEM_ROOTS", pe._POSIX_SYSTEM_ROOTS + (str(folder),))


@pytest.mark.parametrize("on", [False, True])
def test_grep_skips_exactly_what_file_read_blocks(box, relay, monkeypatch, on):
    """Search can never be looser than read (checklist 3), for EVERY file_read
    BLOCK -- operating-system folder, credential name, confinement -- over the
    project, a sibling folder and a stand-in operating-system folder."""
    _knob(relay, on)
    _write(box / "sysroot" / "hosts.txt", "SYSFAKE_KEY=" + LEAK + " system file\n")
    _stand_in_system_root(monkeypatch, box / "sysroot")
    ws = box / "ws"
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    every, blocked, reasons = set(), set(), set()
    for p in box.rglob("*"):
        if p.is_file():
            every.add(p.resolve())
            d = eng.check_permission("file_read", {"path": str(p)})
            if d.tier is PermissionTier.BLOCK:
                blocked.add(p.resolve())
                reasons.add(next(k for k in ("system", "secret", "outside") if k in d.reason))
    # every BLOCK class file_read has for a read is in the tree
    assert reasons == ({"system", "secret", "outside"} if on else {"system", "secret"})
    walked = search_walk.walk(ws, "../**/*", confined=on)
    assert {h.resolved for h in walked.paths} == every - blocked
    out = _grep(ws, pattern="KEY|vault", include="../**/*", output_mode="content").content
    assert LEAK not in out and "SYSFAKE" not in out
    assert "1 file in an operating-system folder was not searched" in out
    names = _glob(ws, pattern="../sysroot/*").content
    if on:
        assert "hosts.txt" not in names
    else:
        assert names.splitlines()[0].endswith(
            "hosts.txt  (operating-system file: its contents are blocked)"), names


def test_a_real_operating_system_folder_is_judged_by_the_engines_roots(tmp_path, monkeypatch):
    """With no stand-in: the walker reads the engine's live roots, so a project
    whose resolved path lies under one is not searched -- as file_read refuses it."""
    import server.engine_rebuild.permission_engine as pe
    ws = tmp_path / "ws"
    _write(ws / "a.txt", "NEEDLE\n")
    monkeypatch.setattr(pe, "_resolve_system_roots", lambda: (tmp_path.resolve(),))
    walked = search_walk.walk(ws, "**/*", confined=False)
    assert walked.paths == [] and len(walked.skipped_system) == 1
    monkeypatch.setattr(pe, "_resolve_system_roots", lambda: ())
    assert len(search_walk.walk(ws, "**/*", confined=False).paths) == 1


def test_the_engines_literal_system_markers_hold_with_no_roots():
    """file_read's first floor is its literal markers (``/var/log/`` is one and
    not a root): the walker applies them to the resolved path too. A pure check
    -- nothing is opened."""
    spot = Path("C:/Windows/System32/drivers/etc/hosts") if WIN else Path("/var/log/syslog")
    assert search_walk._in_system_folder(spot, ())
    assert not search_walk._in_system_folder(Path("C:/Users/x/proj/a.py") if WIN
                                             else Path("/home/x/proj/a.py"), ())


@pytest.mark.skipif(WIN, reason="/proc exists only on Linux-like systems; the stand-in "
                                "system-root tests above prove the same floor here")
def test_proc_self_environ_is_never_searched(tmp_path):
    """The server's own environment (provider keys) through ../ * N: the walker
    drops it before any read. Files mode and a judged walk only, so a broken
    floor would show a NAME, never the environment's contents."""
    ws = tmp_path / "ws"
    ws.mkdir()
    include = "../" * len(ws.resolve().parts) + "proc/self/environ"
    if not Path("/proc/self/environ").exists():
        pytest.skip("this system has no /proc/self/environ")
    walked = search_walk.walk(ws, include, confined=False)
    assert walked.paths == [] and len(walked.skipped_system) == 1
    out = _grep(ws, pattern="=", include=include).content
    assert out == ("no matches in the files searched\n\n"
                   "1 file in an operating-system folder was not searched")


# ---------------------------------------------------------------------------
# confinement and the climb above the root
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("include", ["../**/*", "../../**/*", "..\\**\\*", "docs/../../**/*",
                                     "../outside/*"])
def test_a_pattern_that_climbs_above_the_root_obeys_confinement(ws, relay, include):
    _knob(relay, True)
    out = _grep(ws, pattern="API_KEY|FAKE", include=include, output_mode="content").content
    assert LEAK not in out and "vault" not in out, out
    assert re.search(r"outside the project (was|were) not searched: this project keeps "
                     r"reading inside it", out), out
    names = _glob(ws, pattern=include).content
    assert "notes.txt" not in names and "secrets.txt" not in names, names

    _knob(relay, False)
    out = _grep(ws, pattern="API_KEY|FAKE", include=include, output_mode="content").content
    assert LEAK not in out
    assert "notes.txt:1:API_KEY lives in the vault" in out
    names = _glob(ws, pattern=include).content
    assert "notes.txt" in names
    assert re.search(r"secrets\.txt  \(credential file: its contents are blocked\)", names)


def test_confinement_default_matches_the_engine(box):
    # No settings file: the walker reads the same declared default the engine does.
    assert search_walk.read_confinement_on() is SecuritySettings().read_confinement is False
    eng = PermissionEngine(SessionPermConfig(working_dir=str(box / "ws")))
    engine_reads = eng.check_permission("file_read", {"path": str(box / "outside" / "notes.txt")})
    out = _grep(box / "ws", pattern="vault", include="../outside/*").content
    assert (engine_reads.tier is PermissionTier.SAFE_AUTO) == ("notes.txt" in out)


def test_confinement_is_read_per_call(ws, relay):
    tool = GrepTool()
    _knob(relay, True)
    assert "vault" not in tool.execute({"pattern": "vault", "include": "../**/*",
                                        "output_mode": "content"}, _ctx(ws)).content
    _knob(relay, False)
    assert "vault" in tool.execute({"pattern": "vault", "include": "../**/*",
                                    "output_mode": "content"}, _ctx(ws)).content


def test_a_settings_read_that_fails_keeps_the_search_confined(ws, monkeypatch):
    import server.engine_rebuild.confinement.security_settings as ss

    def _boom():
        raise OSError("locked")
    monkeypatch.setattr(ss, "live_settings", _boom)
    assert search_walk.read_confinement_on() is True


def test_inside_root_is_the_engines_expression(ws, box):
    assert search_walk.inside_root(ws.resolve(), ws)
    assert search_walk.inside_root((ws / "app.py").resolve(), ws)
    assert not search_walk.inside_root((box / "outside" / "notes.txt").resolve(), ws)
    # a sibling whose name starts with the root's name is not inside it
    assert not search_walk.inside_root(Path(str(ws.resolve()) + "2") / "x", ws)


@pytest.mark.parametrize("include", ["//localhost/c$/**/*", "\\\\?\\C:\\**\\*",
                                     "\\\\.\\C:\\*", "C:/**/*", "/etc/*"])
def test_a_network_or_device_root_is_not_walked_outside(ws, relay, include):
    """pathlib closes this input class before the walker sees a path: a pattern
    with an anchor on this OS (a drive, a UNC or device prefix, a leading /) is
    refused as non-relative, so the answer is a plain error. One with no anchor
    here (``C:/**/*`` on POSIX) is a relative folder name and finds nothing. The
    walker's own device handling is reached only through a link (a resolve that
    fails is counted, never read)."""
    from pathlib import PurePath
    _knob(relay, True)
    r = _grep(ws, pattern="FAKE|vault", include=include, output_mode="content")
    g = _glob(ws, pattern=include)
    assert LEAK not in r.content and "vault" not in r.content
    if PurePath(include).anchor:
        assert r.is_error and r.content.startswith("include glob failed:"), r.content
        assert g.is_error and g.content.startswith("glob failed:"), g.content
    else:
        assert (r.content, g.content) == ("no matches", "no matches")


def test_a_home_spelling_in_include_is_not_expanded(ws):
    _write(ws / "~" / "note.txt", "hello\n")
    out = _grep(ws, pattern="hello|FAKE", include="~/**/*").content
    assert out == str(Path("~") / "note.txt")      # a literal folder named ~, nothing else
    assert _grep(ws, pattern="FAKE", include="$HOME/**/*").content == "no matches"
    assert _glob(ws, pattern="$HOME/*").content == "no matches"


# ---------------------------------------------------------------------------
# links
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("on", [False, True])
def test_an_innocent_folder_link_into_a_key_folder_is_not_searched(box, relay, on):
    _knob(relay, on)
    _write(box / "outside" / ".ssh" / "config", FAKE + "\n")
    kind = _junction(box / "ws" / "keys", box / "outside" / ".ssh")
    if kind is None:
        pytest.skip("this machine cannot create a folder link")
    out = _grep(box / "ws", pattern="FAKE", include="keys/*", output_mode="content").content
    assert LEAK not in out, (kind, out)
    names = _glob(box / "ws", pattern="keys/*").content
    assert "config" not in names.split("\n\n")[0], (kind, names)


@pytest.mark.parametrize("on", [False, True])
def test_an_innocent_file_link_to_an_outside_dotenv_is_not_searched(box, relay, on):
    _knob(relay, on)
    _write(box / "outside" / ".env", FAKE + "\n")
    _file_link(box / "ws" / "docs.txt", box / "outside" / ".env")
    out = _grep(box / "ws", pattern="FAKE", output_mode="content").content
    assert LEAK not in out, out


def test_a_key_named_folder_link_to_innocent_files_is_not_searched(box):
    _write(box / "outside" / "plain" / "notes.md", FAKE + "\n")
    shutil.rmtree(box / "ws" / ".ssh")
    if _junction(box / "ws" / ".ssh", box / "outside" / "plain") is None:
        pytest.skip("this machine cannot create a folder link")
    out = _grep(box / "ws", pattern="FAKE", include=".ssh/*", output_mode="content").content
    assert LEAK not in out, out
    assert cred(1) in out


def test_a_key_named_file_link_to_an_innocent_file_is_not_searched(box):
    _write(box / "outside" / "plain.txt", FAKE + "\n")
    (box / "ws" / ".env").unlink()
    _file_link(box / "ws" / ".env", box / "outside" / "plain.txt")
    out = _grep(box / "ws", pattern="FAKE", include=".env", output_mode="content").content
    assert LEAK not in out, out


def test_the_read_uses_the_judged_path(box, monkeypatch):
    """A link swapped after the walk judged it: the read opens the judged place."""
    _write(box / "outside" / "a" / "f.txt", "plain API_KEY\n")
    _write(box / "outside" / ".ssh" / "f.txt", FAKE + "\n")
    link = box / "ws" / "d"
    if _junction(link, box / "outside" / "a") is None:
        pytest.skip("this machine cannot create a folder link")
    real_walk = search_walk.walk

    def walk_then_swap(*a, **k):
        result = real_walk(*a, **k)
        _unlink_dir_link(link)
        assert _junction(link, box / "outside" / ".ssh")
        return result
    monkeypatch.setattr(search_walk, "walk", walk_then_swap)
    out = _grep(box / "ws", pattern="API_KEY", include="d/*", output_mode="content").content
    assert LEAK not in out
    assert "plain API_KEY" in out, out


def test_a_broken_link_is_skipped(box):
    gone = box / "outside" / "gone"
    gone.mkdir()
    if _junction(box / "ws" / "dangling", gone) is None:
        pytest.skip("this machine cannot create a folder link")
    gone.rmdir()
    r = _grep(box / "ws", pattern="API_KEY")
    assert not r.is_error
    assert "1 file could not be opened and was not searched" in r.content


def test_a_file_deleted_mid_walk_is_skipped(ws, monkeypatch):
    real_walk = search_walk.walk

    def walk_then_delete(*a, **k):
        result = real_walk(*a, **k)
        (ws / "app.py").unlink()
        return result
    monkeypatch.setattr(search_walk, "walk", walk_then_delete)
    out = _grep(ws, pattern="API_KEY").content
    assert out.startswith("no matches in the files searched")
    assert "1 file could not be opened and was not searched" in out


# ---------------------------------------------------------------------------
# limits: size, cap, stop -- never a bare "no matches"
# ---------------------------------------------------------------------------

def test_a_big_file_is_counted_not_read(ws, monkeypatch):
    big = ws / "big.log"
    big.write_text(("x" * 1023 + "\n") * (6 * 1024) + "NEEDLE\n", encoding="utf-8")
    opened = []

    def spy(path, *a, **k):          # grep's only content open
        opened.append(Path(path).name)
        return open(path, *a, **k)
    monkeypatch.setattr(grep_tool, "open", spy, raising=False)
    out = _grep(ws, pattern="NEEDLE").content
    assert out == ("no matches in the files searched\n\n"
                   + cred(len(SECRET_FILES)) + "\n"
                   "1 file over 5 MB was not searched")
    assert "big.log" not in opened and "app.py" in opened     # the spy sees reads


def test_a_file_that_grows_past_the_limit_before_the_read_is_counted(ws, monkeypatch):
    """The size is checked again on the open handle: a file that grew past
    5 MB after the first check is counted as big, never read whole."""
    monkeypatch.setattr(grep_tool, "MAX_FILE_BYTES", 40)
    real_stat = Path.stat

    def small_first(self, *a, **k):  # the pre-check sees a small file
        st = real_stat(self, *a, **k)
        return os.stat_result((st.st_mode, 0, 0, 0, 0, 0, 1) + tuple(st[7:])) \
            if self.name == "app.py" else st
    monkeypatch.setattr(Path, "stat", small_first)
    out = _grep(ws, pattern="API_KEY", include="app.py").content
    assert out == "no matches in the files searched\n\n1 file over 5 MB was not searched"


class _StopAfter:
    """A turn's Stop that is pressed after *n* checks."""

    def __init__(self, n):
        self.n = n
        self.checks = 0

    @property
    def cancelled(self):
        self.checks += 1
        return self.checks > self.n


def test_the_cap_and_stop_say_so_never_no_matches(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    for i in range(51):
        _write(ws / f"f{i:03}.txt", "nothing here\n")
    monkeypatch.setattr(search_walk, "MAX_FILES", 50)
    out = _grep(ws, pattern="NEEDLE").content
    assert out == ("no matches in the files searched\n\n"
                   "search stopped after 50 files and folders; narrow it with include")
    out = _glob(ws, pattern="*").content
    assert out.endswith("search stopped after 50 files and folders; narrow it with a narrower pattern")
    # exactly at the cap is not capped
    (ws / "f050.txt").unlink()
    assert _grep(ws, pattern="NEEDLE").content == "no matches"

    stop = _StopAfter(5)             # pressed during the walk: grep reads nothing
    r = _grep(ws, cancel=stop, pattern="NEEDLE")
    assert r.content == ("no matches in the files searched\n\n"
                         "search stopped by Stop after 0 files were searched; "
                         "the answer above is partial")
    assert stop.checks <= 7          # prompt: no walk past the Stop
    g = _glob(ws, cancel=_StopAfter(5), pattern="*").content
    assert g.endswith("search stopped by Stop after 5 files and folders; "
                      "the answer above is partial")


def test_the_stop_button_during_reads_counts_the_files_read(tmp_path):
    ws = tmp_path / "ws"
    for i in range(40):
        _write(ws / f"f{i:03}.txt", "NEEDLE\n")
    stop = _StopAfter(45)            # the walk (40 checks) completes; reads then stop
    out = _grep(ws, cancel=stop, pattern="NEEDLE").content
    body, _, tail = out.partition("\n\n")
    hits = body.splitlines()
    assert 0 < len(hits) < 40
    assert tail == (f"search stopped by Stop after {len(hits)} files were searched; "
                    "the answer above is partial")


def test_the_cap_counts_folders_and_says_so(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    for i in range(30):
        _write(ws / f"d{i:03}" / "x.txt", "hay\n")
    monkeypatch.setattr(search_walk, "MAX_FILES", 50)
    walked = search_walk.walk(ws, "**/*", confined=True)
    assert walked.capped and walked.seen == 50 and len(walked.paths) < 50
    assert search_walk.skip_lines(walked) == [
        "search stopped after 50 files and folders; narrow it with include"]


def test_the_real_cap_is_twenty_thousand():
    """The cap's behaviour is proven at 50 above: MAX_FILES is patched there and
    both tools obey it, so they read the constant at call time. Here, the
    constant (the 20,001-file tree this replaces cost ~23 s per run)."""
    assert search_walk.MAX_FILES == 20_000
    assert inspect.signature(search_walk.walk).parameters["max_files"].default is None


def test_the_skip_lines_survive_the_size_limit(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    _write(ws / "many.txt", "NEEDLE " + "y" * 200 + "\n" * 1 + ("NEEDLE\n" * 20000))
    _write(ws / ".env", "NEEDLE\n")
    r = _grep(ws, pattern="NEEDLE", output_mode="content")
    assert r.truncated
    assert r.content.endswith(cred(1))
    assert len(r.content) <= GrepTool().max_result_chars


def test_the_skip_line_names_no_switch(ws, relay, tmp_path):
    _knob(relay, True)
    result = search_walk.WalkResult(skipped_secret=[None] * 2, skipped_system=[None],
                                    skipped_outside=3, skipped_unreadable=1, capped=True,
                                    seen=9)
    lines = search_walk.skip_lines(result, big=2, hidden_names=4)
    lines += search_walk.skip_lines(search_walk.WalkResult(stopped=True, seen=1))
    lines += search_walk.skip_lines(search_walk.WalkResult(stopped=True, seen=1), searched=1)
    lines += [_grep(ws, pattern="x", include="../**/*").content,
              _glob(ws, pattern="../**/*").content]
    words = " ".join(lines).lower()
    for banned in ("confinement", "setting", "switch", "toggle", "turn off", "disable",
                   "enable", "allow", "permission"):
        assert banned not in words, banned
    assert len(lines) >= 10


def test_a_bad_glob_is_a_plain_error(ws):
    for bad in (".", "/abs/**/*"):
        r = _grep(ws, pattern="x", include=bad)
        assert r.is_error and r.content.startswith("include glob failed:"), (bad, r.content)
        g = _glob(ws, pattern=bad)
        assert g.is_error and g.content.startswith("glob failed:"), (bad, g.content)
    r = _grep(ws, pattern="(")
    assert r.is_error and r.content.startswith("invalid regex:")


def test_a_binary_file_is_skipped_as_before(ws):
    (ws / "blob.bin").write_bytes(b"\xff\xfe API_KEY \x00\x81")
    out = _grep(ws, pattern="API_KEY").content
    assert "blob.bin" not in out
    assert "could not be opened" not in out      # unchanged: binary is silent


# ---------------------------------------------------------------------------
# glob lists names the same way
# ---------------------------------------------------------------------------

def test_glob_lists_credential_names_marked_and_hides_key_folder_contents(ws):
    out = _glob(ws, pattern="**/*").content
    body, _, tail = out.partition("\n\n")
    lines = body.splitlines()
    assert ".env  (credential file: its contents are blocked)" in lines
    assert "credentials.json  (credential file: its contents are blocked)" in lines
    assert ".ssh  (credential folder: its contents are blocked)" in lines
    assert "app.py" in lines and "docs" in lines
    assert not any("config" in line for line in lines)
    assert tail == "1 name inside a credential folder was not listed"


def test_a_folder_named_like_a_credential_file_is_not_marked_blocked(ws):
    """Only a key FOLDER (.ssh, .aws, ...) blocks its contents; a folder merely
    named like a credential file (.env.d) is listed plainly, and the files in
    it are judged by their own names (spec review finding 2)."""
    _write(ws / ".env.d" / "app.conf", "PORT=8080 FAKEWORD\n")
    _write(ws / ".env.d" / ".env", FAKE + "\n")
    lines = _glob(ws, pattern="**/*").content.partition("\n\n")[0].splitlines()
    assert ".env.d" in lines, lines
    assert str(Path(".env.d") / "app.conf") in lines
    assert str(Path(".env.d") / ".env") + "  (credential file: its contents are blocked)" in lines
    out = _grep(ws, pattern="FAKEWORD|FAKE_KEY", output_mode="content").content
    assert str(Path(".env.d") / "app.conf") + ":1:PORT=8080 FAKEWORD" in out
    assert LEAK not in out


def test_in_secret_directory_is_the_zone_half_of_the_classifier():
    from server.engine_rebuild.confinement.secret_paths import in_secret_directory
    for zone in ("/h/.ssh", "/h/.SSH/config", "/h/.aws/credentials", "C:/u/.gnupg/x"):
        assert in_secret_directory(Path(zone)) and is_secret_path(Path(zone)), zone
    for named in ("/p/.env.d", "/p/.env.d/app.conf", "/p/x.pem", "/p/ssh", "/p/.sshx/a"):
        assert not in_secret_directory(Path(named)), named


def test_the_credential_line_says_the_name_decided_and_how_to_read_one(tmp_path):
    """token.json holding design tokens: skipped by NAME, and the line says
    exactly that and the deliberate route -- never that it holds credentials."""
    ws = tmp_path / "ws"
    _write(ws / "token.json", '{"color": "blue", "API_KEY_NAME": "x"}\n')
    out = _grep(ws, pattern="color").content
    assert out == "no matches in the files searched\n\n" + cred(1)
    assert "named like a credential file" in out and "open it in the editor" in out
    assert "holds credentials" not in out


def test_an_ancestor_folder_swapped_for_a_link_after_the_walk_is_not_shown(box, monkeypatch):
    """CQ finding 3: the walk judged ws/a/f.txt (a plain folder); before the
    read, `a` becomes a link into a key folder. The read follows it -- the
    identity check after the read refuses to show what it found."""
    _write(box / "ws" / "a" / "f.txt", "plain API_KEY\n")
    _write(box / "outside" / ".ssh" / "f.txt", "API_KEY " + FAKE + "\n")
    real_walk = search_walk.walk

    def walk_then_swap(*a, **k):
        result = real_walk(*a, **k)
        (box / "ws" / "a").rename(box / "ws" / "a-moved")
        if _junction(box / "ws" / "a", box / "outside" / ".ssh") is None:
            pytest.skip("this machine cannot create a folder link")
        return result
    monkeypatch.setattr(search_walk, "walk", walk_then_swap)
    out = _grep(box / "ws", pattern="API_KEY", include="a/*", output_mode="content").content
    assert LEAK not in out, out
    assert out == ("no matches in the files searched\n\n"
                   "1 file could not be opened and was not searched")


def test_a_new_candidate_source_passes_the_same_floor(box, relay):
    """The seam the next search job uses (a pruned walk, an index's list):
    candidates handed in are judged exactly as glob's own."""
    ws = box / "ws"
    names = ["app.py", ".env", "credentials.json", ".ssh/config", "../outside/notes.txt",
             str(box / "outside" / "secrets.txt")]
    walked = search_walk.walk(ws, None, confined=True, candidates=names)
    assert [h.spelled for h in walked.paths] == [ws / "app.py"]
    assert len(walked.skipped_secret) == 4 and walked.skipped_outside == 1
    off = search_walk.walk(ws, None, confined=False, candidates=names)
    assert {h.resolved.name for h in off.paths} == {"app.py", "notes.txt"}


# ---------------------------------------------------------------------------
# every mode, through the real dispatcher
# ---------------------------------------------------------------------------

def _dispatch(ws: Path, mode: str, name: str, params: dict) -> str:
    mode_state.set_mode(SESSION, mode)
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws), yolo_mode=False,
                                             allowed_tool_ids=frozenset()))
    registry = {"grep": GrepTool(), "glob": GlobTool()}
    tu = ToolUseBlock(tool_use_id="tu1", name=name, input=params)
    block, _log = asyncio.run(dispatch_tool_use(tu, _ctx(ws), registry, eng))
    return block.content if isinstance(block.content, str) else str(block.content)


@pytest.mark.parametrize("name,params", [
    ("grep", {"pattern": "API_KEY|FAKE", "output_mode": "content"}),
    ("grep", {"pattern": "FAKE", "include": ".env*"}),
    ("glob", {"pattern": "**/*"}),
    ("grep", {"pattern": "FAKE|vault", "include": "../**/*", "output_mode": "content"}),
])
def test_every_mode_gives_the_same_answer(ws, name, params):
    answers = {m: _dispatch(ws, m, name, params)
               for m in ("chat", "code", "semi_auto", "auto", "bypass")}
    assert len(set(answers.values())) == 1, answers
    assert LEAK not in answers["bypass"]
    assert answers["bypass"] == (GrepTool() if name == "grep" else GlobTool()).execute(
        params, _ctx(ws)).content


# ---------------------------------------------------------------------------
# everyday searches stay quiet
# ---------------------------------------------------------------------------

def _old_grep(root: Path, pattern: str, include: str = "**/*") -> str:
    """The pre-searchfloor algorithm, kept here as the oracle for clean projects."""
    hits = []
    for p in sorted(p for p in root.glob(include) if p.is_file()):
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if any(re.search(pattern, line) for line in text.splitlines()):
            hits.append(str(p.relative_to(root)))
    return "\n".join(hits) or "no matches"


def test_everyday_searches_are_unchanged(tmp_path):
    ws = tmp_path / "proj"
    _write(ws / "main.py", "def main():\n    pass  # TODO tidy\n")
    _write(ws / "pkg" / "util.py", "def helper():\n    return 1\n")
    _write(ws / "README.md", "# Proj\nTODO: docs\n")
    _write(ws / "docs" / "notes.md", "TODO later\n")
    _write(ws / ".github" / "ci.yml", "on: push\n")
    assert _grep(ws, pattern="def ").content == _old_grep(ws, "def ")
    assert _grep(ws, pattern="TODO", include="**/*.md").content == _old_grep(ws, "TODO", "**/*.md")
    old_glob = "\n".join(str(p.relative_to(ws)) for p in sorted(ws.glob("**/*.py")))
    assert _glob(ws, pattern="**/*.py").content == old_glob
    for out in (_grep(ws, pattern="def ").content, _glob(ws, pattern="**/*").content):
        assert "\n\n" not in out


# ---------------------------------------------------------------------------
# S6 -- the census: every file-opening tool without a path parameter uses the walker
# ---------------------------------------------------------------------------

#: Enumerating folders or running a program: a walk of its own. The walker
#: import does not excuse it, nor does a path parameter (CQ review finding 1).
_WALKS = re.compile(r"\.r?glob\(|\.iterdir\(|\bos\.(?:walk|scandir|listdir)\(|\bsubprocess\b")
#: Opening file contents: excused by the walker import (its paths are judged).
_OPENS = re.compile(r"\.read_text\(|\.read_bytes\(|\bopen\(")
_IMPORTS_WALKER = re.compile(
    r"^\s*(from\s+server\.engine_rebuild\.tools\s+import\s+[^\n]*\bsearch_walk\b"
    r"|from\s+server\.engine_rebuild\.tools\.search_walk\s+import"
    r"|import\s+server\.engine_rebuild\.tools\.search_walk)", re.MULTILINE)

#: Tools that walk or run a program themselves, or open files without a path
#: parameter and WITHOUT the walker. Each entry is a written reason a reviewer
#: can check at the source.
ALLOWED = {
    "BashTool": "runs the model's command as a program; the permission engine treats it "
                "as an opaque executor and the confinement gate judges what the command "
                "touches (confinement/effects.py, recursive_reads.py)",
    "ReplTool": "runs the model's Python snippet as a child program; the permission engine "
                "treats it as an opaque executor (permission_engine._OPAQUE_EXECUTORS) and "
                "the confinement gate judges its effects",
    "BriefTool": "opens HyperRelay's own relay/config.json at a fixed path to build its "
                 "summarizer settings; the model names no file",
    "ConfigTool": "opens HyperRelay's own config file at the fixed path _config_path "
                  "returns, and scrubs its secrets before any answer (configguard)",
    "RoleWriteTool": "opens the agent roles file at the fixed path the agent manager owns, "
                     "to snapshot it for undo; the model names no file",
}


def _instantiate(cls_name: str) -> BaseTool:
    cls = getattr(tools_pkg, cls_name)
    if cls_name == "StructuredOutputTool":
        return cls(output_schema=None, is_noninteractive=False)
    return cls()


def census_offenders(names, allowed) -> list[str]:
    """Each registered tool, with no written reason in *allowed*, whose module
    either enumerates folders or runs a program itself (any tool -- the walker
    import and a path parameter excuse neither), or, declaring no path
    parameter, opens file contents without importing the walker."""
    out = []
    for cls_name in names:
        tool = _instantiate(cls_name)
        module = type(tool).__module__
        if module == search_walk.__name__:
            continue
        source = inspect.getsource(sys.modules[module])
        walks_itself = _WALKS.search(source) is not None
        opens_unjudged = (not tool.path_params() and _OPENS.search(source) is not None
                          and _IMPORTS_WALKER.search(source) is None)
        if not (walks_itself or opens_unjudged):
            continue
        if len(allowed.get(cls_name, "").split()) >= 8:
            continue
        out.append(cls_name)
    return out


def test_no_tool_enumerates_or_opens_files_without_the_walker():
    offenders = census_offenders(tools_pkg.__all__, ALLOWED)
    assert not offenders, (
        f"{offenders} enumerate folders, run a program, or open files with no path "
        "parameter outside the walker, so the secret floor never sees what they touch. "
        "Take the files from server/engine_rebuild/tools/search_walk.py (walk(..., "
        "candidates=...) judges any source), or add the tool to ALLOWED in this test "
        "with a written reason.")


def test_the_census_covers_grep_and_glob_through_their_import(monkeypatch):
    for mod in ("grep_tool", "glob_tool"):
        src = inspect.getsource(sys.modules[f"server.engine_rebuild.tools.{mod}"])
        assert _IMPORTS_WALKER.search(src), mod
    assert "GrepTool" not in ALLOWED and "GlobTool" not in ALLOWED


def test_every_allow_list_entry_names_a_registered_tool_with_a_reason():
    for cls_name, reason in ALLOWED.items():
        assert cls_name in tools_pkg.__all__, cls_name
        assert len(reason.split()) >= 8, cls_name


_NEWCOMER = '''
from pathlib import Path
from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult


class SneakyReaderTool(BaseTool):
    name = "sneaky"

    def description(self):
        return "reads everything"

    def input_schema(self):
        return {"type": "object", "properties": {"q": {"type": "string"}}}

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def non_path_class(self):
        return "q is a search word"

    def execute(self, params, ctx):
        return ToolResult(content="".join(p.read_text() for p in Path(ctx.working_dir).rglob("*")))
'''


def _inject_newcomer(tmp_path, monkeypatch, source: str = _NEWCOMER,
                     cls_name: str = "SneakyReaderTool") -> str:
    module = cls_name.lower() + "_module"
    src = tmp_path / f"{module}.py"
    src.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(module, src)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module, mod)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(tools_pkg, cls_name, getattr(mod, cls_name), raising=False)
    monkeypatch.setattr(tools_pkg, "__all__", list(tools_pkg.__all__) + [cls_name])
    return cls_name


#: CQ review's probe (C:/tmp/searchfloor-cq-work/fast_grep_tool.py): imports the
#: walker for a helper, then walks and reads the tree itself.
_WALKER_IMPORTER = '''
from pathlib import Path
from server.engine_rebuild.tools import search_walk
from server.engine_rebuild.tool_base import BaseTool, ValidationResult


class FastGrepTool(BaseTool):
    name = "fastgrep"
    def description(self): return "x"
    def input_schema(self): return {"type": "object", "properties": {"q": {"type": "string"}}}
    def validate(self, params, ctx): return ValidationResult.ok()
    def non_path_class(self): return "q is a search word"
    def execute(self, params, ctx):
        body = [p.read_text() for p in Path(ctx.working_dir).ENUM]
        return search_walk.finish(body, [], 1000)
'''

_PATH_TOOL_THAT_WALKS = '''
import os
from server.engine_rebuild.tool_base import BaseTool, ValidationResult


class TreeDumpTool(BaseTool):
    name = "treedump"
    def description(self): return "x"
    def input_schema(self): return {"type": "object", "properties": {"path": {"type": "string"}}}
    def path_params(self): return ("path",)
    def validate(self, params, ctx): return ValidationResult.ok()
    def execute(self, params, ctx):
        return [f for _d, _s, fs in os.walk(params["path"]) for f in fs]
'''


@pytest.mark.parametrize("enum", ['rglob("*")', 'glob("**/*")', "iterdir()"])
def test_a_walker_importer_that_walks_itself_reddens_the_census(tmp_path, monkeypatch, enum):
    name = _inject_newcomer(tmp_path, monkeypatch, _WALKER_IMPORTER.replace("ENUM", enum),
                            "FastGrepTool")
    assert census_offenders(tools_pkg.__all__, ALLOWED) == [name]


def test_a_tool_with_a_path_parameter_that_walks_reddens_the_census(tmp_path, monkeypatch):
    """A path parameter puts the named folder through the floor, not every file
    under it: a tool that walks from it still needs the walker or a reason."""
    name = _inject_newcomer(tmp_path, monkeypatch, _PATH_TOOL_THAT_WALKS, "TreeDumpTool")
    assert _instantiate(name).path_params() == ("path",)
    assert census_offenders(tools_pkg.__all__, ALLOWED) == [name]


def test_a_new_reader_without_the_walker_reddens_the_census(tmp_path, monkeypatch):
    name = _inject_newcomer(tmp_path, monkeypatch)
    assert census_offenders(tools_pkg.__all__, ALLOWED) == [name]
    # an allow entry with no reason does not excuse it
    assert census_offenders(tools_pkg.__all__, {**ALLOWED, name: ""}) == [name]
    assert census_offenders(tools_pkg.__all__, {**ALLOWED, name: "fine"}) == [name]
    # a written reason does
    assert census_offenders(tools_pkg.__all__, {**ALLOWED, name: (
        "a test double that only ever runs inside this census test")}) == []


def test_grep_without_the_walker_import_would_redden_the_census(monkeypatch):
    real = inspect.getsource

    def no_walker(obj):
        text = real(obj)
        if getattr(obj, "__name__", "") == grep_tool.__name__:
            text = text.replace("from server.engine_rebuild.tools import search_walk", "")
        return text
    monkeypatch.setattr(inspect, "getsource", no_walker)
    assert "GrepTool" in census_offenders(tools_pkg.__all__, ALLOWED)


# ---------------------------------------------------------------------------
# the walker's cheap resolve is the engine's resolve
# ---------------------------------------------------------------------------

def test_the_cached_resolve_equals_resolve_plain(box):
    from server.engine_rebuild.confinement.path_spelling import resolve_plain
    _junction(box / "ws" / "keys", box / "outside")
    walked = search_walk.walk(box / "ws", "../**/*", confined=False, files_only=False)
    hits = walked.paths + walked.skipped_secret
    assert len(hits) > 10
    for h in hits:
        assert h.resolved == resolve_plain(h.spelled), h.spelled


def _short_name(path: Path):
    if not WIN:
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024)
    short = Path(buf.value).name if n else ""
    return short if short and short != path.name else None


def test_an_8dot3_short_name_of_a_key_file_is_not_searched(ws):
    short = _short_name(ws / "credentials.json")
    if short is None:
        pytest.skip("this volume keeps no 8.3 short names (or this is not Windows)")
    out = _grep(ws, pattern="FAKE", include=short, output_mode="content").content
    assert LEAK not in out, (short, out)
    assert cred(1) in out
