"""e2-s1 R4 -- the computed consequence line AT GROUP LEVEL, and the group intro.

RESTRUCTURED AT R4 (filename kept: this is the same contract, re-oracled one level
up). R3 built the line per MARKER. R4 merges the command family into ONE user-facing
switch, so the line is re-derived per GROUP -- companions = the union of the member
markers' measured companions MINUS the group's own members. Inheriting the shipped
per-row derivation is the defect this file exists to catch: it would leave the group's
own members named as its companions, which is the R1 overclaim in a new costume.

THE CONTRACT THIS FILE PINS -- three words, each load-bearing:

  * COMPUTED. Generated from the measured co-occurrence matrix, never from a
    hand-written companion list. A hardcoded list is the enumeration-as-class defect
    (ADR-072): it is right on the day it is written and silently wrong afterwards.
    ``test_the_line_is_read_from_the_matrix_not_from_a_list`` proves it by feeding a
    FABRICATED matrix and requiring the sentence to follow it.

  * CURRENT-STATE-AWARE. It reads the LIVE denylist, so it names the reasons that are
    still on RIGHT NOW rather than the ones that were on when the copy was written.

  * SILENT WHEN UNMEASURED. A group the matrix gave no companions renders no box at
    all. Silence beats a guess.

PLUS the two R4 measurement-driven inversions:

  * THE MODE AXIS IS OUT OF THE ROWS ENTIRELY (design R-12(b)). R3-a scoped each row's
    mode claim sentence-by-sentence; R4 removes the axis from the rows and leaves the
    footnote as its single home. ``test_no_row_string_carries_mode_vocabulary_at_all``
    replaces R3's ``test_no_unread_outcome_claim_is_left_mode_unscoped``, which would
    now pass VACUOUSLY -- no row says "nobody reads" any more, so the old tripwire
    guards an empty set.

  * THE WITNESS IS BAND-REACHING, AND IT IS MEASURED HERE (ruling requirement 3). A
    shape whose markers sit inside the group but which classifies SAFE_AUTO upstream
    passes a naive subset check while witnessing nothing: it was never consulted with
    the group ON either. ``cat README.md`` is exactly that shape, and it is asserted
    as the negative control beside the real witness.

Run: py -m pytest tests/sprint_epic_e2/test_e2_s1_r3_computed_consequence.py -v
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.confinement import a3_band, effects as effects_module
from server.engine_rebuild.confinement.a3_band import consult_markers
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.review_class_cooccurrence import (
    MarkerDependency,
    marker_dependencies,
)
from server.engine_rebuild.confinement.review_class_registry import (
    ADVANCED_GROUP_INTRO,
    COMMAND_GROUP_ID,
    build_review_classes_payload,
    group_for_marker,
    review_class_groups,
)
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)

_LABELS = {g.group_id: g.label for g in review_class_groups()}

_COMMAND_GROUP = next(
    g for g in review_class_groups() if g.group_id == COMMAND_GROUP_ID
)
_RENAMED_ROW = next(
    g for g in review_class_groups()
    if g.markers == (a3_band.MARKER_RESOLUTION_NOTES,)
)


def _row(group_id: str, disabled=frozenset()) -> dict:
    return next(
        r for r in build_review_classes_payload(disabled) if r["group_id"] == group_id
    )


def _consequence(group_id: str, disabled=frozenset()) -> str:
    return _row(group_id, disabled)["consequence"]


def _group_companions(group) -> set[str]:
    """The oracle, re-derived here from the matrix rather than read off the code:
    the union of the members' measured companions, minus the group's own members."""
    deps = marker_dependencies()
    out: set[str] = set()
    for marker in group.markers:
        dep = deps.get(marker)
        if dep is not None:
            out |= set(dep.stated_companions)
    return out - set(group.markers)


# ---------------------------------------------------------------------------
# 1 -- the group-level derivation, which is the whole R4 change
# ---------------------------------------------------------------------------

def test_the_command_group_never_names_its_own_members_as_companions():
    """THE R4 PROPERTY, and the one an inherited per-row derivation fails. Before the
    merge, ``spawn_argv``'s companions WERE the language rows -- that entanglement is
    the reason the four rows collapsed into one switch. A line that still named them
    would tell the user "this changes little, because these other reasons are still
    on" about reasons the very same switch just turned off."""
    line = _consequence(COMMAND_GROUP_ID)
    assert line, "the command group rendered no consequence line at all"
    for member in _COMMAND_GROUP.markers:
        member_group = group_for_marker(member)
        assert member_group.group_id == COMMAND_GROUP_ID
    # The members have no label of their own any more, so the only way they could
    # surface is through the group's own label -- which must not appear either.
    assert _COMMAND_GROUP.label not in line, (
        "the group names ITSELF as a companion still on -- the derivation was "
        f"inherited from the per-marker matrix rather than re-derived: {line!r}"
    )


def test_the_command_groups_measured_companion_set_is_exactly_the_renamed_row():
    """The measured cross-check for the derivation above, stated as the ORACLE rather
    than as today's output: whatever the matrix yields at group level is what the line
    must name. Today that is one marker, and the ruling's landmark table agrees."""
    companions = _group_companions(_COMMAND_GROUP)
    assert companions == {a3_band.MARKER_RESOLUTION_NOTES}, (
        f"the measured group companion set moved: {sorted(companions)} -- re-derive "
        "the expected line from the matrix before changing anything else"
    )
    line = _consequence(COMMAND_GROUP_ID)
    assert _RENAMED_ROW.label in line


def test_the_line_quotes_each_label_because_the_labels_are_clause_shaped():
    """R4 SETTLED's named interaction. The renamed label is a CLAUSE ("HyperRelay
    can't tell which files it touches"), so unquoted it produces "...also carry
    HyperRelay can't tell which files it touches", which does not parse. The modal
    title already quotes; the computed line matches it."""
    line = _consequence(COMMAND_GROUP_ID)
    assert f'"{_RENAMED_ROW.label}"' in line, (
        f"the label is rendered unquoted and the sentence does not parse: {line!r}"
    )


def test_no_label_contains_a_double_quote_because_the_wrap_does_not_escape():
    """CQ Q6 (R4). The quoting is a bare per-call wrap -- f'"{label}"' in the computed
    line, and string concatenation in the modal title -- with NO escaping anywhere. All
    five labels are quote-free today so nothing breaks, and that is exactly why this
    needs a gate rather than a comment: the failure arrives with a FUTURE label, at the
    one moment clarity matters most.

    A label using an embedded quote for emphasis renders as
    ``...also carry "The "assistant" runs code", which is still on.`` -- nested and
    unbalanced, inside a safety confirmation.

    Asserting the PROPERTY (no label carries the character the wrap cannot handle)
    rather than escaping the interpolation: escaping is the more invasive change and
    this module's copy style is plain concatenation throughout. If a label ever
    genuinely needs a quote, this test is the deliberate-call moment to add escaping at
    BOTH sites -- the computed line and the modal title -- instead of one.
    """
    from server.engine_rebuild.confinement.review_class_registry import (
        review_class_groups,
    )

    offenders = [g.label for g in review_class_groups() if '"' in g.label]
    assert not offenders, (
        f"label(s) carry a double quote that neither quoting site escapes: {offenders}. "
        "Either reword the label, or add escaping to BOTH the computed consequence line "
        "and the modal title in security-tab.js -- fixing one leaves the other broken."
    )


def test_the_r4b_final_form_ships_usually_and_drops_the_trailing_general_rule():
    """The two deltas R4b settled against the SHIPPED R3 template, each with its own
    reason, so neither can be tidied back in:

      * ``usually`` is a CORRECTION, not a hedge. The flat claim "commands that do real
        work also carry ..." is FALSE of ``cp a.txt b.txt``, which does real work and
        carries only group markers (measured; it is this file's own witness).
      * the trailing general rule is DROPPED -- it restated ``what_you_lose``'s second
        sentence four lines up in the same modal. The rule keeps its two homes: the
        group intro and ``what_you_lose``.
    """
    line = _consequence(COMMAND_GROUP_ID)
    assert "usually also carry" in line, (
        f"the measured correction 'usually' is missing: {line!r}"
    )
    assert "An action stops being reviewed only when" not in line, (
        "the trailing general rule is back -- it duplicates what_you_lose inside one "
        f"modal: {line!r}"
    )
    # The two fragments R4b preserved DELIBERATELY, by keeping the opener's word order.
    assert "changes little on its own" in line
    assert "still on" in line


def test_the_command_group_line_reads_as_the_ratified_sentence():
    """The whole sentence, re-derived rather than pasted: every moving part is computed
    from the live matrix + registry, and the assembled result is compared to the
    ratified R4b-final form. If the matrix moves, this test says so in one line instead
    of leaving five partial assertions to be read together."""
    expected = (
        "Today this changes little on its own: "
        f"{_COMMAND_GROUP.kind_phrase} that do real work usually also carry "
        f'"{_RENAMED_ROW.label}", which is still on.'
    )
    assert _consequence(COMMAND_GROUP_ID) == expected


def test_the_line_tracks_the_live_denylist_and_falls_silent_when_nothing_is_left():
    """The assertion that proves the line is COMPUTED rather than static: switch the
    one measured companion off and the state-1 sentence must stop naming it."""
    companions = _group_companions(_COMMAND_GROUP)
    line = _consequence(COMMAND_GROUP_ID, frozenset(companions))
    if line:
        for companion in companions:
            assert group_for_marker(companion).label not in line, (
                "the line still names a reason the user has already switched off"
            )


def test_state_two_says_last_reason_standing_when_nothing_else_is_left():
    """The strongest state, and the one no static copy can reach. It fires only when
    EVERY marker measured alongside the group is already off, so "they will run without
    review" is true of the evidence rather than approximately true."""
    deps = marker_dependencies()
    others: set[str] = set()
    for marker in _COMMAND_GROUP.markers:
        dep = deps.get(marker)
        if dep is not None:
            others |= set(dep.co_observed)
    others -= set(_COMMAND_GROUP.markers)
    assert others, "the command group has no measured company at all"

    line = _consequence(COMMAND_GROUP_ID, frozenset(others))
    assert "last reason still on" in line, (
        f"expected the last-reason-standing wording, got {line!r}"
    )
    assert "run without review" in line


def test_state_three_renders_nothing_when_the_matrix_measured_no_companions():
    """Silence beats a guess. Derived from the matrix rather than listed, so a group
    that GAINS companions tomorrow does not quietly keep its silence."""
    silent = [
        g for g in review_class_groups()
        if g.toggleable and not _group_companions(g)
    ]
    assert silent, "no group is silent -- this test is measuring nothing"
    for group in silent:
        assert _consequence(group.group_id) == "", (
            f"{group.group_id} has no measured companions but rendered a line"
        )


def test_a_group_that_is_already_switched_off_carries_no_consequence_line():
    """A consequence line answers "what happens if I switch this off". For a group the
    user has ALREADY switched off in full that is not a question, and the answer
    computed for it can be actively false."""
    for group in review_class_groups():
        if not group.toggleable:
            continue
        assert _consequence(group.group_id, frozenset(group.markers)) == "", (
            f"{group.group_id} still computes a consequence line while switched off"
        )


def test_the_locked_group_never_carries_a_consequence_line():
    """``failclosed`` has no switch, so a line about switching it off would be copy for
    a control that does not exist."""
    locked = [g for g in review_class_groups() if not g.toggleable]
    assert locked, "the locked row left the registry"
    for group in locked:
        assert _consequence(group.group_id) == ""


# ---------------------------------------------------------------------------
# 2 -- computed, not listed (the ADR-072 property)
# ---------------------------------------------------------------------------

def test_the_line_is_read_from_the_matrix_not_from_a_list(monkeypatch):
    """A SELF-MUTATING discriminator: the matrix is replaced with a fabricated verdict
    and the rendered sentence must follow it. A hardcoded companion list -- the shape
    ADR-072 exists to stop -- would keep naming today's roster and fail here."""
    fake = {
        a3_band.MARKER_SPAWN: MarkerDependency(
            marker=a3_band.MARKER_SPAWN,
            observations=2,
            alone_in_a_working_action=False,
            alone_only_when_nothing_to_do=False,
            guaranteed_companions=(a3_band.MARKER_DELETE,),
            always_companions=(a3_band.MARKER_DELETE,),
            observed_tools=("bash",),
            co_observed=(a3_band.MARKER_DELETE,),
        ),
    }
    monkeypatch.setattr(
        "server.engine_rebuild.confinement.review_class_cooccurrence."
        "marker_dependencies",
        lambda: fake,
    )
    line = _consequence(COMMAND_GROUP_ID)
    delete_label = group_for_marker(a3_band.MARKER_DELETE).label
    assert delete_label in line, (
        "the sentence ignored the matrix it was handed -- it is not computed from it"
    )
    assert _RENAMED_ROW.label not in line, (
        "the sentence named a companion the matrix did not report -- a hardcoded list"
    )


def test_no_consequence_line_ever_names_a_reason_the_user_switched_off():
    """The honesty property, swept across every group and every single-group denylist:
    a line that names an already-off reason tells the user a protection is still there
    when it is not -- false in the direction that matters."""
    for group in review_class_groups():
        if not group.toggleable:
            continue
        off = frozenset(group.markers)
        for row in build_review_classes_payload(off):
            line = row["consequence"]
            if not line:
                continue
            assert group.label not in line, (
                f"{row['group_id']}'s line still names {group.group_id}, which is off"
            )


def test_the_kind_phrase_is_derived_from_the_live_tool_axis():
    """ADR-072's named enforcer for the one TOOL-LEVEL enumeration this feature
    carries: the tool -> user-facing-noun map, which still drives every group that
    declares no kind phrase of its own. Checked against the resolver's LIVE tables."""
    from server.engine_rebuild.confinement.review_class_registry import _TOOL_KIND

    live = set(effects_module._SHELL_TOOLS) | set(effects_module._FILE_TOOL_CLASSES)
    dead = sorted(set(_TOOL_KIND) - live)
    assert not dead, (
        f"the tool -> noun map names tools the resolver no longer has: {dead}"
    )


def test_a_group_without_a_declared_kind_phrase_still_derives_one():
    """The declared ``kind_phrase`` is an override for the ONE group whose members
    span executors with disagreeing nouns; every other group must still derive its
    phrase from the matrix. Asserted on a real rendering group, so the derivation
    path stays live rather than becoming dead code behind the override."""
    derived = [
        g for g in review_class_groups()
        if g.toggleable and not g.kind_phrase and _consequence(g.group_id)
    ]
    assert derived, (
        "every rendering group now declares its own phrase -- the derived path is "
        "dead code, and the enforcer above guards nothing"
    )


def test_an_unmapped_tool_degrades_to_the_generic_phrase_rather_than_leaking_its_id(
    monkeypatch,
):
    """The other half of the enforcer, and the reason a missing entry is not a defect:
    a new executor with no declared noun falls back to the generic phrase instead of
    printing its raw identifier at the user."""
    from server.engine_rebuild.confinement import review_class_registry as reg

    fake = {
        a3_band.MARKER_PATH_SWEEP: MarkerDependency(
            marker=a3_band.MARKER_PATH_SWEEP,
            observations=1,
            alone_in_a_working_action=False,
            alone_only_when_nothing_to_do=False,
            guaranteed_companions=(a3_band.MARKER_DELETE,),
            always_companions=(a3_band.MARKER_DELETE,),
            observed_tools=("zsh_of_the_future",),
            co_observed=(a3_band.MARKER_DELETE,),
        ),
    }
    monkeypatch.setattr(
        "server.engine_rebuild.confinement.review_class_cooccurrence."
        "marker_dependencies",
        lambda: fake,
    )
    sweep_group = group_for_marker(a3_band.MARKER_PATH_SWEEP)
    line = _consequence(sweep_group.group_id)
    assert "zsh_of_the_future" not in line, "the raw tool id reached the user"
    assert reg._GENERIC_KIND_PHRASE in line


# ---------------------------------------------------------------------------
# 3 -- the WITNESS: disabling a group excludes a BAND-REACHING measured shape
# ---------------------------------------------------------------------------
#
# Ruling requirement 3, sharpened. A subset check alone is satisfied by a shape that
# was never consulted in the first place, and that shape EXISTS in this corpus:
# ``cat README.md`` trips exactly the same two markers as ``cp a.txt b.txt`` and
# classifies SAFE_AUTO. Both are measured below -- the witness AND the impostor -- so
# the assertion cannot quietly degrade into the weaker one.

_WITNESS_COMMAND = "cp a.txt b.txt"                # strictly within the group, ASK_USER
_IMPOSTOR_COMMAND = "cat README.md"                # same markers, SAFE_AUTO upstream
_DISCRIMINATOR_COMMAND = "echo hi > out.txt"       # group markers PLUS the renamed row
_PROBE_DIR = "/hyperrelay-r4-witness-probe"


def _bash_markers(command: str) -> frozenset[str]:
    return frozenset(consult_markers(
        resolve_effects("bash", {"command": command}, _PROBE_DIR)
    ))


def _bash_tier(command: str) -> PermissionTier:
    engine = PermissionEngine(SessionPermConfig(working_dir=_PROBE_DIR))
    return engine._classify_bash(command).tier


def test_the_witness_is_strictly_within_the_group_and_band_reaching():
    """Both halves, measured in one place. ASK_USER is the band-reaching tier: it is
    the pre-decision the promotion band promotes and the advisory band cards. SAFE_AUTO
    never reaches the review-class logic; BLOCK is a never-auto floor card the reviewer
    may neither promote past nor advise on."""
    markers = _bash_markers(_WITNESS_COMMAND)
    assert markers, "the witness trips no markers at all"
    assert markers <= set(_COMMAND_GROUP.markers), (
        f"{_WITNESS_COMMAND} is not strictly within the command group: "
        f"{sorted(markers)}"
    )
    assert _bash_tier(_WITNESS_COMMAND) is PermissionTier.ASK_USER


def test_the_safe_auto_impostor_is_kept_as_the_negative_control():
    """The failure this requirement exists to catch, pinned rather than described: a
    shape with the same marker set that a subset check would happily accept, and which
    would witness nothing because it is never consulted with the group ON either."""
    assert _bash_markers(_IMPOSTOR_COMMAND) == _bash_markers(_WITNESS_COMMAND), (
        "the impostor no longer shares the witness's marker set, so it no longer "
        "demonstrates that a subset check is insufficient -- re-pick it"
    )
    assert _bash_tier(_IMPOSTOR_COMMAND) is PermissionTier.SAFE_AUTO


def test_switching_the_group_off_excludes_the_witness_at_the_consult_gate():
    """End to end: the exclusion the user was promised actually happens, for a shape
    that WAS being consulted while the group was on."""
    import asyncio

    from server.engine_rebuild.confinement.a3_config import A3Config
    from server.engine_rebuild.confinement.a3_overseer import (
        CONSULT_STATUS_DISABLED_CLASS_PREFIX,
        review,
    )
    from server.engine_rebuild.permission_engine import PermissionDecision

    effect_set = resolve_effects("bash", {"command": _WITNESS_COMMAND}, _PROBE_DIR)
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="measured")
    final = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="promoted")

    async def _never_called(reviewer, payload, *, session_id):
        raise AssertionError("the reviewer was consulted when it should not have been")

    async def _consulted(reviewer, payload, *, session_id):
        return {"verdict": "allow", "reason": "ok"}

    def _run(config, call):
        return asyncio.run(review(
            effect_set, pre, final,
            session_id="s1", mode="auto",
            _config=config, _reviewer=object(), _client_call=call,
        ))

    on = _run(A3Config(disabled_classes=()), _consulted)
    assert on.consulted is True, (
        "the witness is not consulted even with the group ON -- it is not band-"
        "reaching after all, and the exclusion below would prove nothing"
    )

    off = _run(A3Config(disabled_classes=tuple(_COMMAND_GROUP.markers)), _never_called)
    assert off.consulted is False
    assert off.a3_consult_status.startswith(CONSULT_STATUS_DISABLED_CLASS_PREFIX)


def test_the_discriminator_needs_both_switches_off():
    """The pair the ruling names. ``echo hi > out.txt`` carries the group's markers AND
    the renamed row's, so the group alone does not exclude it -- which is exactly the
    residue the merged switch leaves, and exactly what the computed line tells the user
    about at the moment they switch it off."""
    import asyncio

    from server.engine_rebuild.confinement.a3_config import A3Config
    from server.engine_rebuild.confinement.a3_overseer import review
    from server.engine_rebuild.permission_engine import PermissionDecision

    markers = _bash_markers(_DISCRIMINATOR_COMMAND)
    assert a3_band.MARKER_RESOLUTION_NOTES in markers
    assert not markers <= set(_COMMAND_GROUP.markers)
    assert _bash_tier(_DISCRIMINATOR_COMMAND) is PermissionTier.ASK_USER

    effect_set = resolve_effects(
        "bash", {"command": _DISCRIMINATOR_COMMAND}, _PROBE_DIR
    )
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="measured")
    final = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="promoted")

    async def _consulted(reviewer, payload, *, session_id):
        return {"verdict": "allow", "reason": "ok"}

    def _run(disabled, call):
        return asyncio.run(review(
            effect_set, pre, final,
            session_id="s1", mode="auto",
            _config=A3Config(disabled_classes=tuple(disabled)),
            _reviewer=object(), _client_call=call,
        ))

    group_only = _run(_COMMAND_GROUP.markers, _consulted)
    assert group_only.consulted is True, (
        "the group alone excluded a shape that also carries the renamed row -- the "
        "entirely-within rule is not being applied"
    )

    async def _never_called(reviewer, payload, *, session_id):
        raise AssertionError("the reviewer was consulted when it should not have been")

    both = _run(
        tuple(_COMMAND_GROUP.markers) + tuple(_RENAMED_ROW.markers), _never_called
    )
    assert both.consulted is False


def _groups_with_a_corpus_witness() -> dict[str, bool]:
    """Per toggleable group: does the measured corpus contain a working shape whose
    markers lie ENTIRELY inside it? Derived at test time, never listed."""
    from server.engine_rebuild.confinement.review_class_cooccurrence import (
        co_occurrence_matrix,
    )

    rows = [r for r in co_occurrence_matrix() if r.markers and not r.no_work]
    return {
        g.group_id: any(set(r.markers) <= set(g.markers) for r in rows)
        for g in review_class_groups() if g.toggleable
    }


def test_the_command_group_has_a_band_reaching_witness_in_the_corpus():
    """Ruling requirement 3, at the group it was written for. The corpus must CARRY
    the witness, not merely be compatible with one -- the derivation that generates
    user-facing copy and the shape that proves the switch does something have to be
    the same evidence base, or the copy is generated from a corpus that never saw the
    case it describes."""
    from server.engine_rebuild.confinement.review_class_cooccurrence import (
        co_occurrence_matrix,
    )

    members = set(_COMMAND_GROUP.markers)
    inside = [
        r for r in co_occurrence_matrix()
        if r.markers and not r.no_work and set(r.markers) <= members
        and r.tool == "bash"
    ]
    assert inside, "the command group has no bash corpus shape strictly inside it"
    assert any(_bash_tier_of_shape(r.shape) is PermissionTier.ASK_USER for r in inside), (
        "every ⊆-group corpus shape classifies outside the consult band, so none of "
        "them witnesses anything -- add a mapped effectful verb (a cp/copy shape)"
    )


def _bash_tier_of_shape(shape: str) -> PermissionTier:
    """The measured tier of the bash corpus shape named ``shape``, read back through
    the same command text the corpus runs."""
    from server.engine_rebuild.confinement.review_class_cooccurrence import (
        probe_corpus,
    )

    probe = next(
        p for p in probe_corpus() if p.tool == "bash" and p.shape == shape
    )
    return _bash_tier(str(probe.params.get("command", "")))


def test_a_group_with_no_witness_of_its_own_states_the_combination_instead():
    """THE RATIFIED PRINCIPLE (R-11), asserted as the general obligation rather than
    as a per-group witness requirement -- because the stronger form is not true of this
    engine and asserting it anyway would be a test that has to be deleted rather than
    satisfied.

    MEASURED: ``path_sweep`` has NO shape strictly inside it, and that is STRUCTURAL,
    not a corpus gap. The sweep threshold is five distinct paths, every file tool
    resolves exactly one path from its params, so the only actions that can reach the
    marker are shell bulk commands -- which always also carry the command group's
    markers. There is no probe to add.

    R-11 anticipates exactly this: *a toggle must either produce a user-observable
    difference for some realistic action on its own, OR its surface must state, at
    decision time, the exact combination in which it becomes decisive.* So the
    obligation is a disjunction, and this test is that disjunction: a group with no
    witness of its own MUST carry a computed consequence line naming what else is
    still on."""
    witnesses = _groups_with_a_corpus_witness()
    assert not all(witnesses.values()), (
        "every group now has its own witness -- if that is real, this test is "
        "measuring nothing and the stronger per-group form should replace it"
    )
    for group_id, has_witness in witnesses.items():
        if has_witness:
            continue
        line = _consequence(group_id)
        assert line, (
            f"{group_id} excludes nothing on its own AND says nothing about the "
            "combination that makes it decisive -- which is the exact control the LA "
            "called absurd: a switch that does nothing unless another switch is also "
            "switched, with nothing on screen saying so"
        )


# ---------------------------------------------------------------------------
# 4 -- the group intro: served, so the frontend cannot drift from it
# ---------------------------------------------------------------------------

def test_the_group_intro_states_the_reason_model_and_the_safe_case():
    """The intro is what fixes the LA's mental model, so its load-bearing claims are
    pinned as PROPERTIES: each switch is one reason; an action is reviewed while any
    reason is on; real actions carry more than one; ordinary safe commands were never
    reviewed to begin with; and the MODE boundary is named here rather than in the
    rows (design R-12(b): one home per axis)."""
    lowered = ADVANCED_GROUP_INTRO.lower()
    assert ADVANCED_GROUP_INTRO.isascii()
    assert "one reason" in lowered
    assert "any of its reasons" in lowered
    assert "more than one" in lowered, (
        "the multi-reason rule moved here from the footnote -- it must be stated"
    )
    assert "never reviewed" in lowered, (
        "the upstream SAFE_AUTO fact is missing; without it the user's own test of "
        "the toggle looks like a broken switch"
    )
    assert "your mode decides that" in lowered, (
        "the mode boundary is stated nowhere in the group frame -- the rows no longer "
        "carry it, so this is the only place left that can"
    )


def test_the_intro_is_served_by_the_route_rather_than_duplicated_in_the_frontend(
    tmp_path,
):
    """Same no-drift reason as the footnote and the disclaimer: two copies of a safety
    string drift, and the one that drifts is always the one nobody is looking at."""
    from server.engine_rebuild.confinement.a3_config import load_a3_config
    from server.routes.engine_rebuild_security import _a3_config_body

    body = _a3_config_body(load_a3_config(str(tmp_path)), str(tmp_path))
    assert body["advanced_group_intro"] == ADVANCED_GROUP_INTRO


def test_the_payload_row_carries_the_consequence_field_for_every_group():
    for row in build_review_classes_payload(frozenset()):
        assert "consequence" in row
        assert isinstance(row["consequence"], str)


# ---------------------------------------------------------------------------
# 5 -- the register locks, applied mechanically to every shipped string
# ---------------------------------------------------------------------------

_RETIRED_VOCABULARY = ("auto-run", "sentry", "second opinion", "consult")


@pytest.mark.parametrize("part", [
    "description", "why_you_might", "dangers", "what_you_lose", "label",
])
def test_no_registry_string_uses_the_retired_vocabulary(part):
    """Register lock 1 + 2: one name per thing, and actions "run without asking you"
    rather than "auto-run". Four names for two things is what made the surface read as
    amateurish, so the retirement is mechanical rather than a style note."""
    for group in review_class_groups():
        blob = getattr(group, part).lower()
        for word in _RETIRED_VOCABULARY:
            assert word not in blob, f"{group.group_id}.{part} still says {word!r}"


def test_the_consequence_lines_are_ascii_and_carry_no_parentheses():
    """Register lock 3 + 4, on the one class of string a human never proofreads
    because a machine writes it."""
    states = [frozenset()] + [
        frozenset(g.markers) for g in review_class_groups() if g.toggleable
    ]
    for off in states:
        for row in build_review_classes_payload(off):
            line = row["consequence"]
            assert line.isascii(), f"{row['group_id']}: {line!r}"
            assert "(" not in line


# ---------------------------------------------------------------------------
# 6 -- design R-12(b): the mode axis is OUT of the rows entirely
# ---------------------------------------------------------------------------

# R3-a's tripwire keyed on the UNREAD phrasing and required a mode word beside it.
# R4 removes the axis instead of scoping it, so the tripwire INVERTS: any mode word in
# a row string is now the defect. Stated as the inversion rather than as a new test,
# because leaving the old one in place would guard an empty set -- no row says "nobody
# reads" any more, so it would pass while the rows silently re-acquired mode clauses.
_MODE_VOCABULARY = ("mode", "unasked", "without asking", "asks you", "bypass")

# The one legitimate home for each of these, asserted below so the axis is not merely
# deleted from the rows but still guaranteed to exist somewhere the user reads.
_MODE_AXIS_HOMES = ("footnote", "intro")


@pytest.mark.parametrize("part", ["description", "why_you_might", "dangers",
                                  "what_you_lose", "label"])
def test_no_row_string_carries_mode_vocabulary_at_all(part):
    for group in review_class_groups():
        text = getattr(group, part).lower()
        for word in _MODE_VOCABULARY:
            assert word not in text, (
                f"{group.group_id}.{part} carries the mode word {word!r} -- the mode "
                f"axis has ONE home (the footnote), and a row that re-acquires it "
                f"re-creates the two-axis fusion the LA called very very confusing: "
                f"{getattr(group, part)!r}"
            )


def test_the_mode_axis_still_has_its_single_home():
    """The other direction, and the reason the inversion above is safe: removing the
    axis from the rows must not remove it from the surface. The footnote states it in
    full; the intro names its boundary."""
    from server.engine_rebuild.confinement.review_class_registry import (
        SUB_TOGGLE_WARNING_FOOTNOTE,
    )

    footnote = SUB_TOGGLE_WARNING_FOOTNOTE.lower()
    assert "your mode still applies" in footnote
    assert "reviewer's read" in footnote
    assert "bypass" in footnote, "the rail-R2 incident shape is not named"
    assert "audit log" in footnote, "the audit-only trace is not named"
    assert SUB_TOGGLE_WARNING_FOOTNOTE.isascii()


# ---------------------------------------------------------------------------
# 7 -- the two R4 BINDING INPUTS: falsified claims that must not return
# ---------------------------------------------------------------------------

def test_the_group_dangers_names_only_what_is_unique_to_the_group():
    """R4 BINDING INPUT (1), measured: a deleting command trips BOTH the command group
    AND ``Deletes files``, so "switching this off means nobody reads it first" is false
    while ``Deletes files`` is still on. The ratified fix names only what a command can
    do that no other switch catches."""
    dangers = _COMMAND_GROUP.dangers.lower()
    assert "nobody reads" not in dangers and "nobody reading" not in dangers, (
        "the group re-acquired the false consequence claim R4 removed"
    )
    for other_subject in ("delete", "settings", "scripts", "many files"):
        assert other_subject not in dangers, (
            f"the group's dangers describes {other_subject!r} -- another switch's "
            "subject named as this group's capability"
        )


def test_the_renamed_row_is_framed_on_file_effects_not_on_readability():
    """R4 BINDING INPUT (2), measured with a denominator of varied verbs: the marker
    means "no file-effect map", never "hard to understand". ``pwd`` is maximally
    readable and trips it; ``rm -rf`` is destructive and does not."""
    assert _RENAMED_ROW.label == "HyperRelay can't tell which files it touches"
    for dead in ("Only partly readable in advance", "Unclear what it will do",
                 "Unknown actions"):
        assert dead != _RENAMED_ROW.label

    # The measurement itself, re-derived rather than cited.
    assert a3_band.MARKER_RESOLUTION_NOTES in _bash_markers("pwd")
    assert a3_band.MARKER_RESOLUTION_NOTES not in _bash_markers("rm -rf ./tmp/x")

    readability = ("readable", "readability", "unclear", "hard to understand")
    for part in ("label", "description", "why_you_might", "what_you_lose"):
        text = getattr(_RENAMED_ROW, part).lower()
        for word in readability:
            assert word not in text, (
                f"the renamed row's {part} is still framed on readability ({word!r}), "
                "which the measurement falsified"
            )
