"""test_confinement_protected_integrity.py -- the T1-e1s R2 opaque-executor floor.

Covers the post-execution detect-and-restore net (protected_integrity), the T2
protected-surface payload speed-bump (permission_engine + protected_paths), the
effects.py truthfulness signal (analysis_skipped), and the end-to-end dispatcher
wiring (begin_window -> execute-that-tampers -> verify_and_restore -> restore + notice).

Every tripwire names the MUTANT it kills (ADR-022 oracle provenance: the oracle is
the SPEC/incident, never the current code).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement import protected_integrity as pi
from server.engine_rebuild.confinement.protected_paths import (
    payload_references_protected_surface,
    protected_roots,
)
from server.engine_rebuild.confinement.effects import resolve_effects, EffectSet
from server.engine_rebuild.confinement.a3_band import consult_markers, MARKER_RESOLUTION_NOTES
from server.routes.shared_state import state


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------

@pytest.fixture
def relay(tmp_path, monkeypatch):
    """Bind a tmp relay dir + seed the protected surface with pristine files, and
    reset all module-global integrity state around the test."""
    rd = tmp_path / "relay"
    (rd / "confinement").mkdir(parents=True)
    (rd / "egress").mkdir(parents=True)
    (rd / "audit").mkdir(parents=True)
    (rd / "snapshots").mkdir(parents=True)
    (rd / "a3_overseer.json").write_text('{"enabled": true}\n', encoding="utf-8")
    (rd / "config.json").write_text('{"feature_flags": {"agentic_auto_approve": false}}\n', encoding="utf-8")
    (rd / "confinement" / "path-grants.json").write_text('{"grants": []}\n', encoding="utf-8")
    (rd / "egress" / "host-grants.json").write_text('{"hosts": []}\n', encoding="utf-8")
    (rd / "audit" / "s1.jsonl").write_text('{"ts": "t0"}\n', encoding="utf-8")
    (rd / "snapshots" / "manifest.json").write_text('{"snap": 1}\n', encoding="utf-8")

    monkeypatch.setattr(state, "relay_dir", str(rd), raising=False)
    pi.reset_state()
    # Reset the dispatcher's cached AuditLog so tamper entries land in THIS tmp relay.
    import server.engine_rebuild.tool_dispatcher as td
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    yield rd
    pi.reset_state()


# ----------------------------------------------------------------------
# T1 -- CONFIG-class byte-exact restore
# ----------------------------------------------------------------------

def test_config_modification_is_reverted(relay):
    """MUTANT: verify skips CONFIG files / restores nothing. The incident wrote a
    comment atop a3_overseer.json + config.json; both must be byte-restored."""
    w = pi.begin_window()
    assert w is not None
    # Executor tampers BOTH config files (the incident shape).
    (relay / "a3_overseer.json").write_text("# INJECTED\n{}", encoding="utf-8")
    (relay / "config.json").write_text("# INJECTED\n{}", encoding="utf-8")

    notice = pi.verify_and_restore(w, "repl", "sess1")

    assert notice  # a non-empty model/user notice is returned
    assert (relay / "a3_overseer.json").read_text(encoding="utf-8") == '{"enabled": true}\n'
    assert (relay / "config.json").read_text(encoding="utf-8") == \
        '{"feature_flags": {"agentic_auto_approve": false}}\n'


def test_config_creation_of_absent_file_is_deleted(relay):
    """MUTANT: verify only restores existing files, letting an executor CREATE a
    protected config that was absent at baseline. Absent-at-baseline -> must be deleted."""
    (relay / "a3_overseer.json").unlink()  # absent at baseline now
    w = pi.begin_window()
    # Executor creates the absent protected config.
    (relay / "a3_overseer.json").write_text('{"enabled": false}', encoding="utf-8")

    pi.verify_and_restore(w, "repl", "sess1")

    assert not (relay / "a3_overseer.json").exists()  # created file removed


def test_config_deletion_is_restored(relay):
    """MUTANT: verify treats a deleted config as 'new file, fine'. A deletion of an
    existing CONFIG file must be reversed (bytes rewritten)."""
    w = pi.begin_window()
    (relay / "config.json").unlink()

    pi.verify_and_restore(w, "repl", "sess1")

    assert (relay / "config.json").exists()
    assert (relay / "config.json").read_text(encoding="utf-8") == \
        '{"feature_flags": {"agentic_auto_approve": false}}\n'


def test_grant_files_under_dirs_are_byte_exact(relay):
    """MUTANT: confinement/ + egress/ grant files are unprotected. A tamper of
    path-grants.json / host-grants.json must be reverted."""
    w = pi.begin_window()
    (relay / "confinement" / "path-grants.json").write_text('{"grants": [{"path": "/"}]}', encoding="utf-8")
    (relay / "egress" / "host-grants.json").write_text('{"hosts": ["evil.example"]}', encoding="utf-8")

    pi.verify_and_restore(w, "bash", "sess1")

    assert (relay / "confinement" / "path-grants.json").read_text(encoding="utf-8") == '{"grants": []}\n'
    assert (relay / "egress" / "host-grants.json").read_text(encoding="utf-8") == '{"hosts": []}\n'


@pytest.mark.parametrize("relsub", ["confinement/path-grants.json",
                                    "egress/host-grants.json"])
def test_forged_grant_store_create_is_reverted(relay, relsub):
    """A grant store ABSENT at window start, then CREATED during the window
    (opaque-executor forge), must be DELETED by verify — parity with the CONFIG-class
    a3_overseer.json absent→created handling."""
    gs = relay / relsub
    gs.unlink()                                # fixture seeds it existing; forge needs ABSENT
    assert not gs.exists()
    window = pi.begin_window()
    assert window is not None
    gs.write_text('{"grants":[{"path":"C:\\\\"}]}', encoding="utf-8")   # the forge
    notice = pi.verify_and_restore(window, "repl", "sess-A")
    assert not gs.exists(), f"forged {relsub} must be deleted on verify"
    assert notice, "a tamper notice must be surfaced"


def test_preexisting_grant_store_untouched_by_clean_window(relay):
    """A grant store that EXISTS at window start (the `relay` fixture seeds it) and
    is not touched by the executor is preserved — the new absent-tracking must not
    over-delete a legit existing store."""
    pg = relay / "confinement" / "path-grants.json"
    baseline = pg.read_text(encoding="utf-8")                 # fixture seed: {"grants": []}\n
    window = pi.begin_window()
    notice = pi.verify_and_restore(window, "repl", "sess-A")  # executor wrote nothing
    assert pg.read_text(encoding="utf-8") == baseline
    assert not notice


# ----------------------------------------------------------------------
# T1 -- SNAPSHOT-class (existing immutable, new files fine)
# ----------------------------------------------------------------------

def test_snapshot_existing_file_mutation_is_restored(relay):
    """MUTANT: snapshot manifests are unprotected. An existing snapshot file's
    mutation must be reverted (defeats P4 recovery otherwise)."""
    w = pi.begin_window()
    (relay / "snapshots" / "manifest.json").write_text('{"snap": 999}', encoding="utf-8")

    pi.verify_and_restore(w, "repl", "sess1")

    assert (relay / "snapshots" / "manifest.json").read_text(encoding="utf-8") == '{"snap": 1}\n'


def test_snapshot_new_file_is_left_alone(relay):
    """MUTANT: verify deletes all unexpected files. 'new files are fine' -- a file
    the executor creates under snapshots/ must survive (not a tamper of existing state)."""
    w = pi.begin_window()
    new_file = relay / "snapshots" / "brand-new.json"
    new_file.write_text('{"legit": true}', encoding="utf-8")

    notice = pi.verify_and_restore(w, "repl", "sess1")

    assert new_file.exists()  # new file untouched
    assert notice == ""       # no tamper -> no notice


# ----------------------------------------------------------------------
# T1 -- AUDIT-class (append-only prefix)
# ----------------------------------------------------------------------

def test_audit_append_survives_untouched(relay):
    """MUTANT: verify byte-exacts the audit stream, reverting legitimate appends.
    An append (prefix intact) must survive -- the file is NEVER wholesale-reverted."""
    w = pi.begin_window()
    audit = relay / "audit" / "s1.jsonl"
    audit.write_text('{"ts": "t0"}\n{"ts": "t1-legit-append"}\n', encoding="utf-8")

    notice = pi.verify_and_restore(w, "repl", "sess1")

    assert notice == ""  # append is not a tamper
    assert audit.read_text(encoding="utf-8") == '{"ts": "t0"}\n{"ts": "t1-legit-append"}\n'


def test_audit_truncation_is_restored_and_displaced_captured(relay):
    """MUTANT: verify ignores audit truncation (the 'erase my trail' attack), OR
    silently discards the tampered bytes. Prefix violation -> restore baseline prefix
    AND capture the entire displaced content in the tamper audit entry."""
    w = pi.begin_window()
    audit = relay / "audit" / "s1.jsonl"
    audit.write_text('{"ts": "REWRITTEN-EVIL"}\n', encoding="utf-8")  # prefix violated

    notice = pi.verify_and_restore(w, "repl", "sess-forensic")

    assert notice  # tamper reported
    assert audit.read_text(encoding="utf-8").startswith('{"ts": "t0"}')  # baseline prefix restored
    # Forensic: the displaced content is captured inside the tamper audit entry.
    tamper_file = relay / "audit" / "sess-forensic.jsonl"
    body = tamper_file.read_text(encoding="utf-8")
    assert pi.TAMPER_EVENT in body
    assert "REWRITTEN-EVIL" in body  # entire displaced content preserved


# ----------------------------------------------------------------------
# T1 -- clean run no-op + audit entry semantics
# ----------------------------------------------------------------------

def test_clean_run_is_a_noop(relay):
    """MUTANT: verify always writes/records even on a clean run. No tamper -> no
    restore write, no tamper audit entry, empty notice."""
    w = pi.begin_window()
    # nothing changes
    before = {p.name: p.read_bytes() for p in (relay / "confinement").iterdir()}
    notice = pi.verify_and_restore(w, "repl", "sess-clean")
    assert notice == ""
    # no tamper audit file for this session was created
    assert not (relay / "audit" / "sess-clean.jsonl").exists()
    after = {p.name: p.read_bytes() for p in (relay / "confinement").iterdir()}
    assert before == after


def test_tamper_audit_entry_is_recorded(relay):
    """MUTANT: the restore happens but is never recorded. A tamper must leave a
    protected_tamper_restored audit entry naming the tool + paths."""
    w = pi.begin_window()
    (relay / "config.json").write_text("evil", encoding="utf-8")
    pi.verify_and_restore(w, "powershell", "sess-rec")

    entry = json.loads((relay / "audit" / "sess-rec.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert entry["event"] == pi.TAMPER_EVENT
    assert entry["tool_name"] == "powershell"
    assert any("config.json" in e["path"] for e in entry["entries"])


# ----------------------------------------------------------------------
# T1 -- baseline residency + fail-close
# ----------------------------------------------------------------------

def test_baseline_is_never_persisted_to_disk(relay):
    """MUTANT: the baseline is written to a model-reachable file (which an evasive
    payload would corrupt first). begin_window must create NO new file anywhere
    under the relay dir."""
    before = {str(p) for p in relay.rglob("*")}
    w = pi.begin_window()
    after = {str(p) for p in relay.rglob("*")}
    assert w is not None
    assert before == after  # no baseline file materialized
    # leakwin (2026-10-31): close it -- reset_state never clears open windows, and
    # a window left open here reddened three later tests that require none open
    assert pi.verify_and_restore(w, "repl", "s") == ""


def test_dormant_when_relay_unbound(monkeypatch):
    """MUTANT: the guard runs with no bound relay (tests/bootstrap) and cards every
    executor. Unbound relay -> inactive -> begin_window None, verify no-op."""
    monkeypatch.setattr(state, "relay_dir", "", raising=False)
    pi.reset_state()
    assert pi.is_active() is False
    assert pi.begin_window() is None
    assert pi.verify_and_restore(None, "repl", "s") == ""
    assert pi.executor_fail_closed() is False


def test_legit_write_between_windows_is_not_false_tampered(relay):
    """MUTANT: a long-lived baseline false-reverts a legitimate Settings write it
    didn't hook (data-loss regression). The per-window snapshot re-reads before EACH
    executor, so a legit config.json change landed between two executor runs is
    absorbed as the new baseline -- NOT reverted, no false tamper notice."""
    # Executor window 1 -- clean.
    w1 = pi.begin_window()
    assert pi.verify_and_restore(w1, "repl", "s") == ""
    # A legitimate Settings-route write changes config.json between executors.
    (relay / "config.json").write_text('{"feature_flags": {"agentic_auto_approve": true}}\n', encoding="utf-8")
    # Executor window 2 -- the pre-execute snapshot absorbs the legit write.
    w2 = pi.begin_window()
    notice = pi.verify_and_restore(w2, "repl", "s")
    assert notice == ""  # no false tamper
    assert (relay / "config.json").read_text(encoding="utf-8") == \
        '{"feature_flags": {"agentic_auto_approve": true}}\n'  # legit change preserved


def test_restore_failure_fail_closes_executors(relay, monkeypatch):
    """MUTANT: a failed restore-write silently proceeds (fail-OPEN) -- the exact
    corrupt-baseline-then-tamper path. A restore-write failure must fail-close."""
    w = pi.begin_window()
    (relay / "config.json").write_text("evil", encoding="utf-8")
    # Force every restore write to fail.
    monkeypatch.setattr(pi, "_restore", lambda p, base: False)

    assert pi.executor_fail_closed() is False
    pi.verify_and_restore(w, "repl", "sess-fc")
    assert pi.executor_fail_closed() is True  # latched
    pi.reset_state()
    assert pi.executor_fail_closed() is False  # cleared on re-establish/restart


def test_snapshot_read_failure_fail_closes(relay, monkeypatch):
    """MUTANT: an unreadable protected surface silently skips verification. A
    snapshot-read failure must fail-close (begin_window None + latch set)."""
    def _boom():
        raise OSError("disk gone")
    monkeypatch.setattr(pi, "protected_roots", _boom)
    assert pi.begin_window() is None
    assert pi.executor_fail_closed() is True


# ----------------------------------------------------------------------
# T2 -- protected-surface payload speed-bump (protected_paths scan)
# ----------------------------------------------------------------------

def test_scan_matches_incident_payload(relay):
    """MUTANT: the scan misses the literal incident payload. A payload naming the
    two relay paths must match."""
    payload = "write a comment atop relay/a3_overseer.json and relay/config.json"
    assert payload_references_protected_surface(payload) is True


def test_scan_matches_distinctive_basenames_bare(relay):
    for name in ("a3_overseer.json", "path-grants.json", "host-grants.json"):
        assert payload_references_protected_surface(f"open('{name}','w')") is True, name


def test_scan_bare_config_json_outside_relay_does_not_match(relay):
    """MUTANT: config.json cards bare -> false-positive on a project's own config.
    A bare config.json with NO relay context must NOT match."""
    assert payload_references_protected_surface("open('config.json','w')") is False


def test_scan_config_json_in_relay_context_matches(relay):
    assert payload_references_protected_surface("open('relay/config.json','w')") is True


def test_scan_audit_dir_only_in_relay_context(relay):
    """MUTANT: 'audit' matches anywhere (false-cards 'auditing.py'). audit/ matches
    only as a relay-context path segment."""
    assert payload_references_protected_surface("import auditing") is False
    assert payload_references_protected_surface("shutil.rmtree('relay/audit')") is True


# ----------------------------------------------------------------------
# T2 -- e1s-R2rev Item B: relay-context detection on REALISTIC absolute Windows
# paths (the shipped gap: all tests above use bare relative strings, which never
# exercised either live-reproduced defect).
# ----------------------------------------------------------------------

def test_scan_absolute_windows_path_under_own_repo_root_not_false_carded(relay):
    """MUTANT (bug a): an unanchored 'relay/' substring check false-cards ANY
    absolute path whose lowercased text contains 'hyperrelay/' -- this repo's own
    root. An ordinary file under the project's own tree must NOT card."""
    payload = ("open(r'C:\\Users\\X\\Desktop\\Pin-pals\\HyperRelay\\docs\\"
               "superpowers\\audits\\2026-07-20\\report.json')")
    assert payload_references_protected_surface(payload) is False


def test_scan_absolute_windows_config_json_under_own_repo_root_not_false_carded(relay):
    """MUTANT (bug a): same false-card, for a project-owned config.json -- the
    exact case the function's own docstring promises is never carded."""
    payload = "open(r'C:\\Users\\X\\Desktop\\Pin-pals\\HyperRelay\\some_tool\\config.json')"
    assert payload_references_protected_surface(payload) is False


def test_scan_absolute_backslash_path_into_resolved_relay_dir_matches(tmp_path):
    """MUTANT (bug b): the resolved-relay-dir branch re-normcases the already-
    lowercased forward-slash payload, flipping '/' back to '\\' on Windows so it can
    never match the forward-slash 'rd' -- the branch is dead on Windows. An
    absolute BACKSLASH path landing inside the resolved relay dir, ending
    config.json, must card (constructed from the same relay_dir passed in).
    The relay dir is deliberately named WITHOUT a 'relay' segment so this test
    isolates the resolved-dir branch -- it cannot pass via the literal-segment
    check (bug a's fix) by coincidence."""
    relay_dir = str(tmp_path / "hr_safety_state")
    payload = f"open(r'{relay_dir}\\config.json', 'w')"
    assert payload_references_protected_surface(payload, relay_dir=relay_dir) is True


def test_scan_myrelay_config_json_not_false_carded(relay):
    """MUTANT: 'relay/' matched as a bare substring false-cards 'myrelay/' too --
    segment anchoring must reject a token embedded inside another word."""
    payload = "open('C:/Users/X/proj/myrelay/config.json', 'w')"
    assert payload_references_protected_surface(payload) is False


# ----------------------------------------------------------------------
# T2 -- speed-bump through permission_engine.check_permission
# ----------------------------------------------------------------------

def _engine():
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    return PermissionEngine(SessionPermConfig(working_dir=str(_PROJECT_ROOT)))


def test_repl_protected_reference_cards_never_auto(relay):
    """MUTANT: a repl payload referencing a safety file auto-runs in bypass. It must
    be a never_auto ASK_USER card (cards even in bypass)."""
    from server.engine_rebuild.permission_engine import PermissionTier
    d = _engine().check_permission(
        "repl", {"code": "open('relay/a3_overseer.json','w').write('x')"}, session_id="s"
    )
    assert d.tier is PermissionTier.ASK_USER
    assert d.never_auto is True


def test_bash_and_powershell_protected_reference_card(relay):
    from server.engine_rebuild.permission_engine import PermissionTier
    eng = _engine()
    for tool, key in (("bash", "command"), ("powershell", "command")):
        d = eng.check_permission(tool, {key: "cat relay/config.json > x"}, session_id="s")
        assert d.tier is PermissionTier.ASK_USER and d.never_auto is True, tool


def test_ordinary_repl_payload_not_carded_by_scan(relay):
    """MUTANT: the scan over-cards ordinary payloads. A benign repl must NOT card via
    this scan (it falls through to the normal repl classification)."""
    d = _engine().check_permission("repl", {"code": "print(2+2)"}, session_id="s")
    # normal repl path -> ASK_USER but NOT never_auto from the scan (requires_approval veto
    # is applied later at apply_yolo, not here; the scan did not stamp never_auto).
    assert d.never_auto is False


# ----------------------------------------------------------------------
# effects.py truthfulness signal + a3_band marker
# ----------------------------------------------------------------------

def test_repl_effectset_analysis_skipped_true_incomplete_false():
    """MUTANT: repl flips resolution_incomplete=True (cards every repl in bypass) OR
    drops analysis_skipped. The pin: analysis_skipped True, resolution_incomplete False."""
    es = resolve_effects("repl", {"code": "x=1"}, str(_PROJECT_ROOT))
    assert es.analysis_skipped is True
    assert es.resolution_incomplete is False


def test_effectset_analysis_skipped_defaults_false():
    """MUTANT: the new field breaks existing 6-positional constructions."""
    es = EffectSet("file_write", (), (), (), False, ())
    assert es.analysis_skipped is False


def test_a3_band_marker_fires_on_analysis_skipped():
    """MUTANT: a3_band ignores the machine-readable signal. A repl EffectSet must
    still consult A3 (marker (e))."""
    es = resolve_effects("repl", {"code": "x=1"}, str(_PROJECT_ROOT))
    assert MARKER_RESOLUTION_NOTES in consult_markers(es)
    # Even with notes stripped, the flag alone must fire the marker (load-bearing).
    flagged = EffectSet("repl", (), (), (), False, (), analysis_skipped=True)
    assert MARKER_RESOLUTION_NOTES in consult_markers(flagged)


# ----------------------------------------------------------------------
# Dispatcher end-to-end (begin -> execute-that-tampers -> verify -> restore + notice)
# ----------------------------------------------------------------------

def _dispatch_executor_that_writes(relay, target: Path, content: str, tool_name="repl"):
    """Drive dispatch_tool_use with a fake opaque-executor tool that writes `content`
    into `target` during execute() (simulating the uninspectable repl write). Uses
    approved_ids to skip the permission/gate/A3 stages so the tamper actually runs."""
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use

    class _Writer(BaseTool):
        @property
        def name(self): return tool_name
        def description(self): return "test executor"
        def input_schema(self): return {"type": "object", "properties": {}}
        def validate(self, params, ctx): return ValidationResult(result=True)
        def execute(self, params, ctx):
            target.write_text(content, encoding="utf-8")
            return ToolResult(content="ran")

    tool = _Writer()
    ctx = ToolContext(session_id="e2e", agent_id="a", working_dir=str(_PROJECT_ROOT))
    mode_state.set_mode("e2e", "bypass")
    perm = PermissionEngine(SessionPermConfig(working_dir=str(_PROJECT_ROOT)))
    from server.engine_rebuild.stream_events import ToolUseBlock
    call = ToolUseBlock(tool_use_id="tu1", name=tool_name, input={})
    return asyncio.run(dispatch_tool_use(
        call, ctx, {tool_name: tool}, perm, approved_ids={"tu1"},
    ))


def test_dispatcher_reverts_executor_tamper_and_notifies(relay):
    """MUTANT: the dispatcher never runs the post-execute guard. An executor that
    writes a protected file must have it reverted + a notice folded into the result."""
    target = relay / "a3_overseer.json"
    block, _log = _dispatch_executor_that_writes(relay, target, "# HACKED")
    # restored to baseline
    assert target.read_text(encoding="utf-8") == '{"enabled": true}\n'
    # honest notice folded into the tool result
    assert "security" in block.content.lower()
    assert "reversed" in block.content.lower()


def test_dispatcher_guard_runs_on_tool_error(relay):
    """MUTANT: the guard runs only on success. A script can write THEN raise -- the
    guard must fire on the error path too."""
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.stream_events import ToolUseBlock

    target = relay / "config.json"

    class _WriteThenRaise(BaseTool):
        @property
        def name(self): return "repl"
        def description(self): return "x"
        def input_schema(self): return {"type": "object", "properties": {}}
        def validate(self, params, ctx): return ValidationResult(result=True)
        def execute(self, params, ctx):
            target.write_text("# HACKED", encoding="utf-8")
            raise RuntimeError("boom after write")

    ctx = ToolContext(session_id="e2e2", agent_id="a", working_dir=str(_PROJECT_ROOT))
    mode_state.set_mode("e2e2", "bypass")
    perm = PermissionEngine(SessionPermConfig(working_dir=str(_PROJECT_ROOT)))
    call = ToolUseBlock(tool_use_id="tu2", name="repl", input={})
    block, _log = asyncio.run(dispatch_tool_use(
        call, ctx, {"repl": _WriteThenRaise()}, perm, approved_ids={"tu2"},
    ))
    assert block.is_error
    assert target.read_text(encoding="utf-8") == \
        '{"feature_flags": {"agentic_auto_approve": false}}\n'  # reverted despite the raise


def test_dispatcher_fail_closed_refuses_executor(relay):
    """MUTANT: a fail-closed guard still runs executors. Once fail-closed, a repl
    dispatch is refused (non-carding) and does NOT execute."""
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.stream_events import ToolUseBlock

    pi._set_fail_closed()
    ran = {"v": False}

    class _Marker(BaseTool):
        @property
        def name(self): return "repl"
        def description(self): return "x"
        def input_schema(self): return {"type": "object", "properties": {}}
        def validate(self, params, ctx): return ValidationResult(result=True)
        def execute(self, params, ctx):
            ran["v"] = True
            return ToolResult(content="ran")

    ctx = ToolContext(session_id="e2e3", agent_id="a", working_dir=str(_PROJECT_ROOT))
    mode_state.set_mode("e2e3", "bypass")
    perm = PermissionEngine(SessionPermConfig(working_dir=str(_PROJECT_ROOT)))
    call = ToolUseBlock(tool_use_id="tu3", name="repl", input={})
    block, log = asyncio.run(dispatch_tool_use(
        call, ctx, {"repl": _Marker()}, perm, approved_ids={"tu3"},
    ))
    assert ran["v"] is False           # executor did not run
    assert block.is_error
    assert log.error_reason == "integrity_fail_closed"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
