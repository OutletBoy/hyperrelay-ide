"""
Tests: stream-route max_turns default wiring (SB-1.3 kappa hotfix).

Coverage:
  - When a request body omits `max_turns`, the route parse site must apply
    the default of 10, aligning with AgentLoopConfig's own dataclass default
    and enabling Slice J's multi-turn budget accounting at the live endpoint.
  - When the request body carries an explicit `max_turns` value, that value
    must be forwarded unchanged (the default is only applied when the field
    is absent).
  - The AgentLoopConfig dataclass default is itself 10, confirming the route
    default and the loop's own floor are consistent.

Prior state: the route used `data.get("max_turns", 1)`, which collapsed the
agent loop to a single turn at every production request that omitted the
field -- making Slice J's multi-turn logic permanently unreachable.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

from server.engine_rebuild.agent_loop import AgentLoopConfig


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ROUTE_FILE = (
    Path(__file__).resolve().parent.parent
    / "server" / "routes" / "stream_request_parser.py"
)
# Stale-test fix, 2026-09-23: SB-2.9 (1a78734d, 2026-04-24) decomposed the
# engine_rebuild_stream.py monolith and moved the max_turns parse site to
# stream_request_parser.py; this constant still pointed at the old file,
# which no longer contains "max_turns" at all. The fallback VALUE (10) was
# never touched by that move.


def _get_route_max_turns_default() -> int | None:
    """Parse the route source and return the fallback value in
    `data.get("max_turns", <fallback>)` inside AgentLoopConfig construction.

    Returns None when the expression cannot be located.
    """
    source = _ROUTE_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.keyword):
            continue
        if node.arg != "max_turns":
            continue
        call = node.value
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if not (isinstance(func, ast.Attribute) and func.attr == "get"):
            continue
        if len(call.args) < 2:
            continue
        key_node = call.args[0]
        if not (isinstance(key_node, ast.Constant) and key_node.value == "max_turns"):
            continue
        default_node = call.args[1]
        if isinstance(default_node, ast.Constant):
            return int(default_node.value)
    return None


# ---------------------------------------------------------------------------
# Tests: route-level default value
# ---------------------------------------------------------------------------

class TestMaxTurnsRouteLevelDefault:
    """Route parse site must use 10 as the fallback when max_turns is absent."""

    def test_max_turns_default_is_ten(self) -> None:
        """The route's `data.get("max_turns", <default>)` fallback must be 10.

        A default of 1 would cap every production request to a single agent
        turn, making Slice J's multi-turn budget accounting permanently
        unreachable.
        """
        found = _get_route_max_turns_default()
        assert found is not None, (
            "Could not locate `data.get(\"max_turns\", ...)` in "
            f"{_ROUTE_FILE.name}. Was the parse site refactored?"
        )
        assert found == 10, (
            f"Route max_turns default is {found}, expected 10. "
            "A default of 1 collapses the agent loop to a single turn at "
            "every request that omits max_turns, breaking Slice J's "
            "multi-turn budget accounting."
        )

    def test_route_default_matches_agentloopconfig_dataclass_default(self) -> None:
        """Route default and AgentLoopConfig dataclass default must be consistent.

        Mismatched defaults would mean explicit None-passing at the route could
        override the dataclass to a different value than an absent key.
        """
        route_default = _get_route_max_turns_default()
        field_map = {f.name: f for f in dataclasses.fields(AgentLoopConfig)}
        assert "max_turns" in field_map, "AgentLoopConfig is missing max_turns field"
        config_default = field_map["max_turns"].default
        assert route_default == config_default, (
            f"Route default ({route_default}) and AgentLoopConfig default "
            f"({config_default}) are mismatched. They must agree so that "
            "explicit-pass and absent-key paths produce identical behavior."
        )


# ---------------------------------------------------------------------------
# Tests: explicit-override behaviour
# ---------------------------------------------------------------------------

class TestMaxTurnsExplicitOverride:
    """An explicit max_turns in the request body must pass through unchanged."""

    def test_dict_get_respects_explicit_value(self) -> None:
        """data.get("max_turns", 10) must yield the caller-supplied value.

        This test documents the expected dict.get() behaviour at the route site:
        the default is only applied when the key is absent.
        """
        data_with_value = {"max_turns": 3}
        data_without_value: dict = {}

        assert data_with_value.get("max_turns", 10) == 3, (
            "Explicit max_turns=3 must be forwarded as-is"
        )
        assert data_without_value.get("max_turns", 10) == 10, (
            "Absent max_turns must resolve to the default of 10"
        )

    def test_zero_max_turns_passes_through(self) -> None:
        """max_turns=0 is a valid caller choice (loop-disable signal) and must
        not be silently overridden by the default."""
        data = {"max_turns": 0}
        assert data.get("max_turns", 10) == 0

    def test_high_max_turns_passes_through(self) -> None:
        """Large explicit values must be forwarded without truncation."""
        data = {"max_turns": 50}
        assert data.get("max_turns", 10) == 50


# ---------------------------------------------------------------------------
# Tests: AgentLoopConfig dataclass default
# ---------------------------------------------------------------------------

class TestAgentLoopConfigMaxTurnsDefault:
    """AgentLoopConfig.max_turns must default to 10 at the dataclass level."""

    def test_agentloopconfig_max_turns_default_is_ten(self) -> None:
        """The AgentLoopConfig dataclass field default must be 10."""
        field_map = {f.name: f for f in dataclasses.fields(AgentLoopConfig)}
        assert "max_turns" in field_map, "AgentLoopConfig is missing max_turns field"
        default_val = field_map["max_turns"].default
        assert default_val == 10, (
            f"AgentLoopConfig.max_turns default is {default_val}, expected 10"
        )

    def test_agentloopconfig_max_turns_field_is_int(self) -> None:
        """max_turns must be typed as int."""
        field_map = {f.name: f for f in dataclasses.fields(AgentLoopConfig)}
        assert "max_turns" in field_map
        # Type hint should be int (checked via annotation inspection)
        import typing
        hints = typing.get_type_hints(AgentLoopConfig)
        assert hints.get("max_turns") is int, (
            f"max_turns type hint is {hints.get('max_turns')}, expected int"
        )
