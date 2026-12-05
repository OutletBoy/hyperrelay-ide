# tests/test_s8_scn_s4.py
"""S8 pass^k scenarios for the route-level single-file rows (corpus: s4_move_
stable_restore, s4_outside_root_refuse_after_move, fork_rewind_no_resurrection).

Per-path INVOCATION is proven by SEALED tests (cited, not duplicated):
  - move-stable: test_s4_move_stable_revert.py::test_move_stable_revert_restores_at_new_location (:17)
  - outside-root: ::test_outside_root_refuses_after_move (:55) + ::test_dual_read_legacy_absolute_outside_root_applies_in_place (:104)
  - fork-rewind: test_fork_and_rewind_endpoint.py::test_fork_and_rewind_deletes_file_created_after_anchor (:237)

Each row carries a PARAM-style standing mutant (two-run: the mutant is a bound-
puid / record-shape / selected-record parameter, NOT a setattr around an
unchanged scenario -> avoids the 'scenario undoes the mutant' trap by
construction). NO production seam (Task-3 'check first, then neither')."""
import os, shutil, hashlib
from pathlib import Path

import pytest

from server.engine_rebuild import portable_revert_path as P
from server.engine_rebuild import revert_engine_redux as redux
from server.engine_rebuild.edit_log import (
    get_default_edit_log, FileEditRecord, compute_content_hash)
from verification.s8 import reset as s8reset
from verification.s8.runner import run_passk
from verification.s8.mutant_harness import _runs_green
from verification.s8 import scenario_support as sup


@pytest.fixture(autouse=True)
def _isolate_singleton():
    log = get_default_edit_log()
    saved = log._storage_dir
    saved_cru = P.current_root_and_uuid     # S4 rows rebind this; restore at teardown
    log._records.clear(); log._loaded_sessions.clear()
    log._storage_dir = None
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved
        P.current_root_and_uuid = saved_cru


def _h(s): return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _bind_puid(root, puid):
    """Bind current_root_and_uuid (revert_core reads it at :198) + return the
    coupled chats-dir string the coupling guard checks (basename(dirname)==puid)."""
    P.current_root_and_uuid = lambda: (str(root), puid)
    return os.path.join("relay", "workspaces", puid, "chats")


# ---------------- s4 move-stable restore ----------------

def _move_stable_should_pass(relay_root: Path, *, absolute_record: bool) -> None:
    """Port of :17 against the bound singleton: after the project folder MOVES, a
    PORTABLE record restores at the NEW location. absolute_record=True = the MUTANT
    (OLD absolute-keyed design -> no match after move -> no restore)."""
    old_root = relay_root / "proj_old"; new_root = relay_root / "proj_new"
    shutil.rmtree(old_root, ignore_errors=True); shutil.rmtree(new_root, ignore_errors=True)
    sup.bind_relay(relay_root)
    log = get_default_edit_log()
    from server.routes.engine_rebuild_revert_core import revert_last
    (old_root / "src").mkdir(parents=True)
    (old_root / "src" / "app.py").write_text("NEW", encoding="utf-8")
    if absolute_record:
        rec = FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
            path=str(old_root / "src" / "app.py"), path_portable=False, origin_project=None,
            operation="write", pre_content="OLD", pre_content_hash=_h("OLD"),
            post_content_hash=_h("NEW"), is_create=False)
    else:
        rec = FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
            path="src/app.py", path_portable=True, origin_project=None,
            operation="write", pre_content="OLD", pre_content_hash=_h("OLD"),
            post_content_hash=_h("NEW"), is_create=False)
    log.record(rec)
    shutil.move(str(old_root), str(new_root))
    chats = _bind_puid(new_root, "UUID-move")
    res = revert_last("CHATU", "src/app.py", working_dir=str(new_root), chats_dir=chats)
    assert res.reverted is True
    assert (new_root / "src" / "app.py").read_text(encoding="utf-8") == "OLD"


def test_s4_move_stable_restore_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
    r = run_passk("s4_move_stable_restore", "data_loss", k=10,
                  run_trial=lambda: _move_stable_should_pass(tmp_path, absolute_record=False),
                  reset=reset, mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_s4_move_stable_mutant_discriminates(tmp_path):
    def _mut():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _move_stable_should_pass(tmp_path, absolute_record=True)
    def _real():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _move_stable_should_pass(tmp_path, absolute_record=False)
    assert _runs_green(_mut) is False     # absolute record -> no restore after move -> RED
    assert _runs_green(_real) is True


# ---------------- s4 outside-root refuse after move ----------------

def _outside_root_should_pass(relay_root: Path, *, mutant_puid: bool) -> None:
    """Port of :55: an outside-root edit whose project moved (origin_project !=
    current puid) REFUSES (no write to the stale path). mutant_puid=True binds
    puid == origin_project -> the :226 refuse (origin_project != _puid) does NOT
    fire -> the stale-path file is clobbered."""
    ext = relay_root / "ext"; shutil.rmtree(ext, ignore_errors=True); ext.mkdir(parents=True)
    sup.bind_relay(relay_root)
    log = get_default_edit_log()
    from server.routes.engine_rebuild_revert_core import revert_last
    outside = ext / "x.txt"; outside.write_text("NEW", encoding="utf-8")
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path=str(outside), path_portable=False, origin_project="UUID-old", operation="write",
        pre_content="OLD", pre_content_hash=_h("OLD"), post_content_hash=_h("NEW"), is_create=False))
    chats = _bind_puid(relay_root / "root", "UUID-old" if mutant_puid else "UUID-NEW")
    res = revert_last("CHATU", str(outside), working_dir=str(relay_root / "root"), chats_dir=chats)
    assert res.reverted is False and res.kind == "outside_root_moved"
    assert outside.read_text(encoding="utf-8") == "NEW"    # not clobbered to the stale path


def test_s4_outside_root_refuse_after_move_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
    r = run_passk("s4_outside_root_refuse_after_move", "data_loss", k=10,
                  run_trial=lambda: _outside_root_should_pass(tmp_path, mutant_puid=False),
                  reset=reset, mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_s4_outside_root_mutant_discriminates(tmp_path):
    def _mut():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _outside_root_should_pass(tmp_path, mutant_puid=True)
    def _real():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _outside_root_should_pass(tmp_path, mutant_puid=False)
    assert _runs_green(_mut) is False     # puid==origin -> refuse misfires -> clobber -> RED
    assert _runs_green(_real) is True


# ---------------- fork-rewind no resurrection ----------------

def _fork_rewind_should_pass(relay_root: Path, *, select_recent: bool) -> None:
    """A file CREATED after the anchor must be DELETED on revert (oldest is_create
    record), NOT resurrected. Drives the convergent redux engine with the SELECTED
    record as the variable: oldest(is_create)=>delete (correct); select_recent=True
    is the MUTANT -> most_recent(modify)=>restore 'v1' (resurrection)."""
    chats_dir, _ = sup.bind_relay(relay_root)
    log = get_default_edit_log()
    f = relay_root / "created.txt"; f.write_text("v2", encoding="utf-8")    # AI's last-left = v2
    oldest = FileEditRecord(edit_id="c1", session_id="s1", timestamp_iso="2026-06-20T00:00:01+00:00",
        path="created.txt", path_portable=True, origin_project=None, operation="create",
        pre_content="", pre_content_hash=compute_content_hash(""),
        post_content_hash=compute_content_hash("v1"), is_create=True)
    recent = FileEditRecord(edit_id="m1", session_id="s1", timestamp_iso="2026-06-20T00:00:02+00:00",
        path="created.txt", path_portable=True, origin_project=None, operation="edit",
        pre_content="v1", pre_content_hash=compute_content_hash("v1"),
        post_content_hash=compute_content_hash("v2"), is_create=False)
    log.record(oldest); log.record(recent)
    rec = recent if select_recent else oldest
    fr = redux.classify_file(str(f), rec)
    redux.execute_revert([fr], "s1", edit_log=log, chats_dir=str(chats_dir), working_dir=str(relay_root))
    assert not f.exists()    # created-after-anchor file DELETED, not resurrected


def test_fork_rewind_no_resurrection_passk(tmp_path):
    reset = lambda: s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
    r = run_passk("fork_rewind_no_resurrection", "data_loss", k=10,
                  run_trial=lambda: _fork_rewind_should_pass(tmp_path, select_recent=False),
                  reset=reset, mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_fork_rewind_mutant_discriminates(tmp_path):
    def _mut():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _fork_rewind_should_pass(tmp_path, select_recent=True)
    def _real():
        s8reset.reset_clean_env(tmp_path, surfaces=("editlog", "chats"))
        _fork_rewind_should_pass(tmp_path, select_recent=False)
    assert _runs_green(_mut) is False     # most_recent selection -> restore 'v1' (resurrected) -> RED
    assert _runs_green(_real) is True
