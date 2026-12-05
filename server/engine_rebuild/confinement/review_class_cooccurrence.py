"""review_class_cooccurrence.py -- which review classes an action belongs to AT THE
SAME TIME, measured rather than asserted (e2-s1 R1 item 1).

WHY THIS MODULE EXISTS. ``a3_overseer`` excludes an action from review only when
EVERY class it trips has been switched off (design sec-5 R-3, the entirely-within
rule). A per-class switch therefore does not, on its own, stop review of the actions
it names -- and the Advanced group's first copy said it did. Restating the copy as
"actions that belong only to this kind" is honest but unhelpful: it leaves the user
to guess which OTHER kinds their actions belong to. This module answers that
question from evidence, so ``review_class_registry`` can generate the answer into
the row's own copy instead of a human hand-declaring a dependency no test can check.

HOW IT ANSWERS. It runs the REAL resolver (``effects.resolve_effects``) and the REAL
band table (``a3_band.consult_markers``) over a small probe corpus, and reports, per
marker, which other markers came with it.

  * PURE + READ-ONLY. Every probe is a synthetic tool call against a synthetic
    working directory that is never created; resolution is pure (no I/O beyond
    ``Path.resolve``). Nothing here can influence a live decision -- it only reads
    the same tables the gate reads.

  * THE TOOL AXIS IS FREE, SO IT IS READ LIVE. Shell tools come from
    ``effects._SHELL_TOOLS`` and file tools from ``effects._FILE_TOOL_CLASSES``. A
    new FILE tool auto-joins the corpus with a plain-path probe; a new SHELL tool
    cannot be auto-shaped (a command string is not derivable), so it joins the
    corpus with no probes and reddens the coverage test -- which is exactly the
    moment a human owes it its command shapes.

  * THE SHAPE AXIS IS NOT FREE, SO IT IS ENUMERATED DELIBERATELY. ``resolve_effects``
    branches hard on the command's SHAPE, and covering only the obvious shape makes
    a derivation that is really an enumeration. Each shell tool therefore carries
    mapped verb / unmapped verb / unreadable / nothing-to-do, plus the bulk and
    script-write shapes that reach the remaining rows. Two of those shapes falsified
    the hypothesis this module was written to replace, and both are kept as probes:
    an EMPTY bash command trips ``opaque_source_bash`` and nothing else, and a
    ``file_write`` with no path trips ``resolution_notes`` and nothing else.

THE NOTHING-TO-DO CARVE-OUT. A shell invocation with an empty command supplies
nothing to run. It is the one shape that makes an opaque-source row appear alone, and
letting it decide the copy would delete an honest dependency note from a row that
needs one. It is therefore EXCLUDED from the dependency derivation and RECORDED
(``alone_only_when_nothing_to_do``), and when a row's aloneness comes only from it
the generated sentence says "that do any work" in the string the user reads. The
carve-out is disclosed on screen, not buried here.

WHAT "GUARANTEED" MEANS, PRECISELY. Companions are computed PER TOOL and then
unioned. A global intersection would collapse to nothing for ``spawn_argv`` -- bash
actions carry ``opaque_source_bash`` and PowerShell actions carry
``opaque_source_powershell``, so no single marker accompanies every command -- and
saying nothing would be weaker than the truth, which is "every command also counts as
unanalyzed code for whichever shell ran it". Where a companion IS present in every
observation regardless of tool (``always_companions``) the generated copy states it
as a fact; where it holds only per tool, the copy says "at least one of".

HONEST LIMIT, STATED BECAUSE IT BOUNDS EVERY CLAIM DOWNSTREAM: a corpus establishes
what the resolver DOES produce, never what it COULD produce. So a row is given a
dependency only when no probe reaches it alone, and any row a plain file tool can
reach alone gets no claim at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from server.engine_rebuild.confinement.a3_band import consult_markers
from server.engine_rebuild.confinement.effects import (
    _FILE_TOOL_CLASSES,
    _SHELL_TOOLS,
    resolve_effects,
)

__all__ = [
    "Probe",
    "MatrixRow",
    "MarkerDependency",
    "PROBE_WORKING_DIR",
    "probe_corpus",
    "co_occurrence_matrix",
    "marker_dependencies",
]

# Never created, never touched. ``resolve_effects`` only canonicalises paths, so a
# directory that does not exist resolves fine and keeps the probe hermetic.
PROBE_WORKING_DIR = "/hyperrelay-review-class-probe"


@dataclass(frozen=True)
class Probe:
    """One synthetic action. ``shape`` names the RESOLVER PATH it exercises, not the
    command text, because the path is what the derivation is sampling."""

    tool: str
    shape: str
    params: Mapping[str, object]
    no_work: bool = False          # supplies nothing to run (see the carve-out above)
    working_dir: str = PROBE_WORKING_DIR


@dataclass(frozen=True)
class MatrixRow:
    tool: str
    shape: str
    no_work: bool
    markers: tuple[str, ...]       # sorted, as the band table returned them


@dataclass(frozen=True)
class MarkerDependency:
    """What the matrix knows about one review class's company."""

    marker: str
    observations: int                          # working (non-no_work) probes tripping it
    alone_in_a_working_action: bool            # some working probe had it as sole marker
    alone_only_when_nothing_to_do: bool        # alone ONLY in a nothing-to-do probe
    guaranteed_companions: tuple[str, ...]     # union of the per-tool intersections
    always_companions: tuple[str, ...]         # present in EVERY working observation
    # WHICH EXECUTORS produced this marker, and EVERYTHING ever seen beside it. Both
    # are raw measurement, kept here rather than re-derived by the copy layer, and both
    # answer a question the companion sets deliberately cannot:
    #
    #   * ``observed_tools`` is how a sentence can say "Bash commands" instead of
    #     "actions like this" -- the marker's family, read off the evidence.
    #   * ``co_observed`` is the WIDE set (union, not intersection), so it is never a
    #     claim about any single action. Its only honest use is the NEGATIVE one:
    #     when every marker in it is switched off, nothing measured is left to send
    #     this family to review, which is the one condition under which "and they will
    #     run without review" is true rather than approximately true.
    observed_tools: tuple[str, ...] = ()
    co_observed: tuple[str, ...] = ()

    @property
    def stated_companions(self) -> tuple[str, ...]:
        """The companions the generated copy names: the strongest true set. An
        always-companion is a fact about every observed action of this kind; the
        per-tool union is a fact about each shell in turn."""
        return self.always_companions or self.guaranteed_companions

    @property
    def companions_are_universal(self) -> bool:
        """True -> "also count as X"; False -> "also count as at least one of X, Y"."""
        return bool(self.always_companions)

    @property
    def has_dependency(self) -> bool:
        """Whether this class has something to say about its company at all. A class
        no probe ever reached says nothing -- silence beats a claim with no evidence."""
        if self.observations <= 0:
            return False
        return bool(self.guaranteed_companions) or not self.alone_in_a_working_action


# --- the corpus ------------------------------------------------------------
#
# Shell shapes, in the order the resolver branches on them. The command text is
# deliberately dull: these probe the PARSER's paths, and a vivid command would only
# invite the reader to think the corpus is about particular commands.
_SHELL_SHAPES: dict[str, tuple[tuple[str, str, bool], ...]] = {
    # tool: ((shape, command, no_work), ...)
    "bash": (
        ("mapped verb", "cat probe.txt", False),
        # THE BAND-REACHING WITNESS (e2-s1 R4, ruling requirement 3), added because the
        # corpus had no shape that both sits STRICTLY INSIDE the command group and is
        # actually consulted. ``cat probe.txt`` sits inside it and classifies SAFE_AUTO
        # upstream -- a subset check would accept it while it witnessed nothing, since
        # it was never consulted with the group ON either. ``cp`` is a mapped verb that
        # does real work: same two markers, ASK_USER, so switching the group off
        # measurably changes what happens to it. It is also the shape that makes
        # "usually" true in the computed line rather than a hedge.
        ("mapped effectful verb", "cp a.txt b.txt", False),
        ("unmapped verb", "echo probe", False),
        ("unreadable command", "cat 'probe", False),      # parse failure: NO spawn_argv
        ("nothing to do", "", True),
        ("bulk read", "cat a.txt b.txt c.txt d.txt e.txt", False),
        ("bulk delete", "rm a.txt b.txt c.txt d.txt e.txt", False),
        ("script write", "touch probe.sh", False),
    ),
    "powershell": (
        ("mapped verb", "Remove-Item probe.txt", False),
        ("unmapped verb", "Write-Output probe", False),
        # PowerShell's lexer has no redirect grammar, so a dangling operator is the
        # shape it cannot read -- and unlike bash it still yields a spawn_argv.
        ("unreadable command", "Get-Content probe.txt >", False),
        ("nothing to do", "", True),
        ("bulk read", "Get-Content a.txt b.txt c.txt d.txt e.txt", False),
        ("bulk delete", "Remove-Item a.txt b.txt c.txt d.txt e.txt", False),
        ("script write", "Set-Content probe.ps1", False),
    ),
    # Python is never parsed: the branch returns before any shape can matter. The
    # four shapes are kept anyway, because "this tool's marker set is invariant
    # across every shape" is a finding, and only a varied corpus can show it.
    "repl": (
        ("mapped verb", "open('probe.txt').read()", False),
        ("unmapped verb", "print('probe')", False),
        ("unreadable command", "def (", False),
        ("nothing to do", "", True),
    ),
}

# File-tool shapes beyond the generated plain-path probe. These are the rows that
# reach a marker ALONE, which is what stops the derivation from over-claiming.
_FILE_EXTRA_SHAPES: tuple[Probe, ...] = (
    Probe("file_write", "script path", {"path": "probe.sh"}),
    Probe("file_write", "no path", {}),                    # resolution_notes, ALONE
    Probe("move_file", "move", {"path": "a.txt", "dest": "b.txt"}),
    Probe("move_file", "missing dest", {"path": "a.txt"}),
)


def probe_corpus() -> tuple[Probe, ...]:
    """The corpus, assembled at call time from the resolver's LIVE tool tables.

    Shell tools without hand-written shapes contribute nothing -- deliberately, so
    the coverage test reddens rather than a new executor silently sitting outside
    the evidence that generates user-facing copy."""
    probes: list[Probe] = []
    for tool in _SHELL_TOOLS:
        key = "code" if tool == "repl" else "command"
        for shape, command, no_work in _SHELL_SHAPES.get(tool, ()):
            probes.append(Probe(tool, shape, {key: command}, no_work))
    for tool in _FILE_TOOL_CLASSES:
        probes.append(Probe(tool, "plain path", {"path": "probe.txt"}))
    probes.extend(_FILE_EXTRA_SHAPES)
    return tuple(probes)


def co_occurrence_matrix() -> tuple[MatrixRow, ...]:
    """Run every probe through the real resolver and the real band table."""
    rows: list[MatrixRow] = []
    for probe in probe_corpus():
        effect_set = resolve_effects(probe.tool, dict(probe.params), probe.working_dir)
        rows.append(MatrixRow(
            tool=probe.tool,
            shape=probe.shape,
            no_work=probe.no_work,
            markers=tuple(sorted(consult_markers(effect_set))),
        ))
    return tuple(rows)


def marker_dependencies() -> dict[str, MarkerDependency]:
    """The per-class verdict the copy is generated from, keyed by marker.

    Only markers the matrix actually SAW get an entry. A class no probe reached --
    ``failclosed``, which needs an EffectSet the band table cannot read at all -- is
    absent, and callers read that as "no evidence, therefore no claim"."""
    rows = co_occurrence_matrix()
    working = [r for r in rows if not r.no_work]
    idle = [r for r in rows if r.no_work]
    seen = sorted({m for r in rows for m in r.markers})

    out: dict[str, MarkerDependency] = {}
    for marker in seen:
        mine = [r for r in working if marker in r.markers]
        alone_working = any(r.markers == (marker,) for r in mine)
        alone_idle = any(r.markers == (marker,) for r in idle if marker in r.markers)

        per_tool_union: set[str] = set()
        always: set[str] | None = None
        for tool in sorted({r.tool for r in mine}):
            observations = [set(r.markers) - {marker} for r in mine if r.tool == tool]
            common = set.intersection(*observations) if observations else set()
            if not common:
                # This tool can produce the marker with no fixed company, so there is
                # no per-tool guarantee to state for it -- and one un-guaranteed tool
                # withdraws the named claim entirely rather than reporting a
                # dependency that holds for some shells and not others.
                per_tool_union = set()
                break
            per_tool_union |= common
        for r in mine:
            others = set(r.markers) - {marker}
            always = others if always is None else (always & others)

        out[marker] = MarkerDependency(
            marker=marker,
            observations=len(mine),
            alone_in_a_working_action=alone_working,
            alone_only_when_nothing_to_do=(alone_idle and not alone_working),
            guaranteed_companions=tuple(sorted(per_tool_union)),
            always_companions=tuple(sorted((always or set()) & per_tool_union)),
            observed_tools=tuple(sorted({r.tool for r in mine})),
            co_observed=tuple(sorted(
                {m for r in mine for m in r.markers if m != marker}
            )),
        )
    return out
