"""T4 -- result_fetch tool + ToolResultStorage.load_by_ids + placeholder rider.

Governing spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md sec-4.
An offloaded result must be retrievable by the model via (session-own)
tool_use_id, paged, without ever re-offloading; the offload placeholder must
tell the model the retrieval path exists.
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import _offload_placeholder, dispatch_tool_use
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.tools.result_fetch import ResultFetchTool


def _ctx(storage: ToolResultStorage | None, session: str = "rf-session") -> ToolContext:
    return ToolContext(
        session_id=session, agent_id="rf-agent", working_dir=".",
        result_storage=storage,
    )


def _storage() -> ToolResultStorage:
    return ToolResultStorage(Path(tempfile.mkdtemp(prefix="rf_")) / "results")


# -- load_by_ids ----------------------------------------------------------------

def test_load_by_ids_roundtrip_and_absent():
    st = _storage()
    st.store_result(session_id="s1", tool_use_id="tu1", content="hello body")
    assert st.load_by_ids("s1", "tu1") == "hello body"
    assert st.load_by_ids("s1", "missing") is None
    assert st.load_by_ids("other", "tu1") is None
    assert st.load_by_ids("s1", "../evil") is None      # sanitizer refuses
    assert st.load_by_ids("", "tu1") is None


# -- Tool contract ----------------------------------------------------------------

def test_class_contract_no_reoffload():
    tool = ResultFetchTool()
    assert tool.allow_offload is False
    assert tool.max_result_chars == 20_000
    assert tool.is_read_only({}) is True
    assert tool.is_concurrency_safe({}) is True


def test_fetch_roundtrip_single_page():
    st = _storage()
    ctx = _ctx(st)
    st.store_result(session_id=ctx.session_id, tool_use_id="tu_big", content="ABCDE")
    res = ResultFetchTool().execute({"tool_use_id": "tu_big"}, ctx)
    assert not res.is_error
    assert "ABCDE" in res.content
    assert "chars 0-5 of 5" in res.content
    assert "more=no" in res.content


def test_fetch_paging_and_clamp():
    st = _storage()
    ctx = _ctx(st)
    body = "X" * 30_000
    st.store_result(session_id=ctx.session_id, tool_use_id="tu_pg", content=body)
    tool = ResultFetchTool()

    first = tool.execute({"tool_use_id": "tu_pg"}, ctx)
    assert not first.is_error
    assert "chars 0-18000 of 30000" in first.content
    assert "more=yes" in first.content
    assert len(first.content) <= tool.max_result_chars  # never truncated by the cap

    second = tool.execute({"tool_use_id": "tu_pg", "offset": 18_000}, ctx)
    assert "chars 18000-30000 of 30000" in second.content
    assert "more=no" in second.content

    clamped = tool.execute({"tool_use_id": "tu_pg", "max_chars": 999_999}, ctx)
    assert "chars 0-18000 of 30000" in clamped.content  # clamped to the page cap


def test_fetch_offset_past_end_is_honest():
    st = _storage()
    ctx = _ctx(st)
    st.store_result(session_id=ctx.session_id, tool_use_id="tu_end", content="12345")
    res = ResultFetchTool().execute({"tool_use_id": "tu_end", "offset": 50}, ctx)
    assert not res.is_error
    assert "of 5" in res.content and "more=no" in res.content


def test_missing_id_and_missing_store_are_honest_errors():
    st = _storage()
    res = ResultFetchTool().execute({"tool_use_id": "never_stored"}, _ctx(st))
    assert res.is_error
    assert "no stored result" in res.content.lower()

    res2 = ResultFetchTool().execute({"tool_use_id": "x"}, _ctx(None))
    assert res2.is_error
    assert "store" in res2.content.lower()


def test_validate_rejects_bad_params():
    tool = ResultFetchTool()
    ctx = _ctx(None)
    assert tool.validate({}, ctx).result is False
    assert tool.validate({"tool_use_id": ""}, ctx).result is False
    assert tool.validate({"tool_use_id": "ok", "offset": -1}, ctx).result is False
    assert tool.validate({"tool_use_id": "ok", "max_chars": 0}, ctx).result is False
    assert tool.validate({"tool_use_id": "ok"}, ctx).result is True


def test_registry_surfaces_result_fetch_in_restricted_modes():
    """Symmetry with context_inspect's registry test (SPEC-review note)."""
    from server.engine_rebuild.tool_registry import build_session_registry
    for mode in ("code", "strict_chat", "plan"):
        reg = build_session_registry(SessionPermConfig(working_dir="."), mode=mode)
        assert "result_fetch" in reg, f"result_fetch missing in mode={mode}"


# -- Placeholder rider + end-to-end through the dispatcher ----------------------

def test_placeholder_mentions_retrieval_path():
    text = _offload_placeholder(12_345)
    assert "result_fetch" in text
    assert "tool_use_id" in text
    # Deterministic: bucketed size only, no exact count.
    assert "10000" in text and "12345" not in text


def test_end_to_end_offload_then_fetch_through_dispatcher():
    root = Path(tempfile.mkdtemp(prefix="rf_e2e_"))
    st = ToolResultStorage(root / "results")
    ctx = ToolContext(session_id="rf-e2e", agent_id="a", working_dir=str(root),
                      result_storage=st)

    from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult

    class _BigTool(BaseTool):
        @property
        def name(self) -> str:
            return "big_tool"

        def description(self) -> str:
            return "returns a large body"

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {}}

        def validate(self, params, c) -> ValidationResult:
            return ValidationResult.ok()

        def execute(self, params, c) -> ToolResult:
            return ToolResult(content="Z" * 12_000)

    big = _BigTool()
    fetch = ResultFetchTool()
    registry = {big.name: big, fetch.name: fetch}
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(root), yolo_mode=True,
        allowed_tool_ids=frozenset(registry.keys()),
    ))

    block, _ = asyncio.run(dispatch_tool_use(
        ToolUseBlock(tool_use_id="tu-e2e-1", name="big_tool", input={}),
        ctx, registry, perm, storage=st,
    ))
    assert block.storage_ref is not None and "result_fetch" in block.content

    fetched, _ = asyncio.run(dispatch_tool_use(
        ToolUseBlock(tool_use_id="tu-e2e-2", name="result_fetch",
                     input={"tool_use_id": "tu-e2e-1"}),
        ctx, registry, perm, storage=st,
    ))
    assert not fetched.is_error
    assert "Z" * 100 in fetched.content
    assert fetched.storage_ref is None  # allow_offload=False: never re-offloads
