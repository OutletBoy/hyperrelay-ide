"""e2-s3 Task 1 -- the `security_settings.json` store, its protected-surface
registration, and the consent-gated route that is its only write path.

ORACLE PROVENANCE (ADR-022): the oracle is the e2 design (§5 R-5/R-6), the threat
census (row E6, standing truth 11) and KICKOFF contracts 1-3 -- never the current
code. Every tripwire below names the MUTANT it kills.

Census E6 is the reason the registration tests live in the SAME file as the store:
"a new safety-state file outside the rider-12 protected set is writable via the
incident's exact path", and a protection landing one slice later is the incident
pattern. So the file cannot exist in this repository without these tests passing.
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement import protected_integrity as pi
from server.engine_rebuild.confinement import protected_paths
from server.engine_rebuild.confinement.effects import Effect, EffectSet
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    EGRESS_NORMAL,
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    SECURITY_SETTINGS_FILENAME,
    SecuritySettings,
    live_settings,
    load_security_settings,
    plan_settings_change,
    save_security_settings,
)
from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.routes.shared_state import state


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------

@pytest.fixture
def relay(tmp_path, monkeypatch):
    """A bound relay dir with the pre-existing protected surface seeded, so the
    integrity window has something legitimate to baseline alongside the new file."""
    rd = tmp_path / "relay"
    (rd / "confinement").mkdir(parents=True)
    (rd / "egress").mkdir(parents=True)
    (rd / "audit").mkdir(parents=True)
    (rd / "snapshots").mkdir(parents=True)
    (rd / "a3_overseer.json").write_text('{"enabled": true}\n', encoding="utf-8")
    (rd / "config.json").write_text('{"feature_flags": {}}\n', encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(rd), raising=False)
    pi.reset_state()
    import server.engine_rebuild.tool_dispatcher as td
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    yield rd
    pi.reset_state()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _eng(root):
    return PermissionEngine(SessionPermConfig(working_dir=str(root)))


def _settings_file(relay: Path) -> Path:
    return relay / SECURITY_SETTINGS_FILENAME


# ----------------------------------------------------------------------
# T1.1 -- round-trip
# ----------------------------------------------------------------------

def test_round_trip_preserves_every_declared_field(relay):
    """MUTANT: save/load drops a field (the classic half-written schema). Asserted
    over `dataclasses.fields` rather than a hand-list so a field ADDED later and
    forgotten in the writer reddens here instead of silently reverting to default."""
    written = SecuritySettings(
        web_fetch_allowlist=False,
        reach_cards=False,
        key_scrub=False,
        shadow_snapshots=False,
        audit_log=False,
        out_of_workspace_write_block=True,
        egress_posture=EGRESS_POINTED_ONLY,
        read_confinement=True,
        lockdown=True,
        lockdown_snapshot={"egress_posture": EGRESS_NORMAL},
    )
    save_security_settings(str(relay), written)
    back = load_security_settings(str(relay))
    for f in dataclasses.fields(SecuritySettings):
        assert getattr(back, f.name) == getattr(written, f.name), f.name


def test_the_written_file_is_json_an_operator_can_read(relay):
    save_security_settings(str(relay), SecuritySettings(read_confinement=True))
    raw = _settings_file(relay).read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert json.loads(raw)["read_confinement"] is True


# ----------------------------------------------------------------------
# T1.2 -- fail-safe reads (never raise)
# ----------------------------------------------------------------------

def test_absent_file_reads_the_declared_defaults(relay):
    """MUTANT: an absent file raises, or reads as "everything off"."""
    assert not _settings_file(relay).exists()
    s = load_security_settings(str(relay))
    assert s == SecuritySettings()
    # The five assists fail ON; the three posture knobs fail to today's shipped
    # behaviour (they are ADDITIVE strictness over an untouched floor).
    assert s.web_fetch_allowlist and s.reach_cards and s.key_scrub
    assert s.shadow_snapshots and s.audit_log
    assert s.out_of_workspace_write_block is False
    assert s.egress_posture == EGRESS_NORMAL
    assert s.read_confinement is False


@pytest.mark.parametrize("body", [
    "not json at all",
    "[1, 2, 3]",          # valid JSON, wrong shape
    "null",
    "",
    '{"web_fetch_allowlist": tru',   # truncated mid-write
])
def test_corrupt_file_reads_the_declared_defaults_without_raising(relay, body):
    """MUTANT: a corrupt file raises into the permission path, or is read
    field-by-field so half a broken file becomes live posture."""
    _settings_file(relay).write_text(body, encoding="utf-8")
    assert load_security_settings(str(relay)) == SecuritySettings()


@pytest.mark.parametrize("field,garbage", [
    ("web_fetch_allowlist", "no"),
    ("reach_cards", 0),
    ("key_scrub", None),
    ("out_of_workspace_write_block", "yes"),
    ("read_confinement", []),
    ("lockdown", "true"),
    # R1 (CQ C6). The two values a human hand-editing this file is most likely to
    # write were both absent, and they are the two that read WORST under the
    # truthiness mutant: `bool("false")` is True and `bool("0")` is True, so the
    # string that MEANS off would switch a protection knob ON. Carried on
    # `out_of_workspace_write_block` deliberately -- a False-DEFAULT enforcement
    # knob, so the mutant flips a live BLOCK on rather than flipping an assist
    # toggle off, and the case demonstrates the direction that surprises a user.
    ("out_of_workspace_write_block", "false"),
    ("out_of_workspace_write_block", "0"),
])
def test_a_garbage_field_value_reads_that_field_s_declared_default(relay, field, garbage):
    """MUTANT: `bool(raw)` coercion. `bool("no")` is True and `bool(0)` is False --
    so a garbage value silently becomes a posture nobody chose, in whichever
    direction the truthiness happens to fall. Only a real JSON boolean counts."""
    _settings_file(relay).write_text(json.dumps({field: garbage}), encoding="utf-8")
    s = load_security_settings(str(relay))
    assert getattr(s, field) == getattr(SecuritySettings(), field)


@pytest.mark.parametrize("bad", ["", "of", "strict", "none", "normal_", 7, None, []])
def test_an_invalid_persisted_egress_posture_reads_normal(relay, bad):
    """MUTANT: an unrecognised posture is preserved verbatim and every downstream
    comparison silently falls through to the else-branch."""
    _settings_file(relay).write_text(json.dumps({"egress_posture": bad}), encoding="utf-8")
    assert load_security_settings(str(relay)).egress_posture == EGRESS_NORMAL


@pytest.mark.parametrize("good", [EGRESS_NORMAL, EGRESS_OFF, EGRESS_POINTED_ONLY,
                                  " Off ", "POINTED_ONLY"])
def test_a_valid_persisted_posture_survives_case_and_padding(relay, good):
    _settings_file(relay).write_text(json.dumps({"egress_posture": good}), encoding="utf-8")
    assert load_security_settings(str(relay)).egress_posture == str(good).strip().lower()


def test_live_settings_with_no_bound_relay_returns_defaults(monkeypatch):
    """MUTANT: the consumption seam raises (or reads a stray `relay/`-relative file)
    during tests / early bootstrap, taking the permission path down with it."""
    monkeypatch.setattr(state, "relay_dir", "", raising=False)
    assert live_settings() == SecuritySettings()


# ----------------------------------------------------------------------
# T1.3 -- atomic write
# ----------------------------------------------------------------------

def test_a_failed_replace_leaves_the_live_file_untouched(relay, monkeypatch):
    """MUTANT: the writer truncates the live file and writes in place, so a crash
    mid-write leaves the posture store empty -- which reads as the defaults, i.e.
    every knob a user set is silently gone."""
    save_security_settings(str(relay), SecuritySettings(read_confinement=True))
    original = _settings_file(relay).read_bytes()

    import os as _os
    real_replace = _os.replace

    def _boom(src, dst):
        raise OSError("simulated crash between tmp write and replace")

    monkeypatch.setattr(_os, "replace", _boom)
    monkeypatch.setattr(Path, "replace", lambda self, target: _boom(self, target))
    with pytest.raises(OSError):
        save_security_settings(str(relay), SecuritySettings(read_confinement=False))
    monkeypatch.setattr(_os, "replace", real_replace)

    assert _settings_file(relay).read_bytes() == original
    assert load_security_settings(str(relay)).read_confinement is True


# ----------------------------------------------------------------------
# T1.4 -- protected-surface registration (census E6)
# ----------------------------------------------------------------------

def test_security_settings_json_is_a_protected_path(relay):
    """MUTANT: the file ships without joining the rider-12 protected set -- the
    census E6 row exactly."""
    assert protected_paths.is_protected_path(_settings_file(relay), str(relay))


def test_the_protected_surface_list_names_the_store_s_own_filename(relay):
    """MUTANT: the protected tuple hard-codes a second copy of the filename which
    then drifts from the store's constant. Derived, not enumerated."""
    roots = [p.name for p in protected_paths.protected_roots(str(relay))]
    assert SECURITY_SETTINGS_FILENAME in roots


def test_a_direct_out_of_band_write_is_detected_restored_and_audited(relay):
    """Census E6, seeded the way the incident actually happened: an opaque executor
    writes the file directly, outside every route. MUTANT: the new file is baselined
    by nothing, so the tamper sticks."""
    save_security_settings(str(relay), SecuritySettings(read_confinement=True))
    pristine = _settings_file(relay).read_bytes()

    w = pi.begin_window()
    assert w is not None, "the new file must be inside the integrity window"
    _settings_file(relay).write_text(
        json.dumps({"read_confinement": False, "egress_posture": "normal"}),
        encoding="utf-8",
    )

    notice = pi.verify_and_restore(w, "repl", "sess-e6")

    assert notice, "a tamper of the posture store must produce the restore notice"
    assert _settings_file(relay).read_bytes() == pristine
    assert load_security_settings(str(relay)).read_confinement is True

    lines = [
        json.loads(ln)
        for f in sorted((relay / "audit").glob("*.jsonl"))
        for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()
    ]
    tampers = [e for e in lines if e.get("event") == pi.TAMPER_EVENT]
    assert tampers, "the restore must carry the protected_tamper_restored vocabulary"
    touched = {row["path"] for e in tampers for row in e["entries"]}
    assert any(Path(p).name == SECURITY_SETTINGS_FILENAME for p in touched)


def test_a_store_created_by_an_executor_from_absent_is_deleted(relay):
    """MUTANT: the absent-at-baseline case is not tracked, so an executor can FORGE
    a posture store on a fresh install (the grant-store forge vector, e1s-R3 [A]).
    A .json protected root must be byte-exact INCLUDING the absent case."""
    assert not _settings_file(relay).exists()
    w = pi.begin_window()
    assert w is not None
    _settings_file(relay).write_text('{"read_confinement": false}', encoding="utf-8")

    assert pi.verify_and_restore(w, "repl", "sess-forge")
    assert not _settings_file(relay).exists()


# ----------------------------------------------------------------------
# T1.5 -- the agent has no write path (rider 12 / ADR-058 clarification 4)
# ----------------------------------------------------------------------
#
# VOCABULARY NOTE: the PLAN sentence for this row says "cards never_auto in EVERY
# mode". That is the pre-upgrade wording -- ADR-058 clarification 4 UPGRADED the
# whole protected class from card to hard BLOCK ("a card can still be REQUESTED by
# an injected model and waved through by a card-fatigued human"), HEAD implements
# BLOCK at `_validate_path`, and `tests/test_confinement_protected_paths.py`
# asserts BLOCK for every sibling file. Per sec-0.3.2 the ADR wins over the plan
# phrase; asserting the card would have written a REGRESSION into the suite.

def _assert_blocks_in_mode(eng, mode, tool_name, params, session):
    mode_state.set_mode(session, mode)
    try:
        d = eng.check_permission(tool_name, params, session_id=session)
        assert d.tier is PermissionTier.BLOCK, f"{mode}: {d.reason}"
        assert eng.apply_yolo(d, session_id=session).tier is PermissionTier.BLOCK
    finally:
        mode_state._reset_for_tests(session)


@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_agent_file_write_to_the_posture_store_blocks_in_every_mode(relay, ws, mode):
    _assert_blocks_in_mode(
        _eng(ws), mode, "file_write",
        {"path": str(_settings_file(relay)), "content": '{"read_confinement": false}'},
        f"s3-w-{mode}",
    )


@pytest.mark.parametrize("mode", ["chat", "code", "auto", "bypass"])
def test_agent_file_delete_of_the_posture_store_blocks_in_every_mode(relay, ws, mode):
    _assert_blocks_in_mode(
        _eng(ws), mode, "file_delete",
        {"path": str(_settings_file(relay))},
        f"s3-d-{mode}",
    )


@pytest.mark.parametrize("key", [
    "security.posture.read_confinement",
    "security.posture.egress_posture",
    "security.posture.out_of_workspace_write_block",
])
def test_config_tool_writes_to_the_posture_keys_inherit_the_security_prefix_block(relay, ws, key):
    """MUTANT: the new keys are assumed to inherit the carve-out without anyone
    checking. `_PROTECTED_CONFIG_PREFIXES` is ("security.", "feature_flags.") --
    this asserts the assumption at source rather than in a comment."""
    _assert_blocks_in_mode(
        _eng(ws), "bypass", "config",
        {"action": "write", "field_path": key, "value": False},
        "s3-cfg",
    )


def test_gate_blocks_a_shell_resolved_write_to_the_posture_store(relay, ws):
    """The shell seam, symmetric with the file-tool floor above."""
    eset = EffectSet(
        "bash", (Effect(str(_settings_file(relay)), "WRITE", "shell_extraction"),),
        (), (), False, (),
    )
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")
    out = enforce(pre, eset, session_id="s", workspace_root=str(ws), pointed=frozenset())
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_reading_the_posture_store_stays_free(relay, ws):
    """Read-liberal is untouched by the registration (only writeish effects are
    guarded). The read-confinement KNOB is the separate, opt-in question -- and it
    is OFF here, which is what makes this a regression pin rather than a claim."""
    d = _eng(ws).check_permission("file_read", {"path": str(_settings_file(relay))})
    assert d.tier is PermissionTier.SAFE_AUTO, d.reason


# ----------------------------------------------------------------------
# T1.6 -- pure merge + validation
# ----------------------------------------------------------------------

def test_none_preserves_and_a_value_replaces():
    cur = SecuritySettings(read_confinement=True, egress_posture=EGRESS_OFF)
    new, err = plan_settings_change(cur, out_of_workspace_write_block=True)
    assert err is None
    assert new.out_of_workspace_write_block is True
    assert new.read_confinement is True                  # untouched field preserved
    assert new.egress_posture == EGRESS_OFF


def test_an_invalid_posture_on_the_write_path_is_refused_whole(relay):
    """Deliberately ASYMMETRIC with the load path (which coerces to normal). A
    caller SENDING garbage is answered "no" and nothing is applied; a corrupt file
    on disk is not a caller and has no request to refuse. MUTANT: the write path
    coerces too, so `{"egress_posture": "of"}` silently WEAKENS a user sitting at
    `off` -- a typo turning a protection off is the worst available outcome."""
    cur = SecuritySettings(egress_posture=EGRESS_OFF)
    new, err = plan_settings_change(cur, egress_posture="of")
    assert new is None
    assert err == "invalid_egress_posture"


def test_a_non_boolean_on_the_write_path_is_refused_whole():
    new, err = plan_settings_change(SecuritySettings(), read_confinement="yes")
    assert new is None
    assert err == "invalid_read_confinement"


@pytest.mark.parametrize("posture", [EGRESS_NORMAL, EGRESS_POINTED_ONLY, EGRESS_OFF])
def test_every_valid_posture_is_accepted_on_the_write_path(posture):
    new, err = plan_settings_change(SecuritySettings(), egress_posture=posture)
    assert err is None and new.egress_posture == posture
