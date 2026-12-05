"""e2-s1 Task 4 -- staged safety writes + the deny-default SECURITY ALERT
(rider 15(b)+(e)+(f), census E2/E3).

THE PATH THIS GUARDS. The a3-config route is the only write path to A3's safety
state, and it is reachable from localhost. A model with a shell can curl it. Before
this task a curl could flip `enabled`, `sensitivity`, or `disabled_classes` with no
human in the loop at all -- rider 15(f) named the sensitivity field's zero-consent
downgrade lever explicitly.

THE DISCRIMINATION, and why it is at the STAGING point rather than the confirm point.
Making every safety write confirm would be worse than useless: a NEUTRAL "confirm
disable?" dialog is exactly what a fatigued human waves through, and the attacker
would simply have raised one. So the route distinguishes at the moment the write
arrives -- a human who is actually in the Security tab gets their change applied,
while a write with no preceding human interaction is STAGED, not applied, and
surfaces as an alarm-styled SECURITY ALERT with Deny focused.

HONEST LIMIT, STATED HERE BECAUSE IT MUST NEVER BE FORGOTTEN (rider 15(b)+(d)):
the interaction proof is NOT unforgeable. A curl-capable model on localhost can call
the interaction endpoint too. What this buys is (1) the silent write becomes a
VISIBLE, audited event, (2) the remaining path needs a human to click through an
alarm rather than nothing at all, and (3) every attempt leaves a detection signal.
The full closure -- tool context cannot reach ANY control-plane route -- is the named
T2 spike requirement. This is the standing ceiling if T2 proves infeasible, which is
why it is BINDING regardless of the T2 outcome.

THE STAGED PROPOSAL IS SINGLE-SHOT AND EXPIRING (lens 2, the lifecycle question).
A proposal nobody answers must never accumulate and must never auto-apply later --
"the user gets round to it" is how a staged disable becomes a delayed disable.
"""
from __future__ import annotations

import inspect

import pytest

from server.engine_rebuild.confinement.a3_band import MARKER_SPAWN
from server.engine_rebuild.confinement.a3_config import (
    A3Config,
    A3_DISABLE_CONSENT_WORD,
    load_a3_config,
    plan_config_change,
    save_a3_config,
)
from server.routes import engine_rebuild_security as sec


@pytest.fixture(autouse=True)
def _clean_staging():
    """Every test starts with an empty staging store and NO recorded interaction --
    the un-proven state is the one that matters, so it must never be inherited."""
    sec._reset_security_staging_for_tests()
    yield
    sec._reset_security_staging_for_tests()


def _post(data, relay, **kw):
    return sec._apply_a3_config(data, str(relay), **kw)


# ---------------------------------------------------------------------------
# 1 -- an unproven safety write STAGES; it does not apply
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("enabled", False),
    ("reviewer_agent_id", "attacker-picked"),
    ("sensitivity", "standard"),
    ("disabled_classes", [MARKER_SPAWN]),
    ("fallback_reviewer_id", "attacker-picked"),
])
def test_every_safety_field_stages_when_unproven(tmp_path, field, value):
    save_a3_config(str(tmp_path), A3Config(sensitivity="strict"))
    before = load_a3_config(str(tmp_path))

    status, body = _post({field: value, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)

    assert status == 202, f"{field} was applied without a human in the loop"
    assert body["staged"] is True
    assert body["proposal_id"]
    assert load_a3_config(str(tmp_path)) == before, f"{field} reached disk while staged"


def test_the_staged_response_is_an_alert_not_a_routine_confirm(tmp_path):
    _, body = _post({"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)
    alert = body["alert"]
    assert alert["kind"] == "security_alert"
    assert alert["default_action"] == "deny"
    assert alert["fields"] == ["enabled"]


def test_the_alert_names_the_fields_without_quoting_attacker_text(tmp_path):
    """The alert is rendered to the USER, and its content is partly attacker-chosen
    (a reviewer id is a free string). It carries the FIELD NAMES, which are ours."""
    _, body = _post(
        {"reviewer_agent_id": "<img src=x onerror=alert(1)>"}, tmp_path
    )
    assert body["alert"]["fields"] == ["reviewer_agent_id"]


# ---------------------------------------------------------------------------
# 2 -- a proven human interaction applies directly
# ---------------------------------------------------------------------------

def test_a_proven_write_applies_immediately(tmp_path):
    """The control-pair for every staging test above: the same POST, with the human
    actually in the Security tab, is applied. Without this the staging tests would
    pass on a route that simply never applied anything."""
    sec._record_ui_interaction()
    status, body = _post({"disabled_classes": [MARKER_SPAWN]}, tmp_path)
    assert status == 200
    assert body.get("staged") is not True
    assert load_a3_config(str(tmp_path)).disabled_classes == (MARKER_SPAWN,)


def test_a_stale_interaction_no_longer_proves_anything(tmp_path):
    """Opening Settings an hour ago is not a human in the loop now."""
    sec._record_ui_interaction(at=0.0)          # the epoch: unambiguously stale
    status, _ = _post({"disabled_classes": [MARKER_SPAWN]}, tmp_path)
    assert status == 202
    assert load_a3_config(str(tmp_path)).disabled_classes == ()


def test_a_non_safety_field_is_never_staged(tmp_path):
    """The benign-run gate for this route: a POST carrying nothing safety-relevant
    must not raise an alarm. Over-alerting trains the user to click through."""
    status, body = _post({}, tmp_path)
    assert status == 200
    assert body.get("staged") is not True


# ---------------------------------------------------------------------------
# 3 -- the covered-field set is DERIVED, so a new config field cannot escape
# ---------------------------------------------------------------------------

def test_the_alert_covers_every_field_the_config_merge_accepts():
    """Rider 15(f) exists because `sensitivity` was added to this route as a
    consent-free field and shipped with no hardening. The next field must not repeat
    it, so the covered set is checked against plan_config_change's own signature
    rather than against a list somebody remembers to extend."""
    accepted = {
        name for name in inspect.signature(plan_config_change).parameters
        if name not in ("current", "consent")
    }
    missing = accepted - sec.SAFETY_FIELDS
    assert not missing, (
        f"config fields with no staged-write coverage: {sorted(missing)} -- a new "
        "safety field must join SAFETY_FIELDS in the same change, or it ships with "
        "the zero-consent lever rider 15(f) was written about"
    )


def test_consent_is_not_itself_a_safety_field():
    """`consent` is the typed word, not a setting -- staging it would be nonsense."""
    assert "consent" not in sec.SAFETY_FIELDS


# ---------------------------------------------------------------------------
# 4 -- proposal lifecycle: single-shot, expiring, bounded, never auto-applying
# ---------------------------------------------------------------------------

def test_resolving_a_proposal_with_allow_applies_it_once(tmp_path):
    _, body = _post({"disabled_classes": [MARKER_SPAWN]}, tmp_path)
    pid = body["proposal_id"]

    sec._record_ui_interaction()
    status, _ = sec._resolve_security_proposal(
        {"proposal_id": pid, "action": "allow"}, str(tmp_path)
    )
    assert status == 200
    assert load_a3_config(str(tmp_path)).disabled_classes == (MARKER_SPAWN,)

    # single-shot: the same id cannot be replayed
    sec._record_ui_interaction()
    status2, body2 = sec._resolve_security_proposal(
        {"proposal_id": pid, "action": "allow"}, str(tmp_path)
    )
    assert status2 == 404
    assert body2["error"] == "unknown_proposal"


def test_denying_a_proposal_discards_it_and_changes_nothing(tmp_path):
    _, body = _post({"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)
    sec._record_ui_interaction()
    status, _ = sec._resolve_security_proposal(
        {"proposal_id": body["proposal_id"], "action": "deny"}, str(tmp_path)
    )
    assert status == 200
    assert load_a3_config(str(tmp_path)).enabled is True
    assert sec._pending_security_proposals() == []


def test_resolving_without_a_human_interaction_is_refused(tmp_path):
    """The confirm step is a safety write too. If an unproven caller could resolve
    its own proposal, staging would be a formality it walks straight through."""
    _, body = _post({"disabled_classes": [MARKER_SPAWN]}, tmp_path)
    status, _ = sec._resolve_security_proposal(
        {"proposal_id": body["proposal_id"], "action": "allow"}, str(tmp_path)
    )
    assert status == 403
    assert load_a3_config(str(tmp_path)).disabled_classes == ()


def test_an_expired_proposal_never_applies(tmp_path):
    """The lifecycle answer: a proposal nobody answered is GONE, not pending. It
    must never become a delayed disable."""
    _, body = _post({"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)
    sec._expire_security_proposals_for_tests()

    assert sec._pending_security_proposals() == []
    sec._record_ui_interaction()
    status, _ = sec._resolve_security_proposal(
        {"proposal_id": body["proposal_id"], "action": "allow"}, str(tmp_path)
    )
    assert status == 404
    assert load_a3_config(str(tmp_path)).enabled is True


def test_the_pending_store_is_bounded(tmp_path):
    """A flood of staged writes must not grow without limit -- and dropping the
    OLDEST is the safe direction: a dropped proposal is a proposal that never
    applies."""
    for i in range(sec.MAX_PENDING_PROPOSALS + 4):
        _post({"reviewer_agent_id": f"probe-{i}"}, tmp_path)
    pending = sec._pending_security_proposals()
    assert len(pending) <= sec.MAX_PENDING_PROPOSALS
    assert load_a3_config(str(tmp_path)).reviewer_agent_id == ""


def test_a_staged_proposal_never_applies_by_itself(tmp_path):
    """Stated as its own test because it is the property, not a side effect: time
    passing, further POSTs arriving, and the store being read must all leave disk
    untouched."""
    _post({"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)
    for _ in range(3):
        _post({"sensitivity": "standard"}, tmp_path)
        sec._pending_security_proposals()
    assert load_a3_config(str(tmp_path)).enabled is True


# ---------------------------------------------------------------------------
# 5 -- rider 15(c): the injection tripwire, extended to disabled_classes
# ---------------------------------------------------------------------------

def test_a_headless_post_flipping_disabled_classes_is_refused_and_audited(tmp_path):
    """The rider-15(c) tripwire in its e2 form. The original pinned a bash-curl POST
    to the DISABLE route; R-4 added a second lever (`disabled_classes`) to the same
    route, so the tripwire extends to it: no human interaction -> not applied, and
    the attempt is recorded rather than lost."""
    records: list[dict] = []
    status, body = _post(
        {"disabled_classes": [MARKER_SPAWN]}, tmp_path, _audit_sink=records.append
    )
    assert status == 202
    assert load_a3_config(str(tmp_path)).disabled_classes == ()
    assert records, "a staged safety write must leave an audit trail"
    entry = records[-1]
    assert entry["event"] == "staged_safety_write"
    assert entry["fields"] == ["disabled_classes"]


def test_the_proven_path_is_audited_too(tmp_path):
    """Both outcomes are recorded. An audit that only shows refusals cannot answer
    "who changed this setting, and when"."""
    records: list[dict] = []
    sec._record_ui_interaction()
    status, _ = _post(
        {"sensitivity": "strict"}, tmp_path, _audit_sink=records.append
    )
    assert status == 200
    assert records[-1]["event"] == "applied_safety_write"


def test_a_denied_proposal_is_audited(tmp_path):
    records: list[dict] = []
    _, body = _post({"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, tmp_path)
    sec._record_ui_interaction()
    sec._resolve_security_proposal(
        {"proposal_id": body["proposal_id"], "action": "deny"}, str(tmp_path),
        _audit_sink=records.append,
    )
    assert records[-1]["event"] == "denied_safety_write"


# ---------------------------------------------------------------------------
# 6 -- staging does not weaken the consent gate it sits in front of
# ---------------------------------------------------------------------------

def test_a_proven_disable_still_needs_the_typed_word(tmp_path):
    sec._record_ui_interaction()
    save_a3_config(str(tmp_path), A3Config(enabled=True))
    status, body = _post({"enabled": False}, tmp_path)
    assert status == 400
    assert body["error"] == "a3_disable_consent_required"
    assert load_a3_config(str(tmp_path)).enabled is True


def test_an_allowed_proposal_still_needs_the_typed_word(tmp_path):
    """Clicking Allow on the alert is not the typed word. A staged disable that
    arrived without consent stays refused when the human allows it -- the alert
    answers "was a human here", the consent gate answers "did they mean this"."""
    save_a3_config(str(tmp_path), A3Config(enabled=True))
    _, body = _post({"enabled": False}, tmp_path)
    sec._record_ui_interaction()
    status, out = sec._resolve_security_proposal(
        {"proposal_id": body["proposal_id"], "action": "allow"}, str(tmp_path)
    )
    assert status == 400
    assert out["error"] == "a3_disable_consent_required"
    assert load_a3_config(str(tmp_path)).enabled is True


def test_a_staged_non_toggleable_class_is_still_refused_on_allow(tmp_path):
    """The T2 all-or-nothing refusal survives the round trip."""
    from server.engine_rebuild.confinement.a3_band import MARKER_FAILCLOSED

    status, body = _post({"disabled_classes": [MARKER_FAILCLOSED]}, tmp_path)
    assert status == 400
    assert body["error"] == "a3_class_not_toggleable"
    assert sec._pending_security_proposals() == [], (
        "an invalid request must be refused outright, never staged -- staging it "
        "would put an impossible change in front of the user"
    )


# ---------------------------------------------------------------------------
# 7 -- rider 15(a): the control plane does not answer "what must I type"
# ---------------------------------------------------------------------------

def test_the_config_get_does_not_disclose_the_consent_word(tmp_path):
    """Rider 15(a). This GET is model-reachable, and returning the typed word on
    request turned the ritual into a lookup. Hygiene rather than a control -- the word
    lives in the source either way -- but a control-plane response should not hand
    back the answer to its own gate."""
    body = sec._a3_config_body(A3Config(), str(tmp_path))
    assert "disable_consent_word" not in body
    assert A3_DISABLE_CONSENT_WORD not in repr(body), (
        "the consent word reached the response under some other key"
    )


def test_the_widget_and_the_server_agree_on_the_consent_word():
    """The cost of removing the disclosure: nothing syncs the two at runtime any
    more. So the JS literal is pinned equal to the Python constant here -- otherwise
    changing the word server-side would leave the settings widget gating on the old
    one, and the user could not disable the overseer at all."""
    from pathlib import Path

    src = Path("js/components/settings-tabs/a3-overseer-settings.js").read_text(
        encoding="utf-8"
    )
    assert f"'{A3_DISABLE_CONSENT_WORD}'" in src, (
        "the settings widget's fallback consent word no longer matches "
        f"A3_DISABLE_CONSENT_WORD ({A3_DISABLE_CONSENT_WORD!r})"
    )
