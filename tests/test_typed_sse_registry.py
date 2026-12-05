"""
Typed SSE Registry -- Unit Tests
=================================
Verifies the wire-event catalog (sse_event_catalog.py) and the unified
emission helpers in sse_format.py for correctness, round-trip fidelity,
strict-lookup enforcement, and JSON-schema export completeness.

TDD RED phase written first; implementation in sse_event_catalog.py follows.
"""

from __future__ import annotations

import io
import json

import pytest

# ---------------------------------------------------------------------------
# Fixtures: synthetic event classes for negative testing
# ---------------------------------------------------------------------------

class _UnknownFakeEvent:
    """Synthetic event type that is deliberately absent from the registry.

    Used exclusively in the negative-path test to prove that emitting an
    unregistered event raises rather than silently producing a phantom frame.
    """


# ---------------------------------------------------------------------------
# Registry import surface
# ---------------------------------------------------------------------------

from server.engine_rebuild.sse_event_catalog import (
    WireEventCatalog,
    UnregisteredWireEvent,
)
from server.engine_rebuild.sse_format import (
    format_sse_event,
    format_sse_stream_end,
    format_sse_turn_saved,
)
from server.routes.sse_header_emitter import write_sse_error
from server.engine_rebuild.stream_events import (
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    ToolResultBlock,
    AdvisorBlock,
    InputTokensUsed,
    OutputTokensUsed,
    HandoffEvent,
    TurnComplete,
    TurnError,
    TurnResult,
)
from server.engine_rebuild.workload import WorkloadKind


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_sse_frame(frame: str) -> tuple[str, dict]:
    """Extract (event_name, payload_dict) from a complete SSE frame string."""
    lines = frame.strip().split("\n")
    event_line = next(l for l in lines if l.startswith("event:"))
    data_line = next(l for l in lines if l.startswith("data:"))
    event_name = event_line[len("event: "):]
    payload = json.loads(data_line[len("data: "):])
    return event_name, payload


def _make_turn_complete() -> TurnComplete:
    result = TurnResult(
        response_text="hi",
        thinking_text="",
        tool_calls=(),
        input_tokens=10,
        output_tokens=5,
        stop_reason="end_turn",
        workload_kind=WorkloadKind.INTERACTIVE,
    )
    return TurnComplete(result=result)


# ---------------------------------------------------------------------------
# 1. Registry: exactly 25 registered events
# ---------------------------------------------------------------------------
#
# THIS IS A HAND-KEPT INVENTORY, ON PURPOSE. Both assertions below restate what
# the registry already knows, so neither can catch a registry bug -- what they
# catch is a wire event ARRIVING or LEAVING without anyone deciding it should.
# The failure is the deliberate-call moment, and updating this list is how the
# call gets made. (The generic field-level coverage, which IS derived from the
# registry at test time, lives in
# tests/sprint_epic_e2/test_e2_s2a_notice_sse_pipeline.py.)

def test_registry_contains_exactly_35_events():
    """The JSON-schema export must enumerate exactly 38 wire-event names
    (user_question from Sprint 12.7; web_search_start/web_search_end/citations
    from S2.5-b Slice 1b-RENDER; approval_request/approval_keepalive from
    Epic A / A2a -- backend-dormant interactive approval; safety_notice from
    e2-s2a -- the user-only safety note; progress_delta from opus55bridge-b --
    the notes a model writes between tool calls; model_refusal from
    opus55bridge-d -- a provider declined the request; model_notice from
    opus55bridge D7 -- a setting the model rejected by name was left off;
    mention_notes from mentionexpand -- what happened to the @-mentioned files;
    key_rotated/key_waiting/pool_paused from keypool-a2 -- a reply sent
    through a key pool moved key, waits for a key, or found every key paused;
    attempt_dropped from keypool-c1a -- a model call sent again from the start;
    stream_continued from keypool-c1b -- another key carries the reply on;
    reply_model from modelname-b -- the model answering the reply;
    provider_waiting from slowwait -- the provider has not started yet;
    tool_output_delta/tool_running from liveout-b1 -- a running command's
    output and its still-running tick, shown and never saved)."""
    schema = WireEventCatalog.json_schema()
    assert len(schema["events"]) == 38, (
        f"Expected 38 registered events, got {len(schema['events'])}. "
        f"Names found: {sorted(e['name'] for e in schema['events'])}"
    )


def test_registry_json_schema_has_expected_names():
    """All 38 expected wire-event names must appear in the schema export."""
    schema = WireEventCatalog.json_schema()
    exported_names = {e["name"] for e in schema["events"]}
    expected = {
        "text_delta", "thinking_delta", "progress_delta", "model_refusal",
        "model_notice", "tool_use", "tool_result",
        "advisor", "input_tokens", "output_tokens", "handoff",
        "turn_complete", "turn_error", "compaction", "microcompaction",
        "context_stats", "context_analysis", "context_suggestions",
        "user_question",
        "approval_request", "approval_keepalive",
        "safety_notice", "mention_notes",
        "key_rotated", "key_waiting", "pool_paused",
        "attempt_dropped", "stream_continued",
        "reply_model",
        "attempt_dropped", "stream_continued", "provider_waiting",
        "web_search_start", "web_search_end", "citations",
        "tool_output_delta", "tool_running",
        "stream_end", "turn_saved", "error",
    }
    assert exported_names == expected, (
        f"Schema mismatch.\nExpected: {sorted(expected)}\nGot: {sorted(exported_names)}"
    )


# ---------------------------------------------------------------------------
# 2. Round-trip per registered typed event
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("event, expected_name, expected_payload_keys", [
    (TextDelta(text="hello"), "text_delta", {"text"}),
    (ThinkingDelta(thinking="reasoning"), "thinking_delta", {"thinking"}),
    (
        ToolUseBlock(tool_use_id="t1", name="Read", input={"path": "/x"}),
        "tool_use",
        {"tool_use_id", "name", "input"},
    ),
    (
        ToolResultBlock(tool_use_id="t1", content="contents", is_error=False),
        "tool_result",
        {"tool_use_id", "content", "is_error"},
    ),
    (
        AdvisorBlock(tool_use_id="a1", raw_input={}, extracted_text="note"),
        "advisor",
        {"tool_use_id", "raw_input", "extracted_text"},
    ),
    (InputTokensUsed(tokens=100), "input_tokens", {"tokens"}),
    (OutputTokensUsed(tokens=50), "output_tokens", {"tokens"}),
    (
        HandoffEvent(
            source_slug="claude", target_slug="gemini",
            target_agent_id="g1", chain=["claude"],
            reason="delegation", blocked=False, block_reason=None,
        ),
        "handoff",
        {"source_slug", "target_slug", "target_agent_id", "chain", "reason", "blocked", "block_reason"},
    ),
    (TurnError(code="E_TIMEOUT", message="timed out", retriable=True), "turn_error", {"code", "message", "retriable"}),
])
def test_format_sse_event_round_trip(event, expected_name, expected_payload_keys):
    """format_sse_event produces the correct wire name and expected payload keys."""
    frame = format_sse_event(event)
    # Frame must terminate with exactly \n\n
    assert frame.endswith("\n\n"), f"Frame does not end with double-newline: {frame!r}"
    name, payload = _parse_sse_frame(frame)
    assert name == expected_name, f"Expected wire name {expected_name!r}, got {name!r}"
    assert set(payload.keys()) == expected_payload_keys, (
        f"Payload keys mismatch for {expected_name}.\n"
        f"Expected: {sorted(expected_payload_keys)}\nGot: {sorted(payload.keys())}"
    )


def test_format_sse_event_turn_complete():
    """TurnComplete frame includes correct summary payload fields."""
    event = _make_turn_complete()
    frame = format_sse_event(event)
    name, payload = _parse_sse_frame(frame)
    assert name == "turn_complete"
    assert set(payload.keys()) == {"stop_reason", "input_tokens", "output_tokens", "tool_call_count"}
    assert payload["stop_reason"] == "end_turn"
    assert payload["input_tokens"] == 10
    assert payload["output_tokens"] == 5
    assert payload["tool_call_count"] == 0


# ---------------------------------------------------------------------------
# 3. Non-typed registered events round-trip
# ---------------------------------------------------------------------------

def test_format_sse_stream_end_uses_registry():
    """format_sse_stream_end must emit 'stream_end' and an empty-object payload."""
    frame = format_sse_stream_end()
    assert frame.endswith("\n\n")
    name, payload = _parse_sse_frame(frame)
    assert name == "stream_end", f"Expected 'stream_end', got {name!r}"
    assert payload == {}, f"Expected empty payload, got {payload!r}"


def test_format_sse_turn_saved_uses_registry():
    """format_sse_turn_saved must emit 'turn_saved' with the correct payload keys."""
    sample = {"turn_id": 7, "chat": "test.json", "msg_id": "abc123"}
    frame = format_sse_turn_saved(sample)
    assert frame.endswith("\n\n")
    name, payload = _parse_sse_frame(frame)
    assert name == "turn_saved", f"Expected 'turn_saved', got {name!r}"
    assert payload == sample, f"Payload did not round-trip: {payload!r}"


# ---------------------------------------------------------------------------
# 4. Strict registry enforcement: unregistered event raises
# ---------------------------------------------------------------------------

def test_unregistered_event_raises():
    """Emitting a synthetic event not in the registry must raise UnregisteredWireEvent."""
    fake = _UnknownFakeEvent()
    with pytest.raises(UnregisteredWireEvent):
        format_sse_event(fake)


# ---------------------------------------------------------------------------
# 5. Payload schema conformance per JSON schema export
# ---------------------------------------------------------------------------

def test_registry_schema_has_payload_shape_for_each_event():
    """Every registered event in the schema export must declare a payload_schema."""
    schema = WireEventCatalog.json_schema()
    for entry in schema["events"]:
        assert "payload_schema" in entry, (
            f"Event '{entry['name']}' in schema export is missing 'payload_schema'."
        )
        assert isinstance(entry["payload_schema"], dict), (
            f"Event '{entry['name']}' payload_schema must be a dict."
        )


def test_registry_schema_error_event_payload():
    """The 'error' event schema must declare an 'error' property of type string."""
    schema = WireEventCatalog.json_schema()
    error_entry = next((e for e in schema["events"] if e["name"] == "error"), None)
    assert error_entry is not None, "Registry is missing the 'error' event"
    props = error_entry["payload_schema"].get("properties", {})
    assert "error" in props, f"'error' event payload_schema missing 'error' property: {error_entry}"


def test_registry_schema_turn_saved_payload():
    """The 'turn_saved' event schema must declare turn_id, chat, and msg_id properties."""
    schema = WireEventCatalog.json_schema()
    ts_entry = next((e for e in schema["events"] if e["name"] == "turn_saved"), None)
    assert ts_entry is not None, "Registry is missing the 'turn_saved' event"
    props = ts_entry["payload_schema"].get("properties", {})
    for key in ("turn_id", "chat", "msg_id"):
        assert key in props, (
            f"'turn_saved' payload_schema missing '{key}' property: {ts_entry}"
        )


# ---------------------------------------------------------------------------
# 6. Psi closure: error event wire-frame round-trip via write_sse_error
# ---------------------------------------------------------------------------

class _StubHandler:
    """Minimal HTTP handler stub for wire-frame round-trip assertions.

    Exposes a ``wfile`` buffer (io.BytesIO) that captures raw bytes written
    by ``write_sse_error``, plus a no-op ``flush`` so the emitter does not
    require a real socket connection.
    """

    def __init__(self):
        self.wfile = io.BytesIO()

    def flush(self):
        pass


def test_write_sse_error_produces_correct_wire_frame():
    """End-to-end psi closure assertion: registered name -> catalog lookup -> wire frame.

    Calling ``write_sse_error`` must produce a byte-level SSE frame whose
    event line carries the catalog-derived name ``error``, whose data line
    contains the error message, and which terminates with the SSE double-newline
    sentinel.  This test is the sole assertion that the catalog name survives
    from registry registration all the way to the bytes placed on the wire.
    """
    stub = _StubHandler()
    write_sse_error(stub, "boom")

    raw = stub.wfile.getvalue().decode("utf-8")

    # Frame must open with the catalog-derived event name on the wire.
    assert raw.startswith("event: error\n"), (
        f"Frame does not start with 'event: error\\n': {raw!r}"
    )

    # Data line must carry the error message in the expected JSON key.
    assert '"error":"boom"' in raw, (
        f"Frame data does not contain '\"error\":\"boom\"': {raw!r}"
    )

    # SSE terminator: frame must close with exactly \n\n.
    assert raw.endswith("\n\n"), (
        f"Frame does not end with double-newline: {raw!r}"
    )
