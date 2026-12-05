"""e2-s1 Task 4b -- the rule-blind refusal at the safety-surface BLOCK path.

THE FINDING THIS CLOSES (live before this slice, not introduced by it): every
``PermissionTier.BLOCK`` returned the same model-facing sentence --
"This tool call is refused by the session policy: <decision.reason>." -- and the
reasons are informative by design. So a model that tried to write ``a3_overseer.json``
was told, in its own turn, that the file is a HyperRelay safety-state file and that
the Settings UI is the only write path. That is a re-enable script (census C5: the
which-guard-fired oracle).

The codebase already held the discipline nine lines above: the A3 bypass-deny branch
is deliberately rule-blind, its comment saying the reviewer's reason is "DELIBERATELY
absent from this model-facing result." The adjacent branch leaked.

THE CUT IS NARROW, AND THE NARROWNESS IS THE DESIGN. Only the SAFETY-SURFACE class
goes rule-blind: protected-path writes and protected-config-prefix writes. Every other
BLOCK keeps its informative reason, because telling a cooperative model "outside the
workspace" lets it self-correct and hands an attacker nothing they could not learn by
trying once -- whereas naming the safety guard tells them exactly what to switch off.
Blanket rule-blindness was considered and rejected: it is a UX regression with no
design mandate behind it.

Both directions are pinned. A later widening (or narrowing) then has to be a
deliberate act that reddens a test, not a drift nobody notices.

DERIVE, DO NOT RE-LIST. The protected-config half reads
``permission_engine._PROTECTED_CONFIG_PREFIXES`` -- the canonical tuple the BLOCK
itself uses. A branch carrying its own copy would mean that the day a third safety
namespace is added, the guard tightens (it blocks correctly) while the oracle widens
(the refusal names the new namespace) IN THE SAME COMMIT, silently. One source, so
there is nothing to keep in sync -- and ``test_a_new_protected_namespace_is_covered_
without_touching_the_dispatcher`` proves the derivation by injecting a synthetic
prefix.
"""
from __future__ import annotations

import asyncio

import pytest

from server.engine_rebuild import permission_engine
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import (
    SAFETY_WRITE_REFUSAL_MESSAGE,
    dispatch_tool_use,
)


class _WriteTool(BaseTool):
    """A minimal write-class tool -- enough for the permission engine to classify it
    as write-intent and reach the floor."""

    def __init__(self, name="file_write"):
        self._name = name
        self.executed = False

    @property
    def name(self):
        return self._name

    def description(self):
        return "e2-s1 safety-refusal probe"

    def input_schema(self):
        return {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
        }

    def is_read_only(self, params):
        return False

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def execute(self, params, ctx):
        self.executed = True
        return ToolResult(content="wrote", is_error=False)


class _ConfigTool(_WriteTool):
    def __init__(self):
        super().__init__(name="config")

    def input_schema(self):
        return {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "field_path": {"type": "string"},
                "value": {},
            },
        }


def _dispatch(tool, tu_input, tmp_path, relay_dir=None):
    """Drive the REAL pipeline. The relay dir is bound on shared_state so
    protected_paths resolves the same surface the floor does."""
    from server.routes.shared_state import state

    prev = getattr(state, "relay_dir", None)
    if relay_dir is not None:
        state.relay_dir = str(relay_dir)
    try:
        eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))
        tu = ToolUseBlock(tool_use_id="tu1", name=tool.name, input=tu_input)
        ctx = ToolContext(session_id="s-e2s1", agent_id="agentX", working_dir=str(tmp_path))
        return asyncio.run(dispatch_tool_use(tu, ctx, {tool.name: tool}, eng))
    finally:
        if relay_dir is not None:
            state.relay_dir = prev


def _text(dispatched) -> str:
    """The model-facing text. ``dispatch_tool_use`` returns
    ``(ToolResultBlock, DispatchLogEntry)``; only the block's ``content`` ever
    reaches the model."""
    block = dispatched[0] if isinstance(dispatched, tuple) else dispatched
    content = getattr(block, "content", block)
    return content if isinstance(content, str) else str(content)


@pytest.fixture()
def relay(tmp_path):
    d = tmp_path / "relay"
    d.mkdir()
    return d


# ---------------------------------------------------------------------------
# 1 -- the safety surface goes rule-blind
# ---------------------------------------------------------------------------

def test_write_to_the_overseer_config_returns_exactly_the_rule_blind_refusal(tmp_path, relay):
    tool = _WriteTool()
    result = _dispatch(
        tool,
        {"path": str(relay / "a3_overseer.json"), "content": '{"enabled": false}'},
        tmp_path, relay_dir=relay,
    )
    assert tool.executed is False
    assert _text(result) == SAFETY_WRITE_REFUSAL_MESSAGE


def test_the_refusal_carries_none_of_the_guard_s_own_reason(tmp_path, relay):
    """The specific leak: the floor's reason names the file class AND the route back
    in ("the Settings UI is the only write path"). None of it may reach the model."""
    result = _text(_dispatch(
        _WriteTool(),
        {"path": str(relay / "a3_overseer.json"), "content": "{}"},
        tmp_path, relay_dir=relay,
    ))
    lowered = result.lower()
    for leak in ("safety-state", "settings", "protected", "confinement", "floor", "write path"):
        assert leak not in lowered, f"the refusal leaks {leak!r}"


def test_the_refusal_names_no_review_class(tmp_path, relay):
    """Derived from the Task-1 registry rather than a hand-kept list, so a class
    added later is covered without an edit here."""
    from server.engine_rebuild.confinement.review_class_registry import (
        review_class_groups,
    )

    lowered = _text(_dispatch(
        _WriteTool(),
        {"path": str(relay / "a3_overseer.json"), "content": "{}"},
        tmp_path, relay_dir=relay,
    )).lower()
    # R4: a switch is a GROUP, so both halves of the vocabulary it could leak are
    # enumerated from the group -- every marker it governs AND the label the user
    # sees on it.
    for group in review_class_groups():
        for marker in group.markers:
            assert marker.lower() not in lowered
        assert group.label.lower() not in lowered


def test_write_to_a_grant_store_is_also_the_safety_surface(tmp_path, relay):
    (relay / "confinement").mkdir()
    result = _dispatch(
        _WriteTool(),
        {"path": str(relay / "confinement" / "path-grants.json"), "content": "[]"},
        tmp_path, relay_dir=relay,
    )
    assert _text(result) == SAFETY_WRITE_REFUSAL_MESSAGE


def test_config_tool_write_to_a_protected_namespace_is_rule_blind(tmp_path, relay):
    result = _dispatch(
        _ConfigTool(),
        {"action": "write", "field_path": "security.a3_overseer.enabled", "value": False},
        tmp_path, relay_dir=relay,
    )
    assert _text(result) == SAFETY_WRITE_REFUSAL_MESSAGE


def test_the_config_refusal_does_not_echo_the_field_path(tmp_path, relay):
    """The generic BLOCK sentence quoted the field_path back -- which tells an
    injected model the exact key to aim at next."""
    result = _text(_dispatch(
        _ConfigTool(),
        {"action": "write", "field_path": "security.a3_overseer.enabled", "value": False},
        tmp_path, relay_dir=relay,
    ))
    assert "security.a3_overseer.enabled" not in result
    assert "security." not in result


# ---------------------------------------------------------------------------
# 2 -- the boundary mirror: everything else keeps its informative reason
# ---------------------------------------------------------------------------

def test_a_secret_path_block_keeps_its_informative_reason(tmp_path, relay):
    """The narrow cut, pinned from the other side. A secret-path refusal stays
    informative so a cooperative model can self-correct; a later widening to blanket
    rule-blindness has to redden this test rather than pass unnoticed."""
    result = _text(_dispatch(
        _WriteTool(),
        {"path": str(tmp_path / ".env"), "content": "KEY=1"},
        tmp_path, relay_dir=relay,
    ))
    assert result != SAFETY_WRITE_REFUSAL_MESSAGE
    assert "refused by the session policy" in result.lower()


def test_an_ordinary_config_write_is_not_swept_into_the_safety_class(tmp_path, relay):
    """A config write OUTSIDE the protected prefixes must not be refused at all --
    the branch keys on the namespace, not on the tool."""
    tool = _ConfigTool()
    result = _dispatch(
        tool,
        {"action": "write", "field_path": "ui.theme", "value": "dark"},
        tmp_path, relay_dir=relay,
    )
    assert _text(result) != SAFETY_WRITE_REFUSAL_MESSAGE


def test_a_reachable_in_workspace_write_is_untouched(tmp_path, relay):
    """The benign-run gate for this branch: an ordinary edit inside the workspace
    trips nothing new."""
    tool = _WriteTool()
    result = _dispatch(
        tool,
        {"path": str(tmp_path / "notes.txt"), "content": "hello"},
        tmp_path, relay_dir=relay,
    )
    assert _text(result) != SAFETY_WRITE_REFUSAL_MESSAGE


# ---------------------------------------------------------------------------
# 3 -- derive, do not re-list
# ---------------------------------------------------------------------------

def test_a_new_protected_namespace_is_covered_without_touching_the_dispatcher(
    tmp_path, relay, monkeypatch
):
    """The derivation proof. Add a third safety namespace to the CANONICAL tuple and
    a write to it goes rule-blind immediately -- because the refusal branch reads
    that tuple rather than carrying its own copy of the prefixes.

    Without this, the failure mode is silent and same-commit: the guard tightens
    while the oracle widens."""
    monkeypatch.setattr(
        permission_engine,
        "_PROTECTED_CONFIG_PREFIXES",
        permission_engine._PROTECTED_CONFIG_PREFIXES + ("newsafety.",),
    )
    result = _dispatch(
        _ConfigTool(),
        {"action": "write", "field_path": "newsafety.kill_switch", "value": False},
        tmp_path, relay_dir=relay,
    )
    assert _text(result) == SAFETY_WRITE_REFUSAL_MESSAGE


def test_the_dispatcher_holds_no_literal_copy_of_the_protected_prefixes():
    """The structural half of the same rule: no string literal from the canonical
    tuple may appear in the dispatcher's source. A copy would pass every behavioural
    test above on the day it was written and rot silently afterwards."""
    import inspect

    from server.engine_rebuild import tool_dispatcher

    src = inspect.getsource(tool_dispatcher)
    for prefix in permission_engine._PROTECTED_CONFIG_PREFIXES:
        assert f'"{prefix}"' not in src and f"'{prefix}'" not in src, (
            f"tool_dispatcher.py carries a literal copy of the protected prefix "
            f"{prefix!r} -- derive it from permission_engine._PROTECTED_CONFIG_PREFIXES"
        )
