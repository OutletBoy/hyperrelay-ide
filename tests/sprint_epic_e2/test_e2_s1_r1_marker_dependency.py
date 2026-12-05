"""e2-s1 R1 item 1 -- the marker CO-OCCURRENCE matrix and the copy it generates.

WHY THIS FILE EXISTS. The shipped Advanced group told the user, per row, that
switching a class off means those actions "run without a second opinion". The
consult gate does not deliver that: R-3 chose ENTIRELY-WITHIN exclusion, so an
action that also belongs to a class the user left ON is still reviewed. Every
unconditional per-class claim in the registry -- and the tab's "Not reviewed --
you switched this off" status -- was therefore false for a large share of real
actions, and false in the direction that matters (the user believes a protection
is off when it is not, or believes a switch did something when it did nothing).

THE FIX IS NOT ONLY HONESTY, IT IS USEFULNESS. Restating every string as "actions
that belong ONLY to this kind" is true but leaves the user to guess which OTHER
kinds their actions belong to. So the row's dependency is DERIVED from a
co-occurrence matrix built by running the real resolver over a probe corpus, and
the sentence the user reads is generated from that derivation.

THE TWO AXES, AND WHY THE SECOND ONE IS THE ONE THAT BITES.

  * TOOLS come free. The corpus reads ``effects._SHELL_TOOLS`` and
    ``effects._FILE_TOOL_CLASSES`` LIVE, so a fourth executor or a new file tool
    cannot silently sit outside the evidence -- ``test_corpus_covers_every_live_tool``
    reddens the day one lands, which is the moment a human owes its shapes.

  * COMMAND SHAPES do not come free: ``resolve_effects`` needs params, so a human
    chooses them, and choosing only the obvious ones makes this an enumeration
    wearing a derivation's clothes on the axis that actually varies. The corpus
    therefore covers mapped verb / unmapped verb / parse failure / nothing-to-do
    per shell tool -- four DIFFERENT code paths through the same tool.

    This is not theory. The Planner's first hypothesis for this remediation was
    "these four rows can never act alone", derived from three measured examples.
    The shape axis falsified it twice: an EMPTY bash command trips
    ``opaque_source_bash`` and nothing else, and a ``file_write`` with no path
    trips ``resolution_notes`` and nothing else. Both survive here as probes.

THE NOTHING-TO-DO CARVE-OUT, STATED RATHER THAN HIDDEN. A shell invocation with an
empty command supplies nothing to do; it trips its opaque-source row alone. Letting
that degenerate shape decide the copy would suppress an honest dependency note on a
row that needs one. So it is EXCLUDED from the dependency derivation and RECORDED --
and when a row's aloneness comes only from it, the generated sentence says "that do
any work" IN THE USER-FACING STRING. The carve-out is disclosed to the user, not
buried in a comment.

Run: py -m pytest tests/sprint_epic_e2/test_e2_s1_r1_marker_dependency.py -v
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.confinement import a3_band, effects as effects_module
from server.engine_rebuild.confinement.review_class_cooccurrence import (
    co_occurrence_matrix,
    marker_dependencies,
    probe_corpus,
)
from server.engine_rebuild.confinement.review_class_registry import (
    COMMAND_GROUP_ID,
    build_review_classes_payload,
    group_for_marker,
    review_class_groups,
)


# ---------------------------------------------------------------------------
# 1 -- the corpus: both axes vary, and the tool axis is read LIVE
# ---------------------------------------------------------------------------

def test_corpus_covers_every_live_tool():
    """The tool axis is free, so it must be complete. Read from the resolver's own
    tables rather than restated here: a fourth opaque executor or a new file tool
    entering ``effects`` reddens this, which is exactly when a human owes the new
    tool its command shapes."""
    covered = {p.tool for p in probe_corpus()}
    live = set(effects_module._SHELL_TOOLS) | set(effects_module._FILE_TOOL_CLASSES)
    missing = sorted(live - covered)
    assert not missing, (
        f"tools with no probe in the co-occurrence corpus: {missing} -- the "
        "dependency copy would be derived from evidence that never exercised them"
    )


def test_corpus_covers_the_move_file_branch():
    """``move_file`` is a hand-written branch in ``resolve_effects`` rather than a
    row of either table, so the live-table sweep above cannot reach it."""
    assert any(p.tool == "move_file" for p in probe_corpus())


def test_every_shell_tool_carries_four_distinct_shapes():
    """The axis that bites. Mapped verb / unmapped verb / unreadable / nothing-to-do
    are four DIFFERENT paths through the same tool, and the corpus must walk all
    four or the derivation is sampling one path and generalising from it."""
    for tool in effects_module._SHELL_TOOLS:
        shapes = {p.shape for p in probe_corpus() if p.tool == tool}
        assert len(shapes) >= 4, (
            f"{tool} has only {sorted(shapes)} -- the shape axis is the one the "
            "resolver actually branches on"
        )


def test_the_matrix_is_measured_not_declared():
    """Every row's marker set comes from running the real band table over the real
    resolver. Asserted by re-deriving one row independently here."""
    from server.engine_rebuild.confinement.effects import resolve_effects

    rows = {(r.tool, r.shape): r for r in co_occurrence_matrix()}
    for probe in probe_corpus():
        row = rows[(probe.tool, probe.shape)]
        recomputed = tuple(sorted(a3_band.consult_markers(
            resolve_effects(probe.tool, dict(probe.params), probe.working_dir)
        )))
        assert row.markers == recomputed, (
            f"matrix row {probe.tool}/{probe.shape} does not match a fresh "
            "resolution -- the matrix is not being measured"
        )


def test_the_matrix_records_the_two_falsifying_shapes():
    """The two shapes that killed the never-alone hypothesis are IN the evidence,
    not paraphrased in a comment: an empty shell command trips its opaque row
    alone, and a path-less file write trips resolution_notes alone."""
    rows = co_occurrence_matrix()
    empty_bash = next(
        r for r in rows if r.tool == "bash" and r.no_work
    )
    assert empty_bash.markers == (a3_band.MARKER_OPAQUE_SOURCE_BASH,), (
        "an empty bash command no longer trips its opaque row alone -- the "
        "nothing-to-do carve-out was calibrated against this exact shape"
    )
    lone_notes = [
        r for r in rows
        if r.markers == (a3_band.MARKER_RESOLUTION_NOTES,) and not r.no_work
    ]
    assert lone_notes, (
        "no working action trips resolution_notes alone any more -- the row's "
        "dependency verdict was derived from the fact that one can"
    )


# ---------------------------------------------------------------------------
# 2 -- the per-row property the matrix computes (NOT "every set has >= 2")
# ---------------------------------------------------------------------------

def test_dependencies_cover_every_marker_the_matrix_saw():
    seen = {m for row in co_occurrence_matrix() for m in row.markers}
    assert seen <= set(marker_dependencies())


def test_a_guaranteed_companion_really_holds_in_every_working_observation():
    """The load-bearing property. A marker's guaranteed companions are the ones the
    generated copy NAMES, so each must genuinely be present in every working
    observation of that marker under at least one tool -- computed per tool, then
    unioned, because bash and PowerShell carry DIFFERENT opaque rows and a global
    intersection would collapse to nothing and say less than the truth."""
    rows = [r for r in co_occurrence_matrix() if not r.no_work]
    for marker, dep in marker_dependencies().items():
        if not dep.guaranteed_companions:
            continue
        for tool in {r.tool for r in rows if marker in r.markers}:
            per_tool = [r for r in rows if r.tool == tool and marker in r.markers]
            common = set.intersection(*(set(r.markers) - {marker} for r in per_tool))
            assert common, (
                f"{marker} has guaranteed companions but tool {tool!r} shows an "
                "observation with no companion at all"
            )
            assert common <= set(dep.guaranteed_companions)


def test_a_row_that_can_act_alone_claims_no_dependency():
    """The other direction, and the one that keeps this honest. Deletes, config
    writes and incompletely-analyzed actions ARE reachable as a sole marker by a
    plain file tool, so they must carry NO dependency claim."""
    deps = marker_dependencies()
    for marker in (a3_band.MARKER_DELETE, a3_band.MARKER_CONFIG_EXEC_WRITE,
                   a3_band.MARKER_RESOLUTION_NOTES):
        dep = deps[marker]
        assert dep.alone_in_a_working_action is True, (
            f"{marker} was expected to be reachable alone by a file tool"
        )
        assert dep.guaranteed_companions == ()


def test_the_nothing_to_do_shape_is_recorded_and_does_not_silence_the_note():
    """The carve-out, pinned in both directions. ``opaque_source_bash`` is alone ONLY
    when there is nothing to do -- so a strict never-alone boolean would read False
    and suppress the note on a row that needs it. The derivation records the
    degenerate observation separately and still reports the dependency."""
    dep = marker_dependencies()[a3_band.MARKER_OPAQUE_SOURCE_BASH]
    assert dep.alone_in_a_working_action is False
    assert dep.alone_only_when_nothing_to_do is True
    assert dep.has_dependency is True


def test_spawn_argv_depends_on_the_opaque_row_of_whichever_shell_ran_it():
    """The dependency the CQ finding is really about: a command is never only a
    command. Derived per tool, so bash's row and PowerShell's row both appear
    instead of the empty global intersection."""
    dep = marker_dependencies()[a3_band.MARKER_SPAWN]
    assert dep.alone_in_a_working_action is False
    assert set(dep.guaranteed_companions) == {
        a3_band.MARKER_OPAQUE_SOURCE_BASH,
        a3_band.MARKER_OPAQUE_SOURCE_POWERSHELL,
    }


def test_repl_depends_on_incompletely_analyzed_in_every_shape():
    """Python is the one executor whose marker set is shape-INVARIANT: it is never
    parsed, so every shape -- including nothing-to-do -- carries the same pair. Its
    sentence therefore needs no working-action carve-out."""
    dep = marker_dependencies()[a3_band.MARKER_OPAQUE_SOURCE_REPL]
    assert dep.guaranteed_companions == (a3_band.MARKER_RESOLUTION_NOTES,)
    assert dep.alone_only_when_nothing_to_do is False


def test_the_derivation_fails_safe_rather_than_breaking_the_settings_page(monkeypatch):
    """A settings screen that 500s because a probe raised is a worse failure than a
    settings screen with no dependency sentence. The join degrades to silence."""
    def _boom(*_a, **_k):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(
        "server.engine_rebuild.confinement.review_class_cooccurrence.resolve_effects",
        _boom,
    )
    payload = build_review_classes_payload(frozenset())
    assert payload, "the payload must still build"
    assert all(row["consequence"] == "" for row in payload)


# ---------------------------------------------------------------------------
# 3 -- the generated copy, and the claims it is no longer allowed to make
# ---------------------------------------------------------------------------

def _row(group_id: str) -> dict:
    return next(
        r for r in build_review_classes_payload(frozenset())
        if r["group_id"] == group_id
    )


def _row_for_marker(marker: str) -> dict:
    """The payload row a marker is rendered under. RE-ORACLED AT R4: markers no
    longer have rows of their own -- a switch is a GROUP -- so the copy a marker's
    dependency reaches the user through is its group's."""
    return _row(group_for_marker(marker).group_id)


def test_a_dependent_row_names_its_companions_by_LABEL():
    """Generated, not authored: the sentence must contain the companion's
    user-facing label, so a future class inherits its dependency copy for free.

    ``stated_companions`` is the strongest TRUE set -- the always-companions when
    they exist, the per-tool union otherwise -- and it is what the sentence names.
    Naming the wider per-tool union alongside a fact that holds universally would
    add noise without adding truth.

    RE-ORACLED AT R3: the field moved from ``also_counts_as`` (a static per-row
    sentence) to ``consequence`` (the same derivation, joined against the live
    denylist and rendered at the commit).

    RE-ORACLED AGAIN AT R4, and this is the change that carries the whole merge: a
    companion is named by the label of the SWITCH IT SITS UNDER, and a companion
    inside the same switch is not named at all -- it is not a reason still on, it is
    the reason being turned off. The PROPERTY is otherwise untouched: companions are
    named by a user-facing label, never hardcoded."""
    deps = marker_dependencies()
    for marker, dep in deps.items():
        if not dep.stated_companions:
            continue
        group = group_for_marker(marker)
        if not group.toggleable:
            continue
        external = [c for c in dep.stated_companions if c not in group.markers]
        sentence = _row(group.group_id)["consequence"]
        if not external:
            continue           # every companion is inside the same switch
        assert sentence, f"{group.group_id} has companions but no generated sentence"
        for companion in external:
            assert group_for_marker(companion).label in sentence, (
                f"{group.group_id}'s sentence does not name {companion}'s switch"
            )


def test_the_empty_command_carve_out_still_reaches_the_user():
    """RE-ORACLED AT R3, and this one changed SHAPE rather than field name.

    At R1 the carve-out was conditional: only a row whose aloneness came from an
    empty-command probe said "that do any work". R3's ratified template makes it
    UNCONDITIONAL -- every consequence line reads "that do real work" -- because the
    qualifier is true of every row and a conditional hedge is one more rule for the
    reader to hold.

    RE-ORACLED AGAIN AT R4: the two idle-only-alone markers (bash's and PowerShell's
    opaque rows) are now MEMBERS of one switch, so the carve-out reaches the user
    through that switch's sentence. The measured property is unchanged -- it is still
    the degenerate empty-command shape the qualifier exists for -- and it is still
    stated in the string the user actually reads."""
    dep = marker_dependencies()[a3_band.MARKER_OPAQUE_SOURCE_POWERSHELL]
    assert dep.alone_only_when_nothing_to_do is True, (
        "the PowerShell marker is no longer idle-only alone -- re-pick the marker "
        "this carve-out is pinned on rather than deleting the check"
    )
    assert group_for_marker(
        a3_band.MARKER_OPAQUE_SOURCE_POWERSHELL
    ).group_id == COMMAND_GROUP_ID
    sentence = _row(COMMAND_GROUP_ID)["consequence"]
    assert "do real work" in sentence, (
        "the empty-command carve-out is not disclosed on screen -- a reader would "
        f"take the sentence as unconditional: {sentence!r}"
    )


def test_an_independent_row_carries_no_dependency_sentence():
    for marker in (a3_band.MARKER_DELETE, a3_band.MARKER_CONFIG_EXEC_WRITE,
                   a3_band.MARKER_RESOLUTION_NOTES):
        assert _row_for_marker(marker)["consequence"] == ""


def test_the_locked_row_never_carries_a_dependency_sentence():
    """``failclosed`` has no switch, so a sentence about switching it off would be
    copy for a control that does not exist."""
    assert _row_for_marker(a3_band.MARKER_FAILCLOSED)["consequence"] == ""


def test_the_modal_gets_the_dependency_through_its_own_field_not_a_composed_string():
    """RE-ORACLED AT R3, and INVERTED on purpose -- record it as an intentional oracle
    change rather than a test chasing the code.

    R1 composed the generated sentence INTO ``what_you_lose`` so the modal inherited it
    without the frontend assembling anything. That was the right call while the modal
    had nowhere to put it. R3 gives it somewhere: its own field, its own box, rendered
    under the three sections. Keeping the composition as well would state one fact
    twice in one dialog, and two copies of a sentence are two sentences to drift.

    So the R1 requirement -- THE MODAL MUST GET IT, with no frontend copy assembly --
    is unchanged and still asserted; only the carrier moved."""
    dependent = 0
    for row in build_review_classes_payload(frozenset()):
        if not row["consequence"]:
            continue
        dependent += 1
        assert row["consequence"] not in row["what_you_lose"], (
            f"{row['group_id']} still composes the line into what_you_lose -- the "
            "modal would show it twice"
        )
    assert dependent, "no row generated a dependency sentence at all"


# The exact claims the shipped copy made, which the entirely-within rule does not
# deliver. A narrow regression tripwire, not a general truth-checker: these are the
# phrasings CQ caught, pinned so they cannot creep back in a later copy pass.
_FALSIFIED_CLAIMS = (
    "without a second opinion",
    "nothing reads them for you",
    "no longer reads them",
    "removes that reading",
    "the second opinion on every",
    "not reviewed -- you switched this off",
)


def test_no_registry_string_makes_an_unconditional_class_wide_claim():
    for group in review_class_groups():
        blob = " ".join(
            (group.description, group.dangers, group.what_you_lose)
        ).lower()
        for claim in _FALSIFIED_CLAIMS:
            assert claim not in blob, (
                f"{group.group_id} still claims {claim!r} -- switching a reason off "
                "stops review only for actions that carry NO reason left on"
            )


def test_the_tab_status_line_makes_no_unconditional_claim():
    """The same tripwire on the frontend string, because the row status was the
    most visible instance of the defect."""
    from pathlib import Path

    src = Path("js/components/settings-tabs/security-tab.js").read_text(
        encoding="utf-8").lower()
    for claim in _FALSIFIED_CLAIMS:
        assert claim not in src, f"security-tab.js still claims {claim!r}"


def test_every_toggleable_row_still_says_what_switching_it_off_does():
    """Honesty must not become vagueness: each switch still names the reason-level
    consequence in each of the three warning parts."""
    for group in review_class_groups():
        if not group.toggleable:
            continue
        for part in ("description", "dangers", "what_you_lose"):
            text = getattr(group, part)
            assert text.strip() and text.isascii(), f"{group.group_id}.{part}"


# ---------------------------------------------------------------------------
# 4 -- item 4: the file-effect row's copy is calibrated to what fires it
# ---------------------------------------------------------------------------

def test_incompletely_analyzed_copy_names_an_ordinary_command_as_a_trigger():
    """The row framed itself entirely around the July 2026 incident, but the marker
    fires on ``echo hello`` -- a verb with no file-effect mapping, i.e. the SAFEST
    possible case -- while ``cat file.txt``, which HyperRelay reads fully, trips
    FEWER markers. A user who meets the row on an everyday command and reads only
    incident copy learns the wrong model of their own settings.

    Pinned against the matrix rather than a hand list: the everyday shape really is
    in the evidence.

    RE-ORACLED AT R4 (measurement as oracle, ADR-022). The requirement -- BOTH cases
    named, ordinary first, because ordinary is the one the user will meet -- is
    unchanged. What changed is that the serious case may no longer be identified by
    the incident DATE. R1 and R3 both framed this row on readability, and the R4
    measurement falsified that framing outright: ``pwd`` is maximally readable and
    trips the marker, ``rm -rf`` is destructive and does not. The marker means "no
    file-effect map". So the serious case is named as what it is -- code that was
    never analyzed -- and requiring the old incident sentence here would be requiring
    the falsified frame back."""
    unmapped = [
        r for r in co_occurrence_matrix()
        if r.shape == "unmapped verb" and a3_band.MARKER_RESOLUTION_NOTES in r.markers
    ]
    assert unmapped, "the everyday unmapped-verb trigger left the corpus"

    group = group_for_marker(a3_band.MARKER_RESOLUTION_NOTES)
    blob = " ".join(
        (group.description, group.why_you_might, group.dangers)
    ).lower()
    assert any(w in blob for w in ("ordinary", "everyday", "routine", "common")), (
        "an ordinary command HyperRelay has no mapping for is the COMMON trigger "
        "and must be stated"
    )
    assert "never analyzed" in blob, (
        "the serious case -- code that was never analyzed at all -- is no longer "
        "named, so the row now reads as if only harmless commands land here"
    )


def test_the_exclusion_combination_is_not_left_unsaid():
    """A shell PARSE FAILURE trips resolution_notes + the shell's opaque row and NO
    spawn_argv (measured; it is in the matrix). So switching exactly those two things
    off excludes precisely the actions HyperRelay could not map. That is the user's
    right under this design -- but it must be SAID.

    RE-ORACLED AT R3: the requirement is that the combination is disclosed, and at R1
    that was implemented by repeating it on all three rows in the combination. The
    ratified register locks retire that -- one hedge per idea, stated once -- and put
    it on the row a reader arrives at already asking the question. Three copies of a
    caveat is how a caveat stops being read; what would be a real regression is the
    caveat vanishing, which is what this now guards.

    RE-ORACLED AGAIN AT R4, on two counts. The FRAMING moved from readability to file
    effects, because measurement falsified the readability frame. And the second half
    of the combination is now ONE switch rather than three, so the sentence names that
    switch -- asserted against the group's LIVE label rather than a quoted copy of it,
    or the two drift the next time either is touched."""
    group = group_for_marker(a3_band.MARKER_RESOLUTION_NOTES)
    command_group = next(
        g for g in review_class_groups() if g.group_id == COMMAND_GROUP_ID
    )
    blob = " ".join((group.description, group.dangers, group.what_you_lose))
    lowered = blob.lower()
    assert "no map" in lowered or "can't map" in lowered or "cannot map" in lowered, (
        "the unmapped-file-effect case is no longer named anywhere on this row"
    )
    assert "combined with" in lowered or "together with" in lowered, (
        "the row names the case but not the COMBINATION that excludes it -- a user "
        "reading one row would not learn which second switch does it"
    )
    assert command_group.label in blob, (
        "the second half of the combination is not identified by the label of the "
        "switch the user would actually have to find"
    )
