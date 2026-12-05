"""
SB-3.11 (Cluster 6 V2 / I4) regression -- tool_dispatcher error recovery.

Locks the never-raises contract documented at
``server/engine_rebuild/tool_dispatcher.py`` line 5: every internal failure
inside ``dispatch_tool_use`` must be converted into an ``is_error=True``
``ToolResultBlock`` plus a ``DispatchLogEntry`` whose ``error_reason`` is
one of the documented sentinel strings. A regression here would cause the
agent loop to receive a bare exception instead of a typed tool_result,
which the SSE consumer cannot render and the conversation ledger cannot
append, producing a hung session for the model.

Coverage matrix (one regression per pipeline-stage exit):
    Stage 1 -- registry miss              ->  reason="registry_miss"
    Stage 2 -- permission BLOCK            ->  reason="permission_block"
    Stage 2 -- permission ASK_USER         ->  reason="permission_ask_user"
    Stage 3 -- structured-schema fail      ->  reason="schema_fail"
    Stage 4 -- validate() returns False    ->  reason="validate_fail"
    Stage 4 -- validate() raises           ->  reason="execute_raise"
    Stage 5 -- execute() raises (sync)     ->  reason="execute_raise"
    Stage 5 -- execute() raises (async)    ->  reason="execute_raise"
    Stage 7 -- storage offload raises      ->  fall-through, is_error=False

Each case asserts:
    1. ``dispatch_tool_use`` did not raise (awaited cleanly).
    2. Returned ``ToolResultBlock.is_error`` matches the expected polarity.
    3. Returned ``DispatchLogEntry.error_reason`` matches the documented
       sentinel for that stage.
    4. ``DispatchLogEntry.duration_ms`` is a finite positive float.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from typing import Any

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
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.tools.structured_output_tool import StructuredOutputTool


# ----------------------------------------------------------------------
# Test doubles
# ----------------------------------------------------------------------

class _NoopOkTool(BaseTool):
    """Validates ok, executes returning a small content payload."""

    def __init__(self, identifier: str = "noop_ok") -> None:
        self._identifier = identifier

    @property
    def name(self) -> str:
        return self._identifier

    def description(self) -> str:
        return "Sentinel tool for SB-3.11 regression coverage."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="ok")


class _ValidateFalseTool(_NoopOkTool):
    """validate() returns a failing ValidationResult with a message."""

    def __init__(self) -> None:
        super().__init__("validate_false_tool")

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult(result=False, message="param 'x' is missing")


class _ValidateRaisesTool(_NoopOkTool):
    """validate() raises an exception."""

    def __init__(self) -> None:
        super().__init__("validate_raises_tool")

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        raise RuntimeError("validate exploded")


class _ExecuteRaisesSyncTool(_NoopOkTool):
    """Sync execute() raises."""

    def __init__(self) -> None:
        super().__init__("execute_raises_sync_tool")

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        raise RuntimeError("sync execute exploded")


class _ExecuteRaisesAsyncTool(_NoopOkTool):
    """async execute() raises after yielding control to the loop."""

    def __init__(self) -> None:
        super().__init__("execute_raises_async_tool")

    async def execute(self, params: dict, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        await asyncio.sleep(0)
        raise RuntimeError("async execute exploded")


class _LargeResultTool(_NoopOkTool):
    """Returns a content payload large enough to trigger storage offload."""

    def __init__(self, size: int = 50_000) -> None:
        super().__init__("large_result_tool")
        self._size = size

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="A" * self._size)


class _RaisingStorage(ToolResultStorage):
    """ToolResultStorage subclass whose store_result always raises."""

    def __init__(self) -> None:
        # Parent class needs a directory; use the project root which always exists.
        super().__init__(_PROJECT_ROOT)

    def store_result(self, *, session_id: str, tool_use_id: str, content: str):  # type: ignore[override]
        raise OSError("storage offload exploded")


# ----------------------------------------------------------------------
# Fixture helpers
# ----------------------------------------------------------------------

def _make_context() -> ToolContext:
    return ToolContext(
        session_id="sb-3.11-test",
        agent_id="test-agent",
        working_dir=str(_PROJECT_ROOT),
    )


def _make_permission_engine(
    tool_names: list[str], *, yolo: bool = False
) -> PermissionEngine:
    return PermissionEngine(
        SessionPermConfig(
            working_dir=str(_PROJECT_ROOT),
            yolo_mode=yolo,
            allowed_tool_ids=frozenset(tool_names),
        )
    )


def _make_default_permission_engine() -> PermissionEngine:
    """Permission engine with empty allow-list (used for ASK_USER and BLOCK paths)."""
    return PermissionEngine(
        SessionPermConfig(
            working_dir=str(_PROJECT_ROOT),
            yolo_mode=False,
            allowed_tool_ids=frozenset(),
        )
    )


class _BashStubTool(_NoopOkTool):
    """A registered tool with the literal name 'bash'.

    The permission engine routes any ``tool_name == "bash"`` payload through
    the bash classifier, which inspects ``params['command']`` against the
    DANGEROUS_PATTERNS table. Passing ``rm -rf`` produces a BLOCK decision
    deterministically -- this is the cleanest reproducer for Stage 2 BLOCK
    short-circuit coverage that does not depend on host-specific path
    resolution.
    """

    def __init__(self) -> None:
        super().__init__("bash")


# ----------------------------------------------------------------------
# Regression suite
# ----------------------------------------------------------------------

class ToolDispatcherErrorRecoveryTests(unittest.TestCase):
    """Lock the never-raises contract across every short-circuit exit."""

    # -- helper assertions ----------------------------------------------------

    def _assert_error_block(
        self,
        block,
        log,
        *,
        expected_reason: str,
        expected_tool_name: str,
    ) -> None:
        """Centralised assertion for every error-path case."""
        self.assertTrue(
            block.is_error,
            msg=f"expected is_error=True, content={block.content!r}",
        )
        self.assertEqual(log.error_reason, expected_reason)
        self.assertEqual(log.tool_name, expected_tool_name)
        self.assertTrue(log.is_error)
        self.assertGreaterEqual(log.duration_ms, 0.0)
        self.assertTrue(isinstance(log.duration_ms, float))
        # Content must be a non-empty model-facing string so the agent
        # can route it back as a tool_result without a downstream null check.
        self.assertIsInstance(block.content, str)
        self.assertGreater(len(block.content), 0)

    # -- Stage 1: registry miss ----------------------------------------------

    def test_stage1_registry_miss_yields_error_block(self) -> None:
        """An unknown tool name produces error_reason='registry_miss'."""
        registry: dict[str, BaseTool] = {}
        perm = _make_permission_engine([])
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="r1", name="not_in_registry", input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="registry_miss",
            expected_tool_name="not_in_registry",
        )

    # -- Stage 2: permission BLOCK -------------------------------------------

    def test_stage2_permission_block_yields_error_block(self) -> None:
        """A BLOCK decision produces error_reason='permission_block'.

        Uses the literal name 'bash' to route through the engine's bash
        classifier with a payload that matches a categorical danger
        pattern (rm -rf). This is host-independent: the danger-pattern
        table is intrinsic to the engine, not a function of the
        filesystem.
        """
        tool = _BashStubTool()
        registry = {tool.name: tool}
        perm = _make_default_permission_engine()
        ctx = _make_context()
        call = ToolUseBlock(
            tool_use_id="b1", name=tool.name,
            input={"command": "rm -rf /tmp/sb_3_11_block_target"},
        )

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="permission_block",
            expected_tool_name=tool.name,
        )

    # -- Stage 2: permission ASK_USER ----------------------------------------

    def test_stage2_permission_ask_user_yields_error_block(self) -> None:
        """ASK_USER without yolo produces error_reason='permission_ask_user'."""
        tool = _NoopOkTool("ask_user_tool")
        registry = {tool.name: tool}
        # An empty allow-list with yolo=False on a non-read-only tool
        # surfaces as ASK_USER per PermissionEngine classification.
        perm = PermissionEngine(
            SessionPermConfig(
                working_dir=str(_PROJECT_ROOT),
                yolo_mode=False,
                allowed_tool_ids=frozenset(),
            )
        )
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="a1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="permission_ask_user",
            expected_tool_name=tool.name,
        )

    # -- Stage 3: structured-output schema validation -----------------------

    def test_stage3_schema_fail_yields_error_block(self) -> None:
        """A StructuredOutputTool whose payload misses its schema produces
        error_reason='schema_fail' and surfaces the validator's message."""

        class _FixedStructuredOutputTool(StructuredOutputTool):
            """StructuredOutputTool with a schema baked in for the test."""

            def __init__(self) -> None:
                super().__init__()
                self._output_schema = {  # type: ignore[assignment]
                    "type": "object",
                    "required": ["needed_field"],
                    "properties": {"needed_field": {"type": "string"}},
                }

        tool = _FixedStructuredOutputTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        # Payload missing the required field triggers jsonschema.validate to raise.
        call = ToolUseBlock(tool_use_id="s1", name=tool.name, input={"other": 1})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="schema_fail",
            expected_tool_name=tool.name,
        )

    # -- Stage 4: validate() returns False ----------------------------------

    def test_stage4_validate_returns_false_yields_error_block(self) -> None:
        """validate()=False produces error_reason='validate_fail' and
        passes the ValidationResult.message back through."""
        tool = _ValidateFalseTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="v1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="validate_fail",
            expected_tool_name=tool.name,
        )
        self.assertIn("param 'x' is missing", block.content)

    # -- Stage 4: validate() raises an exception ----------------------------

    def test_stage4_validate_raises_yields_error_block(self) -> None:
        """validate() raising produces error_reason='execute_raise'.

        Note: the validate-stage label reports 'execute_raise' rather than
        a more precise 'validate_raise'. This is a known cosmetic
        inconsistency documented in tool-dispatcher.md and intentionally
        preserved here as the regression baseline.
        """
        tool = _ValidateRaisesTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="vr1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="execute_raise",
            expected_tool_name=tool.name,
        )

    # -- Stage 5: execute() raises (sync path) ------------------------------

    def test_stage5_execute_raises_sync_yields_error_block(self) -> None:
        """A sync execute() that raises produces error_reason='execute_raise'."""
        tool = _ExecuteRaisesSyncTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="es1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="execute_raise",
            expected_tool_name=tool.name,
        )

    # -- Stage 5: execute() raises (async path) -----------------------------

    def test_stage5_execute_raises_async_yields_error_block(self) -> None:
        """An async execute() that raises produces error_reason='execute_raise'.

        This guards the second-await branch (line 163) which unwraps
        awaitables returned from ``asyncio.to_thread``. A regression that
        let the inner exception escape would propagate up the call stack.
        """
        tool = _ExecuteRaisesAsyncTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="ea1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(call, ctx, registry, perm)
        )

        self._assert_error_block(
            block, log,
            expected_reason="execute_raise",
            expected_tool_name=tool.name,
        )

    # -- Stage 7: storage offload raises (non-fatal fall-through) -----------

    def test_stage7_storage_failure_falls_through_with_success_block(self) -> None:
        """A storage.store_result() that raises must NOT poison the dispatch.

        Storage offload is a non-fatal optimisation -- a failure logs a
        warning and falls through using the already-bounded content. The
        returned block must be is_error=False and the log entry must
        report error_reason=None.
        """
        tool = _LargeResultTool(size=20_000)
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        storage = _RaisingStorage()
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="st1", name=tool.name, input={})

        block, log = asyncio.run(
            dispatch_tool_use(
                call, ctx, registry, perm, storage,
                large_result_threshold=10_000,
            )
        )

        self.assertFalse(block.is_error)
        self.assertIsNone(log.error_reason)
        self.assertEqual(log.tool_name, tool.name)
        # Content was NOT rewritten to a storage reference because offload failed.
        self.assertNotIn("Tool result was stored on disk", block.content)

    # -- Pan-pipeline contract: never raises -------------------------------

    def test_dispatcher_never_raises_across_every_failure_mode(self) -> None:
        """Iterate every modeled failure mode -- no awaited call may raise."""
        cases: list[tuple[str, BaseTool | None, PermissionEngine, dict, str]] = []

        ok_tool = _NoopOkTool()
        validate_false = _ValidateFalseTool()
        validate_raises = _ValidateRaisesTool()
        execute_sync_raises = _ExecuteRaisesSyncTool()
        execute_async_raises = _ExecuteRaisesAsyncTool()

        # registry miss
        cases.append((
            "registry_miss",
            None,
            _make_permission_engine([]),
            {},
            "missing_tool",
        ))
        # permission BLOCK -- bash classifier with dangerous pattern
        bash_stub = _BashStubTool()
        cases.append((
            "permission_block",
            bash_stub,
            _make_default_permission_engine(),
            {"command": "rm -rf /tmp/sb_3_11_block_target"},
            bash_stub.name,
        ))
        # permission ASK_USER
        cases.append((
            "permission_ask_user",
            ok_tool,
            PermissionEngine(SessionPermConfig(
                working_dir=str(_PROJECT_ROOT),
                yolo_mode=False,
                allowed_tool_ids=frozenset(),
            )),
            {},
            ok_tool.name,
        ))
        # validate fail
        cases.append((
            "validate_fail",
            validate_false,
            _make_permission_engine([validate_false.name], yolo=True),
            {},
            validate_false.name,
        ))
        # validate raises
        cases.append((
            "execute_raise:validate",
            validate_raises,
            _make_permission_engine([validate_raises.name], yolo=True),
            {},
            validate_raises.name,
        ))
        # execute sync raises
        cases.append((
            "execute_raise:sync",
            execute_sync_raises,
            _make_permission_engine([execute_sync_raises.name], yolo=True),
            {},
            execute_sync_raises.name,
        ))
        # execute async raises
        cases.append((
            "execute_raise:async",
            execute_async_raises,
            _make_permission_engine([execute_async_raises.name], yolo=True),
            {},
            execute_async_raises.name,
        ))

        async def _run_all() -> list[tuple[str, Any, Any]]:
            results: list[tuple[str, Any, Any]] = []
            for label, tool, perm, params, name in cases:
                registry = {tool.name: tool} if tool is not None else {}
                ctx = _make_context()
                call = ToolUseBlock(tool_use_id=label, name=name, input=params)
                block, log = await dispatch_tool_use(call, ctx, registry, perm)
                results.append((label, block, log))
            return results

        # Any uncaught exception inside dispatch_tool_use bubbles out of
        # asyncio.run -- the test fails with a stacktrace rather than a
        # clean assertion. That is the desired regression signal.
        results = asyncio.run(_run_all())

        for label, block, log in results:
            self.assertTrue(
                block.is_error,
                msg=f"case '{label}' returned non-error block: {block.content!r}",
            )
            self.assertIsNotNone(
                log.error_reason,
                msg=f"case '{label}' returned None error_reason",
            )


if __name__ == "__main__":
    unittest.main()
