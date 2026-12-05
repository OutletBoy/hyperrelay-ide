"""
SB-3.8 regression -- tool_dispatcher storage-offload BCG (upsilon) and
cross-provider leak (pi).

The dispatcher's storage-offload branch replaces a large successful tool
result body with a placeholder string that the model will see in its next
turn. Two invariants are locked here:

upsilon (Cluster 7 V2 D-6 / Cluster 9 V2 T1-D)
    The placeholder is a Tier-1 model-facing instructional string. It must
    convey a successful outcome, signal out-of-band persistence, and steer
    the model away from re-issuing the same call. It must NOT embed the
    original tool_use_id, session_id, or any other internal correlation
    token in its prompt-visible body.

pi (Cluster 9 V2 N1 / Cluster 15 V2)
    The visible body of an offloaded tool_result must NOT contain a
    ``tool_use_id=`` literal substring after projection through any
    cross-provider history translator. The OpenAI-compatible projection
    in ``openai_compat_history._stringify`` (shared by OpenAI, xAI, and
    DeepSeek transports) and the Gemini projection in
    ``google_stream._user_parts_from_blocks`` are both exercised here.

Recovery-pointer invariant (positive, structured channel)
    The reference to the persisted body is carried on
    ``ToolResultBlock.storage_ref`` (an out-of-band attribute that no
    cross-provider translator reads) rather than in the visible body. The
    test asserts the reference is observable on the dispatched block and
    is NOT serialized into either translator's outbound text.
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

from server.engine_rebuild.openai_compat_history import translate_messages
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
from server.engine_rebuild.tool_dispatcher import (
    _bucket_size,
    _offload_placeholder,
    dispatch_tool_use,
)
from server.engine_rebuild.tool_result_storage import (
    StoredResultRef,
    ToolResultStorage,
)


# ----------------------------------------------------------------------
# Test doubles
# ----------------------------------------------------------------------

class _LargeOkTool(BaseTool):
    """Returns a payload large enough to trip the offload threshold."""

    def __init__(self, payload_size: int = 12_000) -> None:
        self._size = payload_size

    @property
    def name(self) -> str:
        return "large_ok_tool"

    def description(self) -> str:
        return "Sentinel tool emitting a payload past the offload threshold."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content="X" * self._size)


# ----------------------------------------------------------------------
# Fixture helpers
# ----------------------------------------------------------------------

_LEAK_LITERAL = "tool_use_id="
_SESSION = "sb-3-8-session"
_TOOL_USE_ID = "toolu-sb38-leakguard"


def _make_storage_root() -> Path:
    return Path(tempfile.mkdtemp(prefix="sb38_offload_"))


def _make_context(working_root: Path) -> ToolContext:
    return ToolContext(
        session_id=_SESSION,
        agent_id="sb-3-8-agent",
        working_dir=str(working_root),
    )


def _make_permission_engine(working_root: Path, tool_name: str) -> PermissionEngine:
    return PermissionEngine(
        SessionPermConfig(
            working_dir=str(working_root),
            yolo_mode=False,
            allowed_tool_ids=frozenset({tool_name}),
        )
    )


def _run_offload_dispatch(payload_size: int = 12_000):
    """Drive the full dispatcher pipeline through the offload branch.

    Returns the (block, log) pair so individual assertions can inspect
    both halves. The offload backend is rooted in a fresh temp directory
    so concurrent test workers do not race on the same on-disk session.
    """
    storage_root = _make_storage_root()
    ctx = _make_context(storage_root)
    tool = _LargeOkTool(payload_size=payload_size)
    registry = {tool.name: tool}
    perms = _make_permission_engine(storage_root, tool.name)
    storage = ToolResultStorage(storage_root)

    tool_use = ToolUseBlock(
        tool_use_id=_TOOL_USE_ID,
        name=tool.name,
        input={},
    )

    return asyncio.run(
        dispatch_tool_use(
            tool_use,
            ctx,
            registry,
            perms,
            storage=storage,
            large_result_threshold=10_000,
        )
    )


# ----------------------------------------------------------------------
# upsilon BCG behavioural intent assertions
# ----------------------------------------------------------------------

class OffloadPlaceholderBCGTests(unittest.TestCase):
    """Lock the §4.5.7 behavioural intent of the offload placeholder."""

    def test_placeholder_reaches_anthropic_native_block_content(self) -> None:
        block, _ = _run_offload_dispatch()
        # The placeholder is the substitute body on the dispatched block.
        self.assertNotEqual(block.content, "")
        self.assertFalse(block.is_error)
        # Intent #1: success framing (no error words).
        for sentinel in ("error", "fail", "timeout", "crash", "abort"):
            self.assertNotIn(
                sentinel, block.content.lower(),
                f"placeholder contains failure-framing token {sentinel!r}",
            )

    def test_placeholder_signals_out_of_band_persistence(self) -> None:
        block, _ = _run_offload_dispatch()
        # Intent #2: model must understand body is preserved, not lost.
        # The chosen vocabulary is "intact" + "external result store".
        body_lower = block.content.lower()
        self.assertTrue(
            "intact" in body_lower or "preserved" in body_lower,
            "placeholder must signal body preservation",
        )
        self.assertIn("store", body_lower)

    def test_placeholder_steers_model_away_from_redispatch(self) -> None:
        block, _ = _run_offload_dispatch()
        # Intent #3 / MUST-NOT #3: must not invite re-running the tool.
        body_lower = block.content.lower()
        self.assertNotIn("retry", body_lower)
        # The chosen wording is "without re-issuing the same call".
        self.assertIn("re-issuing", body_lower)

    def test_placeholder_omits_correlation_identifiers(self) -> None:
        block, _ = _run_offload_dispatch()
        # Intent #4: no leak literal anywhere in the visible body.
        self.assertNotIn(_LEAK_LITERAL, block.content)
        # The session id and the actual tool_use_id must not surface either.
        self.assertNotIn(_SESSION, block.content)
        self.assertNotIn(_TOOL_USE_ID, block.content)

    def test_placeholder_carries_bucketed_size_signal(self) -> None:
        # Intent #6: order-of-magnitude size signal that does not become a
        # leak channel. _bucket_size collapses 12_000 to 10_000 and
        # 87_654 to 80_000.
        self.assertEqual(_bucket_size(12_345), 10_000)
        self.assertEqual(_bucket_size(87_654), 80_000)
        self.assertEqual(_bucket_size(9), 9)
        self.assertEqual(_bucket_size(10), 10)
        self.assertEqual(_bucket_size(99), 90)
        # The placeholder body for a 12_000-char payload reports 10_000.
        self.assertIn("10000", _offload_placeholder(12_000))


# ----------------------------------------------------------------------
# Recovery-pointer (structured-metadata channel) assertions
# ----------------------------------------------------------------------

class OffloadStorageRefChannelTests(unittest.TestCase):
    """The recovery handle lives on the structured channel, not in text."""

    def test_storage_ref_is_attached_to_dispatched_block(self) -> None:
        block, _ = _run_offload_dispatch()
        self.assertIsInstance(block.storage_ref, StoredResultRef)
        self.assertEqual(block.storage_ref.tool_use_id, _TOOL_USE_ID)
        self.assertEqual(block.storage_ref.session_id, _SESSION)

    def test_storage_ref_metadata_is_absent_from_visible_body(self) -> None:
        block, _ = _run_offload_dispatch()
        # Even though storage_ref carries the file path and session/tool ids,
        # none of those values may appear in the prompt-visible body.
        ref = block.storage_ref
        self.assertNotIn(ref.session_id, block.content)
        self.assertNotIn(ref.tool_use_id, block.content)
        self.assertNotIn(str(ref.file_path), block.content)


# ----------------------------------------------------------------------
# pi cross-provider leak regression
# ----------------------------------------------------------------------

class OffloadCrossProviderLeakTests(unittest.TestCase):
    """No translator path may surface ``tool_use_id=`` in outbound text."""

    def _ledger_after_offload(self) -> tuple[tuple, tuple[dict, ...]]:
        """Build a minimal ledger that places the offloaded result block in
        the user turn following a single assistant tool_use turn. Returns
        (system_blocks, messages) tuples shaped for both translators."""
        block, _ = _run_offload_dispatch()
        assistant_turn = {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": block.tool_use_id,
                    "name": "large_ok_tool",
                    "input": {},
                },
            ],
        }
        # Faithful reproduction of agent_runner's projection: only the
        # canonical fields (type, tool_use_id, content, is_error) leave
        # the dispatcher; storage_ref intentionally does not.
        user_turn = {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": block.tool_use_id,
                    "content": block.content,
                    "is_error": block.is_error,
                },
            ],
        }
        return (("system",), (assistant_turn, user_turn))

    def test_openai_compat_wire_carries_no_leak_literal(self) -> None:
        # OpenAI + xAI + DeepSeek share this projection per
        # openai_compat_history.py module docstring.
        system_blocks, messages = self._ledger_after_offload()
        wire_messages = translate_messages(system_blocks, messages)
        for provider_label in ("openai", "xai", "deepseek"):
            with self.subTest(provider=provider_label):
                for record in wire_messages:
                    if record.get("role") != "tool":
                        continue
                    body = record.get("content", "")
                    self.assertNotIn(
                        _LEAK_LITERAL, body,
                        f"leak literal surfaced on {provider_label} wire",
                    )

    def test_openai_compat_wire_preserves_placeholder_body(self) -> None:
        # Positive smoke: the placeholder body actually reaches the wire.
        system_blocks, messages = self._ledger_after_offload()
        wire_messages = translate_messages(system_blocks, messages)
        tool_rows = [r for r in wire_messages if r.get("role") == "tool"]
        self.assertEqual(len(tool_rows), 1)
        body = tool_rows[0]["content"]
        self.assertIn("intact", body)

    def test_gemini_wire_carries_no_leak_literal(self) -> None:
        # Import lazily so the suite still runs in environments without
        # the google-genai SDK on path -- the helper itself is pure-python
        # but constructs SDK Part objects.
        try:
            from server.engine_rebuild.google_stream import (
                _build_tool_use_name_index,
                _user_parts_from_blocks,
            )
        except ImportError:
            self.skipTest("google-genai SDK not available in this environment")

        _, messages = self._ledger_after_offload()
        name_index = _build_tool_use_name_index(messages)
        # Find the user turn with the tool_result block.
        user_blocks = next(
            msg["content"] for msg in messages
            if msg["role"] == "user" and isinstance(msg["content"], list)
        )
        parts = _user_parts_from_blocks(user_blocks, name_index)
        self.assertGreaterEqual(len(parts), 1)
        for part in parts:
            fr = getattr(part, "function_response", None)
            if fr is None:
                continue
            payload = fr.response or {}
            body = payload.get("content", "") if isinstance(payload, dict) else ""
            self.assertNotIn(
                _LEAK_LITERAL, body,
                "leak literal surfaced on Gemini wire",
            )

    def test_anthropic_native_block_carries_no_leak_literal(self) -> None:
        # Anthropic consumes the canonical ledger shape directly. The
        # dispatched block's content is the visible body -- assert no
        # leak literal there either.
        block, _ = _run_offload_dispatch()
        self.assertNotIn(_LEAK_LITERAL, block.content)


if __name__ == "__main__":
    unittest.main()
