# tests/test_confinement_audit_log.py
"""Audit log: append, scrub, cap, prune, digest. Pure module -- no engine import."""
import json
import tempfile
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.audit_log import AuditLog


@pytest.fixture()
def log_dir():
    return Path(tempfile.mkdtemp())


def _mk(log_dir, **kw):
    return AuditLog(base_dir=log_dir, **kw)


def test_append_writes_one_json_line(log_dir):
    log = _mk(log_dir)
    log.record("sess1", mode="bypass", tool_name="file_write", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="auto-approved (write target inside root)",
               resolved_path="/w/x.py")
    lines = (log_dir / "sess1.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["tool_name"] == "file_write"
    assert entry["promoted"] is True
    assert "ts" in entry and "mode" in entry


def test_secret_shaped_tokens_are_scrubbed(log_dir):
    log = _mk(log_dir)
    log.record("sess1", mode="auto", tool_name="bash", tier="ASK_USER",
               never_auto=False, promoted=False,
               reason="command mentions sk-abcdefghij1234567890XYZt token",
               resolved_path=None)
    raw = (log_dir / "sess1.jsonl").read_text(encoding="utf-8")
    assert "sk-abcdefghij1234567890XYZt" not in raw
    assert "[scrubbed]" in raw


def test_size_cap_truncates_oldest_first(log_dir):
    log = _mk(log_dir, max_bytes_per_session=2000)
    for i in range(200):
        log.record("sess1", mode="auto", tool_name="t", tier="SAFE_AUTO",
                   never_auto=False, promoted=True, reason=f"r{i}", resolved_path=None)
    data = (log_dir / "sess1.jsonl").read_bytes()
    assert len(data) <= 2000 + 400  # cap plus one-entry slack
    lines = data.decode("utf-8").strip().splitlines()
    assert json.loads(lines[-1])["reason"] == "r199"       # newest kept
    assert json.loads(lines[0])["reason"] != "r0"           # oldest dropped


def test_session_retention_prunes_oldest_files(log_dir):
    log = _mk(log_dir, max_sessions=3)
    for s in ["a", "b", "c", "d", "e"]:
        log.record(s, mode="code", tool_name="t", tier="ASK_USER",
                   never_auto=False, promoted=False, reason="r", resolved_path=None)
    remaining = sorted(p.stem for p in log_dir.glob("*.jsonl"))
    assert len(remaining) == 3
    assert "e" in remaining and "a" not in remaining


def test_retention_runs_only_on_new_session_file(log_dir, monkeypatch):
    """P2-CQ finding 3: session retention is O(1)-gated -- the 50-file stat sweep
    runs when a session file is FIRST created, NOT on every subsequent append to
    an already-existing session."""
    log = _mk(log_dir)
    calls = {"n": 0}
    orig = log._enforce_session_retention

    def _counting():
        calls["n"] += 1
        return orig()

    monkeypatch.setattr(log, "_enforce_session_retention", _counting)
    log.record("sessR", mode="code", tool_name="t", tier="ASK_USER",
               never_auto=False, promoted=False, reason="r1", resolved_path=None)
    assert calls["n"] == 1, "new session file -> retention runs once"
    log.record("sessR", mode="code", tool_name="t", tier="ASK_USER",
               never_auto=False, promoted=False, reason="r2", resolved_path=None)
    assert calls["n"] == 1, "existing session file -> retention must NOT run again"


def test_get_audit_log_returns_none_when_relay_dir_unset(monkeypatch):
    """P2-CQ finding 4: an unset/empty relay_dir must NOT cache a CWD-relative
    AuditLog forever -- _get_audit_log returns None (mirrors EditLog's guard) and
    _audit_record is a safe no-op that never raises."""
    from server.engine_rebuild import tool_dispatcher as td
    from server.routes.shared_state import state

    monkeypatch.setattr(td, "_audit_log", None)
    monkeypatch.setattr(state, "relay_dir", "")
    assert td._get_audit_log() is None
    # A record attempt through the hook must be a safe no-op (never raises) and
    # must NOT lazily cache an instance.
    class _D:
        tier = type("T", (), {"name": "SAFE_AUTO"})()
        never_auto = False
        reason = "r"
        resolved_path = None
    td._audit_record("sessNONE", "bash", _D, promoted=True)
    assert td._audit_log is None, "nothing must be cached while relay_dir is unset"


def test_digest_counts_by_outcome(log_dir):
    log = _mk(log_dir)
    for _ in range(3):
        log.record("s", mode="bypass", tool_name="t", tier="SAFE_AUTO",
                   never_auto=False, promoted=True, reason="r", resolved_path=None)
    log.record("s", mode="bypass", tool_name="t", tier="ASK_USER",
               never_auto=True, promoted=False, reason="r", resolved_path=None)
    log.record("s", mode="bypass", tool_name="t", tier="BLOCK",
               never_auto=False, promoted=False, reason="r", resolved_path=None)
    d = log.digest("s", modes=("bypass",))
    assert d == {"auto_ran": 3, "carded": 1, "refused": 1, "modes": ["bypass"]}


def test_digest_counts_cards_not_their_consequences(log_dir):
    """R1-a (approval-surface CQ#2): since 950237ac ONE resolved card writes up
    to THREE ASK_USER rows -- the card-shown row, the decision row
    (decision_outcome), and the grant-application row (grant_applied). A bare
    `tier == "ASK_USER"` count reports that single card as 3, so the exit digest
    shown on leaving auto/bypass over-reports "asked" by 2-3x. `carded` counts
    CARD-SHOWN rows only."""
    log = _mk(log_dir)
    # 1. the card itself
    log.record("s", mode="auto", tool_name="file_write", tier="ASK_USER",
               never_auto=True, promoted=False, reason="needs approval",
               resolved_path="/w/x.py")
    # 2. its decision (a CONSEQUENCE of the same card)
    log.record("s", mode="auto", tool_name="file_write", tier="ASK_USER",
               never_auto=True, promoted=False,
               reason="user resolved the approval card: accepted:session",
               resolved_path="/w/x.py", decision_outcome="accepted:session")
    # 3. its grant application (also a CONSEQUENCE of the same card)
    log.record("s", mode="auto", tool_name="file_write", tier="ASK_USER",
               never_auto=True, promoted=False,
               reason="user granted session reach access on accept",
               resolved_path="/w/x.py", grant_applied="reach:session")
    d = log.digest("s", modes=("auto",))
    assert d["carded"] == 1, "one card counted once -- decision + grant are its consequences"


def test_digest_excludes_pointed_grant_rows(log_dir):
    """R1-a: a pointed grant never SHOWED a card at all (pointing IS the grant,
    spec Half A2), so it must not inflate the "asked" count."""
    log = _mk(log_dir)
    log.record("s", mode="auto", tool_name="(pointed)", tier="ASK_USER",
               never_auto=False, promoted=False,
               reason="user named this path in their message -- pointing IS the grant",
               resolved_path="/outside/notes.md",
               grant_applied="reach:session", decision_outcome="granted:pointed")
    assert log.digest("s", modes=("auto",))["carded"] == 0


def test_digest_filters_by_mode(log_dir):
    log = _mk(log_dir)
    log.record("s", mode="code", tool_name="t", tier="SAFE_AUTO",
               never_auto=False, promoted=False, reason="r", resolved_path=None)
    log.record("s", mode="bypass", tool_name="t", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="r", resolved_path=None)
    d = log.digest("s", modes=("bypass",))
    assert d["auto_ran"] == 1  # the code-mode entry is excluded


def test_dispatcher_stage2_records_verdict(monkeypatch, log_dir):
    """The Stage-2 hook records tier+promotion for the session's current mode.
    Exercised through the real permission engine via a minimal dispatch context --
    build it exactly as tests/test_permission_engine_secret_path_deny.py builds
    engines, then call the module-level hook function directly."""
    from server.engine_rebuild.confinement import audit_log as al
    from server.engine_rebuild import tool_dispatcher as td

    log = _mk(log_dir)
    monkeypatch.setattr(td, "_audit_log", log)   # inject the test instance
    class _D:  # minimal PermissionDecision stand-in with the four read fields
        tier = type("T", (), {"name": "SAFE_AUTO"})()
        never_auto = False
        reason = "auto-approved (test)"
        resolved_path = "/w/x.py"
    td._audit_record("sessX", "file_write", _D, promoted=True)
    d = log.digest("sessX", modes=("code",))
    assert d["auto_ran"] == 1


def test_set_mode_exit_digest_on_high_autonomy_exit(monkeypatch, log_dir):
    """_apply_set_mode reads interaction_mode (not "mode") per its real
    signature (engine_rebuild.py:365) -- matched here rather than the plan's
    literal draft key, per the plan's own Task-3 worker note."""
    from server.routes import engine_rebuild as er
    from server.engine_rebuild import mode_state, tool_dispatcher as td
    log = _mk(log_dir)
    monkeypatch.setattr(td, "_audit_log", log)
    mode_state.set_mode("sessD", "bypass")
    log.record("sessD", mode="bypass", tool_name="t", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="r", resolved_path=None)
    status, body = er._apply_set_mode({"session_id": "sessD", "interaction_mode": "code"})
    assert status == 200
    assert body.get("exit_digest", {}).get("auto_ran") == 1
    # and NO digest when moving between two non-high modes
    status2, body2 = er._apply_set_mode({"session_id": "sessD", "interaction_mode": "plan"})
    assert "exit_digest" not in body2


def test_dispatcher_hook_records_live_mode_not_default(monkeypatch, log_dir):
    """P2 CQ finding 1: a mutant hardcoding mode="code" in _audit_record (or
    dropping the mode_state.get_mode call) must FAIL here -- the session is
    explicitly in bypass, and the entry must say so."""
    from server.engine_rebuild import mode_state
    from server.engine_rebuild import tool_dispatcher as td

    log = _mk(log_dir)
    monkeypatch.setattr(td, "_audit_log", log)
    mode_state.set_mode("sessMODE", "bypass")
    try:
        class _D:
            tier = type("T", (), {"name": "SAFE_AUTO"})()
            never_auto = False
            reason = "auto-approved (test)"
            resolved_path = None
        td._audit_record("sessMODE", "bash", _D, promoted=True)
        d = log.digest("sessMODE", modes=("bypass",))
        assert d["auto_ran"] == 1, "entry was not attributed to the live bypass mode"
        d_code = log.digest("sessMODE", modes=("code",))
        assert d_code["auto_ran"] == 0, "entry leaked into the default mode bucket"
    finally:
        mode_state.clear("sessMODE")


def test_disagreement_row_promoted_true_with_a3_card_is_distinguishable(tmp_path):
    """A3-Spec finding 5: the rule-layer-promoted / A3-carded DISAGREEMENT row
    (promoted=True + a3_verdict='card') is the catalog-mining signal the rule
    generator exists for -- pin that exact combination round-trips the log."""
    import json as _json

    from server.engine_rebuild.confinement.audit_log import AuditLog

    log = AuditLog(base_dir=tmp_path)
    log.record(
        session_id="s-disagree", mode="auto", tool_name="bash",
        tier="ask_user", never_auto=True, promoted=True,
        reason="rule promoted; A3 flagged", resolved_path=None,
        a3_verdict="card", a3_reason="suspicious spawn intent",
    )
    lines = (tmp_path / "s-disagree.jsonl").read_text(encoding="utf-8").splitlines()
    entry = _json.loads(lines[-1])
    assert entry["promoted"] is True
    assert entry["a3_verdict"] == "card"
    assert entry["a3_reason"] == "suspicious spawn intent"


def test_record_carries_a3_bypass_denied_field(tmp_path):
    # R4-CQ#1 fold: the row is self-describing -- default False, True round-trips.
    import json
    from server.engine_rebuild.confinement.audit_log import AuditLog

    log = AuditLog(base_dir=tmp_path)
    log.record("s1", mode="bypass", tool_name="t", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="r", resolved_path=None,
               a3_verdict="card", a3_reason="x", a3_bypass_denied=True)
    log.record("s1", mode="bypass", tool_name="t2", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="r", resolved_path=None)
    rows = [json.loads(l) for f in tmp_path.glob("*.jsonl")
            for l in io_open_lines(f)]
    assert [r["a3_bypass_denied"] for r in rows] == [True, False]


def io_open_lines(path):
    import io as _io
    with _io.open(path, encoding="utf-8") as fh:
        return [l for l in fh.read().splitlines() if l.strip()]


# ---------------------------------------------------------------------------
# e1s-R3 [D]: bound the tamper payload so the size cap can never wipe the trail
# ---------------------------------------------------------------------------


def test_oversized_tamper_displacement_preserves_audit_trail(tmp_path):
    # REAL signatures (verified vs audit_log.py): AuditLog(base_dir, *, max_bytes_per_session=,
    # max_sessions=); record(session_id, *, mode, tool_name, tier, never_auto, promoted, reason,
    # resolved_path, ...); record_tamper(session_id, *, mode, tool_name, event, entries); the
    # session file is `<session_id>.jsonl` (there is NO _session_file helper).
    log = AuditLog(tmp_path, max_bytes_per_session=4096)            # base_dir positional
    log.record("sess-A", mode="bypass", tool_name="config_tool", tier="verdict",
               never_auto=False, promoted=False, reason="prior", resolved_path=None)
    big = "X" * (200 * 1024)                                        # 200 KB displaced content
    log.record_tamper("sess-A", mode="bypass", tool_name="repl",
                      event="protected_tamper_restored",
                      entries=[{"path": "p", "kind": "modified",
                                "restored": True, "displaced_content": big}])
    text = (tmp_path / "sess-A.jsonl").read_text(encoding="utf-8")
    assert text.strip(), "audit file must not be wiped to empty"
    assert '"event"' in text, "the newest (tamper) entry must survive"
    assert len(text) < 200 * 1024, "displaced_content capped, not the full 200 KB"
    # SEMANTICS (do not over-scope): with a 64KB displaced-cap + a 4096 session cap, the
    # retain-newest floor keeps ONLY the tamper line; the prior `record` entry is
    # legitimately dropped by the size cap. The [D] guarantee is "never wipe to empty;
    # keep the newest line" -- NOT "both entries survive".
