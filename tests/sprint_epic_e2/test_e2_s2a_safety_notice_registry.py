"""e2-s2a Task 1 -- the SAFETY NOTICE REGISTRY: two-case honesty, fail-closed
lookup, and best-effort emission.

ORACLE PROVENANCE (ADR-022 -- the current code is NEVER the oracle): design
sec-2.3 ("Two-case honesty: toggleable -> name + deep-link; HARD-FLOOR ->
'hard protection, cannot be turned off', NO pointer") and the census row E4
("a notice pointing at a toggle that doesn't exist -- or the wrong one --
trains users to distrust every notice; the guard's own credibility is the
target"). The plan's Task 1 battery is the second oracle.

WHY THE CONSISTENCY TEST BINDS TO ``build_review_classes_payload`` AND NOT TO
THE RENDERED DOM. s1's locked rows carry no per-row DOM identifier -- the
renderer stamps a constant ``data-security-locked-row='1'`` on every one of
them -- so "every floor id is in s1's locked-row set" has no addressable set to
assert against. The toggle rows DO carry one (``data-security-class-toggle``
takes the row's ``group_id`` verbatim), and both halves of the payload the tab
renders come from ONE builder. So the payload builder is the oracle for what
the tab renders, and the DOM stamp is asserted separately, once, in the
frontend tripwire below.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement import safety_notice
from server.engine_rebuild.confinement.review_class_registry import (
    build_review_classes_payload,
)


# ---------------------------------------------------------------------------
# Census E4 -- the notice registry never points at a toggle that is not there
# ---------------------------------------------------------------------------

def test_every_toggleable_notice_anchor_is_a_rendered_toggle_row():
    """Census E4, the toggleable half.

    Derived at test time from the SAME builder the Security tab renders from, so
    a row that leaves the payload takes its notice anchor down with it in the
    same run. A hand-list here would be the drift this test exists to catch,
    wearing the test's own clothes.
    """
    rendered = {
        row["group_id"] for row in build_review_classes_payload() if row["toggleable"]
    }
    assert rendered, (
        "build_review_classes_payload() rendered no toggleable rows, so this test "
        "would pass vacuously -- a green with an empty denominator. The s1 review-"
        "class surface is the anchor vocabulary; if it is genuinely empty, this "
        "test is measuring nothing and the notice registry has no toggle to point at."
    )

    features = safety_notice.notice_features()
    toggleable = {fid: f for fid, f in features.items() if f.toggleable}
    assert toggleable, (
        "The registry declares NO toggleable feature, so the two-case honesty "
        "contract is half-unexercised and every assertion below is vacuous."
    )

    for fid, feature in sorted(toggleable.items()):
        assert feature.settings_anchor in rendered, (
            f"notice feature {fid!r} is toggleable and deep-links to "
            f"{feature.settings_anchor!r}, which the Security tab does not render "
            f"as a toggle row. Rendered toggle rows: {sorted(rendered)}. A notice "
            "pointing at a control the user cannot find is census E4 exactly."
        )


def test_floor_notices_carry_no_pointer_and_toggleable_ones_carry_exactly_one():
    """Design sec-2.3 two-case honesty, asserted in BOTH directions.

    The floor direction is the one an overclaim gate cannot see: a floor entry
    that quietly grew an anchor reads as more helpful, not less, and only this
    assertion says it is a lie about what the user can change.
    """
    for fid, feature in sorted(safety_notice.notice_features().items()):
        if feature.toggleable:
            assert feature.settings_anchor, (
                f"{fid!r} is toggleable but carries no settings anchor -- the "
                "notice would name a switch and then fail to point at it."
            )
            assert not feature.floor_text, (
                f"{fid!r} is toggleable but carries floor copy; a switchable "
                "protection must never be described as one that cannot be turned off."
            )
        else:
            assert feature.settings_anchor == "", (
                f"{fid!r} is a FLOOR feature but carries the anchor "
                f"{feature.settings_anchor!r}. A floor protection has no switch, so "
                "the pointer is a promise the Settings page cannot keep."
            )
            assert feature.floor_text, (
                f"{fid!r} is a floor feature with no floor copy -- the notice would "
                "say what stopped the action and stay silent on the one fact the "
                "user needs: that there is nothing here for them to change."
            )


def test_no_floor_feature_id_collides_with_a_switchable_review_class():
    """The other direction of E4: a FLOOR notice must never carry the id of a
    control the user can actually switch.

    If it did, the notice would tell a user that a protection they can see a
    switch for "cannot be turned off" -- the underclaim class (CLAUDE.md sec-11,
    both-directions clause), which passes every overclaim gate by construction
    because it is trivially true against the enforcement code.
    """
    switchable = {
        row["group_id"] for row in build_review_classes_payload() if row["toggleable"]
    }
    floor_ids = {
        fid for fid, f in safety_notice.notice_features().items() if not f.toggleable
    }
    overlap = floor_ids & switchable
    assert not overlap, (
        f"floor notice ids {sorted(overlap)} name review classes the Security tab "
        "renders as user switches. The notice would claim the protection cannot be "
        "turned off while its switch sits on the page."
    )


def test_frontend_toggle_rows_are_keyed_by_group_id():
    """The one DOM claim this suite makes, isolated so the anchor vocabulary above
    is not asserted against a stamp nobody checked.

    Tier B static-text (universal-test-discipline sec-8): there is no JS runner in
    this project, so the renderer's key is pinned by reading the source.
    """
    src = (_PROJECT_ROOT / "js" / "components" / "settings-tabs"
           / "security-tab.js").read_text(encoding="utf-8")
    assert "cb.setAttribute('data-security-class-toggle', row.group_id);" in src, (
        "security-tab.js no longer keys its review-class toggle by row.group_id. "
        "The notice registry's settings_anchor IS that key, so the deep-link is "
        "now aiming at an attribute value the tab does not write."
    )


# ---------------------------------------------------------------------------
# Lens 3 -- fail-closed on an unregistered id
# ---------------------------------------------------------------------------

def test_unknown_feature_id_builds_no_notice_and_warns(caplog):
    """Plan Task 1 lens 3. Feature ids are code constants at the enforcement
    points and the registry lookup is the enforcer: an id nobody declared must
    never become a notice built around an unregistered string."""
    with caplog.at_level(logging.WARNING):
        notice = safety_notice.build_notice(
            "no_such_feature", session_id="s1", ts="2026-08-06T00:00:00+00:00",
        )
    assert notice is None, (
        "an unregistered feature id produced a notice; the registry is supposed to "
        "be the enforcer, not a lookup with a fallback"
    )
    assert any("no_such_feature" in r.getMessage() for r in caplog.records), (
        "the unregistered id was dropped SILENTLY. A dropped notice is the safe "
        "direction, but an unnamed one is invisible to whoever mis-typed the id."
    )


@pytest.mark.parametrize("bogus", ["", None, 0, object()])
def test_non_string_feature_ids_build_no_notice(bogus):
    """The lookup never raises on a caller's bad input -- an enforcement point
    that passes junk must lose its notice, never its verdict."""
    assert safety_notice.build_notice(
        bogus, session_id="s1", ts="2026-08-06T00:00:00+00:00",
    ) is None


def test_a_known_floor_id_builds_a_notice_with_the_declared_shape():
    """The positive control for the two tests above: without it, a build_notice
    that returned None for EVERYTHING would pass every assertion here."""
    notice = safety_notice.build_notice(
        "secret_path",
        session_id="sess-1",
        ts="2026-08-06T00:00:00+00:00",
        summary="a command targeted a credential file",
    )
    assert notice is not None
    assert notice["feature_id"] == "secret_path"
    assert notice["toggleable"] is False
    assert notice["settings_anchor"] == ""
    assert notice["session_id"] == "sess-1"
    assert notice["ts"] == "2026-08-06T00:00:00+00:00"
    assert notice["feature_name"]
    assert notice["summary"] == "a command targeted a credential file"


def test_a_toggleable_id_builds_a_notice_carrying_its_anchor():
    """The toggleable arm of the same control."""
    fid = next(
        fid for fid, f in sorted(safety_notice.notice_features().items())
        if f.toggleable
    )
    notice = safety_notice.build_notice(
        fid, session_id="sess-2", ts="2026-08-06T00:00:01+00:00",
    )
    assert notice is not None
    assert notice["toggleable"] is True
    assert notice["settings_anchor"]


# ---------------------------------------------------------------------------
# The deliberate deferral -- named, so its removal is a decision
# ---------------------------------------------------------------------------

def test_switchless_feature_ids_stay_unregistered_until_their_switch_renders():
    """THE DEFERRED SET, and why each member is neither case the contract has.

    Five enforcement outcomes name a protection the user is entitled to switch
    and CANNOT switch today:

      * ``out_of_workspace_write_block`` / ``egress_posture`` /
        ``read_confinement`` -- e2-s3 stamps these on
        ``PermissionDecision.notice_id`` and that field's docstring names THIS
        slice as their consumer. No frontend consumes the security-settings
        route at all (grepped at HEAD), so none of them has a rendered switch.
      * ``reach_grant_required`` / ``egress_allowlist`` -- the reach card and the
        novel-host card. s1's own tab lists both under "On, but not yet
        switchable": running now, switch not built.

    Registering any of them as TOGGLEABLE would mint the notice census E4
    forbids -- a deep-link to a control that is not on the page. Registering
    them as FLOOR would say "there is no switch for this one" about five
    protections that are explicitly slated to get one, which is the underclaim
    direction of CLAUDE.md sec-11's both-directions clause: trivially true
    against the enforcement code, and false to the user.

    So they are absent, ``build_notice`` returns None, and those interventions
    surface no notice rather than a misleading one. THIS TEST IS THE DEFERRAL'S
    ENFORCER and is meant to FAIL the day their switches render -- that failure
    is the deliberate-call moment to register them, not a breakage.
    """
    for fid in (
        "out_of_workspace_write_block",
        "egress_posture",
        "read_confinement",
        "reach_grant_required",
        "egress_allowlist",
    ):
        assert fid not in safety_notice.notice_features(), (
            f"{fid!r} is now registered as a notice feature. If its Settings "
            "switch has shipped, delete it from this list and add its anchor to "
            "the registry; if it has not, the registration is a dead deep-link."
        )


# ---------------------------------------------------------------------------
# Lens 6 -- emission is BEST-EFFORT and cannot touch an enforcement outcome
# ---------------------------------------------------------------------------

def test_emit_never_raises_when_the_notice_builder_blows_up(monkeypatch, caplog):
    """Plan Task 1 lens 6, tested by MAKING THE EMITTER RAISE rather than by
    reading the try/except -- a self-mutating discriminator
    (universal-test-discipline sec-11).

    The posture copied is the audit CALL SITE's (tool_dispatcher's
    ``_audit_record``): a generalized ``except Exception`` plus a warning. Not
    ``audit_log``'s internals, where only ``record_tamper`` swallows and only
    ``OSError`` -- a ``TypeError`` from a malformed payload would propagate
    straight into the enforcement path.
    """
    def _boom(*a, **k):
        raise TypeError("malformed notice payload")

    monkeypatch.setattr(safety_notice, "build_notice", _boom)
    safety_notice.reset_for_tests()
    with caplog.at_level(logging.WARNING):
        safety_notice.emit("secret_path", session_id="s9", summary="x")
    assert safety_notice.drain("s9") == [], (
        "a raising builder still managed to queue a notice"
    )
    assert any("safety notice" in r.getMessage().lower() for r in caplog.records)


def test_emit_never_raises_when_the_collector_blows_up(monkeypatch):
    """The second failure surface: the queue itself. Same contract -- an emit
    failure is a lost notice, never a changed verdict."""
    class _Exploding(dict):
        def setdefault(self, *a, **k):
            raise RuntimeError("collector is broken")

    monkeypatch.setattr(safety_notice, "_PENDING", _Exploding())
    safety_notice.emit("secret_path", session_id="s10", summary="x")


def test_the_gate_returns_an_identical_decision_with_a_raising_emitter(monkeypatch):
    """The lens-6 property that actually matters, asserted at the enforcement
    point rather than at the helper: verdict, reason and resolved path are
    byte-identical with a working emitter and with one that raises on every call.

    A relational assertion ("no worse than") would go green on a dead gate, so
    both runs are compared field-by-field AND the verdict is asserted absolutely.
    """
    from server.engine_rebuild.confinement import grant_singleton
    from server.engine_rebuild.confinement.effects import Effect, EffectSet
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.permission_engine import (
        PermissionDecision, PermissionTier,
    )

    grant_singleton._reset_for_tests()
    try:
        pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="ok")
        eset = EffectSet(
            tool_name="bash",
            effects=(Effect(
                path="/home/u/.env",
                effect_class="READ",
                source="shell_extraction",
            ),),
            hosts=(),
            spawn_argv=("cat", "/home/u/.env"),
            resolution_incomplete=False,
            notes=(),
        )

        def _run():
            return enforce(
                pre, eset,
                session_id="sess-lens6",
                workspace_root="/home/u/ws",
                pointed=frozenset(),
            )

        healthy = _run()
        assert healthy.tier is PermissionTier.BLOCK, (
            "the control itself is wrong: a secret-path read must BLOCK, so this "
            "test would compare two identical non-verdicts"
        )

        def _boom(*a, **k):
            raise RuntimeError("emitter down")

        monkeypatch.setattr(safety_notice, "emit", _boom)
        broken = _run()

        assert broken.tier is healthy.tier
        assert broken.reason == healthy.reason
        assert broken.resolved_path == healthy.resolved_path
        assert broken.never_auto == healthy.never_auto
        assert broken.card_kind == healthy.card_kind
        assert broken.notice_id == healthy.notice_id
    finally:
        grant_singleton._reset_for_tests()


# ---------------------------------------------------------------------------
# Review-class feature derivation (the toggleable half's producer)
# ---------------------------------------------------------------------------

def test_review_class_features_are_derived_from_the_payload_not_listed():
    """ADR-072 at roster altitude: the toggleable half of the registry is a
    DERIVATION over the live payload, so a group added to s1 tomorrow is a notice
    feature tomorrow with no edit here. Asserted as an exact-coverage identity --
    ABSENCE is what an enumeration cannot see, so the test fails on a missing
    group as loudly as on a stray one.
    """
    expected = {
        row["group_id"]: row["label"]
        for row in build_review_classes_payload()
        if row["toggleable"]
    }
    derived = {
        fid: f.name
        for fid, f in safety_notice.notice_features().items()
        if f.toggleable
    }
    assert derived == expected, (
        "the toggleable notice features are no longer an exact image of the "
        "rendered toggle rows; a hand-maintained list has crept in somewhere "
        f"(missing: {sorted(set(expected) - set(derived))}, "
        f"stray: {sorted(set(derived) - set(expected))})"
    )


def test_feature_ids_for_markers_names_every_group_the_action_tripped():
    """P1 completeness, applied to the notice: the list is EVERY reason, never a
    truncated one. Multi-reason is the common case, measured -- a shell delete
    trips the command group AND the delete row -- so a notice naming one of them
    is a partial answer the user acts on."""
    from server.engine_rebuild.confinement import a3_band

    ids = safety_notice.feature_ids_for_markers(
        (a3_band.MARKER_DELETE, a3_band.MARKER_OPAQUE_SOURCE_BASH)
    )
    payload = {row["group_id"]: row for row in build_review_classes_payload()}
    delete_group = next(
        gid for gid, row in payload.items()
        if a3_band.MARKER_DELETE in row["markers"]
    )
    bash_group = next(
        gid for gid, row in payload.items()
        if a3_band.MARKER_OPAQUE_SOURCE_BASH in row["markers"]
    )
    assert set(ids) == {delete_group, bash_group}
    assert len(ids) == len(set(ids)), "a group named twice would print twice"


def test_feature_ids_for_markers_drops_a_marker_with_no_switch():
    """The fail-closed direction of the same derivation: the one declared
    non-toggleable row (the fail-closed marker) has no switch, so it can never
    contribute a deep-link. It is dropped, not rendered as a floor pointer."""
    from server.engine_rebuild.confinement import a3_band

    assert safety_notice.feature_ids_for_markers((a3_band.MARKER_FAILCLOSED,)) == ()


def test_feature_ids_for_markers_survives_junk():
    """Fail-closed on input: an unknown marker string contributes nothing and
    raises nothing."""
    assert safety_notice.feature_ids_for_markers(("not_a_marker",)) == ()
    assert safety_notice.feature_ids_for_markers(()) == ()
    assert safety_notice.feature_ids_for_markers(None) == ()


# ---------------------------------------------------------------------------
# CQ FINDING 2 (e2-s2a review, 2026-08-06): the census-E4 test above cannot
# see a ``toggleable`` flip, and the reason is structural rather than sloppy.
#
# ``notice_features()`` derives its toggleable entries from
# ``build_review_classes_payload()`` filtered on ``toggleable``, setting
# ``settings_anchor = group_id``; the E4 test derives ``rendered`` from THE SAME
# CALL WITH THE SAME FILTER. So ``anchor in rendered`` reads ``gid in {gid...}``
# -- definitionally true, and a flipped row leaves BOTH sides at once. That
# derivation is a deliberate anti-drift choice (the anchor cannot disagree with
# the row because it IS the row), so the property genuinely holds BY
# CONSTRUCTION. What was missing is any test that notices if the construction
# STOPS holding -- a guard believed to exist, satisfied by identity.
#
# Its non-vacuity guard (``assert rendered``) proves the denominator is
# non-empty, which is NOT the same as proving the assertion discriminates:
# a positive control fires, only a negative control shows it can fail.
# The three below supply an oracle OUTSIDE the compared sets.
# ---------------------------------------------------------------------------


def _synthetic_payload(monkeypatch, *rows):
    """Replace the review-class payload with rows this repo cannot really hold.

    Patched at the DEFINING module, not on ``safety_notice``: the derivation
    imports the builder lazily inside the function (safety_notice.py:207), so a
    name bound on the consumer would never be read.
    """
    import server.engine_rebuild.confinement.review_class_registry as rcr

    monkeypatch.setattr(rcr, "build_review_classes_payload", lambda: list(rows))


def test_an_injected_toggleable_row_auto_joins_the_notice_registry(monkeypatch):
    """DERIVED, not hand-listed -- the auto-join proof (KICKOFF contract 4).

    The probe id cannot exist in the real roster, so this fails the day the
    derivation is replaced by a static list: the very refactor the E4 test's
    identity makes invisible.
    """
    _synthetic_payload(
        monkeypatch,
        {"group_id": "__probe_toggleable__", "label": "Probe", "toggleable": True},
    )
    features = safety_notice.notice_features()
    assert "__probe_toggleable__" in features, (
        "an injected toggleable row did NOT appear in notice_features(), so the "
        "registry is no longer derived from the review-class payload"
    )
    assert features["__probe_toggleable__"].settings_anchor == "__probe_toggleable__"


def test_an_injected_non_toggleable_row_is_excluded(monkeypatch):
    """The NEGATIVE polarity the E4 test lacks: proof the filter discriminates.

    Reddens if the ``toggleable`` filter is dropped or inverted -- the mutation
    CQ ran against HEAD and found unguarded.
    """
    _synthetic_payload(
        monkeypatch,
        {"group_id": "__probe_locked__", "label": "Probe", "toggleable": False},
        {"group_id": "__probe_open__", "label": "Probe", "toggleable": True},
    )
    features = safety_notice.notice_features()
    assert "__probe_open__" in features, (
        "the control row vanished too -- this probe is measuring nothing"
    )
    assert "__probe_locked__" not in features, (
        "a NON-toggleable review-class row became a toggleable notice feature, "
        "so a notice would deep-link to a control the tab renders as locked"
    )


def test_the_anchor_matches_the_attribute_the_tab_actually_renders():
    """The oracle OUTSIDE both derived sets (ADR-022: not its own oracle).

    E4's real claim is that an anchor resolves to a row THE TAB RENDERS. The tab
    is the renderer, so it is the oracle: ``security-tab.js`` must write the
    group id verbatim into ``data-security-class-toggle``. If it ever writes a
    decorated value (a prefix, a slug), the anchors silently stop resolving and
    no payload-vs-payload comparison can see it.
    """
    tab = (
        Path(__file__).resolve().parents[2]
        / "js" / "components" / "settings-tabs" / "security-tab.js"
    )
    src = tab.read_text(encoding="utf-8")
    assert "setAttribute('data-security-class-toggle', row.group_id)" in src, (
        "the Security tab no longer writes row.group_id verbatim into "
        "data-security-class-toggle. Every notice settings_anchor is that raw "
        "group id, so the deep-links no longer resolve -- census E4."
    )
