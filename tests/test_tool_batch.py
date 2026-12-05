"""T1 -- tool_batch partition + cap + parallel gather helper (spec INV-1/INV-2).

Governing spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md
"""
from __future__ import annotations

import asyncio
import time

import pytest

from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_batch import (
    PARALLEL_TOOL_CAP_DEFAULT,
    execute_batch_parallel,
    get_parallel_cap,
    partition_tool_batches,
)
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry, ToolResultBlock


# -- Test doubles -------------------------------------------------------------

class _FakeTool(BaseTool):
    """Configurable-flag tool double."""

    def __init__(self, name: str, cs: bool = False, ro: bool = False,
                 cs_raises: bool = False, cs_by_param: bool = False):
        self._name = name
        self._cs = cs
        self._ro = ro
        self._cs_raises = cs_raises
        self._cs_by_param = cs_by_param

    @property
    def name(self) -> str:
        return self._name

    def description(self) -> str:
        return "test double"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="ok")

    def is_concurrency_safe(self, params: dict) -> bool:
        if self._cs_raises:
            raise RuntimeError("flag crashed")
        if self._cs_by_param:
            return bool(params.get("safe"))
        return self._cs

    def is_read_only(self, params: dict) -> bool:
        return self._ro


def _tu(name: str, i: int, params: dict | None = None) -> ToolUseBlock:
    return ToolUseBlock(tool_use_id=f"tu_{name}_{i}", name=name,
                        input=params if params is not None else {})


SAFE = _FakeTool("safe_read", cs=True, ro=True)
UNSAFE = _FakeTool("mutator", cs=False, ro=False)
TASKWRITE = _FakeTool("task_write_like", cs=True, ro=False)  # INV-1: registry mutator
RAISER = _FakeTool("raiser", cs_raises=True, ro=True)
PARAMVAR = _FakeTool("param_var", cs_by_param=True, ro=True)

REGISTRY = {t.name: t for t in (SAFE, UNSAFE, TASKWRITE, RAISER, PARAMVAR)}


# -- Partition ----------------------------------------------------------------

def test_adjacent_safe_tools_coalesce_one_batch():
    blocks = [_tu("safe_read", i) for i in range(3)]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [len(b) for b in batches] == [3]
    assert [tu.tool_use_id for tu in batches[0]] == [b.tool_use_id for b in blocks]


def test_unsafe_breaks_run_and_goes_solo():
    blocks = [_tu("safe_read", 0), _tu("safe_read", 1), _tu("mutator", 2),
              _tu("safe_read", 3), _tu("safe_read", 4)]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [[tu.tool_use_id for tu in b] for b in batches] == [
        ["tu_safe_read_0", "tu_safe_read_1"],
        ["tu_mutator_2"],
        ["tu_safe_read_3", "tu_safe_read_4"],
    ]


def test_inv1_concurrency_safe_but_not_read_only_never_batches():
    """INV-1: cs=True/ro=False (the task-write family) must run solo."""
    blocks = [_tu("safe_read", 0), _tu("task_write_like", 1), _tu("safe_read", 2)]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [len(b) for b in batches] == [1, 1, 1]


def test_flag_raise_is_treated_unsafe():
    blocks = [_tu("safe_read", 0), _tu("raiser", 1), _tu("safe_read", 2)]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [len(b) for b in batches] == [1, 1, 1]


def test_registry_miss_is_solo():
    blocks = [_tu("safe_read", 0), _tu("ghost_tool", 1), _tu("safe_read", 2)]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [len(b) for b in batches] == [1, 1, 1]


def test_non_dict_params_is_solo():
    good = _tu("safe_read", 0)
    bad = ToolUseBlock(tool_use_id="tu_bad", name="safe_read", input="not-a-dict")
    batches = partition_tool_batches([good, bad, _tu("safe_read", 2)], REGISTRY)
    assert [len(b) for b in batches] == [1, 1, 1]


def test_param_variant_safety_respected():
    blocks = [_tu("param_var", 0, {"safe": True}),
              _tu("param_var", 1, {"safe": False}),
              _tu("param_var", 2, {"safe": True})]
    batches = partition_tool_batches(blocks, REGISTRY)
    assert [len(b) for b in batches] == [1, 1, 1]
    blocks2 = [_tu("param_var", 0, {"safe": True}), _tu("param_var", 1, {"safe": True})]
    assert [len(b) for b in partition_tool_batches(blocks2, REGISTRY)] == [2]


def test_empty_input_gives_no_batches():
    assert partition_tool_batches([], REGISTRY) == []


# -- INV-1 coupling pin (opaque executors) ------------------------------------

def test_repl_bash_powershell_never_parallel_admissible():
    """COUPLING PIN (e1s-R2rev Item A / Spec finding 1f): protected_integrity's
    per-executor verify WINDOW design (protected_integrity.py DESIGN note) is sound
    ONLY because repl/bash/powershell are NEVER parallel-admissible -- opaque
    executors run SOLO, so the pre-execute snapshot always reflects a legitimate
    on-disk state and there is exactly one begin_window()/verify_and_restore() pair
    per dispatch. If this test fails, an executor class has acquired a True
    concurrency flag and protected_integrity's window has a concurrency race (two
    opaque executors could share one baseline and race each other's restores) --
    do not silence it; the window design (or the flag override) needs a fix first.
    """
    from server.engine_rebuild.tool_batch import _is_parallel_admissible
    from server.engine_rebuild.tools.bash_tool import BashTool
    from server.engine_rebuild.tools.powershell_tool import PowerShellTool
    from server.engine_rebuild.tools.repl_tool import ReplTool

    executors = {
        "repl": (ReplTool(), {"code": "x = 1"}),
        "bash": (BashTool(), {"command": "echo hi"}),
        "powershell": (PowerShellTool(), {"command": "Write-Output hi"}),
    }
    registry = {name: tool for name, (tool, _params) in executors.items()}

    for name, (tool, params) in executors.items():
        # Layer 1: each real executor class inherits BaseTool's False defaults
        # (tool_base.py:224-230) rather than overriding either flag to True.
        assert tool.is_read_only(params) is False, name
        assert tool.is_concurrency_safe(params) is False, name
        # Layer 2: the real INV-1 double gate rejects each real instance directly.
        assert _is_parallel_admissible(_tu(name, 0, params), registry) is False, name


# -- Cap ---------------------------------------------------------------------

def test_cap_default_and_env_override(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_PARALLEL_TOOL_CAP", raising=False)
    assert get_parallel_cap() == PARALLEL_TOOL_CAP_DEFAULT
    monkeypatch.setenv("HYPERRELAY_PARALLEL_TOOL_CAP", "3")
    assert get_parallel_cap() == 3
    monkeypatch.setenv("HYPERRELAY_PARALLEL_TOOL_CAP", "0")
    assert get_parallel_cap() == 1          # clamped low
    monkeypatch.setenv("HYPERRELAY_PARALLEL_TOOL_CAP", "99")
    assert get_parallel_cap() == 16         # clamped high
    monkeypatch.setenv("HYPERRELAY_PARALLEL_TOOL_CAP", "junk")
    assert get_parallel_cap() == PARALLEL_TOOL_CAP_DEFAULT


# -- Gather helper ------------------------------------------------------------

def _mk_dispatch(delays: dict[str, float], active_counter: list | None = None):
    """Fake per-tool dispatcher with configurable async delays."""
    state = {"active": 0, "max_active": 0}

    async def dispatch(tu: ToolUseBlock):
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        try:
            await asyncio.sleep(delays.get(tu.tool_use_id, 0.0))
        finally:
            state["active"] -= 1
        block = ToolResultBlock(tool_use_id=tu.tool_use_id,
                                content=f"result:{tu.tool_use_id}", is_error=False)
        log = DispatchLogEntry(tool_name=tu.name, duration_ms=1.0,
                               is_error=False, content_size=len(block.content))
        return block, log

    if active_counter is not None:
        active_counter.append(state)
    return dispatch


def test_gather_returns_canonical_order_despite_completion_order():
    blocks = [_tu("safe_read", i) for i in range(3)]
    # Reverse delays: first block finishes LAST.
    delays = {blocks[0].tool_use_id: 0.09, blocks[1].tool_use_id: 0.05,
              blocks[2].tool_use_id: 0.01}
    triples = asyncio.run(
        execute_batch_parallel(blocks, _mk_dispatch(delays), cap=8)
    )
    assert [tu.tool_use_id for tu, _b, _l in triples] == [b.tool_use_id for b in blocks]
    assert [b.content for _t, b, _l in triples] == [
        f"result:{blk.tool_use_id}" for blk in blocks]


def test_gather_actually_overlaps():
    blocks = [_tu("safe_read", i) for i in range(3)]
    delays = {b.tool_use_id: 0.15 for b in blocks}
    start = time.perf_counter()
    asyncio.run(execute_batch_parallel(blocks, _mk_dispatch(delays), cap=8))
    wall = time.perf_counter() - start
    assert wall < 0.35, f"expected overlap, serial would be ~0.45s, got {wall:.3f}s"


def test_gather_semaphore_respects_cap():
    blocks = [_tu("safe_read", i) for i in range(6)]
    delays = {b.tool_use_id: 0.03 for b in blocks}
    counter: list = []
    dispatch = _mk_dispatch(delays, active_counter=counter)
    asyncio.run(execute_batch_parallel(blocks, dispatch, cap=2))
    assert counter[0]["max_active"] <= 2


def test_gather_propagates_dispatcher_exception():
    blocks = [_tu("safe_read", 0), _tu("safe_read", 1)]

    async def bad_dispatch(tu: ToolUseBlock):
        if tu.tool_use_id.endswith("_1"):
            raise RuntimeError("dispatcher contract break")
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="ok",
                                is_error=False),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0,
                                 is_error=False, content_size=2))

    with pytest.raises(RuntimeError):
        asyncio.run(execute_batch_parallel(blocks, bad_dispatch, cap=8))
