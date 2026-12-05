# tests/test_s8_scn_s5.py
"""S8 pass^k scenario for the s5 atomic-restore row (corpus: s5_atomic_restore_
survives_failed_write). Property: a restore write that FAILS at os.replace leaves
the ORIGINAL file intact (atomicity via tmp+fsync+os.replace). should-PASS = the
real atomic_write_bytes under an injected replace fault. MUTANT = a naive in-place
writer (open(path,'wb')) -> truncates the original -> 'original intact' RED.
Externally RED-proven (spec §9).

HONEST SCOPING (spec §1 / corpus GAP-6): this row proves ATOMICITY (no half-
written/lost file on a failed replace), NOT fsync power-loss DURABILITY -- that
rests on atomic_io.py:59's fsync source presence, not a pass^k row."""
from pathlib import Path

import pytest

from server.engine_rebuild.atomic_io import atomic_write_bytes
from server.engine_rebuild.edit_log import get_default_edit_log
from verification.s8 import reset as s8reset
from verification.s8.runner import run_passk
from verification.s8.mutant_harness import _runs_green
from verification.s8 import scenario_support as sup


@pytest.fixture(autouse=True)
def _isolate_singleton():
    # s5 itself does not use the EditLog, but keep the harness-standard fixture so
    # the row composes uniformly with the Task-7 matrix.
    log = get_default_edit_log()
    saved = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    log._storage_dir = None
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved


def _naive_inplace(path, data):
    """BUG: truncate-in-place, no temp+replace -> destroys the original on a
    failed write. The faithful inverse of atomic_io's tmp+fsync+os.replace."""
    with open(path, "wb") as fh:
        fh.write(data)


def _s5_should_pass(relay_root: Path, *, impl) -> None:
    """A write that fails at os.replace leaves the original intact + no temp
    debris. impl=atomic_write_bytes is correct; impl=_naive_inplace is the MUTANT."""
    chats, _ = sup.bind_relay(relay_root)
    target = chats / "f.txt"; target.write_text("ORIGINAL", encoding="utf-8")
    with sup.fail_atomic_replace(OSError("boom")):
        try:
            impl(str(target), b"NEW")
        except OSError:
            pass
    assert target.read_text(encoding="utf-8") == "ORIGINAL"          # atomicity: original survives
    assert sorted(p.name for p in chats.iterdir()) == ["f.txt"]      # no temp debris


def test_s5_atomic_restore_survives_failed_write_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("chats",))
    r = run_passk("s5_atomic_restore_survives_failed_write", "data_loss", k=10,
                  run_trial=lambda: _s5_should_pass(tmp_path, impl=atomic_write_bytes),
                  reset=reset, mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_s5_mutant_discriminates(tmp_path):
    def _mut():
        s8reset.reset_clean_env(tmp_path, surfaces=("chats",))
        _s5_should_pass(tmp_path, impl=_naive_inplace)
    def _real():
        s8reset.reset_clean_env(tmp_path, surfaces=("chats",))
        _s5_should_pass(tmp_path, impl=atomic_write_bytes)
    assert _runs_green(_mut) is False     # in-place writer destroys the original on the failed write -> RED
    assert _runs_green(_real) is True
