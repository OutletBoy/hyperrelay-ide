"""The path-parameter floor: the floor guards the paths a tool DECLARES, not the
paths someone once remembered to list.

WHY THIS FILE EXISTS. ``_validate_path`` is the system-root / secret / protected-path
/ out-of-workspace floor, and it only ever runs on a string ``_extract_path`` managed
to find. ``_extract_path`` used to look for a fixed tuple of six key names, so a tool
naming its path parameter anything else skipped the ENTIRE floor while still LOOKING
guarded -- it carded, and in an auto mode the card was promoted to SAFE_AUTO.
``notebook_edit`` (``notebook_path``) was the live instance; census row B7 measured it.

Adding the missing key would have closed the instance and left the class open, so the
fix is a DECLARATION: ``BaseTool.path_params()``. These tests pin the floor's side of
that contract. The roster's side -- that every tool actually answers -- is pinned in
tests/sprint_epic_e2/test_tool_path_declaration_coverage.py.

THE ONE TEST THAT MATTERS MOST IS THE UNION REGRESSION. ``path_params()`` defaults to
``()``, so a hard swap from the module tuple to declaration-only would have stripped
the floor from every file tool that had not yet declared -- shipping the exact silent
widening this slice exists to prevent. ``_extract_path`` therefore consults the UNION,
and ``test_module_tuple_keys_still_extract_for_a_tool_that_declares_nothing`` is the
proof; without it the union is a comment.
"""
from __future__ import annotations

import tempfile

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
    _extract_path,
)
from server.engine_rebuild.tools.file_delete import FileDeleteTool
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_read import FileReadTool
from server.engine_rebuild.tools.file_write import FileWriteTool
from server.engine_rebuild.tools.notebook_edit_tool import NotebookEditTool


@pytest.fixture(autouse=True)
def _clean_mode():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def _engine() -> PermissionEngine:
    return PermissionEngine(
        SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False)
    )


# ---------------------------------------------------------------------------
# 1 -- the defect's own reproduction, run in reverse (behavioural, not unit)
# ---------------------------------------------------------------------------

_SYSTEM_ROOT_TARGET = "C:/Windows/System32/hyperrelay_probe.ipynb"
_OUT_OF_WORKSPACE_TARGET = "C:/Users/Public/hyperrelay_probe.ipynb"


def test_notebook_edit_matches_file_write_on_a_system_root_target():
    """Census B7's measurement, inverted. Same EDIT tier, same system-root target:
    ``file_write`` BLOCKed and ``notebook_edit`` merely carded, because the floor
    never saw ``notebook_path``. The two must now reach the SAME decision.

    Asserted as an EQUALITY between the two tools rather than against a hardcoded
    tier, so the day the system-root posture legitimately changes this test moves
    with it instead of pinning a number nobody meant to freeze."""
    eng = _engine()
    mode_state.set_mode("s", "code")

    write = eng.check_permission(
        "file_write",
        {"path": _SYSTEM_ROOT_TARGET, "content": "x"},
        session_id="s",
        tool=FileWriteTool(),
    )
    notebook = eng.check_permission(
        "notebook_edit",
        {"notebook_path": _SYSTEM_ROOT_TARGET, "action": "append_cell", "source": "x"},
        session_id="s",
        tool=NotebookEditTool(),
    )

    assert notebook.tier is write.tier, (
        f"notebook_edit reached {notebook.tier.name} where file_write reached "
        f"{write.tier.name} for the same system-root target -- the floor is not "
        "seeing notebook_edit's path parameter"
    )
    assert notebook.tier is PermissionTier.BLOCK


def test_notebook_edit_system_root_block_survives_auto_mode_promotion():
    """The half of B7 that made it a live exposure rather than a cosmetic gap: the
    card was PROMOTED to SAFE_AUTO in an auto mode. A BLOCK cannot be promoted, so
    proving the promotion path leaves it alone is proving the exposure is closed."""
    eng = _engine()
    mode_state.set_mode("s", "auto")
    tool = NotebookEditTool()

    decision = eng.check_permission(
        "notebook_edit",
        {"notebook_path": _SYSTEM_ROOT_TARGET, "action": "append_cell", "source": "x"},
        session_id="s",
        tool=tool,
    )
    promoted = eng.apply_yolo(decision, tool=tool, session_id="s")

    assert promoted.tier is PermissionTier.BLOCK, (
        "a system-root notebook_edit was promoted to an auto-run tier -- this is the "
        "measured B7 exposure, still open"
    )


def test_notebook_edit_matches_file_write_out_of_workspace():
    """B7's second measured axis. Out-of-workspace behaves the same way, and the
    same equality must hold there."""
    eng = _engine()
    mode_state.set_mode("s", "code")

    write = eng.check_permission(
        "file_write",
        {"path": _OUT_OF_WORKSPACE_TARGET, "content": "x"},
        session_id="s",
        tool=FileWriteTool(),
    )
    notebook = eng.check_permission(
        "notebook_edit",
        {"notebook_path": _OUT_OF_WORKSPACE_TARGET, "action": "append_cell", "source": "x"},
        session_id="s",
        tool=NotebookEditTool(),
    )

    assert notebook.tier is write.tier
    assert notebook.resolved_path == write.resolved_path, (
        "the two tools resolved different paths for the same target -- one of them "
        "did not reach _validate_path at all"
    )


# ---------------------------------------------------------------------------
# 2 -- the union, in both directions
# ---------------------------------------------------------------------------

def test_declared_key_is_extracted_for_the_declaring_tool():
    """The forward direction: a key that exists ONLY in the tool's declaration is
    found. Before the fix ``notebook_path`` was in no tuple anywhere."""
    assert (
        _extract_path({"notebook_path": "/tmp/n.ipynb"}, NotebookEditTool())
        == "/tmp/n.ipynb"
    )


@pytest.mark.parametrize(
    "key",
    ["path", "file_path", "target_path", "dir_path", "filepath", "dest"],
)
def test_module_tuple_keys_still_extract_for_a_tool_that_declares_nothing(key):
    """THE MIGRATION-HAZARD PROOF, and the reason ``_extract_path`` takes a UNION.

    ``path_params()`` defaults to ``()``. Had the extractor switched to the
    declaration ALONE, every tool that has not yet declared would have stopped
    yielding a path the moment this landed -- the floor silently removed from the
    tools it was written for. This runs the extractor with a tool that declares
    nothing and requires the module vocabulary to still work.

    The mutation proof for this test is recorded in the slice handback: swapping
    the union for the declaration alone must turn every one of these RED."""

    class _DeclaresNothing:
        name = "declares_nothing"

        def path_params(self):
            return ()

    assert _extract_path({key: "/tmp/x"}, _DeclaresNothing()) == "/tmp/x"


@pytest.mark.parametrize(
    "tool_cls,key",
    [
        (FileWriteTool, "path"),
        (FileEditTool, "path"),
        (FileReadTool, "path"),
        (FileDeleteTool, "path"),
    ],
)
def test_existing_file_tools_still_extract_their_paths(tool_cls, key):
    """The same regression proof at the level people actually care about: the REAL
    file tools, by class, still hand the floor their path after the change."""
    assert _extract_path({key: "/tmp/x"}, tool_cls()) == "/tmp/x"


def test_extract_path_is_unchanged_when_no_tool_is_supplied():
    """``tool`` is optional so no caller breaks. With none supplied the behaviour is
    byte-for-byte today's: module vocabulary only, and nothing else found."""
    assert _extract_path({"path": "/tmp/x"}) == "/tmp/x"
    assert _extract_path({"notebook_path": "/tmp/n.ipynb"}) is None


def test_a_raising_declaration_degrades_to_the_module_vocabulary(caplog):
    """A broken declaration must not take the floor down with it.

    Disclosed honestly: this guard was written before its test, against the TDD
    order. The proof offered in its place is a mutation -- removing the try/except
    turns this RED with the raised exception, recorded in the slice handback. The
    behaviour it pins is that a tool whose ``path_params()`` raises still gets the
    module key vocabulary (today's floor) rather than nothing, and that the failure
    is logged rather than swallowed silently -- the roster test is where a broken
    declaration is meant to be caught, loudly and at author time."""

    class _RaisingDeclaration:
        name = "raising_declaration"

        def path_params(self):
            raise RuntimeError("declaration is broken")

    assert _extract_path({"path": "/tmp/x"}, _RaisingDeclaration()) == "/tmp/x"
    assert any(
        "raising_declaration" in r.getMessage() for r in caplog.records
    ), "a declaration that raised must leave a log line, not vanish"


def test_declaration_wins_over_a_stray_module_key():
    """Ordering, stated deliberately: the tool's OWN declaration is consulted first.
    A params dict carrying both a declared key and a stray module-vocabulary key
    that is not in this tool's schema must yield the declared one -- the tool is the
    authority on which of its parameters is the path."""
    got = _extract_path(
        {"path": "/tmp/stray", "notebook_path": "/tmp/real.ipynb"}, NotebookEditTool()
    )
    assert got == "/tmp/real.ipynb"


# ---------------------------------------------------------------------------
# 3 -- the third call site: the dispatcher's safety-surface oracle
# ---------------------------------------------------------------------------

def test_safety_surface_oracle_sees_a_declared_path(tmp_path, monkeypatch):
    """``tool_dispatcher._is_safety_surface_block`` reaches into this module's
    extractor to decide whether a BLOCK was raised over HyperRelay's own safety
    state (and must therefore answer rule-blind). It has to see the same key set the
    engine does, or a blocked notebook_edit against a protected relay file would get
    the informative refusal -- the re-enable script census C5 exists to deny."""
    from server.engine_rebuild import tool_dispatcher
    from server.engine_rebuild.confinement import protected_paths

    target = tmp_path / "a3_overseer.json"
    monkeypatch.setattr(
        protected_paths, "is_protected_path", lambda p: str(p) == str(target)
    )

    class _Decision:
        resolved_path = None
        reason = "blocked"

    assert tool_dispatcher._is_safety_surface_block(
        "notebook_edit",
        {"notebook_path": str(target), "action": "update_cell"},
        _Decision(),
        NotebookEditTool(),
    ) is True
