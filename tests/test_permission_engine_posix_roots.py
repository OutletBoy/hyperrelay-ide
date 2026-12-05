"""POSIX protected roots must not apply on Windows (posixroots).

On Windows, Path("/dev").resolve() is C:\\dev, so applying
_POSIX_SYSTEM_ROOTS on every OS blocks every worker worktree under
C:\\dev\\hyperrelay-workers. These tests fake os.name so both
platforms are covered on one host.
"""
from pathlib import Path

from server.engine_rebuild import permission_engine as pe
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
    _POSIX_SYSTEM_ROOTS,
    _resolve_system_roots,
)


def _collision_workspace():
    """The live Windows trap: Path("/dev").resolve() is C:\\dev.

    Built from the live resolve so a fake os.name still exercises the
    same collision on a POSIX host.
    """
    return Path("/dev").resolve() / "hyperrelay-workers" / "x"


def _fake_os_name(monkeypatch, os_name):
    """Fake the engine's platform check without touching global os.name.

    pathlib.Path.resolve() reads os.name to pick PosixPath vs WindowsPath.
    Patching the real os.name on a Windows host raises UnsupportedOperation
    ('cannot instantiate PosixPath'). The engine reads platform via
    _os_name(); tests patch that seam.
    """
    monkeypatch.setattr(pe, "_os_name", lambda: os_name, raising=False)


def _engine(os_name, working_dir, monkeypatch, **env):
    _fake_os_name(monkeypatch, os_name)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return PermissionEngine(SessionPermConfig(working_dir=str(working_dir)))


def _read(engine, raw_path):
    return engine.check_permission("file_read", {"path": raw_path})


def _fake_windir(tmp_path):
    windir = tmp_path / "Windows"
    windir.mkdir()
    return windir


def test_posix_os_name_still_refuses_dev(monkeypatch):
    """Dispatch 1: on a faked POSIX os.name, /dev is still refused."""
    ws = _collision_workspace()
    eng = _engine("posix", ws, monkeypatch)
    d = _read(eng, "readme.txt")
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert "protected system root" in d.reason


def test_windows_os_name_does_not_refuse_dev_collision(monkeypatch, tmp_path):
    """Dispatch 2: on a faked Windows os.name, a path resolving the same
    way /dev does on Windows is NOT refused merely because of that
    resolution.
    """
    ws = _collision_workspace()
    windir = _fake_windir(tmp_path)
    eng = _engine(
        "nt", ws, monkeypatch,
        WINDIR=str(windir), SystemRoot=str(windir),
    )
    d = _read(eng, "readme.txt")
    assert d.tier is not PermissionTier.BLOCK, d.reason
    assert "protected system root" not in d.reason
    _fake_os_name(monkeypatch, "nt")
    roots = {str(p).lower() for p in _resolve_system_roots()}
    assert str(Path("/dev").resolve()).lower() not in roots


def test_windows_worker_tree_under_dev_is_readable(monkeypatch, tmp_path):
    """Dispatch 3: C:\\dev\\hyperrelay-workers\\x is READABLE on a
    faked Windows os.name.
    """
    ws = _collision_workspace()
    assert ws == Path("/dev").resolve() / "hyperrelay-workers" / "x"
    windir = _fake_windir(tmp_path)
    eng = _engine(
        "nt", ws, monkeypatch,
        WINDIR=str(windir), SystemRoot=str(windir),
    )
    d = _read(eng, "readme.txt")
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


def test_posix_os_name_still_refuses_dev_after_platform_scope(monkeypatch):
    """Dispatch 4: /dev is still REFUSED on a faked POSIX os.name after
    the fix -- the POSIX list was not deleted.
    """
    assert "/dev" in _POSIX_SYSTEM_ROOTS
    _fake_os_name(monkeypatch, "posix")
    roots = {str(p).lower() for p in _resolve_system_roots()}
    assert str(Path("/dev").resolve()).lower() in roots
    ws = _collision_workspace()
    eng = _engine("posix", ws, monkeypatch)
    d = _read(eng, "readme.txt")
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_windows_os_name_still_refuses_windir(monkeypatch, tmp_path):
    """Dispatch 5: Windows keeps its own protected-root list."""
    windir = _fake_windir(tmp_path)
    probe = windir / "System32" / "hosts"
    probe.parent.mkdir(parents=True)
    probe.write_text("x", encoding="ascii")
    ws = tmp_path / "workspace"
    ws.mkdir()
    eng = _engine(
        "nt", ws, monkeypatch,
        WINDIR=str(windir), SystemRoot=str(windir),
    )
    d = _read(eng, str(probe))
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert "protected system root" in d.reason


def test_posix_os_name_does_not_treat_windir_as_a_system_root(monkeypatch, tmp_path):
    """Negative for the Windows-list operand: POSIX must not inherit WINDIR."""
    windir = tmp_path / "NotAPosixRoot"
    probe = windir / "inside" / "file.txt"
    probe.parent.mkdir(parents=True)
    probe.write_text("x", encoding="ascii")
    ws = tmp_path / "workspace"
    ws.mkdir()
    eng = _engine(
        "posix", ws, monkeypatch,
        WINDIR=str(windir), SystemRoot=str(windir),
    )
    d = _read(eng, str(probe))
    assert d.tier is not PermissionTier.BLOCK, d.reason
    assert "protected system root" not in d.reason
