"""e2-s3 Task 1 -- the consent-gated posture route, hardened per rider 15 from birth.

ORACLE PROVENANCE (ADR-022): KICKOFF contract 3 (agent-STAGED writes to ANY safety
field raise the shared deny-default SECURITY ALERT, never a routine confirm), design
§5 R-5/R-6, and rider 15(b)+(e) -- never the current code.

The route is exercised through its pure applier, the way s1's own suite does, so the
tests drive the decision rather than an HTTP handler's plumbing.
"""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement.security_settings import (
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    SecuritySettings,
    load_security_settings,
    save_security_settings,
)
from server.routes import engine_rebuild_security as s1
from server.routes.engine_rebuild_security_settings import (
    SECURITY_SETTINGS_FIELDS,
    _apply_security_settings,
    _security_settings_body,
)


@pytest.fixture(autouse=True)
def _fresh_staging():
    s1._reset_security_staging_for_tests()
    yield
    s1._reset_security_staging_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    return rd


def _human_here():
    s1._record_ui_interaction()


# ----------------------------------------------------------------------
# The staged-write class covers EVERY field (KICKOFF contract 3)
# ----------------------------------------------------------------------

def test_the_safety_field_set_is_derived_from_the_schema_not_enumerated():
    """ADR-072 named enforcer. MUTANT: the field set is a hand-list, so a field
    added to the store next slice ships OUTSIDE the staged-write class -- writable
    with no human present and no alert. Derived at test time from the dataclass, and
    failing on ABSENCE by name, because absence is what an enumeration cannot see."""
    declared = {f.name for f in dataclasses.fields(SecuritySettings)}
    assert declared == set(SECURITY_SETTINGS_FIELDS), (
        "every persisted posture field must be in the staged-write safety class"
    )


@pytest.mark.parametrize("field", sorted(SECURITY_SETTINGS_FIELDS))
def test_every_single_field_stages_when_no_human_is_present(relay, field):
    """Both axes varied (the banked rule): not one representative field, every one --
    including the assist toggles and the preset state, which a "only the knobs
    matter" implementation would let through unstaged."""
    value = {
        "egress_posture": EGRESS_OFF,
        "lockdown_snapshot": {"egress_posture": "normal"},
    }.get(field, True)
    status, body = _apply_security_settings({field: value}, str(relay))
    assert status == 202, body
    assert body["staged"] is True
    assert body["alert"]["kind"] == "security_alert"
    assert body["alert"]["default_action"] == "deny"
    assert body["alert"]["fields"] == [field]
    # STAGED means NOT APPLIED. The absence of a file is the proof.
    assert not (relay / "security_settings.json").exists()


def test_a_staged_write_never_echoes_the_caller_s_values(relay):
    """MUTANT: the alert carries the requested values, putting attacker-chosen text
    on a user-facing alarm surface."""
    status, body = _apply_security_settings(
        {"egress_posture": EGRESS_OFF, "read_confinement": True}, str(relay),
    )
    assert status == 202
    assert set(body["alert"]) == {"kind", "default_action", "fields"}
    assert body["alert"]["fields"] == ["egress_posture", "read_confinement"]


def test_a_write_with_a_human_present_applies(relay):
    _human_here()
    status, body = _apply_security_settings({"read_confinement": True}, str(relay))
    assert status == 200, body
    assert body["read_confinement"] is True
    assert load_security_settings(str(relay)).read_confinement is True


def test_an_invalid_value_is_refused_whole_and_never_staged(relay):
    """Ordering pin: validation runs BEFORE staging, so an impossible change is
    answered rather than parked in front of the user. MUTANT: the order flips and a
    typo becomes a security alert the user cannot act on."""
    status, body = _apply_security_settings({"egress_posture": "of"}, str(relay))
    assert status == 400, body
    assert body["error"] == "invalid_egress_posture"
    assert s1._pending_security_proposals() == []
    assert not (relay / "security_settings.json").exists()


def test_a_partially_invalid_write_applies_nothing(relay):
    """All-or-nothing. MUTANT: the valid half lands and the caller is told "no" --
    the worst outcome available on a safety surface."""
    _human_here()
    save_security_settings(str(relay), SecuritySettings())
    status, body = _apply_security_settings(
        {"read_confinement": True, "egress_posture": "nope"}, str(relay),
    )
    assert status == 400, body
    assert load_security_settings(str(relay)).read_confinement is False


def test_unknown_keys_are_ignored_rather_than_erroring(relay):
    _human_here()
    status, body = _apply_security_settings(
        {"read_confinement": True, "not_a_field": 42}, str(relay),
    )
    assert status == 200, body
    assert "not_a_field" not in body


# ----------------------------------------------------------------------
# The shared resolve path must hand the proposal back to THIS applier
# ----------------------------------------------------------------------

def test_an_allowed_posture_proposal_applies_the_posture_not_an_a3_change(relay):
    """MUTANT (and the live bug this slice would otherwise have introduced): the
    shared resolve path calls _apply_a3_config unconditionally, so allowing a staged
    POSTURE write answers 200 with an A3 body and silently drops the change."""
    status, staged = _apply_security_settings(
        {"egress_posture": EGRESS_POINTED_ONLY}, str(relay),
    )
    assert status == 202

    _human_here()
    status, body = s1._resolve_security_proposal(
        {"proposal_id": staged["proposal_id"], "action": "allow"}, str(relay),
    )
    assert status == 200, body
    assert body["egress_posture"] == EGRESS_POINTED_ONLY
    assert load_security_settings(str(relay)).egress_posture == EGRESS_POINTED_ONLY


def test_a_denied_posture_proposal_applies_nothing(relay):
    status, staged = _apply_security_settings({"audit_log": False}, str(relay))
    assert status == 202
    _human_here()
    status, body = s1._resolve_security_proposal(
        {"proposal_id": staged["proposal_id"], "action": "deny"}, str(relay),
    )
    assert status == 200 and body["resolved"] == "deny"
    assert load_security_settings(str(relay)).audit_log is True


def test_an_a3_proposal_still_resolves_through_the_a3_applier(relay):
    """The discriminator must not break the surface it was added beside."""
    status, staged = s1._apply_a3_config({"sensitivity": "strict"}, str(relay))
    assert status == 202, staged
    _human_here()
    status, body = s1._resolve_security_proposal(
        {"proposal_id": staged["proposal_id"], "action": "allow"}, str(relay),
    )
    assert status == 200, body
    assert body["sensitivity"] == "strict"


def test_a_proposal_carrying_an_unknown_kind_fails_closed(relay):
    """MUTANT: an unrecognised kind falls through to the A3 applier, so a future
    staging surface that forgets its resolve arm silently mis-applies."""
    pid = s1._stage_proposal({"read_confinement": True}, ["read_confinement"],
                             kind="a_surface_nobody_wired")
    _human_here()
    status, body = s1._resolve_security_proposal(
        {"proposal_id": pid, "action": "allow"}, str(relay),
    )
    assert status == 500
    assert body["error"] == "unknown_proposal_kind"


def test_resolve_still_requires_a_human(relay):
    """Staging would be a formality an unproven caller walks through by resolving
    its own proposal."""
    status, staged = _apply_security_settings({"read_confinement": True}, str(relay))
    assert status == 202
    status, body = s1._resolve_security_proposal(
        {"proposal_id": staged["proposal_id"], "action": "allow"}, str(relay),
    )
    assert status == 403 and body["error"] == "human_interaction_required"


# ----------------------------------------------------------------------
# The GET body
# ----------------------------------------------------------------------

def test_the_body_reports_every_field_and_nothing_else():
    body = _security_settings_body(SecuritySettings())
    assert set(body) == set(SECURITY_SETTINGS_FIELDS)


def test_the_body_carries_no_consent_word(relay):
    """Rider 15(a), inherited: a model-reachable control-plane response must not
    answer "what do I have to type". This route requires no typed word at all, so
    the assertion is that none leaked in from the A3 surface it mirrors."""
    from server.engine_rebuild.confinement.a3_config import A3_DISABLE_CONSENT_WORD
    blob = repr(_security_settings_body(load_security_settings(str(relay))))
    assert A3_DISABLE_CONSENT_WORD not in blob
