"""Shadow snapshot: batch capture (writes+deletes, binary-safe), manifest, prune."""
import json
import logging
import os
import tempfile
import time
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.shadow_snapshot import ShadowSnapshotStore


@pytest.fixture()
def store_dir():
    return Path(tempfile.mkdtemp())


class _Op:
    """Minimal StagedOperation stand-in: the four fields capture() reads."""
    def __init__(self, path, op_type, backup):
        self.path = Path(path)
        self.op_type = op_type          # "write" | "edit" | "delete"
        self.backup = backup            # bytes | None (None = create, no prior file)


def test_capture_writes_backup_bytes_and_manifest(store_dir):
    store = ShadowSnapshotStore(base_dir=store_dir)
    ops = [
        _Op("/w/a.py", "edit", b"old a"),
        _Op("/w/new.py", "write", None),               # create: no bytes to save
        _Op("/w/gone.bin", "delete", b"\x00\xffRAW"),  # binary-safe
    ]
    batch = store.capture("sess1", ops)
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["ops"]) == 3
    saved = {e["original_path"]: e for e in manifest["ops"]}
    assert saved["/w/a.py"]["saved_as"] is not None
    assert saved["/w/new.py"]["saved_as"] is None      # creates carry no backup
    deleted_entry = saved["/w/gone.bin"]
    assert deleted_entry["op_type"] == "delete"
    assert (batch / deleted_entry["saved_as"]).read_bytes() == b"\x00\xffRAW"
    assert deleted_entry["saved_as"].startswith("deleted/")


def test_capture_is_binary_safe_where_editlog_is_not(store_dir):
    store = ShadowSnapshotStore(base_dir=store_dir)
    raw = bytes(range(256))
    batch = store.capture("sess1", [_Op("/w/blob.dat", "edit", raw)])
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    assert (batch / manifest["ops"][0]["saved_as"]).read_bytes() == raw


def test_prune_by_batch_count(store_dir):
    store = ShadowSnapshotStore(base_dir=store_dir, max_batches=3)
    for i in range(5):
        store.capture("sess1", [_Op(f"/w/f{i}.py", "edit", b"x")])
        time.sleep(0.01)  # distinct mtimes for deterministic oldest-first
    batches = list((store_dir / "sess1").iterdir())
    assert len(batches) == 3


def test_prune_by_age(store_dir, monkeypatch):
    store = ShadowSnapshotStore(base_dir=store_dir, max_age_days=7)
    old = store.capture("sess1", [_Op("/w/f.py", "edit", b"x")])
    # Age the batch dir 8 days by rewinding its mtime.
    import os
    past = time.time() - 8 * 86400
    os.utime(old, (past, past))
    store.capture("sess1", [_Op("/w/g.py", "edit", b"y")])
    assert not old.exists()


def test_capture_failure_is_contained(store_dir):
    """A broken op (unserialisable) must not raise out of capture()."""
    store = ShadowSnapshotStore(base_dir=store_dir)
    class _Bad:
        path = Path("/w/bad")
        op_type = "edit"
        @property
        def backup(self):
            raise OSError("backing store exploded")
    batch = store.capture("sess1", [_Bad(), _Op("/w/ok.py", "edit", b"fine")])
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    entries = {e["original_path"]: e for e in manifest["ops"]}
    assert entries["/w/ok.py"]["saved_as"] is not None      # good op still captured
    assert entries["/w/bad"]["error"]                        # bad op recorded, not raised


# ---------------------------------------------------------------------------
# Lifecycle polish (2026-07-18): one-time base-dir orphan sweep + total-session
# cap + prune logging + production-glue coverage.
# ---------------------------------------------------------------------------


def test_orphan_sweep_deletion_scope(store_dir):
    """MANDATORY deletion-scope tripwire (P4 data-safety). The one-time base-dir
    orphan sweep at FIRST capture must reap aged-out orphan batches AND over-cap
    DEAD sessions, while SPARING in-window-under-cap batches, the active
    session's fresh batch, AND -- the row that catches over-deletion -- the
    RESUMED-OLD active session ENTIRELY, regardless of its (old) dir mtime."""
    now = time.time()
    AGED = now - 8 * 86400      # beyond the 7-day age window
    FRESH = now - 3600          # in-window (1h old)

    def seed(session, batch_name, batch_mtime, session_mtime):
        b = store_dir / session / batch_name
        b.mkdir(parents=True, exist_ok=True)
        (b / "manifest.json").write_text("{}", encoding="utf-8")
        os.utime(b, (batch_mtime, batch_mtime))
        os.utime(store_dir / session, (session_mtime, session_mtime))  # parent LAST
        return b

    # (e) RESUMED-OLD ACTIVE: dir mtime older than everything AND beyond the age
    # window; holds an in-window batch. Pre-seeded BEFORE its new capture runs.
    active_batch = seed("active", "20260101T000000-0001", FRESH, now - 30 * 86400)
    # (b) in-window batch in a DEAD session, recent session mtime (under cap).
    batch_b = seed("dead_b", "20260101T000000-0001", FRESH, now - 1)
    # (a) aged-out orphan batch in a DEAD session (session itself survives cap).
    batch_a = seed("dead_a", "20260101T000000-0001", AGED, now - 2)
    # filler in-window DEAD session that survives the cap (fills the N-1 slot).
    seed("dead_c", "20260101T000000-0001", FRESH, now - 3)
    # (d) two OLDEST DEAD sessions that exceed the cap -> deleted ENTIRELY.
    seed("dead_d", "20260101T000000-0001", FRESH, now - 100)
    seed("dead_e", "20260101T000000-0001", FRESH, now - 200)

    store = ShadowSnapshotStore(base_dir=store_dir, max_sessions=4, max_age_days=7)
    fresh_active = store.capture("active", [_Op("/w/x.py", "edit", b"live")])

    # DELETED by the sweep:
    assert not batch_a.exists(), "(a) aged-out orphan batch must be reaped"
    assert not (store_dir / "dead_d").exists(), "(d) over-cap oldest DEAD session reaped"
    assert not (store_dir / "dead_e").exists(), "(d) over-cap oldest DEAD session reaped"
    # SPARED by the sweep:
    assert batch_b.exists(), "(b) in-window under-cap batch must survive"
    assert (store_dir / "dead_a").exists(), "(a)'s session (under cap) survives; only its batch went"
    assert (store_dir / "dead_c").exists(), "filler under-cap DEAD session survives"
    assert fresh_active.exists(), "(c) the active session's fresh batch survives"
    assert (store_dir / "active").exists(), "(e) active session survives ENTIRELY"
    assert active_batch.exists(), \
        "(e) active's pre-seeded in-window batch survives regardless of old mtime"


def test_orphan_sweep_runs_once_per_process(store_dir):
    """The sweep is idempotent: it reclaims on the FIRST capture only, then the
    flag suppresses it -- a later dead-session drop is NOT re-swept mid-process."""
    store = ShadowSnapshotStore(base_dir=store_dir, max_sessions=2, max_age_days=7)
    store.capture("live", [_Op("/w/a.py", "edit", b"x")])   # first capture -> sweep fired
    # After the flag is set, plant an over-cap dead session; a second capture must
    # NOT reap it (the sweep is one-shot, not a per-capture reaper of other dirs).
    (store_dir / "planted").mkdir(parents=True, exist_ok=True)
    os.utime(store_dir / "planted", (time.time() - 999, time.time() - 999))
    store.capture("live", [_Op("/w/b.py", "edit", b"y")])   # second capture -> no sweep
    assert (store_dir / "planted").exists(), "sweep must not re-run after the first capture"


def test_prune_logs_on_error(store_dir, caplog):
    """P4-CQ LOW: the best-effort prune guard must leave a forensic WARNING --
    the BOUNDED guarantee depends on pruning, so silence is unacceptable."""
    store = ShadowSnapshotStore(base_dir=store_dir)
    with caplog.at_level(logging.WARNING):
        # A session path that does not exist -> iterdir raises FileNotFoundError
        # (an OSError subclass) inside _prune's guard.
        store._prune("session-that-does-not-exist")
    assert "prune" in caplog.text.lower()


def test_get_shadow_store_binds_relay_dir_and_is_singleton(monkeypatch, tmp_path):
    """P4-CQ MEDIUM production glue: _get_shadow_store binds <relay_dir>/snapshots
    and returns the SAME instance on the second call."""
    from server.engine_rebuild import staging as st
    from server.routes.shared_state import state

    monkeypatch.setattr(st, "_shadow_store", None)          # clear the process singleton
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    s1 = st._get_shadow_store()
    assert s1 is not None
    assert s1._base == Path(str(tmp_path)) / "snapshots"
    s2 = st._get_shadow_store()
    assert s2 is s1                                          # singleton identity


def test_get_shadow_store_returns_none_when_relay_dir_unset(monkeypatch):
    """No relay dir bound yet (early bootstrap / test import) -> None, capture skipped."""
    from server.engine_rebuild import staging as st
    from server.routes.shared_state import state

    monkeypatch.setattr(st, "_shadow_store", None)
    monkeypatch.setattr(state, "relay_dir", "")
    assert st._get_shadow_store() is None


def test_get_shadow_store_contains_construction_failure(monkeypatch, tmp_path):
    """The try/except contains a construction failure to None -- never raises into
    the commit path."""
    from server.engine_rebuild import staging as st
    from server.routes.shared_state import state

    monkeypatch.setattr(st, "_shadow_store", None)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))

    def _boom(*a, **k):
        raise RuntimeError("construction exploded")

    monkeypatch.setattr(st, "ShadowSnapshotStore", _boom)
    assert st._get_shadow_store() is None


def test_staging_commit_captures_before_phase2(monkeypatch, store_dir, tmp_path):
    """A real StagingArea commit produces a snapshot batch containing the
    pre-mutation bytes of an edited file and a deleted file."""
    from server.engine_rebuild import staging as st
    from server.engine_rebuild.confinement import shadow_snapshot as ss

    store = ShadowSnapshotStore(base_dir=store_dir)
    monkeypatch.setattr(st, "_shadow_store", store)

    victim = tmp_path / "victim.txt"; victim.write_text("keep me", encoding="utf-8")
    edited = tmp_path / "edited.txt"; edited.write_text("v1", encoding="utf-8")

    # Adapted to the real StagingArea (staging.py): ctor takes working_dir; the
    # session id is bound via set_session_context() (commit() takes no arg and
    # reads self._session_id — the same source _build_record_for_op uses).
    area = st.StagingArea(str(tmp_path))
    area.set_session_context("sessS")
    area.stage_write(str(edited), "v2")
    area.stage_delete(str(victim))
    area.commit()

    batches = list((store_dir / "sessS").iterdir())
    assert len(batches) == 1
    manifest = json.loads((batches[0] / "manifest.json").read_text(encoding="utf-8"))
    by_path = {e["original_path"]: e for e in manifest["ops"]}
    # Manifest keys are Path.as_posix()-normalised (the module's portable form),
    # so look up by the same normalisation rather than raw str(path).
    assert (batches[0] / by_path[victim.as_posix()]["saved_as"]).read_bytes() == b"keep me"
    assert (batches[0] / by_path[edited.as_posix()]["saved_as"]).read_bytes() == b"v1"
