"""
SB-1.1 kappa-prime regression tests -- tool_dispatcher async safety.

Guards the Stage-5 dispatch wrap (`asyncio.to_thread`) that prevents a
blocking synchronous tool from stalling the event loop under concurrent
dispatch. Pre-fix, two sync tools each sleeping 0.5s serialised to
~1.0s+ wall-clock; post-fix they overlap at ~0.5s.

Covers:
    * Concurrency overlap for two sync tools racing through asyncio.gather.
    * Sync-tool happy path returns the tool's ToolResult unchanged.
    * Async-def tool path is still awaited correctly after the wrap.
"""

from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use


class _BlockingSleepTool(BaseTool):
    """Synchronous tool whose execute() blocks the caller for `duration`."""

    def __init__(self, identifier: str, duration: float) -> None:
        self._identifier = identifier
        self._duration = duration

    @property
    def name(self) -> str:
        return self._identifier

    def description(self) -> str:
        return "Blocking sleep tool used only by the SB-1.1 regression test."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        time.sleep(self._duration)
        return ToolResult(content=f"slept {self._duration}s in {self._identifier}")


class _AsyncEchoTool(BaseTool):
    """Async-def tool whose execute() returns an awaitable ToolResult."""

    @property
    def name(self) -> str:
        return "async_echo"

    def description(self) -> str:
        return "Async echo tool used only by the SB-1.1 regression test."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {"payload": {"type": "string"}}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    async def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        await asyncio.sleep(0)  # yield to the loop to prove we're truly awaiting
        return ToolResult(content=f"echo:{params.get('payload', '')}")


def _make_context() -> ToolContext:
    return ToolContext(
        session_id="sb-1.1-test",
        agent_id="test-agent",
        working_dir=str(_PROJECT_ROOT),
    )


def _make_permission_engine(tool_names: list[str]) -> PermissionEngine:
    return PermissionEngine(
        SessionPermConfig(
            working_dir=str(_PROJECT_ROOT),
            yolo_mode=False,
            allowed_tool_ids=frozenset(tool_names),
        )
    )


class ToolDispatcherAsyncSafetyTests(unittest.TestCase):
    """Lock the kappa-prime fix: off-loop execution of sync tool work."""

    def test_two_sync_tools_overlap_under_asyncio_gather(self) -> None:
        """Concurrent dispatch of two 0.5s sync tools must overlap (< 0.9s).

        Pre-fix this test observed wall-clock >= 1.0s because the sync
        tool.execute() calls ran serially on the event loop. Post-fix the
        dispatcher hands each blocking call to asyncio.to_thread so both
        sleeps race in the default thread executor.
        """
        sleep_a = _BlockingSleepTool("sync_sleep_a", duration=0.5)
        sleep_b = _BlockingSleepTool("sync_sleep_b", duration=0.5)
        registry = {sleep_a.name: sleep_a, sleep_b.name: sleep_b}
        perm = _make_permission_engine([sleep_a.name, sleep_b.name])
        ctx = _make_context()

        call_a = ToolUseBlock(tool_use_id="a", name=sleep_a.name, input={})
        call_b = ToolUseBlock(tool_use_id="b", name=sleep_b.name, input={})

        async def _race() -> tuple[float, list]:
            start = time.perf_counter()
            pair = await asyncio.gather(
                dispatch_tool_use(call_a, ctx, registry, perm),
                dispatch_tool_use(call_b, ctx, registry, perm),
            )
            return time.perf_counter() - start, pair

        elapsed, results = asyncio.run(_race())

        self.assertLess(
            elapsed,
            0.9,
            msg=(
                f"Expected concurrent dispatch to overlap (< 0.9s); got "
                f"{elapsed:.3f}s. The event loop is being stalled by a sync "
                f"tool -- kappa-prime wrap is missing or regressed."
            ),
        )
        for block, log in results:
            self.assertFalse(block.is_error, msg=f"dispatch returned error: {block.content}")
            self.assertIsNone(log.error_reason)

    def test_sync_tool_returns_expected_result(self) -> None:
        """After the wrap, a trivial sync tool still returns its ToolResult."""
        tool = _BlockingSleepTool("sync_fast", duration=0.0)
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name])
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="sync-1", name=tool.name, input={})

        block, log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

        self.assertFalse(block.is_error)
        self.assertEqual(block.content, "slept 0.0s in sync_fast")
        self.assertIsNone(log.error_reason)
        self.assertEqual(log.tool_name, tool.name)

    def test_async_def_tool_is_still_awaited(self) -> None:
        """Async-def tools must still resolve via the isawaitable branch."""
        tool = _AsyncEchoTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name])
        ctx = _make_context()
        call = ToolUseBlock(
            tool_use_id="async-1",
            name=tool.name,
            input={"payload": "hello"},
        )

        block, log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

        self.assertFalse(block.is_error)
        self.assertEqual(block.content, "echo:hello")
        self.assertIsNone(log.error_reason)


if __name__ == "__main__":
    unittest.main()
