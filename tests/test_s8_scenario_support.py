# tests/test_s8_scenario_support.py
"""Self-test for the Plan-B scenario support: the deterministic fault injectors
fire on the designated Nth call (not before, not random), bind_relay points the
production singleton, and swap() restores. The injectors are the SPOF for the
fault-injected rows -- a non-deterministic injector would flake and break pass^k."""
import os
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import get_default_edit_log
from verification.s8 import scenario_support as sup


@pytest.fixture(autouse=True)
def _isolate_singleton():
    log = get_default_edit_log()
    saved = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved


def test_bind_relay_points_singleton(tmp_path):
    chats, edits = sup.bind_relay(tmp_path)
    assert chats == tmp_path / "chats" and edits == tmp_path / "edits"
    assert Path(get_default_edit_log()._storage_dir) == edits
    assert chats.exists() and edits.exists()


def test_fail_staging_replace_fires_on_nth_only(tmp_path):
    import server.engine_rebuild.staging as staging_mod
    real = staging_mod.os.replace
    a = tmp_path / "a"; b = tmp_path / "b"
    a.write_text("x"); b.write_text("y")
    with sup.fail_staging_replace_on_nth(2, OSError("swap2")):
        staging_mod.os.replace(str(a), str(tmp_path / "a2"))      # 1st: ok
        with pytest.raises(OSError):
            staging_mod.os.replace(str(b), str(tmp_path / "b2"))  # 2nd: raises
    assert staging_mod.os.replace is real          # restored


def test_fail_mkstemp_fires_on_nth_only(tmp_path):
    import server.engine_rebuild.staging as staging_mod
    real = staging_mod.tempfile.mkstemp
    with sup.fail_mkstemp_on_nth(1, OSError("disk full")):
        with pytest.raises(OSError):
            staging_mod.tempfile.mkstemp(dir=str(tmp_path))
    assert staging_mod.tempfile.mkstemp is real    # restored


def test_swap_restores_on_exit():
    class Box: pass
    Box.v = "orig"
    with sup.swap(Box, "v", "mutant"):
        assert Box.v == "mutant"
    assert Box.v == "orig"
