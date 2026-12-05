# tests/test_s8_scn_s7.py
"""S8 pass^k scenarios for the S7 payload-GC rows (corpus: s7a_fork_survives_
parent_delete, s7b_sweep_spares_in_window). Each row = a pass^k proof (10/10 from
clean) + a standing should-FAIL mutant, externally RED-proven (spec §9)."""
from pathlib import Path

import pytest

from server.engine_rebuild import chat_gc
from server.engine_rebuild.edit_log import get_default_edit_log, FileEditRecord
from server.engine_rebuild.sidecar_sweep import scan_orphan_sidecars
from verification.s8 import reset as s8reset
from verification.s8.runner import run_passk
from verification.s8.mutant_harness import prove_discriminates, _runs_green
from verification.s8 import scenario_support as sup


@pytest.fixture(autouse=True)
def _isolate_singleton():
    log = get_default_edit_log()
    saved = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    # Force a None storage baseline at setup so trial-0's reset (which runs
    # BEFORE the scenario's bind_relay) always sees storage=None and the reset
    # Fold-2 desync assert passes regardless of suite ordering -- a future suite
    # that boots the server / sets state.relay_dir before this file would
    # otherwise lazy-bind _storage_dir elsewhere and trip trial-0. (Hardening
    # the canonical exemplar shape Tasks 3-6 inherit.)
    log._storage_dir = None
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved


def _rec(sid, path, ts):
    return FileEditRecord(
        edit_id="e-" + sid, session_id=sid, timestamp_iso=ts, path=path,
        operation="edit", pre_content="old", pre_content_hash="p",
        post_content_hash="q", is_create=False)


# ---------------- s7a: fork survives parent delete ----------------

def _s7a_should_pass(relay_root: Path) -> None:
    """Port of test_chat_gc.py:42, against the bound singleton: deleting the
    PARENT chat leaves the fork's records + sidecar fully intact."""
    chats, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    parent = "1111111111111111111111111111aaaa"
    fork = "2222222222222222222222222222bbbb"
    log.record(_rec(parent, "/x/f.py", "2026-01-01T00:00:00Z"))
    log.record(_rec(fork, "/x/g.py", "2026-01-01T00:00:01Z"))
    (chats / f".fork-backup-{parent}-20260101T000000000000Z.json").write_text("[]")
    f_sc = chats / f".fork-backup-{fork}-20260101T000000111111Z.json"
    f_sc.write_text("[]")

    chat_gc.gc_deleted_chat(parent, chats_dir=str(chats), edit_log=log)

    assert log.all_records_for_session(parent) == []
    assert log.all_records_for_session(fork)        # SURVIVES
    assert f_sc.exists()                            # SURVIVES


def test_s7a_fork_survives_parent_delete_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "sidecars"))
    r = run_passk("s7a_fork_survives_parent_delete", "data_loss", k=10,
                  run_trial=lambda: _s7a_should_pass(tmp_path), reset=reset,
                  mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_s7a_mutant_discriminates(tmp_path):
    # MUTANT: bare-prefix gc -> sweeps the fork's sidecar too (records still
    # survive via the chat_uuid-scoped reset_session; the sidecar leg goes RED).
    def _buggy_gc(chat_uuid, *, chats_dir, edit_log=None):
        log = edit_log or get_default_edit_log()
        log.reset_session(chat_uuid)
        for sc in Path(chats_dir).glob(".fork-backup-*.json"):   # BARE prefix (bug)
            sc.unlink()
        return {"editlog_purged": True, "sidecars_removed": 0}
    saved = chat_gc.gc_deleted_chat
    def apply_mutant(): chat_gc.gc_deleted_chat = _buggy_gc
    def restore(): chat_gc.gc_deleted_chat = saved
    def run_scenario():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "sidecars"))
        _s7a_should_pass(tmp_path)
    v = prove_discriminates(apply_mutant, restore, run_scenario)
    assert v.discriminates is True


# ---------------- s7b: sweep spares an in-window sidecar (TWO-ARM) ----------------

_S7B_NOW = 1_000_000_000.0
_CHAT_A = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"   # recency-arm subjects (OLD, within keep_n)
_CHAT_B = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"   # age-arm subjects (YOUNG, some beyond keep_n)


def _plant_s7b(relay_root: Path) -> Path:
    """Both OR-keep arms in one scan: chat A = 3 OLD sidecars (age 40/50/60d) all
    within keep_n=3 -> spared by RECENCY alone; chat B = 5 YOUNG sidecars (age 5d)
    -> idx 3,4 beyond keep_n spared by AGE alone. With keep_n=3/max_age=30 ALL
    spared -> count==0."""
    import os as _os
    chats, _ = sup.bind_relay(relay_root)
    for i, age in enumerate((40, 50, 60)):
        p = chats / f".fork-backup-{_CHAT_A}-{i}.json"; p.write_bytes(b"x" * 10)
        t = _S7B_NOW - age * 86400; _os.utime(p, (t, t))
    for i in range(5):
        p = chats / f".fork-backup-{_CHAT_B}-{i}.json"; p.write_bytes(b"x" * 10)
        t = _S7B_NOW - 5 * 86400; _os.utime(p, (t, t))
    return chats


def _s7b_should_pass(relay_root: Path) -> None:
    """The OR-keep in-window invariant: recent OR young is spared (count==0)."""
    chats = _plant_s7b(relay_root)
    res = scan_orphan_sidecars(str(chats), keep_n=3, max_age_days=30, now=_S7B_NOW)
    assert res["count"] == 0          # both arms spare -> nothing swept


def test_s7b_sweep_spares_in_window_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("sidecars",))
    r = run_passk("s7b_sweep_spares_in_window", "data_loss", k=10,
                  run_trial=lambda: _s7b_should_pass(tmp_path), reset=reset,
                  mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_s7b_mutant_discriminates(tmp_path):
    """TWO arm-consistent mutants (one per OR-keep half). The 'mutant' is a param
    regression (no symbol swap): keep_n=0 kills the recency arm, max_age_days=0
    kills the age arm. Each arm's RED is asserted by re-running the planted scan
    with the regressed param; green_restored = the real keep_n=3/max_age=30 run."""
    def _recency_killed():        # keep_n=0 -> chat A (old-within-keep_n) surfaces
        s8reset.reset_clean_env(tmp_path, surfaces=("sidecars",))
        chats = _plant_s7b(tmp_path)
        res = scan_orphan_sidecars(str(chats), keep_n=0, max_age_days=30, now=_S7B_NOW)
        assert res["count"] == 0  # EXPECTED to fail under the mutant (chat A surfaces)

    def _age_killed():            # max_age_days=0 -> chat B (young-beyond-keep_n) surfaces
        s8reset.reset_clean_env(tmp_path, surfaces=("sidecars",))
        chats = _plant_s7b(tmp_path)
        res = scan_orphan_sidecars(str(chats), keep_n=3, max_age_days=0, now=_S7B_NOW)
        assert res["count"] == 0  # EXPECTED to fail under the mutant (chat B idx>=3 surfaces)

    def _real():
        s8reset.reset_clean_env(tmp_path, surfaces=("sidecars",))
        _s7b_should_pass(tmp_path)

    assert _runs_green(_recency_killed) is False   # RED: count>0 under keep_n=0
    assert _runs_green(_age_killed) is False        # RED: count>0 under max_age_days=0
    assert _runs_green(_real) is True               # GREEN restored
