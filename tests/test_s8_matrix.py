# tests/test_s8_matrix.py
"""S8 pilot matrix gate (spec §7/§8/§9): the AGGREGATE 12-row k=10 data-safety
proof. Asserts every data-loss row is 10/10 clean AND the standing-mutant
manifest is intact (each cited per-file mutant test EXISTS -> the cite is not
dead). The DISCRIMINATION itself is proven per-file (reproduction cmd 2 re-runs
the 5 scenario files); this gate proves the aggregate + manifest integrity."""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, "tests")   # import the sibling scenario modules' should-PASS bodies

from server.engine_rebuild.atomic_io import atomic_write_bytes
from verification.s8.run_matrix import run_all, MUTANT_MANIFEST

import test_s8_scn_s7 as s7
import test_s8_scn_drift as drift
import test_s8_scn_s4 as s4
import test_s8_scn_transactional as txn
import test_s8_scn_s5 as s5

_EDC = ("editlog", "chats")
ROWS = [
    ("s7a_fork_survives_parent_delete", s7._s7a_should_pass, ("editlog", "sidecars")),
    ("s7b_sweep_spares_in_window", s7._s7b_should_pass, ("sidecars",)),
    ("s6a_drift_no_clobber_og_revert", drift._drift_should_pass, _EDC),
    ("s6a_drift_no_clobber_regenerate", drift._drift_should_pass, _EDC),
    ("s6a_drift_no_clobber_fork", drift._drift_should_pass, _EDC),
    ("s4_move_stable_restore", lambda r: s4._move_stable_should_pass(r, absolute_record=False), _EDC),
    ("s4_outside_root_refuse_after_move", lambda r: s4._outside_root_should_pass(r, mutant_puid=False), _EDC),
    ("fork_rewind_no_resurrection", lambda r: s4._fork_rewind_should_pass(r, select_recent=False), _EDC),
    ("s6_all_or_nothing_on_prepare_failure", txn._ac1_should_pass, ("editlog", "chats", "staging")),
    ("s6_rollback_on_swap_failure", txn._ac2_should_pass, ("editlog", "chats", "staging")),
    ("s6_resurrect_parent_on_recreate", txn._ac6_should_pass, ("editlog", "chats", "staging")),
    ("s5_atomic_restore_survives_failed_write", lambda r: s5._s5_should_pass(r, impl=atomic_write_bytes), ("chats",)),
]


def test_s8_matrix_all_12_rows_clean(tmp_path):
    out = tmp_path / "s8_results.json"
    summary = run_all(ROWS, out_path=out)
    dl = summary["data_loss"]
    assert dl["scenarios"] == 12
    assert dl["clean"] == 12          # every row 10/10 from clean
    assert dl["defects"] == 0         # halt-on-first found nothing
    assert dl["non_discriminating"] == 0
    assert out.exists()


def test_mutant_manifest_is_intact():
    """Every cited per-file mutant test EXISTS (the cite is re-runnable, not dead).
    Reproduction cmd 2 (the 5 scenario files) re-runs the discrimination itself."""
    assert len(MUTANT_MANIFEST) == 12
    for scenario_id, cite in MUTANT_MANIFEST.items():
        nodeid = cite.split(" @ ")[0]
        modfile, testname = nodeid.split("::")
        mod = importlib.import_module(Path(modfile).stem)
        assert hasattr(mod, testname), f"manifest cite is DEAD: {nodeid}"
