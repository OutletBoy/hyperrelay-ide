"""T1-c do-time gate (Task 4): the confinement SECRET floor enforced at the real
pre-syscall seam -- StagingArea.commit(). Closes the verdict-time/do-time gap: a
secret-path op that slipped past classification is refused before any target is
mutated. Reach do-time is deferred to T1-e (see gate.check_staged_ops_for_secrets).
"""
import pytest
from pathlib import Path

from server.engine_rebuild import staging as st
from server.engine_rebuild.confinement import gate as cgate
from server.engine_rebuild.confinement.gate import ConfinementRefusal


def test_dotime_gate_aborts_commit_before_swap(tmp_path):
    """A batch containing a secret-path op aborts BEFORE any swap: no target
    mutated, no tempfile left behind, a typed ConfinementRefusal surfaces."""
    victim = tmp_path / "ok.txt"
    victim.write_text("v1", encoding="utf-8")
    secret = tmp_path / ".env"
    secret.write_text("KEY=1", encoding="utf-8")

    area = st.StagingArea(str(tmp_path))       # real ctor per live read
    area.set_session_context("sessD")
    area.stage_write(str(victim), "v2")
    area.stage_write(str(secret), "stolen")    # the op the gate must kill

    with pytest.raises(ConfinementRefusal):
        area.commit()                          # real signature per live read

    assert victim.read_text(encoding="utf-8") == "v1"   # NOTHING swapped
    assert secret.read_text(encoding="utf-8") == "KEY=1"
    leftovers = [p for p in tmp_path.iterdir() if p.name not in ("ok.txt", ".env")]
    assert leftovers == []                     # aborted before Phase 1 -> no tempfiles


def test_dotime_gate_infra_failure_does_not_block_clean_batch(tmp_path, monkeypatch):
    """A gate INFRASTRUCTURE failure (not a refusal) on a CLEAN batch is caught,
    logged, and the commit proceeds -- a broken safety net must not corrupt the
    two-phase commit; the classify-time gate remains the primary line."""
    victim = tmp_path / "ok.txt"
    victim.write_text("v1", encoding="utf-8")

    def _boom(ops):
        raise RuntimeError("gate infra down")

    monkeypatch.setattr(cgate, "check_staged_ops_for_secrets", _boom)

    area = st.StagingArea(str(tmp_path))
    area.stage_write(str(victim), "v2")
    result = area.commit()                     # must NOT raise

    assert victim.read_text(encoding="utf-8") == "v2"   # commit proceeded
    assert Path(str(victim)) in [Path(str(p)) for p in result]


def test_dotime_gate_allows_clean_in_root_batch(tmp_path):
    """A clean in-root, non-secret batch commits normally through the do-time gate."""
    a = tmp_path / "a.txt"
    a.write_text("old", encoding="utf-8")
    area = st.StagingArea(str(tmp_path))
    area.stage_write(str(a), "new")
    area.commit()
    assert a.read_text(encoding="utf-8") == "new"
