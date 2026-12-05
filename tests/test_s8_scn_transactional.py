# tests/test_s8_scn_transactional.py
"""S8 pass^k scenarios for the transactional all-or-nothing rows (corpus:
s6_all_or_nothing_on_prepare_failure (AC1), s6_rollback_on_swap_failure (AC2),
s6_resurrect_parent_on_recreate (AC6)) -- the multi-file revert centerpiece, the
highest-consequence data-loss property.

Each drives the convergent redux transactional commit under a DETERMINISTIC fault
injector (AC1 phase-1 mkstemp / AC2 phase-2 os.replace) or a deleted-parent state
(AC6). The property: a hard fault mid-batch -> all-or-nothing (0 changed, or all
rolled back); a missing parent -> recreated. ONE unified naive-StagingArea.commit
mutant (no phase-1 abort / phase-2 rollback / parent mkdir; matches the
StagingCommitError contract so execute_revert handles it) makes all three RED.

Per-property INVOCATION is proven by the sealed AC1/AC2/AC6 unit tests (cited
above); this file adds the k=10 DETERMINISM proof + the standing unified mutant."""
import shutil
from pathlib import Path

import pytest

from server.engine_rebuild import revert_engine_redux as redux
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.edit_log import (
    get_default_edit_log, FileEditRecord, compute_content_hash)
from verification.s8 import reset as s8reset
from verification.s8.runner import run_passk
from verification.s8.mutant_harness import _runs_green
from verification.s8 import scenario_support as sup

_SURF = ("editlog", "chats", "staging")


@pytest.fixture(autouse=True)
def _isolate_singleton():
    log = get_default_edit_log()
    saved = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    log._storage_dir = None
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved


def _rec(path, pre, post_src, *, is_create=False):
    return FileEditRecord(
        edit_id="r-" + path, session_id="s1", timestamp_iso="2026-06-20T00:00:00+00:00",
        path=path, path_portable=True, origin_project=None,
        operation="edit" if not is_create else "create",
        pre_content=pre, pre_content_hash=compute_content_hash(pre),
        post_content_hash=compute_content_hash(post_src), is_create=is_create)


def _naive_commit(self):
    """The unified MUTANT: best-effort SEQUENTIAL (per-op prepare+swap), NO
    phase-1 abort, NO phase-2 rollback, NO parent.mkdir. Routes through the
    staging module attrs so the Nth-fail injectors still fire under it; raises
    StagingCommitError (matching the contract) so execute_revert handles it --
    the BUG is the missing rollback, leaving partial on-disk state."""
    import server.engine_rebuild.staging as _sm
    affected = []
    for op in list(self._ops):
        try:
            if op.op_type == "delete":
                try:
                    _sm.os.unlink(op.path)
                except FileNotFoundError:
                    pass
            else:
                fd, tmp = _sm.tempfile.mkstemp(
                    prefix=f".{op.path.name}.", suffix=".staged", dir=op.path.parent)
                with _sm.os.fdopen(fd, "wb") as fh:
                    fh.write(op.new_content or b"")
                _sm.os.replace(tmp, op.path)
            affected.append(op.path)
        except Exception as exc:
            raise _sm.StagingCommitError(op.path, exc, rolled_back=False) from exc
    self._ops.clear(); self._sealed = True
    return affected


# ---------------- AC1: all-or-nothing on a Phase-1 prepare failure ----------------

def _ac1_should_pass(relay_root: Path) -> None:
    chats, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    a = relay_root / "a.txt"; a.write_text("AI", encoding="utf-8")
    b = relay_root / "b.txt"; b.write_text("AI", encoding="utf-8")
    log.record(_rec("a.txt", "ORIG-A", "AI")); log.record(_rec("b.txt", "ORIG-B", "AI"))
    frs = [redux.classify_file(str(a), _rec("a.txt", "ORIG-A", "AI")),
           redux.classify_file(str(b), _rec("b.txt", "ORIG-B", "AI"))]
    with sup.fail_mkstemp_on_nth(2, OSError("disk full")):    # phase-1 fail preparing op2
        redux.execute_revert(frs, "s1", edit_log=log, chats_dir=str(chats), working_dir=str(relay_root))
    # all-or-nothing: BOTH originals byte-identical (untouched)
    assert a.read_text(encoding="utf-8") == "AI"
    assert b.read_text(encoding="utf-8") == "AI"


# ---------------- AC2: rollback on a Phase-2 swap failure ----------------

def _ac2_should_pass(relay_root: Path) -> None:
    chats, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    a = relay_root / "a.txt"; a.write_text("AI", encoding="utf-8")
    b = relay_root / "b.txt"; b.write_text("AI", encoding="utf-8")
    log.record(_rec("a.txt", "ORIG-A", "AI")); log.record(_rec("b.txt", "ORIG-B", "AI"))
    frs = [redux.classify_file(str(a), _rec("a.txt", "ORIG-A", "AI")),
           redux.classify_file(str(b), _rec("b.txt", "ORIG-B", "AI"))]
    with sup.fail_staging_replace_on_nth(2, OSError("swap failed")):   # phase-2 fail on swap2
        redux.execute_revert(frs, "s1", edit_log=log, chats_dir=str(chats), working_dir=str(relay_root))
    # rolled back from backups: BOTH back to pre-revert "AI"
    assert a.read_text(encoding="utf-8") == "AI"
    assert b.read_text(encoding="utf-8") == "AI"


# ---------------- AC6: resurrect parent on recreate ----------------

def _ac6_should_pass(relay_root: Path) -> None:
    chats, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    sub = relay_root / "sub"; shutil.rmtree(sub, ignore_errors=True)   # parent dir absent (idempotent)
    target = sub / "gone.txt"
    log.record(_rec("sub/gone.txt", "RESTORE-ME", "RESTORE-ME"))
    fr = redux.classify_file(str(target), _rec("sub/gone.txt", "RESTORE-ME", "RESTORE-ME"))
    redux.execute_revert([fr], "s1", edit_log=log, chats_dir=str(chats), working_dir=str(relay_root))
    # parent recreated + file restored
    assert target.read_text(encoding="utf-8") == "RESTORE-ME"


def _passk(scenario_id, tmp_path, body):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=_SURF)
    return run_passk(scenario_id, "data_loss", k=10,
                     run_trial=lambda: body(tmp_path), reset=reset, mutant_discriminates=True)


def test_s6_all_or_nothing_on_prepare_failure_passk(tmp_path):
    r = _passk("s6_all_or_nothing_on_prepare_failure", tmp_path, _ac1_should_pass)
    assert r.trials_run == 10 and r.failures == 0


def test_s6_rollback_on_swap_failure_passk(tmp_path):
    r = _passk("s6_rollback_on_swap_failure", tmp_path, _ac2_should_pass)
    assert r.trials_run == 10 and r.failures == 0


def test_s6_resurrect_parent_on_recreate_passk(tmp_path):
    r = _passk("s6_resurrect_parent_on_recreate", tmp_path, _ac6_should_pass)
    assert r.trials_run == 10 and r.failures == 0


def test_transactional_unified_mutant_discriminates(tmp_path):
    """ONE naive-commit mutant must make EACH of AC1/AC2/AC6 go RED (per-AC
    visible) and the real transactional commit keep each GREEN."""
    for name, body in (("AC1", _ac1_should_pass), ("AC2", _ac2_should_pass), ("AC6", _ac6_should_pass)):
        def _mut(_body=body):
            s8reset.reset_clean_env(tmp_path, surfaces=_SURF)
            with sup.swap(StagingArea, "commit", _naive_commit):
                _body(tmp_path)
        def _real(_body=body):
            s8reset.reset_clean_env(tmp_path, surfaces=_SURF)
            _body(tmp_path)
        assert _runs_green(_mut) is False, f"{name}: unified naive-commit mutant did NOT bite"
        assert _runs_green(_real) is True, f"{name}: real transactional should-PASS broken"
