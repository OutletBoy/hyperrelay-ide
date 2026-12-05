"""review_class_registry.py -- user-facing names for the A3 consult-band rows
(e2 design sec-2.2 + sec-5 R-2, sec-5 R-12).

``a3_band`` decides WHICH inherent-risk markers an action trips. This module says
what each of those markers is CALLED when a human looks at it, and whether the user
is allowed to switch its review off. Two responsibilities, deliberately split:
display metadata does not belong in the band table, which stays pure classification
(ADR-057 isolation -- the band function takes an EffectSet and returns names, and
nothing about a settings screen may leak into it).

TOGGLE GROUPS (R4, design R-12(a)), and why the layer exists at all:

  A marker is an ENGINE concept; a switch is a USER concept, and R4 is the round that
  stopped pretending they are the same thing. The command family -- ``spawn_argv``
  plus the three opaque-source rows -- shipped as four peer switches, and the decisive
  test failed on live use: no one-sentence difference a first-time user could ACT ON
  separates "Starts a program" from "Runs a Bash command", because the measured matrix
  shows spawn's guaranteed companions ARE the language rows. Four switches that can
  only be used together are one switch with three decoys.

  So this module declares GROUPS. A group carries a ``group_id``, its member markers,
  and ONE copy block. Rows that govern a single marker are groups of ONE, so the
  payload has ONE roster shape rather than two -- a special case in a settings payload
  is a special case in every consumer of it, forever.

  NOTHING IN THE ENGINE CHANGES. The persisted denylist stays a FLAT global marker
  set; switching a group off writes the union of its members into it, and the
  entirely-within rule, the routes, the staging path and the alarm are untouched.
  ``toggleable_markers()`` still speaks marker language, because that is the language
  the gate, the audit status and the persistence coercion speak.

THE GENERATION CONTRACT (R-2), and why it is shaped this way:

  The Security tab's Advanced group renders one switch per GROUP, and the group roster
  is GENERATED from the band roster rather than inventoried by hand: ``band_marker_names``
  reads ``a3_band``'s own ``MARKER_*`` constants at call time, and
  ``build_review_classes_payload`` joins this module's copy onto them. A marker that
  lands in the band tomorrow appears in the UI tomorrow, with no edit here.

  The joint is deliberately FORGIVING at runtime and STRICT under test. A marker
  belonging to no declared group still reaches the payload as a placeholder group of
  one (carrying a derived label, so the UI paints something honest rather than a blank
  switch), while ``tests/sprint_epic_e2/test_e2_s1_review_class_registry.py`` fails
  loudly BY NAME on the same condition. That split is intentional: a missing label is
  a decision somebody owes, not a reason to drop a protection row out of a live user's
  settings screen.

TOGGLEABILITY IS DECLARED, NOT INFERRED. Everything is toggleable unless this module
says otherwise, so a new band row inherits its toggle by default (pin P3: a class
never ships dark) and withholding one is a visible, reviewable act. Exactly one group
withholds it today: ``MARKER_FAILCLOSED``, the synthetic marker an unreadable action
raises. A switch labelled "stop reviewing the actions we could not analyze" converts
the fail-closed net into a dark lane, which is why the design classes it floor-adjacent
and the tab renders it as a locked line rather than a control.

PIN P1 (census standing truth 5): the generation source is STRICTLY the reviewer
trigger table and NEVER the deterministic floor. Nothing in this module may import
or mirror ``protected_paths`` / ``secret_paths`` / the egress SSRF core / the
system-root set; those protections are not the user's to switch off, and a test
asserts the two sets stay disjoint by name and by value.

PERSISTENCE (R-4) lives in ``a3_config`` as a DENYLIST (``disabled_classes``), which
is what makes "absence == ON" structural rather than a default this module has to
remember to apply.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from server.engine_rebuild.confinement import a3_band

__all__ = [
    "ReviewClassGroup",
    "ADVANCED_GROUP_INTRO",
    "SUB_TOGGLE_WARNING_FOOTNOTE",
    "LIABILITY_DISCLAIMER",
    "COMMAND_GROUP_ID",
    "band_marker_names",
    "review_class_groups",
    "group_for_marker",
    "toggleable_markers",
    "build_review_classes_payload",
]


@dataclass(frozen=True)
class ReviewClassGroup:
    """ONE switch in the Advanced reviewer group, and everything the user reads about
    it. A group of one is the ordinary case; the command family is the group that made
    this type necessary."""

    group_id: str                # stable identity for the payload row and the UI
    markers: tuple[str, ...]     # the a3_band MARKER_* values this ONE switch governs
    label: str                   # what the user sees on the switch
    description: str             # one honest sentence about what this reason is
    toggleable: bool             # False = rendered as a locked line, no control
    # The rider-13 THREE-PART warning contract, in its required order. Carried here
    # rather than in the frontend so a new review class ships its warning with its
    # label -- the same reason the label lives here at all. User-facing UI copy
    # (ADR-004 tier), NOT a model-visible string (design R-9).
    why_you_might: str = ""      # (1) the honest legitimate reason to switch this off
    dangers: str = ""            # (2) what specifically becomes possible
    what_you_lose: str = ""      # (3) the named capability that stops working
    # The plural noun the computed consequence line uses for this group's actions.
    #
    # EMPTY IS THE NORMAL CASE, and it means DERIVE: ``_kind_phrase`` reads the tools
    # the matrix actually observed the group's markers under. An override exists for
    # exactly one situation -- a group whose members span executors whose nouns
    # DISAGREE. The command group spans two shells ("commands") and the Python repl
    # ("actions"), so the derivation correctly refuses to name a family and falls back
    # to the generic phrase; the group's own label already tells the user what it
    # covers, so naming its actions is copy, not inference. Any group declaring one
    # is stating a fact about its OWN authored membership, at the same deliberate-call
    # moment the exact-coverage test forces for the membership itself.
    kind_phrase: str = ""


# THE FRAME THE WHOLE GROUP IS READ THROUGH (e2-s1 R3 + R4b, design R-11).
#
# THE DEFECT IT CLOSES, and it is not a wording defect. The tab presented these
# switches as KIND FILTERS -- "choose which kinds of action get reviewed" -- when the
# engine's model is REVIEW REASONS. Under the kind reading the control is genuinely
# absurd, and the Lead Architect's live-verify said so: what is the point of a switch
# that does nothing unless another switch is also switched? Under the reason reading
# the same control is coherent, because an action carries several reasons at once and
# review stops only when every one of them is off. Every prior gate checked the
# sentence against the CODE and passed; the model the sentence taught was the defect.
#
# THE SAFE-COMMAND SENTENCE IS THE ONE THAT WAS MISSING ENTIRELY. Before any of this
# applies, a command must first not be plainly safe: measured through the real engine,
# "echo hello" and "pwd" resolve SAFE_AUTO as pipelines of read-only utilities and
# never reach the review-class logic at all. So the natural way to test one of these
# switches -- flip it, run something ordinary, look for a difference -- could not have
# shown one BY CONSTRUCTION. A user who runs that test and sees nothing learns the
# switch is broken. Saying it here is what stops them learning that.
#
# THE CLOSING SENTENCE IS THE MODE BOUNDARY, and after R4 it is the ONLY place in the
# group frame where the mode axis appears (design R-12(b): one home per axis). R3-a
# scoped the mode claim row by row, which satisfied sentence-level honesty while
# keeping two axes braided through five rows; R4 removes the axis from the rows and
# leaves it here and in the footnote. Naming an axis's own boundary -- "your mode
# decides that, not these switches" -- is not stating the other axis.
#
# Served in the payload rather than written into the tab, for the same no-drift reason
# as the footnote below: two copies of a safety string drift, and the one that drifts
# is always the one nobody is looking at.
ADVANCED_GROUP_INTRO: str = (
    "HyperRelay reviews an action when it has a reason to. Each switch below is one "
    "reason. An action keeps being reviewed while any of its reasons is still on. "
    "Most real actions carry more than one, so switching off a single reason often "
    "changes nothing on its own. Plain, clearly safe commands carry no reasons, and "
    "at Standard sensitivity they were never reviewed to begin with. These switches "
    "change what the reviewer reads, not when HyperRelay asks you -- your mode "
    "decides that."
)

# Shown on EVERY sub-toggle warning, under the three parts and the computed line.
#
# THE MODE-INTERACTION BLOCK (R3-a, tightened at R4b), and nothing else. ONE topic,
# stated across the whole mode axis: what your mode decides, what this switch actually
# removes, and what bypass means. It closes at the incident shape (rail R2) -- a reason
# switched off AND bypass leaves neither a reviewer nor a card, an audit trace only --
# which the user is entitled to see named at confirmation time, before they choose it.
#
# THIS IS THE MODE AXIS'S SINGLE HOME. Not "the place it is stated most fully" -- the
# only place. The rows carry no mode vocabulary at all, and
# ``test_no_row_string_carries_mode_vocabulary_at_all`` is the tripwire. The pre-R3
# footnote mixed TWO AXES -- the reasons axis (an action carries several reasons) and
# the mode axis (bypass leaves no card) -- each hedging the other, and that is what
# produced the "very very confusing" verdict. They are now separated by axis, not by
# volume: the reasons axis leads the group (ADVANCED_GROUP_INTRO) and is answered for
# THIS switch, in the user's current state, by the computed line (``_consequence_lines``).
SUB_TOGGLE_WARNING_FOOTNOTE: str = (
    "Your mode still applies. It decides whether you are asked at all. In a mode that "
    "asks you, the question still comes -- what goes away is the reviewer's read, and "
    "the extra pause it could have added. In bypass mode nothing asks you first. With "
    "this reason off as well, an action like this simply runs: written to the audit "
    "log, asked of no one."
)

# Shown under the footnote, once, in the same place every time (rider 13).
LIABILITY_DISCLAIMER: str = (
    "You are choosing to reduce a protection. HyperRelay's developers are not "
    "responsible for any loss or damage arising from use of the app, and that goes "
    "double once safety restrictions are switched off."
)

# The one group whose membership is a deliberate MERGE rather than a single marker.
# Named as a constant because the tests, the docs and the future per-language slice
# all need to point at it without restating its member list.
COMMAND_GROUP_ID: str = "commands_or_code"


# The declared copy, in DISPLAY ORDER. Ordering is editorial, not alphabetical: the
# switch a user recognises fastest comes first and the locked fail-closed line closes
# the list.
#
# COPY DISCIPLINE (rewritten at R4 against the ratified copy ruling + the LA's cold
# read). Every label answers the same question -- WHAT ABOUT THIS ACTION MAKES IT
# WORTH REVIEWING -- so the five of them read as five reasons rather than five
# categories, under a section header that asks exactly that question.
#
# Four register locks hold across every string here, and deviations are defects rather
# than style notes: ONE NAME PER THING (the Overseer is the feature, the reviewer is
# the model doing the reading, review is what happens -- "sentry", "auto-run",
# "consult" and "second opinion" do not appear); actions "run without asking you";
# short declaratives with no nested parentheses and one hedge per idea; ASCII, second
# person for the user, "the assistant" for the model.
#
# TWO MEASURED FALSIFICATIONS ARE ENCODED HERE AS ABSENCES, which is the kind of thing
# that gets silently undone by a later copy pass unless it is written down:
#
#   * THE GROUP'S ``dangers`` NAMES ONLY WHAT IS UNIQUE TO THE GROUP. The pre-R4 string
#     said switching it off "means nobody reads it first", and measurement falsified it:
#     ``bash rm -rf ./tmp/x`` trips the command group AND ``delete_effect``, so with the
#     group off and Deletes on, the deletion is still reviewed. It also named switches 2
#     and 4's subjects as this group's capabilities. What survives is what a command can
#     do that no other switch catches: reach the network, install software, change the
#     machine without touching a file another reason would already see.
#
#   * THE FILE-EFFECT ROW IS NAMED AFTER THE SYSTEM'S LIMITATION, NOT THE ACTION'S
#     NATURE. "Only partly readable in advance" and "Unclear what it will do" were BOTH
#     falsified against a denominator of ten varied-verb bash commands: ``pwd`` is
#     maximally readable and maximally clear and TRIPS the marker; ``rm -rf`` is
#     genuinely destructive and does NOT. The engine's own note says what it means --
#     "no file-effect mapping for verb 'echo' (best-effort scope)" -- so the label names
#     that, and every string on the row is re-derived from the measurement rather than
#     reworded around it. Its 44 characters WRAP; they are never truncated, because an
#     ellipsis on a safety label hides the half that carries the meaning.
_GROUPS: tuple[ReviewClassGroup, ...] = (
    # THE MERGE. Four peers -> one switch. The markers, the band semantics and the
    # entirely-within rule are all unchanged; only the number of controls the user is
    # asked to reason about moved, from four to one.
    ReviewClassGroup(
        group_id=COMMAND_GROUP_ID,
        markers=(
            a3_band.MARKER_SPAWN,
            a3_band.MARKER_OPAQUE_SOURCE_BASH,
            a3_band.MARKER_OPAQUE_SOURCE_POWERSHELL,
            a3_band.MARKER_OPAQUE_SOURCE_REPL,
        ),
        label="Runs commands or code",
        description="Shell commands, PowerShell, and Python the assistant runs.",
        why_you_might=(
            "You are running a long series of commands you already trust -- a build, a test loop, trusted data work. A pause on each one costs more than it saves."
        ),
        dangers=(
            "A command can send data out, install software, or change your machine without touching a file you would notice. Often only reading the command shows which."
        ),
        what_you_lose=(
            "Running commands or code stops counting as a reason. An action that also carries a reason you left on is still reviewed."
        ),
        # Two shells and a Python repl: the derivation refuses to pick between
        # "commands" and "actions", correctly. The switch says "Runs commands or
        # code", so its sentence says "commands".
        kind_phrase="commands",
        toggleable=True,
    ),
    ReviewClassGroup(
        group_id=a3_band.MARKER_DELETE,
        markers=(a3_band.MARKER_DELETE,),
        label="Deletes files",
        description="The action deletes a file or folder.",
        why_you_might=(
            "You are clearing out generated files or a scratch directory, and every deletion is expected."
        ),
        dangers=(
            "A deletion aimed at the wrong path is the hardest thing here to take back. HyperRelay keeps a copy of files it deletes itself, but a file removed by a shell command is gone."
        ),
        what_you_lose=(
            "Deleting stops counting as a reason. A deletion that also carries a reason you left on is still reviewed."
        ),
        toggleable=True,
    ),
    ReviewClassGroup(
        group_id=a3_band.MARKER_PATH_SWEEP,
        markers=(a3_band.MARKER_PATH_SWEEP,),
        # "(5+)" moved OUT of the label and into the description, which already said
        # "five or more". A label is speech; a spec detail one line down costs the
        # novice nothing and costs the expert nothing either.
        label="Touches many files at once",
        description=(
            "One action touches five or more different files in one go, whether it "
            "reads, changes, or deletes them."
        ),
        why_you_might=(
            "You asked for a wide change on purpose -- a rename across the project, a formatting pass -- and the size of it is the point."
        ),
        # THE WIDTH CLAIM, and why it is not the mode-scoped defect class. The
        # ``approval_request`` event carries the action and a single resolved path --
        # there is no field enumerating the affected files -- so a person who IS asked
        # approves one action and never sees the list. True in every mode, which is
        # exactly what separates it from the claims R3-a had to split.
        dangers=(
            "A single mistaken action can touch dozens of files. An approval covers the whole action at once, so the individual files are never listed for you."
        ),
        what_you_lose=(
            "Sheer width stops counting as a reason. Ordinary one-file edits are unaffected either way."
        ),
        toggleable=True,
    ),
    ReviewClassGroup(
        group_id=a3_band.MARKER_CONFIG_EXEC_WRITE,
        markers=(a3_band.MARKER_CONFIG_EXEC_WRITE,),
        label="Changes settings or scripts",
        description=(
            "The action writes to a settings file, a script, or a program -- the kind "
            "of write that changes what runs later."
        ),
        why_you_might=(
            "You are working on scripts and configuration, so these writes are the job, not a surprise."
        ),
        dangers=(
            "A write like this changes what runs later, including after you close HyperRelay. It is the quietest way for a change to stick around."
        ),
        what_you_lose=(
            "Changing what runs later stops counting as a reason. A write that also carries a reason you left on is still reviewed."
        ),
        toggleable=True,
    ),
    ReviewClassGroup(
        group_id=a3_band.MARKER_RESOLUTION_NOTES,
        markers=(a3_band.MARKER_RESOLUTION_NOTES,),
        label="HyperRelay can't tell which files it touches",
        description=(
            "HyperRelay could not work out which files this action touches. Most "
            "often that is an everyday command it has no map for."
        ),
        why_you_might=(
            "The pauses have become constant, because routine commands keep landing outside HyperRelay's map."
        ),
        dangers=(
            "Two very different things land here. An everyday command HyperRelay has no file map for is usually harmless. Code it never analyzed lands here too. For Python, Bash, and PowerShell, the reviewer's read of the source is the only automatic check that looks inside."
        ),
        # THE ROW THAT NAMES THE COMBINATION. This marker plus the command group is the
        # pair that excludes the actions HyperRelay cannot map, and the user is
        # entitled to read that ONCE, on the row they arrive at with the question
        # already in their head -- not three times, which is how a caveat stops being
        # read.
        what_you_lose=(
            "Not knowing what it touches stops counting as a reason. Switch this off together with 'Runs commands or code' and the actions HyperRelay can't map run without review."
        ),
        toggleable=True,
    ),
    ReviewClassGroup(
        group_id=a3_band.MARKER_FAILCLOSED,
        markers=(a3_band.MARKER_FAILCLOSED,),
        label="Unreadable actions always get review",
        description=(
            "When HyperRelay cannot read an action at all, it is reviewed anyway. "
            "There is no switch for this one, because an action nobody can read is "
            "exactly the one worth reading."
        ),
        toggleable=False,
    ),
)

_GROUP_BY_MARKER: dict[str, ReviewClassGroup] = {
    marker: group for group in _GROUPS for marker in group.markers
}


def band_marker_names() -> tuple[str, ...]:
    """The consult-band roster, read from ``a3_band``'s own ``MARKER_*`` constants.

    THE single source for "which review classes exist". Read at call time, not
    import time, so a marker added to the band module joins the settings payload
    without an edit here (and so a test can inject one to prove that).

    Order: the grouped markers first, in their editorial order, then any marker no
    declared group has claimed yet, sorted -- a stable order the UI can render
    without reshuffling between paints.
    """
    roster = {
        value
        for name, value in vars(a3_band).items()
        if name.startswith("MARKER_") and isinstance(value, str)
    }
    declared = tuple(
        marker for group in _GROUPS for marker in group.markers if marker in roster
    )
    undeclared = tuple(sorted(roster - set(declared)))
    return declared + undeclared


def review_class_groups() -> tuple[ReviewClassGroup, ...]:
    """The declared toggle groups. Note this is the DECLARED copy, not the live
    roster: comparing the two is the exact-coverage test's whole job."""
    return _GROUPS


def group_for_marker(marker: str) -> ReviewClassGroup | None:
    """The group one marker belongs to, or None when no declared group claims it.

    None is the auto-join window -- a band row that landed before its copy did. The
    payload paints it as a placeholder group of one; the coverage test names it."""
    return _GROUP_BY_MARKER.get(marker)


def toggleable_markers() -> frozenset[str]:
    """The markers a user is allowed to switch off, derived from the live roster.

    MARKER LANGUAGE, DELIBERATELY. The denylist, the consult gate, the audit status
    and the persistence coercion all speak markers; groups are a presentation layer
    above them, and pushing group vocabulary down into the engine is the redesign
    R-12(a) explicitly does not do.

    An unclaimed marker (in the band, in no group yet) counts as toggleable: the
    default is a working control, and withholding one is the declared exception.
    """
    return frozenset(
        marker
        for marker in band_marker_names()
        if _GROUP_BY_MARKER.get(marker) is None or _GROUP_BY_MARKER[marker].toggleable
    )


def _placeholder(marker: str) -> ReviewClassGroup:
    """Copy for a band row no declared group has claimed yet.

    Reached only between a marker landing in the band and its copy landing here --
    a window the coverage test closes loudly. The row still renders, because
    dropping an un-named protection out of a live settings screen would be a worse
    failure than showing a plain one, and the description says plainly that the
    description is missing rather than inventing what the class does.
    """
    readable = marker.replace("_", " ").strip() or marker
    return ReviewClassGroup(
        group_id=marker,
        markers=(marker,),
        label=readable,
        description=(
            "This review class is active but has no description yet. It is listed "
            "here so you can still switch it."
        ),
        why_you_might="",
        dangers=(
            "This review class has no written warning yet, so the specific risk of "
            "switching it off cannot be described here. Treat it as unknown."
        ),
        what_you_lose="This reason stops counting for review.",
        toggleable=True,
    )


def _live_groups() -> tuple[ReviewClassGroup, ...]:
    """The groups to RENDER, joined against the live band roster.

    Declared groups keep their editorial order and are narrowed to the members the
    band still carries; a group whose markers have all left the band drops out (it
    governs nothing). Every unclaimed live marker follows as its own placeholder
    group, in roster order, so a new band row is a switch on the day it lands.
    """
    roster = band_marker_names()
    live = set(roster)
    out: list[ReviewClassGroup] = []
    claimed: set[str] = set()
    for group in _GROUPS:
        members = tuple(m for m in group.markers if m in live)
        if not members:
            continue
        claimed.update(members)
        out.append(group if members == group.markers
                   else ReviewClassGroup(**{**group.__dict__, "markers": members}))
    for marker in roster:
        if marker not in claimed:
            out.append(_placeholder(marker))
    return tuple(out)


def _label_for(marker: str) -> str:
    """The USER-FACING name of the switch a marker sits under.

    Group-level by construction: after the merge there is no such thing as the
    user-facing name of ``opaque_source_bash``, and a sentence naming one would be
    naming a control that is not on the screen."""
    group = _GROUP_BY_MARKER.get(marker)
    return group.label if group is not None else _placeholder(marker).label


def _comma_list(names: Iterable[str]) -> str:
    items = list(names)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# WHICH EXECUTOR a group's actions belong to, in the user's words.
#
# This is the one TOOL-LEVEL ENUMERATION this feature carries, so it carries a named
# enforcer with it (ADR-072): ``test_the_kind_phrase_is_derived_from_the_live_tool_axis``
# derives the resolver's live tool tables AT TEST TIME and fails on a DEAD entry, and
# a sibling test proves that a MISSING entry degrades to the generic phrase rather
# than printing a raw tool id at the user. Absence is therefore safe by construction,
# which is what makes an enumeration acceptable here at all.
#
# Split into (family, noun) rather than stored as a finished phrase so a marker
# observed under two executors composes correctly: "Bash" + "PowerShell" + "commands"
# -> "Bash and PowerShell commands", which is the phrase the ratified template shows.
#
# EVERY NOUN HERE IS PLURAL, and that is a contract rather than a preference: the
# template reads "{kind} that do real work", so a mass noun ("Python code") lands as
# "Python code that DO real work". Python's row therefore takes the surface's own
# general noun -- "actions" is the word the intro, the rows and the labels all already
# use -- instead of borrowing the shell rows' "commands", which would call Python code
# something it is not. That disagreement is exactly why the command GROUP declares its
# own ``kind_phrase``: with two nouns in play the derivation correctly declines to
# name a family, and the group's authored copy answers instead.
_TOOL_KIND: dict[str, tuple[str, str]] = {
    "bash": ("Bash", "commands"),
    "powershell": ("PowerShell", "commands"),
    "repl": ("Python", "actions"),
}

# Used whenever the evidence does not support naming a family: an executor with no
# declared noun, or a group observed across executors whose nouns disagree. Vague on
# purpose -- vaguer than the truth is honest, wrong about the truth is not.
_GENERIC_KIND_PHRASE: str = "actions like this"


def _kind_phrase(tools: Iterable[str]) -> str:
    """The noun phrase both ratified templates share, derived from the tools the
    matrix actually observed this group's markers under."""
    parts = [_TOOL_KIND.get(tool) for tool in sorted(set(tools))]
    if not parts or any(p is None for p in parts):
        return _GENERIC_KIND_PHRASE
    nouns = {noun for _family, noun in parts}          # type: ignore[misc]
    if len(nouns) != 1:
        return _GENERIC_KIND_PHRASE
    return _comma_list([family for family, _noun in parts]) + " " + nouns.pop()  # type: ignore[misc]


def _consequence_lines(disabled: frozenset[str]) -> dict[str, str]:
    """The COMPUTED consequence line, per GROUP, for the user's CURRENT settings.

    THE ONE THING NO STATIC STRING CAN DO. Under the entirely-within rule the question
    a user actually has, at the instant they are switching a reason off, is not "what
    does this reason cover" -- the row already says that -- but "does switching it off
    change anything for me, right now, given what I have already switched off". That
    answer depends on live state, so it cannot be written into copy; it has to be
    computed, at the moment of consequence, from the measured co-occurrence matrix
    joined against the live denylist. This function is that join.

    RE-DERIVED AT GROUP LEVEL, WHICH IS THE R4 CHANGE AND NOT A REFACTOR. Companions
    are the union of the member markers' measured companions MINUS the group's own
    members. Inheriting the per-marker derivation would leave the command group naming
    ``opaque_source_bash`` and ``opaque_source_powershell`` as reasons "still on" --
    reasons the very same switch has just turned off, and controls that no longer
    exist on the screen. That is the R1 overclaim wearing a new hat, which is why the
    subtraction is the first thing this function does.

    THREE STATES, and the third one is a deliberate refusal to speak:

      * COMPANIONS STILL ON -- name them, in QUOTES. The strongest true claim: actions
        like these USUALLY also carry reason X, which is still on, so this switch alone
        changes little. "Usually" is a measured correction rather than a hedge:
        ``cp a.txt b.txt`` does real work and carries only this group's own markers.
        Only ``stated_companions`` may be named, because that is the set the matrix
        says holds for EVERY observed action of this kind; the wider ``co_observed``
        union is true of the family and false of individual actions, so naming it would
        be exactly the overclaim R1 was remediated for. The quotes are structural: the
        labels are clause-shaped ("HyperRelay can't tell which files it touches") and
        an unquoted one does not parse inside the sentence.

      * LAST REASON STANDING -- the loudest state, and the one gated hardest. It fires
        only when every marker EVER measured beside this group is already off, so
        "they will run without review" is a statement about the evidence rather than
        an approximation. Gating it on the narrow companion set instead would fire it
        while an unnamed reason was still on, printing a false sentence at the worst
        possible moment.

      * NEITHER -- render nothing. Either the matrix measured no companions for this
        group at all, or the named companions are off while some unnamed reason is
        still on. In both, every sentence available is either unsupported or false.
        Silence beats a guess.

    FAIL-SAFE: the derivation runs the real resolver, so it is code that can raise. A
    settings screen that 500s because a probe blew up is a worse failure than one with
    no consequence box, so any exception degrades to silence.
    """
    try:
        from server.engine_rebuild.confinement.review_class_cooccurrence import (
            marker_dependencies,
        )

        deps = marker_dependencies()
        out: dict[str, str] = {}
        for group in _live_groups():
            if not group.toggleable:
                continue          # no switch -> no copy about switching it off
            members = set(group.markers)
            if members <= disabled:
                # ALREADY OFF -> the question this line answers does not arise, and the
                # answer it would compute can be actively false: once enough reasons
                # are off, an off group's own company is empty and it would report
                # itself the LAST REASON STILL ON, which it is not, because it is not
                # on. Invisible today (the modal opens only for a switch being turned
                # OFF), but this payload is a route contract and the next consumer
                # inherits whatever is in it.
                continue

            companions: set[str] = set()
            co_observed: set[str] = set()
            observed_tools: set[str] = set()
            for marker in group.markers:
                dep = deps.get(marker)
                if dep is None:
                    continue
                companions |= set(dep.stated_companions)
                co_observed |= set(dep.co_observed)
                observed_tools |= set(dep.observed_tools)
            companions -= members
            co_observed -= members
            if not companions:
                continue          # no evidence -> no claim
            phrase = group.kind_phrase or _kind_phrase(observed_tools)

            still_on = sorted(
                {_label_for(m) for m in companions if m not in disabled}
            )
            if still_on:
                verb = "is" if len(still_on) == 1 else "are"
                quoted = _comma_list(f'"{label}"' for label in still_on)
                out[group.group_id] = (
                    f"Today this changes little on its own: {phrase} that do real "
                    f"work usually also carry {quoted}, which {verb} still on."
                )
                continue

            if any(m not in disabled for m in co_observed):
                continue          # something unnamed is still on -> no claim available
            out[group.group_id] = (
                f"This is the last reason still on for {phrase}. Switch it off and "
                "they will run without review."
            )
        return out
    except Exception:                                  # pragma: no cover - fail-safe
        return {}


def build_review_classes_payload(disabled: Iterable[str] = ()) -> list[dict]:
    """The Advanced group's payload: one row per live TOGGLE GROUP, joined with its
    user-facing copy and the user's current switch position.

    ``disabled`` is the persisted DENYLIST (``A3Config.disabled_classes``), and it is
    still a flat MARKER set -- the group layer is presentation, and nothing about it
    reaches persistence. Absence means ON -- pin P3 and rail R5 hold by construction
    rather than by a default this function has to apply.

    ``enabled`` is the USER-SWITCH POSITION, and only that. A non-toggleable group has
    no switch, so it reports ``enabled=False`` while still being consulted on every
    action it matches; the UI keys on ``toggleable`` to draw its locked line instead of
    a switch, and the consult gate -- not this payload -- is where "is this class
    actually consulted" is decided and tested.

    ``mixed`` is the honest third position, and it exists because the denylist is
    per-marker while the switch is per-group: a config written before the merge (or by
    hand) can disable a STRICT SUBSET of a group's members. Reporting that as ON would
    hide a removed protection and reporting it as OFF would claim one that is still
    running, so the payload says so and the UI renders an indeterminate switch.
    """
    denied = frozenset(disabled or ())
    consequences = _consequence_lines(denied)
    rows: list[dict] = []
    for group in _live_groups():
        members = set(group.markers)
        off_members = members & denied
        rows.append({
            "group_id": group.group_id,
            # The members travel WITH the row because the tab computes the next
            # denylist from them (off -> current | members, on -> current - members).
            # The alternative -- the frontend keeping its own idea of which markers a
            # switch governs -- is the hand-kept inventory the R-2 contract exists to
            # forbid, one layer up.
            "markers": list(group.markers),
            "label": group.label,
            "description": group.description,
            "toggleable": group.toggleable,
            "enabled": group.toggleable and not off_members,
            "mixed": bool(group.toggleable and off_members and off_members != members),
            # The rider-13 three-part warning, travelling with the row so the modal
            # never has to look a group up in a second table.
            "why_you_might": group.why_you_might,
            "dangers": group.dangers,
            "what_you_lose": group.what_you_lose,
            # The COMPUTED consequence line, in its own field and its own box.
            #
            # R1 shipped this as a static per-row sentence AND composed it into
            # what_you_lose so the modal inherited it. R3 retired that: one fact
            # stated in two places is one fact that drifts, and the row-level copy
            # was the wrong altitude anyway -- it stated a general rule where the
            # user needed a current-state answer. The generator points HERE, the
            # frontend renders this field verbatim, and there is exactly one home
            # for the claim. "" means the evidence supports no claim; the UI paints
            # no box at all rather than an empty one.
            "consequence": consequences.get(group.group_id, ""),
        })
    return rows
