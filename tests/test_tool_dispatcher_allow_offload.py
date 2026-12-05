"""
allow_offload exemption -- dispatcher Stage 7 gate.

Two invariants are locked here:

no-offload-flag-delivers-inline
    A tool with allow_offload = False whose execute() returns content
    larger than large_result_threshold MUST reach the model inline --
    storage_ref is None, content is the raw body, no placeholder appears.

offload-flag-true-still-offloads (regression)
    A tool with allow_offload = True (the default) whose execute() returns
    content larger than large_result_threshold STILL gets offloaded to the
    placeholder -- the flag exemption does not break the existing path.

WebSearchTool class-level contract
    WebSearchTool.allow_offload must be False so the flag is correct at
    the class level, independently of any dispatcher invocation.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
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
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.tools.web_search import WebSearchTool


# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------

_LARGE = 12_000  # larger than large_result_threshold=10_000


class _LargeInlineTool(BaseTool):
    """allow_offload=False; returns a large body that must stay inline."""

    allow_offload = False

    @property
    def name(self) -> str:
        return "large_inline_tool"

    def description(self) -> str:
        return "Sentinel tool whose large result must never be offloaded."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="A" * _LARGE)


class _LargeOffloadTool(BaseTool):
    """allow_offload=True (default); large body offloads as before."""

    @property
    def name(self) -> str:
        return "large_offload_tool"

    def description(self) -> str:
        return "Sentinel tool that keeps the default offload behaviour."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="B" * _LARGE)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_dispatch(tool: BaseTool):
    """Run the full dispatcher pipeline and return (block, log)."""
    storage_root = Path(tempfile.mkdtemp(prefix="allow_offload_"))
    ctx = ToolContext(
        session_id="ao-test-session",
        agent_id="ao-test-agent",
        working_dir=str(storage_root),
    )
    registry = {tool.name: tool}
    perm = PermissionEngine(
        SessionPermConfig(
            working_dir=str(storage_root),
            yolo_mode=False,
            allowed_tool_ids=frozenset({tool.name}),
        )
    )
    storage = ToolResultStorage(storage_root)
    tool_use = ToolUseBlock(
        tool_use_id="toolu-ao-test-001",
        name=tool.name,
        input={},
    )
    return asyncio.run(
        dispatch_tool_use(
            tool_use, ctx, registry, perm,
            storage=storage, large_result_threshold=10_000,
        )
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class AllowOffloadFlagTests(unittest.TestCase):

    def test_no_offload_flag_delivers_inline(self) -> None:
        """allow_offload=False -> large result is inline, no placeholder."""
        block, _ = _make_dispatch(_LargeInlineTool())
        self.assertFalse(block.is_error)
        self.assertIsNone(block.storage_ref)
        # Content is the raw body, not the placeholder vocabulary.
        self.assertNotIn("inline size budget", block.content)
        self.assertNotIn("external result store", block.content)
        self.assertEqual(len(block.content), _LARGE)

    def test_allow_offload_true_still_offloads(self) -> None:
        """allow_offload=True (default) -> large result is still offloaded."""
        block, _ = _make_dispatch(_LargeOffloadTool())
        self.assertFalse(block.is_error)
        # Storage ref must be populated.
        self.assertIsNotNone(block.storage_ref)
        # Visible body is the placeholder, not the raw data.
        self.assertIn("inline size budget", block.content)
        self.assertIn("external result store", block.content)
        self.assertNotIn("B" * 100, block.content)


class WebSearchAllowOffloadContractTests(unittest.TestCase):

    def test_web_search_tool_allow_offload_is_false(self) -> None:
        """WebSearchTool must declare allow_offload = False at class level."""
        self.assertFalse(WebSearchTool.allow_offload)

    def test_web_search_instance_allow_offload_is_false(self) -> None:
        """Instances inherit allow_offload = False from the class."""
        tool = WebSearchTool()
        self.assertFalse(tool.allow_offload)


if __name__ == "__main__":
    unittest.main()
