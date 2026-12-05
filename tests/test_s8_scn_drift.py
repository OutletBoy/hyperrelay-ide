# tests/test_s8_scn_drift.py
"""S8 pass^k scenarios for the per-path AC4 drift rows (corpus: s6a_drift_no_
clobber_{og_revert,regenerate,fork}).

The three routes converge on the shared redux.classify_file + redux.execute_revert;
the drift protection is the convergent execute gate (revert_engine_redux.py:768).
This file proves the DETERMINISM of that gate (k=10 pass^k) + a standing mutant.

PER-PATH INVOCATION is already proven by three SEALED end-to-end drift tests --
cited, not duplicated (they are the standing guards against a per-path gate-bypass):
  - og:        test_rebuild_revert_route.py::test_execute_rewind_drift_skips_and_reports (:1142)
  - regenerate: test_regenerate_endpoint.py::test_regenerate_execute_drift_skips_and_reports (:288)
  - fork:      test_fork_route.py::test_fork_and_rewind_partial_state_drift_carries_skipped_drifted_list (:306)
import-identity (test_convergence_tripwire below) is a SUPPLEMENTARY binding-level
tripwire ONLY -- it proves each route IMPORTS the shared symbol, NOT that it CALLS
it on the drift path (that is the cited sealed tests' job)."""
from pathlib import Path

import pytest

from server.engine_rebuild import revert_engine_redux as redux
from server.engine_rebuild.edit_log import (
    get_default_edit_log, FileEditRecord, compute_content_hash)
from verification.s8 import reset as s8reset
from verification.s8.runner import run_passk
from verification.s8.mutant_harness import prove_discriminates
from verification.s8 import scenario_support as sup


@pytest.fixture(autouse=True)
def _isolate_singleton():
    log = get_default_edit_log()
    saved = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    log._storage_dir = None      # force None baseline -> trial-0 reset order-independent (ac80899)
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved


def _drec(path, pre, post_src, *, is_create=False, session="s1"):
    return FileEditRecord(
        edit_id="d-" + path, session_id=session,
        timestamp_iso="2026-06-20T00:00:00+00:00", path=path, path_portable=True,
        origin_project=None, operation="edit" if not is_create else "create",
        pre_content=pre, pre_content_hash=compute_content_hash(pre),
        post_content_hash=compute_content_hash(post_src), is_create=is_create)


def _drift_should_pass(relay_root: Path) -> None:
    """Port of test_drifted_modify_is_skipped_not_clobbered against the bound
    singleton: a drifted file is SKIPPED (user content survives); a clean sibling
    reverts. Drives the convergent redux gate all three routes use."""
    chats, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    drift = relay_root / "drifted.txt"; drift.write_text("USER-MANUAL-EDIT", encoding="utf-8")
    clean = relay_root / "clean.txt"; clean.write_text("AI-LEFT", encoding="utf-8")
    rec_d = _drec("drifted.txt", "ORIG-D", "AI-LEFT")
    rec_c = _drec("clean.txt", "ORIG-C", "AI-LEFT")
    log.record(rec_d); log.record(rec_c)
    fr_d = redux.classify_file(str(drift), rec_d)
    fr_c = redux.classify_file(str(clean), rec_c)
    result = redux.execute_revert([fr_d, fr_c], "s1", edit_log=log,
                                  chats_dir=str(chats), working_dir=str(relay_root))
    assert drift.read_text(encoding="utf-8") == "USER-MANUAL-EDIT"   # PRESERVED (no clobber)
    assert clean.read_text(encoding="utf-8") == "ORIG-C"            # clean sibling reverted
    assert [s.path for s in result.skipped_drifted] == [str(drift)]


def _passk(scenario_id, tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
    return run_passk(scenario_id, "data_loss", k=10,
                     run_trial=lambda: _drift_should_pass(tmp_path), reset=reset,
                     mutant_discriminates=True)


def test_s6a_drift_no_clobber_og_revert_passk(tmp_path):
    r = _passk("s6a_drift_no_clobber_og_revert", tmp_path)
    assert r.trials_run == 10 and r.failures == 0


def test_s6a_drift_no_clobber_regenerate_passk(tmp_path):
    r = _passk("s6a_drift_no_clobber_regenerate", tmp_path)
    assert r.trials_run == 10 and r.failures == 0


def test_s6a_drift_no_clobber_fork_passk(tmp_path):
    r = _passk("s6a_drift_no_clobber_fork", tmp_path)
    assert r.trials_run == 10 and r.failures == 0


def test_convergence_tripwire_routes_bind_shared_drift_gate():
    """SUPPLEMENTARY (binding-level) tripwire: each route binds the shared redux
    classify+execute gate. NOT the per-path invocation proof -- that is the three
    sealed drift tests cited in the module docstring (og :1142 / regen :288 / fork
    :306), which prove each route CALLS the gate on the drift path. This catches a
    silent rebind to a forked impl; it does NOT catch a fast-path bypass.

    execute + fork import the aliases at MODULE level -> direct identity check.
    regenerate imports them FUNCTION-LOCALLY (engine_rebuild_revert_regenerate.py:
    188/468, inside _resolve_regenerate_diff / _handle_regenerate_execute), so it
    has no module attribute to identity-check -> assert structurally that it imports
    them FROM the shared redux module (a source-level rebind-catch; regenerate's
    REAL per-path invocation guard is the sealed :288 test, not this leg)."""
    from server.routes import engine_rebuild_revert_execute as _ex
    from server.routes import engine_rebuild_revert_fork as _fk
    for mod in (_ex, _fk):
        assert mod._redux_classify_file is redux.classify_file
        assert mod._redux_execute_revert is redux.execute_revert
    import inspect
    from server.routes import engine_rebuild_revert_regenerate as _rg
    src = inspect.getsource(_rg)
    assert "from server.engine_rebuild.revert_engine_redux import" in src
    assert "classify_file as _redux_classify_file" in src
    assert "execute_revert as _redux_execute_revert" in src


def test_drift_gate_mutant_discriminates(tmp_path):
    # MUTANT: _drift_check -> False bypasses the convergent execute gate (redux:768)
    # -> the drifted file is reverted (clobbered) -> the should-PASS goes RED.
    saved = redux._drift_check
    def apply_mutant(): redux._drift_check = lambda *a, **k: False
    def restore(): redux._drift_check = saved
    def run_scenario():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _drift_should_pass(tmp_path)
    v = prove_discriminates(apply_mutant, restore, run_scenario)
    assert v.discriminates is True
