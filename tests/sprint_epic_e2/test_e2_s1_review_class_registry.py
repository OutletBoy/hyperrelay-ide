"""e2-s1 Task 1 -- the review-class registry (design sec-5 R-2 toggle-generation
contract, extended at R4 by the sec-5 R-12(a) GROUP contract).

The Advanced group in the Security tab renders ONE switch per review-trigger GROUP,
and the design's whole point is that the set is GENERATED, never inventoried: a future
marker row joins the UI with its switch for free, and a marker that lands WITHOUT a
user-facing group fails LOUD instead of shipping a blank row.

Five properties are pinned here, and each one exists because the alternative ships
a real defect:

  * EXACT COVERAGE (registry marker set == the band roster). A band row in no group is
    a switch with no name; a group naming a marker with no band row is a switch that
    governs nothing. Both are silent until a user opens the tab.

  * EXACTLY ONE GROUP PER MARKER (R4). Two groups claiming one marker is worse than
    none: switching either one writes the marker into the denylist, so the other
    silently flips to a state it never announced, and no route contract says which
    switch owns it. The band roster is derived here at test time and every marker is
    counted, so ABSENCE is what reddens -- which is the only direction enumeration
    cannot see for itself (ADR-072).

  * AUTO-JOIN (an injected band row reaches the generated payload). This is the
    structural half of the contract -- coverage alone could be satisfied by a
    hand-kept list that happens to match today. The builder must READ the roster.

  * FLOOR DISJOINTNESS (pin P1). The generation source is STRICTLY the reviewer
    trigger table and NEVER the deterministic floor. A floor rule that silently
    became a user toggle would hand the user a switch for a protection the design
    states is not switchable.

  * DEFAULT-ON (pin P3 / rail R5). A new class never ships dark. Held BY
    CONSTRUCTION -- the persisted state is a DENYLIST, so absence reads ON.

The count is deliberately NOT hardcoded anywhere in this file: every assertion
enumerates from ``a3_band``'s own public constants, so the tests stay correct on
the day a tenth marker lands.

ALSO LANDED HERE: the STRONG form of the T0 rule-blindness guard, which the T0
handback deferred to "when the registry exists" (see the deferral note in
tests/sprint_epic_e2/test_e2_s1_t0_safety_surface_strings.py). T0 could only
hand-keep a token list; with the registry on disk the refusal text can be checked
against the REAL user-facing vocabulary, mechanically.
"""
from __future__ import annotations

import re

import pytest

from server.engine_rebuild.confinement import a3_band
from server.engine_rebuild.confinement.review_class_registry import (
    COMMAND_GROUP_ID,
    ReviewClassGroup,
    band_marker_names,
    build_review_classes_payload,
    group_for_marker,
    review_class_groups,
    toggleable_markers,
)


# ---------------------------------------------------------------------------
# helpers -- every roster fact is DERIVED, never restated
# ---------------------------------------------------------------------------

def _band_roster_from_source() -> frozenset[str]:
    """The marker VALUES a3_band exports as ``MARKER_*`` constants, read straight
    off the module. This is the oracle the registry is measured against; it is
    computed here independently of the registry's own enumeration helper so the
    coverage test cannot pass by agreeing with itself."""
    return frozenset(
        value
        for name, value in vars(a3_band).items()
        if name.startswith("MARKER_") and isinstance(value, str)
    )


def _grouped_markers() -> list[str]:
    """Every marker the declared groups claim, WITH duplicates preserved -- a list,
    not a set, because the double-claim failure is invisible to a set."""
    return [m for g in review_class_groups() for m in g.markers]


# ---------------------------------------------------------------------------
# 1 -- exact coverage: grouped marker set == band roster, one group per marker
# ---------------------------------------------------------------------------

def test_registry_covers_band_roster_exactly():
    roster = _band_roster_from_source()
    registered = set(_grouped_markers())
    missing = roster - registered
    extra = registered - roster
    assert not missing, (
        f"band rows in no toggle group: {sorted(missing)} -- a new marker must land "
        "in a group in review_class_registry in the same change, or the Security tab "
        "renders a nameless switch"
    )
    assert not extra, (
        f"groups claiming markers with no band row: {sorted(extra)} -- a switch that "
        "governs no marker is a control that does nothing"
    )


def test_every_marker_belongs_to_exactly_one_group():
    """The R4 half of exact coverage. Stated by COUNTING the live roster rather than
    by inspecting the declared groups, so the failure it catches is a marker nobody
    claimed -- the direction an enumeration is structurally blind to."""
    claimed = _grouped_markers()
    duplicates = sorted({m for m in claimed if claimed.count(m) > 1})
    assert not duplicates, (
        f"markers claimed by more than one toggle group: {duplicates} -- both switches "
        "would write the same marker into the flat denylist, so flipping either one "
        "silently moves the other"
    )
    unassigned = sorted(
        m for m in _band_roster_from_source() if group_for_marker(m) is None
    )
    assert not unassigned, (
        f"live band markers assigned to no group: {unassigned}"
    )


def test_the_command_family_is_one_switch_covering_all_four_markers():
    """Design R-12(a), pinned as a property of the SHIPPED grouping rather than as a
    count: the four markers that could not be told apart in live use are behind one
    control, and none of them is reachable as a switch of its own."""
    group = next(g for g in review_class_groups() if g.group_id == COMMAND_GROUP_ID)
    assert set(group.markers) == {
        a3_band.MARKER_SPAWN,
        a3_band.MARKER_OPAQUE_SOURCE_BASH,
        a3_band.MARKER_OPAQUE_SOURCE_POWERSHELL,
        a3_band.MARKER_OPAQUE_SOURCE_REPL,
    }
    for marker in group.markers:
        assert group_for_marker(marker).group_id == COMMAND_GROUP_ID


def test_registry_enumeration_helper_agrees_with_the_band_module():
    """``band_marker_names()`` is the builder's single source; it must see exactly
    what a direct read of the module sees (no stale copy, no filtered subset)."""
    assert frozenset(band_marker_names()) == _band_roster_from_source()


def test_failclosed_is_registered_and_not_toggleable():
    """R-2: the synthetic fail-closed row is present (so it can be RENDERED as the
    locked line) but is NOT toggleable -- a user switch for "consult when the
    analyzer crashed" converts the fail-closed net into a dark lane."""
    group = group_for_marker(a3_band.MARKER_FAILCLOSED)
    assert group is not None, (
        "the synthetic failclosed marker must be grouped so the Advanced group can "
        "render its locked one-liner"
    )
    assert group.toggleable is False
    assert a3_band.MARKER_FAILCLOSED not in toggleable_markers()


def test_every_real_band_row_is_toggleable():
    """The toggleable set == the roster minus the declared-non-toggleable groups'
    members. Derived, so an added marker is toggleable-by-default and a NEW
    non-toggleable group is a deliberate, visible declaration."""
    non_toggleable = {
        m for g in review_class_groups() if not g.toggleable for m in g.markers
    }
    assert toggleable_markers() == _band_roster_from_source() - non_toggleable


def test_every_group_carries_user_facing_copy():
    for group in review_class_groups():
        assert isinstance(group, ReviewClassGroup)
        assert group.group_id.strip(), "a group has no id"
        assert group.markers, f"{group.group_id} governs no marker"
        assert group.label.strip(), f"{group.group_id} has no label"
        assert group.description.strip(), f"{group.group_id} has no description"
        # cp1252 console + ASCII-only house rule
        assert group.label.isascii(), f"{group.group_id} label is not ASCII"
        assert group.description.isascii(), f"{group.group_id} description is not ASCII"


def test_no_group_description_repeats_the_retired_scope_clause():
    """R4 SETTLED item 1. The scope clause was carried by EVERY row description, which
    is the ruling's own diagnosed 60-pixel duplication defect times five. The fact is
    now stated once in the group intro (always visible when the group is expanded) and
    once per switch in ``what_you_lose`` at decision time."""
    for group in review_class_groups():
        assert "no longer sends an action to review" not in group.description, (
            f"{group.group_id}'s description carries the retired scope clause"
        )


# ---------------------------------------------------------------------------
# 2 -- auto-join: an injected band row reaches the payload, and coverage screams
# ---------------------------------------------------------------------------

_INJECTED_MARKER = "e2s1_injected_probe"


@pytest.fixture()
def injected_band_row(monkeypatch):
    """Add one extra ``MARKER_*`` constant to the ENUMERATION SOURCE (a3_band) for
    the duration of a test. monkeypatch.setattr with raising=False removes it again
    on teardown, so the module is byte-equivalent afterwards."""
    monkeypatch.setattr(
        a3_band, "MARKER_E2S1_INJECTED_PROBE", _INJECTED_MARKER, raising=False
    )
    return _INJECTED_MARKER


def test_injected_band_row_autojoins_payload(injected_band_row):
    """The auto-join proof: the builder READS the roster, so a row nobody told it
    about still reaches the UI payload as its own group of one. Without this the
    contract could be satisfied by a hand-kept list that merely happens to match
    today."""
    payload = build_review_classes_payload(frozenset())
    ids = [row["group_id"] for row in payload]
    assert injected_band_row in ids, (
        "an injected band row did not reach the generated payload -- the builder is "
        "not reading the roster, so a future marker would ship with no switch"
    )
    row = next(r for r in payload if r["group_id"] == injected_band_row)
    assert row["markers"] == [injected_band_row]


def test_injected_band_row_makes_the_coverage_test_fail_loud(injected_band_row):
    """The other half of the auto-join proof: auto-joining must NOT be silent. The
    ungrouped row is exactly the moment a human decision is owed, so the coverage
    assertion has to fire, AND it has to NAME the row. Asserted by RUNNING the real
    coverage checks against the mutated source rather than by reading them."""
    with pytest.raises(AssertionError) as exc:
        test_registry_covers_band_roster_exactly()
    assert injected_band_row in str(exc.value)

    with pytest.raises(AssertionError) as exc2:
        test_every_marker_belongs_to_exactly_one_group()
    assert injected_band_row in str(exc2.value), (
        "the one-group-per-marker check does not name the offending row, so a failure "
        "would send the reader hunting instead of straight at it"
    )


def test_autojoined_row_is_rendered_honestly_not_blank(injected_band_row):
    """Until a human writes its copy, an auto-joined row still needs SOMETHING the
    UI can render. It carries a derived placeholder label and an explicitly honest
    description -- never an empty string, which would paint a blank switch."""
    row = next(
        r for r in build_review_classes_payload(frozenset())
        if r["group_id"] == injected_band_row
    )
    assert row["label"].strip()
    assert row["description"].strip()
    assert row["toggleable"] is True     # unknown rows default toggleable (P3 family)


# ---------------------------------------------------------------------------
# 3 -- pin P1: the toggle set never intersects the deterministic floor
# ---------------------------------------------------------------------------

def _floor_string_values() -> frozenset[str]:
    """Every string constant the FLOOR modules carry -- the protected relay
    surface, the secret-path denylist, the egress SSRF core, and the system-root
    set -- collected by importing them and walking their module-level constants.
    Mechanical on purpose: a hand-listed floor set would drift the moment the floor
    grew, and drift is precisely what pin P1 guards against."""
    from server.engine_rebuild import permission_engine
    from server.engine_rebuild.confinement import egress, protected_paths, secret_paths

    out: set[str] = set()
    for module in (protected_paths, secret_paths, egress, permission_engine):
        for name, value in vars(module).items():
            if name.startswith("__"):
                continue
            if isinstance(value, str):
                out.add(value)
            elif isinstance(value, (frozenset, set, tuple, list)):
                out.update(v for v in value if isinstance(v, str))
    return frozenset(out)


def _floor_identifier_names() -> frozenset[str]:
    """The public IDENTIFIER names the floor modules export (functions, classes,
    constants). A marker whose id reads like a floor concept -- ``secret_path``,
    ``system_root``, ``ssrf`` -- is the real shape of the P1 violation, and a
    value-only comparison would sail straight past it."""
    from server.engine_rebuild import permission_engine
    from server.engine_rebuild.confinement import egress, protected_paths, secret_paths

    return frozenset(
        name
        for module in (protected_paths, secret_paths, egress, permission_engine)
        for name in vars(module)
        if not name.startswith("__")
    )


def _normalize(token: str) -> str:
    return re.sub(r"[^a-z0-9]", "", token.lower())


def test_toggle_set_disjoint_from_floor():
    """Pin P1 (design sec-2.2, census standing truth 5): the generation source is
    STRICTLY the reviewer trigger table, NEVER the deterministic floor."""
    toggleable = toggleable_markers()
    collisions = toggleable & _floor_string_values()
    assert not collisions, (
        f"toggleable review classes collide with floor constants: {sorted(collisions)} "
        "-- toggles gate the REVIEWER's judgment only; a floor rule must never become "
        "a user switch"
    )


def test_toggle_ids_do_not_name_floor_concepts():
    """The normalized-name half of pin P1 -- catches a marker CALLED after a floor
    rule even when no literal string matches."""
    floor_names = {_normalize(n) for n in _floor_identifier_names()}
    floor_names.discard("")
    offenders = sorted(
        m for m in toggleable_markers() if _normalize(m) in floor_names
    )
    assert not offenders, (
        f"toggleable marker ids name floor concepts: {offenders} -- a review class "
        "must not be named after (or aliased onto) a deterministic floor rule"
    )


# ---------------------------------------------------------------------------
# 4 -- pin P3 / rail R5: defaults are ON, by denylist construction
# ---------------------------------------------------------------------------

def test_every_toggleable_group_defaults_enabled_with_an_empty_denylist():
    payload = build_review_classes_payload(frozenset())
    for row in payload:
        if row["toggleable"]:
            assert row["enabled"] is True, (
                f"{row['group_id']} does not default ON -- pin P3: a review class "
                "never ships dark"
            )
            assert row["mixed"] is False


def test_absence_from_the_denylist_reads_enabled():
    """The absence-==-ON proof stated the other way round: a group whose markers are
    simply not mentioned by the persisted denylist is ON, so a future band row needs
    zero migration to ship enabled."""
    some = next(g for g in review_class_groups() if g.toggleable)
    payload = {
        r["group_id"]: r
        for r in build_review_classes_payload(frozenset(some.markers))
    }
    assert payload[some.group_id]["enabled"] is False
    assert payload[some.group_id]["mixed"] is False
    for group in review_class_groups():
        if group.group_id == some.group_id or not group.toggleable:
            continue
        assert payload[group.group_id]["enabled"] is True


def test_a_partly_disabled_group_reports_mixed_rather_than_on_or_off():
    """R4's third switch position, and the reason it is not optional. The denylist is
    per-MARKER while the switch is per-GROUP, so a config written before the merge --
    or by hand -- can disable a strict subset of a group's members. Reporting that as
    ON hides a protection the user has already removed; reporting it as OFF claims one
    that is still running. Both are the lie this feature exists to stop telling."""
    group = next(g for g in review_class_groups() if g.toggleable and len(g.markers) > 1)
    partial = frozenset({group.markers[0]})
    row = next(
        r for r in build_review_classes_payload(partial)
        if r["group_id"] == group.group_id
    )
    assert row["mixed"] is True
    assert row["enabled"] is False, (
        "a partly-off switch must not read as fully on -- the user has already lost "
        "part of what the label promises"
    )


def test_non_toggleable_group_reports_no_user_switch_position():
    """``enabled`` is the USER-SWITCH POSITION, not "is this class consulted".
    A non-toggleable group has no switch, so it reports False -- and the UI keys on
    ``toggleable`` to render its locked line instead of a switch. The class itself
    is ALWAYS consulted; that is proven at the consult gate, not here."""
    payload = {r["group_id"]: r for r in build_review_classes_payload(frozenset())}
    locked = group_for_marker(a3_band.MARKER_FAILCLOSED)
    assert payload[locked.group_id]["toggleable"] is False
    assert payload[locked.group_id]["enabled"] is False
    assert payload[locked.group_id]["mixed"] is False


_PAYLOAD_KEYS = {
    # R4: the row is a GROUP, so it is identified by ``group_id`` and carries the
    # ``markers`` it governs -- the tab computes the next denylist from them rather
    # than keeping its own idea of which markers a switch owns.
    "group_id", "markers", "label", "description", "toggleable", "enabled",
    # R4: the third switch position. A pre-merge denylist can disable a strict subset
    # of a group; ON and OFF are both lies about that state.
    "mixed",
    "why_you_might", "dangers", "what_you_lose",
    # R3 (was ``also_counts_as`` at R1), re-derived at GROUP level in R4: the COMPUTED
    # consequence line -- which of this action's other reasons are switched ON right
    # now. Derived from the measured co-occurrence matrix in review_class_cooccurrence
    # JOINED AGAINST THE LIVE DENYLIST, never authored per row. See
    # tests/sprint_epic_e2/test_e2_s1_r3_computed_consequence.py.
    "consequence",
}


def test_payload_rows_carry_the_full_declared_shape():
    for row in build_review_classes_payload(frozenset()):
        assert set(row) == _PAYLOAD_KEYS


def test_payload_order_is_stable_across_calls():
    """The Advanced group must not reshuffle between renders."""
    first = [r["group_id"] for r in build_review_classes_payload(frozenset())]
    second = [
        r["group_id"]
        for r in build_review_classes_payload(frozenset({a3_band.MARKER_DELETE}))
    ]
    assert first == second


# ---------------------------------------------------------------------------
# 5 -- the STRONG rule-blindness guard (T0's deferred test, landed)
# ---------------------------------------------------------------------------

def _words(text: str) -> frozenset[str]:
    return frozenset(w for w in re.split(r"[^a-z0-9]+", text.lower()) if w)


def test_safety_refusal_shares_no_vocabulary_with_the_registry():
    """T0 shipped the WEAK lexical form of this guard -- a hand-kept token list --
    and recorded the strong form as deferred until the registry existed. It exists.

    The refusal the model receives must not carry the user-facing vocabulary of the
    surface it was refused at: a refusal that names the class, the label, or the
    control is a re-enable script for an injected model (census C4/C5). Derived
    from the registry, so a NEW class's label is covered automatically."""
    from server.engine_rebuild.tool_dispatcher import SAFETY_WRITE_REFUSAL_MESSAGE

    refusal_words = _words(SAFETY_WRITE_REFUSAL_MESSAGE)

    registry_words: set[str] = set()
    for group in review_class_groups():
        for marker in group.markers:
            registry_words |= _words(marker)
        registry_words |= _words(group.label)
    # Ordinary English carried by any label ("code", "files", "and") is not
    # rule-identifying vocabulary; the leak this guards is the DISTINCTIVE token.
    generic = {
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with",
        "is", "are", "be", "it", "this", "that", "any", "all", "not", "no",
        "files", "file", "code", "actions", "action", "writes", "write",
    }
    leaked = sorted((refusal_words & registry_words) - generic)
    assert not leaked, (
        f"the safety-write refusal leaks review-class vocabulary {leaked} -- a "
        "model-readable refusal must not name the surface it was refused at"
    )


# ---------------------------------------------------------------------------
# 6 -- the rider-13 three-part warning contract travels with the group
# ---------------------------------------------------------------------------

def test_every_toggleable_group_carries_the_three_part_warning():
    """Rider 13's copy contract, in its required order: (1) why you might, (2) the
    dangers, (3) what you lose. Held on the GROUP rather than in the frontend so a
    new review class ships its warning with its label -- the same reason the label
    lives here at all. A switch that removes a protection with nothing said about it
    is the affordance-over-promise defect this epic exists to prevent."""
    for group in review_class_groups():
        if not group.toggleable:
            continue
        for part in ("why_you_might", "dangers", "what_you_lose"):
            assert getattr(group, part).strip(), f"{group.group_id} has no {part}"
            assert getattr(group, part).isascii(), f"{group.group_id}.{part} not ASCII"


def test_the_payload_carries_the_warning_parts():
    for row in build_review_classes_payload(frozenset()):
        assert set(row) == _PAYLOAD_KEYS


def test_an_unlabelled_class_still_warns_rather_than_warning_nothing(injected_band_row):
    """An auto-joined class has no authored warning yet -- but a switch that removes
    a protection must never open a modal with an empty danger section. The
    placeholder says the risk is UNKNOWN, which is the honest thing to say."""
    row = next(
        r for r in build_review_classes_payload(frozenset())
        if r["group_id"] == injected_band_row
    )
    assert row["dangers"].strip()
    assert row["what_you_lose"].strip()


def test_the_two_shared_blocks_split_the_cross_class_facts_by_axis():
    """RE-ORACLED AT R3 (ruling as oracle, ADR-022), and again at R4 for the wording
    the LA cold-read. This test used to require the MULTI-CLASS RULE and the BYPASS
    INTERACTION in one footnote. They are two different axes -- how many reasons an
    action carries, versus what the live mode does -- and fusing them is exactly what
    produced the "very very confusing" verdict: each fact hedged the other and neither
    landed.

    The REASONS axis leads the group (``ADVANCED_GROUP_INTRO``) and is answered for the
    specific switch, in the user's current state, by the computed line. The MODE axis
    is the footnote's whole job, and after R4 it is the footnote's ONLY home -- the
    rows carry no mode vocabulary at all. So the requirement is unchanged in substance
    -- both facts are still guaranteed on the surface -- and only their homes moved."""
    from server.engine_rebuild.confinement.review_class_registry import (
        ADVANCED_GROUP_INTRO,
        LIABILITY_DISCLAIMER,
        SUB_TOGGLE_WARNING_FOOTNOTE,
    )

    intro = ADVANCED_GROUP_INTRO.lower()
    assert "more than one" in intro, (
        "the multi-reason rule is stated nowhere -- it moved to the intro at R3, so "
        "the intro is where it must now be guaranteed"
    )

    footnote = SUB_TOGGLE_WARNING_FOOTNOTE.lower()
    assert "your mode still applies" in footnote, "the mode axis is not stated"
    assert "bypass" in footnote, "the bypass interaction (rail R2) is not named"
    assert "audit" in footnote, "the audit-only trace is not named"
    assert LIABILITY_DISCLAIMER.strip() and LIABILITY_DISCLAIMER.isascii()
