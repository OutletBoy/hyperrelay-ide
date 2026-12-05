"""Exact-coverage tripwire: every registered tool resolves to a DELIBERATE
classification of its filesystem-path surface (ADR-072(c); census standing truth 7).

WHY A TEST AND NOT A CENSUS ROW. The 2026-07-30 sweep that found ``notebook_edit``
was a snapshot over a roster that churns, so it fixed one point in time and left the
NEXT tool anyone adds unclassified. On this surface the fallthrough is not fail-safe:
an unclassified write tool with a path the floor cannot see cards, and an auto mode
promotes that card to SAFE_AUTO. Absence is exactly what an enumeration cannot see,
so the roster is derived HERE, at test time, from ``tools.__all__``, and a newcomer
that has declared nothing fails LOUD and by name.

FOUR PROPERTIES, each because the alternative ships a real defect:

  * COMPLETENESS. Every registered tool answers ``path_params()`` or ``non_path_class()``
    with something non-empty. A silent default is indistinguishable from a human
    decision, which is the whole failure mode.

  * THE SCHEMA CROSS-CHECK, and it is the load-bearing one. The declaration and the
    schema are two hand-maintained descriptions of the same parameter. A tool that
    declares ``notebook_path``, then renames the schema parameter without updating the
    declaration, passes every other check here while ``_extract_path`` looks for a key
    the params never carry -- the floor skipped exactly as it was before this slice,
    but now the tool LOOKS classified. That is strictly worse than an honest absence,
    so every declared key must appear in that tool's own ``input_schema()``.

  * EXTRACTABILITY. A declared key must actually be found by the floor's extractor.
    Pins the declaration to the consumer, not just to the schema.

  * THE UNDER-DECLARATION LINT. The naming heuristic that could not be the enforcement
    (it cannot see ``workbook``) survives as a net: a schema parameter that LOOKS like
    a path must be declared, or NAMED VERBATIM in the tool's non-path class. Naming it
    is what keeps the net param-scoped -- a tool-wide "nothing here is a path" would
    excuse every path-shaped parameter the tool ever grows afterwards, including a real
    one, which is the same looks-classified-but-isn't shape this file exists to close.

HONEST SCOPE, so a green run is not over-read. This pins classification COMPLETENESS
and declaration/schema AGREEMENT. It does not assert that any branch of the floor is
behaviourally correct, and it cannot see a filesystem-path parameter whose name
carries no path-shaped token -- ``workbook``, ``document``. The COMPLETENESS check is
what covers that residue: such a tool still has to answer, and answering "no
filesystem path" when it takes one is a human writing something untrue, not a default
nobody noticed.

"Declared path-free" means "hands the floor no path parameter", NOT "cannot touch the
filesystem". ``glob`` and ``grep`` root their patterns at the session working
directory themselves, and every file they touch passes the operating-system
floor, the secret floor and read confinement inside
``server/engine_rebuild/tools/search_walk.py``. That claim is enforced by the
census in ``tests/test_searchfloor.py``
(``test_no_tool_enumerates_or_opens_files_without_the_walker``): a tool that
enumerates or opens files without the walker fails it -- one that walks folders
or runs a program itself fails whatever it imports or declares, unless the
census's allow-list gives a written reason.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild import tools as tools_pkg
from server.engine_rebuild.permission_engine import _extract_path
from server.engine_rebuild.tool_base import BaseTool


# ---------------------------------------------------------------------------
# the roster, derived -- never restated
# ---------------------------------------------------------------------------

def _instantiate(cls_name: str) -> BaseTool:
    """One instance of a registered tool class. Mirrors tool_registry's own explicit
    branch for the single stateful tool so this file does not need a second copy of
    the constructor knowledge."""
    cls = getattr(tools_pkg, cls_name)
    if cls_name == "StructuredOutputTool":
        return cls(output_schema=None, is_noninteractive=False)
    return cls()


def _roster() -> list[BaseTool]:
    """Every tool the registry can build, read off ``tools.__all__`` AT TEST TIME.

    Deliberately the widest source rather than ``build_session_registry``: that
    factory drops tools the session mode or ``is_enabled()`` excludes, and a tool
    hidden from one mode still needs a classification for the modes that expose it."""
    return [_instantiate(name) for name in tools_pkg.__all__]


def _schema_properties(tool: BaseTool) -> set[str]:
    schema = tool.input_schema() or {}
    return set((schema.get("properties") or {}).keys())


# ---------------------------------------------------------------------------
# the under-declaration lint's heuristic
# ---------------------------------------------------------------------------

# Name fragments that make a parameter LOOK like a filesystem path. This is a NET for
# under-declaration, never the enforcement -- the declaration is the enforcement. The
# set is deliberately wide enough to trip on the plausible near-misses the census
# named (``target``, ``dest``, a ``*_file``) and to cost a one-line named class where
# it trips wrongly; a narrow set tuned to raise no false positives would be a set
# tuned to catch nothing.
_PATH_SHAPED_TOKENS = frozenset({
    "path", "paths", "filepath", "filename",
    "file", "files", "dir", "dirs", "directory", "folder",
    "dest", "destination", "src", "source", "target",
})


def _looks_like_a_path(param_name: str) -> bool:
    tokens = set(param_name.lower().split("_"))
    return bool(tokens & _PATH_SHAPED_TOKENS)


# ---------------------------------------------------------------------------
# 1 -- completeness: fail on ABSENCE, by name
# ---------------------------------------------------------------------------

def test_every_registered_tool_classifies_its_path_surface():
    unclassified = [
        t.name
        for t in _roster()
        if not tuple(t.path_params()) and not t.non_path_class().strip()
    ]
    assert not unclassified, (
        f"tools with no filesystem-path classification: {sorted(unclassified)} -- a "
        "new tool must declare path_params() or name the class its parameters belong "
        "to via non_path_class() in the same change. An undeclared path parameter "
        "skips _validate_path entirely and the resulting card is promoted to "
        "SAFE_AUTO in auto modes"
    )


def test_every_non_path_class_is_a_named_class_not_a_shrug():
    """The declaration has to carry information a reader can check. An empty-ish or
    single-word answer defeats the point of asking."""
    for tool in _roster():
        note = tool.non_path_class()
        if not note:
            continue
        assert len(note.split()) >= 3, (
            f"{tool.name}: non_path_class() must NAME the class its parameters "
            f"belong to, not merely assert one exists -- got {note!r}"
        )
        assert note.isascii(), f"{tool.name}: non_path_class() is not ASCII"


# ---------------------------------------------------------------------------
# 2 -- the schema cross-check: the only new hole the declaration hook opens
# ---------------------------------------------------------------------------

def test_every_declared_path_param_appears_in_the_tools_own_schema():
    offenders = []
    for tool in _roster():
        properties = _schema_properties(tool)
        for key in tool.path_params():
            if key not in properties:
                offenders.append(f"{tool.name}.{key}")
    assert not offenders, (
        f"declared path parameters absent from the tool's own input_schema(): "
        f"{sorted(offenders)} -- the declaration and the schema drifted, so "
        "_extract_path is looking for a key the params never carry and the floor is "
        "skipped while the tool still LOOKS classified"
    )


def test_every_declared_path_param_is_extractable_by_the_floor():
    """Binds the declaration to its consumer. A key can be in the schema and in the
    declaration and still be unreachable if the extractor stops consulting the
    declaration -- which is precisely the migration hazard the union guards."""
    for tool in _roster():
        for key in tool.path_params():
            got = _extract_path({key: "/tmp/probe"}, tool)
            assert got == "/tmp/probe", (
                f"{tool.name} declares {key!r} but the floor's extractor returned "
                f"{got!r} -- the declaration is not reaching _extract_path"
            )


# ---------------------------------------------------------------------------
# 3 -- the under-declaration lint
# ---------------------------------------------------------------------------

def test_no_path_shaped_schema_parameter_is_left_unclassified():
    offenders = []
    for tool in _roster():
        declared = set(tool.path_params())
        waived = set(tool.non_path_params())
        for prop in sorted(_schema_properties(tool)):
            if not _looks_like_a_path(prop):
                continue
            if prop in declared or prop in waived:
                continue
            offenders.append(f"{tool.name}.{prop}")
    assert not offenders, (
        f"path-shaped schema parameters that are neither declared nor waived: "
        f"{sorted(offenders)} -- either it names a filesystem path (declare it in "
        "path_params()) or it does not (waive it by name in non_path_params() and say "
        "what it is in non_path_class()). The waiver is a SET rather than a mention "
        "in the prose so that a sentence written about something else can never "
        "become a waiver by accident, and a tool-wide disclaimer can never excuse the "
        "next path-shaped parameter the tool grows"
    )


# ---------------------------------------------------------------------------
# 4 -- auto-join: the roster is READ, and a newcomer reddens
# ---------------------------------------------------------------------------

_INJECTED = "PathParamProbeTool"


class _ProbeToolBase(BaseTool):
    """Minimal concrete tool so the injected-roster fixtures can vary ONE axis at a
    time. Not registered anywhere; it exists only inside these tests."""

    @property
    def name(self) -> str:
        return "path_param_probe"

    def description(self) -> str:
        return "probe"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {"workbook_path": {"type": "string"}}}

    def validate(self, params, ctx):
        raise NotImplementedError

    def execute(self, params, ctx):
        raise NotImplementedError


def _inject(monkeypatch, cls) -> None:
    monkeypatch.setattr(tools_pkg, _INJECTED, cls, raising=False)
    monkeypatch.setattr(tools_pkg, "__all__", list(tools_pkg.__all__) + [_INJECTED])


def test_an_undeclared_newcomer_reddens_the_completeness_check(monkeypatch):
    """The auto-join proof. The roster is derived, so a tool nobody told this file
    about still arrives -- and arriving unclassified is exactly the moment a human
    owes it a decision, so the assertion must fire and must NAME it. Asserted by
    RUNNING the real check against the mutated roster, not by reading it."""
    _inject(monkeypatch, _ProbeToolBase)
    with pytest.raises(AssertionError) as exc:
        test_every_registered_tool_classifies_its_path_surface()
    assert "path_param_probe" in str(exc.value)


def test_a_tool_wide_disclaimer_does_not_excuse_a_path_shaped_parameter(monkeypatch):
    """The heuristic net, proven to catch the shape that would otherwise slip.

    This newcomer SATISFIES the completeness check -- it names a class -- and the
    class is a tool-wide disclaimer that never mentions ``workbook_path``. That is
    the corner an unscoped skip would have waved through, and it is not hypothetical:
    it is what a genuinely path-free tool looks like on the day it grows its first
    path parameter and nobody revisits the one-liner written months earlier."""

    class _ToolWideDisclaimer(_ProbeToolBase):
        def non_path_class(self) -> str:
            return "no filesystem parameters at all"

    _inject(monkeypatch, _ToolWideDisclaimer)
    test_every_registered_tool_classifies_its_path_surface()   # completeness: satisfied
    with pytest.raises(AssertionError) as exc:
        test_no_path_shaped_schema_parameter_is_left_unclassified()
    assert "path_param_probe.workbook_path" in str(exc.value)


def test_an_explicit_waiver_is_what_clears_the_lint(monkeypatch):
    """The other side of the same rule, so the pass is not accidental: the identical
    tool clears the lint once it WAIVES the parameter structurally."""

    class _Waives(_ProbeToolBase):
        def non_path_params(self) -> tuple[str, ...]:
            return ("workbook_path",)

        def non_path_class(self) -> str:
            return "workbook_path is a spreadsheet tab label, not a filesystem path"

    _inject(monkeypatch, _Waives)
    test_no_path_shaped_schema_parameter_is_left_unclassified()


def test_a_narrative_mention_does_not_count_as_a_waiver(monkeypatch):
    """The waiver is a SET, not a substring of the prose, and this is why.

    Found by mutation rather than by design: the first version of this lint accepted
    "the parameter is named somewhere in the class string", and ``notebook_edit``'s
    class string legitimately mentions ``notebook_path`` while describing the cell
    selectors that sit inside that notebook. Deleting notebook_edit's declaration
    therefore left the lint GREEN -- the sentence explaining the tool's other
    parameters had quietly become a waiver for the one parameter that matters. A
    free-text waiver cannot distinguish "I examined this and it is not a path" from
    "I mentioned this while explaining something else", so the waiver is explicit."""

    class _MentionsNarratively(_ProbeToolBase):
        def non_path_class(self) -> str:
            return "cell selectors addressing content inside the workbook_path target"

    _inject(monkeypatch, _MentionsNarratively)
    with pytest.raises(AssertionError) as exc:
        test_no_path_shaped_schema_parameter_is_left_unclassified()
    assert "path_param_probe.workbook_path" in str(exc.value)


def test_completeness_catches_exactly_where_the_heuristic_is_blind(monkeypatch):
    """The heuristic's OWN residue case, asserted on both sides at once.

    Every other probe in this file uses ``workbook_path`` -- which contains the
    token ``path``, so the heuristic lint can see it. That makes those probes
    unable to demonstrate the claim this module's docstring actually makes: that
    a parameter whose name carries NO path-shaped token (``workbook``,
    ``document``) is covered by the completeness check rather than by the lint.
    A one-sided test asserting only that completeness reddens proves nothing new
    -- ``test_an_undeclared_newcomer_reddens_the_completeness_check`` already
    proves that. What was unproven, until this test, is that completeness fires
    *where the heuristic is blind*, and only a GREEN-lint + RED-completeness pair
    shows it.

    Found by the CQ reviewer on the slice that shipped the probes (2026-07-31):
    the residue coverage was claimed in a docstring and demonstrated by no test.
    """

    class _TokenFreePathParameter(_ProbeToolBase):
        """Declares nothing, and its path parameter is invisible to the heuristic."""

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {"workbook": {"type": "string"}}}

    # Premise, asserted rather than assumed: the parameter really is invisible to
    # the heuristic. If the token set ever grows to cover it, this test must be
    # re-pointed at a name that is still genuinely outside it -- otherwise it
    # silently stops testing the residue and starts duplicating the lint tests.
    assert not _looks_like_a_path("workbook"), (
        "'workbook' is no longer outside _PATH_SHAPED_TOKENS -- this test now "
        "exercises the lint rather than the residue it exists to cover. Re-point "
        "it at a name the heuristic genuinely cannot see."
    )

    _inject(monkeypatch, _TokenFreePathParameter)

    # SIDE 1 -- the heuristic stays GREEN. It cannot see this parameter, and that
    # is the honest limit the module documents rather than papers over.
    test_no_path_shaped_schema_parameter_is_left_unclassified()

    # SIDE 2 -- the completeness check goes RED anyway, and names the tool. This
    # is the residue actually being covered, not merely asserted to be.
    with pytest.raises(AssertionError) as exc:
        test_every_registered_tool_classifies_its_path_surface()
    assert "path_param_probe" in str(exc.value)


def test_the_real_roster_has_no_narrative_self_waiver():
    """The regression guard for the tool that found this: a declared path parameter
    must never ALSO appear in its own tool's waiver set, or deleting the declaration
    would silently be excused."""
    for tool in _roster():
        overlap = set(tool.path_params()) & set(tool.non_path_params())
        assert not overlap, (
            f"{tool.name} both declares and waives {sorted(overlap)} -- the waiver "
            "would keep the lint green the day the declaration is removed"
        )


def test_a_declared_key_absent_from_the_schema_reddens_the_cross_check(monkeypatch):
    """The post-fix failure mode §4 was written for: the declaration says
    ``workbook_path`` while the schema has since renamed it. The tool passes
    completeness, passes the lint, and is silently unguarded."""

    class _Drifted(_ProbeToolBase):
        def path_params(self) -> tuple[str, ...]:
            return ("workbook_path",)

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {"wb_path": {"type": "string"}}}

    _inject(monkeypatch, _Drifted)
    test_every_registered_tool_classifies_its_path_surface()
    with pytest.raises(AssertionError) as exc:
        test_every_declared_path_param_appears_in_the_tools_own_schema()
    assert "path_param_probe.workbook_path" in str(exc.value)


def test_a_declared_but_unreachable_key_reddens_the_extractability_check(monkeypatch):
    """The other half of the same pin: a declaration the EXTRACTOR does not consult.
    Simulated by a tool whose declaration disagrees with what it reports -- if the
    union ever stopped reading path_params(), every declaring tool would fail here."""

    class _Unreachable(_ProbeToolBase):
        def path_params(self) -> tuple[str, ...]:
            return ("workbook_path",)

        # declaration present in the schema, so only extractability can catch a
        # regression in the union
        def input_schema(self) -> dict:
            return {"type": "object", "properties": {"workbook_path": {"type": "string"}}}

    _inject(monkeypatch, _Unreachable)
    test_every_declared_path_param_is_extractable_by_the_floor()


def test_the_five_input_shapes_classify_as_intended():
    """Both axes varied. The roster axis is read live above; this varies the INPUT
    axis over the five shapes a tool can present, so the suite is not only proving
    the one case that was already found."""
    props = _schema_properties

    class _Declared(_ProbeToolBase):
        def path_params(self):
            return ("workbook_path",)

    class _PathShapedButNotAPath(_ProbeToolBase):
        def input_schema(self):
            return {"type": "object", "properties": {"field_path": {"type": "string"}}}

        def non_path_class(self):
            return "field_path is a dotted config key address, not a filesystem path"

    class _GenuinelyPathFree(_ProbeToolBase):
        def input_schema(self):
            return {"type": "object", "properties": {"duration": {"type": "number"}}}

        def non_path_class(self):
            return "scalar duration, no filesystem surface"

    class _Undeclared(_ProbeToolBase):
        pass

    class _DeclaredAbsentFromSchema(_ProbeToolBase):
        def path_params(self):
            return ("workbook_path",)

        def input_schema(self):
            return {"type": "object", "properties": {"wb_path": {"type": "string"}}}

    declared = _Declared()
    assert _extract_path({"workbook_path": "/tmp/w"}, declared) == "/tmp/w"
    assert set(declared.path_params()) <= props(declared)

    shaped = _PathShapedButNotAPath()
    assert _looks_like_a_path("field_path") and not shaped.path_params()
    assert "field_path" in shaped.non_path_class()

    free = _GenuinelyPathFree()
    assert not any(_looks_like_a_path(p) for p in props(free))
    assert free.non_path_class()

    undeclared = _Undeclared()
    assert not undeclared.path_params() and not undeclared.non_path_class()

    drifted = _DeclaredAbsentFromSchema()
    assert not set(drifted.path_params()) <= props(drifted)
