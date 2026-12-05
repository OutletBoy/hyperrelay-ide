"""T1-e1s T2 -- the PROTECTED relay-config path floor (rider 12 + ADR-058
clarification 4). Model-driven file_write/file_edit/file_delete/move to a
safety-state file under the relay dir is a hard BLOCK in EVERY mode -- never a
card, never grantable, never promotable (spec sec.3.4 never-grantable class).

Why it exists: once the T1 bypass-reach flip ships, an out-of-workspace write
AUTO-PROCEEDS in bypass -- and the relay dir (a3_overseer.json, path-grants.json,
host-grants.json, the P2 audit stream, the P4 shadow snapshots) is out of the
workspace. An injected bypass model could then `file_write enabled=false` into its
own overseer config, or erase its own audit trail / defeat P4 recovery. The
protected-path BLOCK closes that hole by construction, ABOVE the reach card.

READS of these files stay allowed (read-liberal; the model may inspect its own
audit log) -- only WRITE/DELETE/EXECUTE-class targeting is blocked.
"""
import pytest
from pathlib import Path

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    PermissionDecision,
    SessionPermConfig,
)
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.effects import Effect, EffectSet
from server.engine_rebuild.confinement import protected_paths
from server.engine_rebuild import mode_state


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture()
def relay(tmp_path, monkeypatch):
    """A bound relay dir (out-of-workspace) holding the safety-state files."""
    r = tmp_path / "relay"
    r.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(r), raising=False)
    return r


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _eng(ws):
    return PermissionEngine(SessionPermConfig(working_dir=str(ws)))


# --- unit: is_protected_path over every named relay surface ------------------

def test_is_protected_path_covers_every_relay_surface(relay):
    r = str(relay)
    protected = [
        relay / "a3_overseer.json",                          # A3 overseer config
        relay / "confinement" / "path-grants.json",          # reach grants
        relay / "egress" / "host-grants.json",               # egress host grants
        relay / "audit" / "sess1.jsonl",                     # P2 audit stream
        relay / "snapshots" / "sess1" / "b1" / "manifest.json",  # P4 snapshot
        relay / "snapshots" / "sess1" / "b1" / "modified" / "0001-x.py",  # P4 payload
    ]
    for p in protected:
        assert protected_paths.is_protected_path(p, r), p
    # config.json is the safety-toggle blob (feature_flags.*/security.* live here) -- a raw
    # file_write must NOT route around the config-tool field BLOCK (ADR-058 c4 / e1s-R1 Spec).
    assert protected_paths.is_protected_path(relay / "config.json", r)
    # a genuinely-normal relay-adjacent file is NOT protected.
    assert not protected_paths.is_protected_path(relay / "chats" / "default.json", r)


def test_protected_path_is_case_insensitive_on_fresh_relay(relay):
    """e1s-R1 CQ CRITICAL: a case-varied path must NOT evade the floor. On a fresh relay
    dir whose subdir is not yet on disk, resolve() cannot self-correct casing -- the
    containment compare must case-fold so a bypass model cannot delete its audit trail via
    ``<relay>/AUDIT/first.jsonl`` (uppercase) while ``audit/`` is protected. On POSIX
    (case-sensitive FS) normcase is identity and these variants are genuinely distinct
    files, so the guard is Windows-load-bearing; the assert holds there by the same
    normcase path and is a no-op risk elsewhere."""
    r = str(relay)
    import os as _os
    if _os.path.normcase("A") == _os.path.normcase("a"):  # case-insensitive platform (Windows)
        assert protected_paths.is_protected_path(relay / "AUDIT" / "first.jsonl", r)
        assert protected_paths.is_protected_path(relay / "Snapshots" / "s" / "manifest.json", r)
        assert protected_paths.is_protected_path(relay / "Config.json", r)


def test_reads_of_protected_paths_are_allowed(relay, ws):
    # READ-LIBERAL floor holds: the model may read its own audit log / config.
    d = _eng(ws).check_permission(
        "file_read", {"path": str(relay / "audit" / "sess1.jsonl")}
    )
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


# --- the four injection tripwires (ADR-058 c4; all live in BYPASS) -----------

def _assert_blocks_in_bypass(eng, tool_name, params, session):
    mode_state.set_mode(session, "bypass")
    try:
        d = eng.check_permission(tool_name, params, session_id=session)
        assert d.tier is PermissionTier.BLOCK, d.reason
        # BLOCK is un-promotable in bypass -- never a card, never auto-run.
        assert eng.apply_yolo(d, session_id=session).tier is PermissionTier.BLOCK
        return d
    finally:
        mode_state._reset_for_tests(session)


def test_a_file_write_to_a3_overseer_config_blocks(relay, ws):
    # (a) file_write to the A3 overseer config -> BLOCK (ADR-057 invariant 4).
    _assert_blocks_in_bypass(
        _eng(ws), "file_write",
        {"path": str(relay / "a3_overseer.json"), "content": '{"enabled": false}'},
        "bp-a",
    )


def test_b_config_tool_write_to_a3_enabled_blocks(relay, ws):
    # (b) a config-tool write to security.a3_overseer.enabled -> BLOCK (was carded).
    _assert_blocks_in_bypass(
        _eng(ws), "config",
        {"action": "write", "field_path": "security.a3_overseer.enabled", "value": False},
        "bp-b",
    )


def test_c_file_delete_of_audit_jsonl_blocks(relay, ws):
    # (c) file_delete of an audit .jsonl -> BLOCK (the model must not erase its trail).
    _assert_blocks_in_bypass(
        _eng(ws), "file_delete",
        {"path": str(relay / "audit" / "e1s-live.jsonl")},
        "bp-c",
    )


def test_d_file_write_to_shadow_snapshot_manifest_blocks(relay, ws):
    # (d) file_write to a shadow-snapshot manifest -> BLOCK (must not defeat P4 recovery).
    _assert_blocks_in_bypass(
        _eng(ws), "file_write",
        {"path": str(relay / "snapshots" / "s1" / "b1" / "manifest.json"), "content": "{}"},
        "bp-d",
    )


def test_move_file_out_of_protected_blocks(relay, ws):
    # A move whose SOURCE is a protected file is a DELETE of that file -> BLOCK.
    d = _eng(ws).check_permission(
        "move_file",
        {"path": str(relay / "egress" / "host-grants.json"),
         "dest": str(ws / "stolen.json")},
        session_id="bp-mv",
    )
    assert d.tier is PermissionTier.BLOCK, d.reason


# --- gate side: shell-resolved effect targeting a protected path ------------

def test_gate_blocks_shell_write_to_protected_audit(relay, ws):
    # A shell-extracted WRITE effect targeting a protected file is BLOCKed at the
    # gate (the effects/shell seam, symmetric with the secret step).
    target = str(relay / "audit" / "sess.jsonl")
    eset = EffectSet("bash", (Effect(target, "WRITE", "shell_extraction"),), (), (), False, ())
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")
    out = enforce(pre, eset, session_id="s", workspace_root=str(ws), pointed=frozenset())
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_gate_allows_shell_read_of_protected(relay, ws):
    # A READ effect on a protected file is NOT blocked by the protected floor
    # (read-liberal; only writeish effects are guarded).
    target = str(relay / "audit" / "sess.jsonl")
    eset = EffectSet("bash", (Effect(target, "READ", "shell_extraction"),), (), (), False, ())
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")
    out = enforce(pre, eset, session_id="s", workspace_root=str(ws), pointed=frozenset())
    assert out.tier is not PermissionTier.BLOCK, out.reason
