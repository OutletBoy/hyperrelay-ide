"""T2 (as amended by CQ-N1) -- TurnBudget + canonical-order aggregate spillover.

Governing spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md
sec-3 / INV-4, amended by the 2026-07-04 review cycle (CQ-N1): aggregate
enforcement lives in turn_budget.apply_turn_budget, called by the runner's
canonical-order PROCESS phase -- NOT inside the dispatch coroutine, where
completion-order accounting made spillover nondeterministic under parallelism.
The dispatcher keeps only the deterministic per-result threshold.
"""
from __future__ import annotations

import asyncio
import inspect
import tempfile
from pathlib import Path

from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.stream_events import ToolResultBlock, ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.turn_budget import (
    TURN_RESULT_BUDGET_DEFAULT,
    TurnBudget,
    apply_turn_budget,
    get_turn_budget_limit,
)


# -- TurnBudget unit ----------------------------------------------------------

def test_budget_math():
    b = TurnBudget(limit_chars=100)
    assert b.used == 0
    assert not b.would_exceed(100)
    assert b.would_exceed(101)
    b.add(60)
    assert b.used == 60
    assert not b.would_exceed(40)
    assert b.would_exceed(41)


def test_budget_zero_limit_disables():
    b = TurnBudget(limit_chars=0)
    assert not b.would_exceed(10_000_000)
    b.add(5)
    assert b.used == 5  # accounting still tracks; enforcement is off


def test_budget_limit_env_resolution(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_TURN_RESULT_BUDGET", raising=False)
    assert get_turn_budget_limit() == TURN_RESULT_BUDGET_DEFAULT
    monkeypatch.setenv("HYPERRELAY_TURN_RESULT_BUDGET", "50000")
    assert get_turn_budget_limit() == 50_000
    monkeypatch.setenv("HYPERRELAY_TURN_RESULT_BUDGET", "0")
    assert get_turn_budget_limit() == 0
    monkeypatch.setenv("HYPERRELAY_TURN_RESULT_BUDGET", "-5")
    assert get_turn_budget_limit() == 0
    monkeypatch.setenv("HYPERRELAY_TURN_RESULT_BUDGET", "junk")
    assert get_turn_budget_limit() == TURN_RESULT_BUDGET_DEFAULT


# -- apply_turn_budget (the canonical-order enforcement seam) -------------------

_BODY = "C" * 5_000


class _Offloadable:
    allow_offload = True


class _NotOffloadable:
    allow_offload = False


def _block(content: str = _BODY, is_error: bool = False,
           storage_ref=None) -> ToolResultBlock:
    return ToolResultBlock(tool_use_id="tu-tb-1", content=content,
                           is_error=is_error, storage_ref=storage_ref)


def _storage() -> ToolResultStorage:
    return ToolResultStorage(Path(tempfile.mkdtemp(prefix="tb_")) / "results")


def test_apply_spills_when_turn_total_would_exceed():
    budget = TurnBudget(limit_chars=8_000)
    budget.add(4_000)
    st = _storage()
    out = apply_turn_budget(_block(), session_id="s1", tool=_Offloadable(),
                            storage=st, budget=budget)
    assert out.storage_ref is not None
    assert "external result store" in out.content
    assert _BODY[:100] not in out.content
    assert st.load_by_ids("s1", "tu-tb-1") == _BODY   # body preserved whole
    assert budget.used == 4_000 + len(out.content)    # placeholder counted


def test_apply_within_budget_passes_through_and_counts():
    budget = TurnBudget(limit_chars=100_000)
    out = apply_turn_budget(_block(), session_id="s1", tool=_Offloadable(),
                            storage=_storage(), budget=budget)
    assert out.storage_ref is None
    assert out.content == _BODY
    assert budget.used == len(_BODY)


def test_apply_error_results_never_offload_but_count():
    budget = TurnBudget(limit_chars=1_000)
    out = apply_turn_budget(_block(is_error=True), session_id="s1",
                            tool=_Offloadable(), storage=_storage(), budget=budget)
    assert out.storage_ref is None and out.content == _BODY
    assert budget.used == len(_BODY)


def test_apply_respects_allow_offload_false():
    budget = TurnBudget(limit_chars=1_000)
    out = apply_turn_budget(_block(), session_id="s1", tool=_NotOffloadable(),
                            storage=_storage(), budget=budget)
    assert out.storage_ref is None and out.content == _BODY
    assert budget.used == len(_BODY)


def test_apply_storage_or_tool_missing_counts_only():
    budget = TurnBudget(limit_chars=1_000)
    out = apply_turn_budget(_block(), session_id="s1", tool=None,
                            storage=_storage(), budget=budget)
    assert out.content == _BODY
    out2 = apply_turn_budget(_block(), session_id="s1", tool=_Offloadable(),
                             storage=None, budget=budget)
    assert out2.content == _BODY
    assert budget.used == 2 * len(_BODY)


def test_apply_offload_ok_false_counts_but_never_offloads():
    """Synthesized bodies (user answers, deny/steer compositions) are
    instructions, never offloaded even over budget."""
    budget = TurnBudget(limit_chars=1_000)
    out = apply_turn_budget(_block(), session_id="s1", tool=_Offloadable(),
                            storage=_storage(), budget=budget, offload_ok=False)
    assert out.storage_ref is None and out.content == _BODY
    assert budget.used == len(_BODY)


def test_apply_skips_already_offloaded_but_counts_placeholder():
    budget = TurnBudget(limit_chars=10)  # everything would exceed
    placeholder = "held in the session's external result store"
    out = apply_turn_budget(
        _block(content=placeholder, storage_ref=object()),
        session_id="s1", tool=_Offloadable(), storage=_storage(), budget=budget,
    )
    assert out.content == placeholder     # untouched: dispatcher already offloaded
    assert budget.used == len(placeholder)


# -- Dispatcher regression: threshold-only, no aggregate participation ----------

class _MediumTool(BaseTool):
    def __init__(self, size: int = 5_000):
        self._size = size

    @property
    def name(self) -> str:
        return "medium_tool"

    def description(self) -> str:
        return "returns a sized body"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="D" * self._size)


def _dispatch(tool: BaseTool):
    root = Path(tempfile.mkdtemp(prefix="tb_disp_"))
    ctx = ToolContext(session_id="tb-session", agent_id="tb-agent",
                      working_dir=str(root))
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(root), yolo_mode=False,
        allowed_tool_ids=frozenset({tool.name}),
    ))
    tu = ToolUseBlock(tool_use_id="toolu-tb-001", name=tool.name, input={})
    return asyncio.run(dispatch_tool_use(
        tu, ctx, {tool.name: tool}, perm,
        storage=ToolResultStorage(root / "results"),
        large_result_threshold=10_000,
    ))


def test_dispatcher_threshold_offload_still_fires():
    block, _ = _dispatch(_MediumTool(size=12_000))
    assert block.storage_ref is not None
    assert "external result store" in block.content


def test_dispatcher_under_threshold_stays_inline():
    block, _ = _dispatch(_MediumTool(size=5_000))
    assert block.storage_ref is None
    assert block.content == "D" * 5_000


def test_dispatcher_has_no_turn_budget_param():
    """CQ-N1 tripwire: aggregate accounting must never return to the
    completion-ordered dispatch coroutine."""
    params = inspect.signature(dispatch_tool_use).parameters
    assert "turn_budget" not in params
