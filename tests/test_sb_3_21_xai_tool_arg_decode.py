"""
SB-3.21 -- xAI Tool-Argument Decode Error Harmonization
=========================================================
H4 from Cluster S2-ADVISOR-TURN-BRIDGE V2 audit (seal ce82b30).

H4 finding: xai_stream._safe_parse_json silently returned {} on JSON decode
failure with only a log warning, while openai_stream and deepseek_stream emit
a typed error event alongside the ToolUseBlock.

H4 resolution (2026-04-26): _safe_parse_json now returns a
(parsed_dict, error_str | None) tuple.  _flush_tool_slots emits a
TurnError(code="tool_argument_decode_failed", retriable=False) immediately
before the ToolUseBlock when error_str is not None.

These tests verify the harmonised contract:
  - Invalid JSON produces a TurnError event followed by a ToolUseBlock(input={}).
  - Valid JSON produces only a ToolUseBlock with the parsed input, no error.
  - The TurnError carries the exact code and retriable=False.

Run with:  py -m pytest tests/test_sb_3_21_xai_tool_arg_decode.py -v
"""
import sys
import os
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.engine_rebuild.xai_stream import _safe_parse_json, _flush_tool_slots, _ToolSlot
from server.engine_rebuild.stream_events import TurnError, ToolUseBlock


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_slot(
    call_id: str,
    name: str,
    raw_args: str,
    idx: int = 0,
) -> dict[int, _ToolSlot]:
    """Build a minimal slots dict with one pre-populated ToolSlot."""
    slot = _ToolSlot()
    slot.call_id = call_id
    slot.name = name
    if raw_args:
        slot.arg_fragments = [raw_args]
    return {idx: slot}


# ---------------------------------------------------------------------------
# _safe_parse_json unit tests
# ---------------------------------------------------------------------------

class TestSafeParseJsonTupleReturn(unittest.TestCase):
    """_safe_parse_json must return (dict, None) on success, (dict, str) on failure."""

    def test_valid_json_returns_parsed_dict_and_no_error(self):
        parsed, err = _safe_parse_json('{"key": "value", "count": 3}')
        self.assertEqual(parsed, {"key": "value", "count": 3})
        self.assertIsNone(err)

    def test_empty_buffer_returns_empty_dict_and_no_error(self):
        """Empty buffer is a valid no-args call, not a parse failure."""
        parsed, err = _safe_parse_json("")
        self.assertEqual(parsed, {})
        self.assertIsNone(err)

    def test_invalid_json_returns_empty_dict_and_error_string(self):
        parsed, err = _safe_parse_json("{not valid json")
        self.assertEqual(parsed, {})
        self.assertIsNotNone(err)
        self.assertIsInstance(err, str)
        self.assertGreater(len(err), 0)

    def test_non_dict_json_returns_empty_dict_and_error_string(self):
        """Tool arguments that decode to a list are treated as malformed."""
        parsed, err = _safe_parse_json('["a", "b"]')
        self.assertEqual(parsed, {})
        self.assertIsNotNone(err)

    def test_nested_dict_decodes_correctly_with_no_error(self):
        raw = '{"tool": "read_file", "args": {"path": "/tmp/x.py"}}'
        parsed, err = _safe_parse_json(raw)
        self.assertEqual(parsed["tool"], "read_file")
        self.assertIsNone(err)


# ---------------------------------------------------------------------------
# H4 main defect: TurnError emitted on invalid JSON args
# ---------------------------------------------------------------------------

class TestXaiEmitsTurnErrorOnInvalidJsonArgs(unittest.TestCase):
    """_flush_tool_slots must emit TurnError when arguments fail to decode."""

    def test_xai_emits_turn_error_on_invalid_json_args(self):
        """Invalid JSON argument buffer produces a TurnError in the event list."""
        slots = _make_slot("call_abc", "read_file", "{malformed json")
        events = _flush_tool_slots(slots)
        error_events = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(
            len(error_events), 1,
            f"Expected exactly one TurnError for a decode failure; got {events}",
        )

    def test_xai_emits_tool_use_block_with_empty_input_when_args_invalid(self):
        """ToolUseBlock(input={}) is always emitted even when args fail to decode."""
        slots = _make_slot("call_def", "write_file", "this is not json at all")
        events = _flush_tool_slots(slots)
        tool_blocks = [e for e in events if isinstance(e, ToolUseBlock)]
        self.assertEqual(
            len(tool_blocks), 1,
            f"Expected exactly one ToolUseBlock even on decode failure; got {events}",
        )
        self.assertEqual(tool_blocks[0].input, {})
        self.assertEqual(tool_blocks[0].name, "write_file")
        self.assertEqual(tool_blocks[0].tool_use_id, "call_def")

    def test_turn_error_precedes_tool_use_block_in_event_order(self):
        """TurnError must appear before ToolUseBlock for the same slot."""
        slots = _make_slot("call_xyz", "run_bash", ":not-valid:")
        events = _flush_tool_slots(slots)
        self.assertGreaterEqual(
            len(events), 2,
            f"Expected at least 2 events for a failed slot; got {events}",
        )
        error_idx = next(
            (i for i, e in enumerate(events) if isinstance(e, TurnError)), None,
        )
        block_idx = next(
            (i for i, e in enumerate(events) if isinstance(e, ToolUseBlock)), None,
        )
        self.assertIsNotNone(error_idx, "No TurnError found in events")
        self.assertIsNotNone(block_idx, "No ToolUseBlock found in events")
        self.assertLess(
            error_idx, block_idx,
            "TurnError must come before ToolUseBlock for the failed slot",
        )


# ---------------------------------------------------------------------------
# H4: correct code and retriable flag on the emitted TurnError
# ---------------------------------------------------------------------------

class TestXaiTurnErrorCodeAndRetriableFlag(unittest.TestCase):
    """TurnError must carry code='tool_argument_decode_failed' and retriable=False."""

    def test_xai_turn_error_has_correct_code_and_retriable_flag(self):
        slots = _make_slot("call_999", "search", "{{broken")
        events = _flush_tool_slots(slots)
        error_events = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(len(error_events), 1)
        err = error_events[0]
        self.assertEqual(
            err.code, "tool_argument_decode_failed",
            f"TurnError code must be 'tool_argument_decode_failed'; got {err.code!r}",
        )
        self.assertFalse(
            err.retriable,
            "TurnError.retriable must be False for tool argument decode failures",
        )

    def test_turn_error_message_contains_tool_name(self):
        """TurnError message must reference the tool name for debuggability."""
        slots = _make_slot("call_111", "my_special_tool", "{ broken }")
        events = _flush_tool_slots(slots)
        error_events = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(len(error_events), 1)
        self.assertIn(
            "my_special_tool", error_events[0].message,
            "TurnError message must include the tool name",
        )


# ---------------------------------------------------------------------------
# H4: no TurnError emitted for valid arguments
# ---------------------------------------------------------------------------

class TestXaiDoesNotEmitErrorForValidArgs(unittest.TestCase):
    """Valid JSON arguments must produce no TurnError events."""

    def test_xai_does_not_emit_error_for_valid_args(self):
        slots = _make_slot("call_good", "list_dir", '{"path": "/home/user"}')
        events = _flush_tool_slots(slots)
        error_events = [e for e in events if isinstance(e, TurnError)]
        self.assertEqual(
            len(error_events), 0,
            f"No TurnError expected for valid JSON args; got {error_events}",
        )

    def test_valid_args_produce_correctly_parsed_tool_use_block(self):
        slots = _make_slot("call_ok", "get_weather", '{"city": "Seattle", "units": "C"}')
        events = _flush_tool_slots(slots)
        tool_blocks = [e for e in events if isinstance(e, ToolUseBlock)]
        self.assertEqual(len(tool_blocks), 1)
        self.assertEqual(tool_blocks[0].input, {"city": "Seattle", "units": "C"})
        self.assertEqual(tool_blocks[0].name, "get_weather")

    def test_empty_args_buffer_produces_no_error_and_empty_input(self):
        """An empty argument buffer is a valid empty-input call, not a failure."""
        slots = _make_slot("call_empty", "ping", "")
        events = _flush_tool_slots(slots)
        error_events = [e for e in events if isinstance(e, TurnError)]
        tool_blocks = [e for e in events if isinstance(e, ToolUseBlock)]
        self.assertEqual(len(error_events), 0)
        self.assertEqual(len(tool_blocks), 1)
        self.assertEqual(tool_blocks[0].input, {})

    def test_slots_cleared_after_flush(self):
        """_flush_tool_slots must clear the slots dict on return."""
        slots = _make_slot("call_clr", "noop", '{"x": 1}')
        _flush_tool_slots(slots)
        self.assertEqual(slots, {}, "slots dict must be empty after flush")


# ---------------------------------------------------------------------------
# Multi-slot: mixed valid and invalid in one flush
# ---------------------------------------------------------------------------

class TestXaiMultiSlotMixedDecode(unittest.TestCase):
    """Multiple slots: each failed slot emits its own TurnError independently."""

    def test_two_slots_one_bad_one_good_emits_one_error(self):
        """Exactly one TurnError for the bad slot; the good slot is silent."""
        slot_bad = _ToolSlot()
        slot_bad.call_id = "bad_call"
        slot_bad.name = "bad_tool"
        slot_bad.arg_fragments = ["{INVALID"]

        slot_good = _ToolSlot()
        slot_good.call_id = "good_call"
        slot_good.name = "good_tool"
        slot_good.arg_fragments = ['{"a": 1}']

        slots = {0: slot_bad, 1: slot_good}
        events = _flush_tool_slots(slots)

        error_events = [e for e in events if isinstance(e, TurnError)]
        tool_blocks = [e for e in events if isinstance(e, ToolUseBlock)]

        self.assertEqual(len(error_events), 1, f"Expected 1 TurnError; got {error_events}")
        self.assertEqual(len(tool_blocks), 2, f"Expected 2 ToolUseBlocks; got {tool_blocks}")
        self.assertEqual(error_events[0].code, "tool_argument_decode_failed")

        # Bad tool block has empty input; good tool block has parsed input
        bad_block = next(b for b in tool_blocks if b.tool_use_id == "bad_call")
        good_block = next(b for b in tool_blocks if b.tool_use_id == "good_call")
        self.assertEqual(bad_block.input, {})
        self.assertEqual(good_block.input, {"a": 1})


if __name__ == "__main__":
    unittest.main()
