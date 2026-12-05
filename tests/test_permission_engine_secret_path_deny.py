"""A secret path hard-denies (BLOCK) through the real engine, read AND write,
in every mode — including bypass (never promoted)."""
import os
import tempfile
from pathlib import Path

import pytest

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)


@pytest.fixture()
def engine_root():
    root = tempfile.mkdtemp()
    # A secret file INSIDE the workspace root (the case _validate_path reaches).
    (Path(root) / ".env").write_text("SECRET_KEY=abc123\n", encoding="utf-8")
    (Path(root) / "main.py").write_text("print('hi')\n", encoding="utf-8")
    yield root


def _engine(root):
    return PermissionEngine(SessionPermConfig(working_dir=root, yolo_mode=False))


def test_secret_read_is_blocked(engine_root):
    eng = _engine(engine_root)
    d = eng.check_permission("file_read", {"path": str(Path(engine_root) / ".env")})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_secret_write_is_blocked(engine_root):
    eng = _engine(engine_root)
    d = eng.check_permission("file_write", {"path": str(Path(engine_root) / ".env")})
    assert d.tier is PermissionTier.BLOCK, d.reason


def test_secret_block_survives_yolo(engine_root):
    # BLOCK must not be promotable — bypass cannot open a secret path.
    eng = _engine(engine_root)
    d = eng.check_permission("file_read", {"path": str(Path(engine_root) / ".env")})
    promoted = eng.apply_yolo(d)
    assert promoted.tier is PermissionTier.BLOCK, promoted.reason


def test_ordinary_read_still_safe_auto(engine_root):
    eng = _engine(engine_root)
    d = eng.check_permission("file_read", {"path": str(Path(engine_root) / "main.py")})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


def test_ordinary_write_still_ask_user(engine_root):
    eng = _engine(engine_root)
    d = eng.check_permission("file_write", {"path": str(Path(engine_root) / "main.py")})
    assert d.tier is PermissionTier.ASK_USER, d.reason


def test_shell_secret_read_closed_by_t1c(engine_root):
    """FLIPPED (T1-c landed the chokepoint): a secret read via the SHELL tool
    still does not pass through _validate_path (so `check_permission` alone is
    SAFE_AUTO for `cat .env`), but the confinement GATE -- composed in the
    dispatcher between check_permission and apply_yolo -- now resolves the shell
    effects and hard-BLOCKs the extracted secret READ. This is the deliberate
    flip of the former T0 boundary tripwire (rider 1 scope: bash/PS known verbs +
    redirects). The residual boundary (unknown verbs, repl, stream-numbered PS
    redirects, parse-failures) is documented in tests/test_confinement_gate.py."""
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.confinement.effects import resolve_effects

    eng = _engine(engine_root)
    cmd = {"command": "cat .env"}
    pre = eng.check_permission("bash", cmd)  # still SAFE_AUTO at the classifier
    eset = resolve_effects("bash", cmd, engine_root)
    out = enforce(
        pre, eset, session_id="s",
        workspace_root=str(Path(engine_root).resolve()), pointed=frozenset(),
    )
    assert out.tier is PermissionTier.BLOCK, out.reason
