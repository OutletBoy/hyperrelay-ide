"""editchain-b -- a file written in a reply is on disk before the next non-staging tool runs.

Plan: docs/PLANS/ide-product/2026-11-18-editchain-b-a-file-written-is-there-for-the-next-command.md
Every test works in pytest's tmp_path; no network call, no model call.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import os
import threading
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

import server.engine_rebuild.agent_runner as runner_mod
from server.engine_rebuild import (
    approval_broker,
    mode_state,
    staging as staging_mod,
    stop_broker,
    tool_batch,
    turn_cancel,
)
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild.confinement.gate import ConfinementRefusal
from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.session_read_tracker import SessionReadTracker
from server.engine_rebuild.staging import StagingArea, StagingCommitError
from server.engine_rebuild.stream_events import (
    ApprovalRequestEvent,
    TextDelta,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnError,
    TurnResult,
)
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tools.bash_tool import BashTool
from server.engine_rebuild.tools.file_delete import FileDeleteTool
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_read import FileReadTool
from server.engine_rebuild.tools.file_write import FileWriteTool
from server.engine_rebuild.tools.glob_tool import GlobTool
from server.engine_rebuild.tools.grep_tool import GrepTool
from server.engine_rebuild.tools.powershell_tool import PowerShellTool
from server.engine_rebuild.tools.repl_tool import ReplTool
from server.engine_rebuild.workload import WorkloadKind
from server.routes import shared_state as _shared_state
from server.routes.engine_rebuild_revert_core import revert_last

ROOT = Path(__file__).resolve().parents[1]


@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    messages: tuple[dict, ...] = ()
    model_id: str = "claude-opus-5-5"
    provider: str = "anthropic"


def _turn_complete(stop_reason: str = "tool_use") -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="",
        thinking_text="",
        tool_calls=(),
        input_tokens=0,
        output_tokens=0,
        stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


def _patch_loop(turns: list[list[Any]]):
    idx = {"i": 0}

    async def _fake(_cfg) -> AsyncGenerator[Any, None]:
        cur = min(idx["i"], len(turns) - 1)
        idx["i"] += 1
        for ev in turns[cur]:
            yield ev

    return mock.patch.object(runner_mod, "run_agent_loop", _fake)


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch):
    relay_dir = tmp_path / "_relay_isolated"
    relay_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay_dir))
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", str(tmp_path / "_chats"), raising=False)
    monkeypatch.setattr(staging_mod, "_shadow_store", None)
    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: None)
    yield


@pytest.fixture
def sid():
    from server.engine_rebuild.session_read_tracker import get_default_tracker

    session = f"ecb-{uuid.uuid4().hex[:12]}"
    yield session
    get_default_edit_log().reset_session(session)
    get_default_tracker().reset_session(session)
    for tok in list(turn_cancel._by_id.values()):
        if tok.chat_id == session:
            turn_cancel.end(tok)
    turn_cancel.clear_pending(session)
    approval_broker.cancel_approval(session)


def _make_ctx(
    work_dir: Path,
    sid: str,
    *,
    parallel: bool = False,
    area: StagingArea | None = None,
    mode: str = "bypass",
) -> ToolContext:
    mode_state.set_mode(sid, mode)
    return ToolContext(
        session_id=sid,
        agent_id="agent-ecb",
        working_dir=str(work_dir),
        staging_area=StagingArea(work_dir) if area is None else area,
        enabled_features=frozenset({"parallel_tool_execution"}) if parallel else frozenset(),
    )


def _build_env(work_dir: Path, *, yolo: bool = True, extra_tools: dict[str, BaseTool] | None = None):
    perm_cfg = SessionPermConfig(working_dir=str(work_dir), yolo_mode=yolo)
    engine = PermissionEngine(perm_cfg)
    reg = build_session_registry(perm_cfg, mode="code")
    if extra_tools:
        reg.update(extra_tools)
    dispatcher = functools.partial(dispatch_tool_use, registry=reg, permission_engine=engine)
    return reg, dispatcher


def _run_reply(
    blocks: list[ToolUseBlock],
    ctx: ToolContext,
    dispatcher,
    registry: dict[str, BaseTool] | None,
) -> list[Any]:
    scripted = [[*blocks, _turn_complete("tool_use")], [_turn_complete("end_turn")]]

    async def _go() -> list[Any]:
        out: list[Any] = []
        with _patch_loop(scripted):
            async for ev in run_agent_session(_StubLoopConfig(), ctx, dispatcher, registry=registry):
                out.append(ev)
        return out

    return asyncio.run(_go())


def _tool_results(events: list[Any]) -> list[ToolResultBlock]:
    return [e for e in events if isinstance(e, ToolResultBlock)]


# ---------------------------------------------------------------------------
# F1, F3, F6 -- capability surface, extracted module, and lesson fragment
# ---------------------------------------------------------------------------


def test_stages_writes_capability_and_flush_operands():
    assert hasattr(BaseTool, "stages_writes"), "F1: BaseTool must define stages_writes(params)"
    for writer in (FileWriteTool(), FileEditTool(), FileDeleteTool()):
        assert writer.stages_writes({}) is True, writer.name
    for observer in (BashTool(), PowerShellTool(), FileReadTool(), GrepTool(), GlobTool(), ReplTool()):
        assert observer.stages_writes({}) is False, observer.name

    flush_path = ROOT / "server" / "engine_rebuild" / "staging_flush.py"
    assert flush_path.exists(), "F3: server/engine_rebuild/staging_flush.py must exist"
    from server.engine_rebuild import staging_flush

    assert runner_mod._commit_staged is staging_flush._commit_staged
    # Operand 1 of is_flush_point: current tool must stage writes.
    assert staging_flush.is_flush_point(BashTool(), {}, BashTool(), {}) is False
    assert staging_flush.is_flush_point(BashTool(), {}, None, None) is False
    # Operand 2 of is_flush_point: next tool must NOT stage writes.
    assert staging_flush.is_flush_point(FileWriteTool(), {}, FileEditTool(), {}) is False
    assert staging_flush.is_flush_point(FileEditTool(), {}, FileDeleteTool(), {}) is False
    # Both operands satisfied -> flush point.
    assert staging_flush.is_flush_point(FileWriteTool(), {}, BashTool(), {}) is True
    assert staging_flush.is_flush_point(FileWriteTool(), {}, None, None) is True
    assert staging_flush.is_flush_point(FileWriteTool(), {}, None, {"x": 1}) is True

    # agent_runner.py started at 696 lines and must end smaller than 696.
    runner_lines = len((ROOT / "server" / "engine_rebuild" / "agent_runner.py").read_text(encoding="utf-8").splitlines())
    assert runner_lines < 696, f"agent_runner.py must end smaller than 696 lines, got {runner_lines}"


def test_lesson_fragment_present():
    """F6: the lesson is on the record -- its fragment until the land folds it, then
    its LESSONS.md row (the fold deletes the fragment)."""
    frag = ROOT / "docs" / "PLANS" / "game-plans" / "lessons.d" / "editchain-flush-before-observers.md"
    if frag.exists():
        txt = frag.read_text(encoding="utf-8")
        for prefix in ("lesson:", "action:", "enforcer:", "status:"):
            assert prefix in txt, prefix
        assert "test_write_then_bash_sees_file" in txt
        return
    rows = (ROOT / "docs" / "PLANS" / "game-plans" / "LESSONS.md").read_text(encoding="utf-8").splitlines()
    assert any(r.startswith("| ") and "test_write_then_bash_sees_file" in r for r in rows), \
        "F6: the lesson must be a LESSONS.md row once its fragment is folded"


# ---------------------------------------------------------------------------
# Core user scenarios (RED-first trio: write->bash, write->read, delete->glob)
# ---------------------------------------------------------------------------


def test_write_then_bash_sees_file(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    ctx = _make_ctx(work, sid)
    reg, disp = _build_env(work)

    blocks = [
        ToolUseBlock("tu_w", "file_write", {"path": "hello.txt", "content": "hello from reply\n"}),
        ToolUseBlock("tu_b", "bash", {"command": "cat hello.txt"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 2
    assert not results[0].is_error, results[0].content
    assert not results[1].is_error, results[1].content
    assert "hello from reply" in results[1].content


def test_write_then_read_sees_text(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    existing = work / "note.txt"
    existing.write_text("before\n", encoding="utf-8")
    ctx = _make_ctx(work, sid)
    ctx.recently_read_paths.add(str(existing.absolute()))
    reg, disp = _build_env(work)

    blocks = [
        ToolUseBlock("tu_w1", "file_write", {"path": "note.txt", "content": "after\n"}),
        ToolUseBlock("tu_r1", "file_read", {"path": "note.txt"}),
        ToolUseBlock("tu_w2", "file_write", {"path": "created.txt", "content": "brand new\n"}),
        ToolUseBlock("tu_r2", "file_read", {"path": "created.txt"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 4
    assert not results[1].is_error and "after" in results[1].content and "before" not in results[1].content
    assert not results[3].is_error and "brand new" in results[3].content


def test_delete_then_glob(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    keep = work / "keep.txt"
    gone = work / "gone.txt"
    keep.write_text("stay\n", encoding="utf-8")
    gone.write_text("leave\n", encoding="utf-8")
    ctx = _make_ctx(work, sid)
    ctx.recently_read_paths.add(str(gone.absolute()))
    reg, disp = _build_env(work)

    blocks = [
        ToolUseBlock("tu_d", "file_delete", {"path": "gone.txt"}),
        ToolUseBlock("tu_g", "glob", {"pattern": "*.txt"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 2
    assert not results[0].is_error, results[0].content
    assert not results[1].is_error, results[1].content
    assert "keep.txt" in results[1].content
    assert "gone.txt" not in results[1].content


# ---------------------------------------------------------------------------
# Inputs table & F2-F5 rules
# ---------------------------------------------------------------------------


def test_last_tool_flush_unchanged(tmp_path: Path, sid: str, monkeypatch):
    work = tmp_path / "ws"
    work.mkdir()
    commits: list[int] = []
    real_commit = StagingArea.commit

    def _counted(self):
        commits.append(len(self))
        return real_commit(self)

    monkeypatch.setattr(StagingArea, "commit", _counted)
    ctx = _make_ctx(work, sid)
    reg, disp = _build_env(work)

    blocks = [
        ToolUseBlock("tu_1", "file_write", {"path": "a.py", "content": "x = 1\ny = 2\n"}),
        ToolUseBlock("tu_2", "file_edit", {"path": "a.py", "old_str": "y = 2", "new_str": "y = 20"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 2 and all(not r.is_error for r in results)
    assert commits == [2], "contiguous run of file tools ending the reply commits once"
    assert (work / "a.py").read_text(encoding="utf-8") == "x = 1\ny = 20\n"
    assert (ROOT / "server" / "engine_rebuild" / "staging_flush.py").exists()


def test_malformed_next_params_flushes(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    ctx = _make_ctx(work, sid)
    reg, base_disp = _build_env(work)
    disk_when_second_started: list[bool] = []

    async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None):
        if tu.tool_use_id == "tu_bad":
            disk_when_second_started.append((work / "m.txt").exists())
            from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

            return (
                ToolResultBlock(tool_use_id=tu.tool_use_id, content="bad params", is_error=True),
                DispatchLogEntry(tool_name=tu.name, duration_ms=0.1, is_error=True, content_size=10),
            )
        return await base_disp(tu, c, approved_ids=approved_ids)

    blocks = [
        ToolUseBlock("tu_w", "file_write", {"path": "m.txt", "content": "flushed\n"}),
        ToolUseBlock("tu_bad", "file_edit", "not-a-dict"),  # type: ignore[arg-type]
    ]
    _run_reply(blocks, ctx, _spy_disp, reg)
    assert disk_when_second_started == [True], "malformed next_params must trigger flush before next tool"

    from server.engine_rebuild import staging_flush

    for bad in (None, "corrupt", 42, ["list"]):
        assert staging_flush.is_flush_point(FileWriteTool(), {}, FileEditTool(), bad) is True


def test_flush_count_per_run(tmp_path: Path, sid: str, monkeypatch):
    work = tmp_path / "ws"
    work.mkdir()
    commits: list[int] = []
    real_commit = StagingArea.commit

    def _counted(self):
        commits.append(len(self))
        return real_commit(self)

    monkeypatch.setattr(StagingArea, "commit", _counted)
    reg, disp = _build_env(work)

    # 1. write, bash, write -> two commits of 1 op each.
    ctx_short = _make_ctx(work, sid)
    short_blocks = [
        ToolUseBlock("s1", "file_write", {"path": "s1.txt", "content": "1\n"}),
        ToolUseBlock("s2", "bash", {"command": "cat s1.txt"}),
        ToolUseBlock("s3", "file_write", {"path": "s2.txt", "content": "2\n"}),
    ]
    short_res = _tool_results(_run_reply(short_blocks, ctx_short, disp, reg))
    assert not short_res[1].is_error and "1" in short_res[1].content
    assert commits == [1, 1]

    # 2. A reply of 25 tools: 5 file-tool runs of sizes [3, 4, 5, 6, 1] separated by observers.
    commits.clear()
    ctx_25 = _make_ctx(work, f"{sid}-25")
    blocks_25: list[ToolUseBlock] = []
    file_idx = 0
    pattern = [
        ("w", 3), ("r", 2), ("w", 4), ("g", 1),
        ("w", 5), ("r", 2), ("w", 6), ("b", 1), ("w", 1),
    ]
    for kind, count in pattern:
        for _ in range(count):
            tid = f"t25_{len(blocks_25)}"
            if kind == "w":
                file_idx += 1
                blocks_25.append(ToolUseBlock(tid, "file_write", {"path": f"f{file_idx}.txt", "content": f"v{file_idx}\n"}))
            elif kind == "r":
                blocks_25.append(ToolUseBlock(tid, "file_read", {"path": f"f{file_idx}.txt"}))
            elif kind == "g":
                blocks_25.append(ToolUseBlock(tid, "glob", {"pattern": "f*.txt"}))
            else:
                blocks_25.append(ToolUseBlock(tid, "bash", {"command": f"cat f{file_idx}.txt"}))
    assert len(blocks_25) == 25
    res_25 = _tool_results(_run_reply(blocks_25, ctx_25, disp, reg))
    assert len(res_25) == 25 and all(not r.is_error for r in res_25)
    assert commits == [3, 4, 5, 6, 1]


def test_unknown_tool_flushes(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    seen_on_disk: list[tuple[str, bool]] = []

    class _AddonObserver(BaseTool):
        @property
        def name(self) -> str:
            return "mcp_addon_probe"

        def description(self) -> str:
            return "addon probe"

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {}}

        def non_path_class(self) -> str:
            return "probe takes no parameters"

        def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
            return ValidationResult.ok()

        def is_read_only(self, params: dict) -> bool:
            return True

        def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
            seen_on_disk.append(("addon", (Path(ctx.working_dir) / "a.txt").exists()))
            return ToolResult(content="addon ok")

    ctx = _make_ctx(work, sid)
    reg, base_disp = _build_env(work, extra_tools={"mcp_addon_probe": _AddonObserver()})

    async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None):
        if tu.name == "unregistered_tool":
            seen_on_disk.append(("unregistered", (Path(c.working_dir) / "b.txt").exists()))
        return await base_disp(tu, c, approved_ids=approved_ids)

    blocks = [
        ToolUseBlock("u1", "file_write", {"path": "a.txt", "content": "A\n"}),
        ToolUseBlock("u2", "mcp_addon_probe", {}),
        ToolUseBlock("u3", "file_write", {"path": "b.txt", "content": "B\n"}),
        ToolUseBlock("u4", "unregistered_tool", {}),
    ]
    _run_reply(blocks, ctx, _spy_disp, reg)
    assert seen_on_disk == [("addon", True), ("unregistered", True)]


def test_capability_error_flushes(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    saw_file: list[bool] = []

    class _RaisingCapTool(BaseTool):
        @property
        def name(self) -> str:
            return "raising_cap_probe"

        def description(self) -> str:
            return "raises in stages_writes"

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {}}

        def non_path_class(self) -> str:
            return "no parameters"

        def stages_writes(self, params: dict) -> bool:
            raise RuntimeError("capability boom")

        def is_read_only(self, params: dict) -> bool:
            return True

        def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
            return ValidationResult.ok()

        def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
            saw_file.append((Path(ctx.working_dir) / "cap.txt").exists())
            return ToolResult(content="ran after flush")

    ctx = _make_ctx(work, sid)
    reg, disp = _build_env(work, extra_tools={"raising_cap_probe": _RaisingCapTool()})
    blocks = [
        ToolUseBlock("c1", "file_write", {"path": "cap.txt", "content": "safe\n"}),
        ToolUseBlock("c2", "raising_cap_probe", {}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 2 and not results[1].is_error
    assert saw_file == [True]


def test_empty_area_no_commit(tmp_path: Path, sid: str, monkeypatch):
    work = tmp_path / "ws"
    work.mkdir()
    unread = work / "unread.txt"
    unread.write_text("keep\n", encoding="utf-8")

    commits: list[int] = []
    real_commit = StagingArea.commit
    monkeypatch.setattr(StagingArea, "commit", lambda self: commits.append(len(self)) or real_commit(self))

    area = StagingArea(work)
    ctx = _make_ctx(work, sid, area=area)
    reg, base_disp = _build_env(work)
    seen_areas: list[StagingArea] = []

    async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None):
        seen_areas.append(c.staging_area)
        return await base_disp(tu, c, approved_ids=approved_ids)

    blocks = [
        # Blocked by prior-read gate -> stages nothing (area stays empty).
        ToolUseBlock("e1", "file_edit", {"path": "unread.txt", "old_str": "keep", "new_str": "drop"}),
        ToolUseBlock("e2", "file_read", {"path": "unread.txt"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, _spy_disp, reg))
    assert results[0].is_error and not results[1].is_error
    assert commits == [], "empty staging area must never call commit()"
    assert len(seen_areas) == 2 and seen_areas[0] is area and seen_areas[1] is area

    assert (ROOT / "server" / "engine_rebuild" / "staging_flush.py").exists()
    from server.engine_rebuild import staging_flush

    same_ctx, err = staging_flush.flush_staged(ctx)
    assert err is None and same_ctx.staging_area is area


def test_sealed_area_heals_at_flush(tmp_path: Path, sid: str):
    """A sealed area (rolled back, or shared and committed elsewhere) is replaced at the flush,
    so later file writes in the session never hit StagingSealedError (spec review nit 1)."""
    from server.engine_rebuild import staging_flush

    work = tmp_path / "ws"
    work.mkdir()
    area = StagingArea(work)
    area.rollback()
    assert area.is_sealed() and len(area) == 0
    ctx = _make_ctx(work, sid, area=area)
    out_ctx, err = staging_flush.flush_staged(ctx)
    assert err is None
    assert out_ctx.staging_area is not area and not out_ctx.staging_area.is_sealed()


def test_fresh_area_after_flush(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    first_area = StagingArea(work)
    ctx = _make_ctx(work, sid, area=first_area)
    reg, base_disp = _build_env(work)
    seen_areas: list[tuple[str, StagingArea, bool]] = []

    async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None):
        seen_areas.append((tu.name, c.staging_area, c.staging_area.is_sealed()))
        return await base_disp(tu, c, approved_ids=approved_ids)

    blocks = [
        ToolUseBlock("f1", "file_write", {"path": "one.txt", "content": "1\n"}),
        ToolUseBlock("f2", "file_read", {"path": "one.txt"}),
        ToolUseBlock("f3", "file_write", {"path": "two.txt", "content": "2\n"}),
        ToolUseBlock("f4", "file_edit", {"path": "two.txt", "old_str": "2", "new_str": "22"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, _spy_disp, reg))
    assert len(results) == 4 and all(not r.is_error for r in results)
    assert first_area.is_sealed() is True
    assert seen_areas[0][1] is first_area
    second_area = seen_areas[1][1]
    assert second_area is not first_area
    assert seen_areas[2][1] is second_area and seen_areas[2][2] is False
    assert seen_areas[3][1] is second_area and seen_areas[3][2] is False
    assert second_area.is_sealed() is True
    assert (work / "two.txt").read_text(encoding="utf-8") == "22\n"


def test_flush_failure_ends_reply(tmp_path: Path, sid: str, monkeypatch):
    work = tmp_path / "ws"
    work.mkdir()

    for code, exc_factory in (
        (
            "staging_commit_failed",
            lambda p: StagingCommitError(failed_path=p, cause=OSError("disk full"), rolled_back=True),
        ),
        (
            "confinement_refused",
            lambda p: ConfinementRefusal(path=str(p), reason="secret path blocked"),
        ),
    ):
        monkeypatch.setattr(StagingArea, "commit", lambda self, f=exc_factory: (_ for _ in ()).throw(f(self.working_dir / "x.txt")))
        ctx = _make_ctx(work, f"{sid}-{code}")
        reg, base_disp = _build_env(work)
        dispatched: list[str] = []

        async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None, d=dispatched):
            d.append(tu.tool_use_id)
            return await base_disp(tu, c, approved_ids=approved_ids)

        blocks = [
            ToolUseBlock("w1", "file_write", {"path": "x.txt", "content": "boom\n"}),
            ToolUseBlock("b2", "bash", {"command": "echo must-not-run"}),
        ]
        events = _run_reply(blocks, ctx, _spy_disp, reg)
        assert dispatched == ["w1"], f"{code}: later tool must not run after mid-reply flush failure"
        assert _tool_results(events) == [], f"{code}: failed flush replaces the file tool's result"
        errors = [e for e in events if isinstance(e, TurnError)]
        assert len(errors) == 1 and errors[0].code == code
        assert "x.txt" in errors[0].message


def test_stop_after_flush(tmp_path: Path, sid: str, monkeypatch):
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.routes.engine_rebuild_stream import run_sse_loop

    work = tmp_path / "ws"
    work.mkdir()
    chat_path = tmp_path / "_chats" / "stop_flush.json"
    chat_path.parent.mkdir(parents=True, exist_ok=True)
    chat_path.write_text("[]", encoding="utf-8")

    reg, base_disp = _build_env(work)
    bash_ran: list[str] = []

    async def _spy_disp(tu: ToolUseBlock, c: ToolContext, *, approved_ids=None):
        if tu.name == "bash":
            bash_ran.append(tu.tool_use_id)
        return await base_disp(tu, c, approved_ids=approved_ids)

    calls = [
        [
            ToolUseBlock("sf_w", "file_write", {"path": "kept.txt", "content": "flushed before stop\n"}),
            ToolUseBlock("sf_b", "bash", {"command": "echo should-not-start"}),
        ],
        [TextDelta(text="never")],
    ]
    sent_calls = {"n": 0}

    async def _fake_stream(_ctx):
        i = sent_calls["n"]
        sent_calls["n"] += 1
        for item in calls[min(i, len(calls) - 1)]:
            yield item

    monkeypatch.setattr(runner_mod, "run_agent_loop", lambda cfg: real_loop(cfg, stream_fn=_fake_stream))

    frames: list[str] = []
    disk_when_stop_pressed: list[bool] = []
    commits: list[int] = []
    real_commit = StagingArea.commit
    monkeypatch.setattr(StagingArea, "commit", lambda self: commits.append(len(self)) or real_commit(self))

    class _Writer:
        def write(self, raw: bytes) -> None:
            txt = raw.decode("utf-8")
            frames.append(txt)
            # Press Stop the instant file_write's tool_result frame hits the wire
            # (right between the mid-reply flush and bash).
            if "staged write" in txt and not disk_when_stop_pressed:
                disk_when_stop_pressed.append((work / "kept.txt").exists())
                stop_broker.set_stop(sid)

        def flush(self) -> None:
            pass

    handler = mock.MagicMock()
    handler.wfile = _Writer()

    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec

    cc = PromptCompilationConfig(
        agent_name="Claude",
        agent_id="claude",
        provider="anthropic",
        model="claude-opus-5-5",
        project_root=str(work),
        relay_dir=str(tmp_path / "_relay_isolated"),
        enabled_tools=(),
        session_context={},
    )
    loop_cfg = AgentLoopConfig(
        compilation_config=cc,
        model_config=get_model_config("claude-opus-5-5"),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        effort_level=EffortLevel.HIGH,
        workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "write then run"},),
        enabled_tools=(),
        session_id=sid,
        api_key="sk-fake",
    )
    ctx = _make_ctx(work, sid)
    parts, _eid, _gone, stopped = run_sse_loop(
        handler, loop_cfg, ctx, _spy_disp, chat_path=chat_path,
        agent_name="Claude", agent_id="claude", registry=reg,
    )
    assert stopped is True
    assert disk_when_stop_pressed == [True], "file must already be flushed before sf_w's result frame"
    assert commits == [1], "flushed once before Stop, never re-committed"
    assert (work / "kept.txt").read_text(encoding="utf-8") == "flushed before stop\n"
    assert bash_ran == [], "Stop after flush must start nothing more"
    by_id = {p["tool_use_id"]: p["content"] for p in parts if p.get("type") == "tool_result"}
    assert by_id.get("sf_b") == turn_cancel.NOT_RUN


# ---------------------------------------------------------------------------
# Remaining Edge-case hunt tests
# ---------------------------------------------------------------------------


def test_undo_across_flushes(tmp_path: Path, sid: str):
    target = tmp_path / "chain.py"
    target.write_text("v = 0\n", encoding="utf-8")
    ctx = _make_ctx(tmp_path, sid)
    ctx.recently_read_paths.add(str(target.absolute()))
    reg, disp = _build_env(tmp_path)

    blocks = [
        ToolUseBlock("u_e1", "file_edit", {"path": "chain.py", "old_str": "v = 0", "new_str": "v = 1"}),
        ToolUseBlock("u_b", "bash", {"command": "cat chain.py"}),
        ToolUseBlock("u_e2", "file_edit", {"path": "chain.py", "old_str": "v = 1", "new_str": "v = 2"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert len(results) == 3 and all(not r.is_error for r in results)
    assert "v = 1" in results[1].content
    assert target.read_text(encoding="utf-8") == "v = 2\n"

    # Undo the whole turn newest first: commit 2 reverts to v = 1, commit 1 reverts to v = 0.
    chats_dir = str(tmp_path / "_chats")
    r_newest = revert_last(sid, str(target), str(tmp_path), chats_dir)
    assert r_newest.reverted is True, r_newest.error
    assert target.read_text(encoding="utf-8") == "v = 1\n"

    r_older = revert_last(sid, str(target), str(tmp_path), chats_dir)
    assert r_older.reverted is True, r_older.error
    assert target.read_text(encoding="utf-8") == "v = 0\n"


def test_parallel_group_after_write(tmp_path: Path, sid: str, monkeypatch):
    work = tmp_path / "ws"
    work.mkdir()
    parallel_batches_seen: list[list[str]] = []
    real_exec_parallel = tool_batch.execute_batch_parallel

    async def _recording_parallel(batch, dispatch, *, cap):
        parallel_batches_seen.append([tu.name for tu in batch])
        return await real_exec_parallel(batch, dispatch, cap=cap)

    monkeypatch.setattr(runner_mod, "execute_batch_parallel", _recording_parallel)

    ctx = _make_ctx(work, sid, parallel=True)
    reg, disp = _build_env(work)
    blocks = [
        ToolUseBlock("p_w", "file_write", {"path": "par.txt", "content": "parallel-visible\n"}),
        ToolUseBlock("p_r", "file_read", {"path": "par.txt"}),
        ToolUseBlock("p_g", "glob", {"pattern": "*.txt"}),
    ]
    results = _tool_results(_run_reply(blocks, ctx, disp, reg))
    assert parallel_batches_seen == [["file_read", "glob"]]
    assert len(results) == 3 and all(not r.is_error for r in results)
    assert "parallel-visible" in results[1].content
    assert "par.txt" in results[2].content


def test_write_then_ask_card(tmp_path: Path, sid: str):
    work = tmp_path / "ws"
    work.mkdir()
    ctx = _make_ctx(work, sid, mode="code")
    reg, disp = _build_env(work, yolo=False)

    blocks = [
        ToolUseBlock("a_w", "file_write", {"path": "manual.txt", "content": "on disk while deciding\n"}),
        ToolUseBlock("a_b", "bash", {"command": "cp manual.txt copied.txt && cat copied.txt"}),
    ]
    scripted = [[*blocks, _turn_complete("tool_use")], [_turn_complete("end_turn")]]
    disk_at_each_card: list[tuple[str, bool, str]] = []

    async def _drive() -> list[Any]:
        out: list[Any] = []
        with _patch_loop(scripted):
            async for ev in run_agent_session(_StubLoopConfig(), ctx, disp, registry=reg):
                out.append(ev)
                if isinstance(ev, ApprovalRequestEvent):
                    target = work / "manual.txt"
                    exists = target.exists()
                    body = target.read_text(encoding="utf-8") if exists else ""
                    disk_at_each_card.append((ev.tool_name, exists, body))
                    approval_broker.resolve_decision(sid, {"action": "accept"})
        return out

    events = asyncio.run(_drive())
    results = _tool_results(events)
    assert disk_at_each_card == [
        ("file_write", False, ""),
        ("bash", True, "on disk while deciding\n"),
    ]
    assert len(results) == 2 and all(not r.is_error for r in results)
    assert "on disk while deciding" in results[1].content
